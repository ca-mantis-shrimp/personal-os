"""Shared device sync: stubbed failure paths and real local Git states."""
import os
import shlex
import socket
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_services_sync import ROOT, load

SYNC = ROOT / "mkosi.extra/usr/libexec/personal-os-workspace-sync"
WORK = "/srv/storage/clearhead"
GIT = ["/usr/bin/git", "-C", WORK, "-c",
       "merge.clearhead-actions.driver=/usr/bin/clearhead merge-actions %O %A %B"]
STATES = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD",
          "REVERT_HEAD", "sequencer")
# Exact mixed line endings captured from OpenSSH + Git on the host.
SSH_OFFLINE = ("ssh: connect to host 127.0.0.1 port 1: Connection refused\r\n"
               "fatal: Could not read from remote repository.\n\n"
               "Please make sure you have the correct access rights\n"
               "and the repository exists.\n")


def step(*args, status=0, stdout="", stderr=""):
    return (list(args), status, stdout, stderr)


class WorkspaceSyncTests(unittest.TestCase):
    def setUp(self):
        self.sync = load(SYNC, "workspace_sync")
        self.probe = [step("rev-parse", "--is-inside-work-tree", stdout="true\n")]
        self.probe += [step("rev-parse", "--git-path", state, stdout=f".git/{state}\n")
                       for state in STATES]
        self.probe += [step("ls-files", "--unmerged", "-z"),
                       step("symbolic-ref", "--quiet", "HEAD", stdout="refs/heads/main\n")]
        self.clean = [step("add", "--all"), step("diff", "--cached", "--quiet")]
        self.dirty = self.clean[:1] + [step("diff", "--cached", "--quiet", status=1),
            step("commit", "-m", f"chore(workspace): sync {socket.gethostname()}")]
        self.pull = [step("pull", "--no-rebase", "--no-edit", "origin")]
        self.push = [step("push", "--porcelain", "origin", "HEAD")]

    def run_sync(self, steps, options=(), prefix=GIT, exists=()):
        pending = iter(steps)
        def run(command, **kwargs):
            args, status, stdout, stderr = next(pending)
            self.assertEqual(command, prefix + args)
            self.assertEqual(kwargs["env"]["LC_ALL"], "C")
            self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            return subprocess.CompletedProcess(command, status, stdout, stderr)
        with patch.object(self.sync.subprocess, "run", side_effect=run), \
                patch.object(self.sync.shutil, "which", return_value="/usr/bin/clearhead"), \
                patch.object(self.sync.Path, "exists", lambda p: p.name in exists), \
                patch("builtins.print") as log:
            status = self.sync.main([WORK, *options])
        self.assertEqual(list(pending), [], "stopped before expected commands")
        return status, [call.args[0] for call in log.call_args_list]

    def assert_error(self, steps, **kwargs):
        status, log = self.run_sync(steps, **kwargs)
        self.assertNotEqual(status, 0)
        self.assertTrue(any(line.startswith("<3>") for line in log), log)
        return log

    def test_missing_clearhead_refused_without_git_mutation(self):
        with patch.object(self.sync.shutil, "which", return_value=None), \
                patch.object(self.sync.subprocess, "run") as run, patch("builtins.print") as log:
            self.assertNotEqual(self.sync.main([WORK]), 0)
        run.assert_not_called()
        self.assertTrue(log.call_args.args[0].startswith("<3>"))

    def test_default_driver_uses_clearhead_resolved_on_device_path(self):
        with patch.object(self.sync.shutil, "which", return_value="/home/device/.cargo/bin/clearhead"), \
                patch.object(self.sync.subprocess, "run", return_value=subprocess.CompletedProcess([], 128, "", "")) as run, \
                patch("builtins.print"):
            self.sync.main([WORK])
        self.assertIn("merge.clearhead-actions.driver=/home/device/.cargo/bin/clearhead merge-actions %O %A %B",
                      run.call_args.args[0])

    def test_git_error_cannot_impersonate_reserved_offline_exit(self):
        status, log = self.run_sync(self.probe + [step("add", "--all", status=75)], options=("--require-remote",))
        self.assertNotEqual(status, 0)
        self.assertNotEqual(status, 75)
        self.assertTrue(any(line.startswith("<3>") for line in log))

    def test_executable_shared_image_helper(self):
        self.assertTrue(SYNC.stat().st_mode & stat.S_IXUSR)

    def test_clean_and_dirty_snapshot_order(self):
        for snapshot in (self.clean, self.dirty):
            with self.subTest(snapshot=snapshot):
                self.assertEqual(self.run_sync(self.probe + snapshot + self.pull + self.push), (0, []))

    def test_caller_identity_message_and_quoted_driver_on_every_git_call(self):
        clearhead = "/tmp/device tools/clearhead"
        prefix = GIT[:3] + ["-c", f"merge.clearhead-actions.driver={shlex.quote(clearhead)} merge-actions %O %A %B",
                           "-c", "user.name=Calendar sync", "-c", "user.email=calendar@example.invalid"]
        dirty = self.dirty[:-1] + [step("commit", "-m", "chore(calendar): test")]
        self.assertEqual(self.run_sync(self.probe + dirty + self.pull + self.push,
            options=("--clearhead", clearhead, "--name", "Calendar sync", "--email",
                     "calendar@example.invalid", "--message", "chore(calendar): test"), prefix=prefix), (0, []))

    def test_non_worktree_refused(self):
        for status, stdout in ((128, ""), (0, "false\n")):
            log = self.assert_error([step("rev-parse", "--is-inside-work-tree", status=status, stdout=stdout)])
            self.assertTrue(any("git work tree" in line for line in log))

    def test_every_in_progress_state_refused_before_staging(self):
        for index, state in enumerate(STATES):
            with self.subTest(state=state):
                self.assert_error(self.probe[:index + 2], exists=(state,))

    def test_unmerged_index_and_detached_head_refused_before_staging(self):
        self.assert_error(self.probe[:-2] + [step("ls-files", "--unmerged", "-z", stdout="100644 abc 1\tfile\0")])
        self.assert_error(self.probe[:-1] + [step("symbolic-ref", "--quiet", "HEAD", status=1)])

    def test_each_probe_failure_is_error(self):
        for index in range(1, len(self.probe)):
            args = self.probe[index][0]
            with self.subTest(args=args):
                self.assert_error(self.probe[:index] + [step(*args, status=128)])

    def test_snapshot_errors(self):
        for steps in ([step("add", "--all", status=128)],
                      self.clean[:1] + [step("diff", "--cached", "--quiet", status=128)],
                      self.dirty[:-1] + [step(*self.dirty[-1][0], status=1)]):
            self.assert_error(self.probe + steps)

    def test_pull_conflict_lists_files_and_aborts(self):
        log = self.assert_error(self.probe + self.dirty + [
            step("pull", "--no-rebase", "--no-edit", "origin", status=1),
            step("diff", "--name-only", "--diff-filter=U", stdout="charters/a.actions\nnotes.txt\n"),
            step("merge", "--abort")])
        self.assertTrue(any("charters/a.actions notes.txt" in line for line in log))

    def test_failed_abort_and_conflict_listing_are_errors(self):
        self.assert_error(self.probe + self.clean + [
            step("pull", "--no-rebase", "--no-edit", "origin", status=1),
            step("diff", "--name-only", "--diff-filter=U", stdout="notes.txt\n"),
            step("merge", "--abort", status=128)])
        self.assert_error(self.probe + self.clean + [
            step("pull", "--no-rebase", "--no-edit", "origin", status=1),
            step("diff", "--name-only", "--diff-filter=U", status=128)])

    def test_only_exact_connection_failures_are_offline_not_arbitrary_stderr(self):
        offline = [SSH_OFFLINE, SSH_OFFLINE.replace("\r\n", "\n"),
            SSH_OFFLINE.replace("connect to host 127.0.0.1 port 1: Connection refused",
                                "Could not resolve hostname tiny-server: Name or service not known"),
            "fatal: unable to access 'https://example.invalid/hub.git/': Could not resolve host: example.invalid\n"]
        for stderr in offline:
            for options, expected in (((), 0), (("--require-remote",), 75)):
                with self.subTest(stderr=stderr, options=options):
                    status, log = self.run_sync(self.probe + self.dirty + [step(
                        "pull", "--no-rebase", "--no-edit", "origin", status=1, stderr=stderr)], options=options)
                    self.assertEqual(status, expected)
                    self.assertTrue(any(line.startswith("<5>") for line in log))
        errors = ["fatal: repository not found\n", "Permission denied (publickey).\n",
            "error: cannot lock ref: No route to host\n", "remote: Could not resolve hostname tiny-server\n",
            SSH_OFFLINE + "error: cannot update local ref\n",
            "fatal: unable to access 'https://example.invalid/hub.git/': The requested URL returned error: 403\n"]
        for stderr in errors:
            with self.subTest(stderr=stderr):
                self.assert_error(self.probe + self.clean + [step(
                    "pull", "--no-rebase", "--no-edit", "origin", status=128, stderr=stderr),
                    step("diff", "--name-only", "--diff-filter=U")])
        # Output from a merge/driver plus connection-looking stderr is not fetch evidence.
        self.assert_error(self.probe + self.clean + [step(
            "pull", "--no-rebase", "--no-edit", "origin", status=1, stdout="merge failed\n", stderr=SSH_OFFLINE),
            step("diff", "--name-only", "--diff-filter=U")])

    def test_connection_lost_at_push_keeps_local_commits_for_next_run(self):
        status, log = self.run_sync(self.probe + self.dirty + self.pull + [step(
            "push", "--porcelain", "origin", "HEAD", status=128, stderr=SSH_OFFLINE)])
        self.assertEqual(status, 0)
        self.assertTrue(any(line.startswith("<5>") for line in log))

    def test_only_porcelain_non_fast_forward_is_warning(self):
        for reason in ("non-fast-forward", "fetch first"):
            status, log = self.run_sync(self.probe + self.clean + self.pull + [step(
                "push", "--porcelain", "origin", "HEAD", status=1,
                stdout=f"!\tHEAD:refs/heads/main\t[rejected] ({reason})\n")])
            self.assertEqual(status, 0)
            self.assertTrue(any(line.startswith("<4>") and "next cycle" in line for line in log))
        for stdout, stderr in (("", "Permission denied (publickey).\n"),
            ("!\tHEAD:refs/heads/main\t[remote rejected] (hook declined)\n", ""),
            ("", "non-fast-forward in unrelated failure"),
            ("!\tHEAD:refs/heads/main\t[rejected] (fetch first)\n!\tHEAD:refs/heads/other\t[remote rejected] (hook declined)\n", "")):
            self.assert_error(self.probe + self.clean + self.pull + [step(
                "push", "--porcelain", "origin", "HEAD", status=1, stdout=stdout, stderr=stderr)])


class WorkspaceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.sync = load(SYNC, "workspace_real_git")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "work"
        self.env = {**os.environ, "HOME": str(self.root / "empty-home"), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_COUNT": "0"}
        self.git(self.root, "init", "--bare", "-b", "main", str(self.root / "hub.git"))
        self.git(self.root, "clone", str(self.root / "hub.git"), str(self.work))
        self.git(self.work, "config", "user.name", "Clone identity")
        self.git(self.work, "config", "user.email", "clone@example.invalid")
        (self.work / "notes").write_text("initial\n")
        self.git(self.work, "add", "--all")
        self.git(self.work, "commit", "-m", "chore(test): seed")
        self.git(self.work, "push", "-u", "origin", "main")

    def git(self, cwd, *args):
        return subprocess.run(["/usr/bin/git", "-C", str(cwd), *args], env=self.env,
                              capture_output=True, text=True, check=True).stdout

    def run_sync(self, *options):
        with patch.dict(os.environ, self.env), patch("builtins.print"):
            return self.sync.main([str(self.work), "--clearhead", "/usr/bin/clearhead", *options])

    def test_git_option_runs_that_git(self):
        # Termux on the phone has no /usr/bin.
        marker = self.root / "used"
        git = self.root / "git"
        git.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\nexec /usr/bin/git \"$@\"\n")
        git.chmod(0o700)
        self.assertEqual(self.run_sync("--git", str(git)), 0)
        self.assertTrue(marker.exists())

    def test_uses_clone_config_identity_without_writing_home(self):
        (self.work / "notes").write_text("device edit\n")
        self.assertEqual(self.run_sync(), 0)
        self.assertEqual(self.git(self.work, "log", "-1", "--format=%an <%ae>%n%s").splitlines(),
            ["Clone identity <clone@example.invalid>", f"chore(workspace): sync {socket.gethostname()}"])
        self.assertFalse((self.root / "empty-home").exists())

    def test_documented_device_setup_establishes_origin_tracking_before_sync(self):
        self.git(self.work, "config", "--remove-section", "branch.main")
        self.assertNotEqual(self.run_sync(), 0, "pull origin needs a tracking branch")
        device = (ROOT / "docs/services-sync.md").read_text().split(
            "## Device workspace sync", 1)[1].split("## 1.", 1)[0]
        commands = next((block.split("```", 1)[0] for block in device.split("```bash\n")[1:]
                         if block.startswith("git fetch origin\n")), "")
        self.assertTrue(commands, "device setup must document fetching and setting the upstream")
        subprocess.run(["bash", "-ec", commands], cwd=self.work, env=self.env,
                       capture_output=True, text=True, check=True)
        self.assertEqual(self.git(self.work, "rev-parse", "--abbrev-ref", "@{upstream}").strip(),
                         "origin/main")
        self.assertEqual(self.run_sync(), 0)

    def test_real_pull_transport_failure_is_notice_but_auth_failure_is_error(self):
        self.git(self.work, "remote", "set-url", "origin", "dab@tiny-server:/srv/storage/clearhead.git")
        stub = self.root / "ssh"
        (self.work / "notes").write_text("retained while offline\n")
        for diagnostic, expected in ((SSH_OFFLINE.splitlines()[0], 0),
                                     ("dab@tiny-server: Permission denied (publickey).", 1)):
            with self.subTest(diagnostic=diagnostic):
                stub.write_text(f"#!/bin/sh\nprintf '%s\\r\\n' {shlex.quote(diagnostic)} >&2\nexit 255\n")
                stub.chmod(0o700)
                if expected == 0:
                    result = subprocess.run(["/usr/bin/git", "-C", str(self.work), "pull", "origin"],
                        env={**self.env, "GIT_SSH": str(stub), "LC_ALL": "C"}, capture_output=True)
                    self.assertEqual(result.stderr, SSH_OFFLINE.encode())
                with patch.dict(os.environ, {**self.env, "GIT_SSH": str(stub)}), patch("builtins.print") as log:
                    status = self.sync.main([str(self.work), "--clearhead", "/usr/bin/clearhead"])
                self.assertEqual(status, expected)
                priority = "<5>" if expected == 0 else "<3>"
                self.assertTrue(any(call.args[0].startswith(priority) for call in log.call_args_list))
                self.assertEqual(self.git(self.work, "status", "--porcelain"), "")
                self.assertEqual(self.git(self.work, "show", "HEAD:notes"), "retained while offline\n")

    def test_linked_worktree_states_resolved_via_git_path(self):
        linked = self.root / "linked"
        self.git(self.work, "worktree", "add", "-b", "device", str(linked))
        self.work = linked
        before = self.git(linked, "rev-parse", "HEAD")
        for state in STATES:
            with self.subTest(state=state):
                path = Path(self.git(linked, "rev-parse", "--git-path", state).strip())
                path.mkdir() if state in ("rebase-merge", "rebase-apply", "sequencer") else path.write_text(before)
                (linked / "notes").write_text("do not stage\n")
                self.assertNotEqual(self.run_sync(), 0)
                self.assertEqual(self.git(linked, "diff", "--cached"), "")
                self.assertEqual(self.git(linked, "rev-parse", "HEAD"), before)
                path.rmdir() if path.is_dir() else path.unlink()

    def test_detached_and_unmerged_index_do_not_stage_conflict_markers(self):
        self.git(self.work, "checkout", "--detach")
        (self.work / "notes").write_text("do not stage\n")
        self.assertNotEqual(self.run_sync(), 0)
        self.assertEqual(self.git(self.work, "diff", "--cached"), "")
        self.git(self.work, "checkout", "main")
        blob = self.git(self.work, "rev-parse", "HEAD:notes").strip()
        self.git(self.work, "update-index", "--force-remove", "notes")
        self.git(self.work, "update-index", "--add", "--cacheinfo", f"100644,{blob},notes")
        subprocess.run(["/usr/bin/git", "-C", str(self.work), "update-index", "--index-info"],
                       input=f"0 {'0' * 40}\tnotes\n100644 {blob} 1\tnotes\n", text=True, check=True, env=self.env)
        before = self.git(self.work, "ls-files", "--stage")
        self.assertNotEqual(self.run_sync(), 0)
        self.assertEqual(self.git(self.work, "ls-files", "--stage"), before)


if __name__ == "__main__":
    unittest.main()
