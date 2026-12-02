# Source from the repository root in terminal B of docs/services-syncthing.md.
# Requires its disposable VM and the storage rehearsal's guest() SSH function.
# Test-only XML/REST setup: never use against real Syncthing state.

syncthing_prepare() {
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
}

syncthing_check() {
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
test ! -e /etc/personal-os/configured/syncthing@dab
SH
}

syncthing_transfer() {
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
}
