"""Runbook safety checks with fake metadata, never a disk write or SSH session."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/services-install.md"
SCRIPT = ROOT / "scripts/services-stick"


class ServicesInstallTests(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text()

    def test_bounded_runbook(self):
        self.assertLess(len(self.text.splitlines()), 120)
        self.assertIn('run `bash`', self.text)
        self.assertIn('returning to fish', self.text)
        self.assertIn('scripts/services-stick "$raw" /dev/disk/by-id/', self.text)
        self.assertIn('NS-PCNVMEHDE', self.text)
        self.assertIn('931.5G', self.text)
        self.assertIn('never pick', self.text)
        console = self.text.index('ip -br a', self.text.index('## 4.'))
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

    def run_script(self, body, work, **env):
        """Source scripts/services-stick in bash with fakes from work first on PATH."""
        return subprocess.run(
            ['bash', '-c', f'source {shlex.quote(str(SCRIPT))}\n' + body],
            env={**os.environ, 'PATH': f'{work}:{os.environ["PATH"]}', 'HOME': str(work),
                 **env}, capture_output=True, text=True, timeout=5)

    def fake(self, work, name, body):
        path = work / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)

    def fake_lsblk(self, work):
        self.fake(work, 'lsblk', '''case "$*" in
  '-o PATH,'*) exit 0 ;;  # display only
  *MOUNTPOINTS*) [ "${FAIL_MOUNTS:-0}" = 0 ] || exit 1
                printf '%s\\n' "$MOUNTS" ;;
  *TRAN*) printf '%s\\n' "$TRAN" ;;
  *RM*) printf '%s\\n' "$RM" ;;
  *) exit 1 ;;
esac
''')

    def test_disk_metadata_checks_refuse_unsafe_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            self.fake_lsblk(work)
            for transport, removable, mounts, fail, allowed in (
                ('usb', '1', '\n\n', '0', True),
                ('usb', '0', '', '0', False),  # the desktop's external NVMe drive
                ('sata', '1', '', '0', False),
                ('', '1', '', '0', False),
                ('usb', '', '', '0', False),
                ('usb', '1', '/home', '0', False),
                ('usb', '1', '\n\n/media/stick\n', '0', False),
                ('usb', '1', '', '1', False),
            ):
                with self.subTest(transport=transport, removable=removable,
                                  mounts=mounts, fail=fail):
                    result = self.run_script(
                        'check_metadata /dev/fake\necho write-approved', work,
                        TRAN=transport, RM=removable, MOUNTS=mounts, FAIL_MOUNTS=fail)
                    self.assertEqual(result.returncode == 0, allowed, result.stderr)
                    self.assertEqual('write-approved' in result.stdout, allowed)

    def test_path_check_refuses_partitions_and_unnamed_disks(self):
        with tempfile.TemporaryDirectory() as temporary:
            for path in ('/dev/sdb', '/dev/disk/by-id/usb-stick-0:0-part1',
                         '/dev/disk/by-id/usb-absent-0:0'):
                with self.subTest(path=path):
                    result = self.run_script(f'check_path {path}\necho ok', Path(temporary))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('ok', result.stdout)

    def test_wrong_confirmation_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / '.local/share/personal-os').mkdir(parents=True)
            image = work / 'image.raw'
            image.touch()
            self.fake_lsblk(work)
            self.fake(work, 'sudo', 'echo "$*" >> "$HOME/sudo.log"\n')
            result = self.run_script(
                'check_path() { :; }\nmake_credentials() { :; }\n'
                f'main {image} /dev/disk/by-id/usb-stick-0:0 <<< "ERASE /dev/sdb"',
                work, TRAN='usb', RM='1', MOUNTS='')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('nothing written', result.stderr)
            self.assertFalse((work / 'sudo.log').exists())
            self.assertEqual(list((work / '.local/share/personal-os').iterdir()), [])

    def test_cleanup_keeps_staging_while_the_esp_stays_mounted(self):
        for umount_ok in (True, False):
            with self.subTest(umount_ok=umount_ok), tempfile.TemporaryDirectory() as temporary:
                work = Path(temporary)
                staging = work / 'staging'
                (staging / 'esp').mkdir(parents=True)
                self.fake(work, 'mountpoint', 'exit 0\n')
                self.fake(work, 'sudo', 'exit 0\n' if umount_ok else 'exit 1\n')
                result = self.run_script(f'work={staging}\ncleanup', work)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(staging.exists(), not umount_ok)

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
