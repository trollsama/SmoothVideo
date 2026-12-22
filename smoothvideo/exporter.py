"""Offline 60fps + 1440p/4K export (libmpv encode mode), run in a separate worker process.

Pipeline:  decode -> [AI RIFE TensorRT-RTX 60fps  |  libplacebo frame-mix 60fps] -> [libplacebo FSR/Anime4K/Lanczos upscale]
           -> NVENC (HEVC/H.264) or libx264 -> MP4/MKV, original audio re-encoded to AAC.
The worker reports progress through a small JSON status file (the frozen Windows build has no stdout).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from smoothvideo.mpv_loader import get_shaders_dir

INTERP_CHOICES = ("rife", "blend_crisp", "blend_balanced", "blend_fluid", "none")
UPSCALE_CHOICES = ("off", "fsr_1440p", "fsr_4k", "anime4k_1440p", "anime4k_4k", "lanczos_1440p", "lanczos_4k")
_MIXERS = {"blend_crisp": "oversample", "blend_balanced": "mitchell_clamp", "blend_fluid": "linear"}
_SHADERS = {
    "fsr_1440p": "upscale_1440p.glsl",
    "fsr_4k": "upscale_4k.glsl",
    "anime4k_1440p": "anime4k_1440p.glsl",
    "anime4k_4k": "anime4k_4k.glsl",
}


def target_height(upscale: str) -> int:
    if upscale.endswith("1440p"):
        return 1440
    if upscale.endswith("4k"):
        return 2160
    return 0


def output_size(src_w: int, src_h: int, upscale: str) -> tuple[int, int]:
    """Aspect-preserving output size; never downscales."""
    th = target_height(upscale)
    if th <= 0 or src_h >= th:
        return src_w, src_h
    ow = int(round(src_w * th / src_h / 2.0)) * 2
    return ow, th


def _escape_filter_path(p: Path) -> str:
    return p.resolve().as_posix().replace(":", "\\:")


def build_vf_chain(interp: str, upscale: str, src_w: int, src_h: int, src_fps: float, vpy: Path | None) -> str:
    vfs: list[str] = []
    if interp == "rife" and vpy is not None:
        vfs.append(f'vapoursynth=file="{vpy.as_posix()}":buffered-frames=8:concurrent-frames=4')

    opts: list[str] = []
    if interp in _MIXERS and src_fps < 50.0:
        opts += ["fps=60", f"frame_mixer={_MIXERS[interp]}"]
    ow, oh = output_size(src_w, src_h, upscale)
    if (ow, oh) != (src_w, src_h):
        opts += [f"w={ow}", f"h={oh}", "upscaler=ewa_lanczos"]
        shader = _SHADERS.get(upscale)
        if shader:
            opts.append(f"custom_shader_path='{_escape_filter_path(get_shaders_dir() / shader)}'")
    if opts:
        vfs.append("lavfi=[libplacebo=" + ":".join(opts) + ",format=yuv420p]")
    return ",".join(vfs)


def encoder_attempts(use_nvenc: bool) -> list[tuple[str, str]]:
    attempts: list[tuple[str, str]] = []
    if use_nvenc:
        attempts.append(("hevc_nvenc", "preset=p5,rc=vbr,cq=21,b=0"))
        attempts.append(("h264_nvenc", "preset=p5,rc=vbr,cq=20,b=0"))
    attempts.append(("libx264", "preset=fast,crf=19"))
    return attempts


class _Status:
    def __init__(self, path: Path | None) -> None:
        self.path = path

    def write(self, **kw) -> None:
        if self.path is None:
            return
        tmp = self.path.with_suffix(".tmp")
        for _ in range(20):
            try:
                tmp.write_text(json.dumps(kw), encoding="utf-8")
                os.replace(tmp, self.path)
                return
            except OSError:
                time.sleep(0.05)


def probe_video(mpv, src: str) -> dict:
    p = mpv.MPV(vo="null", ao="null", pause="yes")
    try:
        p.play(src)
        t0 = time.time()
        while time.time() - t0 < 15:
            if p.width and p.duration:
                break
            time.sleep(0.05)
        w, h = int(p.width or 0), int(p.height or 0)
        if w <= 0 or h <= 0:
            raise RuntimeError("Could not read video dimensions.")
        return {
            "w": w,
            "h": h,
            "fps": float(p.container_fps or 30.0),
            "dur": float(p.duration or 0.0),
        }
    finally:
        p.terminate()


def _encode_once(mpv, src, dst, vf, hwdec, codec, copts, dur, status, stage) -> tuple[bool, str]:
    import threading

    errors: list[str] = []
    done = threading.Event()
    reason: list[str] = []

    def _log(level, comp, msg):
        m = msg.strip()
        if level in ("fatal", "error") and "Audio device" not in m:
            errors.append(f"{comp}: {m}")
        elif "Disabling filter" in m:
            errors.append(m)

    ext = Path(dst).suffix.lower()
    p = mpv.MPV(
        o=str(dst),
        of="matroska" if ext == ".mkv" else "mp4",
        ovc=codec,
        ovcopts=copts,
        oac="aac",
        oacopts="b=192k",
        sid="no",
        hwdec=hwdec,
        vf=vf,
        log_handler=_log,
    )

    @p.event_callback("end-file")
    def _eof(ev):
        try:
            r = ev.as_dict().get("reason", b"")
            reason.append(r.decode() if isinstance(r, bytes) else str(r))
        except Exception:
            reason.append("unknown")
        done.set()

    t0 = time.time()
    try:
        p.play(str(src))
        while not done.wait(0.5):
            pos = float(p.time_pos or 0.0)
            el = max(1e-3, time.time() - t0)
            rate = pos / el
            status.write(
                stage=stage, pos=pos, dur=dur, speed=rate, eta=(max(0.0, dur - pos) / rate) if rate > 0 else None,
                done=False, error="",
            )
            if errors:
                break
        reached = float(p.time_pos or 0.0)
    finally:
        try:
            p.terminate()
        except Exception:
            pass

    out_ok = Path(dst).is_file() and Path(dst).stat().st_size > 4096
    if errors:
        return False, errors[-1]
    if not out_ok:
        return False, "Encoder produced no output."
    if reason and reason[-1] not in ("eof", "unknown"):
        return False, f"Encoding ended with reason: {reason[-1]}"
    return True, ""


def run_export(src: str, dst: str, interp: str, upscale: str, status_file: str | None) -> int:
    from smoothvideo.mpv_loader import import_mpv
    from smoothvideo.platform_gpu import has_nvidia_gpu

    status = _Status(Path(status_file) if status_file else None)
    try:
        mpv = import_mpv()
        status.write(stage="Analyzing video...", pos=0, dur=0, done=False, error="")
        info = probe_video(mpv, src)
        w, h, fps, dur = info["w"], info["h"], info["fps"], info["dur"]

        vpy: Path | None = None
        hwdec = "auto-copy"
        if interp == "rife":
            from smoothvideo.rtx_ai_pack import (
                bootstrap_rtx_ai_environment,
                build_rife_engine,
                generate_rife_vpy_script,
                is_rtx_ai_installed,
            )

            if not is_rtx_ai_installed() or not bootstrap_rtx_ai_environment():
                raise RuntimeError("The RTX AI Pack is not installed (select AI RIFE in the player once to install it).")
            status.write(stage=f"Compiling TensorRT engine for {w}x{h} (one-time)...", pos=0, dur=dur, done=False, error="")
            engine = build_rife_engine(w, h)
            vpy = generate_rife_vpy_script("rife_60fps", engine)
            hwdec = "d3d11va-copy" if sys.platform == "win32" else "auto-copy"

        vf = build_vf_chain(interp, upscale, w, h, fps, vpy)
        ow, oh = output_size(w, h, upscale)
        out_fps = 60 if (interp != "none" and fps < 50.0) else fps
        label = f"{ow}x{oh} @ {out_fps:g}fps"

        last_err = ""
        for codec, copts in encoder_attempts(has_nvidia_gpu()):
            if Path(dst).exists():
                try:
                    Path(dst).unlink()
                except OSError:
                    pass
            ok, last_err = _encode_once(mpv, src, dst, vf, hwdec, codec, copts, dur, status, f"Exporting {label} ({codec})")
            if ok:
                status.write(stage=f"Finished: {label}", pos=dur, dur=dur, done=True, error="", output=str(dst))
                return 0
        raise RuntimeError(last_err or "Export failed.")
    except Exception as exc:  # noqa: BLE001
        try:
            if Path(dst).exists():
                Path(dst).unlink()
        except OSError:
            pass
        status.write(stage="Failed", pos=0, dur=0, done=True, error=str(exc))
        return 1


def worker_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="smoothvideo --export-worker")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--interp", choices=INTERP_CHOICES, default="rife")
    ap.add_argument("--upscale", choices=UPSCALE_CHOICES, default="off")
    ap.add_argument("--status-file", default=None)
    a = ap.parse_args(argv)
    return run_export(a.src, a.dst, a.interp, a.upscale, a.status_file)
