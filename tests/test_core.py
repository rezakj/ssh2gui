"""Tests for SSH command parsing, listings, and saved settings."""

import pytest

from ssh2gui.known_hosts import append_known_host, host_key_line
from ssh2gui.theme import build_stylesheet, resolve_colors
from ssh2gui.settings import (
    add_bookmark,
    load_settings,
    remember_connection,
    save_settings,
)
from ssh2gui.util import (
    SSHCommandError,
    canonical_command,
    filter_items,
    format_size,
    iter_upload_files,
    next_duplicate_path,
    parse_ssh_command,
    remote_parent,
    sha256_fingerprint,
    should_skip_name,
    sort_items,
    valid_name,
)


def test_format_size():
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(1536) == "1.5 KB"


def test_remote_parent():
    assert remote_parent("/") == "/"
    assert remote_parent("/a") == "/"
    assert remote_parent("/a/b/") == "/a"


def test_valid_name_allows_hidden_files():
    assert valid_name(" .env ") == ".env"

    with pytest.raises(ValueError):
        valid_name("../secret")

    with pytest.raises(ValueError):
        valid_name(".")


def test_parse_ssh_command_variants():
    plain = parse_ssh_command("ssh user@server.example.org")
    assert plain == {
        "username": "user",
        "host": "server.example.org",
        "port": 22,
        "key_file": "",
    }

    custom = parse_ssh_command(
        "ssh -v -p 2222 -i ~/keys/id_ed25519 user@server.example.org"
    )
    assert custom["port"] == 2222
    assert custom["username"] == "user"
    assert custom["host"] == "server.example.org"
    assert custom["key_file"].endswith("/keys/id_ed25519")

    attached = parse_ssh_command("ssh -p2222 user@host")
    assert attached["port"] == 2222

    trailing = parse_ssh_command("ssh user@host -p 2200")
    assert trailing["port"] == 2200


def test_parse_ssh_command_uses_local_user_when_omitted():
    import getpass

    parsed = parse_ssh_command("ssh server.example.org")
    assert parsed["username"] == getpass.getuser()
    assert parsed["host"] == "server.example.org"


def test_parse_ssh_command_rejects_unsupported_options():
    with pytest.raises(SSHCommandError):
        parse_ssh_command("ssh -o ProxyJump=bastion user@host")

    with pytest.raises(SSHCommandError):
        parse_ssh_command("please connect")

    with pytest.raises(SSHCommandError):
        parse_ssh_command("ssh user@host extra")


def test_canonical_command_round_trip_quotes_key_path():
    command = canonical_command("me", "host.example", 22, "/tmp/my key")
    parsed = parse_ssh_command(command)

    assert parsed["username"] == "me"
    assert parsed["host"] == "host.example"
    assert parsed["port"] == 22
    assert parsed["key_file"] == "/tmp/my key"


def test_fingerprint_matches_openssh_sha256_shape():
    fingerprint = sha256_fingerprint(b"abc")
    assert fingerprint.startswith("SHA256:")
    assert not fingerprint.endswith("=")
    assert len(fingerprint) == len("SHA256:") + 43


def test_hidden_names_follow_the_view_toggle():
    assert should_skip_name(".env", show_hidden=False)
    assert not should_skip_name(".env", show_hidden=True)
    assert should_skip_name(".", show_hidden=True)


def test_upload_listing_includes_hidden_files(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "README").write_text("hi")
    (folder / ".env").write_text("secret")
    nested = folder / ".github"
    nested.mkdir()
    (nested / "workflow.yml").write_text("name: test")
    (tmp_path / "notes.txt").write_text("n")

    directories, files = iter_upload_files(
        [folder, tmp_path / "notes.txt"],
        "/home/user",
    )

    remote_files = {remote for _local, remote in files}
    assert "/home/user/project/README" in remote_files
    assert "/home/user/project/.env" in remote_files
    assert "/home/user/project/.github/workflow.yml" in remote_files
    assert "/home/user/notes.txt" in remote_files
    assert "/home/user/project" in directories
    assert "/home/user/project/.github" in directories


def test_duplicate_names_skip_existing_paths():
    existing = {"/data/report copy.txt", "/data/report copy 2.txt"}

    path = next_duplicate_path(
        "/data/report.txt",
        False,
        lambda candidate: candidate in existing,
    )

    assert path == "/data/report copy 3.txt"


def test_sort_keeps_folders_first_and_filter_is_case_insensitive():
    items = [
        {"name": "zeta", "is_dir": False, "kind": "File", "raw_size": 5, "modified": 2, "permissions": "-rw-r--r--"},
        {"name": "Alpha", "is_dir": True, "kind": "Folder", "raw_size": 0, "modified": 1, "permissions": "drwxr-xr-x"},
        {"name": "mid", "is_dir": False, "kind": "File", "raw_size": 50, "modified": 3, "permissions": "-rw-r--r--"},
    ]

    by_name = sort_items(items, 0, False)
    assert [item["name"] for item in by_name] == ["Alpha", "mid", "zeta"]

    by_size = sort_items(items, 2, True)
    assert [item["name"] for item in by_size] == ["mid", "zeta", "Alpha"]

    assert [item["name"] for item in filter_items(items, "ALP")] == ["Alpha"]


