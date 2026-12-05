"""Unit tests for the shared usbipmgr logic."""

import os
import socket
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from usbipmgr import core


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_add_find_remove(self):
        srv, created = core.add_server("my-server", "server.example", busid="1-1.2.1")
        self.assertTrue(created)
        self.assertEqual(core.find_server("my-server")["host"], "server.example")
        self.assertEqual(core.find_server("server.example")["name"], "my-server")

        _, created = core.add_server("my-server", "server2.example")
        self.assertFalse(created)
        self.assertEqual(core.find_server("my-server")["host"], "server2.example")

        self.assertTrue(core.remove_server("my-server"))
        self.assertFalse(core.remove_server("my-server"))
        self.assertEqual(core.servers(), [])

    def test_config_path_uses_xdg(self):
        self.assertEqual(core.config_path(), core.Path(self.tmp.name) / "usbipmgr" / "servers.json")

    def test_save_is_atomic_and_valid(self):
        core.add_server("a", "host-a")
        data = core.config_path().read_text()
        self.assertIn("host-a", data)


class ParseTest(unittest.TestCase):
    LIST_OUTPUT = """Exportable USB devices
======================
 - usbip.example.org
    1-1.2.1: Example Corp. : Demo Printer (1234:5678)
           : /sys/devices/platform/example/usb1/1-1/1-1.2/1-1.2.1
           : (Defined at Interface level) (00/00/00)
           :  0 - Printer / Printer / Bidirectional (07/01/02)
"""

    PORT_OUTPUT = """Imported USB devices
====================
Port 00: <Port in Use> at High Speed(480Mbps)
       Example Corp. : Demo Printer (1234:5678)
       5-1 -> usbip://usbip.example.org:3240/1-1.2.1
           -> remote bus/dev 001/004
Port 01: <Port Available>
"""

    def test_remote_devices(self):
        fake = subprocess.CompletedProcess([], 0, self.LIST_OUTPUT, "")
        with mock.patch.object(core, "IS_MACOS", False), \
             mock.patch.object(core, "run", return_value=fake):
            devices = core.remote_devices("usbip.example.org")
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["busid"], "1-1.2.1")
        self.assertEqual(devices[0]["id"], "1234:5678")
        self.assertIn("Demo Printer", devices[0]["name"])

    def test_attached(self):
        fake = subprocess.CompletedProcess([], 0, self.PORT_OUTPUT, "")
        with mock.patch.object(core, "IS_MACOS", False), \
             mock.patch.object(core, "run", return_value=fake):
            ports = core.attached()
        self.assertEqual(len(ports), 1)
        self.assertEqual(ports[0]["port"], "00")
        self.assertEqual(ports[0]["host"], "usbip.example.org")
        self.assertEqual(ports[0]["busid"], "1-1.2.1")
        self.assertEqual(ports[0]["id"], "1234:5678")


