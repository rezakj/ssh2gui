"""Saved servers, bookmarks, and window preferences.

Passwords are never written here.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ssh2gui.theme import COLOR_KEYS, PRESETS, normalize_hex


def default_settings_path():
    override = os.environ.get("SSH2GUI_SETTINGS")

    if override:
        return Path(override).expanduser()

    if sys.platform == "darwin":
        base = (
            Path.home()
            / "Library"
            / "Application Support"
            / "SSH Folder Browser"
        )
    elif sys.platform == "win32":
        root = os.environ.get("APPDATA")
        base = Path(root) if root else Path.home() / "AppData" / "Roaming"
        base = base / "SSH Folder Browser"
    else:
        root = os.environ.get("XDG_CONFIG_HOME")
        base = Path(root).expanduser() if root else Path.home() / ".config"
        base = base / "ssh2gui"

    return base / "settings.json"


def default_settings():
    return {
        "last_command": "",
        "last_key_file": "",
        "show_hidden": False,
        "theme": "light",
        "theme_colors": None,
        "geometry": None,
        "bookmarks": [],
        "recent_folders": [],
        "saved_connections": [],
    }


def _text(value, limit):
    if not isinstance(value, str):
        return ""

    return value.strip()[:limit]


def _clean_geometry(value):
    if not isinstance(value, dict):
        return None

    cleaned = {}

    for key in ("x", "y", "width", "height"):
        number = value.get(key)

        if isinstance(number, bool) or not isinstance(number, int):
            return None

        cleaned[key] = number

    if cleaned["width"] < 900 or cleaned["height"] < 560:
        return None

    return cleaned


def _clean_theme_colors(value):
    if not isinstance(value, dict):
        return None

    cleaned = {}

    for key in COLOR_KEYS:
        parsed = normalize_hex(value.get(key))

        if parsed:
            cleaned[key] = parsed

    return cleaned or None


def load_settings(path=None):
    settings = default_settings()
    path = Path(path) if path is not None else default_settings_path()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return settings

    if not isinstance(raw, dict):
        return settings

    settings["last_command"] = _text(raw.get("last_command"), 1000)
    settings["last_key_file"] = _text(raw.get("last_key_file"), 1000)
    settings["show_hidden"] = bool(raw.get("show_hidden", False))
    theme = _text(raw.get("theme"), 20).lower()
    settings["theme"] = theme if theme in PRESETS else "light"
    settings["theme_colors"] = _clean_theme_colors(raw.get("theme_colors"))
    settings["geometry"] = _clean_geometry(raw.get("geometry"))

    bookmarks = []

    for item in raw.get("bookmarks") or []:
        if not isinstance(item, dict):
            continue

        name = _text(item.get("name"), 200)
        folder = _text(item.get("path"), 2000)
        command = _text(item.get("command"), 1000)

        if name and folder and command:
            bookmarks.append(
                {"name": name, "path": folder, "command": command}
            )

    settings["bookmarks"] = bookmarks[:50]

    recent = []

    for item in raw.get("recent_folders") or []:
        if not isinstance(item, dict):
            continue

        folder = _text(item.get("path"), 2000)
        command = _text(item.get("command"), 1000)

        if folder and command:
            recent.append({"path": folder, "command": command})

    settings["recent_folders"] = recent[:40]

    saved = []

    for item in raw.get("saved_connections") or []:
        if not isinstance(item, dict):
            continue

        command = _text(item.get("command"), 1000)

        if not command:
            continue

        saved.append(
            {
                "command": command,
                "key_file": _text(item.get("key_file"), 1000),
            }
        )

    settings["saved_connections"] = saved[:20]
    return settings


def save_settings(settings, path=None):
    path = Path(path) if path is not None else default_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(settings, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)

    try:
        path.chmod(0o600)
    except OSError:
        pass


def remember_connection(settings, command, key_file):
    saved = [
        item
        for item in settings["saved_connections"]
        if item["command"] != command
    ]
    saved.insert(0, {"command": command, "key_file": key_file or ""})
    settings["saved_connections"] = saved[:20]


def forget_connection(settings, command):
    settings["saved_connections"] = [
        item
        for item in settings["saved_connections"]
        if item["command"] != command
    ]


def add_bookmark(settings, name, path, command):
    bookmarks = [
        item
        for item in settings["bookmarks"]
        if not (item["command"] == command and item["path"] == path)
    ]
    bookmarks.insert(
        0,
        {"name": name, "path": path, "command": command},
    )
    settings["bookmarks"] = bookmarks[:50]


def remove_bookmark(settings, path, command):
    settings["bookmarks"] = [
        item
        for item in settings["bookmarks"]
        if not (item["command"] == command and item["path"] == path)
    ]


def add_recent(settings, path, command):
    recent = [
        item
        for item in settings["recent_folders"]
        if not (item["command"] == command and item["path"] == path)
    ]
    recent.insert(0, {"path": path, "command": command})
    settings["recent_folders"] = recent[:40]
