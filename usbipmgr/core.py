"""Shared usbipmgr logic: configuration + USB/IP operations.

This module depends only on the standard library, so both the CLI and the
GTK4 GUI use it and it runs on any distribution with Python 3.8+.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

APP = "usbipmgr"
DEFAULT_PORT = 3240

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
# Remote device list:  usbip list -r HOST
# --------------------------------------------------------------------------
_DEV_RE = re.compile(r"^\s*(\S+):\s+(.*?)\s+\(([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\)\s*$")


def remote_devices(host: str, timeout: int = 20) -> list[dict]:
    """Return the list of devices exported by the host."""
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
# Attached devices:  usbip port  (needs root to see host/busid)
# --------------------------------------------------------------------------
_PORT_RE = re.compile(r"^Port (\d+):\s*(.*)$")
_URL_RE = re.compile(r"usbip://([^:/\s]+):(\d+)/(\S+)")
_VIDPID_RE = re.compile(r"^(.*?)\s*\(([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\)\s*$")


def attached() -> list[dict]:
    """Return the currently imported (attached) devices."""
    proc = run(["usbip", "port"], privileged=True, timeout=15)
    result: list[dict] = []
    current: dict | None = None
    for line in proc.stdout.splitlines():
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
        text = line.strip()
        url = _URL_RE.search(text)
        if url:
            current["host"] = url.group(1)
            current["busid"] = url.group(3)
            continue
        vid = _VIDPID_RE.match(text)
        if vid and current["id"] is None:
            current["name"] = vid.group(1).strip()
            current["id"] = vid.group(2).lower()
    return [p for p in result if p.get("id")]


def attached_for(host: str) -> list[dict]:
    return [p for p in attached() if p.get("host") == host]


# --------------------------------------------------------------------------
# Attach / detach
# --------------------------------------------------------------------------
def vhci_present() -> bool:
    return Path("/sys/devices/platform/vhci_hcd.0").exists()


def ensure_vhci() -> None:
    """Load the vhci-hcd module if it is missing."""
    if vhci_present():
        return
    run(["modprobe", "vhci-hcd"], privileged=True, timeout=20)
    if not vhci_present():
        raise UsbipError(
            "the vhci-hcd module is not available - install linux-modules-extra "
            "(Debian/Ubuntu) or check your kernel"
        )


def attach(host: str, busid: str) -> str:
    """Attach a device. Returns the port number."""
    for port in attached():
        if port.get("host") == host and port.get("busid") == busid:
            return port["port"]
    ensure_vhci()
    proc = run(["usbip", "attach", "-r", host, "-b", busid], privileged=True, timeout=40)
    if proc.returncode != 0:
        raise UsbipError((proc.stderr or proc.stdout).strip() or "could not attach")
    # The port shows up in `usbip port` a moment after the command finishes.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for port in attached():
            if port.get("host") == host and port.get("busid") == busid:
                return port["port"]
        time.sleep(0.3)
    return "?"


def detach(port: str) -> None:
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
            status["devices"] = remote_devices(host)
        except UsbipError as exc:
            status["error"] = str(exc)
    try:
        status["attached"] = attached_for(host)
    except UsbipError as exc:
        status["error"] = status["error"] or str(exc)
    return status


def resolve_busid(srv: dict, explicit: str | None = None) -> str:
    """Pick a busid: explicit -> stored in config -> first remote device."""
    if explicit:
        return explicit
    if srv.get("busid"):
        return srv["busid"]
    devices = remote_devices(srv["host"])
    if not devices:
        raise UsbipError(f"{srv['host']} does not export any devices")
    return devices[0]["busid"]
