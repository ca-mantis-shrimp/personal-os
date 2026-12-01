# Services access increment: host VM check

`mini-server-arch` reuses the shared mini-server account helper, SSH factory
policy, wheel sysusers entry and enrollment ordering. It adds Tailscale as an
image package and enables `tailscaled`; starting the daemon does **not** enroll
it. No account, key, password/hash or tailnet identity is baked into the image.
This is not installation readiness or a storage/workload integration pass.

## What install needs from Darrion

- Explicit approval of the exact N150 install disk and physical flashing. This
  runbook writes no physical disk and does not authorize installation.
- The desktop's **public** SSH key, a chosen hostname, and a runtime
  `personal-os.account.json` for the existing account service. Its schema is the
  JSON generated below, using `dab`, UID/GID 1000, `/usr/bin/bash` (or the
  supported `/usr/bin/fish`), `passwordless_sudo: true`, and the desktop key
  instead of the disposable test key. The helper adds dab to wheel and writes
  **dab-only**, not wheel-wide, passwordless sudo.
- The typable console passphrase from 1Password, supplied as the existing
  `personal-os.console-password.hash` runtime credential (supported SHA-512 crypt
  or yescrypt hash). Neither passphrase nor hash belongs in Git, an image,
  command arguments or shared logs. Both named inputs use the existing
  `ImportCredential=` interface (plaintext SMBIOS or encrypted ESP inputs);
  protected target runtime credential storage is required before initial enrollment.
  No new installer/secret delivery mechanism is introduced here. After successful enrollment, the trusted account journal
  permits boot without the original inputs and preserves password/key edits.
- Interactive Tailscale enrollment on the target (`sudo tailscale up`), by
  Darrion, with a fresh identity. Do not copy the old Fedora tailnet state or
  enable Tailscale SSH: normal OpenSSH remains the access policy over the tailnet.
  After enrollment, [set up tailnet HTTPS with Tailscale Serve](services-tailnet.md)
  for Radicale and later hub services; their backends stay on loopback.
- Production signing-key custody, Secure Boot enrollment and recovery/rescue
  access still need deliberate resolution before installation. This increment
  does not resolve those pre-existing requirements.

For the USB-stick install with ESP credentials, follow
[services-install.md](services-install.md); storage writes need separate approval.

## Disposable host rehearsal

Run from the repository root in **bash**, on the facilitator's host with mkosi
27.1+, working KVM/QEMU/UEFI/swtpm through its tools tree, OpenSSL and OpenSSH.
Check that TCP port 42223 is free and no competing test VM is running. Do not
attach host disks, USB devices, host directories or management sockets. The VM
is limited to 4 CPUs, 4 GiB RAM and a 30 GiB ephemeral file-backed disk; it has
user-mode NAT and a loopback-only SSH forward. Keep any failed image/receipts
for review; do not blindly retry a failed build or boot.

### 1. Private inputs and build (foreground)

All test inputs and outputs stay in one new private directory outside Git. These
keys are disposable, **never** production keys. Do not use shell tracing.

```bash
set -euo pipefail
umask 077
work=$(mktemp -d "${TMPDIR:-/var/tmp}/services-access.XXXXXXXX")
printf 'Private test directory: %s\n' "$work"
version=$(date -u +%Y%m%d%H%M%S)
ssh-keygen -q -t ed25519 -N '' -C services-access-test -f "$work/ssh"
openssl req -new -x509 -newkey rsa:2048 -nodes -days 2 \
  -subj /CN=services-access-test/ -keyout "$work/sign.key" -out "$work/sign.crt"

# Discard the random test passphrase; only its hash is needed for enrollment.
openssl rand -base64 32 | openssl passwd -6 -stdin > "$work/console.hash"
python3 - "$work" <<'PY'
import base64
import json
import pathlib
import sys
p = pathlib.Path(sys.argv[1])
identity = {"version": 1, "username": "dab", "uid": 1000, "gid": 1000,
            "hostname": "services-access-test", "shell": "/usr/bin/bash",
            "ssh_public_keys": [(p / "ssh.pub").read_text().strip()],
            "passwordless_sudo": True}
(p / "account.json").write_text(json.dumps(identity))
# QEMU type-11 path= reads one OEM string per file. Write no trailing newline.
# Only file paths, never a password/hash, appear in the QEMU argument list.
for name, source in (("personal-os.account.json", "account.json"),
                     ("personal-os.console-password.hash", "console.hash")):
    value = base64.b64encode((p / source).read_bytes()).decode()
    (p / (name + ".smbios")).write_text("io.systemd.credential.binary:" + name + "=" + value)
PY

image=(--output-directory="$work/image" --image-version="$version")
signing=(--secure-boot-key="$work/sign.key" --secure-boot-certificate="$work/sign.crt"
         --verity-key="$work/sign.key" --verity-certificate="$work/sign.crt"
         --sign-expected-pcr-key="$work/sign.key" --sign-expected-pcr-certificate="$work/sign.crt")
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" summary
# Inspect summary before continuing: services role, shared tree, tailscale,
# signed UKI/PCR/verity, TPM root/swap; no dev-pod, personal dotfiles or credentials.
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" build
```

