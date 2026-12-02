# Jellyfin on the services node
The Arch services update adds `jellyfin-server`, `jellyfin-web`, `jellyfin-ffmpeg`,
`intel-media-driver` and `vpl-gpu-rt` (Alder Lake-N QSV/VA-API; the snapshot's
replacement for `onevpl-intel-gpu`). No container.
The stock 2026/10/04 unit runs as jellyfin:jellyfin, works in `/var/lib/jellyfin`
and loads `/etc/jellyfin/jellyfin.env`, defaulting to root-backed data/cache/logs
and `/etc` configuration. Stock sysusers creates a locked jellyfin user with
home `/var/lib/jellyfin`, **not** render membership; our sysusers adds that group.
Our `/usr` drop-in supplies explicit paths, web/ffmpeg options and HOME, without
an env-file dependency. All persistent daemon writes go to
`/srv/storage/jellyfin/{data,cache,config,log}`; private temporary files are volatile.
Updates replace only `/usr`; no package `/etc` file is needed on installed nodes.
Both gates apply: real `/srv/storage` mount and `/etc/personal-os/configured/jellyfin`.
The gated pre-start runs our explicit tmpfiles file as root, creating directories
only on the mounted mirror. `media` starts as dab:dab 0755; existing ownership and
permissions are preserved. Jellyfin sees it read-only.
Network binding has no CLI flag: tmpfiles copies `/usr/share/personal-os/jellyfin-network.xml`
to the mirror's config directory **only if absent**; edits survive restarts/updates.
It binds 127.0.0.1:8096, disables UDP 7359 discovery and UPnP. DLNA is a separate
plugin since 10.9: none is installed; do not add it or widen bind/discovery settings.
OS rollback does not roll back Jellyfin's database; backup/restore is not proven.
## Installed target (deliberate operator operation)
After the approved image update/reboot ([update mechanics](install-dev-pod.md#updating)),
review the loopback-only seed, mirror paths and media permissions described above.
Then deliberately accept this configuration on the target (permits the local wizard,
not tailnet exposure):
```sh
set -eu
# Updates may not trigger systemd-sysusers.service; repair missing user/membership.
if ! id jellyfin || ! id -nG jellyfin | tr ' ' '\n' | grep -qx render; then
    sudo systemd-sysusers
fi
id jellyfin   # must exist and include render before starting
id -nG jellyfin | tr ' ' '\n' | grep -qx render
sudo systemctl preset jellyfin.service   # once after update; fresh installs already enable it
sudo install -D -m644 /dev/null /etc/personal-os/configured/jellyfin
sudo systemctl start jellyfin.service
sudo systemctl is-active jellyfin.service
```

Without deliberate acceptance, start is skipped. The root-owned file persists
across reboot/image updates; nothing in the image creates it. `%N` omits `.service`;
see [acceptance/revocation semantics](../README.md#access-and-services). Do not waive
production gates. Once accepted and active, **before adding any Serve mapping**,
run this from the desktop and keep the tunnel open:

```sh
ssh -L 8096:127.0.0.1:8096 dab@tiny-server
```

Browse `http://127.0.0.1:8096` on the desktop and complete the wizard:
**Darrion creates the admin account**. The first-run wizard accepts anonymous
requests, so do not expose it to the tailnet before the admin exists. Add
`/srv/storage/media` as the library; leave artwork/NFO writes alongside media
disabled. Then close the tunnel. Follow [tailnet prerequisites](services-tailnet.md),
inspect `tailscale serve --help` and existing mappings, then on tiny-server:

```sh
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8096
sudo tailscale serve status
```
Allow intended tailnet users/devices TCP 8443 only; no Funnel or LAN port opening.
Visit `https://<machine>.<tailnet>.ts.net:8443/` from the tailnet and sign in to
the existing admin account. Copy owned-disc rips over SSH as dab, with files
0644 and subdirectories 0755 (no separate upload service). Don't change networking.
Undo only this mapping: `sudo tailscale serve --https=8443 off`, never `serve reset`.

## Hardware transcode (facilitator on tiny-server, not the sandbox)
Check `id jellyfin` and `ls -l /dev/dri/render*` (render-group read/write access).
In Dashboard → Playback → Transcoding select Intel QuickSync (QSV), the render node
and supported decode codecs; leave tone mapping off initially. Play a synthetic/owned
clip, lower client quality to **force a video transcode** (direct play proves nothing).
Check Dashboard session details and the mirror's ffmpeg log: QSV decode/encode
(e.g. `h264_qsv`/`hevc_qsv`), no software fallback/error. VM checks cannot prove GPU use.
## Disposable host VM checks
Use [storage rehearsal](services-storage.md) steps **1–2** for private inputs,
summary/build and the exact foreground VM with two fresh file-backed disks, no host
disks/shares or real identities. Inspect the five packages; reuse `guest()`/`ssh_opts`.
Before storage creation:

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
test ! -e /etc/personal-os/configured/jellyfin
systemctl start jellyfin.service
if systemctl is-active --quiet jellyfin.service; then exit 1; fi
test "$(systemctl show -p ConditionResult --value jellyfin.service)" = no
install -d /run/systemd/system/jellyfin.service.d
printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/jellyfin.service.d/90-synthetic.conf
systemctl daemon-reload
if systemctl start jellyfin.service; then exit 1; fi
test ! -e /srv/storage/jellyfin
SH
```

Now storage steps **3–4** create the synthetic mirror and reboot (waiver vanishes).
Restore the waiver with this **VM-only** command; no persistent acceptance file:
```bash
guest 'sudo -n sh -ec '\''mkdir -p /run/systemd/system/jellyfin.service.d; printf "[Unit]\\nConditionPathExists=\\n" > /run/systemd/system/jellyfin.service.d/90-synthetic.conf; systemctl daemon-reload; systemctl start jellyfin.service'\'''
```
Wait for the startup-completed journal notification (`journalctl -fu jellyfin`), then:

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active jellyfin.service
pid=$(systemctl show -p MainPID --value jellyfin.service)
test "$(ps -o user= -p "$pid" | xargs)" = jellyfin
curl --fail http://127.0.0.1:8096/System/Info/Public
test "$(ss -H -ltn 'sport = :8096' | awk '{print $4}')" = 127.0.0.1:8096
if ss -H -lun 'sport = :7359 or sport = :1900' | grep .; then exit 1; fi
find /srv/storage/jellyfin -maxdepth 2 -printf '%u %m %p\n'
# Check the service's mount, not dab-owned media's ordinary DAC permissions.
nsenter -t "$pid" -m -- findmnt -rn --mountpoint /srv/storage/media -o VFS-OPTIONS | tr ',' '\n' | grep -qx ro
nsenter -t "$pid" -m -- setpriv --reuid=jellyfin --regid=jellyfin --init-groups sh -ec 'touch /srv/storage/jellyfin/cache/rehearsal; test ! -w /var/lib/jellyfin'
systemctl stop srv-storage.mount
if systemctl is-active --quiet jellyfin.service; then exit 1; fi
SH
```
Preserve failures; storage step **7** powers off and verifies owned cleanup, removing
only this private session's keys/state. No tailnet enrollment or GPU claim in the VM.
Sources: [pinned Arch package](https://archive.archlinux.org/repos/2026/10/04/extra/os/x86_64/jellyfin-server-12.1-1-x86_64.pkg.tar.zst), [network schema](https://github.com/jellyfin/jellyfin/blob/v12.1/MediaBrowser.Common/Net/NetworkConfiguration.cs).
