# SmoothVideo

A fast, lightweight cross-platform media player (**Windows**, **Linux**, **macOS**, and **Android**) built with **libmpv** (`PyQt6` on desktop, `Kotlin + Jetpack Compose` on Android). SmoothVideo interpolates 24fps/30fps video to **60fps** or your display's **native VSync refresh rate** (90Hz / 120Hz / 144Hz / 165Hz / 240Hz) in real time on the GPU—including **true AI optical-flow frame generation via RIFE v4 + NVIDIA TensorRT-RTX (`FP16` Tensor Cores)**—with independent **1440p & 4K GPU upscaling** via **Qualcomm Snapdragon SGSR**, **FSR (`EASU + RCAS`)**, **Anime4K**, and **NVIDIA RTX Video Super Resolution (Tensor Cores)**.

> **Note / Built with Antigravity:** Every line of code and GLSL shader in this repository was built using **[Google Antigravity](https://antigravity.google)**. I'm an enthusiast—not a professional software developer—who simply wanted a minimal, free, open-source 60fps / high-refresh media player alternative in the spirit of SVP (SmoothVideo Project) without heavy bloat or paid licenses.

---

## Features

- **Independent Real-Time Frame Interpolation & Smoothness Profiles (`vo=gpu-next`)**:
  - **OFF**: Native source cadence synced to audio (`video-sync=audio`).
  - **60fps (`Crisp` / `Balanced` / `Fluid`)**: Fast non-AI GPU temporal interpolation targeting 60fps with selectable temporal kernels (`oversample`, `mitchell`, `linear`).
  - **VSync Native Hz (`Crisp` / `Balanced` / `Fluid`)**: Locks temporal GPU interpolation 1:1 to your active display's hardware VSync clock (e.g., 120Hz, 144Hz, 165Hz, 240Hz) with zero VSync jitter and selectable smoothness profiles.
  - **60fps / 2x FPS • AI RIFE (`NVIDIA TensorRT-RTX FP16`)**: True neural optical-flow frame synthesis (`RIFE v4.25 Lite` on RTX FP16 Tensor Cores, including `5:2` `24fps -> 60fps` and `2x` `30fps -> 60fps` cadences). Delivered as a lightweight **1-click on-demand ~106 MB add-on** directly inside the player so the base portable download stays ~84 MB with zero Python or CUDA Toolkit installation required.
- **Independent Real-Time 1440p & 4K GPU Upscaling**:
  - **1440p / 4K FSR (`EASU + RCAS`)**: Self-contained two-pass GLSL shaders (12-tap edge-adaptive directional upsampling + contrast-adaptive anti-ringing sharpening) across all GPUs on Windows, Linux, and macOS.
  - **1440p / 4K Anime4K (`Line Restore + Directional Upscale`)**: Multi-pass Sobel gradient line-thinning, halo deblurring, and cel-shaded bilateral polish specifically tuned for 2D animation & anime across all GPUs.
  - **1440p / 4K RTX Tensor (`NVIDIA RTX VSR`)**: Zero-copy Direct3D 11 (`d3d11vpp`) hardware Tensor-Core upscaling & compression artifact removal on Windows NVIDIA RTX GPUs.
- **NVIDIA RTX Video HDR (`H`)**: 1-click SDR → 10-bit HDR10 (`BT.2020 PQ`) Tensor tone-expansion on Windows NVIDIA RTX GPUs (works independently with any upscaler or interpolation preset).
- **Export to Video (`Ctrl+E`)**: Render the current file to a new MP4/MKV at **60fps** (AI RIFE TensorRT on RTX, or libplacebo smooth-blend on any GPU) with optional **1440p / 4K** upscaling (FSR, Anime4K, or Lanczos). Encodes with NVENC HEVC when available (H.264 NVENC / libx264 fallback), runs in a background worker with progress, speed, and ETA, and preserves audio (AAC). Output is SDR; subtitles are not included.
- **SVP-Style Split-Screen Comparison (`D`)**: Live vertical Before/After split-screen demo mode (`Left: Original | Right: Enhanced`).
- **Zero-Copy Hardware Decoding (`hwdec=auto-safe`)**:
  - **Windows**: `d3d11va` (`vo=gpu-next`, `d3d11`)
  - **Linux**: `vaapi` (AMD/Intel) & `nvdec` (NVIDIA) on X11 and Wayland (`vo=gpu-next`, Vulkan/OpenGL)
  - **macOS**: `videotoolbox` on Apple Silicon & Intel (`vo=gpu-next`, Metal/OpenGL)
- **Broad Codec & HDR Support**: Plays H.264, HEVC/H.265 (8/10/12-bit), AV1, VP9, VVC/H.266, ProRes, HDR10/HLG/Dolby Vision (real-time `libplacebo` tone-mapping), AAC, Opus, FLAC, AC-3/E-AC-3, TrueHD, DTS, and ASS/SRT/PGS subtitles.
- **Live On-Screen GPU Telemetry (`FPS / Stats`)**: Toggleable GPU OSD HUD displaying output FPS, active upscaler & shader pass time, source stream specs, `vo`/`hwdec` pipeline, VSync rate, A-V sync offset, and dropped frames.

---

## Download Portable App (No Python Required)

Don't want to install Python or any dependencies? Download the self-contained **portable `.zip`** for your OS directly from **[GitHub Releases](https://github.com/trollsama/SmoothVideo/releases/latest)**:

- **Windows (`SmoothVideo-Windows-x64.zip`)**: Unzip anywhere and double-click **`SmoothVideo.exe`** (`libmpv-2.dll`, Python, PyQt6, and GLSL shaders are all built in).
- **Android (`SmoothVideo-Android-arm64.apk`)**: Install directly on any ARM64 Android 8.0+ phone or tablet—includes zero-copy `MediaCodec` hardware decode, **90Hz/120Hz/144Hz OLED VSync unlocking**, **Qualcomm Snapdragon SGSR (`1440p` / `4K`)** Adreno single-pass shaders, **Anime4K**, **FSR**, and **SVP Split-Screen Demo**.
- **macOS (`SmoothVideo-macOS-arm64.zip`)**: Unzip and open **`SmoothVideo.app`**.
- **Linux (`SmoothVideo-Linux-x64.zip`)**: Unzip and run **`./SmoothVideo/SmoothVideo`**.

*(To build a portable `.zip` yourself from source on any OS: `pip install . pyinstaller && python build_portable.py`.)*

---

## Run from Source (Python Installation)

### 1. Native `libmpv` Prerequisite

- **Windows**:
  - `libmpv-2.dll.zip` is bundled directly in the repository (and raw `libmpv-2.dll` is attached to GitHub Releases). SmoothVideo automatically unpacks `libmpv-2.dll` on first launch (or downloads the latest AVX2 build via `python setup_libmpv.py` if missing).
- **Linux**:
  ```bash
  # Ubuntu / Debian
  sudo apt install libmpv2

  # Fedora
  sudo dnf install mpv-libs

  # Arch Linux
  sudo pacman -S mpv
  ```
- **macOS** (Apple Silicon & Intel):
  ```bash
  brew install mpv
  ```

### 2. Install Python Package

Requires **Python 3.10+**:

```bash
git clone https://github.com/trollsama/SmoothVideo.git
cd SmoothVideo
pip install .
```

*(Or install dependencies directly without installing the CLI script: `pip install -r requirements.txt`.)*

---

## Usage

Launch the desktop GUI via the installed `smoothvideo` command (or `python player.py`):

```bash
# Open empty player window (drag-and-drop or click Open File)
smoothvideo

# Play a file immediately with VSync interpolation, 4K upscaling, and live Stats HUD
smoothvideo path/to/video.mkv --interp vsync --upscale fsr_4k --stats

# On Windows with an NVIDIA RTX GPU (Tensor Core RTX Video Super Resolution)
smoothvideo path/to/video.mp4 --interp vsync --upscale rtx_4k --stats

# Real-time AI RIFE optical-flow frame generation on NVIDIA RTX Tensor Cores (Windows)
smoothvideo path/to/video.mkv --interp rife_60fps --upscale fsr_1440p --stats
```

### CLI Options

| Flag | Values | Default | Description |
| :--- | :--- | :--- | :--- |
| `file` | path | *(none)* | Optional local video file (`.mp4`, `.mkv`, `.webm`, `.mov`, `.avi`) |
| `--interp` | `off`, `60fps_crisp`, `60fps_balanced`, `60fps_fluid`, `vsync_crisp`, `vsync_balanced`, `vsync_fluid`, `rife_60fps`, `rife_2x` | `60fps_crisp` | Initial GPU frame interpolation preset (`rife_*` uses TensorRT-RTX FP16 on Windows RTX GPUs) |
| `--install-ai-pack` | *(flag)* | `False` | Download & install the optional ~106 MB Windows NVIDIA RTX AI RIFE TensorRT-RTX add-on |
| `--no-interp` | *(flag)* | `False` | Shortcut to start with frame interpolation turned `OFF` |
| `--upscale` | `off`, `fsr_1440p`, `fsr_4k`, `anime4k_1440p`, `anime4k_4k`, `rtx_1440p`, `rtx_4k` | `off` | Initial GPU upscaling mode (`rtx_*` on Windows NVIDIA RTX GPUs) |
| `--rtx-hdr` | *(flag)* | `False` | Enable NVIDIA RTX Video HDR (`SDR -> 10-bit HDR10 PQ`) on startup |
| `--demo` | *(flag)* | `False` | Enable SVP-style split-screen Before/After comparison on startup |
| `--stats` | *(flag)* | `False` | Start with the on-screen GPU FPS/Stats HUD enabled |

### Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `Ctrl + O` | Open video file |
| `Ctrl + E` | Export video (60fps + 1440p / 4K) |
| `Space` / Single-Click | Play / Pause |
| `I` | Cycle FPS Interpolation & Smoothness profile |
| `U` | Cycle GPU Upscale mode (`OFF` / `FSR` / `Anime4K` / `RTX Tensor`) |
| `H` | Toggle NVIDIA RTX Video HDR (`SDR -> HDR10 PQ`, Windows RTX) |
| `D` | Toggle SVP-style vertical Split-Screen Comparison (`Original | Enhanced`) |
| `S` | Toggle on-screen `FPS / Stats` telemetry overlay |
| `F` / `F11` / Double-Click | Toggle Fullscreen (`Esc` exits) |
| `Left` / `Right` | Seek -5s / +5s |
| `Up` / `Down` / Mouse Wheel | Adjust Volume ±5% |
| `M` | Mute / Unmute |

---

## NVIDIA RTX Video Super Resolution Note (Windows)

To ensure NVIDIA's display driver engages Tensor Cores when **`Upscale: 1440p (RTX Tensor)`** or **`Upscale: 4K (RTX Tensor)`** is selected:
1. Open **NVIDIA App → System → Video** (or *NVIDIA Control Panel → Adjust video image settings → RTX Video Enhancement*).
2. Enable **Super Resolution** (set Quality to `3` or `4` for maximum sharpness).
3. On RTX laptops, ensure AC power is connected (NVIDIA disables Tensor VSR on battery power; use **`1440p (FSR)`** or **`4K (FSR)`** when unplugged for ultra-low battery draw).

---

## License

Released under the [MIT License](LICENSE).
