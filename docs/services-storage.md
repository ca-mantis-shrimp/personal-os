# Services storage: disposable host rehearsal

**Policy (Darrion, 2026-12-01): one missing mirror disk must not stop storage or
its workloads. Warn locally; availability wins.** `srv-storage.mount` mounts
ext4 `LABEL=personal-storage` at `/srv/storage` with `nofail`, wanted by (not
ordered before) `local-fs.target`. Stock mdadm udev assembly retains its **30 s**
degraded-start timer; the label device waits **120 s** for slow USB discovery
plus assembly. Mount-command timeout remains 15 s. Absent storage must not block
SSH; dependent workloads refuse the unmounted directory. Mount failures remain
visible in `systemctl --failed`.

`mdmonitor.service` is enabled, ordered after the optional mount attempt, and
monitors `/dev/md/personal-storage` only. `--syslog` logs failure/degraded events
at critical priority; its local hook also logs warnings via `logger` and writes
world-readable `/run/motd.d/70-personal-os-storage` for SSH's stock Arch PAM
`pam_motd`. No mail or network notification: the monitor uses `--config=/dev/null`.
The hook refreshes at monitor start and on every event; confirmed healthy state
clears the MOTD. mdadm may exit with no redundant array. After manually starting
an array, restart the monitor. Monitoring never stops mounted workloads.

Assembly itself is still distro-wide, **not an allowlist** (review `2#2` deferred).
A UUID-free `ARRAY ... name=any:personal-storage` plus `AUTO -all` is possible,
but stock mdadm reads it from `/etc`; this image's ordinary tmpfiles population
of mutable `/etc` is not ordered before first-boot udev coldplug. Enforcement
would require early config provisioning or replacing stock udev rules, beyond
this bounded fix. No UUID is
baked in. Do not attach unrelated arrays or cloned members. Creation uses
metadata 1.2, name `personal-storage` and wildcard `--homehost=any`.

## Install inputs and workload contract

- Darrion must approve **both exact physical whole-disk `/dev/disk/by-id/` paths**
  at the moment of the write. The intended layout is the two 4 TB WD USB disks,
  each with GPT partition 1 of Linux RAID type, mdadm RAID1, ext4 at
  `/srv/storage`; media lives at `/srv/storage/media`. This rehearsal authorizes
  **no physical writes**, installation, backups or real workloads.
- `personal-os-create-storage` is an explicit destructive target operation, never
  a boot action. It checks whole-disk by-id operands and busy/read-only state,
  prints disk identities, requires `ERASE` and **both supplied paths**, then
  rechecks. No concurrent disk administration, force or blind retries after a
  partial failure. Review existing arrays instead of reformatting for a label;
  labels must be unique. No production disk identity belongs in image source.
- Reusable **system-service** gate:
  `/usr/share/personal-os/storage-required.conf`. Link/copy it into
  `/etc/systemd/system/<workload>.service.d/20-storage-gate.conf`, then
  `systemctl daemon-reload`. It adds `RequiresMountsFor=/srv/storage`,
  `BindsTo=srv-storage.mount` and `AssertPathIsMountPoint=/srv/storage`: start
  waits for the real mount, fails without it, and the service stops if the mount
  disappears. It is **additional to**, not a replacement for, the existing
  per-workload configuration gates (`/etc/personal-os/configured/%N`). After
  configuring a real workload, accept it explicitly on the target with
  `sudo install -D -m644 /dev/null /etc/personal-os/configured/<name>`; `%N` is
  the unit name without type suffix, retaining any instance (`syncthing@dab`).
  Storage alone never grants acceptance; see each workload's runbook.
  User-manager units cannot require system-manager mounts;
  future user/rootless workload integration must address that explicitly.
- `personal-os-storage-check.service` is a manual, non-enabled stub touching a
  marker **inside** that mount. It needs no configuration acceptance file and
  grants none. No real workload or backup is enabled. Access/signing inputs remain as in
  [services-access.md](services-access.md). This proves neither installation
  readiness, backups, surprise-unplug recovery nor TPM-loss recovery.

## Disposable host rehearsal

