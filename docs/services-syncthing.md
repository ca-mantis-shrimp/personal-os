# Services Syncthing: disposable host rehearsal

Arch services installs the packaged **system** `syncthing@dab.service`, disabled
by preset, requiring account enrollment, configuration and [storage](services-storage.md).
Its drop-in keeps identity/config/index at `/srv/storage/syncthing`, forces GUI
**and REST** to `127.0.0.1:8384` and disables self-updates. Stock sandboxing remains;
only `/srv/storage/clearhead` and `/srv/storage/syncthing` are writable persistent paths.

**Install boundary:** Darrion creates both directories on the mounted mirror,
owned by dab, with the Syncthing home mode 0700.
If `/srv/storage/syncthing` or `/srv/storage/clearhead` is missing when the mirror
mounts, the unit fails closed with `226/NAMESPACE`, so create both first.
Generate a fresh identity as dab; inspect on-disk config and set discovery/relay
policy before accepting below. After starting locally, set pairing, folders and
`.stignore` through `ssh -N -L 127.0.0.1:8384:127.0.0.1:8384 dab@SERVICES_HOST`.
The ClearHead folder is `/srv/storage/clearhead`, also its `data_dir` and
vdirsyncer's workspace. Never sync Syncthing's home or copy a real device identity.
After preparing both directories, identity and local network policy, deliberately
accept this system instance for local setup on the target:
`sudo install -D -m644 /dev/null /etc/personal-os/configured/syncthing@dab`.
Then `sudo systemctl enable --now syncthing@dab.service` is an explicit choice.
The file persists across reboot/image updates; it is never image-created.
`%N` retains `@dab` but omits `.service` (see [acceptance semantics](../README.md#access-and-services)).
Do not accept or enable the old user unit (`syncthing` has a different marker).
Real-device pairing, phone/tailnet exposure, merge policy and Radicale are out of
scope. OS rollback does not restore mutable state; sync is not backup.

## 1. Build and boot (host)

From the repository root in **bash**, follow [storage steps 1–4](services-storage.md#disposable-host-rehearsal)
for private inputs, summary/build, the exact foreground boot and virtual RAID1
creation/reboot. Inspect Syncthing's package/template/drop-ins alongside storage.
Reuse terminal B's `work`, `ssh_opts` and `guest()` below. One bounded VM only:
no host disks/shares/sockets, real identities, tailnet, flashing or cold retries.
The facilitator's host rehearsal passed with Syncthing 2.1.5; these commands remain
host-only checks, not a sandbox build/boot claim.

## 2. Refuse without configuration (terminal B)

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active srv-storage.mount
test ! -e /etc/personal-os/configured/syncthing@dab
! systemctl is-enabled --quiet syncthing@dab.service
systemctl cat --no-pager syncthing@dab.service
syncthing --version
help=$(syncthing serve --help)
for flag in --home --gui-address --no-restart --no-upgrade --no-browser; do
    printf '%s\n' "$help" | grep -Eq -- "(^|[[:space:]])${flag}([=[:space:]]|$)" || {
        printf 'Missing Syncthing flag: %s\n' "$flag" >&2; exit 1;
    }
done
systemctl start syncthing@dab.service
! systemctl is-active --quiet syncthing@dab.service
test "$(systemctl show -p ConditionResult --value syncthing@dab.service)" = no
test ! -e /srv/storage/syncthing
test ! -e /home/dab/.local/state/syncthing
SH
```

## 3. Start synthetic peers; check mirror home and loopback GUI

The [helper](../tests/services_syncthing_rehearsal.sh) retains the test-only XML/REST
setup: fresh identities, no default folder/discovery/relays/NAT, loopback listeners,
and a peer under `/run`. It waives **only this unit's** configuration condition
in a runtime drop-in after preparing synthetic input; no persistent acceptance file.
Review before sourcing; use only this disposable VM, never real state.

```bash
. tests/services_syncthing_rehearsal.sh
syncthing_prepare
# Wait for BOTH GUI/API startup messages, then Ctrl-C; don't poll/restart.
# Identity-bearing logs are filtered; full failure evidence stays in the journal.
guest 'sudo -n journalctl -fu syncthing@dab.service -u syncthing-peer.service --grep="GUI and API listening"'
# Run after leaving journal follow:
syncthing_check
```

## 4. Pair and transfer a peer file as dab

The helper reads REST defaults from the running version, pairs the two synthetic
peers, transfers `peer.txt` to `/srv/storage/clearhead`, and checks content/ownership.
API keys stay in private configs, never argv/output. Two bounded application-event
waits cover completion; failure stops the rehearsal rather than retrying.

```bash
syncthing_transfer
```

## 5. Mount stop must stop Syncthing

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl stop syncthing-peer.service
systemctl stop personal-os-storage-check.service
systemctl stop srv-storage.mount
test "$(systemctl show -p ActiveState --value syncthing@dab.service)" = inactive
! mountpoint -q /srv/storage
SH
```

## 6. Refuse without storage (even with configuration waived)

Define `qmp_remove` from storage **step 5**. Stop the array, detach only the two
synthetic data devices, then reboot in the same foreground VM:

```bash
guest 'sudo -n mdadm --stop /dev/md/personal-storage'
qmp_remove storage-b
qmp_remove storage-a
guest 'sudo -n systemctl reboot'
# WAIT for the new boot in terminal A, never relaunch mkosi.
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active sshd.service
test ! -e /etc/personal-os/configured/syncthing@dab
! mountpoint -q /srv/storage
# Reboot removed the runtime drop-in; restore only this test condition waiver.
install -d /run/systemd/system/syncthing@dab.service.d
printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/syncthing@dab.service.d/90-synthetic.conf
systemctl daemon-reload
if systemctl start syncthing@dab.service; then echo 'ERROR: accepted absent storage'; exit 1; fi
! systemctl is-active --quiet syncthing@dab.service
test ! -e /srv/storage/syncthing
test ! -e /srv/storage/clearhead
test ! -e /home/dab/.local/state/syncthing
SH
```

## 7. Owned cleanup

```bash
guest 'sudo -n systemctl poweroff'
```

Wait for terminal A to exit; independently verify this session's QEMU/swtpm are
gone and `ss -ltn 'sport = :42224'` is empty. Preserve failures and non-secret
receipts, then follow storage step 7 to remove **only** the exact private `$work`,
including disposable credentials/keys, image and disks. No production readiness claim.

References: [CLI](https://docs.syncthing.net/users/syncthing.html),
[REST config](https://docs.syncthing.net/rest/config.html),
[events](https://docs.syncthing.net/rest/events-get.html),
[packaged template](https://github.com/syncthing/syncthing/blob/v2.1.5/etc/linux-systemd/system/syncthing@.service).
The 2026/10/04 Arch snapshot selects **2.1.5-1**; inspect installed unit/help above.
