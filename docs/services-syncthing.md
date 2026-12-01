# Services Syncthing: disposable host rehearsal

Arch services installs the packaged **system** `syncthing@dab.service`, disabled
by preset. It requires account enrollment, the existing configuration condition
and the [storage gate](services-storage.md). The drop-in replaces ExecStart:
`--home=/srv/storage/syncthing` keeps identity/config/index together on the mirror;
`--gui-address=http://127.0.0.1:8384` forces GUI **and REST** to IPv4 loopback.
Self-updates are disabled: binaries belong to the image. Stock sandboxing remains,
with strict filesystem protection, read-only home, no new privileges and only
`/srv/storage/clearhead` and `/srv/storage/syncthing` writable persistent paths.

**Install boundary:** Darrion creates those directories on the mounted mirror,
owned by dab, with the Syncthing home mode 0700. Generate a fresh identity there
as dab, inspect the config, then configure pairing, folders, discovery/relays and
`.stignore` deliberately over an SSH tunnel (for example `ssh -N -L
127.0.0.1:8384:127.0.0.1:8384 dab@SERVICES_HOST`). The ClearHead folder is
`/srv/storage/clearhead`, also dab's ClearHead `data_dir` and vdirsyncer's workspace.
Do not sync Syncthing's own home or copy a real device identity into the image.
No production readiness mechanism is implemented; never create
`/run/personal-os/configuration-ready`. Do not enable the user Syncthing unit.
Merge policy, phone/tailnet exposure, Radicale and real-device pairing are out of
scope. OS rollback does not roll back this mutable state; sync is not backup.

## 1. Build and boot with two disposable disks (host)

