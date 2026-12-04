# SSH Folder Browser

SSH Folder Browser is a desktop SFTP client for SSH servers. Install the `ssh2gui` package, then run the `ssh2gui` command.

Connect with the same command you use in Terminal. Browse, upload, download, rename, and edit remote files. The window opens in the Light theme. Dark and Ocean are under View → Theme, and Colors… changes the background, text, accent, folder, and link colors.

[Dashboard](https://rezakj.github.io/ssh2gui/) · [PyPI](https://pypi.org/project/ssh2gui/) · [GitHub](https://github.com/rezakj/ssh2gui)

## Install

Python 3.9 or newer is required. PySide6 and Paramiko are installed with the package.

[pipx](https://pipx.pypa.io/) keeps the app separate from your other Python projects:

```bash
pipx install ssh2gui
ssh2gui
```

Or install into the current environment:

```bash
pip install ssh2gui
ssh2gui
```

## Connect

1. Enter an SSH command, for example `ssh username@server.example.org`.
2. A private key is optional. Leave the password empty when the SSH agent already has your key.
3. The first time you connect, compare the SHA256 fingerprint with the one from the server administrator. Accepting it writes the key to `~/.ssh/known_hosts`.
4. Drag files onto the list to upload them. Downloads ask for a local folder.

The window title and Help → About show the version. Passwords and key passphrases stay in memory only.

A picture walkthrough is on the [dashboard](https://rezakj.github.io/ssh2gui/).

## Files and transfers

Hidden files stay out of the listing until you turn on Hidden. Uploads, downloads, and duplicates still include them, so a project folder keeps `.gitignore` and similar files.

Transfers run in the background. Cancel leaves any file already copied in place, and a cancelled upload can leave a partial file.

Saved servers, bookmarks, the theme, and the window size are stored in:

| System | Settings file |
| --- | --- |
| macOS | `~/Library/Application Support/SSH Folder Browser/settings.json` |
| Windows | `%APPDATA%\SSH Folder Browser\settings.json` |
| Linux | `~/.config/ssh2gui/settings.json` |

## Shortcuts

Command on macOS. Control on Windows and Linux.

| Action | Shortcut |
| --- | --- |
| Connect | Command+K |
| Refresh | Command+R |
| Filter | Command+F |
| New folder | Command+Shift+N |
| Upload files | Command+Shift+U |
| Delete | Command+Delete |
| Rename | F2 |
| Copy remote path | Command+C while the file list is focused |
| Show hidden files | Command+Shift+. |

## Security

Unknown servers are refused until you accept the fingerprint. A server whose key changed since `known_hosts` was written is refused. If you trust that change, remove the old line yourself and connect again. The app does not turn host-key checking off.

## Develop

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
pytest
ssh2gui
```

## License

MIT. See [LICENSE](LICENSE).
