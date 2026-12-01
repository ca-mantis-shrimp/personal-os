"""Runbook safety checks with fake metadata, never a disk write or SSH session."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/services-install.md"


class ServicesInstallTests(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text()

    def test_bounded_runbook_and_aborted_staging_cleanup(self):
        self.assertLess(len(self.text.splitlines()), 120)
        self.assertIn('run `bash`', self.text)
        self.assertIn('returning to fish', self.text)
        self.assertIn('before step 3 finishes', self.text)
        self.assertIn('rm -r -- <printed-path>', self.text)
        self.assertIn('printf \'Private staging directory: %s\\n\' "$work"', self.text)
        self.assertIn('NS-PCNVMEHDE', self.text)
        self.assertIn('931.5G', self.text)
        self.assertIn('homed', self.text)
        self.assertIn('never pick', self.text)
        console = self.text.index('ip -br a', self.text.index('## 5.'))
        self.assertLess(console, self.text.index('ssh "dab@$addr"'))
        self.assertIn('log in as `dab` with the console passphrase', self.text)

    def test_clean_tree_check_aborts_before_build(self):
        guard = next(line for line in self.text.splitlines()
                     if line.startswith('test -z "$(git status --porcelain)"'))
        self.assertLess(self.text.index(guard), self.text.index('git merge --ff-only'))
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            git = work / 'git'
            git.write_text('#!/bin/sh\nprintf "%s" "$STATUS"\n')
            git.chmod(0o755)
            for status in ('', ' M docs/services-install.md', '?? untracked'):
                with self.subTest(status=status):
                    result = subprocess.run(
                        ['bash', '-c', 'set -euo pipefail\n' + guard + '\necho build'],
                        env={**os.environ, 'PATH': f'{work}:{os.environ["PATH"]}',
                             'STATUS': status}, capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode == 0, not status)
                    self.assertEqual('build' in result.stdout, not status)

    def test_disk_metadata_checks_refuse_unsafe_targets(self):
        # Execute the runbook checks before confirmation/dd, not a parallel copy.
        start = self.text.index('lsblk -o PATH,')
        end = self.text.index('read -rp "Type ERASE', start)
        checks = self.text[start:end]
        self.assertLess(end, self.text.index('sudo dd '))
        self.assertIn('&& -b $stick', self.text[:start])
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            lsblk = work / 'lsblk'
            lsblk.write_text('''#!/bin/sh
case "$*" in
  '-o PATH,'*) exit 0 ;;  # display only
  *MOUNTPOINTS*) [ "${FAIL_MOUNTS:-0}" = 0 ] || exit 1
                printf '%s\\n' "$MOUNTS" ;;
  *TRAN*) printf '%s\\n' "$TRAN" ;;
  *RM*) printf '%s\\n' "$RM" ;;
  *) exit 1 ;;
esac
''')
            lsblk.chmod(0o755)
            for transport, removable, mounts, fail, allowed in (
                ('usb', '1', '\n\n', '0', True),
                ('usb', '0', '', '0', False),  # external homed drive
                ('sata', '1', '', '0', False),
                ('', '1', '', '0', False),
                ('usb', '', '', '0', False),
                ('usb', '1', '/home', '0', False),
                ('usb', '1', '\n\n/media/stick\n', '0', False),
                ('usb', '1', '', '1', False),
            ):
                with self.subTest(transport=transport, removable=removable,
                                  mounts=mounts, fail=fail):
                    result = subprocess.run(
                        ['bash', '-c', 'set -euo pipefail\nstick=/dev/fake\n'
                         + checks + '\necho write-approved'],
                        env={**os.environ, 'PATH': f'{work}:{os.environ["PATH"]}',
                             'TRAN': transport, 'RM': removable, 'MOUNTS': mounts,
                             'FAIL_MOUNTS': fail},
                        capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode == 0, allowed, result.stderr)
                    self.assertEqual('write-approved' in result.stdout, allowed)

    def test_credential_glob_is_expanded_by_privileged_shell(self):
        line = next(line for line in self.text.splitlines()
                    if line.startswith('ssh ') and 'rm ' in line)
        remote = shlex.split(line)[2]
        self.assertEqual(shlex.split(remote),
                         ['sudo', 'sh', '-c', 'rm -v /boot/loader/credentials/*.cred'])
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            sudo = work / 'sudo'
            sudo.write_text('#!/bin/sh\nexec "$@"\n')
            sudo.chmod(0o755)
            credentials = work / 'credentials'
            credentials.mkdir()
            for name in ('personal-os.account.json.cred',
                         'personal-os.console-password.hash.cred'):
                (credentials / name).write_text('synthetic')
            keep = credentials / 'keep.txt'
            keep.touch()
            result = subprocess.run(
                ['sh', '-c', remote.replace('/boot/loader/credentials', str(credentials))],
                env={**os.environ, 'PATH': f'{work}:{os.environ["PATH"]}'},
                capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(credentials.iterdir()), [keep])


if __name__ == '__main__':
    unittest.main()
