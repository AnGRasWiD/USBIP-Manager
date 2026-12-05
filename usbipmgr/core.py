"""Shared usbipmgr logic: configuration + USB/IP operations.

This module depends only on the standard library, so both the CLI and the
GTK4 GUI use it and it runs on any distribution with Python 3.8+.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP = "usbipmgr"
DEFAULT_PORT = 3240
IS_MACOS = sys.platform == "darwin"
LIMA_INSTANCE = "usbipmgr"

_DEVNULL = subprocess.DEVNULL


# --------------------------------------------------------------------------
# Configuration (~/.config/usbipmgr/servers.json)
# --------------------------------------------------------------------------
def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config")
    return Path(base) / APP


def config_path() -> Path:
    return config_dir() / "servers.json"


def load_config() -> dict:
    path = config_path()
    data: dict = {"servers": []}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {"servers": []}
    if not isinstance(data, dict):
        data = {"servers": []}
    data.setdefault("servers", [])
    return data


def save_config(cfg: dict) -> None:
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = config_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def servers() -> list[dict]:
    return load_config()["servers"]


def find_server(name: str) -> dict | None:
    """Find a server by name or host."""
    for srv in servers():
        if srv.get("name") == name or srv.get("host") == name:
            return srv
    return None


def add_server(name: str, host: str, busid: str | None = None, port: int = DEFAULT_PORT) -> tuple[dict, bool]:
    """Add (or update) a server. Returns (server, created)."""
    cfg = load_config()
    for srv in cfg["servers"]:
        if srv.get("name") == name:
            srv["host"] = host
            if busid:
                srv["busid"] = busid
            srv["port"] = port
            save_config(cfg)
            return srv, False
    srv = {"name": name, "host": host, "busid": busid, "port": port}
    cfg["servers"].append(srv)
    save_config(cfg)
    return srv, True


def remove_server(name: str) -> bool:
    cfg = load_config()
    before = len(cfg["servers"])
    cfg["servers"] = [
        s for s in cfg["servers"] if s.get("name") != name and s.get("host") != name
    ]
    if len(cfg["servers"]) != before:
        save_config(cfg)
        return True
    return False


# --------------------------------------------------------------------------
# Running commands (with privilege escalation when needed)
# --------------------------------------------------------------------------
class UsbipError(Exception):
    """A USB/IP operation failed."""


def usbip_bin() -> str | None:
    return shutil.which("usbip")


def _sudo_nopass() -> bool:
    if shutil.which("sudo") is None:
        return False
    try:
        return (
            subprocess.run(
                ["sudo", "-n", "true"], stdout=_DEVNULL, stderr=_DEVNULL, timeout=5
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def elevated() -> list[str]:
    """Prefix used to run a command as root."""
    if os.geteuid() == 0:
        return []
    if _sudo_nopass():
        return ["sudo", "-n"]
    if shutil.which("pkexec"):
        return ["pkexec"]
    if shutil.which("sudo"):
        return ["sudo"]
    return []


def run(cmd: list[str], privileged: bool = False, timeout: int = 30,
        check: bool = False) -> subprocess.CompletedProcess:
    if cmd and cmd[0] == "usbip" and usbip_bin() is None:
        raise UsbipError(
            "the 'usbip' program was not found in PATH - install usbip-utils / usbip"
        )
    full = (elevated() if privileged else []) + cmd
    try:
        proc = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise UsbipError(f"command not found: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise UsbipError(f"timed out: {' '.join(full)}") from exc
    if check and proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or f"failed: {' '.join(full)}")
    return proc


def check_host(host: str, port: int = DEFAULT_PORT, timeout: float = 4.0) -> bool:
    """Is the host answering on the USB/IP port (default 3240)?"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------
# Remote device list:  usbip list -r HOST  (Linux)
#                      OP_REQ_DEVLIST over TCP (macOS: no usbip tool exists)
# --------------------------------------------------------------------------
_DEV_RE = re.compile(r"^\s*(\S+):\s+(.*?)\s+\(([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\)\s*$")

# USB/IP protocol (version 1.1.1) - the tiny part needed to list devices.
USBIP_VERSION = 0x0111
OP_REQ_DEVLIST = 0x8005
OP_REP_DEVLIST = 0x0005

