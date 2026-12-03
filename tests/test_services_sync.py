"""Services calendar contracts. No downloads, secrets, mounts or daemon starts."""
import configparser
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_services_access import ROOT, SHARED, config, preset_for

SYSTEM = SHARED / "usr/lib/systemd/system"
SHARE = SHARED / "usr/share/personal-os"
PIN = ROOT / "packages/clearhead/release.json"
INSTALLER = ROOT / "scripts/install-clearhead.py"
CYCLE = SHARED / "usr/libexec/personal-os-calendar-sync"
VDIR = ["/usr/bin/vdirsyncer", "--config=/usr/share/personal-os/vdirsyncer.conf", "sync", "plans"]
CLEARHEAD = ["/usr/bin/clearhead", "--config=/home/dab/.config/clearhead/config.json", "sync", "calendar"]


def load(path, name):
    # The scripts live in mkosi.extra: a cached .pyc beside them would ship in the image.
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class SyncConfigTests(unittest.TestCase):
    def test_role_installs_native_packages_and_shared_release_recipe(self):
        role = config(ROOT / "mkosi.profiles/mini-server-arch/mkosi.conf")
        self.assertTrue({"radicale", "python-bcrypt", "vdirsyncer", "apache"}.issubset(
            role["Content"]["Packages"].split()))
        self.assertIn("../clearhead", role["Include"]["Include"].split())
        recipe = config(ROOT / "mkosi.profiles/clearhead/mkosi.conf")
        self.assertEqual(recipe["Build"]["WithNetwork"], "yes")
        self.assertIn("install-release", recipe["Content"]["PostInstallationScripts"])
        hook = ROOT / "mkosi.profiles/clearhead/install-release"
        self.assertTrue(hook.stat().st_mode & stat.S_IXUSR)
        self.assertIn('"$SRCDIR/scripts/install-clearhead.py"', hook.read_text())
        self.assertIn('"$BUILDROOT"', hook.read_text())
        # This increment does not enroll any other role into service sync.
        for name in ("dev-pod", "sandbox-worker"):
            self.assertNotIn("vdirsyncer", (ROOT / f"mkosi.profiles/{name}/mkosi.conf").read_text())

    def test_pin_is_exact_and_shared(self):
        pin = json.loads(PIN.read_text())
        self.assertEqual(pin["version"], "v0.6.0")
        self.assertEqual(pin["asset"], "clearhead-x86_64-unknown-linux-gnu.tar.xz")
        self.assertEqual(pin["sha256"], "abc5a3a0997654d6d2cc344d4df904d2ae9629125539e35e62cc26d2ea6a6f82")
        self.assertEqual(pin["repository"], "https://github.com/ClearHeadToDo-Devs/clearhead-core")

    def test_radicale_loopback_bcrypt_mirror_and_runtime_credential(self):
        cfg = config(SHARE / "radicale.conf")
        self.assertEqual(cfg["server"]["hosts"], "127.0.0.1:5232, [::1]:5232")
        self.assertEqual(cfg["auth"]["type"], "htpasswd")
        self.assertEqual(cfg["auth"]["htpasswd_encryption"], "bcrypt")
        self.assertEqual(cfg["rights"]["type"], "owner_only")
        self.assertEqual(cfg["storage"]["filesystem_folder"], "/srv/storage/radicale")
        unit = config(SYSTEM / "radicale.service.d/30-services-sync.conf")["Service"]
        self.assertEqual(unit["LoadCredentialEncrypted"],
                         "radicale.htpasswd:/etc/credstore.encrypted/radicale.htpasswd")
        self.assertIn("--config /usr/share/personal-os/radicale.conf", unit["ExecStart"])
        self.assertIn("--auth-htpasswd-filename=%d/radicale.htpasswd", unit["ExecStart"])
        self.assertEqual(unit["ReadWritePaths"], "/srv/storage/radicale")
        self.assertEqual(unit["StateDirectory"], "")

    def test_radicale_replaces_stock_writable_paths_in_order(self):
        # ConfigParser keeps only the last assignment; inspect the ordered list
        # so an inherited /var/lib/radicale cannot survive StateDirectory reset.
        lines = (SYSTEM / "radicale.service.d/30-services-sync.conf").read_text().splitlines()
        paths = [line.strip() for line in lines
                 if line.strip().startswith("ReadWritePaths=")]
        self.assertEqual(paths, ["ReadWritePaths=", "ReadWritePaths=/srv/storage/radicale"])

    def test_system_vdirsyncer_configuration_gate_is_a_regular_file(self):
        gate = SYSTEM / "vdirsyncer.service.d/10-configuration-gate.conf"
        self.assertTrue(stat.S_ISREG(gate.lstat().st_mode))
        self.assertEqual(gate.read_text(),
                         "[Unit]\nConditionPathExists=/etc/personal-os/configured/%N\n")

    def test_system_units_reuse_both_gates_and_do_not_grant_readiness(self):
        for name in ("radicale", "vdirsyncer"):
            link = SYSTEM / f"{name}.service.d/20-storage-gate.conf"
            self.assertTrue(link.is_symlink())
            self.assertEqual(os.readlink(link), "/usr/share/personal-os/storage-required.conf")
            gate = SYSTEM / f"{name}.service.d/10-configuration-gate.conf"
            if gate.is_symlink():
                gate = SHARED / os.readlink(gate).lstrip("/")
            self.assertIn("ConditionPathExists=/etc/personal-os/configured/%N", gate.read_text())
        service = config(SYSTEM / "vdirsyncer.service")
        self.assertEqual(service["Service"]["User"], "dab")
        self.assertEqual(service["Service"]["Type"], "oneshot")
        self.assertEqual(service["Service"]["ExecStart"], "/usr/libexec/personal-os-calendar-sync")
        self.assertEqual(service["Service"]["WorkingDirectory"], "/srv/storage/clearhead")
        self.assertEqual(service["Service"]["LoadCredentialEncrypted"],
                         "radicale.password:/etc/credstore.encrypted/radicale.password")
        self.assertIn("radicale.service", service["Unit"]["Requires"].split())
        self.assertIn("personal-os-account.service", service["Unit"]["After"].split())
        self.assertNotIn("SuccessExitStatus", service["Service"])
        self.assertTrue(CYCLE.stat().st_mode & stat.S_IXUSR)
        self.assertNotIn("discover", CYCLE.read_text())
        self.assertNotIn("personal-os/configured", CYCLE.read_text())

    def test_timer_is_five_minute_persistent_but_disabled(self):
        timer = config(SYSTEM / "vdirsyncer.timer")
        self.assertEqual(timer["Timer"]["OnCalendar"], "*:0/5")
        self.assertEqual(timer["Timer"]["Persistent"], "true")
        self.assertEqual(timer["Timer"]["Unit"], "vdirsyncer.service")
        self.assertEqual(timer["Install"]["WantedBy"], "timers.target")
        self.assertEqual(preset_for("vdirsyncer.timer"), "disable")
        self.assertEqual(preset_for("radicale.service"), "disable")
        self.assertNotEqual(preset_for("vdirsyncer.service"), "enable")

    def test_transport_is_bidirectional_no_discovery_or_forced_winner(self):
        cfg = config(SHARE / "vdirsyncer.conf")
        self.assertEqual(cfg["general"]["status_path"], '"/srv/storage/vdirsyncer/status/"')
        self.assertEqual(cfg["pair plans"]["collections"], '["from a", "from b"]')
        self.assertNotIn("conflict_resolution", cfg["pair plans"])
        self.assertEqual(cfg["storage plans_local"]["path"], '"/srv/storage/clearhead/plans/"')
        self.assertEqual(cfg["storage plans_radicale"]["url"], '"http://127.0.0.1:5232/dab/"')
        self.assertIn("CREDENTIALS_DIRECTORY", cfg["storage plans_radicale"]["password.fetch"])
        self.assertNotIn("decrypt", cfg["storage plans_radicale"]["password.fetch"])
        self.assertEqual(json.loads((SHARE / "clearhead.json").read_text())["data_dir"],
                         "/srv/storage/clearhead")


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.cycle = load(CYCLE, "calendar_cycle")

    def run_cycle(self, statuses):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, statuses[len(calls) - 1])
        with patch.object(self.cycle.subprocess, "run", side_effect=run), patch("builtins.print") as log:
            result = self.cycle.main()
        return result, calls, log

    def test_three_stages_in_order(self):
        result, calls, log = self.run_cycle([0, 0, 0])
        self.assertEqual(result, 0)
        self.assertEqual(calls, [VDIR, CLEARHEAD, VDIR])
        log.assert_not_called()

    def test_calendar_conflict_warns_and_still_sends_without_failing(self):
        result, calls, log = self.run_cycle([0, 2, 0])
        self.assertEqual(result, 0)
        self.assertEqual(calls, [VDIR, CLEARHEAD, VDIR])
        self.assertTrue(any(str(call.args[0]).startswith("<4>") and "conflict" in str(call.args[0])
                            for call in log.call_args_list))

    def test_transport_exit_two_is_a_failure_not_a_calendar_conflict(self):
        for statuses, count in (([2], 1), ([0, 0, 2], 3), ([0, 2, 3], 3)):
            with self.subTest(statuses=statuses):
                result, calls, _ = self.run_cycle(statuses)
                self.assertEqual(result, statuses[-1])
                self.assertEqual(len(calls), count)

    def test_calendar_fatal_error_stops_before_outbound_sync(self):
        result, calls, _ = self.run_cycle([0, 1])
        self.assertEqual(result, 1)
        self.assertEqual(calls, [VDIR, CLEARHEAD])


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.installer = load(INSTALLER, "clearhead_release")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        pin = self.source / "packages/clearhead/release.json"
        pin.parent.mkdir(parents=True)
        self.pin = json.loads(PIN.read_text())
        self.pin_path = pin
        self.dest = self.root / "image"
        self.dest.mkdir()

    def archive(self, *, symlink=False):
        path = self.root / "fixture.tar.xz"
        with tarfile.open(path, "w:xz") as archive:
            for name, mode in (("release/clearhead", 0o755), ("release/clearhead-lsp", 0o755),
                               ("release/README.md", 0o644)):
                member = tarfile.TarInfo(name)
                member.mode = mode
                data = b"synthetic executable, not run\n"
                member.size = len(data)
                if symlink:
                    member.type = tarfile.SYMTYPE
                    member.linkname = "/outside"
                    member.size = 0
                archive.addfile(member, None if symlink else io.BytesIO(data))
        self.pin["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.pin_path.write_text(json.dumps(self.pin))
        return path.read_bytes()

    def install(self, payload, arch="x86-64"):
        def download(_url, path):
            path.write_bytes(payload)
        self.installer.install(self.source, self.dest, arch, download=download)

    def test_all_executables_installed_not_docs_and_modes_public(self):
        self.install(self.archive())
        self.assertEqual({p.name for p in (self.dest / "usr/bin").iterdir()},
                         {"clearhead", "clearhead-lsp"})
        for path in (self.dest / "usr/bin").iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((self.dest / "usr/bin").stat().st_mode), 0o755)

    def test_digest_mismatch_fails_before_installing_any_executable(self):
        payload = self.archive()
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.install(payload + b"corrupt")
        self.assertFalse((self.dest / "usr/bin").exists())

    def test_non_regular_executable_is_rejected_without_publication(self):
        with self.assertRaises(ValueError):
            self.install(self.archive(symlink=True))
        self.assertFalse((self.dest / "usr/bin").exists())

    def test_wrong_architecture_fails_before_download(self):
        self.archive()
        with patch.object(self.installer, "download") as fetch, self.assertRaises(ValueError):
            self.installer.install(self.source, self.dest, "arm64")
        fetch.assert_not_called()

    def test_fetch_requires_https_even_after_redirect_and_is_bounded(self):
        with patch.object(self.installer.subprocess, "run") as run:
            self.installer.download("https://github.com/example/release", self.root / "archive")
        args = run.call_args.args[0]
        self.assertIn("--fail", args)
        self.assertIn("--location", args)
        for option in ("--proto", "--proto-redir"):
            self.assertEqual(args[args.index(option) + 1], "=https")
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertLessEqual(run.call_args.kwargs["timeout"], 180)


if __name__ == "__main__":
    unittest.main()
