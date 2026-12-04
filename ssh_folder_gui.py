#!/usr/bin/env python3
"""Launch SSH Folder Browser without installing the package.

From this checkout:

    python3 ssh_folder_gui.py

After installation, the same app is available as:

    ssh2gui
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "src"

if SOURCE.is_dir():
    sys.path.insert(0, str(SOURCE))

from ssh2gui.app import main


if __name__ == "__main__":
    sys.exit(main())
