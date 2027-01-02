"""The Audiophile page of the Effects window: mode switch, live sound path, parametric EQ and DAC formats."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from rvl.config.settings import AppConfig
from rvl.engine.audiophile import (
    MAX_PEQ_BANDS,
    PEQ_GAIN_TYPES,
    PEQ_TYPES,
    SoundPath,
    build_sound_path,
    effective_peq_preamp,
    export_parametric_eq,
    log_freqs,
    normalize_peq_bands,
    parse_parametric_eq,
    peq_response_db,
    set_audiophile_mode,
)
from rvl.engine.dac_probe import DOP_RATES, PROBE_RATES, DacCaps
from rvl.ui.tokens import VideoStyleTokens, accent_hex, ui_font

GREEN, AMBER, MUTED = "#4ADE80", "#FBBF24", "#94A3B8"
_VERDICT_COLORS = {"perfect": GREEN, "shared": AMBER, "lossy_out": AMBER, "idle": MUTED}
_RANGE_DB = 15.0


def _qcolor(hex_rgb: str, alpha: int = 255) -> QColor:
    c = QColor(hex_rgb)
    c.setAlpha(alpha)
    return c


class _Spin(QDoubleSpinBox):
    """Number box that leaves the mouse wheel to the page (a scroll must never change the sound)."""

    def __init__(self, lo: float, hi: float, step: float, decimals: int, suffix: str = "") -> None:
        super().__init__()
        self.setRange(lo, hi)
        self.setSingleStep(step)
        self.setDecimals(decimals)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)  # arrow keys still step
        self.setMinimumWidth(58)

    def wheelEvent(self, event) -> None:
        event.ignore()


class SoundPathView(QWidget):
    """File -> processing -> volume -> output -> device, one glass tile per step."""

    _TILE_H = 66
    _GAP = 16

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._path = build_sound_path({"playing": False})
        self._accent = accent_hex("ios")
        self._radius = 8.0
        self._rects: list[QRectF] = []
        self.setMouseTracking(True)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_look(self, accent: str, radius: float) -> None:
        self._accent, self._radius = accent, radius
        self.update()

    def set_path(self, path: SoundPath) -> None:
        if path == self._path:
            return
        self._path = path
        self.setAccessibleName(
            "Sound path: " + ", ".join(f"{s.title} {s.value} {s.detail}".strip() for s in path.stages) if path.stages else "Sound path: nothing playing"
        )
        self.updateGeometry()
        self.update()

    def _columns(self, width: int) -> int:
        n = max(1, len(self._path.stages))
        return max(1, min(n, int((width + self._GAP) // (160 + self._GAP))))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        if not self._path.stages:
            return self._TILE_H
        rows = math.ceil(len(self._path.stages) / self._columns(width))
        return rows * self._TILE_H + (rows - 1) * 10

    def sizeHint(self) -> QSize:
        return QSize(640, self.heightForWidth(max(320, self.width())))

    def minimumSizeHint(self) -> QSize:
        return QSize(280, self.heightForWidth(max(280, self.width())))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        stages = self._path.stages
        self._rects = []
        if not stages:
            p.setPen(QPen(QColor(255, 255, 255, 30), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius, self._radius)
            p.setPen(_qcolor("#FFFFFF", 150))
            p.setFont(ui_font(11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._path.explain)
            p.end()
            return
        cols = self._columns(self.width())
        tile_w = (self.width() - (cols - 1) * self._GAP) / cols
        for i, st in enumerate(stages):
            col, row = i % cols, i // cols
            r = QRectF(col * (tile_w + self._GAP), row * (self._TILE_H + 10), tile_w, self._TILE_H).adjusted(0.5, 0.5, -0.5, -0.5)
            self._rects.append(r)
            p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
            p.setBrush(QColor(255, 255, 255, 14))
            p.drawRoundedRect(r, self._radius, self._radius)
            dot = {"same": GREEN, "warn": AMBER, "lossy": MUTED}.get(st.state, self._accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(dot))
            p.drawEllipse(QPointF(r.right() - 12.0, r.top() + 13.0), 3.5, 3.5)
            x, w = r.left() + 10.0, r.width() - 20.0
            for text, dy, font, alpha, cut in (
                (st.title, 5.0, ui_font(10), 165, 14.0),
                (st.value, 22.0, ui_font(12, QFont.Weight.DemiBold), 255, 0.0),
                (st.detail, 42.0, ui_font(10), 165, 0.0),
            ):
                p.setFont(font)
                p.setPen(_qcolor("#FFFFFF", alpha))
                line = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, w - cut)
                p.drawText(QRectF(x, r.top() + dy, w - cut, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            if i + 1 < len(stages) and col + 1 < cols:
                cx, cy = r.right() + self._GAP / 2, r.center().y()
                p.setPen(QPen(QColor(255, 255, 255, 120), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(cx - 2.5, cy - 4), QPointF(cx + 2, cy))
                p.drawLine(QPointF(cx + 2, cy), QPointF(cx - 2.5, cy + 4))
        p.end()

    def mouseMoveEvent(self, event) -> None:
        for r, st in zip(self._rects, self._path.stages):
            if r.contains(event.position()):
                QToolTip.showText(event.globalPosition().toPoint(), "\n".join(x for x in (st.title, st.value, st.detail) if x), self)
                return
        QToolTip.hideText()


class PeqGraph(QWidget):
    """Combined EQ curve with one draggable handle per band."""

    band_dragged = Signal(int, float, float)  # index, Hz, dB
    band_added = Signal(float, float)
    band_selected = Signal(int)

    _L, _R, _T, _B = 34.0, 10.0, 10.0, 20.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bands: list[dict[str, Any]] = []
        self._preamp = 0.0
        self._enabled_eq = False
        self._accent = accent_hex("ios")
        self._radius = 8.0
        self._selected = -1
        self._drag = -1
        self._freqs = log_freqs(260)
        self._curve: list[float] = [0.0] * len(self._freqs)
        self.setMinimumHeight(190)
        self.setMouseTracking(True)
        self.setToolTip("Drag a dot to change its frequency and gain. Double-click an empty spot to add a band.")

    def set_look(self, accent: str, radius: float) -> None:
        self._accent, self._radius = accent, radius
        self.update()

    def set_bands(self, bands: list[dict[str, Any]], preamp: float, enabled: bool) -> None:
        self._bands, self._preamp, self._enabled_eq = bands, preamp, enabled
        self._curve = peq_response_db(bands, self._freqs)
        if self._selected >= len(bands):
            self._selected = -1
        self.update()

    def set_selected(self, idx: int) -> None:
        self._selected = idx
        self.update()

    def _plot(self) -> QRectF:
        return QRectF(self._L, self._T, max(10.0, self.width() - self._L - self._R), max(10.0, self.height() - self._T - self._B))

    def _x(self, hz: float) -> float:
        r = self._plot()
        return r.left() + r.width() * math.log(max(20.0, min(20000.0, hz)) / 20.0) / math.log(1000.0)

    def _y(self, db: float) -> float:
        r = self._plot()
        return r.center().y() - r.height() / 2 * max(-_RANGE_DB, min(_RANGE_DB, db)) / _RANGE_DB

    def _at(self, pos: QPointF) -> tuple[float, float]:
        r = self._plot()
        fx = max(0.0, min(1.0, (pos.x() - r.left()) / r.width()))
        db = (r.center().y() - pos.y()) / (r.height() / 2) * _RANGE_DB
        return 20.0 * 1000.0**fx, max(-_RANGE_DB, min(_RANGE_DB, db))

    def _handle(self, b: dict[str, Any]) -> QPointF:
        return QPointF(self._x(b["freq"]), self._y(b["gain"]))

    def _hit(self, pos: QPointF) -> int:
        best, dist = -1, 13.0
        for i, b in enumerate(self._bands):
            h = self._handle(b)
            d = math.hypot(h.x() - pos.x(), h.y() - pos.y())
            if d < dist:
                best, dist = i, d
        return best

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._drag = self._hit(event.position())
        self._selected = self._drag
        self.band_selected.emit(self._drag)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._drag >= 0 and event.buttons() & Qt.MouseButton.LeftButton:
            hz, db = self._at(event.position())
            self.band_dragged.emit(self._drag, hz, db)
            return
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._hit(event.position()) >= 0 else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag = -1

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._hit(event.position()) < 0:
            self._drag = -1
            self.band_added.emit(*self._at(event.position()))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self._plot()
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.setBrush(QColor(0, 0, 0, 46))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius, self._radius)
        p.setFont(ui_font(9))
        for db in (-12, -6, 0, 6, 12):
            y = self._y(db)
            p.setPen(QPen(QColor(255, 255, 255, 62 if db == 0 else 22), 1.0))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(_qcolor("#FFFFFF", 140))
            p.drawText(QRectF(2, y - 8, self._L - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{db:+d}" if db else "0")
        for hz, lbl in ((50, "50"), (100, "100"), (200, "200"), (500, "500"), (1000, "1k"), (2000, "2k"), (5000, "5k"), (10000, "10k")):
            x = self._x(hz)
            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.setPen(_qcolor("#FFFFFF", 140))
            p.drawText(QRectF(x - 20, r.bottom() + 2, 40, 16), Qt.AlignmentFlag.AlignCenter, lbl)
        color = QColor(self._accent) if self._enabled_eq else QColor(MUTED)
        path = QPainterPath()
        for i, (f, db) in enumerate(zip(self._freqs, self._curve)):
            pt = QPointF(self._x(f), self._y(db))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        fill = QPainterPath(path)
        fill.lineTo(r.right(), self._y(0))
        fill.lineTo(r.left(), self._y(0))
        fill.closeSubpath()
        tint = QColor(color)
        tint.setAlpha(38)
        p.fillPath(fill, tint)
        p.setPen(QPen(color, 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        for i, b in enumerate(self._bands):
            c = self._handle(b)
            sel = i == self._selected
            p.setPen(QPen(QColor("#FFFFFF") if sel else color, 2.0))
            p.setBrush(color if b["on"] else QColor(40, 44, 54))
            p.drawEllipse(c, 7.5 if sel else 6.0, 7.5 if sel else 6.0)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(ui_font(8, QFont.Weight.Bold))
            p.drawText(QRectF(c.x() - 9, c.y() - 21, 18, 12), Qt.AlignmentFlag.AlignCenter, str(i + 1))
        p.end()


class _BandRow(QWidget):
    edited = Signal()
    removed = Signal(object)
    focused = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        self.chk = QCheckBox("1")
        self.chk.setFixedWidth(42)
        self.chk.setToolTip("Turn this band on or off")
        self.cmb = QComboBox()
        self.cmb.setMinimumWidth(92)
        for key, lbl in PEQ_TYPES:
            self.cmb.addItem(lbl, key)
        self.freq = _Spin(20, 20000, 10, 0, " Hz")
        self.gain = _Spin(-20, 20, 0.5, 1, " dB")
        self.q = _Spin(0.1, 20, 0.1, 2)
        self.q.setPrefix("Q ")
        self.q.setMinimumWidth(74)
        self.q.setToolTip("Width: a low Q is wide, a high Q is narrow")
        for w, name in ((self.cmb, "Band type"), (self.freq, "Frequency"), (self.gain, "Gain"), (self.q, "Q, width")):
            w.setAccessibleName(name)
        self.btn = QPushButton("\u2715")
        self.btn.setFixedWidth(28)
        self.btn.setStyleSheet("padding: 4px 0;")
        self.btn.setToolTip("Remove this band")
        self.btn.setAccessibleName("Remove band")
        lay.addWidget(self.chk)
        lay.addWidget(self.cmb, 3)
        lay.addWidget(self.freq, 3)
        lay.addWidget(self.gain, 3)
        lay.addWidget(self.q, 2)
        lay.addWidget(self.btn)
        self.chk.toggled.connect(self.edited)
        self.cmb.currentIndexChanged.connect(self._on_type)
        for s in (self.freq, self.gain, self.q):
            s.valueChanged.connect(self.edited)
        self.btn.clicked.connect(lambda: self.removed.emit(self))

    def _on_type(self) -> None:
        self.gain.setEnabled(self.cmb.currentData() in PEQ_GAIN_TYPES)
        self.edited.emit()

    def load(self, number: int, b: dict[str, Any]) -> None:
        for w in (self.chk, self.cmb, self.freq, self.gain, self.q):
            w.blockSignals(True)
        self.chk.setText(str(number))
        self.chk.setChecked(b["on"])
        self.cmb.setCurrentIndex(max(0, self.cmb.findData(b["type"])))
        self.freq.setValue(b["freq"])
        self.gain.setValue(b["gain"])
        self.gain.setEnabled(b["type"] in PEQ_GAIN_TYPES)
        self.q.setValue(b["q"])
        for w in (self.chk, self.cmb, self.freq, self.gain, self.q):
            w.blockSignals(False)

    def merged_into(self, old: dict[str, Any]) -> dict[str, Any]:
        """New values, keeping the exact imported number wherever its rounded display was not touched."""
        new = dict(old, on=self.chk.isChecked(), type=str(self.cmb.currentData()))
        for key, spin in (("freq", self.freq), ("gain", self.gain), ("q", self.q)):
            if abs(round(float(old[key]), spin.decimals()) - spin.value()) > 1e-9:
                new[key] = spin.value()
        return new


class AudiophilePage(QWidget):
    """Edits AppConfig.audio directly and emits ``changed`` whenever the player must re-apply it."""

    changed = Signal()

    def __init__(self, config: AppConfig, mpv_ctrl: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.mpv_ctrl = mpv_ctrl
        self._loading = False
        self._rows: list[_BandRow] = []
        self._columns = 0
        self._accent = accent_hex("ios")
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # --- Mode ---
        box = QGroupBox("Audiophile Mode")
        form = QFormLayout(box)
        self.chk_mode = QCheckBox("Play music untouched")
        self.lbl_mode = QLabel(
            "Turns off RVL's loudness boost, bass cut, limiter and effects, and lets your DAC run at each song's own sample rate."
        )
        self.lbl_mode.setWordWrap(True)
        self.lbl_mode.setProperty("quiet", True)
        self.lbl_mode.setStyleSheet("font-size: 11px; font-weight: 400; background: transparent;")
        form.addRow(self.chk_mode)
        form.addRow(self.lbl_mode)
        row = QHBoxLayout()
        self.cmb_scope = QComboBox()
        self.cmb_scope.setMinimumWidth(120)
        self.cmb_scope.addItem("Music only", "music")
        self.cmb_scope.addItem("Music and video", "all")
        self.chk_excl = QCheckBox("Exclusive output")
        self.chk_excl.setToolTip("Bypasses the Windows mixer. Other apps are silent while music plays.")
        row.addWidget(self.cmb_scope, 1)
        row.addSpacing(8)
        row.addWidget(self.chk_excl)
        form.addRow("Use for:", row)
        row = QHBoxLayout()
        self.cmb_dsd = QComboBox()
        self.cmb_dsd.setMinimumWidth(120)
        self.cmb_dsd.addItem("Convert to PCM (works everywhere)", "pcm")
        self.cmb_dsd.addItem("DSD direct (needs a DoP DAC)", "dop")
        self.cmb_rg = QComboBox()
        for lbl, key in (("Off", "no"), ("Track", "track"), ("Album", "album")):
            self.cmb_rg.addItem(lbl, key)
        self.cmb_rg.setToolTip("Plays songs at a similar loudness, using the ReplayGain tags in your files")
        row.addWidget(self.cmb_dsd, 1)
        row.addSpacing(8)
        row.addWidget(QLabel("ReplayGain:"))
        row.addWidget(self.cmb_rg)
        form.addRow("DSD files:", row)
        self.lbl_dsd = QLabel("")
        self.lbl_dsd.setWordWrap(True)
        self.lbl_dsd.setStyleSheet(f"font-size: 11px; font-weight: 400; color: {AMBER}; background: transparent;")
        form.addRow(self.lbl_dsd)
        lay.addWidget(box)

        # --- Sound path ---
        box = QGroupBox("Sound Path")
        v = QVBoxLayout(box)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.lbl_verdict = QLabel("")
        self.lbl_verdict.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.lbl_explain = QLabel("")
        self.lbl_explain.setWordWrap(True)
        self.lbl_explain.setStyleSheet("font-size: 11px; font-weight: 400; background: transparent;")
        row.addWidget(self.lbl_verdict)
        row.addWidget(self.lbl_explain, 1)
        v.addLayout(row)
        self.path_view = SoundPathView()
        v.addWidget(self.path_view)
        lay.addWidget(box)

        # --- Parametric EQ ---
        box = QGroupBox("Parametric EQ")
        v = QVBoxLayout(box)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.chk_peq = QCheckBox("Enable")
        self.lbl_peq = QLabel("")
        self.lbl_peq.setProperty("quiet", True)
        self.lbl_peq.setStyleSheet("font-size: 11px; font-weight: 400; background: transparent;")
        self.lbl_peq.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # buttons keep their room
        self.btn_import = QPushButton("Import...")
        self.btn_import.setToolTip("Load a headphone correction from AutoEq, or any Equalizer APO parametric .txt")
        self.btn_export = QPushButton("Export...")
        self.btn_add = QPushButton("Add Band")
        self.btn_clear = QPushButton("Clear")
        row.addWidget(self.chk_peq)
        row.addWidget(self.lbl_peq, 1)
        for b in (self.btn_add, self.btn_import, self.btn_export, self.btn_clear):
            row.addWidget(b)
        v.addLayout(row)
        self.graph = PeqGraph()
        v.addWidget(self.graph)
        row = QHBoxLayout()
        self.chk_auto = QCheckBox("Automatic headroom")
        self.chk_auto.setToolTip("Lowers the level by the size of the biggest boost, so boosted notes don't clip")
        self.spn_pre = _Spin(-20, 6, 0.5, 1, " dB")
        self.spn_pre.setAccessibleName("Preamp")
        row.addWidget(self.chk_auto)
        row.addSpacing(8)
        row.addWidget(QLabel("Preamp:"))
        row.addWidget(self.spn_pre)
        row.addStretch(1)
        v.addLayout(row)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(5)
        v.addLayout(self.grid)
        lay.addWidget(box)

        # --- DAC ---
        box = QGroupBox("Your DAC")
        v = QVBoxLayout(box)
        v.setSpacing(8)
        row = QHBoxLayout()
        self.lbl_dac = QLabel("")
        self.lbl_dac.setWordWrap(True)
        self.btn_check = QPushButton("Check Again")
        self.btn_check.setToolTip("Asks Windows which formats the device accepts. Nothing is played.")
        row.addWidget(self.lbl_dac, 1)
        row.addWidget(self.btn_check)
        v.addLayout(row)
        chips = QHBoxLayout()
        chips.setSpacing(5)
        self._rate_chips: dict[int, QLabel] = {}
        for rate in PROBE_RATES:
            c = QLabel("")
            c.setMinimumWidth(44)
            c.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chips.addWidget(c, 1)
            self._rate_chips[rate] = c
        v.addLayout(chips)
        self.lbl_dac_note = QLabel("")
        self.lbl_dac_note.setWordWrap(True)
        self.lbl_dac_note.setProperty("quiet", True)
        self.lbl_dac_note.setStyleSheet("font-size: 11px; font-weight: 400; background: transparent;")
        v.addWidget(self.lbl_dac_note)
        lay.addWidget(box)
        lay.addStretch(1)

        self.chk_mode.toggled.connect(self._on_mode)
        self.chk_excl.toggled.connect(self._on_options)
        self.cmb_scope.currentIndexChanged.connect(self._on_options)
        self.cmb_dsd.currentIndexChanged.connect(self._on_options)
        self.cmb_rg.currentIndexChanged.connect(self._on_options)
        self.chk_peq.toggled.connect(self._on_peq_options)
        self.chk_auto.toggled.connect(self._on_peq_options)
        self.spn_pre.valueChanged.connect(self._on_peq_options)
        self.graph.band_dragged.connect(self._on_drag)
        self.graph.band_added.connect(self._on_graph_add)
        self.btn_add.clicked.connect(lambda: self._add_band(1000.0, 0.0))
        self.btn_clear.clicked.connect(self._clear)
        self.btn_import.clicked.connect(self._import)
        self.btn_export.clicked.connect(self._export)
        self.btn_check.clicked.connect(self._check_dac)

        self._timer = QTimer(self)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self.refresh_path)

    # ---------------- look ----------------

    def set_tokens(self, tokens: VideoStyleTokens) -> None:
        self._accent = tokens.accent
        rad = 8.0 if tokens.app_style == "windows" else 14.0
        self.path_view.set_look(tokens.accent, rad)
        self.graph.set_look(tokens.accent, rad)
        self.refresh_path()
        self._show_caps()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()
        self.refresh()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_rows()

    # ---------------- state -> widgets ----------------

    def refresh(self) -> None:
        a = self.config.audio
        self._loading = True
        try:
            self.chk_mode.setChecked(a.audiophile_mode)
            self.chk_excl.setChecked(a.audiophile_exclusive)
            self.cmb_scope.setCurrentIndex(max(0, self.cmb_scope.findData(a.audiophile_scope)))
            self.cmb_dsd.setCurrentIndex(max(0, self.cmb_dsd.findData(a.audiophile_dsd)))
            self.cmb_rg.setCurrentIndex(max(0, self.cmb_rg.findData(a.audiophile_replaygain)))
            self.chk_peq.setChecked(a.peq_enabled)
            self.chk_auto.setChecked(a.peq_auto_headroom)
        finally:
            self._loading = False
        self._show_bands()
        if self.isVisible():
            self._show_caps()
        self.refresh_path()

    def _show_bands(self) -> None:
        a = self.config.audio
        bands = normalize_peq_bands(a.peq_bands)
        while len(self._rows) < len(bands):
            r = _BandRow(self)
            r.edited.connect(self._on_row_edited)
            r.removed.connect(self._on_row_removed)
            self._rows.append(r)
            self._columns = 0
        for i, r in enumerate(self._rows):
            r.setVisible(i < len(bands))
            if i < len(bands):
                r.load(i + 1, bands[i])
        self._place_rows()
        pre = effective_peq_preamp(a)
        self._loading = True
        self.spn_pre.setValue(pre)
        self._loading = False
        self.spn_pre.setEnabled(not a.peq_auto_headroom)
        self.graph.set_bands(bands, pre, a.peq_enabled)
        self.btn_add.setEnabled(len(bands) < MAX_PEQ_BANDS)
        self.btn_export.setEnabled(bool(bands))
        self.btn_clear.setEnabled(bool(bands))
        if a.peq_enabled and not a.audiophile_mode:
            note = "Waiting: turn on Audiophile Mode to hear it"
        elif bands:
            note = f"{a.peq_name or 'Custom'} · {len(bands)} band{'s' if len(bands) != 1 else ''}"
        else:
            note = "Add a band, or import your headphones' AutoEq file"
        self.lbl_peq.setText(note)

    def _place_rows(self) -> None:
        # Measure the visible area: this page's own width can't shrink below two columns once they are placed
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        need = 2 * max((r.minimumSizeHint().width() for r in self._rows), default=400) + 90
        cols = 2 if min(self.width(), area.viewport().width() if area else self.width()) >= need else 1
        if cols == self._columns:
            return
        self._columns = cols
        for i, r in enumerate(self._rows):
            self.grid.addWidget(r, i // cols, i % cols)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1 if cols == 2 else 0)

    def refresh_path(self) -> None:
        path = self.mpv_ctrl.get_sound_path() if hasattr(self.mpv_ctrl, "get_sound_path") else None
        if not isinstance(path, SoundPath):  # no player attached
            return
        color = _VERDICT_COLORS.get(path.verdict, self._accent)
        c = QColor(color)
        self.lbl_verdict.setText(path.label)
        self.lbl_verdict.setStyleSheet(
            f"background: rgba({c.red()}, {c.green()}, {c.blue()}, 44); color: {color};"
            f" border: 1px solid rgba({c.red()}, {c.green()}, {c.blue()}, 130); border-radius: 10px;"
            " padding: 3px 11px; font-size: 11px; font-weight: 700;"
        )
        self.lbl_explain.setText(path.explain if path.stages else "")
        self.path_view.set_path(path)

    def _show_caps(self, refresh: bool = False) -> None:
        caps = self.mpv_ctrl.dac_caps(refresh) if hasattr(self.mpv_ctrl, "dac_caps") else None
        if not isinstance(caps, DacCaps):
            return
        c = QColor(self._accent)
        for rate, chip in self._rate_chips.items():
            bits = caps.rates.get(rate, 0)
            chip.setText(f"{rate / 1000:g}" + (f"\n{bits}-bit" if bits else "\n-"))
            chip.setToolTip(f"{rate / 1000:g} kHz: " + (f"accepted, up to {bits}-bit" if bits else "not accepted"))
            chip.setStyleSheet(
                f"background: rgba({c.red()}, {c.green()}, {c.blue()}, 48); border: 1px solid rgba({c.red()}, {c.green()}, {c.blue()}, 120);"
                " border-radius: 7px; padding: 4px 2px; font-size: 10px; font-weight: 600; color: #FFFFFF;"
                if bits
                else "background: rgba(255,255,255,8); border: 1px solid rgba(255,255,255,18);"
                " border-radius: 7px; padding: 4px 2px; font-size: 10px; font-weight: 400; color: rgba(255,255,255,90);"
            )
        name = caps.name or "Default device"
        if not caps.checked:
            self.lbl_dac.setText(f"{name}: Windows could not be asked about its formats.")
            self.lbl_dac_note.setText("")
        elif not caps.rates:
            self.lbl_dac.setText(f"{name}: does not allow exclusive output.")
            self.lbl_dac_note.setText("Check Windows Sound settings > device properties > Advanced > allow exclusive control.")
        else:
            self.lbl_dac.setText(f"{name} accepts up to {caps.max_rate / 1000:g} kHz, {max(caps.rates.values())}-bit (kHz shown below)")
            dsd = ", ".join(caps.dsd_names)
            self.lbl_dac_note.setText(
                (f"Fast enough for {dsd} direct, if its manual says it supports DoP. Windows can't tell. " if dsd else "Not fast enough for DSD direct. ")
                + (
                    "The Windows volume slider works on this device."
                    if caps.hardware_volume
                    else "This device has no volume of its own, so RVL follows the Windows volume slider for you."
                )
            )
        self._show_dsd_note(caps)

    def _show_dsd_note(self, caps: DacCaps) -> None:
        a = self.config.audio
        text = ""
        if a.audiophile_dsd == "dop":
            if caps.checked and DOP_RATES[0][1] not in caps.dop_rates:
                text = "This device can't take DSD direct, so DSD files are converted to PCM."
            else:
                text = (
                    "If you hear hiss instead of music, your DAC has no DoP support: switch back to PCM. "
                    "DSD direct works only at 100% volume with the EQ off, so set the level on your DAC or amp first."
                )
        self.lbl_dsd.setText(text)
        self.lbl_dsd.setVisible(bool(text))

    # ---------------- widgets -> state ----------------

    def _on_mode(self, on: bool) -> None:
        if self._loading:
            return
        set_audiophile_mode(self.config, on)
        if on and hasattr(self.mpv_ctrl, "retry_audiophile_output"):
            self.mpv_ctrl.retry_audiophile_output()
        self.changed.emit()
        self.refresh()

    def _on_options(self) -> None:
        if self._loading:
            return
        a = self.config.audio
        a.audiophile_exclusive = self.chk_excl.isChecked()
        a.audiophile_scope = str(self.cmb_scope.currentData())
        a.audiophile_dsd = str(self.cmb_dsd.currentData())
        a.audiophile_replaygain = str(self.cmb_rg.currentData())
        if hasattr(self.mpv_ctrl, "retry_audiophile_output"):
            self.mpv_ctrl.retry_audiophile_output()
        self.changed.emit()
        self.refresh()

    def _on_peq_options(self) -> None:
        if self._loading:
            return
        a = self.config.audio
        was_auto = a.peq_auto_headroom
        a.peq_enabled = self.chk_peq.isChecked()
        a.peq_auto_headroom = self.chk_auto.isChecked()
        if not a.peq_auto_headroom:
            a.peq_preamp_db = self.spn_pre.value()  # starts from the automatic value when it was just switched off
        if was_auto or a.peq_auto_headroom or self.sender() is not self.spn_pre:
            self._show_bands()
        self.changed.emit()

    def _store(self, bands: list[dict[str, Any]]) -> None:
        self.config.audio.peq_bands = normalize_peq_bands(bands)
        self._show_bands()
        self.changed.emit()

    def _on_row_edited(self) -> None:
        bands = normalize_peq_bands(self.config.audio.peq_bands)
        self._store([self._rows[i].merged_into(b) for i, b in enumerate(bands)])

    def _on_row_removed(self, row: _BandRow) -> None:
        bands = normalize_peq_bands(self.config.audio.peq_bands)
        i = self._rows.index(row)
        if i < len(bands):
            del bands[i]
            self._store(bands)

    def _on_drag(self, idx: int, hz: float, db: float) -> None:
        bands = normalize_peq_bands(self.config.audio.peq_bands)
        if idx < len(bands):
            bands[idx]["freq"] = float(f"{hz:.3g}")
            if bands[idx]["type"] in PEQ_GAIN_TYPES:
                bands[idx]["gain"] = round(db, 1)
            self._store(bands)

    def _on_graph_add(self, hz: float, db: float) -> None:
        self._add_band(float(f"{hz:.3g}"), round(db, 1))

    def _add_band(self, hz: float, db: float) -> None:
        bands = normalize_peq_bands(self.config.audio.peq_bands)
        if len(bands) >= MAX_PEQ_BANDS:
            return
        bands.append({"on": True, "type": "peak", "freq": hz, "gain": db, "q": 1.0})
        if not self.config.audio.peq_enabled:
            self.config.audio.peq_enabled = True
            self._loading = True
            self.chk_peq.setChecked(True)
            self._loading = False
        self._store(bands)
        self.graph.set_selected(len(bands) - 1)

    def _clear(self) -> None:
        a = self.config.audio
        a.peq_name, a.peq_preamp_db, a.peq_auto_headroom = "", 0.0, True
        self._store([])
        self.refresh()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Parametric EQ", "", "AutoEq / Equalizer APO (*.txt);;All Files (*.*)")
        if path:
            self.import_file(path)

    def import_file(self, path: str) -> bool:
        try:
            preamp, bands, skipped = parse_parametric_eq(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            QMessageBox.warning(self, "Import Failed", f"Could not read the file: {exc}")
            return False
        if not bands:
            QMessageBox.warning(self, "Import Failed", 'No parametric filters found. In AutoEq, choose the file ending in "ParametricEQ.txt".')
            return False
        a = self.config.audio
        a.peq_enabled = True
        a.peq_name = Path(path).stem.replace("ParametricEQ", "").strip()[:60] or "Imported"
        a.peq_auto_headroom = preamp is None
        if preamp is not None:
            a.peq_preamp_db = preamp
        a.peq_bands = bands
        self.refresh()
        self.changed.emit()
        if skipped:
            QMessageBox.information(self, "Imported", f"{len(bands)} bands imported. {skipped} could not be used and were skipped.")
        return True

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Parametric EQ", "ParametricEQ.txt", "Text (*.txt)")
        if not path:
            return
        a = self.config.audio
        try:
            Path(path).write_text(export_parametric_eq(effective_peq_preamp(a), a.peq_bands), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))

    def _check_dac(self) -> None:
        if hasattr(self.mpv_ctrl, "retry_audiophile_output"):
            self.mpv_ctrl.retry_audiophile_output()
        self._show_caps(refresh=True)
        self.changed.emit()
