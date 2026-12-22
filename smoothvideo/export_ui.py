"""Export dialog: render the current video to 60fps with optional 1440p / 4K upscaling."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from PyQt6.QtCore import QProcess, QTimer, Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from smoothvideo.exporter import output_size


def worker_command(args: list[str]) -> tuple[str, list[str]]:
    """Command used to relaunch this app as an export worker (works frozen and from source)."""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--export-worker", *args]
    code = "import sys; from smoothvideo.app import main; raise SystemExit(main(sys.argv[1:]))"
    return sys.executable, ["-c", code, "--export-worker", *args]


def _fmt_time(sec: float | None) -> str:
    if sec is None or sec < 0:
        return "--:--"
    s = int(sec)
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class ExportDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        src: Path,
        src_size: tuple[int, int],
        ai_available: bool,
        default_interp: str,
        default_upscale: str,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Video")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._src = src
        self._src_w, self._src_h = src_size
        self._proc: QProcess | None = None
        self._status_file = Path(tempfile.gettempdir()) / f"smoothvideo_export_{os.getpid()}.json"
        self._dst = ""
        self._finished_ok = False

        self.setStyleSheet(
            """
            QDialog { background-color: #0F172A; color: #F1F5F9; }
            QLabel { color: #E2E8F0; font-size: 13px; }
            QLineEdit, QComboBox { background: #1E293B; color: #F1F5F9; border: 1px solid #334155;
                                    border-radius: 6px; padding: 6px 8px; }
            QComboBox QAbstractItemView { background: #111621; color: #F1F5F9; selection-background-color: #2563EB; }
            QPushButton { background: #1E293B; color: #F1F5F9; border: 1px solid #334155; border-radius: 6px; padding: 7px 14px; }
            QPushButton:hover { background: #283548; }
            QPushButton#Primary { background: #2563EB; border-color: #3B82F6; font-weight: 600; }
            QProgressBar { background: #1E293B; border: 1px solid #334155; border-radius: 6px; text-align: center;
                           color: #FFFFFF; height: 22px; }
            QProgressBar::chunk { background: #0EA5E9; border-radius: 5px; }
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(QLabel(f"<b>Export:</b> {src.name}  ({self._src_w}x{self._src_h})"))

        lay.addWidget(QLabel("Frame rate"))
        self.cb_interp = QComboBox()
        if ai_available:
            self.cb_interp.addItem("60fps - AI RIFE (TensorRT, best quality)", "rife")
        self.cb_interp.addItem("60fps - Smooth blend (Crisp)", "blend_crisp")
        self.cb_interp.addItem("60fps - Smooth blend (Balanced)", "blend_balanced")
        self.cb_interp.addItem("60fps - Smooth blend (Fluid)", "blend_fluid")
        self.cb_interp.addItem("Keep original frame rate", "none")
        self._select(self.cb_interp, default_interp)
        lay.addWidget(self.cb_interp)

        lay.addWidget(QLabel("Upscale"))
        self.cb_up = QComboBox()
        self.cb_up.addItem("Off (native resolution)", "off")
        self.cb_up.addItem("1440p (2K) - FSR", "fsr_1440p")
        self.cb_up.addItem("4K - FSR", "fsr_4k")
        self.cb_up.addItem("1440p (2K) - Anime4K", "anime4k_1440p")
        self.cb_up.addItem("4K - Anime4K", "anime4k_4k")
        self.cb_up.addItem("1440p (2K) - Lanczos (plain)", "lanczos_1440p")
        self.cb_up.addItem("4K - Lanczos (plain)", "lanczos_4k")
        self._select(self.cb_up, default_upscale)
        lay.addWidget(self.cb_up)

        lay.addWidget(QLabel("Save as"))
        row = QHBoxLayout()
        self.ed_out = QLineEdit()
        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.clicked.connect(self._browse)
        row.addWidget(self.ed_out, 1)
        row.addWidget(self.btn_browse)
        lay.addLayout(row)

        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color: #94A3B8; font-size: 12px;")
        lay.addWidget(self.lbl_info)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)
        self.lbl_stage = QLabel("")
        self.lbl_stage.setVisible(False)
        lay.addWidget(self.lbl_stage)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_start = QPushButton("Start Export")
        self.btn_start.setObjectName("Primary")
        self.btn_start.clicked.connect(self._start)
        self.btn_cancel = QPushButton("Close")
        self.btn_cancel.clicked.connect(self._cancel_or_close)
        btns.addWidget(self.btn_start)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)

        self.cb_interp.currentIndexChanged.connect(self._update_info)
        self.cb_up.currentIndexChanged.connect(self._update_info)
        self.cb_up.currentIndexChanged.connect(self._update_default_name)
        self.cb_interp.currentIndexChanged.connect(self._update_default_name)
        self._update_default_name()
        self._update_info()

        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._poll)

    @staticmethod
    def _select(cb: QComboBox, data: str) -> None:
        for i in range(cb.count()):
            if cb.itemData(i) == data:
                cb.setCurrentIndex(i)
                return

    def _default_name(self) -> str:
        interp = str(self.cb_interp.currentData())
        up = str(self.cb_up.currentData())
        ow, oh = output_size(self._src_w, self._src_h, up)
        tag = "60fps" if interp != "none" else "orig"
        suffix = f"_{tag}" + (f"_{oh}p" if (ow, oh) != (self._src_w, self._src_h) else "")
        return str(self._src.with_name(self._src.stem + suffix + ".mp4"))

    def _update_default_name(self) -> None:
        cur = self.ed_out.text().strip()
        if not cur or getattr(self, "_name_auto", True):
            self.ed_out.setText(self._default_name())
            self._name_auto = True

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export video as", self.ed_out.text(), "MP4 video (*.mp4);;Matroska video (*.mkv)"
        )
        if path:
            self.ed_out.setText(path)
            self._name_auto = False

    def _update_info(self) -> None:
        up = str(self.cb_up.currentData())
        interp = str(self.cb_interp.currentData())
        ow, oh = output_size(self._src_w, self._src_h, up)
        fps = "original fps" if interp == "none" else "60 fps"
        note = " Source is already this size or larger; no upscaling applied." if up != "off" and (ow, oh) == (self._src_w, self._src_h) else ""
        self.lbl_info.setText(f"Output: {ow}x{oh} @ {fps}, SDR, AAC audio (subtitles not included).{note}")

    def _set_busy(self, busy: bool) -> None:
        for w in (self.cb_interp, self.cb_up, self.ed_out, self.btn_browse, self.btn_start):
            w.setEnabled(not busy)
        self.btn_cancel.setText("Cancel Export" if busy else "Close")
        self.progress.setVisible(busy or self._finished_ok)
        self.lbl_stage.setVisible(busy or self._finished_ok)

    def _start(self) -> None:
        dst = self.ed_out.text().strip()
        if not dst:
            return
        if Path(dst).resolve() == self._src.resolve():
            QMessageBox.warning(self, "Export", "Output file must differ from the source file.")
            return
        if Path(dst).exists():
            r = QMessageBox.question(self, "Export", f"Overwrite existing file?\n{dst}")
            if r != QMessageBox.StandardButton.Yes:
                return
        self._dst = dst
        self._finished_ok = False
        try:
            self._status_file.unlink(missing_ok=True)
        except OSError:
            pass
        exe, args = worker_command(
            [
                "--src", str(self._src),
                "--dst", dst,
                "--interp", str(self.cb_interp.currentData()),
                "--upscale", str(self.cb_up.currentData()),
                "--status-file", str(self._status_file),
            ]
        )
        self._proc = QProcess(self)
        self._proc.finished.connect(self._on_proc_finished)
        self._proc.start(exe, args)
        self.progress.setValue(0)
        self.lbl_stage.setText("Starting...")
        self._set_busy(True)
        self._timer.start()

    def _read_status(self) -> dict:
        try:
            return json.loads(self._status_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _poll(self) -> None:
        st = self._read_status()
        if not st:
            return
        dur = float(st.get("dur") or 0.0)
        pos = float(st.get("pos") or 0.0)
        if dur > 0:
            self.progress.setValue(min(1000, int(1000 * pos / dur)))
        speed = st.get("speed")
        spd = f"  |  {speed:.2f}x realtime" if speed else ""
        self.lbl_stage.setText(f"{st.get('stage', '')}  |  {_fmt_time(pos)} / {_fmt_time(dur)}  |  ETA {_fmt_time(st.get('eta'))}{spd}")

    def _on_proc_finished(self, code: int, _status) -> None:
        self._timer.stop()
        st = self._read_status()
        self._proc = None
        out_ok = bool(self._dst) and Path(self._dst).is_file() and Path(self._dst).stat().st_size > 4096
        if code == 0 and out_ok and not st.get("error"):
            self._finished_ok = True
            self.progress.setValue(1000)
            self._set_busy(False)
            self.lbl_stage.setText(st.get("stage", "Finished"))
            self.btn_start.setEnabled(True)
            QMessageBox.information(self, "Export complete", f"Saved:\n{self._dst}")
        else:
            err = st.get("error") or f"Export worker exited with code {code}."
            self._set_busy(False)
            self.progress.setVisible(False)
            self.lbl_stage.setVisible(True)
            self.lbl_stage.setText("Export failed.")
            try:
                if self._dst and Path(self._dst).exists():
                    Path(self._dst).unlink()
            except OSError:
                pass
            QMessageBox.warning(self, "Export failed", err)

    def _cancel_or_close(self) -> None:
        if self._proc is not None:
            self._proc.finished.disconnect(self._on_proc_finished)
            self._proc.kill()
            self._proc.waitForFinished(3000)
            self._proc = None
            self._timer.stop()
            try:
                if self._dst and Path(self._dst).exists():
                    Path(self._dst).unlink()
            except OSError:
                pass
            self._set_busy(False)
            self.progress.setVisible(False)
            self.lbl_stage.setText("Export cancelled.")
            self.lbl_stage.setVisible(True)
            return
        self.accept()

    def closeEvent(self, event) -> None:
        if self._proc is not None:
            self._cancel_or_close()
        super().closeEvent(event)
