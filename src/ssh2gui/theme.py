"""Theme presets and the stylesheet built from them."""

from __future__ import annotations


COLOR_KEYS = ("background", "text", "accent", "folder", "link")

PRESETS = {
    "dark": {
        "background": "#111827",
        "text": "#E5E7EB",
        "accent": "#2563EB",
        "folder": "#60A5FA",
        "link": "#C084FC",
    },
    "light": {
        "background": "#F8FAFC",
        "text": "#0F172A",
        "accent": "#1D4ED8",
        "folder": "#1D4ED8",
        "link": "#7C3AED",
    },
    "ocean": {
        "background": "#0C1929",
        "text": "#E0F2FE",
        "accent": "#0284C7",
        "folder": "#38BDF8",
        "link": "#C4B5FD",
    },
}

THEME_LABELS = (
    ("dark", "Dark"),
    ("light", "Light"),
    ("ocean", "Ocean"),
)


def normalize_hex(value):
    if not isinstance(value, str):
        return None

    text = value.strip()

    if text.startswith("#"):
        text = text[1:]

    if len(text) == 3:
        text = "".join(character * 2 for character in text)

    if len(text) != 6:
        return None

    try:
        int(text, 16)
    except ValueError:
        return None

    return f"#{text.upper()}"


def hex_to_rgb(value):
    color = normalize_hex(value) or "#000000"
    number = int(color[1:], 16)
    return ((number >> 16) & 255, (number >> 8) & 255, number & 255)


def rgb_to_hex(red, green, blue):
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, int(red))),
        max(0, min(255, int(green))),
        max(0, min(255, int(blue))),
    )


def mix(first, second, amount):
    amount = max(0.0, min(1.0, float(amount)))
    start = hex_to_rgb(first)
    end = hex_to_rgb(second)
    return rgb_to_hex(
        *(
            round(origin + (target - origin) * amount)
            for origin, target in zip(start, end)
        )
    )


def luminance(value):
    red, green, blue = hex_to_rgb(value)
    return (0.299 * red) + (0.587 * green) + (0.114 * blue)


def resolve_colors(theme_name, overrides=None):
    colors = dict(PRESETS.get(theme_name, PRESETS["light"]))

    if isinstance(overrides, dict):
        for key in COLOR_KEYS:
            parsed = normalize_hex(overrides.get(key))

            if parsed:
                colors[key] = parsed

    return colors


def derived_colors(colors):
    background = colors["background"]
    text = colors["text"]
    accent = colors["accent"]
    dark = luminance(background) < 140

    if dark:
        surface = mix(background, "#FFFFFF", 0.08)
        field = mix(background, "#000000", 0.35)
        border = mix(background, "#FFFFFF", 0.18)
        hover = mix(surface, accent, 0.35)
        alternate = mix(background, "#000000", 0.18)
        button = mix(surface, accent, 0.22)
    else:
        surface = mix(background, "#FFFFFF", 0.55)
        field = "#FFFFFF"
        border = mix(background, "#000000", 0.14)
        hover = mix(surface, accent, 0.14)
        alternate = mix(background, "#000000", 0.04)
        button = mix(background, "#FFFFFF", 0.35)

    selection = mix(background, accent, 0.42 if dark else 0.18)
    values = dict(colors)
    values.update({
        "surface": surface,
        "field": field,
        "border": border,
        "hover": hover,
        "muted": mix(text, background, 0.38),
        "heading": mix(text, "#FFFFFF", 0.2) if dark else text,
        "button": button,
        "button_border": mix(border, accent, 0.35),
        "disabled": mix(text, background, 0.55),
        "selection": selection,
        "selection_text": "#FFFFFF" if luminance(selection) < 140 else text,
        "header_text": mix(accent, "#FFFFFF", 0.45) if dark else accent,
        "alternate": alternate,
        "on_accent": "#FFFFFF" if luminance(accent) < 160 else "#0F172A",
        "accent_hover": mix(accent, "#000000", 0.14),
    })
    return values