### 2. Boot (foreground, terminal A)

Keep the shell and its variables from step 1. SMBIOS runtime credentials are for
this fresh VM only. `path=` avoids putting the console hash in process arguments;
the binary credential form also preserves the public key's whitespace. This
requires QEMU's SMBIOS type-11 `path=` support. Secure Boot enrollment is **not**
part of this rehearsal; signed artifacts and TPM encryption remain configured.
The kernel-command-line overrides below are for this rehearsal only: on the real
N150, the enrollment prompt is where Darrion enrolls a recovery key, which remains
an open install item.

```bash
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" \
  --ephemeral=yes --runtime-size=30G --ram=4G --cpus=4 --tpm=yes --vsock=no \
  --kernel-command-line-extra="rd.systemd.mask=systemd-cryptenroll-firstboot.service systemd.firstboot=no" \
  --firmware=uefi --register=no --console=read-only --runtime-network=none vm -- \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:42223-:22 \
  -smbios "type=11,path=$work/personal-os.account.json.smbios" \
  -smbios "type=11,path=$work/personal-os.console-password.hash.smbios"
```

Wait for boot in terminal A; do not launch another VM or loop on resource probes.

### 3. Four checks (terminal B)

Set `work` to the exact private directory printed by step 1. The first connection
pins a fresh key in an isolated known_hosts file (not the desktop's SSH config).
Do not auto-accept a changed key. These checks do not enroll Tailscale or require
a tailnet account. `sshd -T` complements rejection tests, so a missing root key or
network failure cannot masquerade as the desired SSH policy.

```bash
set -euo pipefail
work=/var/tmp/services-access.REPLACE_WITH_PRINTED_SUFFIX
ssh_opts=(-F /dev/null -p 42223 -i "$work/ssh" -o IdentitiesOnly=yes
          -o IdentityAgent=none -o UserKnownHostsFile="$work/known_hosts"
          -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=10)

# 1. Operator key succeeds, correct numeric identity and wheel membership.
ssh "${ssh_opts[@]}" dab@127.0.0.1 \
  'test "$(id -un)" = dab && test "$(id -u)" = 1000 && test "$(id -g)" = 1000 && id -nG | tr " " "\n" | grep -qx wheel'

# 2. Root and password/keyboard-interactive SSH are refused.
# Demand authentication denial (255), not a timeout or refused TCP connection.
expect_denied() {
  local log=$1 status=0
  shift
  "$@" > "$log" 2>&1 || status=$?
  test "$status" -eq 255
  grep -Eq 'Permission denied \(publickey\)' "$log"
}
expect_denied "$work/root-denied.log" \
  ssh "${ssh_opts[@]}" root@127.0.0.1 true
expect_denied "$work/password-denied.log" \
  ssh "${ssh_opts[@]}" -o PubkeyAuthentication=no \
    -o PreferredAuthentications=password,keyboard-interactive dab@127.0.0.1 true
ssh "${ssh_opts[@]}" dab@127.0.0.1 'sudo -n /usr/bin/sshd -T' > "$work/sshd-effective"
for rule in 'permitrootlogin no' 'passwordauthentication no' 'kbdinteractiveauthentication no'; do
  grep -qix "$rule" "$work/sshd-effective"
done

# 3. dab can sudo without a password, even after invalidating cached credentials.
ssh "${ssh_opts[@]}" dab@127.0.0.1 'sudo -k; test "$(sudo -n id -u)" = 0'

# 4. Installed and enabled tailscaled is active (deliberately not enrolled).
ssh "${ssh_opts[@]}" dab@127.0.0.1 \
  'systemctl is-enabled tailscaled.service && systemctl is-active tailscaled.service'
printf 'All four services access checks passed\n'
```

### 4. Stop and clean owned state

```bash
ssh "${ssh_opts[@]}" dab@127.0.0.1 'sudo -n systemctl poweroff'
```

Wait for terminal A's foreground command to exit. Independently verify its owned
QEMU/swtpm processes are gone and port 42223 is no longer listening (`ss -ltn
'sport = :42223'`). If anything remains, investigate that owned session, not
unrelated processes. Preserve failure receipts and non-secret artifact/source
IDs as needed; then remove **only** this test directory (`rm -r -- "$work"`),
including private SSH/signing keys, the hash, credentials and disposable image.
No push, flashing, production tailnet enrollment, TPM-loss recovery or
update/rollback test is implied by a pass.
