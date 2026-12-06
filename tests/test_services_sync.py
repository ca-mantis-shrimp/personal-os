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
        self.assertEqual(pin["version"], "v0.7.0")
        self.assertEqual(pin["asset"], "clearhead-x86_64-unknown-linux-gnu.tar.xz")
        self.assertEqual(pin["sha256"], "6674b6ed055c7d5408b5414d8829d84d54965bcdf2c184359abf93923641e941")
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
        self.assertEqual(service["Service"]["ReadWritePaths"].split(),
                         ["/srv/storage/clearhead", "-/srv/storage/clearhead.git",
                          "/srv/storage/vdirsyncer"])
        self.assertEqual(service["Service"]["ProtectHome"], "read-only")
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


# Every invocation supplies the driver and identity without writing git config
# (ProtectHome=read-only). The workspace's .gitattributes selects the driver.
GIT = ["/usr/bin/git", "-C", "/srv/storage/clearhead",
       "-c", "merge.clearhead-actions.driver=/usr/bin/clearhead merge-actions %O %A %B",
       "-c", "user.name=Tiny-server calendar sync",
       "-c", "user.email=calendar-sync@tiny-server"]
COMMIT = ["commit", "-m", "chore(calendar): sync tiny-server workspace"]


def git_step(*args, status=0, stdout="", stderr=""):
    return (GIT + list(args), status, stdout, stderr)


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.cycle = load(CYCLE, "calendar_cycle")
        self.probe = [git_step("rev-parse", "--is-inside-work-tree", stdout="true\n"),
                      git_step("rev-parse", "--verify", "--quiet", "MERGE_HEAD", status=1)]
        self.clean = [git_step("add", "--all"), git_step("diff", "--cached", "--quiet")]
        self.dirty = [git_step("add", "--all"),
                      git_step("diff", "--cached", "--quiet", status=1), git_step(*COMMIT)]
        self.pull = [git_step("pull", "--no-rebase", "--no-edit", "origin")]
        self.calendar = [(VDIR, 0, "", ""), (CLEARHEAD, 0, "", ""), (VDIR, 0, "", "")]
        self.push = [git_step("push", "--porcelain", "origin", "HEAD")]

    def run_cycle(self, steps):
        pending = iter(steps)
        def run(command, **kwargs):
            expected, status, stdout, stderr = next(pending)
            self.assertEqual(command, expected)
            if command[0] == "/usr/bin/git":
                self.assertEqual(kwargs["env"]["LC_ALL"], "C")
                self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            return subprocess.CompletedProcess(command, status, stdout, stderr)
        with patch.object(self.cycle.subprocess, "run", side_effect=run), patch("builtins.print") as log:
            result = self.cycle.main()
        self.assertEqual(list(pending), [], "cycle stopped before expected commands")
        return result, [call.args[0] for call in log.call_args_list]

    def test_leftovers_committed_before_pull_then_calendar_committed_and_pushed(self):
        result, log = self.run_cycle(self.probe + self.dirty + self.pull +
                                     self.calendar + self.dirty + self.push)
        self.assertEqual(result, 0)
        self.assertEqual(log, [])

    def test_clean_cycle_does_not_commit_but_still_pushes_previous_commits(self):
        result, log = self.run_cycle(self.probe + self.clean + self.pull +
                                     self.calendar + self.clean + self.push)
        self.assertEqual(result, 0)
        self.assertEqual(log, [])

    def test_non_worktree_refused_before_staging_or_calendar(self):
        for status, stdout in ((128, ""), (0, "false\n")):
            with self.subTest(status=status):
                result, log = self.run_cycle([
                    git_step("rev-parse", "--is-inside-work-tree", status=status, stdout=stdout)])
                self.assertNotEqual(result, 0)
                self.assertTrue(any(line.startswith("<3>") and "git work tree" in line and
                                    "/srv/storage/clearhead" in line for line in log))

    def test_unfinished_merge_refused_before_staging_or_calendar(self):
        result, log = self.run_cycle(self.probe[:1] + [
            git_step("rev-parse", "--verify", "--quiet", "MERGE_HEAD", stdout="synthetic-head\n")])
        self.assertNotEqual(result, 0)
        self.assertTrue(any(line.startswith("<3>") and "unfinished merge" in line for line in log))

    def test_merge_probe_error_refused_before_staging_or_calendar(self):
        result, log = self.run_cycle(self.probe[:1] + [
            git_step("rev-parse", "--verify", "--quiet", "MERGE_HEAD", status=128)])
        self.assertNotEqual(result, 0)
        self.assertTrue(any(line.startswith("<3>") for line in log))

    def test_staging_diff_and_commit_failures_stop_at_either_checkpoint(self):
        for prefix in (self.probe, self.probe + self.clean + self.pull + self.calendar):
            for steps in (
                [git_step("add", "--all", status=128)],
                [git_step("add", "--all"), git_step("diff", "--cached", "--quiet", status=128)],
                self.dirty[:-1] + [git_step(*COMMIT, status=1)],
            ):
                with self.subTest(prefix=len(prefix), steps=steps):
                    result, log = self.run_cycle(prefix + steps)
                    self.assertNotEqual(result, 0)
                    self.assertTrue(any(line.startswith("<3>") for line in log))

    def test_pull_conflict_names_files_before_aborting_and_never_runs_calendar(self):
        steps = self.probe + self.dirty + [
            git_step("pull", "--no-rebase", "--no-edit", "origin", status=1),
            git_step("diff", "--name-only", "--diff-filter=U", stdout="charters/a.actions\nnotes.txt\n"),
            git_step("merge", "--abort"),
        ]
        result, log = self.run_cycle(steps)
        self.assertNotEqual(result, 0)
        self.assertIn("<3>Git pull conflicts; calendar cycle refused: charters/a.actions notes.txt",
                      log)

    def test_failed_abort_is_an_error_too(self):
        result, log = self.run_cycle(self.probe + self.clean + [
            git_step("pull", "--no-rebase", "--no-edit", "origin", status=1),
            git_step("diff", "--name-only", "--diff-filter=U", stdout="notes.txt\n"),
            git_step("merge", "--abort", status=128),
        ])
        self.assertNotEqual(result, 0)
        self.assertTrue(any(line.startswith("<3>") and "abort" in line for line in log))

    def test_pull_failure_without_conflicts_does_not_abort_or_run_calendar(self):
        for diff_status in (0, 128):
            with self.subTest(diff_status=diff_status):
                result, log = self.run_cycle(self.probe + self.clean + [
                    git_step("pull", "--no-rebase", "--no-edit", "origin", status=128),
                    git_step("diff", "--name-only", "--diff-filter=U", status=diff_status),
                ])
                self.assertNotEqual(result, 0)
                self.assertTrue(any(line.startswith("<3>") and "pull" in line for line in log))

    def test_calendar_conflict_warns_and_still_sends_commits_and_pushes(self):
        calendar = [(VDIR, 0, "", ""), (CLEARHEAD, 2, "", ""), (VDIR, 0, "", "")]
        result, log = self.run_cycle(self.probe + self.clean + self.pull + calendar +
                                     self.dirty + self.push)
        self.assertEqual(result, 0)
        self.assertTrue(any(line.startswith("<4>") and "conflict" in line for line in log))

    def test_calendar_and_transport_failures_stop_before_commit_or_push(self):
        for stages in ([(VDIR, 2, "", "")],
                       [(VDIR, 0, "", ""), (CLEARHEAD, 1, "", "")],
                       [(VDIR, 0, "", ""), (CLEARHEAD, 0, "", ""), (VDIR, 2, "", "")],
                       [(VDIR, 0, "", ""), (CLEARHEAD, 2, "", ""), (VDIR, 3, "", "")]):
            with self.subTest(stages=stages):
                result, _ = self.run_cycle(self.probe + self.clean + self.pull + stages)
                self.assertEqual(result, stages[-1][1])

    def test_only_non_fast_forward_push_rejections_are_warnings(self):
        for reason in ("non-fast-forward", "fetch first"):
            with self.subTest(reason=reason):
                result, log = self.run_cycle(self.probe + self.clean + self.pull +
                    self.calendar + self.dirty + [git_step(
                        "push", "--porcelain", "origin", "HEAD", status=1,
                        stdout=f"To /srv/storage/clearhead.git\n!\tHEAD:refs/heads/main\t[rejected] ({reason})\nDone\n")])
                self.assertEqual(result, 0)
                self.assertTrue(any(line.startswith("<4>") and "next cycle" in line for line in log))

    def test_other_push_errors_are_not_swallowed(self):
        for stdout, stderr in (
            ("", "fatal: '/srv/storage/clearhead.git' does not appear to be a git repository"),
            ("!\tHEAD:refs/heads/main\t[remote rejected] (pre-receive hook declined)\n", ""),
            ("!\tHEAD:refs/heads/main\t[remote rejected] (permission denied)\n", ""),
            ("", "error: non-fast-forward text in an unrelated failure"),
            ("!\tHEAD:refs/heads/main\t[rejected] (fetch first)\n"
             "!\tHEAD:refs/heads/other\t[remote rejected] (hook declined)\n", ""),
        ):
            with self.subTest(stdout=stdout, stderr=stderr):
                result, log = self.run_cycle(self.probe + self.clean + self.pull +
                    self.calendar + self.dirty + [git_step(
                        "push", "--porcelain", "origin", "HEAD", status=1,
                        stdout=stdout, stderr=stderr)])
                self.assertNotEqual(result, 0)
                self.assertTrue(any(line.startswith("<3>") and "push" in line for line in log))


