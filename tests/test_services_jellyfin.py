"""Offline Arch Jellyfin contracts; native startup/GPU checks belong on the host."""
import os
import shlex
import stat
import unittest
import xml.etree.ElementTree as ET

from test_services_access import ROOT, ROLE, SHARED, config, preset_for

TREE = ROLE / "mkosi.extra"
SYSTEM = TREE / "usr/lib/systemd/system"
DROPIN = SYSTEM / "jellyfin.service.d/30-services-jellyfin.conf"
SHARE = TREE / "usr/share/personal-os"


class JellyfinConfigTests(unittest.TestCase):
    def test_native_packages_and_qsv_are_arch_services_only(self):
        packages = {"jellyfin-server", "jellyfin-web", "jellyfin-ffmpeg",
                    "intel-media-driver", "onevpl-intel-gpu"}
        self.assertTrue(packages.issubset(config(ROLE / "mkosi.conf")
                                         ["Content"]["Packages"].split()))
        # Graphical roles already use intel-media-driver; only the service
        # payload (not shared GPU support) must be exclusive to this role.
        for name in ("mini-server", "dev-pod", "sandbox-worker", "desktop", "quieter", "kde"):
            self.assertTrue({"jellyfin-server", "jellyfin-web", "jellyfin-ffmpeg"}.isdisjoint(
                config(ROOT / f"mkosi.profiles/{name}/mkosi.conf")
                                                ["Content"].get("Packages", "").split()))
        self.assertFalse((SYSTEM / "jellyfin.service").exists())  # extend stock unit
        self.assertEqual(preset_for("jellyfin.service"), "enable")
        self.assertEqual((TREE / "usr/lib/sysusers.d/personal-os-jellyfin.conf")
                         .read_text().strip(), "m jellyfin render")

    def test_reuses_both_gates_and_waits_for_media_owner(self):
        gate = SYSTEM / "jellyfin.service.d/10-configuration-gate.conf"
        self.assertTrue(stat.S_ISREG(gate.lstat().st_mode))
        self.assertEqual(gate.read_text(), (SHARED / "usr/lib/systemd/system/"
                                           "radicale.service.d/10-configuration-gate.conf").read_text())
        link = SYSTEM / "jellyfin.service.d/20-storage-gate.conf"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "/usr/share/personal-os/storage-required.conf")
        for key in ("Requires", "After"):
            self.assertIn("personal-os-account.service", config(DROPIN)["Unit"][key].split())

    def test_all_daemon_state_overrides_come_from_usr_not_package_etc(self):
        text = DROPIN.read_text()
        service = config(DROPIN)["Service"]
        self.assertEqual(service["EnvironmentFile"], "")
        self.assertEqual([line for line in text.splitlines() if line.startswith("ExecStart=")],
                         ["ExecStart=", "ExecStart=" + service["ExecStart"]])
        args = shlex.split(service["ExecStart"])
        self.assertEqual(args[0], "/usr/bin/jellyfin")
        for flag, path in (("--datadir", "/srv/storage/jellyfin/data"),
                           ("--cachedir", "/srv/storage/jellyfin/cache"),
                           ("--configdir", "/srv/storage/jellyfin/config"),
                           ("--logdir", "/srv/storage/jellyfin/log"),
                           ("--webdir", "/usr/share/jellyfin/web"),
                           ("--ffmpeg", "/usr/lib/jellyfin-ffmpeg/ffmpeg")):
            self.assertEqual(args[args.index(flag) + 1], path)
        # The first ExecStartPre must run before this directory exists. A leading
        # '-' tolerates absence for pre-start; the main process then uses it.
        self.assertEqual(service["WorkingDirectory"], "-/srv/storage/jellyfin")
        self.assertIn("HOME=/srv/storage/jellyfin/data", service["Environment"])
        self.assertEqual(service["User"], "jellyfin")
        self.assertEqual(service["Group"], "jellyfin")
        for token in ("/var/lib/jellyfin", "/var/cache/jellyfin", "/var/log/jellyfin", "/etc/jellyfin"):
            self.assertNotIn(token, text)

    def test_persistent_writes_exclude_media_and_root(self):
        service = config(DROPIN)["Service"]
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ProtectHome"], "yes")
        self.assertEqual(service["NoNewPrivileges"], "yes")
        self.assertEqual(service["ReadWritePaths"], "-/srv/storage/jellyfin")
        self.assertEqual(service["ReadOnlyPaths"], "/srv/storage/media")
        self.assertEqual(service["PrivateTmp"], "yes")
        self.assertEqual(service["UMask"], "0027")
        self.assertNotIn("PrivateDevices", service)  # render node must remain accessible
        for key in ("StateDirectory", "CacheDirectory", "LogsDirectory"):
            self.assertNotIn(key, service)

    def test_tmpfiles_runs_only_from_gated_unit_and_seeds_without_reset(self):
        path = SHARE / "jellyfin-tmpfiles.conf"
        self.assertFalse((TREE / "usr/lib/tmpfiles.d/jellyfin-tmpfiles.conf").exists())
        self.assertEqual(config(DROPIN)["Service"]["ExecStartPre"],
                         "+/usr/bin/systemd-tmpfiles --create /usr/share/personal-os/jellyfin-tmpfiles.conf")
        rules = [shlex.split(line) for line in path.read_text().splitlines()
                 if line and not line.startswith("#")]
        expected_dirs = {"/srv/storage/jellyfin"} | {
            f"/srv/storage/jellyfin/{name}" for name in ("data", "cache", "config", "log")}
        self.assertEqual({r[1] for r in rules if r[0] == "d"}, expected_dirs | {"/srv/storage/media"})
        for r in rules:
            if r[0] == "d":
                self.assertEqual(r[2:5], ["0755", "dab", "dab"] if r[1].endswith("/media")
                                 else ["0750", "jellyfin", "jellyfin"])
            else:
                self.assertEqual(r, ["C", "/srv/storage/jellyfin/config/network.xml", "0600",
                                     "jellyfin", "jellyfin", "-",
                                     "/usr/share/personal-os/jellyfin-network.xml"])
        self.assertEqual(sum(r[0] == "C" for r in rules), 1)

    def test_network_seed_is_loopback_only_without_discovery_or_dlna(self):
        network = ET.parse(SHARE / "jellyfin-network.xml").getroot()
        self.assertEqual(network.tag, "NetworkConfiguration")
        self.assertEqual([x.text for x in network.findall("LocalNetworkAddresses/string")], ["127.0.0.1"])
        for key, value in (("EnableIPv4", "true"), ("EnableIPv6", "false"),
                           ("InternalHttpPort", "8096"), ("AutoDiscovery", "false"),
                           ("EnableHttps", "false"), ("EnableUPnP", "false")):
            self.assertEqual(network.findtext(key), value)
        self.assertEqual([x.text for x in network.findall("KnownProxies/string")], ["127.0.0.1"])
        # DLNA has been a separate plugin since 10.9; do not install/seed it.
        self.assertFalse(any("dlna" in str(p).lower() for p in TREE.rglob("*")))


if __name__ == "__main__":
    unittest.main()
