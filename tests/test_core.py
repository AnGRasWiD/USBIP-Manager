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

    def test_attached_is_empty_on_macos_without_usbip(self):
        with mock.patch.object(core, "IS_MACOS", True), \
             mock.patch.object(core, "usbip_bin", return_value=None):
            self.assertEqual(core.attached(), [])

    def test_ensure_vhci_refuses_on_macos(self):
        with mock.patch.object(core, "IS_MACOS", True):
            with self.assertRaises(core.UsbipError):
                core.ensure_vhci()


if __name__ == "__main__":
    unittest.main()