In **bash**, follow [services-storage.md steps 1–4](services-storage.md#disposable-host-rehearsal)
exactly: access step 1 supplies private signing/runtime inputs and these arrays,
then storage step 1 creates the two fresh 2 GiB regular files. Summary/build:

```bash
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" summary
scripts/mkosi-arch mini-server-arch "${image[@]}" "${signing[@]}" build
```

Inspect syncthing, the packaged template and drop-ins, signed UKI/PCR/verity and
unchanged optional storage policy. Storage step 2's exact foreground boot is:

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

Keep terminal A foreground; storage steps 3–4 create the **virtual** array and
verify it after reboot. Reuse terminal B's `work`, `ssh_opts` and `guest()` below.
No host disks/shares/sockets, real identities, tailnet enrollment or flashing.
One bounded VM only; preserve failures, no unchanged cold retries. These checks
are **host work still to run**, not a sandbox build/boot claim.

## 2. Refuse without configuration (terminal B)

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active srv-storage.mount
test ! -e /run/personal-os/configuration-ready
! systemctl is-enabled --quiet syncthing@dab.service
systemctl cat --no-pager syncthing@dab.service
syncthing --version
syncthing serve --help | grep -E -- '--home|--gui-address'
systemctl start syncthing@dab.service
! systemctl is-active --quiet syncthing@dab.service
test "$(systemctl show -p ConditionResult --value syncthing@dab.service)" = no
test ! -e /srv/storage/syncthing
test ! -e /home/dab/.local/state/syncthing
SH
```

## 3. Start with synthetic config; check mirror home and loopback GUI

Only in this VM, prepare both fresh homes before starting either daemon. The
second peer's identity/folder live under `/run`, never on a real device. The XML
edits below are **test-only** isolation: no discovery, relays, NAT or default
folder, and loopback-only sync listeners. They are not baked-in install policy.

```bash
guest 'sudo -n sh -se' <<'SH'
set -eu
install -d -m700 -o dab -g dab /srv/storage/syncthing /srv/storage/clearhead /run/syncthing-test
SH
guest 'bash -se' <<'SH'
set -eu
umask 077
test ! -e /srv/storage/syncthing/config.xml
syncthing generate --home=/srv/storage/syncthing --no-port-probing > /run/syncthing-test/server-generate.log 2>&1
syncthing generate --home=/run/syncthing-test/peer --no-port-probing > /run/syncthing-test/peer-generate.log 2>&1
python3 - <<'PY'
from pathlib import Path
import xml.etree.ElementTree as ET
for home, port in ((Path('/srv/storage/syncthing'), 22000),
                   (Path('/run/syncthing-test/peer'), 22001)):
    path = home / 'config.xml'
    tree = ET.parse(path)
    root = tree.getroot()
    for folder in root.findall('folder'):
        root.remove(folder)
    options = root.find('options')
    for node in options.findall('listenAddress'):
        options.remove(node)
    ET.SubElement(options, 'listenAddress').text = f'tcp://127.0.0.1:{port}'
    for key, value in dict(globalAnnounceEnabled='false', localAnnounceEnabled='false',
                           relaysEnabled='false', natEnabled='false', urAccepted='-1',
                           crashReportingEnabled='false', autoUpgradeIntervalH='0').items():
        node = options.find(key)
        if node is None:
            node = ET.SubElement(options, key)
        node.text = value
    tree.write(path, encoding='utf-8', xml_declaration=True)
PY
# Keys are read from the private configs, never put in argv or printed.
cat > /run/syncthing-test/api.py <<'PY'
import json
import urllib.request
import xml.etree.ElementTree as ET
HOMES = {'server': ('/srv/storage/syncthing', 8384),
         'peer': ('/run/syncthing-test/peer', 8385)}
def api(who, path, data=None, method=None, timeout=10):
    home, port = HOMES[who]
    key = ET.parse(home + '/config.xml').findtext('gui/apikey')
    body = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request('http://127.0.0.1:%s/rest%s' % (port, path),
                                    data=body, method=method,
                                    headers={'X-API-Key': key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content = response.read()
    return json.loads(content) if content else None
PY
SH
guest 'sudo -n sh -se' <<'SH'
set -eu
# Waive only this unit's configuration condition AFTER preparing synthetic input.
install -d /run/systemd/system/syncthing@dab.service.d
printf '[Unit]\nConditionPathExists=\n' > /run/systemd/system/syncthing@dab.service.d/90-synthetic.conf
systemctl daemon-reload
systemctl start syncthing@dab.service
systemd-run --unit=syncthing-peer --property=User=dab --property=Group=dab --property=UMask=0077 \
  /usr/bin/syncthing serve --no-browser --no-restart --no-upgrade \
  --home=/run/syncthing-test/peer --gui-address=http://127.0.0.1:8385
SH
# Wait for BOTH GUI/API startup messages, then Ctrl-C; don't poll/restart.
# Filter identity-bearing logs; full failure evidence stays in the guest journal.
guest 'sudo -n journalctl -fu syncthing@dab.service -u syncthing-peer.service --grep="GUI and API listening"'
guest 'sudo -n sh -se' <<'SH'
set -eu
for unit in syncthing@dab.service syncthing-peer.service; do systemctl is-active "$unit"; done
test "$(stat -c %U:%G:%a /srv/storage/syncthing)" = dab:dab:700
test -f /srv/storage/syncthing/config.xml
test -f /srv/storage/syncthing/cert.pem
test -f /srv/storage/syncthing/key.pem
test -d /srv/storage/syncthing/index-v2
test -z "$(find /srv/storage/syncthing ! -user dab -print -quit)"
for path in /home/dab/.local/state/syncthing /home/dab/.config/syncthing /home/dab/Sync; do test ! -e "$path"; done
ss -H -ltn 'sport = :8384' > /run/syncthing-test/listener
awk '$4 != "127.0.0.1:8384" {exit 1} END {if (NR != 1) exit 1}' /run/syncthing-test/listener
systemctl show syncthing@dab.service -p User -p ExecStart -p ProtectSystem -p ProtectHome -p ReadWritePaths -p NoNewPrivileges
# Config, identity and database must all resolve under /srv/storage/syncthing.
sudo -u dab syncthing paths --home=/srv/storage/syncthing
test ! -e /run/personal-os/configuration-ready
SH
```

## 4. Pair over REST and transfer a peer file as dab

Both API endpoints and sync listeners are inside this VM on loopback. This
replaces only the fresh synthetic configs' devices/folders; never run on real
state. REST reads default schemas from the running version rather than guessing.

```bash
guest 'bash -se' <<'SH'
set -eu
cd /run/syncthing-test
python3 - <<'PY'
from pathlib import Path
from api import api
ids = {who: api(who, '/system/status')['myID'] for who in ('server', 'peer')}
for who, other, port, folder_path in (
        ('server', 'peer', 22001, '/srv/storage/clearhead'),
        ('peer', 'server', 22000, '/run/syncthing-test/folder')):
    cfg = api(who, '/config')
    device = api(who, '/config/defaults/device')
    device.update(deviceID=ids[other], name='synthetic-' + other,
                  addresses=[f'tcp://127.0.0.1:{port}'], autoAcceptFolders=False)
    cfg['devices'] = [d for d in cfg['devices'] if d['deviceID'] == ids[who]] + [device]
    folder = api(who, '/config/defaults/folder')
    folder.update(id='rehearsal', label='Synthetic ClearHead', path=folder_path,
                  type='sendreceive', devices=[{'deviceID': value} for value in ids.values()],
                  rescanIntervalS=0, fsWatcherEnabled=True, fsWatcherDelayS=1)
    cfg['folders'] = [folder]
    api(who, '/config', cfg, method='PUT')
    assert not api(who, '/config/restart-required')['requiresRestart']
# Explicit scan avoids waiting for a periodic rescan. Nothing secret in the file.
Path('/run/syncthing-test/folder').mkdir(exist_ok=True)
Path('/run/syncthing-test/folder/peer.txt').write_text('synthetic-syncthing-rehearsal\n')
api('peer', '/db/scan?folder=rehearsal', method='POST')
# Bounded application event long-poll, NOT host resource polling or a cold retry.
# since=0 includes a fast transfer that finished before the first request.
since = 0
for _ in range(2):
    events = api('server', f'/events?since={since}&timeout=60&events=ItemFinished', timeout=65)
    if any(e['data'].get('folder') == 'rehearsal' and e['data'].get('item') == 'peer.txt'
           and not e['data'].get('error') for e in events):
        break
    if events:
        since = events[-1]['id']
else:
    raise RuntimeError('No successful peer.txt transfer within two event waits')
assert Path('/srv/storage/clearhead/peer.txt').read_text() == 'synthetic-syncthing-rehearsal\n'
print('Synthetic peer transfer passed')
PY
test "$(stat -c %U:%G /srv/storage/clearhead/peer.txt)" = dab:dab
SH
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

## 6. Refuse with no storage (even with the configuration waiver)

Define `qmp_remove` from storage **step 5**, then detach only the two synthetic
SCSI data devices after stopping the array. Reboot in the same foreground VM:

```bash
guest 'sudo -n mdadm --stop /dev/md/personal-storage'
qmp_remove storage-b
qmp_remove storage-a
guest 'sudo -n systemctl reboot'
# WAIT for the new boot in terminal A, never relaunch mkosi.
guest 'sudo -n sh -se' <<'SH'
set -eu
systemctl is-active sshd.service
test ! -e /run/personal-os/configuration-ready
! mountpoint -q /srv/storage
# Runtime drop-in vanished on reboot; restore only this test condition waiver.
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
source/artifact receipts, then storage step 7 removes **only** the exact private
`$work` directory, including disposable keys/credentials, image and both disks.
No push, physical writes, real-device pairing or production readiness claim.

References: [Syncthing CLI](https://docs.syncthing.net/users/syncthing.html),
[REST configuration](https://docs.syncthing.net/rest/config.html),
[REST events](https://docs.syncthing.net/rest/events-get.html),
[packaged upstream template](https://github.com/syncthing/syncthing/blob/v2.1.5/etc/linux-systemd/system/syncthing@.service).
The 2026/10/04 Arch extra database selects **2.1.5-1**; its package help confirms
`--home` sets configuration and data directories and `--gui-address` overrides
the listener. Host checks must inspect the actual installed unit/help as above.
