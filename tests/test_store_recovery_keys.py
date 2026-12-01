"""Recovery-key transport only: fake SSH/1Password, never touch a real volume."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

STUB = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
data = sys.stdin.read() if (name == "op" and args[:2] == ["item", "create"]) or (
    name == "ssh" and "cryptsetup" in args) else ""
with open(os.environ["CALLS"], "a") as log:
    log.write(json.dumps([name, args, data]) + "\n")
if name == "ssh":
    if "systemd-cryptenroll" in args:
        print("synthetic-recovery-key")
    elif "cryptsetup" in args:
        assert data == "synthetic-recovery-key", data
    else:
        sys.exit("unexpected remote command")
elif args[:2] == ["vault", "list"]:
    print("[]")
elif args[:2] == ["item", "create"]:
    assert json.loads(data)["fields"][0]["value"] == "synthetic-recovery-key"
    print('{"vault":{"id":"test-vault"},"id":"test-item"}')
elif args[:2] == ["read", "-n"]:
    assert args[2] == "op://test-vault/test-item/password"
    sys.stdout.write("synthetic-recovery-key")
else:
    sys.exit("unexpected op command")
'''


@unittest.skipUnless(shutil.which("jq"), "jq is required")
class StoreRecoveryKeysTests(unittest.TestCase):
    def test_root_defaults_and_explicit_sudo_target(self):
        for target, volumes, destination, prefix in (
            ("devbox", [], "root@devbox", []),
            ("root@devbox", ["root"], "root@devbox", []),
            ("dab@tiny-server", ["root"], "dab@tiny-server", ["sudo", "-n"]),
            ("dab@192.0.2.1", ["root"], "dab@192.0.2.1", ["sudo", "-n"]),
        ):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                work = Path(temporary)
                for name in ("ssh", "op"):
                    stub = work / name
                    stub.write_text(STUB)
                    stub.chmod(0o755)
                calls = work / "calls"
                result = subprocess.run(
                    [str(ROOT / "scripts/store-recovery-keys"), target, *volumes],
                    env={**os.environ, "PATH": f"{work}:{os.environ['PATH']}",
                         "CALLS": str(calls)},
                    capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                events = [json.loads(line) for line in calls.read_text().splitlines()]
                self.assertEqual(events[0][:2], ["op", ["vault", "list"]])
                remote = [args for name, args, data in events if name == "ssh"]
                expected = []
                for volume in volumes or ["root", "home"]:
                    dev = f"/dev/disk/by-designator/{volume}-luks"
                    expected.extend([
                        [destination, *prefix, "systemd-cryptenroll", "--unlock-tpm2-device=auto",
                         "--recovery-key", "--wipe-slot=recovery", dev],
                        [destination, *prefix, "cryptsetup", "open", "--test-passphrase",
                         "--key-file=-", dev],
                    ])
                self.assertEqual(remote, expected)
                items = [(args, json.loads(data)) for name, args, data in events
                         if name == "op" and args[:2] == ["item", "create"]]
                self.assertEqual(len(items), len(remote) // 2)
                label = destination.split("@", 1)[1]
                for volume, (args, item) in zip(volumes or ["root", "home"], items):
                    self.assertEqual(item["title"], f"{label} {volume} LUKS recovery key")
                    self.assertEqual(args[args.index("--tags") + 1], f"luks,{label}")
                    note = item["fields"][1]["value"]
                    self.assertIn(f"for /dev/disk/by-designator/{volume}-luks on {label},", note)
                    self.assertNotIn("@", note)
                self.assertNotIn("synthetic-recovery-key", result.stdout + result.stderr)
                self.assertNotIn("synthetic-recovery-key", json.dumps(remote))


if __name__ == "__main__":
    unittest.main()
