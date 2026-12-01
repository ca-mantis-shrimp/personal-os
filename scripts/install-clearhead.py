#!/usr/bin/env python3
"""Install the shared, digest-pinned ClearHead release; never run its binaries."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


def download(url, path):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--proto", "=https", "--proto-redir", "=https", "--max-time", "120",
                    "--output", str(path), url], check=True, timeout=150)


def install(source, buildroot, architecture, *, download=None):
    if architecture != "x86-64":
        raise ValueError("ClearHead release requires x86-64")
    pin = json.loads((source / "packages/clearhead/release.json").read_text())
    url = f'{pin["repository"]}/releases/download/{pin["version"]}/{pin["asset"]}'
    fetch = download or globals()["download"]
    with tempfile.TemporaryDirectory(prefix="clearhead-release-") as temporary:
        archive = Path(temporary) / pin["asset"]
        fetch(url, archive)
        with archive.open("rb") as payload:
            digest = hashlib.file_digest(payload, "sha256").hexdigest()
        if digest != pin["sha256"]:
            raise ValueError("ClearHead release checksum mismatch")
        # Validate before publishing. Do not extract archive paths or links: only
        # regular executables, by basename, belong in /usr/bin.
        with tarfile.open(archive, "r:xz") as release:
            executables = []
            names = set()
            for member in release.getmembers():
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("ClearHead archive contains a non-regular file")
                if not member.mode & 0o111:
                    continue
                name = Path(member.name).name
                if name in ("", ".", "..") or name in names:
                    raise ValueError("ClearHead archive has an invalid or duplicate executable")
                names.add(name)
                executables.append(member)
            if "clearhead" not in names:
                raise ValueError("ClearHead archive has no CLI executable")
            bindir = buildroot / "usr/bin"
            bindir.mkdir(parents=True, exist_ok=True, mode=0o755)
            # Public tree modes, independent of the builder's private umask.
            for directory in (buildroot / "usr", bindir):
                directory.chmod(0o755)
            for member in executables:
                target = bindir / Path(member.name).name
                with release.extractfile(member) as payload, target.open("wb") as output:
                    shutil.copyfileobj(payload, output)
                target.chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--buildroot", type=Path, required=True)
    parser.add_argument("--architecture", required=True)
    args = parser.parse_args()
    install(args.source, args.buildroot, args.architecture)


if __name__ == "__main__":
    main()