def test_settings_round_trip_drops_corrupt_entries(tmp_path):
    path = tmp_path / "settings.json"
    save_settings(
        {
            "last_command": "ssh me@host",
            "last_key_file": "/tmp/key",
            "show_hidden": True,
            "geometry": {"x": 10, "y": 20, "width": 1000, "height": 700},
            "bookmarks": [
                {"name": "Work", "path": "/work", "command": "ssh me@host"},
                {"name": "", "path": "/nope", "command": "ssh me@host"},
            ],
            "recent_folders": [],
            "saved_connections": [],
            "password": "should-not-matter",
        },
        path,
    )

    loaded = load_settings(path)
    assert loaded["show_hidden"] is True
    assert loaded["geometry"]["width"] == 1000
    assert loaded["bookmarks"] == [
        {"name": "Work", "path": "/work", "command": "ssh me@host"}
    ]
    assert "password" not in loaded
    assert oct(path.stat().st_mode & 0o777) == oct(0o600)


def test_settings_survive_invalid_json(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{", encoding="utf-8")
    loaded = load_settings(path)
    assert loaded["saved_connections"] == []
    assert loaded["show_hidden"] is False


def test_remember_connection_moves_latest_to_the_top():
    settings = load_settings("/this/file/does/not/exist.json")
    remember_connection(settings, "ssh a@one", "")
    remember_connection(settings, "ssh b@two", "/tmp/key")
    remember_connection(settings, "ssh a@one", "/tmp/other")

    assert [item["command"] for item in settings["saved_connections"]] == [
        "ssh a@one",
        "ssh b@two",
    ]
    assert settings["saved_connections"][0]["key_file"] == "/tmp/other"


def test_add_bookmark_replaces_same_folder():
    settings = load_settings("/this/file/does/not/exist.json")
    add_bookmark(settings, "Old", "/data", "ssh me@host")
    add_bookmark(settings, "New", "/data", "ssh me@host")

    assert settings["bookmarks"] == [
        {"name": "New", "path": "/data", "command": "ssh me@host"}
    ]


def test_known_host_append_is_idempotent(tmp_path):
    path = tmp_path / "ssh" / "known_hosts"
    append_known_host("example.test", "ssh-ed25519", "AAAA", path)
    append_known_host("example.test", "ssh-ed25519", "AAAA", path)

    text = path.read_text(encoding="utf-8")
    assert text == host_key_line("example.test", "ssh-ed25519", "AAAA") + "\n"


def test_known_host_append_keeps_existing_line_break(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_text("old.example ssh-ed25519 BBBB", encoding="utf-8")

    append_known_host("[host.example]:2222", "ssh-ed25519", "CCCC", path)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "old.example ssh-ed25519 BBBB",
        "[host.example]:2222 ssh-ed25519 CCCC",
    ]


def test_theme_presets_and_custom_colors():
    dark = resolve_colors("dark", None)
    assert dark["background"] == "#111827"
    light = resolve_colors("light", None)
    assert light["background"] == "#F8FAFC"
    assert resolve_colors("nope", None)["background"] == light["background"]

    custom = resolve_colors("dark", {"accent": "#abc", "background": "not-a-color"})
    assert custom["accent"] == "#AABBCC"
    assert custom["background"] == "#111827"

    light = resolve_colors("light", {"folder": "#112233"})
    sheet = build_stylesheet(light)
    assert "#F8FAFC" in sheet
    assert "#112233" in sheet
    assert "__" not in sheet


def test_settings_keep_a_known_theme(tmp_path):
    path = tmp_path / "settings.json"
    save_settings(
        {
            "last_command": "",
            "last_key_file": "",
            "show_hidden": False,
            "theme": "ocean",
            "theme_colors": {
                "background": "#111111",
                "text": "#eeeeee",
                "accent": "#00aa00",
                "folder": "#22cc22",
                "link": "#cc22cc",
            },
            "geometry": None,
            "bookmarks": [],
            "recent_folders": [],
            "saved_connections": [],
        },
        path,
    )
    loaded = load_settings(path)
    assert loaded["theme"] == "ocean"
    assert loaded["theme_colors"]["accent"] == "#00AA00"

    save_settings({"theme": "rainbow", "theme_colors": {"accent": "blue"}}, path)
    loaded = load_settings(path)
    assert loaded["theme"] == "light"
    assert loaded["theme_colors"] is None