Run from the repository root in **bash**, with mkosi 27.1+, KVM/QEMU/UEFI/swtpm,
Python 3, OpenSSL and OpenSSH. Check port **42224** is free and no competing VM
exists. One foreground VM: 4 CPUs/4 GiB RAM, 30 GiB ephemeral OS and two fresh
2 GiB sparse data files; no host disks/USB, shares, management sockets or tailnet.
Guest reboots retain firmware/TPM/OS state; do not relaunch mkosi. Stop/unmount the
array before QMP detach: this tests boot availability, not active-I/O unplug.
Wait for console notifications, never poll or blindly retry. Preserve failures.

### 1. Private inputs and build (terminal A, foreground)

Reuse **step 1 only** of [services-access.md](services-access.md#1-private-inputs-and-build-foreground),
including its summary/build: same role, disposable account/signing credentials,
`work`, `image` and `signing` arrays. Inspect mdadm + ext4/GPT tools too. Do **not**
boot its VM; use step 2 below. In that same shell:

```bash
git rev-parse HEAD > "$work/source-commit"
# Fresh regular files only; serials/WWNs below are VM-only.
truncate -s 2G "$work/storage-a.raw" "$work/storage-b.raw"
```

Keep keys, hashes and credentials out of arguments/logs and Git; no shell tracing.
SMBIOS `path=` below reads the private credential files without exposing their
contents in process arguments. The two kernel overrides are **rehearsal only**:
normal N150 recovery-key enrollment remains an open install requirement. Secure
Boot enrollment is not tested; signing and TPM encryption remain configured.

### 2. Boot once (terminal A, foreground)

```bash
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" \
  --ephemeral=yes --runtime-size=30G --ram=4G --cpus=4 --tpm=yes --vsock=no \
  --kernel-command-line-extra="rd.systemd.mask=systemd-cryptenroll-firstboot.service systemd.firstboot=no" \
  --firmware=uefi --register=no --console=read-only --runtime-network=none vm -- \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:42224-:22 \
  -qmp "unix:$work/qmp.sock,server=on,wait=off" \
  -device virtio-scsi-pci,id=storage-scsi \
  -drive "if=none,id=data-a,format=raw,file=$work/storage-a.raw" \
  -device scsi-hd,id=storage-a,drive=data-a,bus=storage-scsi.0,serial=storage-a,wwn=0x50000000000000a1 \
  -drive "if=none,id=data-b,format=raw,file=$work/storage-b.raw" \
  -device scsi-hd,id=storage-b,drive=data-b,bus=storage-scsi.0,serial=storage-b,wwn=0x50000000000000b1 \
  -smbios "type=11,path=$work/personal-os.account.json.smbios" \
  -smbios "type=11,path=$work/personal-os.console-password.hash.smbios"
```

### 3. Create on the two virtual disks, then reboot (terminal B)

Wait for boot in terminal A. Set `work` to the exact printed directory. SSH uses
only the disposable key and an isolated known_hosts file, never desktop config
or agent keys; changed host keys are not automatically accepted.

```bash
set -euo pipefail
work=/var/tmp/services-access.REPLACE_WITH_PRINTED_SUFFIX
ssh_opts=(-F /dev/null -p 42224 -i "$work/ssh" -o IdentitiesOnly=yes
          -o IdentityAgent=none -o UserKnownHostsFile="$work/known_hosts"
          -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=10)
guest() { ssh "${ssh_opts[@]}" dab@127.0.0.1 "$@"; }

# Inspect the two synthetic 2 GiB disks, never the OS disk.
guest 'lsblk -o NAME,SIZE,MODEL,SERIAL,WWN,TYPE,FSTYPE,MOUNTPOINTS;
       readlink -e /dev/disk/by-id/wwn-0x50000000000000a1;
       readlink -e /dev/disk/by-id/wwn-0x50000000000000b1'
ssh -t "${ssh_opts[@]}" dab@127.0.0.1 \
  'sudo -n personal-os-create-storage /dev/disk/by-id/wwn-0x50000000000000a1 /dev/disk/by-id/wwn-0x50000000000000b1'
# At the prompt, after reviewing the two disks, type exactly:
# ERASE /dev/disk/by-id/wwn-0x50000000000000a1 /dev/disk/by-id/wwn-0x50000000000000b1

guest 'sudo -n systemctl reset-failed srv-storage.mount;
       sudo -n systemctl start srv-storage.mount &&
       sudo -n systemctl restart mdmonitor.service'
guest 'set -eu
       test "$(findmnt -rn --mountpoint /srv/storage -o FSTYPE)" = ext4
       sudo -n mkdir -p /srv/storage/media
       printf "synthetic-storage-rehearsal\n" | sudo -n tee /srv/storage/media/rehearsal.txt >/dev/null
       sudo -n systemctl start personal-os-storage-check.service
       systemctl is-active personal-os-storage-check.service
       test -f /srv/storage/.personal-os-storage-check'
# One blocking distro command waits for initial synchronization, not a polling
# loop. mdadm --wait can return 1 when already idle; verify idle in either case.
guest 'sudo -n sh -eu -c '\''
       md=$(basename "$(readlink -f /dev/md/personal-storage)")
       mdadm --wait /dev/md/personal-storage || test "$(cat /sys/class/block/$md/md/sync_action)" = idle
       test "$(cat /sys/class/block/$md/md/sync_action)" = idle
       test "$(cat /sys/class/block/$md/md/degraded)" = 0
       '\'''
guest 'sudo -n systemctl reboot'
```

Wait for the **new boot** on terminal A before continuing. Do not restart mkosi.

### 4. Prove assembly/mount and stub after reboot (terminal B)

Reuse this check after degraded boot; it proves real RAID1/ext4 and stub I/O,
not merely a directory. Each `guest` call is a fresh connection.

```bash
check_storage() {
  guest "sudo -n sh -se -- $1" <<'SH'
set -eu
expected_degraded=$1
systemctl is-active multi-user.target sshd.service tailscaled.service srv-storage.mount mdmonitor.service
systemctl is-enabled mdmonitor.service
source=$(findmnt -rn --mountpoint /srv/storage -o SOURCE)
test "$(readlink -f "$source")" = "$(readlink -f /dev/disk/by-label/personal-storage)"
test "$(findmnt -rn --mountpoint /srv/storage -o FSTYPE)" = ext4
md=$(basename "$(readlink -f "$source")")
test "$(cat /sys/class/block/$md/md/level)" = raid1
test "$(cat /sys/class/block/$md/md/raid_disks)" = 2
test "$(cat /sys/class/block/$md/md/degraded)" = "$expected_degraded"
grep -qx synthetic-storage-rehearsal /srv/storage/media/rehearsal.txt
systemctl start personal-os-storage-check.service
systemctl is-active personal-os-storage-check.service
test -f /srv/storage/.personal-os-storage-check
test ! -d /etc/personal-os/configured
mdadm --detail "$source"
findmnt --mountpoint /srv/storage
SH
}
check_storage 0
guest 'test ! -e /run/motd.d/70-personal-os-storage;
       systemctl show "dev-disk-by\\x2dlabel-personal\\x2dstorage.device" -p JobTimeoutUSec;
       systemctl cat mdadm-last-resort@.timer'
# Expect device JobTimeoutUSec=2min and stock OnActiveSec=30 (no 3 s override).
# Real slow-USB discovery remains a hardware check, not proven by virtio-SCSI.
```

### 5. Remove one disk, reboot, prove degraded mount (terminal B)

This bounded QMP helper waits for deletion acknowledgement. Raw files remain
for receipts; removed devices stay absent across reboots. Never remove the OS.

```bash
qmp_remove() {
  python3 - "$work/qmp.sock" "$1" <<'PY'
import json
import socket
import sys
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(30)
    sock.connect(sys.argv[1])
    stream = sock.makefile("rwb", buffering=0)
    def receive():
        line = stream.readline()
        if not line:
            raise RuntimeError("QMP disconnected")
        value = json.loads(line)
        if "error" in value:
            raise RuntimeError(value["error"])
        return value
    def send(value):
        stream.write(json.dumps(value).encode() + b"\n")
    assert "QMP" in receive()
    send({"execute": "qmp_capabilities", "id": "caps"})
    while receive().get("id") != "caps":
        pass
    send({"execute": "device_del", "arguments": {"id": sys.argv[2]}, "id": "remove"})
    replied = deleted = False
    while not (replied and deleted):
        event = receive()
        replied |= event.get("id") == "remove"
        deleted |= (event.get("event") == "DEVICE_DELETED" and
                    event.get("data", {}).get("device") == sys.argv[2])
    print("Removed", sys.argv[2])
PY
}
guest 'sudo -n systemctl stop personal-os-storage-check.service srv-storage.mount &&
       sudo -n mdadm --stop /dev/md/personal-storage'
qmp_remove storage-b
guest 'test ! -e /dev/disk/by-id/wwn-0x50000000000000b1 && sudo -n systemctl reboot'
# WAIT for the new boot in terminal A before running:
check_storage 1
# The monitor logs critical mdadm events and warning-priority local alerts.
guest 'set -eu
       sudo -n journalctl -b -t mdadm -p warning -o cat --no-pager | grep DegradedArray
       sudo -n journalctl -b -t personal-os-storage -p warning -o cat --no-pager | grep "WARNING: services storage"
       grep WARNING /run/motd.d/70-personal-os-storage
       test "$(stat -c %a /run/motd.d/70-personal-os-storage)" = 644'
# Actual SSH login (not a remote command); PAM must display the warning.
printf 'exit\n' | ssh -tt "${ssh_opts[@]}" dab@127.0.0.1 > "$work/degraded-login.txt"
grep 'WARNING: services storage' "$work/degraded-login.txt"
```

### 6. Remove the remaining disk, reboot, prove fail-closed (terminal B)

```bash
guest 'sudo -n systemctl stop personal-os-storage-check.service srv-storage.mount &&
       sudo -n mdadm --stop /dev/md/personal-storage'
qmp_remove storage-a
guest 'sudo -n systemctl reboot'
# WAIT for the new boot in terminal A before running:
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active multi-user.target sshd.service tailscaled.service
test ! -e /dev/disk/by-id/wwn-0x50000000000000a1
test ! -e /dev/disk/by-id/wwn-0x50000000000000b1
if findmnt -rn --mountpoint /srv/storage; then
    echo "ERROR: storage unexpectedly mounted" >&2
    exit 1
fi
if systemctl start personal-os-storage-check.service; then
    echo "ERROR: unmounted storage accepted by stub" >&2
    exit 1
fi
if systemctl is-active --quiet personal-os-storage-check.service; then
    exit 1
fi
test ! -e /srv/storage/.personal-os-storage-check
test ! -e /srv/storage/media/rehearsal.txt
test ! -d /etc/personal-os/configured
printf "Absent storage: boot/access succeeded; mount and stub refused\n"
SH
```

### 7. Stop and clean only owned state

```bash
guest 'sudo -n systemctl poweroff'
```

Wait for terminal A's foreground command to exit. Independently verify its owned
QEMU/swtpm processes are gone and port 42224 is no longer listening (`ss -ltn
'sport = :42224'`). Investigate only this session if anything remains. Retain
failed receipts and non-secret source/artifact IDs as appropriate; then delete
**only the exact private test directory** (`rm -r -- "$work"`), including the
SSH/signing keys, hash, runtime credentials, raw data files and image. Never use
these identities on hardware. No push, flashing, physical RAID creation, service
readiness, backup restore or recovery/update claim is implied by a pass.

Upstream behavior: [mdadm(8)](https://man.archlinux.org/man/mdadm.8),
[mdadm udev rule](https://github.com/md-raid-utilities/mdadm/blob/main/udev/64-md-raid-assembly.rules.in),
[degraded timer](https://github.com/md-raid-utilities/mdadm/blob/main/systemd/mdadm-last-resort@.timer),
[systemd.mount(5)](https://man.archlinux.org/man/systemd.mount.5) and
[mkosi 27.1 QEMU runtime](https://github.com/systemd/mkosi/blob/v27.1/mkosi/qemu.py).
