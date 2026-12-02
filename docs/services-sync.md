# Services calendar: disposable host rehearsal

The Arch services role installs native Radicale + bcrypt, vdirsyncer and every
executable from **ClearHead v0.6.0** (one shared pin in
`packages/clearhead/release.json`; TLS download, checksum before installation).
Dev-pod/worker adoption is separate. Radicale listens **only on loopback** with
owner-only access. Data: `/srv/storage/radicale`, `/srv/storage/clearhead` and
`/srv/storage/vdirsyncer`. The system `vdirsyncer.service` runs as **dab**:
transport → `clearhead sync calendar` → transport. Only ClearHead exit 2 becomes
a journal warning with successful continuation; transport errors remain failures.
No forced winner or unattended discovery. Both services reuse the storage and
configuration gates; mount loss stops Radicale. The five-minute persistent system
timer and Radicale ship **disabled**. Do not enable the old chezmoi user timer.

## Install boundary

Darrion must configure the mirror-backed directories, install the supplied
`clearhead.json` as dab's `~/.config/clearhead/config.json` **without overwriting
an existing config**, and seal two system credentials on the target:
`radicale.htpasswd` (bcrypt htpasswd database) and `radicale.password` (matching
dab password), under `/etc/credstore.encrypted/`. Use `systemd-creds encrypt
--name=NAME - /etc/credstore.encrypted/NAME` from a protected input stream (1Password
for production); **not** `--user`, plaintext unit environment or passwords on argv.
Changing either credential requires restarting its service. Manual discovery uses
a transient **system** unit with `User=dab` and the same credential, as below.

