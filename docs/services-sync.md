# Services calendar: disposable host rehearsal

The Arch services role installs native Radicale + bcrypt, vdirsyncer and every
executable from **ClearHead v0.16.0** (one shared pin in
`packages/clearhead/release.json`; TLS download, checksum before installation).
Dev-pod/worker adoption is separate. Radicale listens **only on loopback** with
owner-only access. Data: `/srv/storage/radicale`, `/srv/storage/clearhead` and
`/srv/storage/vdirsyncer`. The system `vdirsyncer.service` runs as **dab**:
`personal-os-workspace-sync` → transport → `clearhead apply habits` → `clearhead sync calendar`
→ transport → `vdirsyncer metasync` → `personal-os-workspace-sync`. `apply habits` stamps
the Habit occurrences that have arrived, so a calendar move waiting for one lands in
the same cycle. A charter's collection is
`plans/<charter id>/` (ClearHead 0.10.0); metasync names the Radicale calendar after
the alias ClearHead writes to its `displayname`. Each workspace sync snapshots changes, pulls
with a merge (never a rebase), then pushes. The hub is `/srv/storage/clearhead.git`;
Git replaces Syncthing for this workspace (do not pair that folder). Pull conflicts
abort the merge before calendar work and name the files in the journal. A raced,
non-fast-forward push warns and waits for the next cycle; other Git errors fail.
Commits use the fixed Tiny-server calendar sync identity and
`chore(calendar): sync tiny-server workspace`. Every Git call supplies the
ClearHead actions merge driver; tracked `.gitattributes` selects it. No Git config
or credentials need writes under dab's read-only home. An unreachable hub defers
the cycle with a warning and success, before calendar work if the first sync
cannot reach it; other Git errors still fail. Only `sync calendar`'s exit 2 becomes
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
A new `radicale.password` also changes vdirsyncer's saved config fingerprint, which
includes fetched passwords: the next cycle fails with `Detected change in config
file, please run vdirsyncer discover plans` until discovery runs once with the new
credential (command under [A new charter's calendar](#a-new-charters-calendar-runbook)).
When every collection exists on both sides, it creates nothing and asks nothing.
An image that changes `vdirsyncer.conf` needs the same one run after its first boot.

### Git workspace hub (fresh install, before accepting sync)

On the **target**, first verify the mirror is mounted. These are fresh-path
commands, not a migration: preserve any existing workspace/history and hub; never
clone over them. Do not run Syncthing against the Git workspace.

```bash
set -e
mountpoint -q /srv/storage
test ! -e /srv/storage/clearhead.git
sudo install -d -o dab -g dab -m 0700 /srv/storage/clearhead.git
sudo -u dab git init --bare -b main /srv/storage/clearhead.git
```

From a **device's existing workspace**, tracked `.gitattributes` must include
`*.actions merge=clearhead-actions`. Tracked `.gitignore` must exclude per-device
state: `.clearhead.lock`, `config.local.json` and `/sync/`. Preserve existing ignore
rules, add any missing entries and commit them **before** pushing history over SSH;
no GitHub token is needed. These rules do not untrack already committed state:
if any is tracked, remove it from the index (not the working tree) before pushing.

```bash
for pattern in .clearhead.lock config.local.json /sync/; do
    grep -qxF "$pattern" .gitignore 2>/dev/null || printf '%s\n' "$pattern" >> .gitignore
done
git add .gitattributes .gitignore
git diff --cached --quiet -- .gitattributes .gitignore ||
    git commit -m 'chore(clearhead): ignore per-device workspace state' -- .gitattributes .gitignore
git remote add hub dab@tiny-server:/srv/storage/clearhead.git
git push hub HEAD:main
```

Back on the **target**, as dab, clone only to an absent path:

```bash
set -e
test ! -e /srv/storage/clearhead
sudo install -d -o dab -g dab -m 0700 /srv/storage/clearhead
(umask 077; git clone /srv/storage/clearhead.git /srv/storage/clearhead)
```

Install/review dab's ClearHead config as above. Keep the hub and working copy on
the mirror, owned by dab; both are writable paths in the system sync unit. The
cycle refuses a non-Git workspace rather than initializing one automatically.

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
Acceptance does not enable the timer: real-data switch-on still requires manual
acceptance of a cycle with the pinned release. v0.10.x replaces the old v0.6.0
`one-off-dup` baseline below; do not infer a new VM pass from that older receipt.
Review moved/empty vdirs carefully.

### A new charter's calendar (runbook)

The pair syncs only ClearHead's own collections (`collections = ["from a"]`, platform
Decision 75), and discovery stays an operator step, never in the timer. When a charter gets its
first scheduled Action, `plans/<charter id>/` appears and its events stay local until:

```bash
cred=LoadCredentialEncrypted=radicale.password:/etc/credstore.encrypted/radicale.password
sudo systemd-run --unit=calendar-discover --wait --collect --pty -p User=dab -p Group=dab \
  -p "$cred" /usr/bin/vdirsyncer --config=/usr/share/personal-os/vdirsyncer.conf discover plans
```

Answer `y` to create the new collection on Radicale. Radicale names it `dab/<id>`, so the next
metasync stops on a displayname conflict and fails the cycle. Before the timer's next run, set the
name to the charter's alias (`ID` and `ALIAS` below); the password goes through `curl -K -`, so it
never reaches argv:

```bash
sudo systemd-run --unit=calendar-name --wait --collect --pipe -p User=dab -p Group=dab -p "$cred" \
  /bin/sh -c 'printf "user = \"dab:%s\"\n" "$(cat "$CREDENTIALS_DIRECTORY/radicale.password")" |
  curl -sS -K - -X PROPPATCH -H "Content-Type: application/xml" --data-binary \
  "<?xml version=\"1.0\"?><D:propertyupdate xmlns:D=\"DAV:\"><D:set><D:prop><D:displayname>ALIAS</D:displayname></D:prop></D:set></D:propertyupdate>" \
  http://127.0.0.1:5232/dab/ID/'
```

Then `sudo systemctl start vdirsyncer.service` and check its Result is `success`. Google, phone exposure,
backups and installation are separate. OS rollback does not restore mutable data.

### Reading the calendar (khal)

khal reads the plans vdir read-only, one calendar per charter, named by its displayname. It is a
second RFC 5545 reader beside ClearHead, so it shows what a calendar client will make of a cycle:

```bash
khal -c /usr/share/personal-os/khal.conf list today 14d
```

## Device workspace sync

Run the same Python 3/stdlib helper against a device's workspace:

```bash
/usr/libexec/personal-os-workspace-sync /path/to/clearhead-workspace
```

On the desktop, chezmoi installs this file unchanged and owns its installed path
and **user timer**; device units do not live in personal-os. Ensure that timer's
PATH includes Git's SSH transport and `clearhead` (desktop: `~/.cargo/bin`), or
pass `--clearhead /absolute/path/to/clearhead`. A device without `/usr/bin/git`
(Termux on the phone) passes `--git`. Each clone must use **origin** for
`dab@tiny-server:/srv/storage/clearhead.git`, not just the `hub` seeding remote
above. Review `git remote -v` before deliberately adding/changing origin; preserve
any previous remote/history. Keep the tracked attributes/ignore rules above.

The checked-out branch must track the intended branch on **origin**: the helper
runs `git pull origin` without a branch argument. After reviewing origin and the
intended hub branch, fetch and set the upstream before enabling the timer (this
example uses `main`; substitute the reviewed branch if different):

```bash
git fetch origin
git branch --set-upstream-to=origin/main
git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}'  # must show origin/main
```

Before staging anything, the command refuses an unfinished merge, rebase/am,
cherry-pick/revert (including sequencer state), unmerged index or detached HEAD.
It snapshots all non-ignored changes, pulls `--no-rebase --no-edit origin`, then
pushes. Pull conflicts name the files and abort the merge; resolve deliberately.
Commits use Git's configured identity and `chore(workspace): sync <hostname>`;
`--name`, `--email` and `--message` override them without writing config. The
server supplies its fixed calendar identity/message on **both** invocations.

Exit 0 means completed sync **or deferred work**: `<5>` notice for a known SSH/
HTTP connection failure, `<4>` warning for a porcelain non-fast-forward push
rejection. Local commits remain for the next timer run. Only complete known
connection diagnostics qualify as offline; authentication, missing repositories,
ref/lock/merge errors and unknown failures stay nonzero with `<3>` error.
With `--require-remote`, offline instead exits **75**; the calendar wrapper uses
this to warn and stop without running calendar work against a stale workspace.
Other errors remain nonzero (CLI usage: 2). Prefixes become journal priorities
when the caller enables `SyslogLevelPrefix=yes`. No credentials, device timers
or Git configuration are installed by the helper.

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
install -d -m700 -o dab -g dab /srv/storage/clearhead.git /srv/storage/vdirsyncer /srv/storage/calendar-peer
sudo -u dab git init --bare -b main /srv/storage/clearhead.git
test ! -e /srv/storage/clearhead
install -d -m700 -o dab -g dab /srv/storage/clearhead
sudo -u dab sh -c 'umask 077; git clone /srv/storage/clearhead.git /srv/storage/clearhead'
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

Seed as dab in the disposable Git clone. The calendar commands were verified
against v0.6.0 in the host VM (2026-12-01), not this Git-enabled image. v0.6.0 calls
the recurring item a **Plan**, not a Habit. Known ClearHead bug (platform
`=one-off-dup`): the next sync adds a second copy of the one-off Action, with a
derived id. v0.7.0 is now pinned; check that the one-off stays unique rather than
accepting the old duplicate as evidence of success.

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
printf '*.actions merge=clearhead-actions\n' > .gitattributes
printf '.clearhead.lock\nconfig.local.json\n/sync/\n' >> .gitignore
git add --all
git -c user.name='Synthetic device' -c user.email=device@example.invalid commit -m 'chore(test): seed calendar workspace'
git push -u origin main
SH
# Interactive collection approval; never put discover in the timer.
ssh -t "${ssh_opts[@]}" dab@127.0.0.1 \
  'sudo -n systemd-run --unit=calendar-discover --wait --collect --pty -p User=dab -p Group=dab -p WorkingDirectory=/srv/storage/clearhead -p LoadCredentialEncrypted=radicale.password:/etc/credstore.encrypted/radicale.password /usr/bin/vdirsyncer --config=/usr/share/personal-os/vdirsyncer.conf discover plans'
guest 'sudo -n systemctl start vdirsyncer.service && test "$(systemctl show -p Result --value vdirsyncer.service)" = success'
```

## 3. Git hub, round trip, conflicts and timer

After the first service run above, prove a synthetic device edit is pulled, and
that the cycle pushes calendar changes with no writes under home:

```bash
guest 'bash -se' <<'SH'
set -eu
git clone /srv/storage/clearhead.git /srv/storage/calendar-peer
cd /srv/storage/calendar-peer
printf 'synthetic device edit\n' > git-rehearsal.txt
git add --all
git -c user.name='Synthetic device' -c user.email=device@example.invalid commit -m 'chore(test): device edit'
git push origin main
sudo -n systemctl start vdirsyncer.service
test "$(systemctl show -p Result --value vdirsyncer.service)" = success
grep -qx 'synthetic device edit' /srv/storage/clearhead/git-rehearsal.txt
test -z "$(git -C /srv/storage/clearhead status --porcelain)"
test "$(git -C /srv/storage/clearhead rev-parse HEAD)" = "$(git --git-dir=/srv/storage/clearhead.git rev-parse main)"
test "$(systemctl show -p ProtectHome --value vdirsyncer.service)" = read-only
SH
```

v0.6.0 reconciled dates, not titles, so every edit below moves DTSTART. Use curl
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
# The cycle committed and pushed the calendar edit to the hub.
test -z "$(git status --porcelain)"
test "$(git rev-parse HEAD)" = "$(git --git-dir=/srv/storage/clearhead.git rev-parse main)"
git --git-dir=/srv/storage/clearhead.git log -1 --format='%an <%ae> %s' | grep 'Tiny-server calendar sync <calendar-sync@tiny-server> chore(calendar):'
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
