"""mkosi.postoutput pads the split /usr verity signature for systemd-sysupdate before v263."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "mkosi.postoutput"
SIG = "PersonalOS_1_x86-64.usr-x86-64-verity-sig.89680c7a073949b6862aefa0d792577e.raw"
USR = "PersonalOS_1_x86-64.usr-x86-64.e8d07d4f692da6253c0fdbcfa1525e7f.raw"


class VeritySigPaddingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def run_hook(self):
        return subprocess.run([str(HOOK)], env={**os.environ, "OUTPUTDIR": str(self.out)},
                              capture_output=True, text=True)

    def test_pads_signature_to_partition_size_with_zeros(self):
        payload = b'{"rootHash":"e8d0","signature":"MII"}\n'
        (self.out / SIG).write_bytes(payload)
        (self.out / USR).write_bytes(b"usr data")
        self.assertEqual(self.run_hook().returncode, 0)
        padded = (self.out / SIG).read_bytes()
        self.assertEqual(len(padded), 16384)
        self.assertEqual(padded[:len(payload)], payload)
        self.assertEqual(padded[len(payload):].strip(b"\0"), b"")
        self.assertEqual((self.out / USR).read_bytes(), b"usr data")

    def test_idempotent_and_quiet_without_split_artifacts(self):
        self.assertEqual(self.run_hook().returncode, 0)
        (self.out / SIG).write_bytes(b"{}\n")
        self.run_hook()
        once = (self.out / SIG).read_bytes()
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual((self.out / SIG).read_bytes(), once)

    def test_refuses_a_signature_larger_than_its_partition(self):
        (self.out / SIG).write_bytes(b"x" * 16385)
        self.assertNotEqual(self.run_hook().returncode, 0)


if __name__ == "__main__":
    unittest.main()