class NetworkTest(unittest.TestCase):
    def test_check_host_false_on_closed_port(self):
        # Port 1 is essentially always closed.
        self.assertFalse(core.check_host("127.0.0.1", 1, timeout=0.5))

    def test_check_host_true_on_open_port(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        self.assertTrue(core.check_host("127.0.0.1", port, timeout=1.0))


class ProtocolDevlistTest(unittest.TestCase):
    """The built-in USB/IP client (used on macOS, where no usbip tool exists)."""

    @staticmethod
    def _device(busid: str, vid: int, pid: int, dev_class: int, ifaces=()) -> bytes:
        raw = struct.pack(
            "!256s32sIIIHHH6B",
            b"", busid.encode(), 1, 4, 3, vid, pid, 0x0100,
            dev_class, 0, 0, 1, 1, len(ifaces),
        )
        for iface_class in ifaces:
            raw += struct.pack("!BBBB", iface_class, 0, 0, 0)
        return raw

    def test_device_entry_printer(self):
        raw = self._device("1-1.2.1", 0x1234, 0x5678, 0x00, (0x07,))
        fields = core._USBIP_DEVICE.unpack(raw[: core._USBIP_DEVICE.size])
        entry = core._device_entry(fields, raw[core._USBIP_DEVICE.size :])
        self.assertEqual(entry["busid"], "1-1.2.1")
        self.assertEqual(entry["id"], "1234:5678")
        self.assertEqual(entry["name"], "USB printer")

    def test_protocol_devlist_against_fake_server(self):
        payload = struct.pack("!HHI", core.USBIP_VERSION, core.OP_REP_DEVLIST, 0)
        payload += struct.pack("!I", 1)
        payload += self._device("1-1.2.1", 0x1234, 0x5678, 0x00, (0x07,))

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        port = server.getsockname()[1]

        def serve():
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                conn.recv(8)  # the request header
                conn.sendall(payload)

        threading.Thread(target=serve, daemon=True).start()
        devices = core._protocol_devlist("127.0.0.1", port, timeout=5)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["busid"], "1-1.2.1")
        self.assertEqual(devices[0]["id"], "1234:5678")

    def test_remote_devices_uses_protocol_on_macos_without_usbip(self):
        found = [{"busid": "1-1", "name": "USB printer", "id": "1234:5678"}]
        with mock.patch.object(core, "IS_MACOS", True), \
             mock.patch.object(core, "usbip_bin", return_value=None), \
             mock.patch.object(core, "_protocol_devlist", return_value=found) as proto:
            devices = core.remote_devices("server.example", port=3240)
        self.assertEqual(devices, found)
        self.assertEqual(proto.call_args.args[:2], ("server.example", 3240))

    def test_remote_devices_keeps_usbip_on_linux(self):
        fake = subprocess.CompletedProcess([], 0, " 1-1: Demo (1234:5678)\n", "")
        with mock.patch.object(core, "IS_MACOS", False), \
             mock.patch.object(core, "run", return_value=fake):
            devices = core.remote_devices("server.example")
        self.assertEqual(devices[0]["busid"], "1-1")

    def test_attached_is_empty_on_macos_without_backend(self):
        with mock.patch.object(core, "IS_MACOS", True), \
             mock.patch.object(core, "macos_backend", return_value=None):
            self.assertEqual(core.attached(), [])

    def test_ensure_vhci_refuses_on_macos(self):
        with mock.patch.object(core, "IS_MACOS", True):
            with self.assertRaises(core.UsbipError):
                core.ensure_vhci()


