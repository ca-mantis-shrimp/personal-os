"""Offline storage contracts; disk commands are faked, never run on host devices."""
import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_services_access import config, preset_for

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "mkosi.profiles/mini-server/mkosi.extra"
SYSTEM = SHARED / "usr/lib/systemd/system"
SCRIPT = SHARED / "usr/bin/personal-os-create-storage"
IDS = ["/dev/disk/by-id/virtio-storage-a", "/dev/disk/by-id/virtio-storage-b"]
DISKS = [Path("/dev/vdb"), Path("/dev/vdc")]


def load_helper(script=SCRIPT):
    # The scripts live in mkosi.extra: a cached .pyc beside them would ship in the image.
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("storage_helper", str(script))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class StorageConfigTests(unittest.TestCase):
    def test_services_installs_assembly_and_creation_tools_only_in_role(self):
        role = config(ROOT / "mkosi.profiles/mini-server-arch/mkosi.conf")
        self.assertIn("mdadm", role["Content"]["Packages"].split())
        base = config(ROOT / "mkosi.conf.d/arch/mkosi.conf")["Content"]["Packages"].split()
        self.assertTrue({"e2fsprogs", "gptfdisk", "util-linux", "python"}.issubset(base))
        self.assertNotIn("mdadm", base)  # no new dev/desktop storage policy

    def test_optional_native_mount_and_bounded_device_wait(self):
        mount = config(SYSTEM / "srv-storage.mount")
        self.assertEqual(mount["Mount"]["What"], "/dev/disk/by-label/personal-storage")
        self.assertEqual(mount["Mount"]["Where"], "/srv/storage")
        self.assertEqual(mount["Mount"]["Type"], "ext4")
        self.assertIn("nofail", mount["Mount"]["Options"].split(","))
        self.assertEqual(mount["Install"]["WantedBy"], "local-fs.target")
        self.assertNotIn("RequiredBy", mount["Install"])
        self.assertEqual(preset_for("srv-storage.mount"), "enable")
        device = SYSTEM / r"dev-disk-by\x2dlabel-personal\x2dstorage.device.d/10-timeout.conf"
        # Allow a slow USB disk plus mdadm's stock 30-second degraded grace.
        self.assertEqual(config(device)["Unit"]["JobTimeoutSec"], "120s")

    def test_stock_degraded_start_timer_is_not_shortened(self):
        self.assertFalse((SYSTEM / "mdadm-last-resort@.timer.d/10-storage-timeout.conf").exists())

    def test_local_monitor_enabled_without_network_notifications(self):
        self.assertEqual(preset_for("mdmonitor.service"), "enable")
        dropin = config(SYSTEM / "mdmonitor.service.d/10-storage-alert.conf")
        self.assertEqual(dropin["Unit"]["DefaultDependencies"], "yes")
        self.assertIn("srv-storage.mount", dropin["Unit"]["After"].split())
        self.assertEqual(dropin["Install"]["WantedBy"], "multi-user.target")
        command = dropin["Service"]["ExecStart"].split()
        self.assertEqual(command, ["/usr/bin/mdadm", "--monitor", "--syslog",
                                  "--config=/dev/null",
                                  "--program=/usr/libexec/personal-os-storage-alert",
                                  "/dev/md/personal-storage"])
        # /dev/null prevents inheriting MAILADDR, even without --scan.
        self.assertNotIn("--scan", command)
        alert = SHARED / "usr/libexec/personal-os-storage-alert"
        self.assertTrue(alert.stat().st_mode & stat.S_IXUSR)

    def test_reusable_mount_guard_and_manual_stub(self):
        guard_path = SHARED / "usr/share/personal-os/storage-required.conf"
        guard = config(guard_path)["Unit"]
        self.assertEqual(guard["RequiresMountsFor"], "/srv/storage")
        self.assertEqual(guard["BindsTo"], "srv-storage.mount")
        self.assertEqual(guard["AssertPathIsMountPoint"], "/srv/storage")
        link = SYSTEM / "personal-os-storage-check.service.d/20-storage-gate.conf"
        self.assertTrue(link.is_symlink())
        # Resolve the image-absolute link in the source overlay, not the host /usr.
        self.assertEqual(os.readlink(link), "/usr/share/personal-os/storage-required.conf")
        stub = config(SYSTEM / "personal-os-storage-check.service")
        self.assertEqual(stub["Service"]["Type"], "oneshot")
        self.assertEqual(stub["Service"]["ExecStart"],
                         "/usr/bin/touch /srv/storage/.personal-os-storage-check")
        self.assertNotIn("Install", stub)
        self.assertNotEqual(preset_for("personal-os-storage-check.service"), "enable")
        self.assertNotIn("personal-os/configured", guard_path.read_text())
        for name in ("radicale.service", "syncthing@.service"):
            self.assertIn("ConditionPathExists=/etc/personal-os/configured/%N",
                          (SYSTEM / f"{name}.d/10-configuration-gate.conf").read_text())

    def test_creation_helper_is_executable_and_never_boot_invoked(self):
        self.assertTrue(SCRIPT.stat().st_mode & stat.S_IXUSR)
        for directory in (SHARED, ROOT / "mkosi.profiles/mini-server-arch/mkosi.extra"):
            for path in (directory / "usr/lib/systemd").rglob("*"):
                if path.is_file() and not path.is_symlink():
                    self.assertNotIn("personal-os-create-storage", path.read_text())


