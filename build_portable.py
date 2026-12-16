"""Build a standalone, zero-dependency portable SmoothVideo .zip bundle using PyInstaller.

Works on Windows (SmoothVideo.exe), macOS (SmoothVideo.app), and Linux (SmoothVideo binary).
"""

from __future__ import annotations

import ctypes.util
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"

EXCLUDED_MODULES = [
    "tkinter",
    "unittest",
    "pydoc",
    "PyQt6.QtDBus",
    "PyQt6.QtDesigner",
    "PyQt6.QtHelp",
    "PyQt6.QtMultimedia",
    "PyQt6.QtMultimediaWidgets",
    "PyQt6.QtNetwork",
    "PyQt6.QtOpenGL",
    "PyQt6.QtOpenGLWidgets",
    "PyQt6.QtPdf",
    "PyQt6.QtPdfWidgets",
    "PyQt6.QtPositioning",
    "PyQt6.QtPrintSupport",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
    "PyQt6.QtQuickWidgets",
    "PyQt6.QtRemoteObjects",
    "PyQt6.QtSensors",
    "PyQt6.QtSerialPort",
    "PyQt6.QtSpatialAudio",
    "PyQt6.QtSql",
    "PyQt6.QtStateMachine",
    "PyQt6.QtTest",
    "PyQt6.QtTextToSpeech",
    "PyQt6.QtWebChannel",
    "PyQt6.QtWebSockets",
    "PyQt6.QtXml",
]


def _resolve_libmpv_binary() -> tuple[Path, str]:
    """Locate the native libmpv shared library to embed inside the portable bundle."""
    if sys.platform == "win32":
        dll = REPO_ROOT / "libmpv-2.dll"
        bundled_zip = REPO_ROOT / "libmpv-2.dll.zip"
        if not (dll.is_file() and dll.stat().st_size > 1_000_000):
            if bundled_zip.is_file():
                with zipfile.ZipFile(bundled_zip, "r") as zf:
                    zf.extract("libmpv-2.dll", path=REPO_ROOT)
            else:
                from smoothvideo.win_libmpv import ensure_libmpv

                ensure_libmpv(REPO_ROOT)
        return dll, "."

    if sys.platform == "darwin":
        for d in (Path("/opt/homebrew/lib"), Path("/usr/local/lib"), Path("/opt/local/lib")):
            for name in ("libmpv.2.dylib", "libmpv.dylib"):
                p = d / name
                if p.exists():
                    return p.resolve(), "."
        found = ctypes.util.find_library("mpv")
        if found and Path(found).exists():
            return Path(found).resolve(), "."
        raise FileNotFoundError("Could not find libmpv.dylib. Run `brew install mpv` first.")

    # Linux
    search_paths = [
        Path("/usr/lib/x86_64-linux-gnu/libmpv.so.2"),
        Path("/usr/lib/aarch64-linux-gnu/libmpv.so.2"),
        Path("/usr/lib64/libmpv.so.2"),
        Path("/usr/lib/libmpv.so.2"),
        Path("/usr/lib/x86_64-linux-gnu/libmpv.so.1"),
        Path("/usr/lib/aarch64-linux-gnu/libmpv.so.1"),
        Path("/usr/lib/x86_64-linux-gnu/libmpv.so"),
    ]
    for p in search_paths:
        if p.exists():
            return p.resolve(), "."
    found = ctypes.util.find_library("mpv")
    if found:
        # Resolve full path via ldconfig if find_library returns bare soname
        for lib_dir in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib64", "/usr/lib"):
            cand = Path(lib_dir) / found
            if cand.exists():
                return cand.resolve(), "."
    raise FileNotFoundError("Could not find libmpv.so.2. Install `libmpv2` / `mpv-libs` first.")


def _archive_name() -> str:
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if sys.platform == "win32":
        return f"SmoothVideo-Windows-{arch}.zip"
    if sys.platform == "darwin":
        return f"SmoothVideo-macOS-{arch}.zip"
    return f"SmoothVideo-Linux-{arch}.zip"


def build() -> Path:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)

    libmpv_file, dest_dir = _resolve_libmpv_binary()
    sep = ";" if sys.platform == "win32" else ":"
    shaders_src = REPO_ROOT / "smoothvideo" / "shaders"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "SmoothVideo",
        "--add-data",
        f"{shaders_src}{sep}smoothvideo/shaders",
        "--add-binary",
        f"{libmpv_file}{sep}{dest_dir}",
        "--hidden-import",
        "PyQt6.QtSvg",
    ]

    if sys.platform == "win32":
        # Bundle Stable ABI python3.dll (~65 KB) alongside python312.dll so optional
        # VapourSynth R74 cp312-abi3 plugins (RTX AI RIFE add-on) load in frozen builds.
        py3_dll = Path(sys.executable).resolve().parent / "python3.dll"
        if py3_dll.is_file():
            cmd.extend(["--add-binary", f"{py3_dll}{sep}."])

    if sys.platform == "darwin":
        cmd.extend(["--osx-bundle-identifier", "org.smoothvideo.player"])

    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(REPO_ROOT / "player.py"))

    print("Running PyInstaller:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)

    # Copy documentation & license into the portable bundle root
    target_bundle = DIST_DIR / ("SmoothVideo.app" if sys.platform == "darwin" else "SmoothVideo")
    if not target_bundle.exists():
        raise FileNotFoundError(f"Expected bundle output not found: {target_bundle}")

    if sys.platform != "darwin":
        for doc in ("README.md", "LICENSE"):
            src = REPO_ROOT / doc
            if src.is_file():
                shutil.copy2(src, target_bundle / doc)

    zip_path = DIST_DIR / _archive_name()
    print(f"Creating portable archive: {zip_path}", flush=True)

    if sys.platform == "darwin":
        # Preserve macOS .app symlinks and executable permissions
        subprocess.run(
            ["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(target_bundle), str(zip_path)],
            check=True,
        )
    elif sys.platform.startswith("linux") and shutil.which("zip"):
        subprocess.run(
            ["zip", "-ryq", str(zip_path), "SmoothVideo"],
            cwd=DIST_DIR,
            check=True,
        )
    else:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(target_bundle.rglob("*")):
                if item.is_file():
                    arcname = (Path("SmoothVideo") / item.relative_to(target_bundle)).as_posix()
                    zf.write(item, arcname=arcname)

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Portable archive ready ({size_mb:.1f} MB): {zip_path}", flush=True)
    return zip_path


if __name__ == "__main__":
    build()
