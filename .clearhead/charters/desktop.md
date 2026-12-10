---
id: 01a15bc6-1057-7252-84ec-d5f8926296f1
alias: desktop
parent: personal-os
state: Active
---
# Desktop

Darrion's desktop (i7-12700K, Intel UHD 770 and RTX 3060 Ti) on personal-os. The Arch desktop today is configured by
hand; sorting what it has is how we learn what the image needs.

## Decided

- 2026-10-20, Darrion: git and the cloud are the integration point between machines, not a portable user. homed
  accounts weren't as portable as hoped ("if im going to do this might as well make it a whole damn bootable
  operating system"). Each piece that travels has one owner: the image (OS), chezmoi (config), git (work),
  1Password (keys and secrets), Syncthing and the vault (bulk data).
- 2026-10-20, Darrion: fewer tools are better unless that costs understandability.
- 2026-10-21, Darrion: the freed 1 TB NVMe goes into the desktop's free M.2 slot, not a portable OS. personal-os is
  installed there alongside Arch, so nothing changes at first; once it holds up, the Arch root disk is wiped instead
  ("then we can wipe the original arch drive instead to make room in a more safe manner"). A portable OS would answer
  portability a second time, at the cost of Secure Boot keys or shim on other machines and one image for all hardware.
  Rescue stays a cheap USB stick (=devbox-rescue-stick).
- 2026-10-21, Darrion: upgrades happen on demand, never on a timer. A rebuild, sysupdate and reboot happen when
  Darrion chooses, so a problem shows up while they are watching ("rather than YOLOing and updating every week").
- 2026-10-21, Darrion: packages from the distribution (pacman, and AUR through an image build step) go in the image;
  pinned release binaries and locked installers (npm, uv, cargo) stay in chezmoi at the user level. chezmoi's pacman
  and AUR lists were removed (chezmoi 2d627bf; the copy is docs/desktop-sort/chezmoi-listed.txt).
- 2026-10-27, Darrion: hardware drivers stay in the image for now, even one only this desktop uses (the DS-620's
  libsane-dsseries), rather than becoming a sysext add-on.

## Proposed, to confirm

Layers, one tool each (facilitator, 2026-10-20; Darrion: "for the most part they look right"):

| Layer | Tool |
|---|---|
| Base image and hardware (Intel, NVIDIA) | mkosi profile |
| Optional /usr: add-ons (Steam, wine) and toolchains | mkosi-built sysext |
| GUI apps | Flatpak |
| Pinned user binaries, npm | chezmoi into `~/.local` |
| Services | systemd units; portable services for daemons |
| Mounts | mount units (`/home` and `/data` are separate disks) |

No distrobox, podman or docker. The desktop's two docker containers had both exited weeks ago, podman had none,
and nothing used quadlets (2026-10-20). Two accounts sharing one Steam library broke games, because Proton's
prefixes are owned by one user and Wine refuses a prefix owned by another.

## Measured (2026-10-20)

- Packages: 412 explicit repo and 98 foreign. chezmoi's packages.yaml lists 318 and 33; every listed repo package
  is installed, and 98 repo plus 66 foreign ones are unlisted (about 20 are paru -debug builds).
- Disks: nvme2n1 holds `/`, `/boot` and swap; nvme0n1 is `/home`; nvme1n1 is `/data` (group `data`, setgid, default
  ACLs); the 1 TB USB NVMe (sda) holds the homed `Darrion` home (28 GB used, last changed 2026-08-09).
- Flatpaks: Logseq, Obsidian, Bottles.

## =retire-neovim-server: the dotfiles submodule (orchestrator, 2026-12-10)

- The user units are inside the `dotfiles/` submodule, pinned at 1338e50 on `personal-os-immutable-hooks`. Remove them
  (and what starts them) with a commit on top of that pin and move the gitlink; the brief makes this advance explicit.
- Don't move the pin to chezmoi `main`: it has diverged by about 150 commits. chezmoi b7924e2 shows what was retired.
- If the sandbox can't commit in the submodule, finish the rest and report exactly what is left.
- The `neovide` package in `mkosi.profiles/desktop` is not named by the brief: leave it, and mention it in the report.
