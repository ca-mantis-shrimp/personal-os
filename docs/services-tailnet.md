# Services over the tailnet

## Prerequisites (Darrion, on the installed services node)

Complete [account and Tailscale enrollment](services-access.md) with a fresh
identity (`sudo tailscale up`), not Tailscale SSH. In the tailnet admin DNS page,
enable **MagicDNS** and **HTTPS certificates**. Check the machine name first:
Certificate Transparency publicly records the full `<machine>.<tailnet>.ts.net`
certificate name, including the tailnet DNS suffix. A generated tailnet name
obscures the owner's identity, but does not hide the machine name. Use no
sensitive names. HTTPS does not make the node public: tailnet access policy still
applies; permit only intended devices/users to reach TCP 443. Do not use Funnel.

Radicale must already have its deliberate configuration, bcrypt credentials and
mounted mirror ([calendar runbook](services-sync.md)). This does not enable it,
create a readiness marker, or bypass either service gate. Keep its HTTP listeners
on `127.0.0.1:5232` and `[::1]:5232`.

## Enable Radicale HTTPS

On the target, inspect the **packaged** CLI before changing anything; Serve syntax
has changed across releases. Confirm `--bg`, `--https` and the HTTP proxy target
syntax below in its help, and inspect existing mappings to avoid replacing one:

```sh
tailscale version
tailscale serve --help
sudo tailscale serve status
sudo tailscale serve --bg --https=443 http://127.0.0.1:5232
sudo tailscale serve status
```

Expect a tailnet-only HTTPS URL proxying `/` to `http://127.0.0.1:5232`.
Tailscale provisions/renews the certificate and terminates TLS; Radicale still
checks its own username/password. `--bg` persists across daemon/node restarts in
tailscaled's state under `/var/lib/tailscale` on encrypted root. No image change,
new systemd unit or certificate-copying job is needed. Do not copy node state.

## Check from another tailnet device

Use the exact full HTTPS hostname printed by Serve, not a bare MagicDNS name.
With that device connected to the tailnet and allowed by its access policy:

```sh
curl --fail --show-error --location --user dab \
  'https://<machine>.<tailnet>.ts.net/.well-known/caldav'
```

Curl prompts for **Radicale's** dab password (not the console password); never
put it in argv/logs or disable TLS verification. Confirm discovery redirects to
Radicale successfully. In Android DAVx5, add a login-with-URL account using base
URL `https://<machine>.<tailnet>.ts.net/` and the Radicale credentials. Sync a
throwaway event and verify it in Radicale before using real calendars.

With Radicale stopped or the mirror absent, Serve returns a backend error;
there is no alternate backend, storage fallback or direct network listener.
This is Darrion's install-time acceptance, not a VM test: no real tailnet
identity/enrollment is permitted in the disposable VM rehearsal.

## Port policy and undo

| Service | Tailnet HTTPS | Local backend / administration |
| --- | --- | --- |
| Radicale | 443 | `http://127.0.0.1:5232` |
| Jellyfin (future `=services-jellyfin`) | Own distinct HTTPS port, decided when added | Loopback only; no mapping yet |
| Syncthing GUI/REST | None | `127.0.0.1:8384`, [SSH tunnel only](services-syncthing.md) |

Syncthing rejects non-localhost Host headers unless its host check is relaxed;
do not relax it here. Add later hubs through Serve with loopback-only backends.
Remove **only** Radicale's port with `sudo tailscale serve --https=443 off`, then
check `sudo tailscale serve status`. Do not use `serve reset`: it removes other
services too. Undo does not stop Radicale or unenroll the node.

References: [Serve CLI](https://tailscale.com/kb/1242/tailscale-serve),
[HTTPS and name disclosure](https://tailscale.com/kb/1153/enabling-https).