_USBIP_HDR = struct.Struct("!HHI")
# path[256] busid[32] busnum devnum speed idVendor idProduct bcdDevice
# + 6 single-byte fields (class/subclass/protocol/config/bNumConfigs/bNumIfaces)
_USBIP_DEVICE = struct.Struct("!256s32sIIIHHH6B")
_USBIP_IFACE = struct.Struct("!BBBB")

_CLASS_LABELS = {
    0x01: "USB audio device",
    0x02: "USB communications device",
    0x03: "USB input device",
    0x05: "USB physical device",
    0x06: "USB imaging device",
    0x07: "USB printer",
    0x08: "USB mass storage device",
    0x09: "USB hub",
    0x0A: "USB CDC data device",
    0x0B: "USB smart card reader",
    0x0D: "USB content security device",
    0x0E: "USB video device",
    0x0F: "USB personal healthcare device",
    0x10: "USB audio/video device",
    0xDC: "USB diagnostic device",
    0xE0: "USB wireless controller",
    0xEF: "USB miscellaneous device",
    0xFE: "USB application-specific device",
    0xFF: "USB vendor-specific device",
}


def _class_label(classes) -> str:
    for cls in classes:
        label = _CLASS_LABELS.get(cls)
        if label:
            return label
    return "USB device"


def _device_entry(fields, interfaces: bytes) -> dict:
    """Build a device dict from one decoded usbip_usb_device + its interfaces."""
    busid = fields[1].split(b"\x00", 1)[0].decode("utf-8", "replace")
    classes = [fields[8]] + list(interfaces[0::_USBIP_IFACE.size])
    return {
        "busid": busid,
        "name": _class_label(classes),
        "id": f"{fields[5]:04x}:{fields[6]:04x}",
    }


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks = []
    while size > 0:
        chunk = sock.recv(size)
        if not chunk:
            raise UsbipError("the server closed the connection unexpectedly")
        chunks.append(chunk)
        size -= len(chunk)
    return b"".join(chunks)


def _protocol_devlist(host: str, port: int = DEFAULT_PORT, timeout: float = 20.0) -> list[dict]:
    """List a server's exported devices with a built-in USB/IP client."""
    request = _USBIP_HDR.pack(USBIP_VERSION, OP_REQ_DEVLIST, 0)
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(request)
            _, reply, status = _USBIP_HDR.unpack(_recv_exact(sock, _USBIP_HDR.size))
            if reply != OP_REP_DEVLIST or status != 0:
                raise UsbipError(f"{host} answered with an error (status {status})")
            (count,) = struct.unpack("!I", _recv_exact(sock, 4))
            devices = []
            for _ in range(count):
                fields = _USBIP_DEVICE.unpack(_recv_exact(sock, _USBIP_DEVICE.size))
                interfaces = _recv_exact(sock, _USBIP_IFACE.size * fields[13])
                devices.append(_device_entry(fields, interfaces))
    except OSError as exc:
        raise UsbipError(f"cannot reach {host}:{port} ({exc})") from exc
    return devices


def remote_devices(host: str, timeout: int = 20, port: int | None = None) -> list[dict]:
    """Return the list of devices exported by the host."""
    if IS_MACOS and usbip_bin() is None:
        return _protocol_devlist(host, port or DEFAULT_PORT, float(timeout))
    proc = run(["usbip", "list", "-r", host], timeout=timeout)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or f"cannot query {host}")
    devices = []
    for line in proc.stdout.splitlines():
        match = _DEV_RE.match(line)
        if match:
            devices.append(
                {
                    "busid": match.group(1),
                    "name": match.group(2).strip(),
                    "id": match.group(3).lower(),
                }
            )
    return devices


# --------------------------------------------------------------------------
# macOS: attaching through the usbip-macos engine (built by the installer)
# --------------------------------------------------------------------------
_USBIP_MACOS_STATE = Path("/var/run/usbipmgr")
_SAFE_HOST = re.compile(r"^[A-Za-z0-9.\-:\[\]]+$")
_SAFE_BUSID = re.compile(r"^[A-Za-z0-9.\-]+$")


