# SSH Folder Browser

SSH Folder Browser is a desktop SFTP client for SSH servers. The Python package and command are `ssh2gui`.

Connect with the same command you use in Terminal, then browse, upload, download, rename, and edit remote files. The window opens in the Light theme. Dark and Ocean are under View → Theme, and Colors… changes the background, text, accent, folder, and link colors.

It covers the SSH part of a Cyberduck workflow. FTP, WebDAV, cloud storage, and folder sync are outside this app.

## Install

[pipx](https://pipx.pypa.io/) keeps the app and its libraries separate from the rest of your Python install:

```bash
pipx install ssh2gui
ssh2gui
```

From GitHub before the PyPI release, or to try the current source:

```bash
pipx install git+https://github.com/rezakj/ssh2gui.git
```

From a checkout:

```bash
pipx install .
ssh2gui
```

Python 3.9 or newer is required. PySide6 and Paramiko are the only dependencies.

## Use

1. Enter an SSH command, for example `ssh username@server.example.org`.
2. A private key is optional. Leave the password empty when the SSH agent already has your key.
3. The first time you connect to a server, compare the SHA256 fingerprint with the one from the server administrator. Accepting it writes the key to `~/.ssh/known_hosts`.
4. Drag files onto the list to upload them. Downloads ask for a local folder.

The window title and Help → About show the version. Passwords and key passphrases stay in memory only.

Saved servers, bookmarks, the theme, and the window size are stored in:

- macOS: `~/Library/Application Support/SSH Folder Browser/settings.json`
- Windows: `%APPDATA%\SSH Folder Browser\settings.json`
- Linux: `~/.config/ssh2gui/settings.json`

Shortcuts below use Command on macOS and Control on Windows and Linux.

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

Hidden files stay out of the listing until you turn on Hidden. Uploads, downloads, and duplicates still include them, so a project folder keeps `.gitignore` and similar files.

Transfers run in the background. Cancel leaves any file already copied in place, and a cancelled upload can leave a partial file.

## Security

- Unknown servers are refused until you accept the fingerprint.
- A server whose key changed since `known_hosts` was written is refused. If you trust that change, remove the old line yourself and connect again.
- The app does not disable host-key checking.

## Develop

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
pytest
ssh2gui
```

## Publish to PyPI

The project name on PyPI is `ssh2gui`. From a clean checkout, after [creating an API token](https://pypi.org/manage/account/token/):

```bash
python -m pip install build twine
python -m build
twine check dist/*
twine upload dist/*
```

The repository for this release is [github.com/rezakj/ssh2gui](https://github.com/rezakj/ssh2gui).

## License

MIT. See [LICENSE](LICENSE).
