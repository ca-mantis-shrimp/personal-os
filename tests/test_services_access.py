"""Services access wiring without mkosi, account commands or a running target."""
import configparser
import fnmatch
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_account import FakeBackend, account, key, password

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "mkosi.profiles/mini-server-arch"
SHARED = ROOT / "mkosi.profiles/mini-server/mkosi.extra"


def config(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read(path)
    return parser


def preset_for(unit):
    # systemd uses the first matching rule, across lexically sorted preset files.
    trees = (ROOT / "mkosi.extra", ROOT / "mkosi.conf.d/arch/mkosi.extra",
             SHARED, ROLE / "mkosi.extra")
    files = [path for tree in trees for path in
             (tree / "usr/lib/systemd/system-preset").glob("*.preset")]
    for path in sorted(files, key=lambda path: path.name):
        for line in path.read_text().splitlines():
            if line.startswith(("enable ", "disable ")):
                action, pattern = line.split()
                if fnmatch.fnmatchcase(unit, pattern):
                    return action
    return None


class ServicesAccessTests(unittest.TestCase):
    def test_services_reuses_account_tree_and_installs_access_packages(self):
        role = config(ROLE / "mkosi.conf")
        self.assertEqual(role["Content"]["ExtraTrees"], "../mini-server/mkosi.extra")
        self.assertTrue({"sudo", "tailscale"}.issubset(
            role["Content"]["Packages"].split()))
        self.assertIn("openssh", config(ROOT / "mkosi.conf.d/arch/mkosi.conf")
                      ["Content"]["Packages"].split())
        self.assertEqual((SHARED / "usr/lib/sysusers.d/mini-server.conf").read_text()
                         .splitlines()[-1], "g wheel 10")

    def test_effective_presets_enable_access_not_workloads(self):
        for unit in ("personal-os-account.service", "sshd.service", "tailscaled.service"):
            with self.subTest(unit=unit):
                self.assertEqual(preset_for(unit), "enable")
        for unit in ("sshd.socket", "shpool.service", "shpool.socket", "radicale.service"):
            with self.subTest(unit=unit):
                self.assertEqual(preset_for(unit), "disable")

    def test_ssh_waits_for_existing_credential_enrollment(self):
        system = SHARED / "usr/lib/systemd/system"
        for unit in ("sshd.service", "sshd@.service"):
            dropin = config(system / f"{unit}.d/10-account-enrollment.conf")
            self.assertIn("personal-os-account.service", dropin["Unit"]["Requires"].split())
            self.assertIn("personal-os-account.service", dropin["Unit"]["After"].split())
        text = (system / "personal-os-account.service").read_text()
        self.assertIn("ExecStart=/usr/libexec/personal-os-account", text)
        for name in ("personal-os.account.json", "personal-os.console-password.hash"):
            # Import decrypts the stub's ESP credentials as well as accepting
            # plaintext SMBIOS credentials. LoadCredential passes ciphertext on.
            self.assertIn(f"ImportCredential={name}\n", text)
        self.assertNotIn("LoadCredential=", text)
        self.assertNotIn("SetCredential=", text)
        self.assertFalse((ROLE / "mkosi.credentials").exists())

    def test_dab_enrollment_and_credential_free_retry_with_fake_backend(self):
        identity = {"version": 1, "username": "dab", "uid": 1000, "gid": 1000,
                    "hostname": "services-access-test", "shell": "/usr/bin/bash",
                    "ssh_public_keys": [key()], "passwordless_sudo": True}
        with tempfile.TemporaryDirectory(prefix="services-account-") as temporary:
            root = Path(temporary)
            for directory in ("etc", "usr", "usr/lib", "var", "var/lib",
                              "var/lib/systemd", "var/lib/systemd/linger"):
                (root / directory).mkdir(mode=0o755)
                (root / directory).chmod(0o755)
            (root / "etc/shadow").write_bytes(b"")
            (root / "etc/shadow").chmod(0o600)
            (root / "usr/lib/os-release").write_text("ID=arch\n")
            (root / "usr/lib/os-release").chmod(0o644)
            backend = FakeBackend(root)
            # Only model file ownership as the runner's UID/GID so this also runs
            # in low-UID sandboxes. Account IDs/commands still use dab:1000:1000;
            # native chown/NSS/PAM/SSH behavior requires the host VM check.
            with patch.object(account.Files, "owner", return_value=(os.getuid(), os.getgid())):
                account.provision(root, json.dumps(identity).encode(), password(), backend,
                                  os.getuid(), os.getgid())
                self.assertEqual((backend.users["dab"].pw_uid, backend.users["dab"].pw_gid),
                                 (1000, 1000))
                self.assertIn("dab", backend.groups["wheel"].gr_mem)
                self.assertEqual((root / "etc/sudoers.d/90-personal-os-account").read_text(),
                                 "dab ALL=(ALL:ALL) NOPASSWD: ALL\n")
                keys = root / "home/dab/.ssh/authorized_keys"
                self.assertEqual(keys.read_text(), identity["ssh_public_keys"][0] + "\n")
                edited_key = key() + "\n"
                keys.write_text(edited_key)
                (root / "etc/shadow").write_text("dab:operator-edited:1:0:99999:7:::\n")
                backend.calls.clear()
                account.provision(root, None, None, backend, os.getuid(), os.getgid())
                self.assertEqual(backend.calls, [])
                self.assertEqual(keys.read_text(), edited_key)
                self.assertIn("operator-edited", (root / "etc/shadow").read_text())
                self.assertFalse((root / "run/personal-os/configuration-ready").exists())

    def test_factory_ssh_is_key_only_and_disallows_root(self):
        policy = SHARED / "usr/share/factory/etc/ssh/sshd_config.d/00-mini-server.conf"
        directives = dict(line.lower().split() for line in policy.read_text().splitlines()
                          if line and not line.startswith("#"))
        self.assertEqual(directives["passwordauthentication"], "no")
        self.assertEqual(directives["kbdinteractiveauthentication"], "no")
        self.assertEqual(directives["permitrootlogin"], "no")
        factory_links = (ROOT / "mkosi.extra/usr/lib/tmpfiles.d/etc.conf").read_text()
        self.assertIn("L /etc/ssh/sshd_config.d\n", factory_links)

    def test_tailscaled_does_not_require_missing_mutable_etc_defaults(self):
        dropin = config(ROOT / "mkosi.conf.d/arch/mkosi.extra/usr/lib/systemd/system/"
                        "tailscaled.service.d/10-no-etc-default.conf")
        self.assertEqual(dropin["Service"]["EnvironmentFile"], "")

    @unittest.skipUnless(shutil.which("sshd") and shutil.which("ssh-keygen"),
                         "sshd and ssh-keygen are required")
    def test_native_sshd_effective_policy_for_operator_and_root(self):
        policy = SHARED / "usr/share/factory/etc/ssh/sshd_config.d/00-mini-server.conf"
        with tempfile.TemporaryDirectory(prefix="services-sshd-") as temporary:
            hostkey = Path(temporary) / "hostkey"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(hostkey)],
                           check=True, capture_output=True, timeout=10)
            for user in ("dab", "root"):
                result = subprocess.run(
                    [shutil.which("sshd"), "-T", "-f", str(policy), "-h", str(hostkey),
                     "-C", f"user={user},host=localhost,addr=127.0.0.1"],
                    check=True, capture_output=True, text=True, timeout=10)
                effective = {name.lower(): value for name, value in
                             (line.split(" ", 1) for line in result.stdout.splitlines())}
                for name in ("passwordauthentication", "kbdinteractiveauthentication", "permitrootlogin"):
                    self.assertEqual(effective[name], "no")
                self.assertEqual(effective["pubkeyauthentication"], "yes")


if __name__ == "__main__":
    unittest.main()
