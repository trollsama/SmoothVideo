"""On-demand NVIDIA RTX AI Frame Generation Add-on (RIFE v4 + TensorRT-RTX 1.4 FP16).

Keeps the core portable SmoothVideo bundle lightweight (~83 MB) while allowing Windows
NVIDIA RTX users to download (~106 MB) and enable real-time Tensor-Core RIFE optical-flow
frame generation directly from the player UI or CLI.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from smoothvideo.mpv_loader import REPO_ROOT, is_frozen

PACK_VERSION = "1.0.0"
APPROX_DOWNLOAD_MB = 106

# Official PyPI / NVIDIA PyPI / SmoothVideo Release URLs (all standard .whl/.zip archives)
VAPOURSYNTH_WHL_URL = (
    "https://files.pythonhosted.org/packages/03/94/"
    "9fa885a22d19581584754f1a55b0a98b6ebb0477bd90ef725621e4576a5b/"
    "vapoursynth-74-cp312-abi3-win_amd64.whl"
)
TRT_RTX_LIBS_WHL_URL = (
    "https://pypi.nvidia.com/tensorrt-rtx-cu13-libs/"
    "tensorrt_rtx_cu13_libs-1.4.0.76-py3-none-win_amd64.whl"
)
TRT_RTX_BINDINGS_URLS: dict[tuple[int, int], str] = {
    (3, 10): "https://pypi.nvidia.com/tensorrt-rtx-cu13-bindings/tensorrt_rtx_cu13_bindings-1.4.0.76-cp310-none-win_amd64.whl",
    (3, 11): "https://pypi.nvidia.com/tensorrt-rtx-cu13-bindings/tensorrt_rtx_cu13_bindings-1.4.0.76-cp311-none-win_amd64.whl",
    (3, 12): "https://pypi.nvidia.com/tensorrt-rtx-cu13-bindings/tensorrt_rtx_cu13_bindings-1.4.0.76-cp312-none-win_amd64.whl",
    (3, 13): "https://pypi.nvidia.com/tensorrt-rtx-cu13-bindings/tensorrt_rtx_cu13_bindings-1.4.0.76-cp313-none-win_amd64.whl",
}
RIFE_MODELS_ZIP_URLS: tuple[str, ...] = (
    "https://github.com/trollsama/SmoothVideo/releases/latest/download/rtx-rife-models-fp16.zip",
    "https://github.com/trollsama/SmoothVideo/releases/download/v0.3.0/rtx-rife-models-fp16.zip",
    "https://github.com/trollsama/SmoothVideo/releases/download/v0.2.0/rtx-rife-models-fp16.zip",
)

DEFAULT_RIFE_MODEL = "rife_v4.25_lite"
RIFE_MODEL_FILES: dict[str, str] = {
    "rife_v4.25_lite": "rife_v4.25_lite_v2_fp16.onnx",
    "rife_v4.26": "rife_v4.26_v2_fp16.onnx",
}

_AI_DLL_HANDLES: list[object] = []
_AI_ENV_BOOTSTRAPPED = False
_TRT_LOGGER: object | None = None


def get_rtx_ai_pack_dir() -> Path:
    """Resolve the writable installation directory for the optional RTX AI Pack."""
    override = os.environ.get("SMOOTHVIDEO_AI_PACK_DIR")
    if override:
        return Path(override).expanduser().resolve()

    base_parent = Path(sys.executable).resolve().parent if is_frozen() else REPO_ROOT
    portable_candidate = base_parent / "rtx_ai_pack"
    if portable_candidate.is_dir():
        return portable_candidate

    try:
        if os.access(base_parent, os.W_OK):
            probe = base_parent / ".sv_write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return portable_candidate
    except OSError:
        pass

    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app_data) / "SmoothVideo" / "rtx_ai_pack"


def _pack_paths(pack_dir: Path | None = None) -> dict[str, Path]:
    root = pack_dir or get_rtx_ai_pack_dir()
    return {
        "root": root,
        "vs_pkg": root / "vs_pkg",
        "vs_dll_dir": root / "vs_pkg" / "vapoursynth",
        "vsscript_dll": root / "vs_pkg" / "vapoursynth" / "vsscript.dll",
        "trt_bindings": root / "trt_bindings",
        "plugins": root / "plugins",
        "vstrt_rtx_dll": root / "plugins" / "vstrt_rtx.dll",
        "cuda_dir": root / "plugins" / "vsmlrt-cuda",
        "trt_rtx_dll": root / "plugins" / "vsmlrt-cuda" / "tensorrt_rtx_1_4.dll",
        "trt_parser_dll": root / "plugins" / "vsmlrt-cuda" / "tensorrt_onnxparser_rtx_1_4.dll",
        "models": root / "models",
        "default_onnx": root / "models" / RIFE_MODEL_FILES[DEFAULT_RIFE_MODEL],
        "engines": root / "engines",
        "scripts": root / "scripts",
    }


def is_rtx_ai_installed(pack_dir: Path | None = None) -> bool:
    """Return True if all required VapourSynth, TensorRT-RTX, and RIFE ONNX files are present."""
    if sys.platform != "win32":
        return False
    p = _pack_paths(pack_dir)
    required = (
        p["vsscript_dll"],
        p["vstrt_rtx_dll"],
        p["trt_rtx_dll"],
        p["trt_parser_dll"],
        p["default_onnx"],
    )
    if not all(f.is_file() and f.stat().st_size > 10_000 for f in required):
        return False
    pyd_matches = list((p["trt_bindings"] / "tensorrt_rtx_bindings").glob("tensorrt_rtx*.pyd"))
    return len(pyd_matches) > 0


def _current_python_dll_path() -> str | None:
    """Return the exact file path of the currently loaded python3XX.dll in this process."""
    if sys.platform != "win32":
        return None
    from ctypes.wintypes import DWORD, HMODULE, LPWSTR, MAX_PATH

    kernel32 = ctypes.WinDLL("kernel32.dll")
    get_mod = kernel32.GetModuleFileNameW
    get_mod.argtypes = [HMODULE, LPWSTR, DWORD]
    get_mod.restype = DWORD
    buf = ctypes.create_unicode_buffer(MAX_PATH * 4 + 1)
    if get_mod(ctypes.pythonapi._handle, buf, MAX_PATH * 4) == 0:
        return None
    return buf.value


def _escape_toml_str(val: str) -> str:
    return '"' + val.replace("\\", "\\\\") + '"'


def _configure_vsscript_toml(vsscript_dll: Path) -> None:
    """Point VapourSynth R74's VSScript loader to the active process's own python312.dll."""
    if sys.platform != "win32":
        return
    py_dll = _current_python_dll_path()
    if not py_dll:
        return

    appdata = os.environ.get("APPDATA")
    if not appdata:
        return

    cfg_dir = Path(appdata) / "vapoursynth"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "vapoursynth.toml"

    contents: dict[str, list[str]] = {}
    if cfg_file.is_file():
        try:
            import tomllib

            with open(cfg_file, "rb") as f:
                loaded = tomllib.load(f)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if isinstance(v, list) and len(v) == 2:
                        contents[str(k)] = [str(v[0]), str(v[1])]
        except Exception:
            contents = {}

    vs_key = str(vsscript_dll.resolve()).lower()
    desired = [str(Path(sys.executable).resolve()), py_dll]
    if contents.get(vs_key) == desired:
        return

    contents[vs_key] = desired
    lines = [
        f"{_escape_toml_str(k)} = [{_escape_toml_str(v[0])},{_escape_toml_str(v[1])}]\n"
        for k, v in contents.items()
    ]
    cfg_file.write_text("".join(lines), encoding="utf-8")


def bootstrap_rtx_ai_environment(pack_dir: Path | None = None) -> bool:
    """Register VapourSynth + TensorRT-RTX DLL directories and Python paths in-process."""
    global _AI_ENV_BOOTSTRAPPED
    if sys.platform != "win32" or not is_rtx_ai_installed(pack_dir):
        return False

    p = _pack_paths(pack_dir)
    _configure_vsscript_toml(p["vsscript_dll"])

    if not _AI_ENV_BOOTSTRAPPED:
        for dll_dir in (p["cuda_dir"], p["vs_dll_dir"], p["plugins"]):
            d_str = str(dll_dir)
            if d_str not in os.environ.get("PATH", ""):
                os.environ["PATH"] = d_str + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                _AI_DLL_HANDLES.append(os.add_dll_directory(d_str))

        for py_dir in (p["vs_pkg"], p["trt_bindings"]):
            py_str = str(py_dir)
            if py_str not in sys.path:
                sys.path.insert(0, py_str)
            cur_pp = os.environ.get("PYTHONPATH", "")
            if py_str not in cur_pp.split(os.pathsep):
                os.environ["PYTHONPATH"] = f"{py_str}{os.pathsep}{cur_pp}" if cur_pp else py_str

        os.environ["VSSCRIPT_PATH"] = str(p["vsscript_dll"])
        _AI_ENV_BOOTSTRAPPED = True

    return True


def _download_with_progress(
    urls: tuple[str, ...] | list[str],
    dest: Path,
    progress_cb: Callable[[str, int, int], None] | None,
    stage_label: str,
    base_bytes: int,
    total_expected_bytes: int,
) -> int:
    """Download a file from the first reachable URL, reporting cumulative byte progress."""
    last_err: Exception | None = None
    for url in urls:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": f"SmoothVideo-RTX-AI-Installer/{PACK_VERSION}"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp, open(dest, "wb") as out:
                downloaded = 0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(
                            stage_label,
                            base_bytes + downloaded,
                            max(total_expected_bytes, base_bytes + downloaded),
                        )
            return dest.stat().st_size
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"Failed to download {stage_label}: {last_err}")


def install_rtx_ai_pack(
    progress_cb: Callable[[str, int, int], None] | None = None,
    pack_dir: Path | None = None,
) -> Path:
    """Download and extract the portable VapourSynth + TensorRT-RTX 1.4 + RIFE v4 FP16 add-on."""
    if sys.platform != "win32":
        raise RuntimeError("The NVIDIA RTX AI TensorRT Pack is only supported on Windows x64.")

    py_ver = (sys.version_info.major, sys.version_info.minor)
    bindings_url = TRT_RTX_BINDINGS_URLS.get(py_ver, TRT_RTX_BINDINGS_URLS[(3, 12)])

    p = _pack_paths(pack_dir)
    for key in ("root", "vs_pkg", "trt_bindings", "plugins", "cuda_dir", "models", "engines", "scripts"):
        p[key].mkdir(parents=True, exist_ok=True)

    total_est = APPROX_DOWNLOAD_MB * 1024 * 1024
    cum_bytes = 0

    with tempfile.TemporaryDirectory(prefix="sv_rtx_ai_") as tmp_str:
        tmp = Path(tmp_str)

        # 1. VapourSynth R74 portable wheel (~6.3 MB)
        vs_whl = tmp / "vapoursynth.whl"
        cum_bytes += _download_with_progress(
            (VAPOURSYNTH_WHL_URL,),
            vs_whl,
            progress_cb,
            "Downloading VapourSynth R74 runtime...",
            cum_bytes,
            total_est,
        )
        if progress_cb:
            progress_cb("Extracting VapourSynth R74 runtime...", cum_bytes, total_est)
        with zipfile.ZipFile(vs_whl, "r") as zf:
            zf.extractall(p["vs_pkg"])

        # 2. TensorRT-RTX 1.4 Python bindings (~0.9 MB)
        bind_whl = tmp / "trt_rtx_bindings.whl"
        cum_bytes += _download_with_progress(
            (bindings_url,),
            bind_whl,
            progress_cb,
            "Downloading TensorRT-RTX Python bindings...",
            cum_bytes,
            total_est,
        )
        with zipfile.ZipFile(bind_whl, "r") as zf:
            zf.extractall(p["trt_bindings"])

        # 3. TensorRT-RTX 1.4 CUDA 13 runtime DLLs (~78.6 MB)
        libs_whl = tmp / "trt_rtx_libs.whl"
        cum_bytes += _download_with_progress(
            (TRT_RTX_LIBS_WHL_URL,),
            libs_whl,
            progress_cb,
            "Downloading NVIDIA TensorRT-RTX 1.4 libraries...",
            cum_bytes,
            total_est,
        )
        if progress_cb:
            progress_cb("Extracting NVIDIA TensorRT-RTX 1.4 DLLs...", cum_bytes, total_est)
        with zipfile.ZipFile(libs_whl, "r") as zf:
            for member in zf.infolist():
                if member.filename.endswith(".dll"):
                    dll_name = Path(member.filename).name
                    with zf.open(member) as src, open(p["cuda_dir"] / dll_name, "wb") as dst:
                        shutil.copyfileobj(src, dst)

        # 4. RIFE v4 FP16 ONNX models + vstrt_rtx.dll (~20.4 MB)
        models_zip = tmp / "rtx-rife-models-fp16.zip"
        cum_bytes += _download_with_progress(
            RIFE_MODELS_ZIP_URLS,
            models_zip,
            progress_cb,
            "Downloading RIFE v4 FP16 optical-flow models...",
            cum_bytes,
            total_est,
        )
        if progress_cb:
            progress_cb("Extracting RIFE v4 FP16 models...", cum_bytes, cum_bytes)
        with zipfile.ZipFile(models_zip, "r") as zf:
            for member in zf.infolist():
                bname = Path(member.filename).name
                if bname == "vstrt_rtx.dll":
                    with zf.open(member) as src, open(p["vstrt_rtx_dll"], "wb") as dst:
                        shutil.copyfileobj(src, dst)
                elif bname.endswith(".onnx"):
                    with zf.open(member) as src, open(p["models"] / bname, "wb") as dst:
                        shutil.copyfileobj(src, dst)

    if not is_rtx_ai_installed(p["root"]):
        raise RuntimeError("RTX AI Pack installation finished, but verification found missing files.")

    bootstrap_rtx_ai_environment(p["root"])
    return p["root"]


def get_rife_engine_path(
    width: int,
    height: int,
    model_key: str = DEFAULT_RIFE_MODEL,
    pack_dir: Path | None = None,
) -> Path:
    """Return the cached TensorRT-RTX FP16 `.engine` path for a specific video resolution."""
    p = _pack_paths(pack_dir)
    p["engines"].mkdir(parents=True, exist_ok=True)
    return p["engines"] / f"{model_key}_fp16_{width}x{height}_trt_rtx_1_4.engine"


def has_cached_rife_engine(
    width: int,
    height: int,
    model_key: str = DEFAULT_RIFE_MODEL,
    pack_dir: Path | None = None,
) -> bool:
    eng = get_rife_engine_path(width, height, model_key=model_key, pack_dir=pack_dir)
    return eng.is_file() and eng.stat().st_size > 65_536


def build_rife_engine(
    width: int,
    height: int,
    model_key: str = DEFAULT_RIFE_MODEL,
    pack_dir: Path | None = None,
) -> Path:
    """Compile and cache an FP16 TensorRT-RTX `.engine` for `(width, height)` if not already cached."""
    global _TRT_LOGGER
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid video dimensions for TensorRT engine: {width}x{height}")

    if not bootstrap_rtx_ai_environment(pack_dir):
        raise RuntimeError("RTX AI Pack is not installed.")

    engine_path = get_rife_engine_path(width, height, model_key=model_key, pack_dir=pack_dir)
    if engine_path.is_file() and engine_path.stat().st_size > 65_536:
        return engine_path

    p = _pack_paths(pack_dir)
    onnx_name = RIFE_MODEL_FILES.get(model_key, RIFE_MODEL_FILES[DEFAULT_RIFE_MODEL])
    onnx_path = p["models"] / onnx_name
    if not onnx_path.is_file():
        raise FileNotFoundError(f"Missing RIFE FP16 ONNX model: {onnx_path}")

    import tensorrt_rtx_bindings as trt

    if _TRT_LOGGER is None:
        _TRT_LOGGER = trt.Logger(trt.Logger.ERROR)

    builder = trt.Builder(_TRT_LOGGER)
    network = builder.create_network(0)
    parser = trt.OnnxParser(network, _TRT_LOGGER)
    if not parser.parse_from_file(str(onnx_path)):
        errs = [str(parser.get_error(i)) for i in range(parser.num_errors)]
        raise RuntimeError(f"TensorRT-RTX ONNX parse error: {'; '.join(errs)}")

    inp = network.get_input(0)
    config = builder.create_builder_config()
    profile = builder.create_optimization_profile()
    shape = (1, 7, int(height), int(width))
    profile.set_shape(inp.name, shape, shape, shape)
    config.add_optimization_profile(profile)
    config.builder_optimization_level = 3

    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise RuntimeError(f"TensorRT-RTX failed to build RIFE engine for {width}x{height}.")

    tmp_engine = engine_path.with_suffix(f".{os.getpid()}.tmp")
    tmp_engine.write_bytes(bytes(serialized))
    tmp_engine.replace(engine_path)
    return engine_path


def generate_rife_vpy_script(
    mode: str,
    engine_path: Path,
    pack_dir: Path | None = None,
) -> Path:
    """Generate a zero-GIL-callback C++ VapourSynth RIFE TensorRT-RTX script for `libmpv`."""
    if mode not in ("rife_60fps", "rife_2x"):
        raise ValueError(f"Unsupported AI RIFE mode: {mode}")

    p = _pack_paths(pack_dir)
    p["scripts"].mkdir(parents=True, exist_ok=True)
    vpy_path = p["scripts"] / f"smoothvideo_{mode}_{engine_path.stem}.vpy"

    vstrt_dll_str = str(p["vstrt_rtx_dll"].resolve())
    engine_str = str(engine_path.resolve())

    script = f'''# Auto-generated by SmoothVideo RTX AI Frame Gen ({mode})
import vapoursynth as vs

core = vs.core
core.num_threads = 8

if not hasattr(core, "trt_rtx"):
    core.std.LoadPlugin({vstrt_dll_str!r})

clip = video_in
c_fps = float(container_fps) if container_fps and container_fps > 1.0 else 30.0
src_fmt = clip.format.id
is_yuv = clip.format.color_family == vs.YUV
mat = "170m" if clip.height < 600 else "709"

MODE = {mode!r}
ENGINE_PATH = {engine_str!r}

if MODE == "rife_60fps" and c_fps >= 50.0:
    # Already >= 50/60fps source: pass through untouched
    clip.set_output()
else:
    if is_yuv:
        rgb = core.resize.Point(clip, format=vs.RGBH, matrix_in_s=mat)
    else:
        rgb = core.resize.Point(clip, format=vs.RGBH)

    if MODE == "rife_60fps" and c_fps <= 26.5:
        # True 5:2 AI optical-flow cadence (e.g. 23.976 -> 59.94 fps, 24.0 -> 60.0 fps)
        pad_n = (2 - (rgb.num_frames % 2)) % 2
        rgb_even = (rgb + rgb[-1] * pad_n) if pad_n else rgb
        rgb_ext = rgb_even + rgb_even[-1] * 2

        f0 = rgb_even.std.SelectEvery(cycle=2, offsets=0)
        f1 = rgb_even.std.SelectEvery(cycle=2, offsets=1)
        f2 = rgb_ext.std.Trim(first=2).std.SelectEvery(cycle=2, offsets=0)

        m04 = core.std.BlankClip(f0, format=vs.GRAYH, color=0.4, keep=True)
        m08 = core.std.BlankClip(f0, format=vs.GRAYH, color=0.8, keep=True)
        m02 = core.std.BlankClip(f0, format=vs.GRAYH, color=0.2, keep=True)
        m06 = core.std.BlankClip(f0, format=vs.GRAYH, color=0.6, keep=True)

        ca = core.std.Interleave([f0, f0, f1, f1])
        cb = core.std.Interleave([f1, f1, f2, f2])
        cm = core.std.Interleave([m04, m08, m02, m06])

        r4 = core.trt_rtx.Model(
            [ca, cb, cm],
            ENGINE_PATH,
            device_id=0,
            use_cuda_graph=True,
            num_streams=2,
        )
        interleaved = core.std.Interleave([
            f0,
            r4.std.SelectEvery(cycle=4, offsets=0),
            r4.std.SelectEvery(cycle=4, offsets=1),
            r4.std.SelectEvery(cycle=4, offsets=2),
            r4.std.SelectEvery(cycle=4, offsets=3),
        ])
        fps_num = int(round(c_fps * 1000)) * 5
        fps_den = 2000
    else:
        # 2x AI optical-flow cadence (e.g. 29.97 -> 59.94 fps, or 24 -> 48 fps in 2x mode)
        clipb = rgb.std.Trim(first=1) + rgb[-1]
        mask = core.std.BlankClip(rgb, format=vs.GRAYH, color=0.5, keep=True)
        mid = core.trt_rtx.Model(
            [rgb, clipb, mask],
            ENGINE_PATH,
            device_id=0,
            use_cuda_graph=True,
            num_streams=2,
        )
        interleaved = core.std.Interleave([rgb, mid])
        fps_num = int(round(c_fps * 1000)) * 2
        fps_den = 1000

    if is_yuv:
        out = core.resize.Point(interleaved, format=src_fmt, matrix_s=mat)
    else:
        out = core.resize.Point(interleaved, format=src_fmt)

    out = core.std.AssumeFPS(out, fpsnum=fps_num, fpsden=fps_den)
    out.set_output()
'''
    vpy_path.write_text(script, encoding="utf-8")
    return vpy_path
