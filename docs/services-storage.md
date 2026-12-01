# Services storage increment: host VM check

The services role adds `mdadm`; the shared mini-server tree supplies an optional
ext4 mount at `/srv/storage`, selected by `LABEL=personal-storage` (16 bytes),
and an **explicit, destructive target operation** `personal-os-create-storage`.
Nothing partitions, creates an array or formats a disk at boot. Existing arrays
are assembled by the package's stock mdadm udev incremental rules, not an image
UUID or a custom assembly daemon. Creation uses metadata 1.2 and
`--homehost=any`, mdadm's wildcard homehost, so hostname changes do not make the
array foreign. The stock `mdadm-last-resort@.timer` gets a 3-second grace period
for degraded assembly, inside the label device's 15-second job timeout.

`srv-storage.mount` has `nofail`, is only **wanted** by `local-fs.target`, and is
not ordered before it. Missing disks must not prevent SSH/operator access.
Mount-command timeout is also 15 seconds. No automount, fallback directory-based
storage or configuration-ready marker is introduced. A mount failure may appear
in `systemctl --failed`; do not mask it to claim a clean boot.

## Install inputs and workload contract

- Darrion must approve **both exact physical whole-disk `/dev/disk/by-id/` paths**
  at the moment of the write. The intended layout is the two 4 TB WD USB disks,
  each with GPT partition 1 of Linux RAID type, mdadm RAID1, ext4 at
  `/srv/storage`; media lives at `/srv/storage/media`. This rehearsal authorizes
  **no physical writes**, installation, backups or real workloads.
- The script rejects non-by-id paths, partition operands, duplicate devices,
  non-block/whole-disk devices, read-only/mounted/swap/active-holder disks and an
  already-present storage array/label. It prints resolved disks and
  size/model/serial/layout, requires typing `ERASE` and **both supplied paths**,
  then checks again. No `--yes`, `--force` or `--assume-clean`. Run no concurrent
  disk administration. A failure can leave partial changes: inspect and preserve
  evidence; do not blindly retry. This is not a recovery or disk migration tool.
- The label must be unique among attached filesystems. Existing arrays not made
  by the script need deliberate operator review of their metadata, assembly and
  filesystem label; do not reformat an existing array just to obtain the label.
  Do not attach cloned array members or duplicate labels. No UUID or production
  disk identity belongs in image source.
- Reusable **system-service** gate:
  `/usr/share/personal-os/storage-required.conf`. Link/copy it into
  `/etc/systemd/system/<workload>.service.d/20-storage-gate.conf`, then
  `systemctl daemon-reload`. It adds `RequiresMountsFor=/srv/storage`,
  `BindsTo=srv-storage.mount` and `AssertPathIsMountPoint=/srv/storage`: start
  waits for the real mount, fails without it, and the service stops if the mount
  disappears. It is **additional to**, not a replacement for, the existing
  configuration gates. User-manager units cannot require system-manager mounts;
  future user/rootless workload integration must address that explicitly.
- `personal-os-storage-check.service` is a manual, non-enabled synthetic stub
  using exactly that shared gate. It touches a marker **inside** the mount and
  has no listener or operational service configuration. No real workload or
  backup is enabled by this increment. Do not manufacture
  `/run/personal-os/configuration-ready`.
- Access/enrollment inputs, signing custody and recovery/install decisions remain
  as in [services-access.md](services-access.md). This is not installation
  readiness, backup validation, hot-unplug fault recovery or a TPM-loss test.

## Disposable host rehearsal

From the repository root in **bash**, with mkosi 27.1+, working KVM/QEMU/UEFI/
swtpm in its tools tree, Python 3, OpenSSL and OpenSSH. No host packages/services
are changed. Check port **42224** is free and no competing test VM is running.
Only fresh, file-backed disks are attached: a 30 GiB ephemeral OS disk and two
2 GiB sparse data files, with 4 CPUs and 4 GiB RAM. No host disks, USB devices,
shared directories or management sockets. QMP is a private Unix socket for this
owned VM only. No tailnet enrollment is needed.

