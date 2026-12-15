"""Cross-platform GPU hardware decoding, renderer, and NVIDIA RTX capability detection."""

from __future__ import annotations

import functools
import shutil
import subprocess
import sys


@functools.lru_cache(maxsize=1)
def has_nvidia_gpu() -> bool:
    """Return True if an NVIDIA GPU is available on the system."""
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            kwargs: dict = {"capture_output": True, "timeout": 3}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.run([smi, "-L"], **kwargs)
            if proc.returncode == 0 and b"NVIDIA" in proc.stdout:
                return True
        except Exception:
            pass
    return False


def supports_rtx_tensor_vsr() -> bool:
    """NVIDIA RTX Video Super Resolution via d3d11vpp is supported on Windows + NVIDIA RTX GPUs."""
    return sys.platform == "win32" and has_nvidia_gpu()


def build_platform_mpv_options() -> dict[str, object]:
    """Return OS- and GPU-optimal libmpv initialization options."""
    opts: dict[str, object] = {
        "vo": "gpu-next",
        "hwdec": "auto-safe",
    }

    if sys.platform == "win32":
        opts["gpu_api"] = "d3d11"
        opts["swapchain_depth"] = 2
        opts["target_colorspace_hint"] = "yes"
        if has_nvidia_gpu():
            opts["d3d11_adapter"] = "NVIDIA"
            opts["msg_level"] = "d3d11vpp=v"
    elif sys.platform == "darwin":
        # macOS: VideoToolbox hardware decode + libplacebo Metal/OpenGL auto-selection
        opts["swapchain_depth"] = 2
    else:
        # Linux: auto-negotiates Vulkan / OpenGL + VAAPI (AMD/Intel) or NVDEC (NVIDIA)
        opts["swapchain_depth"] = 2

    return opts


def gpu_api_display_name() -> str:
    if sys.platform == "win32":
        return "d3d11"
    if sys.platform == "darwin":
        return "metal/gl"
    return "vulkan/gl"


def platform_fonts() -> tuple[str, str, str]:
    """Return (qt_sans_family_stack, osd_sans_font, osd_mono_font) for the active OS."""
    if sys.platform == "win32":
        return (
            '"Segoe UI Semibold", "Segoe UI", sans-serif',
            "Segoe UI Semibold",
            "Consolas",
        )
    if sys.platform == "darwin":
        return (
            '"-apple-system", "SF Pro Text", "Helvetica Neue", sans-serif',
            "Helvetica Neue",
            "Menlo",
        )
    return (
        '"Noto Sans", "Ubuntu", "Cantarell", "DejaVu Sans", sans-serif',
        "Sans",
        "Monospace",
    )