class StorageAlertTests(unittest.TestCase):
    def setUp(self):
        self.helper = load_helper(SHARED / "usr/libexec/personal-os-storage-alert")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.md = root / "sys/md127/md"
        self.md.mkdir(parents=True)
        self.motd = root / "motd.d/70-personal-os-storage"
        for context in (patch.object(self.helper, "SYS_BLOCK", root / "sys"),
                        patch.object(self.helper, "MOTD", self.motd)):
            context.start()
            self.addCleanup(context.stop)
        logging = patch.object(self.helper.subprocess, "run")
        self.log = logging.start()
        self.addCleanup(logging.stop)
        self.state(0)

    def state(self, degraded, state="clean"):
        (self.md / "degraded").write_text(str(degraded))
        (self.md / "array_state").write_text(state)

    def test_degraded_boot_warns_in_journal_and_public_motd(self):
        self.state(1)
        self.helper.alert("DegradedArray", "/dev/md127")
        self.assertIn("WARNING", self.motd.read_text())
        self.assertIn("DegradedArray", self.motd.read_text())
        self.assertEqual(stat.S_IMODE(self.motd.stat().st_mode), 0o644)
        command = self.log.call_args.args[0]
        self.assertIn("--priority=daemon.warning", command)
        self.assertIn("personal-os-storage", command)

    def test_failure_and_disappearance_warn_even_with_stale_healthy_sysfs(self):
        for event in ("Fail", "FailSpare", "DeviceDisappeared"):
            with self.subTest(event=event):
                self.helper.alert(event, "/dev/md127")
                self.assertIn(event, self.motd.read_text())

    def test_healthy_array_has_no_warning_and_test_event_is_not_a_failure(self):
        self.helper.alert("TestMessage", "/dev/md127")
        self.assertFalse(self.motd.exists())
        self.log.assert_not_called()

    def test_recovery_clears_warning_only_when_kernel_confirms_healthy(self):
        self.helper.alert("Fail", "/dev/md127")
        self.state(1)
        self.helper.alert("RebuildFinished", "/dev/md127")
        self.assertTrue(self.motd.exists())
        self.state(0)
        self.helper.alert("SpareActive", "/dev/md127")
        self.assertFalse(self.motd.exists())

    def test_missing_or_inactive_array_is_not_reported_healthy(self):
        self.helper.alert("NewArray", "/dev/md/missing")
        self.assertTrue(self.motd.exists())
        self.state(0, "inactive")
        self.helper.alert("RebuildFinished", "/dev/md127")
        self.assertTrue(self.motd.exists())


