"""Hub HTTP backends stay local; tailnet HTTPS exposure is an install-time proxy.

This covers Radicale HTTP and Syncthing GUI/REST, not Syncthing peer transport
or the separate SSH access policy. Extend this contract when adding a hub.
"""
import shlex
import unittest

from test_services_access import SHARED, config

SYSTEM = SHARED / "usr/lib/systemd/system"


class HubLoopbackTests(unittest.TestCase):
    def test_radicale_http_listens_only_on_ipv4_and_ipv6_loopback(self):
        hosts = config(SHARED / "usr/share/personal-os/radicale.conf")["server"]["hosts"]
        self.assertEqual([host.strip() for host in hosts.split(",")],
                         ["127.0.0.1:5232", "[::1]:5232"])

    def test_syncthing_gui_and_rest_listen_only_on_ipv4_loopback(self):
        dropin = SYSTEM / "syncthing@.service.d/30-services-syncthing.conf"
        args = shlex.split(config(dropin)["Service"]["ExecStart"])
        self.assertEqual([arg for arg in args if arg.startswith("--gui-address")],
                         ["--gui-address=http://127.0.0.1:8384"])


if __name__ == "__main__":
    unittest.main()