def usbip_macos_bin() -> str | None:
    """Path to the usbip-macos engine (macOS attach), if available."""
    here = Path(__file__).resolve().parent
    candidates = (
        here.parent / "usbip-macos",  # installed next to the package dir
        Path.home() / ".local" / "bin" / "usbip-macos",
    )
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("usbip-macos")


def _limactl_bin() -> str | None:
    found = shutil.which("limactl")
    if found:
        return found
    # A GUI app started from Finder has a minimal PATH.
    for candidate in ("/opt/homebrew/bin/limactl", "/usr/local/bin/limactl",
                      "/opt/local/bin/limactl"):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def lima_instance() -> str | None:
    """Name of the Lima VM the installer created, if it exists."""
    if not IS_MACOS or _limactl_bin() is None:
        return None
    home = Path(os.environ.get("LIMA_HOME") or (Path.home() / ".lima"))
    return LIMA_INSTANCE if (home / LIMA_INSTANCE).is_dir() else None


def lima_running() -> bool:
    """Is the Lima VM currently running?"""
    limactl = _limactl_bin()
    if lima_instance() is None or limactl is None:
        return False
    try:
        proc = subprocess.run(
            [limactl, "list", "--format", "{{.Name}} {{.Status}}"],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == LIMA_INSTANCE:
            return parts[1] == "Running"
    return False


def vm_autostart() -> bool:
    """May commands start the machine by themselves? (default: no)"""
    path = config_dir() / "vm.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return bool(data.get("autostart", False))
        except (OSError, ValueError):
            pass
    return False


def set_vm_autostart(enabled: bool) -> None:
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "vm.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"autostart": bool(enabled)}, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def vm_start() -> None:
    """Start the Linux machine now (a one-time start)."""
    limactl = _limactl_bin()
    if lima_instance() is None or limactl is None:
        raise UsbipError("no Linux machine found - run ./install.sh first")
    if lima_running():
        return
    proc = run([limactl, "start", "--tty=false", LIMA_INSTANCE], timeout=600)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not start the machine")


def vm_stop() -> None:
    """Stop the Linux machine now (a one-time stop)."""
    limactl = _limactl_bin()
    if lima_instance() is None or limactl is None:
        raise UsbipError("no Linux machine found - run ./install.sh first")
    if not lima_running():
        return
    proc = run([limactl, "stop", LIMA_INSTANCE], timeout=120)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not stop the machine")


def macos_backend() -> str | None:
    """How attaching works on this Mac: 'lima', 'usbip-macos' or None."""
    if not IS_MACOS:
        return None
    if lima_instance() is not None:
        return "lima"
    if usbip_macos_bin() is not None:
        return "usbip-macos"
    return None


def _lima_run(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    limactl = _limactl_bin()
    if limactl is None:
        raise UsbipError("limactl not found - re-run ./install.sh to set up the VM")
    return run([limactl, "shell", LIMA_INSTANCE, "--"] + args, timeout=timeout)


# Removes the current user's leftover System V semaphores. Some vendor
# scanner drivers (Brother) leave a stuck lock behind when a scan is
# interrupted, which makes every following scan hang forever.
_VM_CLEAR_LOCKS = (
    "for id in $(ipcs -s | awk -v u=\"$USER\" '$3==u {print $2}'); "
    "do ipcrm -s \"$id\" 2>/dev/null; done; "
)


def _lima_attached() -> list[dict]:
    if not lima_running():
        return []  # nothing can be attached while the machine is off
    proc = _lima_run(["sudo", "usbip", "port"], timeout=90)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "cannot list the VM's ports")
    return _parse_ports(proc.stdout)


def _lima_attach(host: str, busid: str, port: int) -> str:
    if not lima_running() and not vm_autostart():
        raise UsbipError(
            "the Linux machine is not running - start it with 'usbipmgr vm start' "
            "or enable automatic start with 'usbipmgr vm autostart on'"
        )
    try:
        _lima_run(["bash", "-c", _VM_CLEAR_LOCKS + "true"], timeout=30)
    except UsbipError:
        pass
    for entry in _lima_attached():
        if entry.get("host") == host and entry.get("busid") == busid:
            return entry["port"]
    proc = _lima_run(["sudo", "usbip", "attach", "-r", host, "-b", busid], timeout=120)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not attach in the VM")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for entry in _lima_attached():
            if entry.get("host") == host and entry.get("busid") == busid:
                return entry["port"]
        time.sleep(0.3)
    return "?"


def _lima_detach(port: str) -> None:
    if not lima_running():
        return  # the machine is off, so nothing is attached
    proc = _lima_run(["sudo", "usbip", "detach", "-p", str(port)], timeout=90)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not detach in the VM")


# --------------------------------------------------------------------------
# macOS: GUI programs inside the VM -> macOS app icons (Launchpad/Spotlight)
# --------------------------------------------------------------------------
_VM_APP_MARKER = "usbipmgr-vm-app"

_VM_APPS_SCRIPT = """\
import configparser, glob, json, os
entries = {}
for directory in ("/usr/share/applications", os.path.expanduser("~/.local/share/applications")):
    for path in sorted(glob.glob(directory + "/*.desktop")):
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            cp.read(path, encoding="utf-8")
        except Exception:
            continue
        if cp.has_section("Desktop Entry"):
            entries[os.path.basename(path)] = cp["Desktop Entry"]  # user entries win
apps = []
for entry in entries.values():
    if entry.get("Type") != "Application":
        continue
    if entry.get("NoDisplay", "").strip().lower() == "true":
        continue
    if entry.get("Terminal", "").strip().lower() == "true":
        continue
    name = entry.get("Name", "").strip()
    exe = entry.get("Exec", "").strip()
    icon = entry.get("Icon", "").strip()
    if name and exe:
        apps.append({"name": name, "exec": exe, "icon": icon})
print(json.dumps(apps))
"""

_VM_ICON_SCRIPT = """\
import base64, glob, os, sys
name = sys.argv[1]
candidates = []
if name.startswith("/"):
    candidates.append(name)
else:
    for size in ("scalable", "512x512", "256x256", "128x128", "64x64", "48x48", "32x32"):
        for ext in (".svg", ".png"):
            candidates.append("/usr/share/icons/hicolor/%s/apps/%s%s" % (size, name, ext))
    candidates += glob.glob("/usr/share/icons/*/*/apps/%s.svg" % name)
    candidates += glob.glob("/usr/share/icons/*/*/apps/%s.png" % name)
    for ext in (".svg", ".png", ".xpm"):
        candidates.append("/usr/share/pixmaps/%s%s" % (name, ext))
for path in candidates:
    if os.path.isfile(path):
        print(path)
        print(base64.b64encode(open(path, "rb").read()).decode())
        break
"""

_LAUNCHER_TEMPLATE = """\
#!/bin/sh
# Generated by usbipmgr - runs "__NAME__" inside the Lima VM and shows its
# window through XQuartz.
LIMA_INSTANCE="usbipmgr"
LIMACTL="__LIMACTL__"
if [ ! -d /Applications/Utilities/XQuartz.app ] && [ ! -d /Applications/XQuartz.app ]; then
  osascript -e 'display alert "XQuartz is required" message "Graphical programs from the Linux machine need XQuartz.\\n\\nInstall it with:\\n\\n  brew install --cask xquartz\\n\\nthen log out and back in, and start this app again." as warning' 2>/dev/null
  exit 1
fi
# ssh needs xauth to set up the X11 tunnel; on macOS it lives in /opt/X11/bin.
PATH="/opt/X11/bin:$PATH"
export PATH
# XQuartz 2.8+ announces its display through launchd; :0 is the fallback.
DISPLAY="$(launchctl getenv DISPLAY 2>/dev/null)"
[ -n "$DISPLAY" ] || DISPLAY=":0"
export DISPLAY
# Don't let XQuartz open its own local xterm when it starts.
defaults write org.xquartz.X11 app_to_run /usr/bin/true 2>/dev/null || true
open -a XQuartz >/dev/null 2>&1 || true
sleep 1
SSH_CONFIG="$HOME/.lima/$LIMA_INSTANCE/ssh.config"
if [ ! -r "$SSH_CONFIG" ]; then
  if [ ! -x "$LIMACTL" ]; then
    for candidate in /opt/homebrew/bin/limactl /usr/local/bin/limactl /opt/local/bin/limactl; do
      if [ -x "$candidate" ]; then LIMACTL="$candidate"; break; fi
    done
  fi
  if [ ! -x "$LIMACTL" ]; then
    osascript -e 'display alert "Lima is not installed" message "Re-run the USBIP Manager installer." as warning' 2>/dev/null
    exit 1
  fi
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  "$LIMACTL" show-ssh --format=config "$LIMA_INSTANCE" > "$TMP/ssh.config" 2>/dev/null || exit 1
  SSH_CONFIG="$TMP/ssh.config"
fi
# No connection multiplexing: X11 forwarding needs a fresh connection.
ssh -F "$SSH_CONFIG" -o ControlMaster=no -o ControlPath=none -X "lima-$LIMA_INSTANCE" __EXEC__
status=$?
# Quit XQuartz when the last program using it has finished.
sleep 1
clients="$(DISPLAY=:0 xlsclients 2>/dev/null)" && [ -z "$clients" ] \
  && osascript -e 'tell application "XQuartz" to quit' >/dev/null 2>&1
exit $status
"""


def _xml_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _clean_exec(exec_line: str) -> str:
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        return ""
    kept = [part for part in parts if not part.startswith("%")]
    return " ".join(shlex.quote(part) for part in kept)


def _safe_app_name(name: str) -> str:
    name = re.sub(r"[/:\\\x00]", "-", name).strip()
    return name[:64]


def _info_plist(name: str) -> str:
    bundle_id = "io.github.usbipmgr.vm." + (re.sub(r"[^A-Za-z0-9]+", "", name).lower() or "app")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>{_xml_escape(name)}</string>
  <key>CFBundleDisplayName</key><string>{_xml_escape(name)}</string>
  <key>CFBundleIdentifier</key><string>{bundle_id}</string>
  <key>CFBundleExecutable</key><string>{_xml_escape(name)}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>appicon</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
</dict>
</plist>
"""


def vm_apps() -> list[dict]:
    """List the graphical applications installed inside the Lima VM."""
    if lima_instance() is None:
        raise UsbipError("no Linux machine found - run ./install.sh first")
    if not lima_running() and not vm_autostart():
        raise UsbipError("the Linux machine is not running - start it with 'usbipmgr vm start'")
    proc = _lima_run(["python3", "-c", _VM_APPS_SCRIPT], timeout=90)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "cannot list apps in the VM")
    try:
        return json.loads(proc.stdout.strip() or "[]")
    except ValueError as exc:
        raise UsbipError(f"unexpected output from the VM: {exc}") from exc


def _vm_icon(icon: str) -> tuple[bytes, str] | None:
    proc = _lima_run(["python3", "-c", _VM_ICON_SCRIPT, icon], timeout=60)
    lines = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or len(lines) < 2:
        return None
    try:
        data = base64.b64decode("".join(lines[1:]))
    except ValueError:
        return None
    return data, os.path.splitext(lines[0].strip())[1].lower()


def _make_icns(data: bytes, suffix: str, dest: Path) -> bool:
    """Convert PNG/SVG icon data to an .icns file (best effort)."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / ("icon" + (suffix or ".png"))
            src.write_bytes(data)
            master = Path(tmp) / "master.png"
            if suffix == ".svg":
                rsvg = shutil.which("rsvg-convert") or "/opt/homebrew/bin/rsvg-convert"
                if not os.access(rsvg, os.X_OK):
                    return False
                result = subprocess.run(
                    [rsvg, "-w", "1024", "-h", "1024", "-o", str(master), str(src)],
                    capture_output=True)
            else:
                result = subprocess.run(
                    ["sips", "-s", "format", "png", "-Z", "1024", str(src), "--out", str(master)],
                    capture_output=True)
            if result.returncode != 0 or not master.exists():
                return False
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            sizes = {
                "icon_16x16.png": 16, "icon_16x16@2x.png": 32,
                "icon_32x32.png": 32, "icon_32x32@2x.png": 64,
                "icon_128x128.png": 128, "icon_128x128@2x.png": 256,
                "icon_256x256.png": 256, "icon_256x256@2x.png": 512,
                "icon_512x512.png": 512, "icon_512x512@2x.png": 1024,
            }
            for filename, size in sizes.items():
                result = subprocess.run(
                    ["sips", "-z", str(size), str(size), str(master),
                     "--out", str(iconset / filename)],
                    capture_output=True)
                if result.returncode != 0:
                    return False
            result = subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(dest)],
                                    capture_output=True)
            return result.returncode == 0 and dest.exists()
    except OSError:
        return False