Use **one foreground VM process for the whole rehearsal**. Guest reboots preserve
its firmware, swtpm and ephemeral OS state; relaunching mkosi 27.1 creates a new
TPM and is not equivalent. Disk removal below uses QMP SCSI hot-unplug and then a
guest reboot, so each subsequent boot assembles from only the remaining disks.
Unmount and stop this test array before each detach; this tests boot-time
availability, not surprise removal under active I/O.
Wait on console boot/shutdown notifications, not polling loops. Preserve failures
and do not blindly retry or launch competing VMs.

### 1. Private inputs and build (terminal A, foreground)

```bash
set -euo pipefail
umask 077
work=$(mktemp -d "${TMPDIR:-/var/tmp}/services-storage.XXXXXXXX")
printf 'Private test directory: %s\n' "$work"
git rev-parse HEAD > "$work/source-commit"
version=$(date -u +%Y%m%d%H%M%S)
ssh-keygen -q -t ed25519 -N '' -C services-storage-test -f "$work/ssh"
openssl req -new -x509 -newkey rsa:2048 -nodes -days 2 \
  -subj /CN=services-storage-test/ -keyout "$work/sign.key" -out "$work/sign.crt"
# Discard the random disposable passphrase, retaining only its private hash.
openssl rand -base64 32 | openssl passwd -6 -stdin > "$work/console.hash"
python3 - "$work" <<'PY'
import base64
import json
import pathlib
import sys
p = pathlib.Path(sys.argv[1])
identity = {"version": 1, "username": "dab", "uid": 1000, "gid": 1000,
            "hostname": "services-storage-test", "shell": "/usr/bin/bash",
            "ssh_public_keys": [(p / "ssh.pub").read_text().strip()],
            "passwordless_sudo": True}
(p / "account.json").write_text(json.dumps(identity))
for name, source in (("personal-os.account.json", "account.json"),
                     ("personal-os.console-password.hash", "console.hash")):
    value = base64.b64encode((p / source).read_bytes()).decode()
    (p / (name + ".smbios")).write_text("io.systemd.credential.binary:" + name + "=" + value)
PY
# New regular files only, never /dev paths. Synthetic serials/WWNs below are VM-only.
truncate -s 2G "$work/storage-a.raw" "$work/storage-b.raw"
image=(--output-directory="$work/image" --image-version="$version")
signing=(--secure-boot-key="$work/sign.key" --secure-boot-certificate="$work/sign.crt"
         --verity-key="$work/sign.key" --verity-certificate="$work/sign.crt"
         --sign-expected-pcr-key="$work/sign.key" --sign-expected-pcr-certificate="$work/sign.crt")
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" summary
# Inspect: services/shared tree, mdadm + ext4/GPT tools, signed UKI/PCR/verity,
# TPM root/swap, no dev-pod, personal dotfiles or image credentials.
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" build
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
work=/var/tmp/services-storage.REPLACE_WITH_PRINTED_SUFFIX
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
       sudo -n systemctl start srv-storage.mount'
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

The same function is used after the degraded boot. It verifies that ext4 is on
an assembled RAID1, rather than merely finding a directory or a successful stub
exit from before reboot. Each `guest` invocation is a fresh connection.

```bash
check_storage() {
  guest "sudo -n sh -se -- $1" <<'SH'
set -eu
expected_degraded=$1
systemctl is-active multi-user.target sshd.service tailscaled.service srv-storage.mount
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
test ! -e /run/personal-os/configuration-ready
mdadm --detail "$source"
findmnt --mountpoint /srv/storage
SH
}
check_storage 0
```

### 5. Remove one disk, reboot, prove degraded mount (terminal B)

This bounded QMP helper waits for the actual deletion event (not resource
polling). It talks only to the private socket of this session. The raw files
remain on the host for receipts, but removed devices are absent from the guest,
including across the following guest reboots. Never remove the OS device.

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
test ! -e /run/personal-os/configuration-ready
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
