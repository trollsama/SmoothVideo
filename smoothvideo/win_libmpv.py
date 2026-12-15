"""Automatically downloads and extracts libmpv-2.dll on Windows x86_64 if missing."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

RELEASE_APIS = [
    "https://api.github.com/repos/zhongfly/mpv-winbuild/releases/latest",
    "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest",
]


def _pick_dev_asset(assets: list[dict]) -> tuple[str, str] | None:
    """Pick the best mpv-dev x86_64 .7z asset (preferring x86_64-v3 AVX2 build)."""
    v3_candidates: list[tuple[str, str]] = []
    std_candidates: list[tuple[str, str]] = []

    for asset in assets:
        name = asset.get("name", "")
        url = asset.get("browser_download_url", "")
        if not name.endswith(".7z") or not url:
            continue
        if not name.startswith("mpv-dev-x86_64"):
            continue
        if "v3" in name:
            v3_candidates.append((name, url))
        elif "x86_64-" in name and "v3" not in name and "aarch64" not in name:
            std_candidates.append((name, url))

    if v3_candidates:
        return v3_candidates[0]
    if std_candidates:
        return std_candidates[0]
    return None


def find_latest_mpv_dev_url() -> tuple[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "SmoothVideo-Player-Setup/0.1",
    }
    errors: list[str] = []
    for api_url in RELEASE_APIS:
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            picked = _pick_dev_asset(data.get("assets", []))
            if picked:
                return picked
        except Exception as exc:
            errors.append(f"{api_url}: {exc}")
    raise RuntimeError(
        "Could not locate mpv-dev-x86_64 release asset from GitHub:\n" + "\n".join(errors)
    )


def ensure_libmpv(target_dir: Path, force: bool = False) -> Path:
    """Ensure libmpv-2.dll exists in target_dir on Windows, downloading it if missing."""
    if sys.platform != "win32":
        raise RuntimeError("ensure_libmpv() is only applicable on Windows.")

    dll_target = target_dir / "libmpv-2.dll"
    if dll_target.exists() and dll_target.stat().st_size > 1_000_000 and not force:
        return dll_target

    asset_name, download_url = find_latest_mpv_dev_url()
    print(f"Downloading {asset_name} from:\n  {download_url}", flush=True)

    with tempfile.TemporaryDirectory(prefix="libmpv_dl_") as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / asset_name
        extract_dir = tmp_path / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": "SmoothVideo-Player-Setup/0.1"},
        )
        with urllib.request.urlopen(req, timeout=180) as resp, open(archive_path, "wb") as out_f:
            total = int(resp.headers.get("Content-Length", "0") or "0")
            downloaded = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded * 100.0 / total
                    print(
                        f"\r  Progress: {downloaded / (1024 * 1024):.1f} / "
                        f"{total / (1024 * 1024):.1f} MB ({pct:.0f}%)",
                        end="",
                        flush=True,
                    )
        print("\nExtracting libmpv-2.dll...", flush=True)

        tar_exe = shutil.which("tar.exe") or r"C:\Windows\System32\tar.exe"
        proc = subprocess.run(
            [tar_exe, "-xf", str(archive_path), "-C", str(extract_dir)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Archive extraction failed: {proc.stderr.strip()}")

        matches = list(extract_dir.rglob("libmpv-2.dll"))
        if not matches:
            raise FileNotFoundError("libmpv-2.dll was not found inside the downloaded archive.")

        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(matches[0], dll_target)
        print(
            f"Placed libmpv-2.dll ({dll_target.stat().st_size / (1024 * 1024):.1f} MB) -> {dll_target}",
            flush=True,
        )
        return dll_target