class StorageCreationTests(unittest.TestCase):
    def setUp(self):
        self.helper = load_helper()
        self.calls = []
        self.tree = {"blockdevices": [
            {"path": "/dev/vdb", "type": "disk", "ro": False, "mountpoints": [None]},
        ]}
        mapping = {Path(name): disk for name, disk in zip(IDS, DISKS)}
        mapping.update({Path(name + "-part1"): Path(str(disk) + "1")
                        for name, disk in zip(IDS, DISKS)})

        def resolve(path, strict=False):
            return mapping.get(path, path)

        def device_stat(path, *args, **kwargs):
            # Each whole disk has one identity; aliases resolve to the same one.
            node = mapping.get(path, path)
            return SimpleNamespace(st_mode=stat.S_IFBLK | 0o600,
                                   st_rdev=1 if str(node).startswith("/dev/vdb") else 2)

        def run(*args):
            self.calls.append(args)
            if args[0] == "lsblk":
                if "PKNAME" in args:
                    return "vdb\n" if args[-1] == "/dev/vdb1" else "vdc\n"
                return json.dumps(self.tree)
            return ""

        for context in (patch.object(Path, "resolve", resolve),
                        patch.object(Path, "stat", device_stat),
                        patch.object(Path, "exists", return_value=False),
                        patch.object(self.helper.os, "geteuid", return_value=0),
                        patch.object(self.helper, "run", side_effect=run),
                        patch("builtins.print")):
            context.start()
            self.addCleanup(context.stop)

    def provision(self, response=None):
        if response is None:
            response = "ERASE " + " ".join(IDS)
        with patch("builtins.input", return_value=response):
            self.helper.provision(IDS)

    def destructive_calls(self):
        return [call for call in self.calls if call[0] in
                ("wipefs", "sgdisk", "blockdev", "mdadm", "mkfs.ext4")]

    def test_rejects_non_by_id_partition_traversal_and_aliases_before_writes(self):
        for pair in (["/dev/vdb", IDS[1]], [IDS[0] + "-part1", IDS[1]],
                     ["/dev/disk/by-id/../vdb", IDS[1]], [IDS[0], IDS[0]],
                     ["/dev/disk/by-id/", IDS[1]]):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                self.helper.provision(pair)
        self.assertEqual(self.destructive_calls(), [])

    def test_refuses_non_block_and_non_root(self):
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_mode=stat.S_IFREG)), \
                self.assertRaises(ValueError):
            self.helper.provision(IDS)
        with patch.object(self.helper.os, "geteuid", return_value=1000), \
                self.assertRaises(ValueError):
            self.helper.provision(IDS)
        self.assertEqual(self.destructive_calls(), [])

    def test_refuses_mounted_swap_readonly_or_active_holder_disks(self):
        for child in ({"type": "part", "ro": False, "mountpoints": ["/usr"]},
                      {"type": "part", "ro": False, "mountpoints": ["[SWAP]"]},
                      {"type": "part", "ro": True, "mountpoints": [None]},
                      {"type": "raid1", "ro": False, "mountpoints": [None]}):
            self.tree["blockdevices"][0]["children"] = [child]
            with self.subTest(child=child), self.assertRaises(ValueError):
                self.provision()
        self.assertEqual(self.destructive_calls(), [])

    def test_refuses_existing_storage_and_requires_exact_confirmation(self):
        with patch.object(Path, "exists", return_value=True), self.assertRaises(ValueError):
            self.provision()
        for response in ("", "yes", "ERASE", "no"):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.provision(response)
        self.assertEqual(self.destructive_calls(), [])

    def test_checks_again_after_confirmation(self):
        def confirm(prompt):
            self.tree["blockdevices"][0]["mountpoints"] = ["/"]
            return "ERASE " + " ".join(IDS)
        with patch("builtins.input", side_effect=confirm), self.assertRaises(ValueError):
            self.helper.provision(IDS)
        self.assertEqual(self.destructive_calls(), [])

    def test_lsblk_requests_tree_for_recursive_busy_checks_without_name_column(self):
        self.provision()
        inspections = [call for call in self.calls if call[0] == "lsblk" and "--json" in call]
        self.assertTrue(inspections)
        # lsblk emits children[] only with NAME in the output or explicit --tree.
        self.assertTrue(all("--tree" in call for call in inspections))

    def test_explicit_creation_is_gpt_raid1_ext4_and_not_force_or_assume_clean(self):
        self.provision()
        calls = self.destructive_calls()
        for disk in DISKS:
            self.assertIn(("sgdisk", "--clear", "--new=1:0:0", "--typecode=1:fd00", str(disk)), calls)
        md = next(call for call in calls if call[0] == "mdadm")
        self.assertTrue({"--create", "/dev/md/personal-storage", "--metadata=1.2",
                         "--level=1", "--raid-devices=2", "--name=personal-storage",
                         "--homehost=any", "/dev/vdb1", "/dev/vdc1"}.issubset(md))
        self.assertIn(("mkfs.ext4", "-L", "personal-storage", "/dev/md/personal-storage"), calls)
        self.assertNotIn("--force", md)
        self.assertNotIn("--assume-clean", md)
        self.assertFalse(any(call[0] in ("mount", "systemctl") for call in self.calls))


if __name__ == "__main__":
    unittest.main()