_SCANNER_PROGRAMS = ("simple-scan", "xsane", "skanlite", "gscan2pdf", "scanimage")


def sync_vm_apps(applications_dir: Path | None = None) -> dict:
    """Create macOS app bundles for the graphical programs in the VM.

    Bundles carry a marker file, so ones whose program is gone from the VM are
    removed on the next sync.
    """
    if lima_instance() is None:
        raise UsbipError("no Linux machine found - run ./install.sh first")
    if not lima_running() and not vm_autostart():
        return {"created": [], "removed": [], "skipped": True}
    apps_dir = applications_dir or (Path.home() / "Applications")
    apps_dir.mkdir(parents=True, exist_ok=True)
    limactl = _limactl_bin() or "limactl"
    created: list[str] = []
    wanted: set[str] = set()
    for app in vm_apps():
        name = _safe_app_name(app.get("name", ""))
        exec_cmd = _clean_exec(app.get("exec", ""))
        if not name or not exec_cmd:
            continue
        if exec_cmd.split()[0] in ("usbipmgr", "usbipmgr-gui"):
            continue  # the manager itself runs on the Mac, not in the VM
        wanted.add(name)
        if exec_cmd.split()[0] in _SCANNER_PROGRAMS:
            # Clear leftover locks from an interrupted scan before starting.
            exec_cmd = _VM_CLEAR_LOCKS + "exec " + exec_cmd
        bundle = apps_dir / f"{name}.app"
        contents = bundle / "Contents"
        (contents / "MacOS").mkdir(parents=True, exist_ok=True)
        (contents / "Resources").mkdir(parents=True, exist_ok=True)
        (contents / "Resources" / _VM_APP_MARKER).write_text("")
        launcher = contents / "MacOS" / name
        launcher.write_text(
            _LAUNCHER_TEMPLATE
            .replace("__NAME__", name)
            .replace("__LIMACTL__", limactl)
            .replace("__EXEC__", shlex.quote(exec_cmd))
        )
        launcher.chmod(0o755)
        (contents / "Info.plist").write_text(_info_plist(name))
        if app.get("icon"):
            icon = _vm_icon(app["icon"])
            if icon:
                _make_icns(icon[0], icon[1], contents / "Resources" / "appicon.icns")
        created.append(name)
    removed: list[str] = []
    for bundle in apps_dir.glob("*.app"):
        if ((bundle / "Contents" / "Resources" / _VM_APP_MARKER).exists()
                and bundle.stem not in wanted):
            shutil.rmtree(bundle, ignore_errors=True)
            removed.append(bundle.stem)
    return {"created": created, "removed": removed}


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, just owned by root
    except OSError:
        return False
    return True


