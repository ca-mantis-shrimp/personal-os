"""Offline Syncthing role contracts; no mkosi, downloads or daemon required."""
import os
import shlex
import stat
import unittest

from test_services_access import ROOT, SHARED, config, preset_for

SYSTEM = SHARED / "usr/lib/systemd/system"
DROPIN = SYSTEM / "syncthing@.service.d/30-services-syncthing.conf"


class SyncthingConfigTests(unittest.TestCase):
    def test_native_package_is_services_only(self):
        role = config(ROOT / "mkosi.profiles/mini-server-arch/mkosi.conf")
        self.assertIn("syncthing", role["Content"]["Packages"].split())
        for name in ("dev-pod", "sandbox-worker", "desktop", "quieter", "kde"):
            self.assertNotIn("syncthing", config(ROOT / f"mkosi.profiles/{name}/mkosi.conf")
                             ["Content"].get("Packages", "").split())
        self.assertNotIn("syncthing", config(ROOT / "mkosi.conf.d/arch/mkosi.conf")
                         ["Content"]["Packages"].split())
        # Extend the distro unit, don't replace it or start a user-manager unit.
        self.assertFalse((SYSTEM / "syncthing@.service").exists())

    def test_template_disabled_and_configuration_gate_is_regular(self):
        self.assertEqual(preset_for("syncthing@.service"), "disable")
        gate = SYSTEM / "syncthing@.service.d/10-configuration-gate.conf"
        self.assertTrue(stat.S_ISREG(gate.lstat().st_mode))
        self.assertEqual(gate.read_text(),
                         "[Unit]\nConditionPathExists=/run/personal-os/configuration-ready\n")

    def test_reuses_system_storage_gate_and_account_ordering(self):
        link = SYSTEM / "syncthing@.service.d/20-storage-gate.conf"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "/usr/share/personal-os/storage-required.conf")
        guard = config(SHARED / os.readlink(link).lstrip("/"))["Unit"]
        self.assertEqual(guard["RequiresMountsFor"], "/srv/storage")
        self.assertEqual(guard["BindsTo"], "srv-storage.mount")
        self.assertEqual(guard["AssertPathIsMountPoint"], "/srv/storage")
        unit = config(DROPIN)["Unit"]
        for key in ("Requires", "After"):
            self.assertIn("personal-os-account.service", unit[key].split())

    def test_execstart_replaces_packaged_command_with_mirror_home_and_loopback_gui(self):
        lines = DROPIN.read_text().splitlines()
        starts = [line for line in lines if line.startswith("ExecStart=")]
        command = ("/usr/bin/syncthing serve --no-browser --no-restart --no-upgrade "
                   "--home=/srv/storage/syncthing --gui-address=http://127.0.0.1:8384")
        self.assertEqual(starts, ["ExecStart=", f"ExecStart={command}"])
        args = shlex.split(config(DROPIN)["Service"]["ExecStart"])
        self.assertIn("--home=/srv/storage/syncthing", args)
        self.assertFalse(any(arg.startswith(("--config=", "--data=", "--gui-apikey="))
                             for arg in args))

    def test_only_mirror_workspace_and_home_writable(self):
        unit = config(DROPIN)["Service"]
        self.assertEqual(unit["ProtectSystem"], "strict")
        self.assertEqual(unit["ProtectHome"], "read-only")
        self.assertEqual(unit["NoNewPrivileges"], "yes")
        self.assertEqual(unit["UMask"], "0077")
        paths = [line for line in DROPIN.read_text().splitlines()
                 if line.startswith("ReadWritePaths=")]
        self.assertEqual(paths, ["ReadWritePaths=",
                                "ReadWritePaths=/srv/storage/clearhead /srv/storage/syncthing"])
        for key in ("StateDirectory", "CacheDirectory", "LogsDirectory", "User",
                    "AmbientCapabilities", "ExecStartPre", "ExecStartPost"):
            self.assertNotIn(key, unit)  # no alternate state, privilege or bootstrap helper

    def test_no_pairing_folder_or_discovery_policy_baked_in(self):
        # Identity, API keys and folder/discovery settings are target operations.
        text = DROPIN.read_text().lower()
        for token in ("apikey", "deviceid", "stignore", "discovery", "relay",
                      "configuration-ready", "setcredential"):
            self.assertNotIn(token, text)
        self.assertFalse((SHARED / "usr/share/personal-os/syncthing.xml").exists())


if __name__ == "__main__":
    unittest.main()
