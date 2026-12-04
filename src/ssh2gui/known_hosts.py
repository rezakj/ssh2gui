"""Append accepted server keys to an OpenSSH known_hosts file."""

from __future__ import annotations

from pathlib import Path


def known_hosts_path():
    return Path.home() / ".ssh" / "known_hosts"


def host_key_line(hostname, key_type, key_b64):
    return f"{hostname} {key_type} {key_b64}"


def append_known_host(hostname, key_type, key_b64, path=None):
    path = Path(path) if path is not None else known_hosts_path()
    line = host_key_line(hostname, key_type, key_b64)
    parent = path.parent
    created_parent = not parent.exists()
    parent.mkdir(mode=0o700, exist_ok=True)

    if created_parent:
        parent.chmod(0o700)

    existing = ""

    if path.exists():
        existing = path.read_text(encoding="utf-8", errors="replace")

        if line in existing.splitlines():
            return
    else:
        path.touch(mode=0o644)

    with path.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")

        handle.write(line + "\n")
