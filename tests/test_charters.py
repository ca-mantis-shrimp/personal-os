"""Keep session validation reports out of the planning workspace."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CharterTests(unittest.TestCase):
    def test_desktop_charter_has_no_implementation_run_report(self):
        charter = (ROOT / ".clearhead/charters/desktop.md").read_text()
        self.assertNotIn("### Implementation findings", charter,
                         "Session findings belong in the closing report, not the charter")
        self.assertNotIn(".sandbox/gate", charter)


if __name__ == "__main__":
    unittest.main()