class GitCycleIntegrationTests(unittest.TestCase):
    """Local file-backed repos exercise real merge/porcelain behavior, no daemons."""

    def setUp(self):
        self.cycle = load(CYCLE, "calendar_git_cycle")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        home = self.root / "home"
        home.mkdir()
        self.env = {**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
                    "XDG_CONFIG_HOME": str(home / ".config")}
        self.hub = self.root / "hub.git"
        self.peer = self.root / "peer"
        self.work = self.root / "work"
        self.git(self.root, "init", "--bare", "-b", "main", str(self.hub))
        self.git(self.root, "clone", str(self.hub), str(self.peer))
        (self.peer / "notes.txt").write_text("baseline\n")
        self.commit_peer()
        self.git(self.root, "clone", str(self.hub), str(self.work))
        self.home = home

    def git(self, cwd, *args):
        return subprocess.run(["/usr/bin/git", "-C", str(cwd),
                               "-c", "user.name=Synthetic device",
                               "-c", "user.email=device@example.invalid", *args],
                              env=self.env, check=True, text=True, capture_output=True).stdout

    def commit_peer(self):
        self.git(self.peer, "add", "--all")
        self.git(self.peer, "commit", "-m", "chore(test): edit device workspace")
        self.git(self.peer, "push", "origin", "HEAD")

    def run_cycle(self, calendar_step=lambda command: None, fail_git=None):
        real_run = subprocess.run
        calendar = []
        def run(command, **kwargs):
            if command[0] == "/usr/bin/git":
                if fail_git and command[-len(fail_git):] == fail_git:
                    return subprocess.CompletedProcess(command, 128, "", "synthetic Git failure")
                return real_run(command, **kwargs)
            calendar.append(command)
            calendar_step(command)
            return subprocess.CompletedProcess(command, 0)
        prefix = GIT.copy()
        prefix[2] = str(self.work)
        with patch.object(self.cycle, "GIT", prefix), patch.dict(os.environ, self.env), \
                patch.object(self.cycle.subprocess, "run", side_effect=run), patch("builtins.print") as log:
            status = self.cycle.main()
        self.assertEqual(list(self.home.iterdir()), [], "cycle must not write in dab's home")
        return status, calendar, [call.args[0] for call in log.call_args_list]

    def test_real_pull_preserves_leftovers_and_pushes_calendar_with_fixed_identity(self):
        (self.work / "leftover.txt").write_text("earlier failed cycle\n")
        (self.peer / "device.txt").write_text("device edit\n")
        self.commit_peer()
        def calendar_step(command):
            if command == CLEARHEAD:
                (self.work / "calendar.txt").write_text("calendar edit\n")
        status, calendar, log = self.run_cycle(calendar_step)
        self.assertEqual((status, calendar, log), (0, [VDIR, CLEARHEAD, VDIR], []))
        for name in ("leftover.txt", "device.txt", "calendar.txt"):
            self.assertEqual(self.git(self.hub, "show", f"main:{name}"),
                             (self.work / name).read_text())
        self.assertEqual(self.git(self.hub, "log", "-1", "--format=%an <%ae>%n%s").splitlines(),
                         ["Tiny-server calendar sync <calendar-sync@tiny-server>", COMMIT[-1]])

    def test_missing_hub_is_reported_by_git_before_calendar(self):
        self.hub.rename(self.root / "unavailable-hub.git")
        status, calendar, log = self.run_cycle()
        self.assertNotEqual(status, 0)
        self.assertEqual(calendar, [])
        self.assertTrue(any(line.startswith("<3>Git pull failed") and
                            "does not appear to be a git repository" in line for line in log))
        self.assertFalse(self.hub.exists(), "cycle must not create the missing hub")

    def test_real_merge_conflict_aborts_and_preserves_committed_local_edits(self):
        (self.work / "notes.txt").write_text("local edit\n")
        (self.peer / "notes.txt").write_text("device edit\n")
        self.commit_peer()
        status, calendar, log = self.run_cycle()
        self.assertNotEqual(status, 0)
        self.assertEqual(calendar, [])
        self.assertTrue(any(line.startswith("<3>") and "notes.txt" in line for line in log))
        self.assertFalse((self.work / ".git/MERGE_HEAD").exists())
        self.assertEqual((self.work / "notes.txt").read_text(), "local edit\n")
        self.assertEqual(self.git(self.work, "status", "--porcelain"), "")

    def assert_failed_merge_cleanup_blocks_next_cycle(self, fail_git):
        (self.work / "notes.txt").write_text("local edit\n")
        (self.peer / "notes.txt").write_text("device edit\n")
        self.commit_peer()
        status, calendar, _ = self.run_cycle(fail_git=fail_git)
        self.assertNotEqual(status, 0)
        self.assertEqual(calendar, [])
        self.assertTrue((self.work / ".git/MERGE_HEAD").exists())
        conflicted = (self.work / "notes.txt").read_text()
        self.assertIn("<<<<<<<", conflicted)
        heads = [self.git(self.work, "rev-parse", "HEAD"), self.git(self.hub, "rev-parse", "main")]
        index = self.git(self.work, "ls-files", "--stage")

        status, calendar, log = self.run_cycle()
        self.assertNotEqual(status, 0)
        self.assertEqual(calendar, [])
        self.assertTrue(any("unfinished merge" in line for line in log))
        self.assertTrue((self.work / ".git/MERGE_HEAD").exists())
        self.assertEqual((self.work / "notes.txt").read_text(), conflicted)
        self.assertEqual(self.git(self.work, "ls-files", "--stage"), index)
        self.assertEqual([self.git(self.work, "rev-parse", "HEAD"),
                          self.git(self.hub, "rev-parse", "main")], heads)

    def test_failed_conflict_listing_leaves_merge_that_next_cycle_refuses(self):
        self.assert_failed_merge_cleanup_blocks_next_cycle(
            ["diff", "--name-only", "--diff-filter=U"])

    def test_failed_abort_leaves_merge_that_next_cycle_refuses(self):
        self.assert_failed_merge_cleanup_blocks_next_cycle(["merge", "--abort"])

    def assert_documented_setup_ignores_device_state(self, commands):
        # Existing rules must survive the fresh-install instructions.
        (self.work / ".gitignore").write_text("existing-rule\n")
        (self.work / ".gitattributes").write_text("*.actions merge=clearhead-actions\n")
        subprocess.run(["bash", "-ec", commands], cwd=self.work, check=True,
                       capture_output=True, text=True, env={
                           **self.env, "GIT_AUTHOR_NAME": "Synthetic device",
                           "GIT_AUTHOR_EMAIL": "device@example.invalid",
                           "GIT_COMMITTER_NAME": "Synthetic device",
                           "GIT_COMMITTER_EMAIL": "device@example.invalid"})
        for name in (".clearhead.lock", "config.local.json", "sync/calendar.json", "existing-rule"):
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic per-device state\n")
        (self.work / "workspace.actions").write_text("shareable workspace data\n")
        status, _, _ = self.run_cycle()
        self.assertEqual(status, 0)
        tracked = self.git(self.hub, "ls-tree", "-r", "--name-only", "main").splitlines()
        self.assertIn(".gitignore", tracked)
        self.assertIn(".gitattributes", tracked)
        self.assertIn("workspace.actions", tracked)
        for name in (".clearhead.lock", "config.local.json", "sync/calendar.json", "existing-rule"):
            self.assertNotIn(name, tracked)

    def test_hub_install_instructions_ignore_device_state(self):
        doc = (ROOT / "docs/services-sync.md").read_text()
        device = doc.split("From a **device's existing workspace**", 1)[1]
        commands = device.split("```bash\n", 1)[1].split("git remote add hub", 1)[0]
        self.assert_documented_setup_ignores_device_state(commands)

    def test_vm_seed_instructions_ignore_device_state(self):
        doc = (ROOT / "docs/services-sync.md").read_text()
        seed = doc.split("Seed as dab", 1)[1].split("git add --all", 1)[0]
        commands = "\n".join(line for line in seed.splitlines() if line.startswith("printf "))
        self.assert_documented_setup_ignores_device_state(commands)

    def test_real_push_race_warns_then_next_cycle_merges_and_pushes(self):
        def calendar_step(command):
            if command == CLEARHEAD:
                (self.work / "calendar.txt").write_text("calendar edit\n")
                (self.peer / "device.txt").write_text("concurrent device edit\n")
                self.commit_peer()
        status, _, log = self.run_cycle(calendar_step)
        self.assertEqual(status, 0)
        self.assertTrue(any(line.startswith("<4>") and "next cycle" in line for line in log))
        status, _, log = self.run_cycle()
        self.assertEqual((status, log), (0, []))
        self.assertEqual(self.git(self.hub, "show", "main:calendar.txt"), "calendar edit\n")
        self.assertEqual(self.git(self.hub, "show", "main:device.txt"), "concurrent device edit\n")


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
