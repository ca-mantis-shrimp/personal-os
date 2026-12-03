"""Offline Arch Jellyfin contracts; native startup/GPU checks belong on the host."""
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from test_services_access import ROOT, ROLE, SHARED, config, preset_for

TREE = ROLE / "mkosi.extra"
SYSTEM = TREE / "usr/lib/systemd/system"
DROPIN = SYSTEM / "jellyfin.service.d/30-services-jellyfin.conf"
SHARE = TREE / "usr/share/personal-os"


class JellyfinConfigTests(unittest.TestCase):
    def test_native_packages_and_qsv_are_arch_services_only(self):
        packages = {"jellyfin-server", "jellyfin-web", "jellyfin-ffmpeg",
                    "intel-media-driver", "vpl-gpu-rt", "linux-firmware"}
        self.assertTrue(packages.issubset(config(ROLE / "mkosi.conf")
                                         ["Content"]["Packages"].split()))
        # Graphical roles already use intel-media-driver; only the service
        # payload (not shared GPU support) must be exclusive to this role.
        for name in ("mini-server", "dev-pod", "sandbox-worker", "desktop", "quieter", "kde"):
            self.assertTrue({"jellyfin-server", "jellyfin-web", "jellyfin-ffmpeg"}.isdisjoint(
                config(ROOT / f"mkosi.profiles/{name}/mkosi.conf")
                                                ["Content"].get("Packages", "").split()))
        self.assertFalse((SYSTEM / "jellyfin.service").exists())  # extend stock unit
        self.assertEqual(preset_for("jellyfin.service"), "enable")
        self.assertEqual((TREE / "usr/lib/sysusers.d/personal-os-jellyfin.conf")
                         .read_text().strip(), "m jellyfin render")

    def test_reuses_both_gates_and_waits_for_media_owner(self):
        gate = SYSTEM / "jellyfin.service.d/10-configuration-gate.conf"
        self.assertTrue(stat.S_ISREG(gate.lstat().st_mode))
        self.assertEqual(gate.read_text(), (SHARED / "usr/lib/systemd/system/"
                                           "radicale.service.d/10-configuration-gate.conf").read_text())
        link = SYSTEM / "jellyfin.service.d/20-storage-gate.conf"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), "/usr/share/personal-os/storage-required.conf")
        for key in ("Requires", "After"):
            self.assertIn("personal-os-account.service", config(DROPIN)["Unit"][key].split())

    def test_all_daemon_state_overrides_come_from_usr_not_package_etc(self):
        text = DROPIN.read_text()
        service = config(DROPIN)["Service"]
        self.assertEqual(service["EnvironmentFile"], "")
        self.assertEqual([line for line in text.splitlines() if line.startswith("ExecStart=")],
                         ["ExecStart=", "ExecStart=" + service["ExecStart"]])
        args = shlex.split(service["ExecStart"])
        self.assertEqual(args[0], "/usr/bin/jellyfin")
        for flag, path in (("--datadir", "/srv/storage/jellyfin/data"),
                           ("--cachedir", "/srv/storage/jellyfin/cache"),
                           ("--configdir", "/srv/storage/jellyfin/config"),
                           ("--logdir", "/srv/storage/jellyfin/log"),
                           ("--webdir", "/usr/share/jellyfin/web"),
                           ("--ffmpeg", "/usr/lib/jellyfin-ffmpeg/ffmpeg")):
            self.assertEqual(args[args.index(flag) + 1], path)
        # The first ExecStartPre must run before this directory exists. A leading
        # '-' tolerates absence for pre-start; the main process then uses it.
        self.assertEqual(service["WorkingDirectory"], "-/srv/storage/jellyfin")
        self.assertIn("HOME=/srv/storage/jellyfin/data", service["Environment"])
        self.assertEqual(service["User"], "jellyfin")
        self.assertEqual(service["Group"], "jellyfin")
        for token in ("/var/lib/jellyfin", "/var/cache/jellyfin", "/var/log/jellyfin", "/etc/jellyfin"):
            self.assertNotIn(token, text)

    def test_persistent_writes_exclude_media_and_root(self):
        service = config(DROPIN)["Service"]
        self.assertEqual(service["ProtectSystem"], "strict")
        self.assertEqual(service["ProtectHome"], "yes")
        self.assertEqual(service["NoNewPrivileges"], "yes")
        self.assertEqual(service["ReadWritePaths"], "-/srv/storage/jellyfin")
        self.assertEqual(service["ReadOnlyPaths"], "/srv/storage/media")
        self.assertEqual(service["PrivateTmp"], "yes")
        self.assertEqual(service["UMask"], "0027")
        self.assertNotIn("PrivateDevices", service)  # render node must remain accessible
        for key in ("StateDirectory", "CacheDirectory", "LogsDirectory"):
            self.assertNotIn(key, service)

    def test_tmpfiles_runs_only_from_gated_unit_and_seeds_without_reset(self):
        path = SHARE / "jellyfin-tmpfiles.conf"
        self.assertFalse((TREE / "usr/lib/tmpfiles.d/jellyfin-tmpfiles.conf").exists())
        self.assertEqual(config(DROPIN)["Service"]["ExecStartPre"],
                         "+/usr/bin/systemd-tmpfiles --create /usr/share/personal-os/jellyfin-tmpfiles.conf")
        rules = [shlex.split(line) for line in path.read_text().splitlines()
                 if line and not line.startswith("#")]
        expected_dirs = {"/srv/storage/jellyfin"} | {
            f"/srv/storage/jellyfin/{name}" for name in ("data", "cache", "config", "log")}
        self.assertEqual({r[1] for r in rules if r[0] == "d"}, expected_dirs | {"/srv/storage/media"})
        for r in rules:
            if r[0] == "d":
                self.assertEqual(r[2:5], [":0755", ":dab", ":dab"] if r[1].endswith("/media")
                                 else ["0750", "jellyfin", "jellyfin"])
            else:
                self.assertEqual(r, ["C", "/srv/storage/jellyfin/config/network.xml", "0600",
                                     "jellyfin", "jellyfin", "-",
                                     "/usr/share/personal-os/jellyfin-network.xml"])
        self.assertEqual(sum(r[0] == "C" for r in rules), 1)

    @unittest.skipUnless(shutil.which("systemd-tmpfiles"), "systemd-tmpfiles unavailable")
    def test_media_initial_permissions_do_not_reset_existing_directory(self):
        rule = next(line for line in (SHARE / "jellyfin-tmpfiles.conf").read_text().splitlines()
                    if line.startswith("d /srv/storage/media "))
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "media"
            conf = Path(tmp) / "media.conf"
            # Exercise the shipped rule with local IDs, no host dab account needed.
            rule = rule.replace("/srv/storage/media", "/media")
            rule = rule.replace("dab dab", f"{os.getuid()} {os.getgid()}")
            rule = rule.replace(":dab :dab", f":{os.getuid()} :{os.getgid()}")
            conf.write_text(rule + "\n")
            def create():
                result = subprocess.run(["systemd-tmpfiles", "--root=" + tmp, "--create", str(conf)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            create()
            self.assertEqual(stat.S_IMODE(media.stat().st_mode), 0o755)
            self.assertEqual((media.stat().st_uid, media.stat().st_gid),
                             (os.getuid(), os.getgid()))
            media.chmod(0o700)
            if os.getuid() == 0:
                os.chown(media, 12345, 12345)
            before = media.stat()
            create()
            after = media.stat()
            self.assertEqual((after.st_mode, after.st_uid, after.st_gid),
                             (before.st_mode, before.st_uid, before.st_gid))

    def test_network_seed_is_loopback_only_without_discovery_or_dlna(self):
        network = ET.parse(SHARE / "jellyfin-network.xml").getroot()
        self.assertEqual(network.tag, "NetworkConfiguration")
        self.assertEqual([x.text for x in network.findall("LocalNetworkAddresses/string")], ["127.0.0.1"])
        for key, value in (("EnableIPv4", "true"), ("EnableIPv6", "false"),
                           ("InternalHttpPort", "8096"), ("AutoDiscovery", "false"),
                           ("EnableHttps", "false"), ("EnableUPnP", "false")):
            self.assertEqual(network.findtext(key), value)
        self.assertEqual([x.text for x in network.findall("KnownProxies/string")], ["127.0.0.1"])
        # DLNA has been a separate plugin since 10.9; do not install/seed it.
        self.assertFalse(any("dlna" in str(p).lower() for p in TREE.rglob("*")))


class JellyfinRunbookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = (ROOT / "docs/services-jellyfin.md").read_text()

    def run_shell(self, script):
        return subprocess.run(["sh", "-se"], input=script, text=True,
                              capture_output=True)

    def test_negative_vm_checks_fail_even_with_following_commands(self):
        # Execute the documented checks, not copies of the proposed shell idiom.
        lines = self.doc.splitlines()
        self.assertFalse(any(line.startswith("! ") for line in lines))
        inactive = [line for line in lines
                    if line.startswith("if systemctl is-active --quiet jellyfin.service;")]
        self.assertEqual(len(inactive), 2)  # before waiver AND after mount stop
        udp = next(line for line in lines if "ss -H -lun" in line)
        for line, stub in [(line, "systemctl() { return $unexpected; }")
                           for line in inactive] + [
                               (udp, 'ss() { if [ "$unexpected" = 0 ]; then echo "UDP listener"; fi; }')]:
            for unexpected in (0, 1):
                with self.subTest(check=line, unexpected=unexpected):
                    result = self.run_shell(f"unexpected={unexpected}\n{stub}\n{line}\necho survived\n")
                    self.assertEqual(result.returncode, 1 if unexpected == 0 else 0)
                    self.assertEqual("survived" in result.stdout, unexpected != 0)

    def test_installed_target_repairs_user_and_render_before_start(self):
        setup = self.doc.split("```sh\n", 1)[1].split("```", 1)[0]
        self.assertLess(setup.index("id jellyfin"), setup.index("sudo systemctl start"))
        for state in ("missing-user", "missing-render", "ready"):
            with self.subTest(state=state):
                # Shell function mocks keep this test independent of host users/systemd.
                stubs = '''
repaired=no
id() {
    if [ "$state" = missing-user ] && [ "$repaired" = no ]; then return 1; fi
    if [ "$1" = -nG ]; then
        if [ "$state" = ready ] || [ "$repaired" = yes ]; then
            echo 'jellyfin render'
        else echo jellyfin; fi
    else echo 'uid=jellyfin'; fi
}
sudo() {
    if [ "$1" = systemd-sysusers ]; then repaired=yes; echo repaired; fi
}
'''
                result = self.run_shell(f"state={state}\n" + stubs + setup)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("repaired" in result.stdout, state != "ready")

    def test_wizard_is_completed_through_tunnel_before_serve(self):
        tunnel = self.doc.index("ssh -L 8096:127.0.0.1:8096 dab@tiny-server")
        browser = self.doc.index("Browse `http://127.0.0.1:8096`")
        admin = self.doc.index("**Darrion creates the admin account**")
        serve = self.doc.index("sudo tailscale serve --bg --https=8443")
        self.assertLess(tunnel, browser)
        self.assertLess(browser, admin)
        self.assertLess(admin, serve)

    def test_read_only_proof_uses_service_mount_not_dac(self):
        proof = next(line for line in self.doc.splitlines()
                     if line.startswith('nsenter -t "$pid" -m -- findmnt'))
        self.assertIn("--mountpoint /srv/storage/media -o VFS-OPTIONS", proof)
        self.assertIn("grep -qx ro", proof)
        self.assertNotIn("test ! -w /srv/storage/media", self.doc)
        # Feed synthetic mount options through the exact documented pipeline.
        for options, expected in (("ro,relatime", 0), ("rw,relatime", 1), ("", 1)):
            result = self.run_shell('nsenter() { printf "%s\\n" ' + shlex.quote(options)
                                    + '; }\npid=123\n' + proof)
            self.assertEqual(result.returncode, expected, result.stderr)


if __name__ == "__main__":
    unittest.main()
