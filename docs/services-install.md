# Services: boot tiny-server from a USB stick

On the desktop, run `bash` from fish first: failed checks exit only that subshell,
returning to fish. This **erases the chosen USB stick**, not the N150's Fedora disk. Confirm the
exact whole-disk by-id path at the write; do not attach either 4 TB storage disk
for first boot. No installer UKI, internal-disk copy or automatic service setup.
Secure Boot enrollment is **deferred**; leave it off for this first boot.

## 1. Fetch and build on the desktop

Use the reviewed personal-os branch, a clean checkout and the desktop's existing
signing pair (same as [the dev pod](install-dev-pod.md)); never generate replacements.
If the image is already built, set `raw` to its path and skip the build. If the stick
script stops, it cleans its staging directory itself or prints what to remove.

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

## 2. Write only the approved stick, with first-boot credentials

`scripts/services-stick` refuses anything but an unmounted, removable USB whole disk.
**Stop if unsure; never pick the external NVMe drive (NS-PCNVMEHDE, 931.5G, RM=0)**,
the internal disk or either storage disk. It asks for the console passphrase from
1Password in your own terminal (no agent capture, history, arguments or logs), then
for `ERASE <path>`, then sudo. The [account schema and access policy](services-access.md)
stay unchanged. Null-key encryption is **not secret storage**: anyone holding the stick
can recover these inputs. Keep custody until removal.

```bash
ls -l /dev/disk/by-id/ | grep usb      # find the stick's whole-disk path
scripts/services-stick "$raw" /dev/disk/by-id/usb-<stick>
```

## 3. First boot on the N150

Secure Boot **off**: boot the stick, leaving Fedora untouched. From the old system,
`efibootmgr` lists the removable entry: `sudo efibootmgr --bootnext <num>` then
`sudo systemctl reboot` ([firmware notes](install-dev-pod.md)); never edit Fedora entries.
First boot repartitions the stick and seals root/swap to the TPM; `/home` is plain.
At `systemd-cryptenroll`'s recovery prompt (**no timeout**), press Enter to skip;
the script below enrolls recovery next. For locale/timezone: `en_US.UTF-8`,
`America/Los_Angeles`. Firmware menus, USB/TPM behavior and prompts are **untested on
hardware**; a VM cannot establish these. Preserve failures, no blind retry.

## 4. Access, recovery, and stop before storage (desktop)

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
