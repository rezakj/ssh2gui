"""Pure helpers for paths, SSH command parsing, and the file list."""

from __future__ import annotations

import base64
import getpass
import hashlib
import os
import posixpath
import shlex
from pathlib import Path


_USAGE = (
    "Use the same command you would type in Terminal:\n\n"
    "ssh username@server.example.org\n\n"
    "ssh -p 2222 username@server.example.org\n\n"
    "ssh -i ~/.ssh/id_ed25519 username@server.example.org"
)

_BOOLEAN_FLAGS = {
    "-4",
    "-6",
    "-A",
    "-a",
    "-T",
    "-t",
    "-v",
    "-vv",
    "-vvv",
    "-q",
    "-n",
    "-N",
}


class SSHCommandError(ValueError):
    """The text is not an SSH command this app can use."""


def format_size(size):
    size = float(size or 0)

    if size < 0:
        size = 0

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024

    return f"{size:.1f} TB"


def remote_parent(path):
    parent = posixpath.dirname(str(path).rstrip("/"))
    return parent if parent else "/"


def valid_name(name):
    name = str(name).strip()

    if not name or name in (".", ".."):
        raise ValueError("Enter a valid name.")

    if "/" in name or "\\" in name or "\n" in name or "\x00" in name:
        raise ValueError("Names cannot contain / or \\.")

    return name


def sha256_fingerprint(key_blob):
    digest = hashlib.sha256(key_blob).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


def _has_unsafe_token_text(value):
    return any(character.isspace() or ord(character) < 32 for character in value)


def _parse_port(text):
    if not str(text).isdigit():
        raise SSHCommandError("The port must be a number from 1 to 65535.")

    port = int(text)

    if port < 1 or port > 65535:
        raise SSHCommandError("The port must be a number from 1 to 65535.")

    return port


def parse_ssh_command(command):
    """Parse a normal ssh command into username, host, port, and key file."""
    try:
        tokens = shlex.split(str(command).strip())
    except ValueError as error:
        raise SSHCommandError(
            f"Could not read that command.\n\n{_USAGE}"
        ) from error

    if not tokens or tokens[0] != "ssh":
        raise SSHCommandError(_USAGE)

    port = None
    key_file = None
    target = None
    index = 1

    while index < len(tokens):
        token = tokens[index]

        if token == "-p":
            index += 1
            if index >= len(tokens):
                raise SSHCommandError(
                    "The -p option needs a port number.\n\n" + _USAGE
                )
            port = _parse_port(tokens[index])

        elif token.startswith("-p") and token[2:].isdigit():
            port = _parse_port(token[2:])

        elif token == "-i":
            index += 1
            if index >= len(tokens):
                raise SSHCommandError(
                    "The -i option needs a private key path.\n\n" + _USAGE
                )
            key_file = tokens[index]

        elif token in _BOOLEAN_FLAGS:
            pass

        elif token.startswith("-"):
            raise SSHCommandError(
                f"The option {token} is not supported.\n\n"
                "Supported options are -p for the port and -i for a "
                "private key.\n\n" + _USAGE
            )

        else:
            if target is not None:
                raise SSHCommandError(_USAGE)
            target = token

        index += 1

    if not target:
        raise SSHCommandError(_USAGE)

    if "@" in target:
        username, host = target.split("@", 1)
        if not username:
            raise SSHCommandError(_USAGE)
    else:
        username = ""
        host = target

    if host.startswith("[") and "]" in host:
        host = host[1:host.index("]")]

    host = host.strip()

    if not host or "@" in host:
        raise SSHCommandError(_USAGE)

    if _has_unsafe_token_text(username) or _has_unsafe_token_text(host):
        raise SSHCommandError(_USAGE)

    if not username:
        try:
            username = getpass.getuser()
        except Exception as error:
            raise SSHCommandError(
                "Enter a username, for example ssh username@host."
            ) from error

    if key_file:
        key_file = str(Path(key_file).expanduser())

    return {
        "username": username,
        "host": host,
        "port": 22 if port is None else port,
        "key_file": key_file or "",
    }


def canonical_command(username, host, port, key_file=""):
    parts = ["ssh"]

    if int(port) != 22:
        parts.extend(["-p", str(int(port))])

    if key_file:
        parts.extend(["-i", str(Path(key_file).expanduser())])

    parts.append(f"{username}@{host}")
    return " ".join(shlex.quote(part) for part in parts)


def should_skip_name(name, show_hidden):
    if name in (".", ".."):
        return True

    if name.startswith(".") and not show_hidden:
        return True

    return False


def iter_upload_files(local_paths, remote_dir):
    """List remote directories to create and files to upload.

    Hidden files are included. The caller asked for these paths explicitly.
    """
    directories = []
    files = []

    for raw_path in local_paths:
        local_path = Path(raw_path)

        if local_path.is_file():
            files.append(
                (
                    local_path,
                    posixpath.join(remote_dir, local_path.name),
                )
            )
            continue

        if not local_path.is_dir():
            continue

        remote_root = posixpath.join(remote_dir, local_path.name)
        directories.append(remote_root)

        for root, dirnames, filenames in os.walk(local_path):
            dirnames[:] = sorted(dirnames)
            root_path = Path(root)
            relative = root_path.relative_to(local_path).as_posix()

            if relative == ".":
                remote_folder = remote_root
            else:
                remote_folder = posixpath.join(remote_root, relative)
                directories.append(remote_folder)

            for filename in sorted(filenames):
                files.append(
                    (
                        root_path / filename,
                        posixpath.join(remote_folder, filename),
                    )
                )

    return directories, files


def next_duplicate_path(source_path, is_folder, exists):
    parent = remote_parent(source_path)
    name = posixpath.basename(source_path)

    if is_folder:
        base = name
        extension = ""
    else:
        base, extension = posixpath.splitext(name)

    candidate = posixpath.join(parent, f"{base} copy{extension}")
    number = 2

    while exists(candidate):
        candidate = posixpath.join(
            parent,
            f"{base} copy {number}{extension}",
        )
        number += 1

        if number > 1000:
            raise RuntimeError("Could not find an unused duplicate name.")

    return candidate


def filter_items(items, query):
    query = str(query).strip().casefold()

    if not query:
        return list(items)

    return [
        item
        for item in items
        if query in item["name"].casefold()
    ]


def sort_items(items, column, descending):
    """Sort a remote listing.

    Columns are Name, Type, Size, Modified, Permissions.
    Name keeps folders first. Other columns sort by that value only.
    """
    keys = ("name", "kind", "raw_size", "modified", "permissions")

    if column < 0 or column >= len(keys):
        column = 0

    key_name = keys[column]

    def value(item):
        if key_name == "name":
            return item["name"].casefold()

        if key_name in ("raw_size", "modified"):
            return item.get(key_name) or 0

        return (item.get(key_name) or "").casefold()

    ordered = sorted(items, key=value, reverse=descending)

    if key_name == "name":
        ordered = sorted(ordered, key=lambda item: not item["is_dir"])

    return ordered
