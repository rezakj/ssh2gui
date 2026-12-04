"""Background SFTP uploads and downloads."""

from __future__ import annotations

import posixpath
import stat
import threading
import time

from PySide6.QtCore import QThread, Signal

from ssh2gui.connection import create_ssh_client
from ssh2gui.util import format_size, iter_upload_files


class TransferCancelled(Exception):
    """The user stopped the transfer."""


class TransferWorker(QThread):
    progress = Signal(int, str)
    succeeded = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, connection, task):
        super().__init__()
        self.connection = connection
        self.task = task
        self._cancel = threading.Event()
        self._last_emit = 0.0
        self._last_percent = -1

    def cancel(self):
        self._cancel.set()

    def _check(self):
        if self._cancel.is_set():
            raise TransferCancelled()

    def _emit(self, done, total, text, force=False):
        if total <= 0:
            percent = 100
        else:
            percent = max(0, min(100, int(done * 100 / total)))

        now = time.monotonic()

        if (
            not force
            and percent != 100
            and now - self._last_emit < 0.1
        ):
            return

        self._last_emit = now
        self._last_percent = percent
        self.progress.emit(percent, text)

    def run(self):
        client = None
        sftp = None

        try:
            self._check()
            self._emit(0, 1, "Connecting for transfer…", force=True)

            client = create_ssh_client(
                self.connection["host"],
                self.connection["username"],
                self.connection.get("password") or "",
                self.connection.get("port") or 22,
                key_filename=self.connection.get("key_filename") or None,
            )
            sftp = client.open_sftp()

            direction = self.task["direction"]

            if direction == "upload":
                message = self._upload(sftp)
            elif direction == "download":
                message = self._download(sftp)
            else:
                raise RuntimeError("Unknown transfer.")

            self.succeeded.emit(message)

        except TransferCancelled:
            self.cancelled.emit()

        except Exception as error:
            self.failed.emit(
                f"{error}\n\nSome files may already have been copied."
            )

        finally:
            try:
                if sftp is not None:
                    sftp.close()
            except Exception:
                pass

            try:
                if client is not None:
                    client.close()
            except Exception:
                pass

    def _upload(self, sftp):
        directories, files = iter_upload_files(
            self.task["local_paths"],
            self.task["remote_dir"],
        )

        for directory in directories:
            self._check()
            ensure_remote_directory(sftp, directory)

        total_bytes = 0

        for local_file, _remote_file in files:
            total_bytes += local_file.stat().st_size

        done = 0

        for local_file, remote_file in files:
            self._check()
            file_done = done
            name = local_file.name

            def callback(transferred, _total, base=file_done, label=name):
                self._check()
                current = base + transferred
                self._emit(
                    current,
                    total_bytes,
                    (
                        f"Uploading {label} — "
                        f"{format_size(current)} / {format_size(total_bytes)}"
                    ),
                )

            sftp.put(str(local_file), remote_file, callback=callback)
            done += local_file.stat().st_size
            self._emit(
                done,
                total_bytes,
                f"Uploading {name} — {format_size(done)} / {format_size(total_bytes)}",
                force=True,
            )

        return f"Upload complete — {len(files)} file(s)."

    def _download(self, sftp):
        files = collect_downloads(
            sftp,
            self.task["items"],
            self.task["local_dir"],
        )
        total_bytes = sum(size for _remote, _local, size in files)
        done = 0

        for remote_file, local_file, size in files:
            self._check()
            local_file.parent.mkdir(parents=True, exist_ok=True)
            file_done = done
            name = local_file.name

            def callback(transferred, _total, base=file_done, label=name):
                self._check()
                current = base + transferred
                self._emit(
                    current,
                    total_bytes,
                    (
                        f"Downloading {label} — "
                        f"{format_size(current)} / {format_size(total_bytes)}"
                    ),
                )

            sftp.get(remote_file, str(local_file), callback=callback)
            done += size
            self._emit(
                done,
                total_bytes,
                (
                    f"Downloading {name} — "
                    f"{format_size(done)} / {format_size(total_bytes)}"
                ),
                force=True,
            )

        return f"Download complete — {len(files)} file(s)."


def ensure_remote_directory(sftp, remote_directory):
    built = ""

    for part in [
        part
        for part in posixpath.normpath(remote_directory).split("/")
        if part
    ]:
        built += "/" + part

        try:
            info = sftp.stat(built)
        except OSError:
            sftp.mkdir(built)
            continue

        if not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(f"{built} exists but is not a folder.")


def collect_downloads(sftp, items, destination):
    files = []

    for item in items:
        local_path = destination / item["name"]

        if item["is_dir"]:
            walk_remote_folder(sftp, item["path"], local_path, files)
        elif item["is_file"]:
            files.append(
                (
                    item["path"],
                    local_path,
                    int(item.get("raw_size") or 0),
                )
            )

    return files


def walk_remote_folder(sftp, remote_folder, local_folder, files, seen=None):
    if seen is None:
        seen = set()

    try:
        real_path = sftp.normalize(remote_folder)
    except OSError:
        real_path = posixpath.normpath(remote_folder)

    if real_path in seen:
        return

    seen.add(real_path)
    local_folder.mkdir(parents=True, exist_ok=True)

    for entry in sftp.listdir_attr(remote_folder):
        name = entry.filename

        if name in (".", ".."):
            continue

        remote_item = posixpath.join(remote_folder, name)
        local_item = local_folder / name
        mode = entry.st_mode or 0
        size = entry.st_size or 0

        if stat.S_ISLNK(mode):
            try:
                info = sftp.stat(remote_item)
            except OSError:
                continue

            mode = info.st_mode or 0
            size = info.st_size or 0

        if stat.S_ISDIR(mode):
            walk_remote_folder(sftp, remote_item, local_item, files, seen)
        else:
            files.append((remote_item, local_item, int(size)))
