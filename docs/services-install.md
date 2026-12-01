# Services: boot tiny-server from a USB stick

On the desktop, run `bash` from fish first: failed checks exit only that subshell,
returning to fish. This **erases the chosen USB stick**, not the N150's Fedora disk. Confirm the
exact whole-disk by-id path at the write; do not attach either 4 TB storage disk
for first boot. No installer UKI, internal-disk copy or automatic service setup.
Secure Boot enrollment is **deferred**; leave it off for this first boot.

## 1. Fetch and build on the desktop

Use the reviewed personal-os branch, a clean checkout and the desktop's existing
signing pair (same as [the dev pod](install-dev-pod.md)); never generate replacements.
If a run stops before step 3 finishes, unmount its staging ESP if mounted, then delete
its printed staging directory (`rm -r -- <printed-path>`); restart from step 1.

```bash
set -euo pipefail
set +x                            # never trace credentials
umask 077
ulimit -c 0
cd ~/Products/personal-os
test -z "$(git status --porcelain)"        # abort if dirty (including untracked files)
git fetch origin
git merge --ff-only origin/personal-os
git log -1 --oneline                      # stop if not the reviewed revision
version=$(date -u +%Y%m%d%H%M%S)
k=$HOME/.local/share/personal-os/keys
signing=(--secure-boot-key="$k/mkosi.key" --secure-boot-certificate="$k/mkosi.crt"
         --verity-key="$k/mkosi.key" --verity-certificate="$k/mkosi.crt"
         --sign-expected-pcr-key="$k/mkosi.key" --sign-expected-pcr-certificate="$k/mkosi.crt")
scripts/mkosi-arch mini-server-arch --image-version="$version" "${signing[@]}" summary
# Inspect: services, signed UKI/verity/PCR policy, TPM root/swap, plain home; no secrets.
scripts/mkosi-arch mini-server-arch --image-version="$version" "${signing[@]}" --force build
raw="$PWD/mkosi.output/arch/PersonalOS_${version}_x86-64.raw"
```

## 2. Prepare first-boot credentials (same bash shell)

The [account schema and access policy](services-access.md) stay unchanged. Read the
console passphrase from 1Password in your own terminal; no agent capture, shell
history, command arguments or logs. Null-key encryption is **not secret storage**:
anyone holding the stick can recover these inputs. Keep custody until removal.

```bash
work=$(mktemp -d "$HOME/.local/share/personal-os/services-install.XXXXXXXX")
printf 'Private staging directory: %s\n' "$work"
python3 - "$HOME/.ssh/id_ed25519.pub" "$work/personal-os.account.json" <<'PY'
import json, pathlib, sys
identity = {"version": 1, "username": "dab", "uid": 1000, "gid": 1000,
            "hostname": "tiny-server", "shell": "/usr/bin/bash",
            "ssh_public_keys": [pathlib.Path(sys.argv[1]).read_text().strip()],
            "passwordless_sudo": True}
pathlib.Path(sys.argv[2]).write_text(json.dumps(identity))
PY
read -rsp 'Console passphrase from 1Password: ' console; printf '\n'
test -n "$console"
printf '%s\n' "$console" | openssl passwd -6 -stdin > "$work/personal-os.console-password.hash"
unset console
for name in personal-os.account.json personal-os.console-password.hash; do
  systemd-creds encrypt --with-key=null --name="$name" "$work/$name" "$work/$name.cred"
  rm -- "$work/$name"
done
```

## 3. Write only the approved stick and stage its ESP

Inspect model, serial, capacity and mountpoints; unmount its partitions first.
**Stop if unsure; never pick the external homed drive (NS-PCNVMEHDE, 931.5G, RM=0)**,
the internal disk or either storage disk. Refuse unless USB, removable and unmounted.

```bash
read -rp 'Exact USB whole-disk /dev/disk/by-id path: ' stick
[[ $stick == /dev/disk/by-id/* && $stick != *-part* && -b $stick ]]
lsblk -o PATH,SIZE,MODEL,SERIAL,TRAN,RM,FSTYPE,MOUNTPOINTS "$stick"
[[ $(lsblk -dnro TRAN "$stick") == usb && $(lsblk -dnro RM "$stick") == 1 ]]
mountpoints=$(lsblk -nr -o MOUNTPOINTS "$stick")
[[ -z ${mountpoints//[[:space:]]/} ]]
read -rp "Type ERASE $stick to destroy this stick: " confirm
[[ $confirm == "ERASE $stick" ]]
sudo dd if="$raw" of="$stick" bs=4M conv=fsync status=progress
sudo blockdev --rereadpt "$stick"
sudo udevadm settle
mkdir "$work/esp"
sudo mount "${stick}-part1" "$work/esp"
sudo install -d "$work/esp/loader/credentials"
sudo install -m600 "$work/"*.cred "$work/esp/loader/credentials/"
sudo umount "$work/esp"
rm -r -- "$work"                 # only this private staging directory
```

## 4. First boot on the N150

Secure Boot **off**: boot the stick, leaving Fedora untouched. From the old system,
`efibootmgr` lists the removable entry: `sudo efibootmgr --bootnext <num>` then
`sudo systemctl reboot` ([firmware notes](install-dev-pod.md)); never edit Fedora entries.
First boot repartitions the stick and seals root/swap to the TPM; `/home` is plain.
At `systemd-cryptenroll`'s recovery prompt (**no timeout**), press Enter to skip;
the script below enrolls recovery next. For locale/timezone: `en_US.UTF-8`,
`America/Los_Angeles`. Firmware menus, USB/TPM behavior and prompts are **untested on
hardware**; a VM cannot establish these. Preserve failures, no blind retry.

## 5. Access, recovery, and stop before storage (desktop)

At the N150 console, log in as `dab` with the console passphrase and run `ip -br a`
to read its address; then on the desktop:
```bash
read -rp 'tiny-server address: ' addr
ssh "dab@$addr"                  # verify the fresh host fingerprint at the console
ssh -t "dab@$addr" 'sudo tailscale up'  # Darrion enrolls a fresh identity, no Tailscale SSH
scripts/store-recovery-keys "dab@$addr" root  # root only: /home is not LUKS
# Only after successful enrollment, 1Password storage AND unlock verification:
ssh "dab@$addr" "sudo sh -c 'rm -v /boot/loader/credentials/*.cred'"
ssh "dab@$addr" 'hostnamectl; systemctl --failed; tailscale status'
```

See [access](services-access.md) and [tailnet HTTPS](services-tailnet.md) for policy
and later Serve setup. Stop here: [creating the mirror](services-storage.md)
**erases both 4 TB disks** and needs Darrion's separate go on both exact paths.
Do not enable workloads or manufacture configuration readiness. Secure Boot remains deferred.
