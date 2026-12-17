import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRUNE = ROOT / "scripts/prune-staged-images"


class PruneStagedImagesTests(unittest.TestCase):
    """An update leaves a 2 GB copy of its image; only the newest may stay."""

    def prune(self, *names):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in names:
                (root / name).mkdir()
                (root / name / "image.raw").write_text("x")
            # As services-update runs it on the node: the script on stdin.
            with PRUNE.open() as script:
                subprocess.run(["sh", "-s", "--", directory], stdin=script, check=True)
            return sorted(path.name for path in root.iterdir())

    def test_only_the_newest_copy_stays(self):
        self.assertEqual(
            self.prune("pos-update-20261206051256", "pos-update-20261203064130", "pos-update-20261205184950"),
            ["pos-update-20261206051256"],
        )

    def test_nothing_staged_is_not_an_error(self):
        self.assertEqual(self.prune(), [])

    def test_other_files_are_left_alone(self):
        others = ["pos-update-notes", "pos-updates", "systemd-private-1"]
        self.assertEqual(
            self.prune("pos-update-20261203064130", "pos-update-20261206051256", *others),
            sorted(["pos-update-20261206051256", *others]),
        )

    def test_both_update_scripts_prune_before_they_copy(self):
        for name in ("services-update", "devpod-update"):
            text = (ROOT / "scripts" / name).read_text()
            self.assertIn("scripts/prune-staged-images", text, name)
            self.assertLess(text.index("scripts/prune-staged-images"), text.index("\nscp " if name == "services-update" else "scp -q"), name)


if __name__ == "__main__":
    unittest.main()
