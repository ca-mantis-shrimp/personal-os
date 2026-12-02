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
Both existing gates apply: real `/srv/storage` mount and configuration-ready.
The gated pre-start runs our explicit tmpfiles file as root, creating directories
only on the mounted mirror. `media` is dab:dab 0755; Jellyfin sees it read-only.
Network binding has no CLI flag: tmpfiles copies `/usr/share/personal-os/jellyfin-network.xml`
to the mirror's config directory **only if absent**; edits survive restarts/updates.
It binds 127.0.0.1:8096, disables UDP 7359 discovery and UPnP. DLNA is a separate
plugin since 10.9: none is installed; do not add it or widen bind/discovery settings.
OS rollback does not roll back Jellyfin's database; backup/restore is not proven.
## Installed target (deliberate operator operation)
After the approved image update/reboot ([update mechanics](install-dev-pod.md#updating)):
```sh
sudo systemctl preset jellyfin.service   # once after update; fresh installs already enable it
sudo systemctl start jellyfin.service
sudo systemctl is-active jellyfin.service
```

**Readiness remains unresolved:** this change does not grant
`/run/personal-os/configuration-ready`. Without deliberate configuration acceptance,
start is skipped; stop here. Do not fabricate the marker or waive production gates.
Once accepted and active, follow [tailnet prerequisites](services-tailnet.md), inspect
`tailscale serve --help` and existing mappings, then:

```sh
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8096
sudo tailscale serve status
```
Allow intended tailnet users/devices TCP 8443 only; no Funnel or LAN port opening.
Immediately visit `https://<machine>.<tailnet>.ts.net:8443/` from the tailnet and
complete the wizard: **Darrion creates the admin account**. Until then, restrict
8443 to Darrion's device. Add `/srv/storage/media` as the library; leave artwork/NFO
writes alongside media disabled. Copy owned-disc rips over SSH as dab, with files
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
test ! -e /run/personal-os/configuration-ready
systemctl start jellyfin.service
! systemctl is-active --quiet jellyfin.service
test "$(systemctl show -p ConditionResult --value jellyfin.service)" = no
install -d /run/systemd/system/jellyfin.service.d
printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/jellyfin.service.d/90-synthetic.conf
systemctl daemon-reload
if systemctl start jellyfin.service; then exit 1; fi
test ! -e /srv/storage/jellyfin
SH
```

Now storage steps **3–4** create the synthetic mirror and reboot (waiver vanishes).
Restore the waiver with this **VM-only** command; never make a global ready marker:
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
! ss -H -lun 'sport = :7359 or sport = :1900' | grep .
find /srv/storage/jellyfin -maxdepth 2 -printf '%u %m %p\n'
nsenter -t "$pid" -m -- setpriv --reuid=jellyfin --regid=jellyfin --init-groups sh -ec 'touch /srv/storage/jellyfin/cache/rehearsal; test ! -w /srv/storage/media; test ! -w /var/lib/jellyfin'
systemctl stop srv-storage.mount
! systemctl is-active --quiet jellyfin.service
SH
```
Preserve failures; storage step **7** powers off and verifies owned cleanup, removing
only this private session's keys/state. No tailnet enrollment or GPU claim in the VM.
Sources: [pinned Arch package](https://archive.archlinux.org/repos/2026/10/04/extra/os/x86_64/jellyfin-server-12.1-1-x86_64.pkg.tar.zst), [network schema](https://github.com/jellyfin/jellyfin/blob/v12.1/MediaBrowser.Common/Net/NetworkConfiguration.cs).