After configuring and reviewing Radicale's storage, loopback policy and sealed
credential, deliberately accept it on the target:
`sudo install -D -m644 /dev/null /etc/personal-os/configured/radicale`.
It can then be started for manual discovery. After installing/reviewing dab's
ClearHead config, workspace, transport credential and discovery choices, accept
sync separately:
`sudo install -D -m644 /dev/null /etc/personal-os/configured/vdirsyncer`.
These files persist across reboot/image updates; no image or dotfiles operation
creates them. `%N` omits the type suffix, so the vdirsyncer service and timer share
acceptance (as do same-named user units; keep those disabled). See
[acceptance/revocation semantics](../README.md#access-and-services).
Acceptance does not enable the timer: real-data switch-on still waits for a
ClearHead release fixing `one-off-dup`, a pin update and manual acceptance of a
cycle. Review moved/empty vdirs carefully. Syncthing, Google, phone exposure,
backups and installation are separate. OS rollback does not restore mutable data.

## 1. Build and boot on the host, never in the worker sandbox

Use [services-storage.md](services-storage.md), **steps 1–4**, in order: private
signing/access inputs, foreground summary/build, one bounded VM with its two
fresh 2 GiB virtual disks, explicit array creation and persisted reboot check.
The exact build commands (with that runbook's `image`/`signing` arrays) are:

```bash
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" summary
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" build
```

Inspect the shared ClearHead hook, radicale/python-bcrypt/vdirsyncer/apache packages,
signed UKI/PCR/verity and unchanged storage policy. The **exact boot command is
storage step 2**, including both `-drive`/`scsi-hd` pairs, TPM, private SMBIOS files,
4 CPUs/4 GiB/30 GiB and SSH port 42224. Keep its foreground terminal A; reuse
terminal B's `work`, `ssh_opts` and `guest()` below. No host devices or shares,
production identities, tailnet enrollment, flashing or physical writes. Preserve
failures; no unchanged cold retries. Storage step 4's multi-unit `is-active` is
not sufficient evidence for each unit: check each separately.

## 2. Synthetic inputs and configuration (terminal B)

All commands here run **only inside that disposable VM**. No persistent acceptance
file is made. Runtime drop-ins waive only the configuration condition on these three
units **after** their synthetic configuration is installed; they are not install
instructions. First prove the shipped configuration gate, then configure:

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
for unit in sshd.service tailscaled.service srv-storage.mount; do systemctl is-active "$unit"; done
for name in radicale vdirsyncer; do test ! -e /etc/personal-os/configured/$name; done
# Inspect the packaged Arch unit, then verify the drop-in replaces (not appends
# to) its writable paths after clearing StateDirectory. No /var/lib dependency.
grep -E '^(ExecStart|StateDirectory|ReadWritePaths|ProtectSystem)=' /usr/lib/systemd/system/radicale.service
systemctl cat --no-pager radicale.service
test "$(systemctl show -p StateDirectory --value radicale.service)" = ''
test "$(systemctl show -p ReadWritePaths --value radicale.service)" = /srv/storage/radicale
test -f /usr/lib/systemd/system/vdirsyncer.service.d/10-configuration-gate.conf
test ! -L /usr/lib/systemd/system/vdirsyncer.service.d/10-configuration-gate.conf
systemctl start radicale.service vdirsyncer.service
for unit in radicale.service vdirsyncer.service; do
    ! systemctl is-active --quiet "$unit"
    test "$(systemctl show -p ConditionResult --value "$unit")" = no
done
! systemctl is-enabled --quiet vdirsyncer.timer
install -d -m700 -o radicale -g radicale /srv/storage/radicale
install -d -m700 -o dab -g dab /srv/storage/clearhead /srv/storage/vdirsyncer
install -d -m700 -o dab -g dab /home/dab/.config/clearhead /run/calendar-test
test ! -e /home/dab/.config/clearhead/config.json
install -m600 -o dab -g dab /usr/share/personal-os/clearhead.json /home/dab/.config/clearhead/config.json
install -d -m700 /etc/credstore.encrypted
openssl rand -hex 24 > /run/calendar-test/password
# Password enters htpasswd on stdin, never in its arguments.
htpasswd -niB dab < /run/calendar-test/password > /run/calendar-test/htpasswd
systemd-creds encrypt --name=radicale.htpasswd /run/calendar-test/htpasswd /etc/credstore.encrypted/radicale.htpasswd
systemd-creds encrypt --name=radicale.password /run/calendar-test/password /etc/credstore.encrypted/radicale.password
{ printf 'machine 127.0.0.1 login dab password '; cat /run/calendar-test/password; } > /run/calendar-test/netrc
chown dab:dab /run/calendar-test/netrc
chmod 600 /run/calendar-test/netrc
rm /run/calendar-test/password /run/calendar-test/htpasswd
for unit in radicale.service vdirsyncer.service vdirsyncer.timer; do
    install -d /run/systemd/system/$unit.d
    printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/$unit.d/90-synthetic.conf
done
systemctl daemon-reload
systemctl start radicale.service
systemctl is-active radicale.service
ss -ltn | grep ':5232'  # only 127.0.0.1 and ::1, never wildcard/tailnet
SH
```

Seed as dab. Verified against v0.6.0 in the host VM (2026-12-01). v0.6.0 calls
the recurring item a **Plan**, not a Habit. Known ClearHead bug (platform
`=one-off-dup`): the next sync adds a second copy of the one-off Action, with a
derived id. Expect it here; it blocks `=services-calendar`, not this rehearsal.

```bash
guest 'bash -se' <<'SH'
set -eu
cd /srv/storage/clearhead  # a project .clearhead in the cwd would win over data_dir
ch() { clearhead --config=/home/dab/.config/clearhead/config.json "$@"; }
ch init --user
ch add charter Rehearsal --alias rehearsal
ch add plan 'Weekly rehearsal' --charter rehearsal --scheduled-at 2027-01-04T09:00:00Z --rrule 'FREQ=WEEKLY;BYDAY=MO'
ch add action 'One-off rehearsal' --charter rehearsal --scheduled-at 2027-01-05T09:00:00Z
ch debug | grep -E '"(data_dir|resolution)"'  # /srv/storage/clearhead, "config"
ch sync calendar
SH
# Interactive collection approval; never put discover in the timer.
ssh -t "${ssh_opts[@]}" dab@127.0.0.1 \
  'sudo -n systemd-run --unit=calendar-discover --wait --collect --pty -p User=dab -p Group=dab -p WorkingDirectory=/srv/storage/clearhead -p LoadCredentialEncrypted=radicale.password:/etc/credstore.encrypted/radicale.password /usr/bin/vdirsyncer --config=/usr/share/personal-os/vdirsyncer.conf discover plans'
guest 'sudo -n systemctl start vdirsyncer.service && test "$(systemctl show -p Result --value vdirsyncer.service)" = success'
```

## 3. Round trip, conflicts and timer

v0.6.0 reconciles dates, not titles, so every edit below moves DTSTART. Use curl
against the CalDAV resources, never Radicale's files, and never real data.

```bash
guest 'bash -se' <<'SH'
set -eu
cd /srv/storage/clearhead
ch() { clearhead --config=/home/dab/.config/clearhead/config.json "$@"; }
cal() { curl --fail --silent --show-error --netrc-file /run/calendar-test/netrc "$@"; }
run() { sudo -n systemctl start vdirsyncer.service
        test "$(systemctl show -p Result --value vdirsyncer.service)" = success; }
# Push: a new local Action reaches Radicale.
ch add action 'Pushed rehearsal' --charter rehearsal --scheduled-at 2027-01-09T09:00:00Z
run
cal -X REPORT -H 'Depth: 1' -H 'Content-Type: application/xml' --data '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"/></c:filter></c:calendar-query>' \
  http://127.0.0.1:5232/dab/rehearsal/ | grep -q 'SUMMARY:Pushed rehearsal'
# Pull: move the original one-off in Radicale.
id=$(grep -l 'SUMMARY:One-off rehearsal' plans/rehearsal/*.ics | head -1 | xargs basename -s .ics)
grep -q "#$id" charters/rehearsal.actions
url="http://127.0.0.1:5232/dab/rehearsal/$id.ics"
move_remote() {
    cal -D /run/calendar-test/headers "$url" > /run/calendar-test/event.ics
    etag=$(awk 'tolower($1)=="etag:" {gsub("\r", "", $2); print $2}' /run/calendar-test/headers)
    sed -i "s/^DTSTART:.*/DTSTART:$1/" /run/calendar-test/event.ics
    cal -X PUT -H 'Content-Type: text/calendar' -H "If-Match: $etag" --data-binary @/run/calendar-test/event.ics "$url"
}
move_remote 20270106T100000Z
run
grep "#$id" charters/rehearsal.actions | grep -q '@2027-01-06T10:00'
# Conflict: move the same date on both sides; the run succeeds with a warning.
sed -i "/#$id/ s/@[0-9T:Z-]*/@2027-01-07T09:00/" charters/rehearsal.actions
move_remote 20270108T090000Z
since=$(date --iso-8601=seconds)
run
sudo -n journalctl -u vdirsyncer.service --since "$since" -p warning -o cat --no-pager | grep 'calendar conflicts remain'
sudo -n systemctl enable --now vdirsyncer.timer
systemctl list-timers vdirsyncer.timer
SH
# Wait for the next five-minute firing to finish, then Ctrl-C.
guest 'sudo -n journalctl -fu vdirsyncer.service'
guest 'sudo -n systemctl disable --now vdirsyncer.timer'
```

## 4. Refusal without storage, then owned cleanup

Use storage runbook **step 5's `qmp_remove` definition**, then stop the workloads,
unmount/stop the array and remove **both** synthetic data devices (not the OS):

```bash
guest 'sudo -n systemctl stop vdirsyncer.service radicale.service personal-os-storage-check.service srv-storage.mount && sudo -n mdadm --stop /dev/md/personal-storage'
qmp_remove storage-b
qmp_remove storage-a
guest 'sudo -n systemctl reboot'
# Wait for new boot in terminal A. Runtime condition overrides vanished; restore
# only those two test waivers to isolate storage, never persistent acceptance.
guest 'sudo -n sh -se' <<'SH'
set -eu
for name in radicale vdirsyncer; do test ! -e /etc/personal-os/configured/$name; done
! mountpoint -q /srv/storage
for unit in radicale.service vdirsyncer.service; do
    install -d /run/systemd/system/$unit.d
    printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/$unit.d/90-synthetic.conf
done
systemctl daemon-reload
for unit in radicale.service vdirsyncer.service; do
    if systemctl start "$unit"; then echo "ERROR: accepted absent storage"; exit 1; fi
    ! systemctl is-active --quiet "$unit"
done
test ! -e /srv/storage/radicale
test ! -e /srv/storage/clearhead
SH
guest 'sudo -n systemctl poweroff'
```

Wait for the foreground VM to exit, independently verify its QEMU/swtpm are gone
and `ss -ltn 'sport = :42224'` is empty. Preserve failure receipts; follow storage
step 7 to remove **only** this session's exact private directory, including keys,
credentials, image and data files. No production readiness or recovery claim.

References: [systemd.exec credentials](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#Credentials),
[Radicale configuration](https://radicale.org/v3.html#configuration),
[vdirsyncer configuration](https://vdirsyncer.pimutils.org/en/stable/config.html),
[Arch native unit](https://gitlab.archlinux.org/archlinux/packaging/packages/radicale/-/blob/main/radicale.service).
