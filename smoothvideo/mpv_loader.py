"""Cross-platform libmpv discovery and environment bootstrapper (Windows, Linux, macOS & frozen PyInstaller bundles)."""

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


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def frozen_bundle_dirs() -> list[Path]:
    """Return candidate directories inside a PyInstaller portable bundle."""
    dirs: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass))
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir not in dirs:
            dirs.append(exe_dir)
        # macOS .app bundle Frameworks dir (Contents/Frameworks)
        frameworks = exe_dir.parent / "Frameworks"
        if frameworks.is_dir() and frameworks not in dirs:
            dirs.append(frameworks)
    return dirs


def get_shaders_dir() -> Path:
    """Resolve the bundled shaders directory in both source checkouts and PyInstaller builds."""
    for d in frozen_bundle_dirs():
        candidate = d / "smoothvideo" / "shaders"
        if candidate.is_dir():
            return candidate
    return PACKAGE_DIR / "shaders"


def prepare_qt_platform_env() -> None:
    """Configure platform environment variables before QApplication is created."""
    os.environ.setdefault("LC_NUMERIC", "C")
    if sys.platform.startswith("linux"):
        # Ensure Qt6 provides a native X11 Window ID (winId) for libmpv wid embedding
        # on both native X11 and Wayland (via XWayland) desktops.
        if os.environ.get("WAYLAND_DISPLAY") and "QT_QPA_PLATFORM" not in os.environ:
            os.environ["QT_QPA_PLATFORM"] = "xcb"


def _patch_find_library_for_mpv(resolved_lib_path: Path) -> None:
    orig_find = ctypes.util.find_library
    resolved_str = str(resolved_lib_path)

    def _patched_find_library(name: str) -> str | None:
        if name in ("mpv", "libmpv", "mpv-2", "mpv.2", "libmpv-2.dll"):
            return resolved_str
        return orig_find(name)

    ctypes.util.find_library = _patched_find_library


def _bootstrap_windows() -> None:
    candidate_dirs = frozen_bundle_dirs() + [REPO_ROOT, PACKAGE_DIR, Path.cwd()]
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

        base_target = Path(sys.executable).resolve().parent if is_frozen() else REPO_ROOT
        target = base_target if os.access(base_target, os.W_OK) else (Path.home() / ".cache" / "smoothvideo")
        ensure_libmpv(target)
        found_dir = target

    if found_dir is not None:
        dir_str = str(found_dir)
        os.environ["PATH"] = dir_str + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            _DLL_HANDLES.append(os.add_dll_directory(dir_str))
        dll_file = found_dir / "libmpv-2.dll"
        if dll_file.is_file():
            _patch_find_library_for_mpv(dll_file)


def _bootstrap_macos() -> None:
    """Discover bundled (.app / _internal) or Homebrew/MacPorts libmpv on macOS."""
    search_dirs = frozen_bundle_dirs() + [
        Path("/opt/homebrew/lib"),
        Path("/usr/local/lib"),
        Path("/opt/local/lib"),
    ]
    found_dylib: Path | None = None
    for d in search_dirs:
        for name in ("libmpv.2.dylib", "libmpv.dylib"):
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
        _patch_find_library_for_mpv(found_dylib)


def _bootstrap_linux() -> None:
    """Discover bundled (_internal) libmpv.so.2 first when running as a portable Linux bundle."""
    for d in frozen_bundle_dirs():
        for candidate in sorted(d.glob("libmpv.so*")):
            if candidate.is_file():
                ld_path = os.environ.get("LD_LIBRARY_PATH", "")
                os.environ["LD_LIBRARY_PATH"] = f"{d}:{ld_path}" if ld_path else str(d)
                _patch_find_library_for_mpv(candidate)
                return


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
    return "Windows: Run `python setup_libmpv.py` or place `libmpv-2.dll` next to SmoothVideo.exe."


def import_mpv():
    """Bootstrap native libmpv search paths for the active OS and return the imported `mpv` module."""
    global _BOOTSTRAPPED
    if not _BOOTSTRAPPED:
        prepare_qt_platform_env()
        if sys.platform == "win32":
            _bootstrap_windows()
        elif sys.platform == "darwin":
            _bootstrap_macos()
        elif sys.platform.startswith("linux"):
            _bootstrap_linux()
        _BOOTSTRAPPED = True

    try:
        import mpv

        return mpv
    except OSError as exc:
        raise RuntimeError(
            f"Could not load native libmpv shared library ({exc}).\n\n{_install_hint()}"
        ) from exc