_STYLESHEET = """
    QWidget {
        background: __BACKGROUND__;
        color: __TEXT__;
        font-size: 13px;
        font-family: "Helvetica Neue", "Segoe UI", "Noto Sans";
    }
    QMainWindow, QDialog { background: __BACKGROUND__; }
    QToolBar {
        background: __SURFACE__;
        border: 1px solid __BORDER__;
        spacing: 6px;
        padding: 6px;
    }
    QToolButton {
        background: transparent;
        color: __TEXT__;
        border-radius: 6px;
        padding: 6px 9px;
    }
    QToolButton:hover, QToolButton:checked { background: __HOVER__; }
    QPushButton {
        background: __BUTTON__;
        color: __TEXT__;
        border: 1px solid __BUTTON_BORDER__;
        border-radius: 7px;
        padding: 7px 11px;
    }
    QPushButton:hover { background: __HOVER__; }
    QPushButton:disabled {
        color: __DISABLED__;
        background: __SURFACE__;
        border-color: __BORDER__;
    }
    QPushButton#primaryButton {
        background: __ACCENT__;
        border: 1px solid __ACCENT_HOVER__;
        font-weight: bold;
        color: __ON_ACCENT__;
    }
    QPushButton#primaryButton:hover { background: __ACCENT_HOVER__; }
    QLineEdit, QTextEdit, QPlainTextEdit, QListWidget {
        background: __FIELD__;
        color: __TEXT__;
        border: 1px solid __BORDER__;
        border-radius: 7px;
        padding: 7px;
        selection-background-color: __SELECTION__;
        selection-color: __SELECTION_TEXT__;
    }
    QListWidget::item { padding: 6px; border-radius: 4px; }
    QListWidget::item:selected {
        background: __SELECTION__;
        color: __SELECTION_TEXT__;
    }
    QCheckBox { spacing: 8px; }
    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border: 1px solid __BORDER__;
        border-radius: 3px;
        background: __FIELD__;
    }
    QCheckBox::indicator:checked {
        background: __ACCENT__;
        border-color: __ACCENT_HOVER__;
    }
    QTableWidget {
        background: __BACKGROUND__;
        alternate-background-color: __ALTERNATE__;
        color: __TEXT__;
        gridline-color: __BORDER__;
        border: 1px solid __BORDER__;
        border-radius: 8px;
        selection-background-color: __SELECTION__;
        selection-color: __SELECTION_TEXT__;
    }
    QHeaderView::section {
        background: __SURFACE__;
        color: __HEADER_TEXT__;
        border: none;
        border-bottom: 1px solid __BORDER__;
        padding: 8px;
        font-weight: bold;
    }
    QTreeWidget {
        background: __SURFACE__;
        color: __TEXT__;
        border: 1px solid __BORDER__;
        border-radius: 8px;
        padding: 5px;
    }
    QTreeWidget::item { padding: 6px; border-radius: 5px; }
    QTreeWidget::item:hover { background: __HOVER__; }
    QTreeWidget::item:selected {
        background: __SELECTION__;
        color: __SELECTION_TEXT__;
    }
    QMenu {
        background: __SURFACE__;
        color: __TEXT__;
        border: 1px solid __BORDER__;
        padding: 5px;
    }
    QMenu::item { padding: 7px 28px 7px 12px; border-radius: 4px; }
    QMenu::item:selected {
        background: __ACCENT__;
        color: __ON_ACCENT__;
    }
    QWidget#previewPanel {
        background: __SURFACE__;
        border: 1px solid __BORDER__;
        border-radius: 8px;
    }
    QLabel#connectionLabel { color: __HEADER_TEXT__; font-weight: bold; }
    QLabel#panelHeading, QLabel#dialogHeading {
        color: __HEADING__;
        font-size: 17px;
        font-weight: bold;
    }
    QLabel#previewIcon {
        color: __FOLDER__;
        font-size: 42px;
        min-height: 80px;
    }
    QLabel#previewName {
        color: __HEADING__;
        font-size: 15px;
        font-weight: bold;
    }
    QLabel#mutedLabel, QLabel#statusLabel { color: __MUTED__; }
    QProgressBar {
        border: 1px solid __BORDER__;
        border-radius: 5px;
        background: __FIELD__;
        color: __TEXT__;
        text-align: center;
        min-height: 17px;
    }
    QProgressBar::chunk { background: __ACCENT__; border-radius: 4px; }
    QScrollArea { border: 1px solid __BORDER__; border-radius: 7px; }
    QLabel { background: transparent; }
"""


def build_stylesheet(colors):
    values = derived_colors(colors)
    sheet = _STYLESHEET

    for key, value in values.items():
        sheet = sheet.replace(f"__{key.upper()}__", value)

    return sheet