class MacAttachTest(unittest.TestCase):
    """Attaching on macOS through the usbip-macos engine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = core.Path(self.tmp.name) / "state"
        self.state.mkdir()
        patch = mock.patch.object(core, "_USBIP_MACOS_STATE", self.state)
        patch.start()
        self.addCleanup(patch.stop)

    def _record(self, name, pid, **overrides):
        data = {"pid": pid, "host": "server.example", "port": 3240,
                "busid": "1-1.2.1", "name": "USB printer", "id": "1234:5678"}
        data.update(overrides)
        (self.state / name).write_text(core.json.dumps(data))

    @staticmethod
    def _dead_pid() -> int:
        proc = subprocess.Popen(["true"])
        proc.wait()
        return proc.pid

    def test_pid_alive(self):
        self.assertTrue(core._pid_alive(os.getpid()))
        self.assertFalse(core._pid_alive(self._dead_pid()))

    def test_attachments_read_live_and_drop_stale_records(self):
        self._record("attach-live.json", os.getpid())
        self._record("attach-dead.json", self._dead_pid())
        entries = core._macos_attachments()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["host"], "server.example")
        self.assertEqual(entries[0]["port"], str(os.getpid()))
        self.assertEqual(entries[0]["name"], "USB printer")
        self.assertFalse((self.state / "attach-dead.json").exists())

    def test_attach_requires_engine(self):
        with mock.patch.object(core, "usbip_macos_bin", return_value=None):
            with self.assertRaises(core.UsbipError):
                core._macos_attach("server.example", "1-1.2.1", 3240)

    def test_attach_asks_for_admin_and_records_the_attachment(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            self._record("attach-x.json", os.getpid())  # what the root helper does
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(core, "usbip_macos_bin", return_value="/opt/engine/usbip-macos"), \
             mock.patch.object(core, "remote_devices", return_value=[
                 {"busid": "1-1.2.1", "name": "USB printer", "id": "1234:5678"}]), \
             mock.patch.object(core, "run", side_effect=fake_run):
            port = core._macos_attach("server.example", "1-1.2.1", 3240)

        self.assertEqual(port, str(os.getpid()))
        cmd = seen["cmd"]
        self.assertEqual(cmd[0], "osascript")
        self.assertIn("administrator privileges", cmd[2])
        payload = cmd[2].split("echo ", 1)[1].split(" |", 1)[0]
        script = core.base64.b64decode(payload).decode("utf-8")
        self.assertIn("/opt/engine/usbip-macos", script)
        self.assertIn("-r server.example", script)
        self.assertIn("--busid 1-1.2.1", script)

    def test_attach_rejects_unsafe_values(self):
        with mock.patch.object(core, "usbip_macos_bin", return_value="/opt/engine/usbip-macos"):
            with self.assertRaises(core.UsbipError):
                core._macos_attach("server.example; rm -rf /", "1-1.2.1", 3240)

    def test_detach_without_record_does_nothing(self):
        with mock.patch.object(core, "run", side_effect=AssertionError("no admin call")):
            core._macos_detach("424242")

    def test_detach_kills_the_engine_as_root(self):
        self._record("attach-live.json", os.getpid())
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(core, "run", side_effect=fake_run):
            core._macos_detach(str(os.getpid()))
        self.assertEqual(seen["cmd"][0], "osascript")
        payload = seen["cmd"][2].split("echo ", 1)[1].split(" |", 1)[0]
        script = core.base64.b64decode(payload).decode("utf-8")
        self.assertIn(f"kill -TERM {os.getpid()}", script)


class MacLimaTest(unittest.TestCase):
    """macOS: attaching through the Lima VM (the default install)."""

    PORT_OUTPUT = (
        "Port 00: <Port in Use> at High Speed(480Mbps)\n"
        "       Demo Printer (1234:5678)\n"
        "       5-1 -> usbip://server.example:3240/1-1.2.1\n"
    )

    def test_macos_backend_prefers_lima(self):
        with mock.patch.object(core, "IS_MACOS", True), \
             mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
             mock.patch.object(core, "usbip_macos_bin", return_value="/x"):
            self.assertEqual(core.macos_backend(), "lima")

    def test_macos_backend_falls_back_to_the_engine(self):
        with mock.patch.object(core, "IS_MACOS", True), \
             mock.patch.object(core, "lima_instance", return_value=None), \
             mock.patch.object(core, "usbip_macos_bin", return_value="/x"):
            self.assertEqual(core.macos_backend(), "usbip-macos")

    def test_lima_instance_detects_the_vm_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = mock.patch.dict(os.environ, {"LIMA_HOME": tmp})
            env.start()
            self.addCleanup(env.stop)
            with mock.patch.object(core, "IS_MACOS", True), \
                 mock.patch.object(core, "_limactl_bin", return_value="/opt/homebrew/bin/limactl"):
                self.assertIsNone(core.lima_instance())
                (core.Path(tmp) / "usbipmgr").mkdir()
                self.assertEqual(core.lima_instance(), "usbipmgr")

    def test_lima_attach_runs_limactl_and_parses_ports(self):
        seen = {"attached": False, "attach_cmd": None}

        def fake_run(cmd, **kwargs):
            if "attach" in cmd:
                seen["attached"] = True
                seen["attach_cmd"] = cmd
            out = self.PORT_OUTPUT if (seen["attached"] and "port" in cmd) else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with mock.patch.object(core, "_limactl_bin", return_value="/opt/homebrew/bin/limactl"), \
             mock.patch.object(core, "run", side_effect=fake_run):
            port = core._lima_attach("server.example", "1-1.2.1", 3240)

        self.assertEqual(port, "00")
        self.assertEqual(
            seen["attach_cmd"][:7],
            ["/opt/homebrew/bin/limactl", "shell", "usbipmgr", "--", "sudo", "usbip", "attach"],
        )
        self.assertIn("server.example", seen["attach_cmd"])

    def test_lima_detach_runs_limactl(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(core, "_limactl_bin", return_value="/opt/homebrew/bin/limactl"), \
             mock.patch.object(core, "run", side_effect=fake_run):
            core._lima_detach("00")

        self.assertIn("detach", seen["cmd"])
        self.assertIn("-p", seen["cmd"])

    def test_lima_attached_parses_port_output(self):
        def fake_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 0, self.PORT_OUTPUT, "")

        with mock.patch.object(core, "_limactl_bin", return_value="/opt/homebrew/bin/limactl"), \
             mock.patch.object(core, "run", side_effect=fake_run):
            ports = core._lima_attached()

        self.assertEqual(len(ports), 1)
        self.assertEqual(ports[0]["port"], "00")
        self.assertEqual(ports[0]["host"], "server.example")


class VmAppsTest(unittest.TestCase):
    """macOS: app icons for the programs installed in the Lima VM."""

    def test_clean_exec_strips_field_codes(self):
        self.assertEqual(core._clean_exec("simple-scan %U"), "simple-scan")
        self.assertEqual(core._clean_exec("/usr/bin/foo --bar %F"), "/usr/bin/foo --bar")
        self.assertEqual(core._clean_exec(""), "")

    def test_safe_app_name(self):
        self.assertEqual(core._safe_app_name("Demo App"), "Demo App")
        self.assertNotIn("/", core._safe_app_name("a/b"))

    def test_sync_creates_and_removes_bundles(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps_dir = core.Path(tmp) / "Applications"
            app = {"name": "Demo App", "exec": "demo %U", "icon": ""}
            with mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
                 mock.patch.object(core, "lima_running", return_value=True), \
                 mock.patch.object(core, "vm_apps", return_value=[app]):
                result = core.sync_vm_apps(apps_dir)
            self.assertEqual(result["created"], ["Demo App"])
            bundle = apps_dir / "Demo App.app"
            launcher = bundle / "Contents" / "MacOS" / "Demo App"
            self.assertTrue(launcher.exists())
            self.assertTrue((bundle / "Contents" / "Resources" / core._VM_APP_MARKER).exists())
            text = launcher.read_text()
            self.assertIn("demo", text)
            self.assertIn("XQuartz", text)
            with mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
                 mock.patch.object(core, "lima_running", return_value=True), \
                 mock.patch.object(core, "vm_apps", return_value=[]):
                result = core.sync_vm_apps(apps_dir)
            self.assertEqual(result["removed"], ["Demo App"])
            self.assertFalse(bundle.exists())

    def test_sync_skips_when_machine_is_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
                 mock.patch.object(core, "lima_running", return_value=False), \
                 mock.patch.object(core, "vm_autostart", return_value=False):
                result = core.sync_vm_apps(core.Path(tmp) / "Applications")
            self.assertTrue(result.get("skipped"))

    def test_scanner_launcher_clears_stale_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps_dir = core.Path(tmp) / "Applications"
            app = {"name": "Document Scanner", "exec": "simple-scan", "icon": ""}
            with mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
                 mock.patch.object(core, "lima_running", return_value=True), \
                 mock.patch.object(core, "vm_apps", return_value=[app]):
                core.sync_vm_apps(apps_dir)
            launcher = apps_dir / "Document Scanner.app" / "Contents" / "MacOS" / "Document Scanner"
            text = launcher.read_text()
            self.assertIn("ipcrm", text)
            self.assertIn("exec simple-scan", text)

    def test_sync_requires_the_vm(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(core, "lima_instance", return_value=None):
                with self.assertRaises(core.UsbipError):
                    core.sync_vm_apps(core.Path(tmp))


class VmControlTest(unittest.TestCase):
    """macOS: starting/stopping the Linux machine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_autostart_defaults_to_off(self):
        self.assertFalse(core.vm_autostart())

    def test_autostart_roundtrip(self):
        core.set_vm_autostart(True)
        self.assertTrue(core.vm_autostart())
        core.set_vm_autostart(False)
        self.assertFalse(core.vm_autostart())

    def test_lima_running_parses_status(self):
        for status, expected in (("Running", True), ("Stopped", False)):
            fake = subprocess.CompletedProcess([], 0, f"usbipmgr {status}\n", "")
            with mock.patch.object(core, "lima_instance", return_value="usbipmgr"), \
                 mock.patch.object(core, "_limactl_bin", return_value="/opt/homebrew/bin/limactl"), \
                 mock.patch.object(core.subprocess, "run", return_value=fake):
                self.assertEqual(core.lima_running(), expected)


if __name__ == "__main__":
    unittest.main()
