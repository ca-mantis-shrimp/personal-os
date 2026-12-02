"""Per-workload acceptance contracts; no daemon, image build or host /etc writes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_services_access import ROOT, SHARED, ROLE

PREFIX = "/etc/personal-os/configured/"
CONDITION = "ConditionPathExists=" + PREFIX + "%N"
GATES = {
    SHARED: {
        "system/radicale.service", "system/syncthing@.service",
        "system/vdirsyncer.service", "system/vdirsyncer.timer",
        "user/neovim-server.service", "user/otelcol.service",
        "user/syncthing.service", "user/vdirsyncer.service", "user/vdirsyncer.timer",
    },
    ROLE / "mkosi.extra": {"system/jellyfin.service"},
}


def gate_text(tree, unit):
    path = tree / f"usr/lib/systemd/{unit}.d/10-configuration-gate.conf"
    if path.is_symlink():
        path = tree / os.readlink(path).lstrip("/")
    return path.read_text()


class ConfigurationGateTests(unittest.TestCase):
    def test_every_system_and_user_gate_requires_persistent_operator_acceptance(self):
        for tree, units in GATES.items():
            actual = {str(path.relative_to(tree / "usr/lib/systemd")).removesuffix(
                ".d/10-configuration-gate.conf")
                for path in (tree / "usr/lib/systemd").rglob("10-configuration-gate.conf")}
            self.assertEqual(actual, units)
            for unit in units:
                with self.subTest(unit=unit):
                    conditions = [line for line in gate_text(tree, unit).splitlines()
                                  if line.startswith("ConditionPathExists=")]
                    self.assertEqual(conditions, [CONDITION])

    def test_repository_contains_no_acceptance_files_or_automatic_grant(self):
        # Scan tracked source, including every profile and build hook, without
        # traversing build artifacts or Git internals. Docs/tests may describe
        # explicit acceptance; executable image sources may only check the gate.
        paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        for name in filter(None, paths):
            relative = Path(name)
            if relative.parts[0] in {".clearhead", "reference", "mkosi.output"}:
                continue
            with self.subTest(path=name):
                self.assertNotIn("etc/personal-os/configured", name)
                path = ROOT / relative
                if (not path.is_file() or path.is_symlink()
                        or relative.parts[0] == "tests" or path.suffix == ".md"):
                    continue
                text = path.read_bytes()
                self.assertNotIn(b"/run/personal-os/configuration-ready", text)
                if path.name == "10-configuration-gate.conf":
                    text = text.replace(CONDITION.encode(), b"")
                self.assertNotIn(b"personal-os/configured", text)

    def test_neovim_acceptance_warning_preserves_private_listener_blocker(self):
        for name, text in (
                ("gate", gate_text(SHARED, "user/neovim-server.service")),
                ("README", (ROOT / "README.md").read_text())):
            with self.subTest(source=name):
                normalized = " ".join(text.replace("`", "").replace("#", "").split())
                for warning in ("Do not accept neovim-server",
                                "private-listener readiness is not implemented",
                                "unauthenticated nvim RPC", "0.0.0.0:6666",
                                "remote code execution"):
                    self.assertIn(warning, normalized)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze unavailable")
    def test_systemd_expands_conditions_for_instances_and_user_units(self):
        # Exercise the real systemd parser offline. Redirect only the marker root
        # to a temporary directory; never create acceptance files in host /etc.
        for manager, unit in (("system", "syncthing@dab.service"),
                              ("system", "jellyfin.service"),
                              ("system", "vdirsyncer.timer"),
                              ("user", "syncthing.service"),
                              ("user", "vdirsyncer.timer")):
            with self.subTest(manager=manager, unit=unit), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "configured"
                root.mkdir()
                units = Path(tmp) / "units"
                units.mkdir()
                tree = ROLE / "mkosi.extra" if unit == "jellyfin.service" else SHARED
                template = "syncthing@.service" if "@" in unit else unit
                condition = gate_text(tree, f"{manager}/{template}").replace(PREFIX, str(root) + "/")
                body = ("[Timer]\nOnBootSec=1h\n" if unit.endswith(".timer") else
                        "[Service]\nExecStart=/bin/true\n")
                (units / template).write_text(condition + body)
                env = dict(os.environ, SYSTEMD_UNIT_PATH=str(units), XDG_RUNTIME_DIR=tmp)
                def check(accepted):
                    result = subprocess.run(["systemd-analyze", "--" + manager, "condition",
                                             "--unit=" + unit], env=env, text=True,
                                            capture_output=True)
                    self.assertEqual(result.returncode, 0 if accepted else 1,
                                     result.stdout + result.stderr)
                    self.assertIn(str(root / unit.rsplit(".", 1)[0]), result.stderr)
                check(False)
                (root / "unrelated").touch()
                (root / unit).touch()  # %N omits the type suffix, unlike %n.
                check(False)
                marker = root / unit.rsplit(".", 1)[0]
                marker.touch()
                check(True)
                marker.unlink()
                check(False)


if __name__ == "__main__":
    unittest.main()
