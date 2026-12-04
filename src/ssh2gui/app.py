"""SSH Folder Browser window."""

from __future__ import annotations

import base64
import datetime
import os
import posixpath
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import paramiko
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QFont,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ssh2gui import __version__
from ssh2gui.connection import create_ssh_client
from ssh2gui.known_hosts import append_known_host
from ssh2gui.settings import (
    add_bookmark as save_bookmark,
    add_recent as save_recent,
    forget_connection,
    load_settings,
    remember_connection,
    remove_bookmark,
    save_settings,
)
from ssh2gui.theme import (
    COLOR_KEYS,
    THEME_LABELS,
    build_stylesheet,
    luminance,
    resolve_colors,
)
from ssh2gui.transfer import TransferWorker
from ssh2gui.util import (
    SSHCommandError,
    canonical_command,
    filter_items,
    format_size,
    next_duplicate_path,
    parse_ssh_command,
    remote_parent,
    sha256_fingerprint,
    should_skip_name,
    sort_items,
    valid_name,
)


MAX_EDIT_SIZE = 5 * 1024 * 1024
MAX_PREVIEW_SIZE = 25 * 1024 * 1024
COPY_BUFFER_SIZE = 1024 * 1024

IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff",
}

class _WaitCursor:
    def __enter__(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        return self

    def __exit__(self, exc_type, exc, traceback):
        QApplication.restoreOverrideCursor()
        return False


def monospace_font():
    font = QFont("Menlo")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(12)
    return font


def close_quietly(obj):
    try:
        if obj is not None:
            obj.close()
    except Exception:
        pass


class RemoteTable(QTableWidget):
    """Remote file table that accepts drag-and-drop uploads."""

    paths_dropped = Signal(list)
    return_pressed = Signal()

    def __init__(self, rows, columns):
        super().__init__(rows, columns)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        paths = []

        for url in event.mimeData().urls():
            local_path = url.toLocalFile()

            if local_path:
                paths.append(Path(local_path))

        if paths:
            self.paths_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.return_pressed.emit()
            event.accept()
            return

        super().keyPressEvent(event)


class PromptHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Ask before trusting a server that is not in known_hosts."""

    def __init__(self, parent):
        self.parent = parent

    def missing_host_key(self, client, hostname, key):
        fingerprint = sha256_fingerprint(base64.b64decode(key.get_base64()))
        answer = QMessageBox.question(
            self.parent,
            "Verify SSH Server",
            (
                f"{hostname} is not in your known hosts.\n\n"
                f"Key type: {key.get_name()}\n"
                f"Fingerprint:\n{fingerprint}\n\n"
                "Compare this with the fingerprint from the server "
                "administrator. Trust this server and save the key?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            raise paramiko.SSHException("The server key was not accepted.")

        try:
            append_known_host(hostname, key.get_name(), key.get_base64())
        except OSError as error:
            raise paramiko.SSHException(
                f"The server key was accepted, but it could not be saved "
                f"to known_hosts:\n\n{error}"
            ) from error


class LoginDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Connect to SSH / SFTP Server")
        self.setMinimumWidth(640)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel("Connect to a Remote Server")
        title.setObjectName("dialogHeading")
        layout.addWidget(title)

        example = QLabel(
            "Use the same SSH command you type in Terminal. "
            "Example: <code>ssh username@server.example.org</code>"
        )
        example.setWordWrap(True)
        layout.addWidget(example)

        layout.addWidget(QLabel("Saved servers"))
        self.saved_list = QListWidget()
        self.saved_list.setMinimumHeight(110)
        self.saved_list.itemClicked.connect(self._fill_from_saved)
        self.saved_list.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.saved_list)

        remove = QPushButton("Remove Saved Server")
        remove.clicked.connect(self._remove_saved)
        layout.addWidget(remove)

        layout.addWidget(QLabel("SSH command"))
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("ssh username@server.example.org")
        self.command_input.setText(settings.get("last_command") or "")
        layout.addWidget(self.command_input)

        key_row = QHBoxLayout()
        key_column = QVBoxLayout()
        key_column.addWidget(QLabel("Private key file (optional)"))
        self.key_input = QLineEdit()
        self.key_input.setPlaceholderText("~/.ssh/id_ed25519")
        self.key_input.setText(settings.get("last_key_file") or "")
        self.key_input.textChanged.connect(self._update_password_label)
        key_column.addWidget(self.key_input)
        key_row.addLayout(key_column, 1)
        browse = QPushButton("Browse")
        browse.clicked.connect(self._browse_key)
        key_row.addWidget(browse)
        layout.addLayout(key_row)

        self.password_label = QLabel("")
        layout.addWidget(self.password_label)
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.password_input)

        self.remember_box = QCheckBox("Remember this server")
        self.remember_box.setChecked(True)
        layout.addWidget(self.remember_box)

        note = QLabel(
            "Your password stays in memory only while the app is running. "
            "It is not saved. A new server asks you to check its fingerprint "
            "before connecting."
        )
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        connect = QPushButton("Connect")
        connect.setObjectName("primaryButton")
        connect.setDefault(True)
        connect.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(connect)
        layout.addLayout(buttons)

        self._reload_saved()
        self._update_password_label()

        if self.command_input.text().strip():
            self.password_input.setFocus()
        else:
            self.command_input.setFocus()

    def _reload_saved(self):
        self.saved_list.clear()

        for item in self.settings.get("saved_connections") or []:
            row = QListWidgetItem(item["command"])
            row.setData(Qt.ItemDataRole.UserRole, item["command"])
            self.saved_list.addItem(row)

    def _saved_by_command(self, command):
        for item in self.settings.get("saved_connections") or []:
            if item["command"] == command:
                return item
        return None

    def _fill_from_saved(self, row):
        command = row.data(Qt.ItemDataRole.UserRole)
        saved = self._saved_by_command(command)

        if saved is None:
            return

        self.command_input.setText(saved["command"])
        self.key_input.setText(saved.get("key_file") or "")
        self.remember_box.setChecked(True)
        self.password_input.setFocus()

    def _remove_saved(self):
        row = self.saved_list.currentItem()

        if row is None:
            return

        forget_connection(self.settings, row.data(Qt.ItemDataRole.UserRole))

        try:
            save_settings(self.settings)
        except OSError as error:
            QMessageBox.warning(self, "Could Not Save Settings", str(error))

        self._reload_saved()

    def _browse_key(self):
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Choose Private Key",
            str(Path.home() / ".ssh"),
        )

        if path:
            self.key_input.setText(path)

    def _update_password_label(self):
        if self.key_input.text().strip():
            self.password_label.setText(
                "Key passphrase (leave empty if the key has none)"
            )
            self.password_input.setPlaceholderText("Key passphrase")
        else:
            self.password_label.setText(
                "Password (optional when using an SSH key or agent)"
            )
            self.password_input.setPlaceholderText("SSH password")

    def values(self):
        return {
            "command": self.command_input.text().strip(),
            "password": self.password_input.text(),
            "key_file": self.key_input.text().strip(),
            "remember": self.remember_box.isChecked(),
        }


class TextEditorDialog(QDialog):
    def __init__(self, parent, remote_path, content):
        super().__init__(parent)
        self.setWindowTitle(f"Edit — {posixpath.basename(remote_path)}")
        self.resize(900, 640)

        layout = QVBoxLayout(self)
        path_label = QLabel(remote_path)
        path_label.setObjectName("mutedLabel")
        path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(path_label)

        self.editor = QTextEdit()
        self.editor.setFont(monospace_font())
        self.editor.setPlainText(content)
        self.editor.setAcceptRichText(False)
        layout.addWidget(self.editor)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save Changes")
        save.setObjectName("primaryButton")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def content(self):
        return self.editor.toPlainText()


class PreviewDialog(QDialog):
    def __init__(self, parent, filename, local_file):
        super().__init__(parent)
        self.setWindowTitle(f"Preview — {filename}")
        self.resize(900, 650)

        layout = QVBoxLayout(self)
        heading = QLabel(filename)
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)

        if local_file.suffix.lower() in IMAGE_EXTENSIONS:
            pixmap = QPixmap(str(local_file))

            if pixmap.isNull():
                layout.addWidget(QLabel("Unable to preview this image."))
            else:
                image = QLabel()
                image.setAlignment(Qt.AlignmentFlag.AlignCenter)
                image.setPixmap(
                    pixmap.scaled(
                        1400,
                        950,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(image)
                layout.addWidget(scroll)
        else:
            text = QPlainTextEdit()
            text.setReadOnly(True)
            text.setFont(monospace_font())
            text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

            try:
                text.setPlainText(local_file.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                text.setPlainText(
                    "This is not a UTF-8 text file.\n\n"
                    "Use Open, Open in Browser, or Open With instead."
                )
            except OSError as error:
                text.setPlainText(f"Could not preview file:\n\n{error}")

            layout.addWidget(text)

        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)


class ThemeColorDialog(QDialog):
    """Edit the five colors that drive the rest of the theme."""

    _FIELDS = (
        ("background", "Background"),
        ("text", "Text"),
        ("accent", "Accent"),
        ("folder", "Folders"),
        ("link", "Links"),
    )

    def __init__(self, parent, colors, preset_colors):
        super().__init__(parent)
        self.setWindowTitle("Theme Colors")
        self.setMinimumWidth(420)
        self._colors = dict(colors)
        self._preset = dict(preset_colors)
        self._buttons = {}

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        heading = QLabel("Theme Colors")
        heading.setObjectName("dialogHeading")
        layout.addWidget(heading)

        note = QLabel(
            "These colors restyle the window, buttons, folders, and links. "
            "Reset returns to the selected theme."
        )
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)

        for key, label in self._FIELDS:
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            button = QPushButton(self._colors[key])
            button.clicked.connect(
                lambda _checked=False, name=key: self._pick(name)
            )
            self._paint(button, self._colors[key])
            self._buttons[key] = button
            row.addWidget(button, 1)
            layout.addLayout(row)

        buttons = QHBoxLayout()
        buttons.addStretch()
        reset = QPushButton("Reset")
        reset.clicked.connect(self._reset)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        apply_button = QPushButton("Apply")
        apply_button.setObjectName("primaryButton")
        apply_button.setDefault(True)
        apply_button.clicked.connect(self.accept)
        buttons.addWidget(reset)
        buttons.addWidget(cancel)
        buttons.addWidget(apply_button)
        layout.addLayout(buttons)

    def colors(self):
        return dict(self._colors)

    def _pick(self, key):
        picked = QColorDialog.getColor(
            QColor(self._colors[key]),
            self,
            "Choose Color",
        )

        if not picked.isValid():
            return

        color = picked.name().upper()
        self._colors[key] = color
        button = self._buttons[key]
        button.setText(color)
        self._paint(button, color)

    def _reset(self):
        self._colors = dict(self._preset)

        for key, button in self._buttons.items():
            button.setText(self._colors[key])
            self._paint(button, self._colors[key])

    def _paint(self, button, color):
        ink = "#0F172A" if luminance(color) >= 160 else "#FFFFFF"
        button.setStyleSheet(
            "QPushButton {"
            f"background: {color};"
            f"color: {ink};"
            "border: 1px solid rgba(0, 0, 0, 0.35);"
            "font-weight: bold;"
            "}"
        )


class SSHFolderBrowser(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.ssh_client = None
        self.host = ""
        self.username = ""
        self.password = ""
        self.port = 22
        self.key_filename = ""
        self.connection_command = ""
        self.current_path = "/"
        self.home_path = "/"
        self._all_items = []
        self.back_history = []
        self.forward_history = []
        self.temp_folders = []
        self._worker = None
        self._closing = False
        self.show_hidden = bool(self.settings.get("show_hidden"))
        self.sort_column = 0
        self.sort_descending = False

        self.setWindowTitle(f"SSH Folder Browser {__version__}")
        self.resize(1250, 740)
        self.setMinimumSize(900, 560)
        self.folder_color = QColor("#60A5FA")
        self.link_color = QColor("#C084FC")
        self._apply_theme()

        self._build_ui()
        self._restore_geometry()
        self._update_connection_display()
        self._reset_preview()

        if os.environ.get("SSH2GUI_SKIP_LOGIN") != "1":
            QTimer.singleShot(250, self.connect_to_server)

    # -----------------------------------------------------------------
    # Interface
    # -----------------------------------------------------------------

    def _build_ui(self):
        toolbar = QToolBar("Navigation")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.connect_action = QAction("Connect", self)
        self.connect_action.setShortcut(QKeySequence("Ctrl+K"))
        self.connect_action.triggered.connect(lambda: self.connect_to_server())
        toolbar.addAction(self.connect_action)

        self.disconnect_action = QAction("Disconnect", self)
        self.disconnect_action.triggered.connect(lambda: self.disconnect())
        toolbar.addAction(self.disconnect_action)
        toolbar.addSeparator()

        self.back_action = QAction("←", self)
        self.back_action.setToolTip("Back")
        self.back_action.setShortcut(QKeySequence.StandardKey.Back)
        self.back_action.triggered.connect(self.go_back)
        toolbar.addAction(self.back_action)

        self.forward_action = QAction("→", self)
        self.forward_action.setToolTip("Forward")
        self.forward_action.setShortcut(QKeySequence.StandardKey.Forward)
        self.forward_action.triggered.connect(self.go_forward)
        toolbar.addAction(self.forward_action)

        self.up_action = QAction("↑ Up", self)
        self.up_action.setShortcut(QKeySequence("Alt+Up"))
        self.up_action.triggered.connect(self.go_up)
        toolbar.addAction(self.up_action)

        self.home_action = QAction("⌂ Home", self)
        self.home_action.setShortcut(QKeySequence("Alt+Home"))
        self.home_action.triggered.connect(self.go_home)
        toolbar.addAction(self.home_action)

        self.refresh_action = QAction("Refresh", self)
        self.refresh_action.setShortcut(QKeySequence.StandardKey.Refresh)
        self.refresh_action.triggered.connect(self.refresh_folder)
        toolbar.addAction(self.refresh_action)

        self.hidden_action = QAction("Hidden", self)
        self.hidden_action.setCheckable(True)
        self.hidden_action.setChecked(self.show_hidden)
        self.hidden_action.setShortcut(QKeySequence("Ctrl+Shift+."))
        self.hidden_action.setToolTip("Show files whose names start with a dot")
        self.hidden_action.toggled.connect(self.toggle_hidden)
        toolbar.addAction(self.hidden_action)
        toolbar.addSeparator()

        self.upload_files_action = QAction("Upload Files", self)
        self.upload_files_action.setShortcut(QKeySequence("Ctrl+Shift+U"))
        self.upload_files_action.triggered.connect(self.upload_files)
        toolbar.addAction(self.upload_files_action)

        self.upload_folder_action = QAction("Upload Folder", self)
        self.upload_folder_action.triggered.connect(self.upload_folder)
        toolbar.addAction(self.upload_folder_action)

        self.download_action = QAction("Download", self)
        self.download_action.triggered.connect(self.download_selected)
        toolbar.addAction(self.download_action)

        self.new_folder_action = QAction("New Folder", self)
        self.new_folder_action.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.new_folder_action.triggered.connect(self.create_folder)
        toolbar.addAction(self.new_folder_action)

        self._build_menus()

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        top_row = QHBoxLayout()
        self.connection_label = QLabel("Not connected")
        self.connection_label.setObjectName("connectionLabel")
        top_row.addWidget(self.connection_label)
        top_row.addStretch()
        self.bookmark_button = QPushButton("★ Bookmark")
        self.bookmark_button.clicked.connect(self.add_bookmark)
        top_row.addWidget(self.bookmark_button)
        root.addLayout(top_row)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Remote path"))
        self.path_input = QLineEdit()
        self.path_input.setPlaceholderText("Not connected")
        self.path_input.returnPressed.connect(self.go_to_typed_path)
        path_row.addWidget(self.path_input, 1)
        copy_button = QPushButton("Copy")
        copy_button.clicked.connect(self.copy_path)
        path_row.addWidget(copy_button)
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.setMaximumWidth(220)
        self.filter_input.textChanged.connect(lambda _text: self.populate_table())
        path_row.addWidget(self.filter_input)
        root.addLayout(path_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_sidebar())

        self.table = RemoteTable(0, 5)
        self.table.setObjectName("fileTable")
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QTableWidget.SelectionMode.ExtendedSelection
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        self.table.cellDoubleClicked.connect(
            lambda *_args: self.open_selected_item()
        )
        self.table.return_pressed.connect(self.open_selected_item)
        self.table.itemSelectionChanged.connect(self._update_preview)
        self.table.paths_dropped.connect(self.upload_paths)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.sectionClicked.connect(self._sort_by_column)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 140)
        self.table.setColumnWidth(4, 120)
        splitter.addWidget(self.table)
        splitter.addWidget(self._build_preview_panel())
        splitter.setSizes([190, 760, 250])
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self.table)
        copy_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        copy_shortcut.activated.connect(self._copy_selection_or_folder)
        delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.table)
        delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        delete_shortcut.activated.connect(self.delete_selected)
        rename_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F2), self.table)
        rename_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        rename_shortcut.activated.connect(self.rename_selected)

        transfer_row = QHBoxLayout()
        self.transfer_label = QLabel("Ready")
        transfer_row.addWidget(self.transfer_label, 1)
        self.transfer_progress = QProgressBar()
        self.transfer_progress.setRange(0, 100)
        self.transfer_progress.setValue(0)
        self.transfer_progress.setMaximumWidth(260)
        transfer_row.addWidget(self.transfer_progress)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel_transfer)
        self.cancel_button.setVisible(False)
        transfer_row.addWidget(self.cancel_button)
        root.addLayout(transfer_row)

        self.status_label = QLabel("Enter an SSH command to connect.")
        self.status_label.setObjectName("statusLabel")
        root.addWidget(self.status_label)
        self.populate_table()

    def _build_menus(self):
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.connect_action)
        file_menu.addAction(self.disconnect_action)
        file_menu.addSeparator()
        file_menu.addAction(self.upload_files_action)
        file_menu.addAction(self.upload_folder_action)
        file_menu.addAction(self.download_action)
        file_menu.addSeparator()
        quit_action = QAction("Quit SSH Folder Browser", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu("Edit")
        edit_menu.addAction(self.new_folder_action)
        rename_action = QAction("Rename", self)
        rename_action.triggered.connect(self.rename_selected)
        edit_menu.addAction(rename_action)
        duplicate_action = QAction("Duplicate", self)
        duplicate_action.triggered.connect(self.duplicate_selected)
        edit_menu.addAction(duplicate_action)
        delete_action = QAction("Delete Permanently", self)
        delete_action.triggered.connect(self.delete_selected)
        edit_menu.addAction(delete_action)
        copy_action = QAction("Copy Remote Path", self)
        copy_action.triggered.connect(self._copy_selection_or_folder)
        edit_menu.addAction(copy_action)

        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction(self.back_action)
        view_menu.addAction(self.forward_action)
        view_menu.addAction(self.up_action)
        view_menu.addAction(self.home_action)
        view_menu.addAction(self.refresh_action)
        view_menu.addSeparator()
        view_menu.addAction(self.hidden_action)
        self._build_theme_menu(view_menu)
        filter_action = QAction("Filter", self)
        filter_action.setShortcut(QKeySequence.StandardKey.Find)
        filter_action.triggered.connect(self._focus_filter)
        view_menu.addAction(filter_action)

        help_menu = self.menuBar().addMenu("Help")
        about_action = QAction("About SSH Folder Browser", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    def _build_theme_menu(self, view_menu):
        theme_menu = view_menu.addMenu("Theme")
        group = QActionGroup(self)
        group.setExclusive(True)
        self._theme_actions = {}

        for key, label in THEME_LABELS:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(self.settings.get("theme") == key)
            action.triggered.connect(
                lambda _checked=False, name=key: self._choose_theme(name)
            )
            group.addAction(action)
            theme_menu.addAction(action)
            self._theme_actions[key] = action

        theme_menu.addSeparator()
        colors_action = QAction("Colors…", self)
        colors_action.triggered.connect(self._edit_theme_colors)
        theme_menu.addAction(colors_action)

    def _choose_theme(self, name):
        self.settings["theme"] = name
        self.settings["theme_colors"] = None
        action = self._theme_actions.get(name)

        if action is not None:
            action.setChecked(True)

        self._apply_theme()
        self._persist()

    def _edit_theme_colors(self):
        theme_name = self.settings.get("theme") or "dark"
        current = resolve_colors(theme_name, self.settings.get("theme_colors"))
        preset = resolve_colors(theme_name, None)
        dialog = ThemeColorDialog(self, current, preset)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        chosen = dialog.colors()

        if all(chosen.get(key) == preset[key] for key in COLOR_KEYS):
            self.settings["theme_colors"] = None
        else:
            self.settings["theme_colors"] = {
                key: chosen[key] for key in COLOR_KEYS
            }

        self._apply_theme()
        self._persist()

    def _apply_theme(self):
        colors = resolve_colors(
            self.settings.get("theme"),
            self.settings.get("theme_colors"),
        )
        self.folder_color = QColor(colors["folder"])
        self.link_color = QColor(colors["link"])
        sheet = build_stylesheet(colors)
        self.setStyleSheet(sheet)
        app = QApplication.instance()

        if app is not None:
            app.setStyleSheet(sheet)

        if getattr(self, "table", None) is not None:
            self.populate_table()

    def _build_sidebar(self):
        self.sidebar = QTreeWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setHeaderHidden(True)
        self.sidebar.itemActivated.connect(self._sidebar_activated)
        self.sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sidebar.customContextMenuRequested.connect(self._sidebar_menu)

        favorites = QTreeWidgetItem(["FAVORITES"])
        favorites.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.sidebar.addTopLevelItem(favorites)

        home_item = QTreeWidgetItem(["⌂  Home"])
        home_item.setData(0, Qt.ItemDataRole.UserRole, "home")
        self.sidebar.addTopLevelItem(home_item)

        self.bookmark_title = QTreeWidgetItem(["BOOKMARKS"])
        self.bookmark_title.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.sidebar.addTopLevelItem(self.bookmark_title)

        self.recent_title = QTreeWidgetItem(["RECENT"])
        self.recent_title.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.sidebar.addTopLevelItem(self.recent_title)
        self.sidebar.expandAll()
        return self.sidebar

    def _build_preview_panel(self):
        panel = QWidget()
        panel.setObjectName("previewPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)

        title = QLabel("Preview")
        title.setObjectName("panelHeading")
        layout.addWidget(title)

        self.preview_icon = QLabel("◌")
        self.preview_icon.setObjectName("previewIcon")
        self.preview_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.preview_icon)

        self.preview_name = QLabel("Select a file")
        self.preview_name.setObjectName("previewName")
        self.preview_name.setWordWrap(True)
        layout.addWidget(self.preview_name)

        self.preview_type = QLabel("")
        self.preview_type.setObjectName("mutedLabel")
        self.preview_type.setWordWrap(True)
        layout.addWidget(self.preview_type)

        self.preview_path = QLabel("")
        self.preview_path.setObjectName("mutedLabel")
        self.preview_path.setWordWrap(True)
        self.preview_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.preview_path)
        layout.addStretch()

        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview_selected)
        layout.addWidget(self.preview_button)

        self.browser_button = QPushButton("Open in Browser")
        self.browser_button.clicked.connect(self.open_selected_in_browser)
        layout.addWidget(self.browser_button)

        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("primaryButton")
        self.open_button.clicked.connect(self.open_selected_from_preview)
        layout.addWidget(self.open_button)
        return panel

    def _focus_filter(self):
        self.filter_input.setFocus()
        self.filter_input.selectAll()

    def _restore_geometry(self):
        geometry = self.settings.get("geometry")

        if not geometry:
            return

        if geometry["x"] < -50 or geometry["y"] < -50:
            return

        self.setGeometry(
            geometry["x"],
            geometry["y"],
            geometry["width"],
            geometry["height"],
        )

    def _capture_geometry(self):
        rectangle = self.geometry()
        self.settings["geometry"] = {
            "x": int(rectangle.x()),
            "y": int(rectangle.y()),
            "width": int(rectangle.width()),
            "height": int(rectangle.height()),
        }

    def _persist(self):
        try:
            save_settings(self.settings)
        except OSError as error:
            self.status_label.setText(f"Could not save settings: {error}")

    def show_about(self):
        QMessageBox.about(
            self,
            "About SSH Folder Browser",
            (
                f"<b>SSH Folder Browser</b> {__version__}<br><br>"
                "A desktop SFTP browser for SSH servers.<br>"
                "Package and command: <b>ssh2gui</b><br><br>"
                "Passwords stay in memory and are not saved. "
                "Server keys are checked against ~/.ssh/known_hosts."
            ),
        )

    # -----------------------------------------------------------------
    # Connection
    # -----------------------------------------------------------------

    def is_connected(self):
        if self.ssh_client is None:
            return False

        try:
            transport = self.ssh_client.get_transport()
            return transport is not None and transport.is_active()
        except Exception:
            return False

    def close_client(self):
        close_quietly(self.ssh_client)
        self.ssh_client = None

    def transfer_running(self):
        return self._worker is not None and self._worker.isRunning()

    def _connection_args(self):
        return {
            "host": self.host,
            "username": self.username,
            "password": self.password,
            "port": self.port,
            "key_filename": self.key_filename or None,
        }

    def _location_text(self):
        location = f"{self.username}@{self.host}"

        if self.port != 22:
            location += f":{self.port}"

        return location

    def _update_connection_display(self):
        connected = self.is_connected()
        self.disconnect_action.setEnabled(connected)
        self.back_action.setEnabled(connected and bool(self.back_history))
        self.forward_action.setEnabled(connected and bool(self.forward_history))
        self.up_action.setEnabled(connected)
        self.home_action.setEnabled(connected)
        self.refresh_action.setEnabled(connected)
        self.upload_files_action.setEnabled(connected)
        self.upload_folder_action.setEnabled(connected)
        self.download_action.setEnabled(connected)
        self.new_folder_action.setEnabled(connected)
        self.bookmark_button.setEnabled(connected)

        if connected:
            location = self._location_text()
            self.connection_label.setText(f"Connected • {location}")
            self.setWindowTitle(f"SSH Folder Browser {__version__} — {location}")
            self.path_input.setText(self.current_path)
        else:
            self.connection_label.setText("Not connected")
            self.setWindowTitle(f"SSH Folder Browser {__version__}")
            self.path_input.setText("")

    def connect_to_server(self):
        if self.transfer_running():
            QMessageBox.information(
                self,
                "Transfer In Progress",
                "Cancel the transfer before connecting to another server.",
            )
            return

        dialog = LoginDialog(self, self.settings)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        values = dialog.values()

        try:
            parsed = parse_ssh_command(values["command"])
        except SSHCommandError as error:
            QMessageBox.warning(self, "Invalid SSH Command", str(error))
            return

        key_file = values["key_file"] or parsed["key_file"]

        if key_file:
            key_file = str(Path(key_file).expanduser())

            if not Path(key_file).is_file():
                QMessageBox.warning(
                    self,
                    "Private Key Not Found",
                    f"Private key not found:\n\n{key_file}",
                )
                return
        else:
            key_file = ""

        command = canonical_command(
            parsed["username"],
            parsed["host"],
            parsed["port"],
            key_file,
        )
        client = None
        sftp = None

        try:
            self.status_label.setText("Connecting securely…")
            QApplication.processEvents()
            self.close_client()
            client = create_ssh_client(
                parsed["host"],
                parsed["username"],
                values["password"],
                parsed["port"],
                key_filename=key_file or None,
                host_key_policy=PromptHostKeyPolicy(self),
            )
            sftp = client.open_sftp()
            remote_home = sftp.normalize(".")
            self.ssh_client = client
            client = None
            self.host = parsed["host"]
            self.username = parsed["username"]
            self.password = values["password"]
            self.port = parsed["port"]
            self.key_filename = key_file
            self.connection_command = command
            self.home_path = remote_home
            self.current_path = remote_home
            self.back_history = []
            self.forward_history = []
            self.settings["last_command"] = values["command"]
            self.settings["last_key_file"] = key_file

            if values["remember"]:
                remember_connection(self.settings, command, key_file)
            else:
                forget_connection(self.settings, command)

            self._refresh_sidebar()
            self.refresh_folder()
            self._persist()
        except paramiko.AuthenticationException:
            self._connection_failed(
                "Login failed. Check the username, password, and private key."
            )
        except paramiko.PasswordRequiredException:
            self._connection_failed(
                "That private key needs a passphrase. Enter it in the "
                "password field and connect again."
            )
        except paramiko.BadHostKeyException as error:
            self._connection_failed(
                "This server's key does not match ~/.ssh/known_hosts.\n\n"
                f"{error}\n\n"
                "The connection was refused. If the server was rebuilt and "
                "you trust the new key, remove the old line from known_hosts "
                "and connect again."
            )
        except (socket.timeout, TimeoutError):
            self._connection_failed("Timed out while connecting.")
        except Exception as error:
            self._connection_failed(f"Could not connect:\n\n{error}")
        finally:
            close_quietly(sftp)
            close_quietly(client)

    def _connection_failed(self, message):
        QMessageBox.critical(self, "Connection Failed", message)
        self.disconnect(show_login=False)

    def reconnect_if_needed(self):
        if self.is_connected():
            return

        if not self.host or not self.username:
            raise RuntimeError("Not connected.")

        self.close_client()
        self.ssh_client = create_ssh_client(
            self.host,
            self.username,
            self.password,
            self.port,
            key_filename=self.key_filename or None,
        )

    def open_sftp(self):
        self.reconnect_if_needed()
        return self.ssh_client.open_sftp()

    def disconnect(self, show_login=True):
        if self.transfer_running():
            QMessageBox.information(
                self,
                "Transfer In Progress",
                "Cancel the transfer before disconnecting.",
            )
            return

        self.close_client()
        self.host = ""
        self.username = ""
        self.password = ""
        self.port = 22
        self.key_filename = ""
        self.connection_command = ""
        self.current_path = "/"
        self.home_path = "/"
        self._all_items = []
        self.back_history = []
        self.forward_history = []
        self.table.setRowCount(0)
        self._reset_preview()
        self._refresh_sidebar()
        self._update_connection_display()
        self.status_label.setText("Disconnected.")

        if show_login and not self._closing:
            QTimer.singleShot(200, self.connect_to_server)

    # -----------------------------------------------------------------
    # Sidebar and navigation
    # -----------------------------------------------------------------

    def _refresh_sidebar(self):
        self.bookmark_title.takeChildren()
        self.recent_title.takeChildren()
        command = self.connection_command
        shown = 0

        for item in self.settings.get("bookmarks") or []:
            if item["command"] != command:
                continue

            row = QTreeWidgetItem([f"★  {item['name']}"])
            row.setData(
                0,
                Qt.ItemDataRole.UserRole,
                ("bookmark", item["path"]),
            )
            self.bookmark_title.addChild(row)

        for item in self.settings.get("recent_folders") or []:
            if item["command"] != command:
                continue

            label = posixpath.basename(item["path"].rstrip("/")) or item["path"]
            row = QTreeWidgetItem([f"◷  {label}"])
            row.setData(
                0,
                Qt.ItemDataRole.UserRole,
                ("recent", item["path"]),
            )
            self.recent_title.addChild(row)
            shown += 1

            if shown == 8:
                break

        self.sidebar.expandAll()

    def _sidebar_activated(self, item, _column):
        data = item.data(0, Qt.ItemDataRole.UserRole)

        if data == "home":
            self.go_home()
        elif isinstance(data, tuple) and len(data) == 2:
            self.navigate_to(data[1])

    def _sidebar_menu(self, position):
        item = self.sidebar.itemAt(position)

        if item is None:
            return

        data = item.data(0, Qt.ItemDataRole.UserRole)

        if not (isinstance(data, tuple) and data[0] == "bookmark"):
            return

        menu = QMenu(self)
        action = menu.addAction("Remove Bookmark")
        action.triggered.connect(
            lambda: self._remove_bookmark(data[1])
        )
        menu.exec(self.sidebar.viewport().mapToGlobal(position))

    def add_bookmark(self):
        if not self.is_connected():
            return

        default_name = posixpath.basename(self.current_path.rstrip("/")) or "Home"
        name, accepted = QInputDialog.getText(
            self,
            "Add Bookmark",
            "Bookmark name:",
            text=default_name,
        )

        if not accepted or not name.strip():
            return

        save_bookmark(
            self.settings,
            name.strip(),
            self.current_path,
            self.connection_command,
        )
        self._refresh_sidebar()
        self._persist()
        self.status_label.setText("Bookmark added.")

    def _remove_bookmark(self, path):
        remove_bookmark(self.settings, path, self.connection_command)
        self._refresh_sidebar()
        self._persist()
        self.status_label.setText("Bookmark removed.")

    def _remember_folder(self, path):
        if not self.connection_command:
            return

        save_recent(self.settings, path, self.connection_command)
        self._refresh_sidebar()
        self._persist()

    def copy_path(self):
        if self.current_path and self.host:
            QApplication.clipboard().setText(self.current_path)
            self.status_label.setText("Remote path copied.")

    def _copy_selection_or_folder(self):
        selected = self.selected_items()

        if selected:
            QApplication.clipboard().setText(
                "\n".join(item["path"] for item in selected)
            )
            if len(selected) == 1:
                self.status_label.setText("Remote path copied.")
            else:
                self.status_label.setText(f"Copied {len(selected)} paths.")
            return

        self.copy_path()

    def go_to_typed_path(self):
        path = self.path_input.text().strip()

        if path:
            self.navigate_to(path)

    def navigate_to(self, new_path, add_history=True):
        if not self.host:
            return

        new_path = posixpath.normpath(new_path)

        if new_path == self.current_path:
            self.refresh_folder()
            return

        sftp = None

        try:
            sftp = self.open_sftp()
            info = sftp.stat(new_path)

            if not stat.S_ISDIR(info.st_mode):
                raise RuntimeError("That item is not a folder.")

            if add_history:
                self.back_history.append(self.current_path)
                self.forward_history = []

            self.current_path = new_path
            self._remember_folder(new_path)
            self.refresh_folder()
        except Exception as error:
            QMessageBox.warning(self, "Could Not Open Folder", str(error))
        finally:
            close_quietly(sftp)

    def go_back(self):
        if not self.back_history:
            return

        self.forward_history.append(self.current_path)
        self.current_path = self.back_history.pop()
        self.refresh_folder()

    def go_forward(self):
        if not self.forward_history:
            return

        self.back_history.append(self.current_path)
        self.current_path = self.forward_history.pop()
        self.refresh_folder()

    def go_up(self):
        self.navigate_to(remote_parent(self.current_path))

    def go_home(self):
        self.navigate_to(self.home_path)

    def toggle_hidden(self, checked):
        self.show_hidden = bool(checked)
        self.settings["show_hidden"] = self.show_hidden
        self._persist()

        if self.is_connected():
            self.refresh_folder()

    # -----------------------------------------------------------------
    # Listing
    # -----------------------------------------------------------------

    def refresh_folder(self):
        if not self.host:
            return

        sftp = None

        try:
            self.status_label.setText("Loading folder…")
            QApplication.processEvents()
            sftp = self.open_sftp()
            entries = sftp.listdir_attr(self.current_path)
            self._all_items = []

            for entry in entries:
                if should_skip_name(entry.filename, self.show_hidden):
                    continue

                remote_path = posixpath.join(self.current_path, entry.filename)
                mode = entry.st_mode or 0
                is_link = stat.S_ISLNK(mode)
                size = entry.st_size or 0
                modified = entry.st_mtime or 0
                broken = False

                if is_link:
                    try:
                        target = sftp.stat(remote_path)
                        mode = target.st_mode or 0
                        size = target.st_size or 0
                        modified = target.st_mtime or 0
                    except OSError:
                        broken = True

                is_directory = (not broken) and stat.S_ISDIR(mode)

                if broken:
                    kind = "Broken link"
                elif is_directory and is_link:
                    kind = "Folder link"
                elif is_directory:
                    kind = "Folder"
                elif is_link:
                    kind = "File link"
                else:
                    kind = "File"

                self._all_items.append({
                    "name": entry.filename,
                    "path": remote_path,
                    "is_dir": is_directory,
                    "is_file": (not is_directory) and (not broken),
                    "is_link": is_link,
                    "kind": kind,
                    "size": "" if is_directory or broken else format_size(size),
                    "raw_size": 0 if is_directory or broken else int(size),
                    "modified": 0 if broken else modified,
                    "permissions": "" if broken else stat.filemode(mode),
                })

            self.populate_table()
            self._update_connection_display()
        except Exception as error:
            QMessageBox.warning(
                self,
                "Folder Error",
                f"Could not load:\n\n{self.current_path}\n\n{error}",
            )
        finally:
            close_quietly(sftp)

    def _sort_by_column(self, index):
        if index == self.sort_column:
            self.sort_descending = not self.sort_descending
        else:
            self.sort_column = index
            self.sort_descending = index in (2, 3)

        self.populate_table()

    def populate_table(self):
        items = sort_items(
            filter_items(self._all_items, self.filter_input.text()),
            self.sort_column,
            self.sort_descending,
        )
        labels = ["Name", "Type", "Size", "Modified", "Permissions"]

        if 0 <= self.sort_column < len(labels):
            arrow = " ↓" if self.sort_descending else " ↑"
            labels[self.sort_column] += arrow

        self.table.blockSignals(True)

        try:
            self.table.setRowCount(len(items))
            self.table.setHorizontalHeaderLabels(labels)

            for row, item in enumerate(items):
                icon = "📁" if item["is_dir"] else "📄"

                if item["is_link"]:
                    icon = "↗ " + icon

                name_item = QTableWidgetItem(f"{icon}  {item['name']}")
                name_item.setData(Qt.ItemDataRole.UserRole, item)

                if item["is_dir"]:
                    name_item.setForeground(self.folder_color)
                    font = name_item.font()
                    font.setBold(True)
                    name_item.setFont(font)
                elif item["is_link"]:
                    name_item.setForeground(self.link_color)

                modified = ""

                if item["modified"]:
                    modified = datetime.datetime.fromtimestamp(
                        item["modified"]
                    ).strftime("%Y-%m-%d %H:%M")

                self.table.setItem(row, 0, name_item)
                self.table.setItem(row, 1, QTableWidgetItem(item["kind"]))
                self.table.setItem(row, 2, QTableWidgetItem(item["size"]))
                self.table.setItem(row, 3, QTableWidgetItem(modified))
                self.table.setItem(
                    row,
                    4,
                    QTableWidgetItem(item["permissions"]),
                )
        finally:
            self.table.blockSignals(False)

        self._update_preview()
        self._set_listing_status()

    def _set_listing_status(self):
        if not self.host:
            return

        shown = self.table.rowCount()
        total = len(self._all_items)

        if self.filter_input.text().strip() and shown != total:
            label = f"{shown} of {total} items"
        else:
            label = f"{total} item(s)"

        self.status_label.setText(f"{label} • {self.current_path}")

    def selected_items(self):
        rows = sorted({
            index.row()
            for index in self.table.selectionModel().selectedRows()
        })
        selected = []

        for row in rows:
            cell = self.table.item(row, 0)

            if cell is not None:
                selected.append(cell.data(Qt.ItemDataRole.UserRole))

        return selected

    def open_selected_item(self):
        selected = self.selected_items()

        if len(selected) != 1:
            return

        item = selected[0]

        if item["is_dir"]:
            self.navigate_to(item["path"])
        elif item["is_file"]:
            self.open_file(item)

    # -----------------------------------------------------------------
    # Preview and context menu
    # -----------------------------------------------------------------

    def _reset_preview(self):
        self.preview_icon.setText("◌")
        self.preview_name.setText("Select a file")
        self.preview_type.setText("")
        self.preview_path.setText("")
        self.preview_button.setEnabled(False)
        self.browser_button.setEnabled(False)
        self.open_button.setEnabled(False)

    def _update_preview(self):
        selected = self.selected_items()

        if len(selected) != 1:
            self._reset_preview()
            return

        item = selected[0]

        if item["is_dir"]:
            icon = "↗ 📁" if item["is_link"] else "📁"
        elif item["is_link"]:
            icon = "↗ 📄"
        else:
            icon = "📄"

        details = item["kind"]

        if item["size"]:
            details += f" • {item['size']}"

        if item["permissions"]:
            details += f" • {item['permissions']}"

        self.preview_icon.setText(icon)
        self.preview_name.setText(item["name"])
        self.preview_type.setText(details)
        self.preview_path.setText(item["path"])
        self.preview_button.setEnabled(item["is_file"])
        self.browser_button.setEnabled(item["is_file"])
        self.open_button.setEnabled(item["is_file"] or item["is_dir"])

    def preview_selected(self):
        selected = self.selected_items()

        if len(selected) == 1 and selected[0]["is_file"]:
            self.preview_file(selected[0])

    def open_selected_in_browser(self):
        selected = self.selected_items()

        if len(selected) == 1 and selected[0]["is_file"]:
            self.open_in_browser(selected[0])

    def open_selected_from_preview(self):
        selected = self.selected_items()

        if len(selected) != 1:
            return

        item = selected[0]

        if item["is_dir"]:
            self.navigate_to(item["path"])
        elif item["is_file"]:
            self.open_file(item)

    def show_context_menu(self, position):
        selected = self.selected_items()

        if not selected:
            return

        menu = QMenu(self)

        if len(selected) == 1:
            item = selected[0]

            if item["is_dir"]:
                menu.addAction(
                    "Open Folder",
                    lambda item=item: self.navigate_to(item["path"]),
                )
                menu.addAction("Download Folder…", self.download_selected)
            elif item["is_file"]:
                menu.addAction("Open", lambda item=item: self.open_file(item))
                menu.addAction(
                    "Open With…",
                    lambda item=item: self.open_with(item),
                )
                menu.addAction(
                    "Open in Browser",
                    lambda item=item: self.open_in_browser(item),
                )
                menu.addAction(
                    "Preview",
                    lambda item=item: self.preview_file(item),
                )
                menu.addAction(
                    "Edit Text File",
                    lambda item=item: self.edit_file(item),
                )
                menu.addAction("Download…", self.download_selected)

            menu.addSeparator()
            menu.addAction("Duplicate", self.duplicate_selected)
            menu.addAction("Rename", self.rename_selected)
        else:
            menu.addAction("Download…", self.download_selected)

        menu.addAction("Copy Remote Path", self._copy_selection_or_folder)
        menu.addAction("Delete Permanently", self.delete_selected)
        menu.exec(self.table.viewport().mapToGlobal(position))

    # -----------------------------------------------------------------
    # Transfers
    # -----------------------------------------------------------------

    def _require_idle_connection(self):
        if not self.is_connected():
            QMessageBox.information(
                self,
                "Not Connected",
                "Connect to a server first.",
            )
            return False

        if self.transfer_running():
            QMessageBox.information(
                self,
                "Transfer In Progress",
                "Wait for the current transfer to finish, or cancel it.",
            )
            return False

        return True

    def confirm_replace(self, names):
        if not names:
            return True

        preview = "\n".join(f"• {name}" for name in names[:12])

        if len(names) > 12:
            preview += f"\n• …and {len(names) - 12} more"

        answer = QMessageBox.question(
            self,
            "Replace Existing Items?",
            (
                "These names already exist. Files with the same name will "
                "be replaced. Other files in those folders are left as "
                f"they are.\n\n{preview}"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _remote_names_present(self, names):
        sftp = None

        try:
            sftp = self.open_sftp()
            found = []

            for name in names:
                remote_path = posixpath.join(self.current_path, name)

                try:
                    sftp.lstat(remote_path)
                except OSError:
                    continue

                found.append(name)

            return found
        finally:
            close_quietly(sftp)

    def upload_files(self):
        filenames, _selected = QFileDialog.getOpenFileNames(
            self,
            "Choose Files to Upload",
            str(Path.home()),
        )

        if filenames:
            self.upload_paths([Path(name) for name in filenames])

    def upload_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Choose Folder to Upload",
            str(Path.home()),
        )

        if folder:
            self.upload_paths([Path(folder)])

    def upload_paths(self, paths):
        if not paths or not self._require_idle_connection():
            return

        try:
            existing = self._remote_names_present([path.name for path in paths])
        except Exception as error:
            QMessageBox.critical(self, "Upload Failed", str(error))
            return

        if not self.confirm_replace(existing):
            return

        self._start_transfer({
            "direction": "upload",
            "local_paths": [Path(path) for path in paths],
            "remote_dir": self.current_path,
        })

    def download_selected(self):
        selected = [
            item
            for item in self.selected_items()
            if item["is_dir"] or item["is_file"]
        ]

        if not selected:
            QMessageBox.information(
                self,
                "No Selection",
                "Select files or folders to download.",
            )
            return

        if not self._require_idle_connection():
            return

        destination = QFileDialog.getExistingDirectory(
            self,
            "Choose Download Destination",
            str(Path.home() / "Downloads"),
        )

        if not destination:
            return

        destination = Path(destination)
        existing = [
            item["name"]
            for item in selected
            if (destination / item["name"]).exists()
        ]

        if not self.confirm_replace(existing):
            return

        plain = [
            {
                "name": item["name"],
                "path": item["path"],
                "is_dir": item["is_dir"],
                "is_file": item["is_file"],
                "raw_size": item.get("raw_size") or 0,
            }
            for item in selected
        ]
        self._start_transfer({
            "direction": "download",
            "items": plain,
            "local_dir": destination,
        })

    def _start_transfer(self, task):
        self._worker = TransferWorker(self._connection_args(), task)
        self._worker.progress.connect(self._on_transfer_progress)
        self._worker.succeeded.connect(self._on_transfer_succeeded)
        self._worker.failed.connect(self._on_transfer_failed)
        self._worker.cancelled.connect(self._on_transfer_cancelled)
        self._worker.finished.connect(self._on_transfer_finished)
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.transfer_progress.setValue(0)
        self.transfer_label.setText("Starting transfer…")
        self._worker.start()

    def cancel_transfer(self):
        if self._worker is not None:
            self._worker.cancel()
            self.cancel_button.setEnabled(False)
            self.transfer_label.setText("Cancelling…")

    def _on_transfer_progress(self, percent, text):
        if self._closing:
            return

        self.transfer_progress.setValue(percent)
        self.transfer_label.setText(text)

    def _on_transfer_succeeded(self, message):
        if self._closing:
            return

        self.transfer_progress.setValue(100)
        self.transfer_label.setText(message)
        self.status_label.setText(message)

        if self.is_connected():
            self.refresh_folder()

    def _on_transfer_failed(self, message):
        if self._closing:
            return

        self.transfer_label.setText("Transfer failed")
        QMessageBox.critical(self, "Transfer Failed", message)

        if self.is_connected():
            self.refresh_folder()

    def _on_transfer_cancelled(self):
        if self._closing:
            return

        self.transfer_label.setText(
            "Transfer cancelled. Some files may already have been copied."
        )

        if self.is_connected():
            self.refresh_folder()

    def _on_transfer_finished(self):
        self.cancel_button.setEnabled(False)
        self.cancel_button.setVisible(False)
        worker = self._worker
        self._worker = None

        if worker is not None:
            worker.deleteLater()

    # -----------------------------------------------------------------
    # Open, preview, edit
    # -----------------------------------------------------------------

    def _download_temp_file(self, item):
        sftp = None

        try:
            sftp = self.open_sftp()
            folder = Path(tempfile.mkdtemp(prefix="ssh2gui-"))
            self.temp_folders.append(folder)
            local_file = folder / item["name"]
            sftp.get(item["path"], str(local_file))
            return local_file
        finally:
            close_quietly(sftp)

    def open_file(self, item):
        try:
            self.status_label.setText("Downloading file to open…")
            QApplication.processEvents()

            with _WaitCursor():
                local_file = self._download_temp_file(item)

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(local_file)))
            self.status_label.setText(f"Opened: {item['name']}")
        except Exception as error:
            QMessageBox.warning(self, "Could Not Open File", str(error))

    def open_in_browser(self, item):
        try:
            self.status_label.setText("Downloading file for browser…")
            QApplication.processEvents()

            with _WaitCursor():
                local_file = self._download_temp_file(item)

            if sys.platform == "darwin":
                try:
                    subprocess.run(
                        ["open", "-a", "Google Chrome", str(local_file)],
                        check=True,
                    )
                except (OSError, subprocess.CalledProcessError):
                    QDesktopServices.openUrl(
                        QUrl.fromLocalFile(str(local_file))
                    )
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(local_file)))

            self.status_label.setText(f"Opened in browser: {item['name']}")
        except Exception as error:
            QMessageBox.warning(self, "Could Not Open in Browser", str(error))

    def open_with(self, item):
        app_path, _selected = QFileDialog.getOpenFileName(
            self,
            "Choose Application",
            "/Applications" if sys.platform == "darwin" else str(Path.home()),
            "Applications (*.app);;All Files (*)",
        )

        if not app_path:
            return

        try:
            with _WaitCursor():
                local_file = self._download_temp_file(item)

            if sys.platform == "darwin":
                subprocess.run(
                    ["open", "-a", app_path, str(local_file)],
                    check=True,
                )
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(local_file)))

            self.status_label.setText(
                f"Opened {item['name']} with {Path(app_path).stem}."
            )
        except Exception as error:
            QMessageBox.warning(self, "Open With Failed", str(error))

    def preview_file(self, item):
        sftp = None

        try:
            sftp = self.open_sftp()
            info = sftp.stat(item["path"])

            if info.st_size > MAX_PREVIEW_SIZE:
                raise RuntimeError(
                    f"This file is {format_size(info.st_size)}. "
                    "It is too large for preview."
                )

            close_quietly(sftp)
            sftp = None

            with _WaitCursor():
                local_file = self._download_temp_file(item)

            PreviewDialog(self, item["name"], local_file).exec()
        except Exception as error:
            QMessageBox.warning(self, "Preview Not Available", str(error))
        finally:
            close_quietly(sftp)

    def edit_file(self, item):
        sftp = None

        try:
            sftp = self.open_sftp()
            info = sftp.stat(item["path"])

            if info.st_size > MAX_EDIT_SIZE:
                raise RuntimeError("Files larger than 5 MB cannot be edited here.")

            with sftp.open(item["path"], "rb") as remote_file:
                raw = remote_file.read()

            close_quietly(sftp)
            sftp = None

            if b"\x00" in raw:
                raise RuntimeError(
                    "This file looks binary. It cannot be edited as text."
                )

            content = raw.decode("utf-8")
            dialog = TextEditorDialog(self, item["path"], content)

            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            new_content = dialog.content().encode("utf-8")

            if len(new_content) > MAX_EDIT_SIZE:
                raise RuntimeError("Edited content exceeds the 5 MB limit.")

            sftp = self.open_sftp()
            temporary_path = item["path"] + ".ssh2gui-tmp"

            with sftp.open(temporary_path, "wb") as remote_file:
                remote_file.write(new_content)

            try:
                sftp.posix_rename(temporary_path, item["path"])
            except OSError:
                sftp.remove(item["path"])
                sftp.rename(temporary_path, item["path"])

            self.refresh_folder()
            self.status_label.setText(f"Saved: {item['name']}")
        except UnicodeDecodeError:
            QMessageBox.warning(
                self,
                "Not a Text File",
                "This file is not UTF-8 text.",
            )
        except Exception as error:
            QMessageBox.warning(self, "Could Not Edit File", str(error))
        finally:
            close_quietly(sftp)

    # -----------------------------------------------------------------
    # Create, rename, duplicate, delete
    # -----------------------------------------------------------------

    def create_folder(self):
        name, accepted = QInputDialog.getText(
            self,
            "Create Folder",
            "New folder name:",
        )

        if not accepted:
            return

        sftp = None

        try:
            name = valid_name(name)
            sftp = self.open_sftp()
            sftp.mkdir(posixpath.join(self.current_path, name))
            self.refresh_folder()
            message = f"Created folder: {name}."

            if name.startswith(".") and not self.show_hidden:
                message += " Turn on Hidden to see it."

            self.status_label.setText(message)
        except Exception as error:
            QMessageBox.warning(self, "Could Not Create Folder", str(error))
        finally:
            close_quietly(sftp)

    def rename_selected(self):
        selected = self.selected_items()

        if len(selected) != 1:
            QMessageBox.information(
                self,
                "Select One Item",
                "Select one file or folder to rename.",
            )
            return

        item = selected[0]
        new_name, accepted = QInputDialog.getText(
            self,
            "Rename",
            "New name:",
            text=item["name"],
        )

        if not accepted:
            return

        sftp = None

        try:
            new_name = valid_name(new_name)

            if new_name == item["name"]:
                return

            new_path = posixpath.join(remote_parent(item["path"]), new_name)
            sftp = self.open_sftp()
            sftp.rename(item["path"], new_path)
            self.refresh_folder()
            self.status_label.setText(f"Renamed to: {new_name}")
        except Exception as error:
            QMessageBox.warning(self, "Could Not Rename", str(error))
        finally:
            close_quietly(sftp)

    def duplicate_selected(self):
        selected = self.selected_items()

        if len(selected) != 1:
            QMessageBox.information(
                self,
                "Select One Item",
                "Select one file or folder to duplicate.",
            )
            return

        item = selected[0]
        sftp = None

        try:
            sftp = self.open_sftp()

            def exists(path, client=sftp):
                try:
                    client.lstat(path)
                    return True
                except OSError:
                    return False

            destination = next_duplicate_path(
                item["path"],
                item["is_dir"],
                exists,
            )
            self.status_label.setText("Duplicating…")
            QApplication.processEvents()

            if item["is_dir"]:
                self._duplicate_remote_folder(sftp, item["path"], destination)
            else:
                self._copy_remote_file(sftp, item["path"], destination)

            self.refresh_folder()
            self.status_label.setText(
                f"Duplicated as: {posixpath.basename(destination)}"
            )
        except Exception as error:
            QMessageBox.warning(self, "Could Not Duplicate", str(error))
        finally:
            close_quietly(sftp)

    def _copy_remote_file(self, sftp, source_path, destination_path):
        with sftp.open(source_path, "rb") as source:
            with sftp.open(destination_path, "wb") as destination:
                while True:
                    chunk = source.read(COPY_BUFFER_SIZE)

                    if not chunk:
                        break

                    destination.write(chunk)

    def _duplicate_remote_folder(
        self,
        sftp,
        source_folder,
        destination_folder,
        seen=None,
    ):
        if seen is None:
            seen = set()

        try:
            real_path = sftp.normalize(source_folder)
        except OSError:
            real_path = posixpath.normpath(source_folder)

        if real_path in seen:
            return

        seen.add(real_path)
        sftp.mkdir(destination_folder)

        for entry in sftp.listdir_attr(source_folder):
            if entry.filename in (".", ".."):
                continue

            source_item = posixpath.join(source_folder, entry.filename)
            destination_item = posixpath.join(
                destination_folder,
                entry.filename,
            )
            info = sftp.lstat(source_item)

            if stat.S_ISLNK(info.st_mode or 0):
                try:
                    followed = sftp.stat(source_item)
                except OSError:
                    continue

                if stat.S_ISDIR(followed.st_mode or 0):
                    self._duplicate_remote_folder(
                        sftp,
                        source_item,
                        destination_item,
                        seen,
                    )
                else:
                    self._copy_remote_file(sftp, source_item, destination_item)
                continue

            if stat.S_ISDIR(info.st_mode or 0):
                self._duplicate_remote_folder(
                    sftp,
                    source_item,
                    destination_item,
                    seen,
                )
            else:
                self._copy_remote_file(sftp, source_item, destination_item)

    def delete_selected(self):
        selected = self.selected_items()

        if not selected:
            return

        names = "\n".join(f"• {item['name']}" for item in selected)
        answer = QMessageBox.warning(
            self,
            "Delete Permanently?",
            (
                "These remote items will be permanently deleted:\n\n"
                f"{names}\n\nThis cannot be undone."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if answer != QMessageBox.StandardButton.Yes:
            return

        sftp = None

        try:
            sftp = self.open_sftp()

            for item in selected:
                if posixpath.normpath(item["path"]) == posixpath.normpath(
                    self.home_path
                ):
                    raise RuntimeError("The Home folder cannot be deleted.")

                self._recursive_delete(sftp, item["path"])

            self.refresh_folder()
            self.status_label.setText(f"Deleted {len(selected)} item(s).")
        except Exception as error:
            QMessageBox.warning(self, "Could Not Delete", str(error))
        finally:
            close_quietly(sftp)

    def _recursive_delete(self, sftp, remote_path):
        info = sftp.lstat(remote_path)

        if stat.S_ISLNK(info.st_mode or 0):
            sftp.remove(remote_path)
            return

        if stat.S_ISDIR(info.st_mode or 0):
            for entry in sftp.listdir_attr(remote_path):
                self._recursive_delete(
                    sftp,
                    posixpath.join(remote_path, entry.filename),
                )

            sftp.rmdir(remote_path)
        else:
            sftp.remove(remote_path)

    # -----------------------------------------------------------------
    # Close
    # -----------------------------------------------------------------

    def closeEvent(self, event):
        if self.transfer_running():
            answer = QMessageBox.question(
                self,
                "Transfer In Progress",
                "A transfer is still running. Stop it and quit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )

            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

            self._closing = True
            self._worker.cancel()
            self._worker.wait(8000)
        else:
            self._closing = True

        self._capture_geometry()

        try:
            save_settings(self.settings)
        except OSError:
            pass

        self.close_client()

        for folder in self.temp_folders:
            shutil.rmtree(folder, ignore_errors=True)

        event.accept()


def main(argv=None):
    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("SSH Folder Browser")
    app.setApplicationDisplayName("SSH Folder Browser")
    app.setOrganizationName("ssh2gui")
    app.setApplicationVersion(__version__)

    window = SSHFolderBrowser()
    window.show()
    return app.exec()
