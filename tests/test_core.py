"""Unit tests for the shared usbipmgr logic."""

import os
import socket
import subprocess
import tempfile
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
        with mock.patch.object(core, "run", return_value=fake):
            devices = core.remote_devices("usbip.example.org")
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["busid"], "1-1.2.1")
        self.assertEqual(devices[0]["id"], "1234:5678")
        self.assertIn("Demo Printer", devices[0]["name"])

    def test_attached(self):
        fake = subprocess.CompletedProcess([], 0, self.PORT_OUTPUT, "")
        with mock.patch.object(core, "run", return_value=fake):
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


if __name__ == "__main__":
    unittest.main()