def _macos_attachments() -> list[dict]:
    """Read the attachment records written by the root helper (one per device)."""
    attachments = []
    try:
        files = sorted(_USBIP_MACOS_STATE.glob("attach-*.json"))
    except OSError:
        return []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = data.get("pid")
        if not isinstance(pid, int) or not _pid_alive(pid):
            try:
                path.unlink()  # stale record (the engine is gone)
            except OSError:
                pass
            continue
        attachments.append(
            {
                "port": str(pid),
                "state": "in use",
                "name": data.get("name") or "USB device",
                "id": data.get("id"),
                "host": data.get("host"),
                "busid": data.get("busid"),
            }
        )
    return attachments


def _run_admin(script: str, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run a shell script as root via the standard macOS password dialog."""
    payload = base64.b64encode(script.encode("utf-8")).decode("ascii")
    applescript = (
        'do shell script "echo ' + payload + ' | base64 -d | /bin/sh"'
        " with administrator privileges"
    )
    return run(["osascript", "-e", applescript], timeout=timeout)


def _log_tail(path: str, lines: int = 3) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return " | ".join(text.splitlines()[-lines:])


def _record_key(host: str, port: int, busid: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", f"{host}_{port}_{busid}")


def _macos_attach(host: str, busid: str, port: int) -> str:
    engine = usbip_macos_bin()
    if engine is None:
        raise UsbipError(
            "no attach backend is installed - re-run ./install.sh (Lima VM) "
            "or ./install.sh --native (usbip-macos engine)"
        )
    if not _SAFE_HOST.match(host) or not _SAFE_BUSID.match(busid):
        raise UsbipError("invalid host or busid")
    for entry in _macos_attachments():
        if entry.get("host") == host and entry.get("busid") == busid:
            return entry["port"]
    name, dev_id = "USB device", ""
    try:
        for dev in remote_devices(host, port=port):
            if dev["busid"] == busid:
                name, dev_id = dev["name"], dev["id"]
                break
    except UsbipError:
        pass
    key = _record_key(host, port, busid)
    log_file = str(_USBIP_MACOS_STATE / f"attach-{key}.log")
    record_file = str(_USBIP_MACOS_STATE / f"attach-{key}.json")
    blob = json.dumps(
        {"pid": "__PID__", "host": host, "port": port, "busid": busid,
         "name": name, "id": dev_id}
    )
    prefix, suffix = blob.split('"__PID__"')
    script = (
        f"mkdir -p {_USBIP_MACOS_STATE} && chown {os.getuid()} {_USBIP_MACOS_STATE} "
        f"&& chmod 755 {_USBIP_MACOS_STATE}; "
        f"nohup {shlex.quote(engine)} -r {shlex.quote(host)} -p {int(port)} "
        f"attach --busid {shlex.quote(busid)} >{shlex.quote(log_file)} 2>&1 </dev/null & "
        f'pid=$!; printf \'%s\' {shlex.quote(prefix)} "$pid" {shlex.quote(suffix)} '
        f"> {shlex.quote(record_file)}; "
        f"chmod 644 {shlex.quote(record_file)} {shlex.quote(log_file)} 2>/dev/null; "
        f"sleep 1; kill -0 $pid"
    )
    result = _run_admin(script)
    if result.returncode != 0:
        tail = _log_tail(log_file)
        detail = tail or (result.stderr or result.stdout).strip()
        message = "could not attach via usbip-macos"
        if detail:
            message += f": {detail}"
        raise UsbipError(
            message + " (attaching on macOS needs SIP disabled - see the README)"
        )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for entry in _macos_attachments():
            if entry.get("host") == host and entry.get("busid") == busid:
                return entry["port"]
        time.sleep(0.3)
    raise UsbipError("usbip-macos started but no attachment appeared")


def _macos_detach(port: str) -> None:
    if not port.isdigit():
        raise UsbipError("not a macOS attachment")
    pid = int(port)
    record = None
    for path in _USBIP_MACOS_STATE.glob("attach-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("pid") == pid:
            record = path
            break
    if record is None:
        return  # already gone
    script = f"kill -TERM {pid} 2>/dev/null; rm -f {shlex.quote(str(record))}; true"
    result = _run_admin(script, timeout=120)
    if result.returncode != 0:
        raise UsbipError("could not detach (admin prompt cancelled?)")


# --------------------------------------------------------------------------
# Attached devices:  usbip port  (needs root to see host/busid)
# --------------------------------------------------------------------------
_PORT_RE = re.compile(r"^Port (\d+):\s*(.*)$")
_URL_RE = re.compile(r"usbip://([^:/\s]+):(\d+)/(\S+)")
_VIDPID_RE = re.compile(r"^(.*?)\s*\(([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\)\s*$")


def _parse_ports(text: str) -> list[dict]:
    """Parse the output of ``usbip port``."""
    result: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        match = _PORT_RE.match(line)
        if match:
            current = {
                "port": match.group(1).zfill(2),
                "state": match.group(2).strip(),
                "name": None,
                "id": None,
                "host": None,
                "busid": None,
            }
            result.append(current)
            continue
        if current is None:
            continue
        stripped = line.strip()
        url = _URL_RE.search(stripped)
        if url:
            current["host"] = url.group(1)
            current["busid"] = url.group(3)
            continue
        vid = _VIDPID_RE.match(stripped)
        if vid and current["id"] is None:
            current["name"] = vid.group(1).strip()
            current["id"] = vid.group(2).lower()
    return [p for p in result if p.get("id")]


def attached() -> list[dict]:
    """Return the currently imported (attached) devices."""
    if IS_MACOS:
        backend = macos_backend()
        if backend == "lima":
            return _lima_attached()
        if backend == "usbip-macos":
            return _macos_attachments()
        return []
    proc = run(["usbip", "port"], privileged=True, timeout=15)
    return _parse_ports(proc.stdout)


def attached_for(host: str) -> list[dict]:
    return [p for p in attached() if p.get("host") == host]


# --------------------------------------------------------------------------
# Attach / detach
# --------------------------------------------------------------------------
def vhci_present() -> bool:
    return Path("/sys/devices/platform/vhci_hcd.0").exists()


def ensure_vhci() -> None:
    """Load the vhci-hcd module if it is missing."""
    if IS_MACOS:
        raise UsbipError(
            "macOS has no vhci-hcd: attach goes through the usbip-macos engine "
            "(see the README)"
        )
    if vhci_present():
        return
    run(["modprobe", "vhci-hcd"], privileged=True, timeout=20)
    if not vhci_present():
        raise UsbipError(
            "the vhci-hcd module is not available - install linux-modules-extra "
            "(Debian/Ubuntu) or check your kernel"
        )


def attach(host: str, busid: str, port: int | None = None) -> str:
    """Attach a device. Returns the port number (the PID on macOS)."""
    if IS_MACOS:
        if macos_backend() == "lima":
            return _lima_attach(host, busid, int(port or DEFAULT_PORT))
        return _macos_attach(host, busid, int(port or DEFAULT_PORT))
    for entry in attached():
        if entry.get("host") == host and entry.get("busid") == busid:
            return entry["port"]
    ensure_vhci()
    proc = run(["usbip", "attach", "-r", host, "-b", busid], privileged=True, timeout=40)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not attach")
    # The port shows up in `usbip port` a moment after the command finishes.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for entry in attached():
            if entry.get("host") == host and entry.get("busid") == busid:
                return entry["port"]
        time.sleep(0.3)
    return "?"


def detach(port: str) -> None:
    if IS_MACOS:
        if macos_backend() == "lima":
            return _lima_detach(port)
        return _macos_detach(port)
    proc = run(["usbip", "detach", "-p", str(port)], privileged=True, timeout=20)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not detach")


def detach_server(host: str) -> int:
    """Detach every device of the given host. Returns how many were detached."""
    count = 0
    for port in attached_for(host):
        detach(port["port"])
        count += 1
    return count


# --------------------------------------------------------------------------
# Server status
# --------------------------------------------------------------------------
def server_status(srv: dict) -> dict:
    """Combined server status: reachability, devices, attached ports."""
    host = srv["host"]
    port = int(srv.get("port") or DEFAULT_PORT)
    status: dict = {
        "host": host,
        "online": check_host(host, port),
        "devices": [],
        "attached": [],
        "error": None,
    }
    if status["online"]:
        try:
            status["devices"] = remote_devices(host, port=port)
        except UsbipError as exc:
            status["error"] = str(exc)
    try:
        status["attached"] = attached_for(host)
    except UsbipError as exc:
        status["error"] = status["error"] or str(exc)
    return status


def resolve_busid(srv: dict, explicit: str | None = None) -> str:
    """Pick a busid: explicit -> stored -> already attached -> first remote."""
    if explicit:
        return explicit
    if srv.get("busid"):
        return srv["busid"]
    for entry in attached_for(srv["host"]):
        if entry.get("busid"):
            return entry["busid"]
    devices = remote_devices(srv["host"], port=int(srv.get("port") or DEFAULT_PORT))
    if not devices:
        raise UsbipError(f"{srv['host']} does not export any devices")
    return devices[0]["busid"]
