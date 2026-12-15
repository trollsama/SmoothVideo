"""Cross-platform libmpv discovery and environment bootstrapper (Windows, Linux, macOS)."""

from __future__ import annotations

import ctypes.util
import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent

_DLL_HANDLES: list[object] = []
_BOOTSTRAPPED = False


def prepare_qt_platform_env() -> None:
    """Configure platform environment variables before QApplication is created."""
    os.environ.setdefault("LC_NUMERIC", "C")
    if sys.platform.startswith("linux"):
        # Ensure Qt6 provides a native X11 Window ID (winId) for libmpv wid embedding
        # on both native X11 and Wayland (via XWayland) desktops.
        if os.environ.get("WAYLAND_DISPLAY") and "QT_QPA_PLATFORM" not in os.environ:
            os.environ["QT_QPA_PLATFORM"] = "xcb"


def _bootstrap_windows() -> None:
    candidate_dirs = [REPO_ROOT, PACKAGE_DIR, Path.cwd()]
    found_dir: Path | None = None

    for d in candidate_dirs:
        dll = d / "libmpv-2.dll"
        if dll.is_file() and dll.stat().st_size > 1_000_000:
            found_dir = d
            break
        bundled_zip = d / "libmpv-2.dll.zip"
        if bundled_zip.is_file() and os.access(d, os.W_OK):
            import zipfile

            with zipfile.ZipFile(bundled_zip, "r") as zf:
                zf.extract("libmpv-2.dll", path=d)
            if dll.is_file() and dll.stat().st_size > 1_000_000:
                found_dir = d
                break

    if found_dir is None and not ctypes.util.find_library("mpv-2") and not shutil.which("libmpv-2.dll"):
        from smoothvideo.win_libmpv import ensure_libmpv

        target = REPO_ROOT if os.access(REPO_ROOT, os.W_OK) else (Path.home() / ".cache" / "smoothvideo")
        ensure_libmpv(target)
        found_dir = target

    if found_dir is not None:
        dir_str = str(found_dir)
        os.environ["PATH"] = dir_str + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            _DLL_HANDLES.append(os.add_dll_directory(dir_str))


def _bootstrap_macos() -> None:
    """Ensure Homebrew (Apple Silicon & Intel) and MacPorts libmpv paths are discoverable."""
    search_dirs = [
        Path("/opt/homebrew/lib"),
        Path("/usr/local/lib"),
        Path("/opt/local/lib"),
    ]
    found_dylib: Path | None = None
    for d in search_dirs:
        for name in ("libmpv.dylib", "libmpv.2.dylib"):
            candidate = d / name
            if candidate.exists():
                found_dylib = candidate
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
                dyld = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
                os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = f"{d}:{dyld}" if dyld else str(d)
                break
        if found_dylib:
            break

    if found_dylib is not None:
        orig_find = ctypes.util.find_library

        def _patched_find_library(name: str) -> str | None:
            res = orig_find(name)
            if res is None and name in ("mpv", "libmpv", "mpv.2"):
                return str(found_dylib)
            return res

        ctypes.util.find_library = _patched_find_library


def _install_hint() -> str:
    if sys.platform == "darwin":
        return "macOS: Install libmpv via Homebrew:\n  brew install mpv"
    if sys.platform.startswith("linux"):
        return (
            "Linux: Install libmpv from your distribution package manager:\n"
            "  Ubuntu / Debian : sudo apt install libmpv2\n"
            "  Fedora          : sudo dnf install mpv-libs\n"
            "  Arch Linux      : sudo pacman -S mpv"
        )
    return "Windows: Run `python setup_libmpv.py` or place `libmpv-2.dll` in the project folder."


def import_mpv():
    """Bootstrap native libmpv search paths for the active OS and return the imported `mpv` module."""
    global _BOOTSTRAPPED
    if not _BOOTSTRAPPED:
        prepare_qt_platform_env()
        if sys.platform == "win32":
            _bootstrap_windows()
        elif sys.platform == "darwin":
            _bootstrap_macos()
        _BOOTSTRAPPED = True

    try:
        import mpv

        return mpv
    except OSError as exc:
        raise RuntimeError(
            f"Could not load native libmpv shared library ({exc}).\n\n{_install_hint()}"
        ) from exc
