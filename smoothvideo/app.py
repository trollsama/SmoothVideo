"""Cross-platform PyQt6 + libmpv desktop media player with SVP-style GPU motion & upscaling."""

from __future__ import annotations

import argparse
import locale
import sys
import tempfile
from pathlib import Path

from smoothvideo.mpv_loader import REPO_ROOT, get_shaders_dir, import_mpv, prepare_qt_platform_env
from smoothvideo.platform_gpu import (
    build_platform_mpv_options,
    gpu_api_display_name,
    platform_fonts,
    supports_rtx_tensor_vsr,
)

prepare_qt_platform_env()
mpv = import_mpv()

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence, QMouseEvent  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)


def format_timestamp(seconds: float | None) -> str:
    """Format seconds as MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "00:00"
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


class SeekSlider(QSlider):
    """Horizontal slider that jumps directly to clicked groove position and supports smooth scrubbing."""

    seekRequested = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setRange(0, 10000)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._is_dragging = False

    @property
    def is_dragging(self) -> bool:
        return self._is_dragging

    def _ratio_from_pos(self, x: int) -> float:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            opt,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            opt,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        span = max(1, groove.width() - handle.width())
        pos = x - groove.x() - handle.width() // 2
        return max(0.0, min(1.0, pos / span))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._is_dragging = True
            ratio = self._ratio_from_pos(int(event.position().x()))
            self.setValue(int(ratio * self.maximum()))
            self.seekRequested.emit(ratio)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._is_dragging:
            ratio = self._ratio_from_pos(int(event.position().x()))
            self.setValue(int(ratio * self.maximum()))
            self.seekRequested.emit(ratio)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._is_dragging:
            ratio = self._ratio_from_pos(int(event.position().x()))
            self.setValue(int(ratio * self.maximum()))
            self._is_dragging = False
            self.seekRequested.emit(ratio)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class VideoCanvas(QWidget):
    """Native OS window handle container for zero-copy libmpv GPU presentation."""

    doubleClicked = pyqtSignal()
    singleClicked = pyqtSignal()
    wheelDelta = pyqtSignal(int)
    mouseMoved = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("background-color: #000000;")

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(220)
        self._click_timer.timeout.connect(self.singleClicked.emit)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._click_timer.isActive():
                self._click_timer.start()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.mouseMoved.emit()
        super().mouseMoveEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta != 0:
            self.wheelDelta.emit(delta)
        event.accept()


class MpvEventBridge(QObject):
    """Thread-safe Qt signal bridge for libmpv background thread events."""

    logMessage = pyqtSignal(str, str, str)
    rtxVsrActivated = pyqtSignal()
    rtxHdrActivated = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)


class SmoothVideoPlayer(QMainWindow):
    """Cross-platform desktop media player with SVP-style GPU motion, upscaling, RTX HDR & split demo."""

    TARGET_FPS = 60

    # Motion Smoothness Profiles: (mode_id, target_kind, tscale_kernel, short_profile_label)
    INTERP_PRESETS: tuple[tuple[str, str, str, str], ...] = (
        ("off", "off", "oversample", "OFF"),
        ("60fps_crisp", "60fps", "oversample", "Crisp"),
        ("60fps_balanced", "60fps", "mitchell", "Balanced"),
        ("60fps_fluid", "60fps", "linear", "Fluid"),
        ("vsync_crisp", "vsync", "oversample", "Crisp"),
        ("vsync_balanced", "vsync", "mitchell", "Balanced"),
        ("vsync_fluid", "vsync", "linear", "Fluid"),
    )
    INTERP_MODES: tuple[str, ...] = tuple(p[0] for p in INTERP_PRESETS)
    INTERP_ALIASES = {
        "60fps": "60fps_crisp",
        "vsync": "vsync_crisp",
    }

    BASE_UPSCALE_MODES = (
        "off",
        "fsr_1440p",
        "fsr_4k",
        "anime4k_1440p",
        "anime4k_4k",
    )
    RTX_UPSCALE_MODES = ("rtx_1440p", "rtx_4k")
    UPSCALE_ALIASES = {
        "1440p": "fsr_1440p",
        "4k": "fsr_4k",
    }

    SHADERS_DIR = get_shaders_dir()
    SHADER_FSR_1440P = SHADERS_DIR / "upscale_1440p.glsl"
    SHADER_FSR_4K = SHADERS_DIR / "upscale_4k.glsl"
    SHADER_ANIME4K_1440P = SHADERS_DIR / "anime4k_1440p.glsl"
    SHADER_ANIME4K_4K = SHADERS_DIR / "anime4k_4k.glsl"
    SHADER_DEMO_SAVE = SHADERS_DIR / "demo_save_orig.glsl"
    SHADER_DEMO_SPLIT = SHADERS_DIR / "demo_split.glsl"
    SHADER_DEMO_SPLIT_RTX = SHADERS_DIR / "demo_split_rtx.glsl"
    CHEVRON_SVG = (SHADERS_DIR / "chevron_down.svg").as_posix()

    # For CI backward-compatibility assertions
    SHADER_1440P = SHADER_FSR_1440P
    SHADER_4K = SHADER_FSR_4K

    def __init__(
        self,
        initial_file: Path | None = None,
        start_stats: bool = False,
        start_interp: str = "60fps_crisp",
        start_upscale: str = "off",
        start_rtx_hdr: bool = False,
        start_demo: bool = False,
    ) -> None:
        super().__init__()
        self.setWindowTitle("SmoothVideo — GPU Media Player")
        self.resize(1440, 820)
        self.setMinimumSize(1020, 500)
        self.setAcceptDrops(True)

        self._ui_font_stack, self._osd_sans_font, self._osd_mono_font = platform_fonts()
        self._gpu_api_label = gpu_api_display_name()
        self._rtx_supported = supports_rtx_tensor_vsr()
        self.UPSCALE_MODES: tuple[str, ...] = (
            self.BASE_UPSCALE_MODES + self.RTX_UPSCALE_MODES
            if self._rtx_supported
            else self.BASE_UPSCALE_MODES
        )

        norm_interp = self.INTERP_ALIASES.get(start_interp.lower(), start_interp.lower())
        norm_up = self.UPSCALE_ALIASES.get(start_upscale.lower(), start_upscale.lower())
        if norm_up in self.RTX_UPSCALE_MODES and not self._rtx_supported:
            norm_up = "fsr_1440p" if "1440" in norm_up else "fsr_4k"

        self._interp_mode = norm_interp if norm_interp in self.INTERP_MODES else "60fps_crisp"
        self._upscale_mode = norm_up if norm_up in self.UPSCALE_MODES else "off"
        self._rtx_hdr_enabled = bool(start_rtx_hdr and self._rtx_supported)
        self._demo_enabled = bool(start_demo)
        self._applied_d3d11_vf: str = ""
        self._rtx_vsr_confirmed: bool = False
        self._rtx_hdr_confirmed: bool = False
        self._stats_enabled = start_stats
        self._has_media = False
        self._current_file: Path | None = None
        self._duration: float = 0.0
        self._last_volume_before_mute: int = 100
        self._mpv_warnings: list[str] = []

        self._bridge = MpvEventBridge(self)
        self._bridge.logMessage.connect(self._on_mpv_log)
        self._bridge.rtxVsrActivated.connect(self._on_rtx_vsr_activated)
        self._bridge.rtxHdrActivated.connect(self._on_rtx_hdr_activated)

        self._build_ui()
        self._apply_stylesheet()
        self._setup_shortcuts()
        self._init_mpv()
        self.set_interp_mode(self._interp_mode, show_toast=False)
        self.set_upscale_mode(self._upscale_mode, show_toast=False)
        if self._rtx_hdr_enabled:
            self.set_rtx_hdr(True, show_toast=False)
        if self._demo_enabled:
            self.set_demo_split(True, show_toast=False)

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(80)
        self._ui_timer.timeout.connect(self._poll_playback_state)
        self._ui_timer.start()

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(250)
        self._stats_timer.timeout.connect(self._refresh_stats_overlay)
        self._stats_timer.start()

        self._toast_clear_timer = QTimer(self)
        self._toast_clear_timer.setSingleShot(True)
        self._toast_clear_timer.timeout.connect(self._clear_toast_overlay)

        self._fs_hide_timer = QTimer(self)
        self._fs_hide_timer.setSingleShot(True)
        self._fs_hide_timer.setInterval(2500)
        self._fs_hide_timer.timeout.connect(self._auto_hide_fullscreen_chrome)

        if initial_file is not None:
            QTimer.singleShot(50, lambda: self.load_file(initial_file))

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setMouseTracking(True)
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.video_canvas = VideoCanvas(central)
        self.video_canvas.doubleClicked.connect(self.toggle_fullscreen)
        self.video_canvas.singleClicked.connect(self.toggle_play_pause)
        self.video_canvas.wheelDelta.connect(self._on_wheel_volume)
        self.video_canvas.mouseMoved.connect(self._on_user_mouse_activity)
        root_layout.addWidget(self.video_canvas, stretch=1)

        self.control_panel = QFrame(central)
        self.control_panel.setObjectName("ControlPanel")
        self.control_panel.setMouseTracking(True)

        panel_layout = QVBoxLayout(self.control_panel)
        panel_layout.setContentsMargins(14, 10, 14, 12)
        panel_layout.setSpacing(8)

        # Row 1: Seek bar + timestamps
        seek_row = QHBoxLayout()
        seek_row.setSpacing(12)

        self.lbl_time_current = QLabel("00:00")
        self.lbl_time_current.setObjectName("TimestampLabel")
        self.lbl_time_current.setFixedWidth(58)
        self.lbl_time_current.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.seek_slider = SeekSlider(self.control_panel)
        self.seek_slider.setEnabled(False)
        self.seek_slider.seekRequested.connect(self._on_seek_requested)

        self.lbl_time_total = QLabel("00:00")
        self.lbl_time_total.setObjectName("TimestampLabel")
        self.lbl_time_total.setFixedWidth(58)
        self.lbl_time_total.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        seek_row.addWidget(self.lbl_time_current)
        seek_row.addWidget(self.seek_slider, stretch=1)
        seek_row.addWidget(self.lbl_time_total)
        panel_layout.addLayout(seek_row)

        # Row 2: Transport, volume, FPS/Smoothness dropdown, Upscale dropdown, RTX HDR, Demo Split, Stats, Fullscreen
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_open = QPushButton("Open File")
        self.btn_open.setObjectName("SecondaryButton")
        self.btn_open.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.setToolTip("Open MP4 or MKV video file (Ctrl+O)")
        self.btn_open.clicked.connect(self.open_file_dialog)

        self.btn_play = QPushButton("Play")
        self.btn_play.setObjectName("PrimaryTransportButton")
        self.btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.setFixedWidth(78)
        self.btn_play.setToolTip("Play / Pause (Space)")
        self.btn_play.clicked.connect(self.toggle_play_pause)

        self.btn_mute = QPushButton("Vol")
        self.btn_mute.setObjectName("CompactButton")
        self.btn_mute.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mute.setFixedWidth(44)
        self.btn_mute.setToolTip("Mute / Unmute (M)")
        self.btn_mute.clicked.connect(self.toggle_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self.control_panel)
        self.volume_slider.setObjectName("VolumeSlider")
        self.volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.setFixedWidth(92)
        self.volume_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.volume_slider.setToolTip("Volume (Mouse Wheel / Up & Down Arrows)")
        self.volume_slider.valueChanged.connect(self._on_volume_changed)

        self.lbl_volume = QLabel("100%")
        self.lbl_volume.setObjectName("VolumeLabel")
        self.lbl_volume.setFixedWidth(36)

        self.lbl_status = QLabel("Drop an MP4 / MKV file or click Open File")
        self.lbl_status.setObjectName("StatusLabel")
        self.lbl_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Independent FPS + Motion Smoothness (tscale) dropdown selector
        screen_hz = self._detect_screen_hz()
        self.combo_interp = QComboBox(self.control_panel)
        self.combo_interp.setView(QListView(self.combo_interp))
        self.combo_interp.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.combo_interp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.combo_interp.addItem("Interp: OFF", "off")
        self.combo_interp.addItem("Interp: 60fps • Crisp", "60fps_crisp")
        self.combo_interp.addItem("Interp: 60fps • Balanced", "60fps_balanced")
        self.combo_interp.addItem("Interp: 60fps • Fluid", "60fps_fluid")
        self.combo_interp.addItem(f"Interp: VSync ({screen_hz:.0f}Hz) • Crisp", "vsync_crisp")
        self.combo_interp.addItem(f"Interp: VSync ({screen_hz:.0f}Hz) • Balanced", "vsync_balanced")
        self.combo_interp.addItem(f"Interp: VSync ({screen_hz:.0f}Hz) • Fluid", "vsync_fluid")
        self.combo_interp.setCurrentIndex(self.INTERP_MODES.index(self._interp_mode))
        self.combo_interp.setToolTip(
            "Select GPU frame interpolation & motion smoothness kernel:\n"
            "• Crisp (oversample): Sharpest frames, minimal soap-opera artifacting\n"
            "• Balanced (mitchell): Smooth natural film motion\n"
            "• Fluid (linear): Maximum continuous motion blend\n"
            "(Shortcut: I)"
        )
        self.combo_interp.currentIndexChanged.connect(self._on_interp_combo_changed)

        # Independent GPU Upscale dropdown selector (FSR / Anime4K / NVIDIA RTX Tensor)
        self.combo_upscale = QComboBox(self.control_panel)
        self.combo_upscale.setView(QListView(self.combo_upscale))
        self.combo_upscale.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.combo_upscale.setCursor(Qt.CursorShape.PointingHandCursor)
        self.combo_upscale.addItem("Upscale: OFF", "off")
        self.combo_upscale.addItem("Upscale: 1440p (FSR)", "fsr_1440p")
        self.combo_upscale.addItem("Upscale: 4K (FSR)", "fsr_4k")
        self.combo_upscale.addItem("Upscale: 1440p (Anime4K)", "anime4k_1440p")
        self.combo_upscale.addItem("Upscale: 4K (Anime4K)", "anime4k_4k")
        if self._rtx_supported:
            self.combo_upscale.addItem("Upscale: 1440p (RTX Tensor)", "rtx_1440p")
            self.combo_upscale.addItem("Upscale: 4K (RTX Tensor)", "rtx_4k")
        self.combo_upscale.setCurrentIndex(self.UPSCALE_MODES.index(self._upscale_mode))
        self.combo_upscale.setToolTip(
            "Select real-time GPU upscaler: FSR (all video), Anime4K (2D animation/line art), or RTX Tensor VSR (Shortcut: U)"
        )
        self.combo_upscale.currentIndexChanged.connect(self._on_upscale_combo_changed)

        # NVIDIA RTX Video HDR toggle button (Windows NVIDIA RTX GPUs)
        self.btn_rtx_hdr = QPushButton("RTX HDR: OFF")
        self.btn_rtx_hdr.setCheckable(True)
        self.btn_rtx_hdr.setChecked(self._rtx_hdr_enabled)
        self.btn_rtx_hdr.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_rtx_hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rtx_hdr.setToolTip(
            "Toggle NVIDIA RTX Video HDR (SDR -> 10-bit HDR10 BT.2020 PQ via Tensor Cores) (Shortcut: H)"
        )
        self.btn_rtx_hdr.clicked.connect(self.toggle_rtx_hdr)
        self.btn_rtx_hdr.setVisible(self._rtx_supported)

        # SVP-style Split-Screen Before/After Demo toggle button
        self.btn_demo = QPushButton("Demo: OFF")
        self.btn_demo.setCheckable(True)
        self.btn_demo.setChecked(self._demo_enabled)
        self.btn_demo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_demo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_demo.setToolTip(
            "Toggle SVP-style live vertical Split-Screen Comparison (Left: Original | Right: Enhanced) (Shortcut: D)"
        )
        self.btn_demo.clicked.connect(self.toggle_demo_split)

        self.btn_stats = QPushButton("Stats: OFF")
        self.btn_stats.setCheckable(True)
        self.btn_stats.setChecked(self._stats_enabled)
        self.btn_stats.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_stats.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stats.setToolTip("Toggle live on-screen FPS, Upscaler, HDR & A-V sync overlay (Shortcut: S)")
        self.btn_stats.clicked.connect(self.toggle_stats_overlay)

        self.btn_fullscreen = QPushButton("Fullscreen")
        self.btn_fullscreen.setObjectName("SecondaryButton")
        self.btn_fullscreen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_fullscreen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fullscreen.setToolTip("Toggle Fullscreen (F / F11 / Double-click video)")
        self.btn_fullscreen.clicked.connect(self.toggle_fullscreen)

        btn_row.addWidget(self.btn_open)
        btn_row.addWidget(self.btn_play)
        btn_row.addSpacing(2)
        btn_row.addWidget(self.btn_mute)
        btn_row.addWidget(self.volume_slider)
        btn_row.addWidget(self.lbl_volume)
        btn_row.addWidget(self.lbl_status, stretch=1)
        btn_row.addWidget(self.combo_interp)
        btn_row.addWidget(self.combo_upscale)
        if self._rtx_supported:
            btn_row.addWidget(self.btn_rtx_hdr)
        btn_row.addWidget(self.btn_demo)
        btn_row.addWidget(self.btn_stats)
        btn_row.addWidget(self.btn_fullscreen)
        panel_layout.addLayout(btn_row)

        root_layout.addWidget(self.control_panel, stretch=0)

        self._update_interp_combo_style()
        self._update_upscale_combo_style()
        self._update_rtx_hdr_button_style()
        self._update_demo_button_style()
        self._update_stats_button_style()

    def _apply_stylesheet(self) -> None:
        self.setStyleSheet(
            f"""
            QMainWindow {{
                background-color: #090C10;
            }}
            QFrame#ControlPanel {{
                background-color: #111621;
                border-top: 1px solid #1E293B;
            }}
            QLabel#TimestampLabel {{
                color: #CBD5E1;
                font-family: "{self._osd_mono_font}", monospace;
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#VolumeLabel {{
                color: #94A3B8;
                font-family: "{self._osd_mono_font}", monospace;
                font-size: 11px;
            }}
            QLabel#StatusLabel {{
                color: #94A3B8;
                font-family: {self._ui_font_stack};
                font-size: 12px;
            }}
            QPushButton {{
                font-family: {self._ui_font_stack};
                font-size: 12px;
                border-radius: 6px;
                padding: 6px 11px;
                color: #F1F5F9;
                background-color: #1E293B;
                border: 1px solid #334155;
            }}
            QPushButton:hover {{
                background-color: #283548;
                border-color: #475569;
            }}
            QPushButton:pressed {{
                background-color: #0F172A;
            }}
            QPushButton#PrimaryTransportButton {{
                background-color: #2563EB;
                border: 1px solid #3B82F6;
                color: #FFFFFF;
                font-weight: 600;
            }}
            QPushButton#PrimaryTransportButton:hover {{
                background-color: #1D4ED8;
                border-color: #60A5FA;
            }}
            QPushButton#CompactButton {{
                padding: 6px 8px;
            }}
            QSlider::groove:horizontal {{
                height: 6px;
                background: #1E293B;
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: #3B82F6;
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #F8FAFC;
                border: 2px solid #3B82F6;
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{
                background: #FFFFFF;
                border-color: #60A5FA;
            }}
            QSlider:disabled::sub-page:horizontal {{
                background: #334155;
            }}
            QSlider:disabled::handle:horizontal {{
                background: #64748B;
                border-color: #475569;
            }}
            """
        )

    def _detect_screen_hz(self) -> float:
        scr = self.screen() or QApplication.primaryScreen()
        hz = float(scr.refreshRate()) if scr is not None else 60.0
        return hz if hz > 10.0 else 60.0

    def _combo_stylesheet(self, bg: str, border: str, hover_bg: str, hover_border: str, text_color: str, weight: int) -> str:
        return f"""
        QComboBox {{
            background-color: {bg};
            border: 1px solid {border};
            color: {text_color};
            font-family: {self._ui_font_stack};
            font-size: 12px;
            font-weight: {weight};
            padding: 6px 28px 6px 11px;
            border-radius: 6px;
        }}
        QComboBox:hover {{
            background-color: {hover_bg};
            border-color: {hover_border};
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 22px;
            border: none;
            background: transparent;
        }}
        QComboBox::down-arrow {{
            image: url("{self.CHEVRON_SVG}");
            width: 12px;
            height: 12px;
        }}
        QComboBox QAbstractItemView {{
            background-color: #111621;
            color: #F1F5F9;
            border: 1px solid #334155;
            selection-background-color: #2563EB;
            selection-color: #FFFFFF;
            outline: 0;
            padding: 4px;
            font-family: {self._ui_font_stack};
            font-size: 12px;
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 28px;
            padding: 4px 10px;
            border-radius: 4px;
        }}
        """

    def _interp_preset_info(self, mode: str | None = None) -> tuple[str, str, str, str]:
        m = mode or self._interp_mode
        for preset in self.INTERP_PRESETS:
            if preset[0] == m:
                return preset
        return self.INTERP_PRESETS[1]

    def _update_interp_combo_style(self) -> None:
        _, kind, _, _ = self._interp_preset_info()
        if kind == "60fps":
            self.combo_interp.setStyleSheet(
                self._combo_stylesheet("#059669", "#34D399", "#047857", "#6EE7B7", "#FFFFFF", 700)
            )
        elif kind == "vsync":
            self.combo_interp.setStyleSheet(
                self._combo_stylesheet("#0D9488", "#2DD4BF", "#0F766E", "#5EEAD4", "#FFFFFF", 700)
            )
        else:
            self.combo_interp.setStyleSheet(
                self._combo_stylesheet("#1E293B", "#475569", "#334155", "#64748B", "#CBD5E1", 600)
            )

    def _update_upscale_combo_style(self) -> None:
        if self._upscale_mode == "fsr_1440p":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#6D28D9", "#A78BFA", "#5B21B6", "#C4B5FD", "#FFFFFF", 700)
            )
        elif self._upscale_mode == "fsr_4k":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#B45309", "#FBBF24", "#92400E", "#FCD34D", "#FFFFFF", 700)
            )
        elif self._upscale_mode == "anime4k_1440p":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#BE185D", "#F472B6", "#9D174D", "#F9A8D4", "#FFFFFF", 700)
            )
        elif self._upscale_mode == "anime4k_4k":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#A21CAF", "#E879F9", "#86198F", "#F0ABFC", "#FFFFFF", 700)
            )
        elif self._upscale_mode == "rtx_1440p":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#3F6212", "#A3E635", "#365314", "#BEF264", "#FFFFFF", 700)
            )
        elif self._upscale_mode == "rtx_4k":
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#15803D", "#86EFAC", "#166534", "#BBF7D0", "#FFFFFF", 700)
            )
        else:
            self.combo_upscale.setStyleSheet(
                self._combo_stylesheet("#1E293B", "#475569", "#334155", "#64748B", "#CBD5E1", 600)
            )

    def _update_rtx_hdr_button_style(self) -> None:
        if self._rtx_hdr_enabled:
            self.btn_rtx_hdr.setText("RTX HDR: ON")
            self.btn_rtx_hdr.setStyleSheet(
                """
                QPushButton {
                    background-color: #C2410C;
                    border: 1px solid #FB923C;
                    color: #FFFFFF;
                    font-weight: 700;
                    padding: 6px 11px;
                    border-radius: 6px;
                }
                QPushButton:hover {
                    background-color: #9A3412;
                }
                """
            )
        else:
            self.btn_rtx_hdr.setText("RTX HDR: OFF")
            self.btn_rtx_hdr.setStyleSheet("")

    def _update_demo_button_style(self) -> None:
        if self._demo_enabled:
            self.btn_demo.setText("Demo: ON")
            self.btn_demo.setStyleSheet(
                """
                QPushButton {
                    background-color: #4338CA;
                    border: 1px solid #818CF8;
                    color: #FFFFFF;
                    font-weight: 700;
                    padding: 6px 11px;
                    border-radius: 6px;
                }
                QPushButton:hover {
                    background-color: #3730A3;
                }
                """
            )
        else:
            self.btn_demo.setText("Demo: OFF")
            self.btn_demo.setStyleSheet("")

    def _update_stats_button_style(self) -> None:
        if self._stats_enabled:
            self.btn_stats.setText("Stats: ON")
            self.btn_stats.setStyleSheet(
                """
                QPushButton {
                    background-color: #0369A1;
                    border: 1px solid #38BDF8;
                    color: #FFFFFF;
                    font-weight: 600;
                    padding: 6px 11px;
                    border-radius: 6px;
                }
                QPushButton:hover {
                    background-color: #0284C7;
                }
                """
            )
        else:
            self.btn_stats.setText("Stats: OFF")
            self.btn_stats.setStyleSheet("")

    def _setup_shortcuts(self) -> None:
        shortcuts = [
            ("Ctrl+O", self.open_file_dialog),
            ("Space", self.toggle_play_pause),
            ("I", self.cycle_interp_mode),
            ("U", self.cycle_upscale_mode),
            ("D", self.toggle_demo_split),
            ("S", self.toggle_stats_overlay),
            ("F", self.toggle_fullscreen),
            ("F11", self.toggle_fullscreen),
            ("Escape", self._exit_fullscreen_if_active),
            ("M", self.toggle_mute),
            ("Left", lambda: self._seek_relative(-5.0)),
            ("Right", lambda: self._seek_relative(5.0)),
            ("Up", lambda: self._adjust_volume(5)),
            ("Down", lambda: self._adjust_volume(-5)),
        ]
        if self._rtx_supported:
            shortcuts.append(("H", self.toggle_rtx_hdr))
        for key, handler in shortcuts:
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(handler)
            self.addAction(action)

    # ------------------------------------------------------------------
    # Cross-Platform libmpv Initialization
    # ------------------------------------------------------------------
    def _init_mpv(self) -> None:
        wid = str(int(self.video_canvas.winId()))

        def _mpv_log_handler(loglevel: str, component: str, message: str) -> None:
            msg = message.strip()
            if not msg:
                return
            if "NVIDIA RTX Super Resolution enabled" in msg:
                self._bridge.rtxVsrActivated.emit()
            if "NVIDIA RTX Video HDR enabled" in msg:
                self._bridge.rtxHdrActivated.emit()
            if "Tagging image output as HDR with max-luma=" in msg:
                return
            if loglevel in ("warn", "error", "fatal"):
                self._bridge.logMessage.emit(loglevel, component, msg)

        mpv_opts = build_platform_mpv_options()
        self.player = mpv.MPV(
            wid=wid,
            interpolation="yes",
            video_sync="display-resample",
            tscale="oversample",
            display_fps_override=self.TARGET_FPS,
            scale="spline36",
            cscale="spline36",
            dscale="mitchell",
            keep_open="yes",
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            input_cursor="no",
            osd_font=self._osd_sans_font,
            osd_font_size=22,
            log_handler=_mpv_log_handler,
            **mpv_opts,
        )
        self.player.volume = 100

    def _on_rtx_vsr_activated(self) -> None:
        self._rtx_vsr_confirmed = True

    def _on_rtx_hdr_activated(self) -> None:
        self._rtx_hdr_confirmed = True

    def _on_mpv_log(self, loglevel: str, component: str, message: str) -> None:
        entry = f"[{loglevel}:{component}] {message}"
        self._mpv_warnings.append(entry)
        if len(self._mpv_warnings) > 50:
            self._mpv_warnings = self._mpv_warnings[-50:]

    # ------------------------------------------------------------------
    # Media Loading & Playback Control
    # ------------------------------------------------------------------
    def open_file_dialog(self) -> None:
        default_dir = REPO_ROOT if REPO_ROOT.exists() else Path.home()
        start_dir = str(self._current_file.parent if self._current_file else default_dir)
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Video File",
            start_dir,
            "Video Files (*.mp4 *.mkv *.webm *.mov *.avi *.m4v);;MP4 / MKV Files (*.mp4 *.mkv);;All Files (*)",
        )
        if file_path:
            self.load_file(Path(file_path))

    def load_file(self, path: Path) -> None:
        resolved = path.expanduser().resolve()
        if not resolved.is_file():
            QMessageBox.warning(self, "File Not Found", f"Could not find video file:\n{resolved}")
            return

        self._current_file = resolved
        self._has_media = True
        self._duration = 0.0
        self._applied_d3d11_vf = ""
        self._rtx_vsr_confirmed = False
        self._rtx_hdr_confirmed = False
        self.seek_slider.setEnabled(True)
        self.seek_slider.setValue(0)

        self.player.play(str(resolved))
        self.player.pause = False

        self.setWindowTitle(f"{resolved.name} — SmoothVideo")
        self.lbl_status.setText(resolved.name)
        self.btn_play.setText("Pause")
        up_label = self._format_upscale_short_label()
        interp_label = self._format_interp_short_label()
        self._show_toast_overlay(
            f"Playing: {resolved.name}  •  Interp: {interp_label}  •  Upscale: {up_label}"
        )

    def toggle_play_pause(self) -> None:
        if not self._has_media:
            self.open_file_dialog()
            return

        try:
            eof = bool(self.player.eof_reached)
        except Exception:
            eof = False

        if eof:
            self.player.seek(0, reference="absolute", precision="exact")
            self.player.pause = False
            self.btn_play.setText("Pause")
            return

        paused = bool(self.player.pause)
        self.player.pause = not paused
        self.btn_play.setText("Play" if not paused else "Pause")

    def _on_seek_requested(self, ratio: float) -> None:
        if not self._has_media or self._duration <= 0:
            return
        target_sec = max(0.0, min(self._duration, ratio * self._duration))
        self.lbl_time_current.setText(format_timestamp(target_sec))
        try:
            self.player.seek(target_sec, reference="absolute", precision="keyframes")
        except Exception:
            pass

    def _seek_relative(self, delta_seconds: float) -> None:
        if not self._has_media:
            return
        try:
            self.player.seek(delta_seconds, reference="relative", precision="exact")
        except Exception:
            pass

    def _on_volume_changed(self, value: int) -> None:
        self.player.volume = value
        if value > 0 and bool(self.player.mute):
            self.player.mute = False
        self._sync_volume_labels(value, bool(self.player.mute))

    def _adjust_volume(self, delta: int) -> None:
        new_vol = max(0, min(100, self.volume_slider.value() + delta))
        self.volume_slider.setValue(new_vol)

    def _on_wheel_volume(self, angle_delta: int) -> None:
        step = 5 if angle_delta > 0 else -5
        self._adjust_volume(step)

    def toggle_mute(self) -> None:
        muted = not bool(self.player.mute)
        if muted:
            self._last_volume_before_mute = max(10, self.volume_slider.value())
        self.player.mute = muted
        self._sync_volume_labels(self.volume_slider.value(), muted)

    def _sync_volume_labels(self, volume: int, muted: bool) -> None:
        if muted or volume == 0:
            self.btn_mute.setText("Mute")
            self.lbl_volume.setText("Mute")
        else:
            self.btn_mute.setText("Vol")
            self.lbl_volume.setText(f"{volume}%")

    # ------------------------------------------------------------------
    # Independent Motion Profiles, Upscalers, RTX HDR & SVP Split Demo
    # ------------------------------------------------------------------
    def _format_interp_short_label(self) -> str:
        _, kind, _, prof = self._interp_preset_info()
        if kind == "60fps":
            return f"60fps ({prof})"
        if kind == "vsync":
            hz = float(self.player.estimated_display_fps or 0.0)
            if hz <= 10.0:
                hz = self._detect_screen_hz()
            return f"VSync {hz:.0f}Hz ({prof})"
        return "OFF"

    def _format_upscale_short_label(self) -> str:
        mapping = {
            "off": "OFF",
            "fsr_1440p": "1440p FSR",
            "fsr_4k": "4K FSR",
            "anime4k_1440p": "1440p Anime4K",
            "anime4k_4k": "4K Anime4K",
            "rtx_1440p": "1440p RTX",
            "rtx_4k": "4K RTX",
        }
        return mapping.get(self._upscale_mode, "OFF")

    def _raw_source_dimensions(self) -> tuple[int, int]:
        try:
            vparams = self.player.video_params or {}
            w = int(vparams.get("w") or 0)
            h = int(vparams.get("h") or 0)
            return w, h
        except Exception:
            return 0, 0

    def _source_is_native_hdr(self) -> bool:
        try:
            vparams = self.player.video_params or {}
            gamma = str(vparams.get("gamma") or "").lower()
            return gamma in ("pq", "hlg")
        except Exception:
            return False

    def _sync_d3d11vpp_filter(self) -> None:
        """Apply or clear NVIDIA d3d11vpp filter combining RTX Tensor VSR and/or RTX Video HDR."""
        wants_vsr = self._rtx_supported and self._upscale_mode in ("rtx_1440p", "rtx_4k")
        wants_hdr = self._rtx_supported and self._rtx_hdr_enabled

        if not wants_vsr and not wants_hdr:
            if self._applied_d3d11_vf != "":
                self.player.vf = ""
                self._applied_d3d11_vf = ""
                self._rtx_vsr_confirmed = False
                self._rtx_hdr_confirmed = False
            return

        src_w, _ = self._raw_source_dimensions()
        hwdec = str(self.player.hwdec_current or "")
        if src_w <= 0 or hwdec in ("", "None"):
            return

        if hwdec == "no":
            desired_vf = ""
        else:
            parts: list[str] = []
            if wants_vsr:
                target_w = 2560 if self._upscale_mode == "rtx_1440p" else 3840
                if src_w < target_w:
                    scale = min(4.0, max(1.01, target_w / float(src_w)))
                    parts.append(f"scale={scale:.6f}")
                    parts.append("scaling-mode=nvidia")
            if wants_hdr and not self._source_is_native_hdr():
                parts.append("nvidia-true-hdr=yes")

            desired_vf = f"d3d11vpp={':'.join(parts)}" if parts else ""

        if desired_vf != self._applied_d3d11_vf:
            self._rtx_vsr_confirmed = False
            self._rtx_hdr_confirmed = False
            self.player.vf = desired_vf
            self._applied_d3d11_vf = desired_vf

    def _active_upscale_glsl_path(self) -> Path | None:
        mapping = {
            "fsr_1440p": self.SHADER_FSR_1440P,
            "fsr_4k": self.SHADER_FSR_4K,
            "anime4k_1440p": self.SHADER_ANIME4K_1440P,
            "anime4k_4k": self.SHADER_ANIME4K_4K,
        }
        return mapping.get(self._upscale_mode)

    def _rebuild_glsl_shader_chain(self) -> None:
        """Assemble the active GLSL shader list including upscaler and SVP split-screen demo hooks."""
        upscale_shader = self._active_upscale_glsl_path()
        shaders: list[str] = []

        if self._demo_enabled:
            if upscale_shader is not None:
                # libplacebo scopes custom //!SAVE textures per .glsl file, so combine
                # save-orig + upscaler + split-compare into one composite shader file.
                combined_src = (
                    self.SHADER_DEMO_SAVE.read_text(encoding="utf-8")
                    + "\n\n"
                    + upscale_shader.read_text(encoding="utf-8")
                    + "\n\n"
                    + self.SHADER_DEMO_SPLIT.read_text(encoding="utf-8")
                )
                combined_path = Path(tempfile.gettempdir()) / f"smoothvideo_demo_{self._upscale_mode}.glsl"
                combined_path.write_text(combined_src, encoding="utf-8")
                shaders.append(str(combined_path))
            else:
                shaders.append(str(self.SHADER_DEMO_SPLIT_RTX))
        elif upscale_shader is not None:
            shaders.append(str(upscale_shader))

        if shaders:
            self.player.glsl_shaders = shaders
        else:
            self.player.command("change-list", "glsl-shaders", "clr", "")

        self._refresh_demo_banner_overlay()

    def _on_interp_combo_changed(self, index: int) -> None:
        mode = str(self.combo_interp.itemData(index) or "off")
        if mode != self._interp_mode:
            self.set_interp_mode(mode)

    def _on_upscale_combo_changed(self, index: int) -> None:
        mode = str(self.combo_upscale.itemData(index) or "off")
        if mode != self._upscale_mode:
            self.set_upscale_mode(mode)

    def cycle_interp_mode(self) -> None:
        idx = self.INTERP_MODES.index(self._interp_mode)
        next_mode = self.INTERP_MODES[(idx + 1) % len(self.INTERP_MODES)]
        self.set_interp_mode(next_mode)

    def set_interp_mode(self, mode: str, show_toast: bool = True) -> None:
        """Set frame interpolation & tscale smoothness profile without altering upscaling or HDR."""
        normalized = self.INTERP_ALIASES.get(mode.lower(), mode.lower())
        if normalized not in self.INTERP_MODES:
            raise ValueError(f"Unsupported interpolation mode: {mode}")

        self._interp_mode = normalized
        target_idx = self.INTERP_MODES.index(normalized)
        if self.combo_interp.currentIndex() != target_idx:
            self.combo_interp.blockSignals(True)
            self.combo_interp.setCurrentIndex(target_idx)
            self.combo_interp.blockSignals(False)

        _, kind, tscale_kernel, prof_name = self._interp_preset_info(normalized)
        up_short = self._format_upscale_short_label()

        if kind == "60fps":
            self.player.display_fps_override = self.TARGET_FPS
            self.player.video_sync = "display-resample"
            self.player.tscale = tscale_kernel
            self.player.interpolation = "yes"
            toast_msg = f"Interpolation: 60fps • {prof_name} (tscale={tscale_kernel})  •  Upscale: {up_short}"
        elif kind == "vsync":
            self.player.display_fps_override = 0
            self.player.video_sync = "display-resample"
            self.player.tscale = tscale_kernel
            self.player.interpolation = "yes"
            hz = self._detect_screen_hz()
            toast_msg = f"Interpolation: VSync {hz:.0f}Hz • {prof_name} (tscale={tscale_kernel})  •  Upscale: {up_short}"
        else:
            self.player.interpolation = "no"
            self.player.video_sync = "audio"
            self.player.display_fps_override = 0
            toast_msg = f"Interpolation: OFF [Native FPS]  •  Upscale: {up_short}"

        self._update_interp_combo_style()
        if show_toast:
            self._show_toast_overlay(toast_msg)
        self._refresh_stats_overlay()

    def cycle_upscale_mode(self) -> None:
        idx = self.UPSCALE_MODES.index(self._upscale_mode)
        next_mode = self.UPSCALE_MODES[(idx + 1) % len(self.UPSCALE_MODES)]
        self.set_upscale_mode(next_mode)

    def set_upscale_mode(self, mode: str, show_toast: bool = True) -> None:
        """Set GPU upscaling mode (OFF / FSR / Anime4K / RTX Tensor) independently."""
        normalized = self.UPSCALE_ALIASES.get(mode.lower(), mode.lower())
        if normalized in self.RTX_UPSCALE_MODES and not self._rtx_supported:
            normalized = "fsr_1440p" if "1440" in normalized else "fsr_4k"
        if normalized not in self.UPSCALE_MODES:
            raise ValueError(f"Unsupported upscale mode: {mode}")

        self._upscale_mode = normalized
        target_idx = self.UPSCALE_MODES.index(normalized)
        if self.combo_upscale.currentIndex() != target_idx:
            self.combo_upscale.blockSignals(True)
            self.combo_upscale.setCurrentIndex(target_idx)
            self.combo_upscale.blockSignals(False)

        interp_label = self._format_interp_short_label()
        if normalized == "off":
            self._sync_d3d11vpp_filter()
            self._rebuild_glsl_shader_chain()
            self.player.scale = "spline36"
            self.player.dscale = "mitchell"
            self.player.correct_downscaling = "no"
            toast_msg = f"Upscale: OFF (Native Resolution)  •  Interp: {interp_label}"
        else:
            self._sync_d3d11vpp_filter()
            self._rebuild_glsl_shader_chain()
            self.player.scale = "ewa_lanczossharp"
            self.player.dscale = "mitchell"
            self.player.correct_downscaling = "yes"
            self.player.sigmoid_upscaling = "yes"
            toast_msg = f"Upscale: {self._format_upscale_short_label()}  •  Interp: {interp_label}"

        self._update_upscale_combo_style()
        if show_toast:
            self._show_toast_overlay(toast_msg)
        self._refresh_stats_overlay()

    def toggle_rtx_hdr(self) -> None:
        self.set_rtx_hdr(not self._rtx_hdr_enabled)

    def set_rtx_hdr(self, enabled: bool, show_toast: bool = True) -> None:
        if not self._rtx_supported:
            return
        self._rtx_hdr_enabled = bool(enabled)
        self.btn_rtx_hdr.setChecked(self._rtx_hdr_enabled)
        self._update_rtx_hdr_button_style()
        self._sync_d3d11vpp_filter()
        if show_toast:
            state = "ON (SDR -> 10-bit HDR10 BT.2020 PQ)" if self._rtx_hdr_enabled else "OFF"
            self._show_toast_overlay(f"NVIDIA RTX Video HDR: {state}")
        self._refresh_stats_overlay()

    def toggle_demo_split(self) -> None:
        self.set_demo_split(not self._demo_enabled)

    def set_demo_split(self, enabled: bool, show_toast: bool = True) -> None:
        self._demo_enabled = bool(enabled)
        self.btn_demo.setChecked(self._demo_enabled)
        self._update_demo_button_style()
        self._rebuild_glsl_shader_chain()
        if show_toast:
            state = "ON (Left: Original | Right: Enhanced)" if self._demo_enabled else "OFF"
            self._show_toast_overlay(f"SVP Split-Screen Demo: {state}")
        self._refresh_stats_overlay()

    def _refresh_demo_banner_overlay(self) -> None:
        if not self._demo_enabled:
            try:
                self.player.command("osd-overlay", 3, "none", "", 1280, 720, 0, False, False)
            except Exception:
                pass
            return

        right_tag = self._format_upscale_short_label()
        if self._rtx_hdr_enabled:
            right_tag = f"{right_tag} + RTX HDR" if right_tag != "OFF" else "RTX HDR"
        if right_tag == "OFF":
            right_tag = "ENHANCED"

        ass = (
            rf"{{\an8\pos(640,18)\fn{self._osd_sans_font}\fs18\b1\bord2.5\shad1\3c&H100C08&}}"
            r"{\1c&HB8A394&}◄ ORIGINAL     {\1c&HF8BD38&}|     {\1c&H99D334&}"
            + right_tag.upper()
            + " ►"
        )
        try:
            self.player.command("osd-overlay", 3, "ass-events", ass, 1280, 720, 0, False, False)
        except Exception:
            pass

    def toggle_stats_overlay(self) -> None:
        self._stats_enabled = not self._stats_enabled
        self.btn_stats.setChecked(self._stats_enabled)
        self._update_stats_button_style()
        self._refresh_stats_overlay()

    def _show_toast_overlay(self, text: str, duration_ms: int = 1800) -> None:
        safe_text = text.replace("{", "(").replace("}", ")")
        ass = (
            rf"{{\an9\pos(1254,22)\fn{self._osd_sans_font}\fs18\bord2\shad1"
            r"\1c&HFCFAF8&\3c&H14100C&\4c&H000000&}" + safe_text
        )
        try:
            self.player.command("osd-overlay", 2, "ass-events", ass, 1280, 720, 0, False, False)
        except Exception:
            return
        self._toast_clear_timer.start(duration_ms)

    def _clear_toast_overlay(self) -> None:
        try:
            self.player.command("osd-overlay", 2, "none", "", 1280, 720, 0, False, False)
        except Exception:
            pass

    def _refresh_stats_overlay(self) -> None:
        if self._demo_enabled:
            self._refresh_demo_banner_overlay()

        if not self._stats_enabled:
            try:
                self.player.command("osd-overlay", 1, "none", "", 1280, 720, 0, False, False)
            except Exception:
                pass
            return

        src_fps = float(self.player.container_fps or self.player.estimated_vf_fps or 0.0)
        vf_fps = float(self.player.estimated_vf_fps or src_fps or 0.0)
        disp_fps = float(self.player.display_fps or 0.0)
        est_disp_fps = float(self.player.estimated_display_fps or 0.0)
        hwdec = str(self.player.hwdec_current or "no")
        vo = str(self.player.current_vo or "gpu-next")
        vsync = str(self.player.video_sync or "unknown")
        tscale = str(self.player.tscale or "oversample")
        interp_on = bool(self.player.interpolation)
        avsync_ms = float(self.player.avsync or 0.0) * 1000.0
        drops = int(self.player.frame_drop_count or 0)
        vo_delayed = int(self.player.vo_delayed_frame_count or 0)
        raw_w, raw_h = self._raw_source_dimensions()
        width = raw_w if raw_w > 0 else int(self.player.width or 0)
        height = raw_h if raw_h > 0 else int(self.player.height or 0)
        vout = self.player.video_out_params or {}
        out_w = int(vout.get("w") or width)
        out_h = int(vout.get("h") or height)
        out_gamma = str(vout.get("gamma") or "").upper()
        vcodec = str(self.player.video_format or "—").upper()

        _, kind, _, prof_name = self._interp_preset_info()
        if kind == "60fps" and interp_on:
            target_out_fps = disp_fps if disp_fps > 0 else float(self.TARGET_FPS)
            fps_badge = r"{\1c&H99D334&\b1}" + f"INTERP: 60FPS ({prof_name.upper()})" + r"{\b0}"
            out_fps_line = f"{target_out_fps:.2f} FPS  ({prof_name} • tscale={tscale})"
        elif kind == "vsync" and interp_on:
            native_fps = est_disp_fps if est_disp_fps > 10.0 else (disp_fps if disp_fps > 10.0 else self._detect_screen_hz())
            fps_badge = r"{\1c&HBFA42D&\b1}" + f"VSYNC {native_fps:.0f}HZ ({prof_name.upper()})" + r"{\b0}"
            out_fps_line = f"{native_fps:.2f} FPS  ({prof_name} • tscale={tscale})"
        else:
            target_out_fps = vf_fps if vf_fps > 0 else src_fps
            fps_badge = r"{\1c&HB8A394&\b1}INTERP: OFF{\b0}"
            out_fps_line = f"{target_out_fps:.2f} FPS  (Native Cadence)" if target_out_fps > 0 else "— FPS"

        upscale_ms = 0.0
        try:
            for p_info in (self.player.vo_passes or {}).get("fresh", []):
                desc = str(p_info.get("desc") or "")
                if "SmoothVideo FSR" in desc or "SmoothVideo Anime4K" in desc:
                    upscale_ms += float(p_info.get("avg") or 0.0) / 1_000_000.0
        except Exception:
            upscale_ms = 0.0

        if self._upscale_mode == "fsr_1440p":
            up_badge = r"{\1c&HFAB5A7&\b1}1440P FSR{\b0}"
            ms_tag = f" • {upscale_ms:.2f} ms" if upscale_ms > 0 else ""
            upscale_line = r"{\1c&HFAB5A7&}" + f"1440p FSR  (2560x1440 EASU+RCAS{ms_tag})"
        elif self._upscale_mode == "fsr_4k":
            up_badge = r"{\1c&H24BFFB&\b1}4K FSR{\b0}"
            ms_tag = f" • {upscale_ms:.2f} ms" if upscale_ms > 0 else ""
            upscale_line = r"{\1c&H24BFFB&}" + f"4K FSR  (3840x2160 EASU+RCAS{ms_tag})"
        elif self._upscale_mode == "anime4k_1440p":
            up_badge = r"{\1c&HB672F4&\b1}1440P ANIME4K{\b0}"
            ms_tag = f" • {upscale_ms:.2f} ms" if upscale_ms > 0 else ""
            upscale_line = r"{\1c&HB672F4&}" + f"1440p Anime4K  (2560x1440 LineRestore{ms_tag})"
        elif self._upscale_mode == "anime4k_4k":
            up_badge = r"{\1c&HF979E8&\b1}4K ANIME4K{\b0}"
            ms_tag = f" • {upscale_ms:.2f} ms" if upscale_ms > 0 else ""
            upscale_line = r"{\1c&HF979E8&}" + f"4K Anime4K  (3840x2160 LineRestore{ms_tag})"
        elif self._upscale_mode == "rtx_1440p":
            up_badge = r"{\1c&H35E6A3&\b1}1440P RTX TENSOR{\b0}"
            state_tag = "Tensor Active" if self._rtx_vsr_confirmed else "d3d11vpp"
            res_map = f"{width}x{height} -> {out_w}x{out_h}" if width and out_w else "2560x1440"
            upscale_line = r"{\1c&H35E6A3&}" + f"RTX VSR 1440p [{state_tag}] ({res_map})"
        elif self._upscale_mode == "rtx_4k":
            up_badge = r"{\1c&H80DE4A&\b1}4K RTX TENSOR{\b0}"
            state_tag = "Tensor Active" if self._rtx_vsr_confirmed else "d3d11vpp"
            res_map = f"{width}x{height} -> {out_w}x{out_h}" if width and out_w else "3840x2160"
            upscale_line = r"{\1c&H80DE4A&}" + f"RTX VSR 4K [{state_tag}] ({res_map})"
        else:
            up_badge = r"{\1c&HB8A394&\b1}UPSCALE: OFF{\b0}"
            upscale_line = r"{\1c&HFCFAF8&}OFF  (Native Resolution)"

        hdr_str = (
            r"{\1c&H3C92FB&}RTX Video HDR ON (10-bit BT.2020 PQ)"
            if (self._rtx_hdr_enabled and (self._rtx_hdr_confirmed or out_gamma == "PQ"))
            else (r"{\1c&H3C92FB&}RTX Video HDR ON" if self._rtx_hdr_enabled else (f"Native {out_gamma}" if out_gamma in ("PQ", "HLG") else "SDR (BT.709)"))
        )
        demo_tag = r"  {\1c&HF88C81&}[Demo Split ON]" if self._demo_enabled else ""

        res_str = f"{width}x{height} {vcodec}" if width and height else "No Video Loaded"
        src_str = f"{src_fps:.3f} FPS  ({res_str})" if src_fps > 0 else res_str
        panel_hz = f"{est_disp_fps:.1f} Hz" if est_disp_fps > 0 else "measuring..."

        bg_box = (
            r"{\an7\pos(18,16)\p1\bord1\1c&H1C140F&\1a&H32&\3c&H4A3B2E&\3a&H40&}"
            r"m 0 0 l 540 0 540 166 0 166{\p0}"
        )
        lbl = r"{\1c&HB8A394&}"
        val = r"{\1c&HFCFAF8&}"
        hi = r"{\1c&HF8BD38&}"
        sep = r"{\1c&H645547&}  |  "

        text_block = (
            rf"{{\an7\pos(30,24)\fn{self._osd_mono_font}\fs16\bord1.5\shad0\3c&H0D0A08&}}"
            + f"{fps_badge}{sep}{up_badge}{demo_tag}\\N"
            + f"{lbl}Output FPS : {hi}{out_fps_line}\\N"
            + f"{lbl}Upscaler   : {upscale_line}\\N"
            + f"{lbl}Color/HDR  : {val}{hdr_str}\\N"
            + f"{lbl}Source     : {val}{src_str}\\N"
            + f"{lbl}GPU / Dec  : {val}vo={vo} ({self._gpu_api_label})  hwdec={hwdec}\\N"
            + f"{lbl}Sync / A-V : {val}{vsync} ({panel_hz})  A-V: {avsync_ms:+.1f} ms  Drops: {drops} ({vo_delayed})"
        )

        try:
            self.player.command(
                "osd-overlay",
                1,
                "ass-events",
                bg_box + "\n" + text_block,
                1280,
                720,
                0,
                False,
                False,
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Periodic UI Synchronization
    # ------------------------------------------------------------------
    def _poll_playback_state(self) -> None:
        if not self._has_media:
            return

        try:
            dur = float(self.player.duration or 0.0)
            pos = float(self.player.time_pos or 0.0)
            paused = bool(self.player.pause)
            eof = bool(self.player.eof_reached)
            hwdec = str(self.player.hwdec_current or "")
            src_fps = float(self.player.container_fps or 0.0)
        except Exception:
            return

        if dur > 0 and abs(dur - self._duration) > 0.05:
            self._duration = dur
            self.lbl_time_total.setText(format_timestamp(dur))

        if not self.seek_slider.is_dragging and self._duration > 0:
            ratio = max(0.0, min(1.0, pos / self._duration))
            self.seek_slider.setValue(int(ratio * self.seek_slider.maximum()))
            self.lbl_time_current.setText(format_timestamp(pos))

        expected_btn = "Play" if (paused or eof) else "Pause"
        if self.btn_play.text() != expected_btn:
            self.btn_play.setText(expected_btn)

        if self._upscale_mode in ("rtx_1440p", "rtx_4k") or self._rtx_hdr_enabled:
            self._sync_d3d11vpp_filter()

        live_hz = self._detect_screen_hz()
        for idx, prof_label in ((4, "Crisp"), (5, "Balanced"), (6, "Fluid")):
            expected_text = f"Interp: VSync ({live_hz:.0f}Hz) • {prof_label}"
            if self.combo_interp.itemText(idx) != expected_text:
                self.combo_interp.setItemText(idx, expected_text)

        if self._current_file and src_fps > 0:
            _, kind, _, prof = self._interp_preset_info()
            if kind == "60fps":
                mode_tag = f"{src_fps:.2f}->60fps {prof}"
            elif kind == "vsync":
                est_hz = float(self.player.estimated_display_fps or 0.0)
                hz_val = est_hz if est_hz > 10.0 else live_hz
                mode_tag = f"{src_fps:.2f}->{hz_val:.0f}Hz {prof}"
            else:
                mode_tag = f"{src_fps:.2f}fps"
            up_tag = f" • {self._format_upscale_short_label()}" if self._upscale_mode != "off" else ""
            hdr_tag = " • RTX HDR" if self._rtx_hdr_enabled else ""
            demo_tag = " • Demo" if self._demo_enabled else ""
            hw_tag = f" • {hwdec}" if hwdec and hwdec != "no" else ""
            status_str = f"{self._current_file.name}  ({mode_tag}{up_tag}{hdr_tag}{demo_tag}{hw_tag})"
            avail_w = max(80, self.lbl_status.width() - 12)
            elided = self.lbl_status.fontMetrics().elidedText(
                status_str, Qt.TextElideMode.ElideMiddle, avail_w
            )
            if self.lbl_status.text() != elided:
                self.lbl_status.setText(elided)
                self.lbl_status.setToolTip(status_str)

    # ------------------------------------------------------------------
    # Fullscreen & Auto-Hide Handling
    # ------------------------------------------------------------------
    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen_if_active()
        else:
            self.showFullScreen()
            self.btn_fullscreen.setText("Exit Fullscreen")
            self._fs_hide_timer.start()

    def _exit_fullscreen_if_active(self) -> None:
        if self.isFullScreen():
            self._fs_hide_timer.stop()
            self.unsetCursor()
            self.control_panel.setVisible(True)
            self.showNormal()
            self.btn_fullscreen.setText("Fullscreen")

    def _on_user_mouse_activity(self) -> None:
        if self.isFullScreen():
            self.unsetCursor()
            if not self.control_panel.isVisible():
                self.control_panel.setVisible(True)
            self._fs_hide_timer.start()

    def _auto_hide_fullscreen_chrome(self) -> None:
        if not self.isFullScreen():
            return
        cursor_global = self.cursor().pos()
        panel_rect = self.control_panel.rect()
        local_pos = self.control_panel.mapFromGlobal(cursor_global)
        if self.control_panel.isVisible() and panel_rect.contains(local_pos):
            self._fs_hide_timer.start()
            return
        if self._has_media and not bool(self.player.pause):
            self.control_panel.setVisible(False)
            self.setCursor(Qt.CursorShape.BlankCursor)

    # ------------------------------------------------------------------
    # Drag & Drop + Clean Shutdown
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.load_file(Path(url.toLocalFile()))
                event.acceptProposedAction()
                return

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.Type.MouseMove and self.isFullScreen():
            self._on_user_mouse_activity()
        return super().event(ev)

    def closeEvent(self, event) -> None:
        self._ui_timer.stop()
        self._stats_timer.stop()
        self._toast_clear_timer.stop()
        self._fs_hide_timer.stop()
        try:
            self.player.terminate()
        except Exception:
            pass
        event.accept()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SmoothVideo — Cross-platform GPU-interpolated & upscaled desktop media player"
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Optional local video file path (MP4, MKV, WebM, MOV, AVI) to play immediately",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Start with the on-screen FPS / GPU telemetry overlay enabled",
    )
    parser.add_argument(
        "--interp",
        choices=[
            "off",
            "60fps",
            "60fps_crisp",
            "60fps_balanced",
            "60fps_fluid",
            "vsync",
            "vsync_crisp",
            "vsync_balanced",
            "vsync_fluid",
        ],
        default="60fps_crisp",
        help="Initial GPU frame interpolation & smoothness preset",
    )
    parser.add_argument(
        "--no-interp",
        action="store_true",
        help="Shortcut to start with frame interpolation turned OFF",
    )
    parser.add_argument(
        "--upscale",
        choices=[
            "off",
            "fsr_1440p",
            "fsr_4k",
            "anime4k_1440p",
            "anime4k_4k",
            "rtx_1440p",
            "rtx_4k",
            "1440p",
            "4k",
        ],
        default="off",
        help="Initial GPU upscaling mode (FSR, Anime4K, or Windows NVIDIA RTX Tensor)",
    )
    parser.add_argument(
        "--rtx-hdr",
        action="store_true",
        help="Start with NVIDIA RTX Video HDR (SDR -> HDR10 Tensor tone-expansion) enabled on Windows RTX GPUs",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Start with SVP-style vertical split-screen Before/After demo mode enabled",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    prepare_qt_platform_env()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    app = QApplication(sys.argv)
    locale.setlocale(locale.LC_NUMERIC, "C")
    app.setApplicationName("SmoothVideo")

    initial_path = Path(args.file) if args.file else None
    init_interp = "off" if args.no_interp else args.interp
    window = SmoothVideoPlayer(
        initial_file=initial_path,
        start_stats=args.stats,
        start_interp=init_interp,
        start_upscale=args.upscale,
        start_rtx_hdr=args.rtx_hdr,
        start_demo=args.demo,
    )
    window.show()
    return app.exec()
