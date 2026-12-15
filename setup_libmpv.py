"""CLI helper to download or refresh libmpv-2.dll on Windows."""

from __future__ import annotations

import sys
from pathlib import Path

from smoothvideo.win_libmpv import ensure_libmpv

PROJECT_DIR = Path(__file__).resolve().parent

if __name__ == "__main__":
    force_dl = "--force" in sys.argv
    path = ensure_libmpv(target_dir=PROJECT_DIR, force=force_dl)
    print(f"Ready: {path}")
