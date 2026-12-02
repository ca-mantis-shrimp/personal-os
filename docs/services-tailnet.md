# Services over the tailnet

## Prerequisites (Darrion, on the installed services node)

Complete [account and Tailscale enrollment](services-access.md) with a fresh
identity (`sudo tailscale up`), not Tailscale SSH. In the tailnet admin DNS page,
enable **MagicDNS** and **HTTPS certificates**. Check the machine name first:
Certificate Transparency publicly records the full `<machine>.<tailnet>.ts.net`
certificate name, including the tailnet DNS suffix. Use no sensitive names.
Permit only intended tailnet devices/users to reach TCP 443; do not use Funnel.

Radicale must already have its deliberate configuration, bcrypt credentials and
mounted mirror ([calendar runbook](services-sync.md)); do not bypass its gates.
Keep its HTTP listeners on `127.0.0.1:5232` and `[::1]:5232`.

## Enable Radicale HTTPS

On the target, confirm the syntax below in the **packaged** CLI help and inspect
existing mappings to avoid replacing one:

```sh
tailscale version
tailscale serve --help
sudo tailscale serve status
sudo tailscale serve --bg --https=443 http://127.0.0.1:5232
sudo tailscale serve status
```

Expect an HTTPS URL proxying `/` to `http://127.0.0.1:5232`. Serve provisions the
certificate and terminates TLS; Radicale still checks its own username/password.
With `--bg`, Serve resumes after reboot or `tailscale down`/`tailscale up`.

## Check from another tailnet device

Use the full HTTPS hostname printed by Serve, not a bare MagicDNS name:

```sh
curl --fail --show-error --location --user dab \
  'https://<machine>.<tailnet>.ts.net/.well-known/caldav'
```

Curl prompts for **Radicale's** dab password (not the console password); never
put it in argv/logs or disable TLS verification. Confirm discovery redirects to
Radicale successfully. In Android DAVx5, add a login-with-URL account using base
URL `https://<machine>.<tailnet>.ts.net/` and the Radicale credentials. Sync a
throwaway event and verify it in Radicale before using real calendars.

With Radicale stopped or the mirror absent, expect a backend error, not a fallback.
Do not enroll a real tailnet identity in the disposable VM rehearsal.

## Port policy and undo

| Service | Tailnet HTTPS | Local backend / administration |
| --- | --- | --- |
| Radicale | 443 | `http://127.0.0.1:5232` |
| [Jellyfin](services-jellyfin.md) | 8443 | `http://127.0.0.1:8096` |
| Syncthing GUI/REST | None | `127.0.0.1:8384`, [SSH tunnel only](services-syncthing.md) |

Jellyfin: `sudo tailscale serve --bg --https=8443 http://127.0.0.1:8096` after its
configuration/storage gates pass. Undo only that mapping with
`sudo tailscale serve --https=8443 off`; never reset other services' mappings.

Syncthing rejects non-localhost Host headers unless its host check is relaxed;
do not relax it here. Add later hubs through Serve with loopback-only backends.
Remove **only** Radicale's port with `sudo tailscale serve --https=443 off`, then
check `sudo tailscale serve status`. If packaged help requires all original flags
for `off`, include `--bg`. Do not use `serve reset`: it removes other services too.
Undo does not stop Radicale or unenroll the node.

References: [Serve CLI](https://tailscale.com/kb/1242/tailscale-serve),
[HTTPS and name disclosure](https://tailscale.com/kb/1153/enabling-https).
