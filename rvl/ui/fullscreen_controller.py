"""Unified translucent floating control bar (windowed & fullscreen) + expandable status badge popup."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    Property,
    Signal,
)
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from rvl.engine.track_formatter import format_expanded_status_details
from rvl.engine.win32_shell import apply_rounded_window_region
from rvl.ui.reveal_effect import OwnedGlassCard, apply_owned_overlay_chrome, forward_key_to_owner
from rvl.ui.seek_slider import SeekSlider, format_timestamp
from rvl.ui.tokens import VideoStyleTokens, accent_css, accent_hex, resolve_video_style_tokens
from rvl.ui.transport_keys import TIP_BACK, TIP_FORWARD, TIP_NEXT, TIP_PREV, name_key, wire_back_and_forward


def _draw_crisp_icon(kind: str, size: int = 16, color: str = "#F8FAFC") -> QIcon:
    """Paint crisp vector transport/control glyph (avoids OS color-emoji boxes)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    c = QColor(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)

    if kind == "prev":
        p.drawRoundedRect(QRectF(2.5, 3.5, 2.0, 9.0), 0.7, 0.7)
        p.drawPolygon(QPolygonF([QPointF(13.0, 3.5), QPointF(5.5, 8.0), QPointF(13.0, 12.5)]))
    elif kind in ("rewind", "forward"):
        for x in (1.4, 7.8) if kind == "rewind" else (1.8, 8.2):
            tip, back = (x, x + 6.4) if kind == "rewind" else (x + 6.4, x)
            p.drawPolygon(QPolygonF([QPointF(back, 3.5), QPointF(tip, 8.0), QPointF(back, 12.5)]))
    elif kind == "next":
        p.drawPolygon(QPolygonF([QPointF(3.0, 3.5), QPointF(10.5, 8.0), QPointF(3.0, 12.5)]))
        p.drawRoundedRect(QRectF(11.5, 3.5, 2.0, 9.0), 0.7, 0.7)
    elif kind == "enter_fs":
        pen = QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # Outward corners indicating enter fullscreen
        p.drawPolyline(QPolygonF([QPointF(2.5, 6.0), QPointF(2.5, 2.5), QPointF(6.0, 2.5)]))
        p.drawPolyline(QPolygonF([QPointF(10.0, 2.5), QPointF(13.5, 2.5), QPointF(13.5, 6.0)]))
        p.drawPolyline(QPolygonF([QPointF(2.5, 10.0), QPointF(2.5, 13.5), QPointF(6.0, 13.5)]))
        p.drawPolyline(QPolygonF([QPointF(10.0, 13.5), QPointF(13.5, 13.5), QPointF(13.5, 10.0)]))
    elif kind == "exit_fs":
        pen = QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # Inward corners indicating exit fullscreen
        p.drawPolyline(QPolygonF([QPointF(6.0, 2.5), QPointF(6.0, 6.0), QPointF(2.5, 6.0)]))
        p.drawPolyline(QPolygonF([QPointF(10.0, 2.5), QPointF(10.0, 6.0), QPointF(13.5, 6.0)]))
        p.drawPolyline(QPolygonF([QPointF(6.0, 13.5), QPointF(6.0, 10.0), QPointF(2.5, 10.0)]))
        p.drawPolyline(QPolygonF([QPointF(10.0, 13.5), QPointF(10.0, 10.0), QPointF(13.5, 10.0)]))
    elif kind in ("vol", "mute"):
        p.drawPolygon(
            QPolygonF([QPointF(2.0, 6.2), QPointF(5.0, 6.2), QPointF(8.2, 3.4), QPointF(8.2, 12.6), QPointF(5.0, 9.8), QPointF(2.0, 9.8)])
        )
        pen = QPen(c, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "vol":
            p.drawArc(QRectF(8.2, 5.2, 3.6, 5.6), -55 * 16, 110 * 16)
            p.drawArc(QRectF(8.5, 3.3, 6.0, 9.4), -55 * 16, 110 * 16)
        else:
            p.setPen(QPen(QColor("#F87171"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(10.2, 5.6), QPointF(14.2, 10.4))
            p.drawLine(QPointF(14.2, 5.6), QPointF(10.2, 10.4))
    p.end()
    return QIcon(pm)


class AnimatedPlayPauseButton(QPushButton):
    """Animated Play/Pause button morphing between Play triangle and Pause bars."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._paused: bool = True
        self._morph: float = 0.0  # 0.0 = Play (paused state), 1.0 = Pause bars (playing state)
        self._anim = QPropertyAnimation(self, b"morphProgress", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setToolTip("Play / Pause (Space)")

    def _get_morph(self) -> float:
        return self._morph

    def _set_morph(self, val: float) -> None:
        self._morph = max(0.0, min(1.0, float(val)))
        self.update()

    morphProgress = Property(float, _get_morph, _set_morph)

    @property
    def is_paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool, animate: bool = True) -> None:
        paused_b = bool(paused)
        target = 0.0 if paused_b else 1.0
        changed = paused_b != self._paused
        self._paused = paused_b
        self.setToolTip("Play (Space)" if paused_b else "Pause (Space)")
        if not changed and abs(self._morph - target) < 0.01 and self._anim.state() != QPropertyAnimation.State.Running:
            return
        self._anim.stop()
        if animate and self.isVisible():
            self._anim.setStartValue(self._morph)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_morph(target)

    glyph_color: QColor | None = None  # None = white (dark glass); set per theme by the owning bar

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        self._paint_morph_glyph(p, scale_factor=1.0, glyph_color=self.glyph_color)
        p.end()

    def _paint_morph_glyph(
        self,
        p: QPainter,
        scale_factor: float = 1.0,
        glyph_color: QColor | None = None,
    ) -> None:
        base_col = glyph_color if glyph_color is not None else QColor(255, 255, 255)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)

        cx = self.width() * 0.5
        cy = self.height() * 0.5
        t = self._morph
        pulse = (1.0 + 0.16 * (1.0 - abs(2.0 * t - 1.0))) * scale_factor
        p.translate(cx, cy)
        p.scale(pulse, pulse)

        if t < 0.99:
            alpha_play = int(round((1.0 - t) * 255))
            c_play = QColor(base_col)
            c_play.setAlpha(alpha_play)
            p.setBrush(c_play)
            shift_x = -t * 1.5
            s = 1.0 - t * 0.18
            tri = QPolygonF(
                [
                    QPointF((-4.0 + shift_x) * s, -5.8 * s),
                    QPointF((6.0 + shift_x) * s, 0.0),
                    QPointF((-4.0 + shift_x) * s, 5.8 * s),
                ]
            )
            p.drawPolygon(tri)

        if t > 0.01:
            alpha_pause = int(round(t * 255))
            c_pause = QColor(base_col)
            c_pause.setAlpha(alpha_pause)
            p.setBrush(c_pause)
            bar_h = 11.2 * (0.65 + 0.35 * t)
            bar_w = 3.2
            gap = 2.6 + (1.0 - t) * 2.0
            top = -bar_h * 0.5
            p.drawRoundedRect(QRectF(-(gap * 0.5 + bar_w), top, bar_w, bar_h), 1.1, 1.1)
            p.drawRoundedRect(QRectF(gap * 0.5, top, bar_w, bar_h), 1.1, 1.1)
        p.restore()


class _LiveAudioMeterBar(QWidget):
    """Crisp real-time horizontal Peak/RMS dBFS meter bar for live audio output verification."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self._peak_norm = 0.0
        self._rms_norm = 0.0
        self._hold_norm = 0.0
        self._active = False

    @staticmethod
    def _db_to_norm(db: float | None) -> float:
        if db is None or db <= -60.0:
            return 0.0
        return max(0.0, min(1.0, (float(db) + 60.0) / 60.0))

    def set_levels(self, peak_db: float | None, rms_db: float | None, active: bool) -> None:
        self._active = bool(active)
        if not self._active:
            self._peak_norm = 0.0
            self._rms_norm = 0.0
            self._hold_norm = max(0.0, self._hold_norm - 0.12)
        else:
            p = self._db_to_norm(peak_db)
            r = self._db_to_norm(rms_db)
            self._peak_norm = p
            self._rms_norm = r
            self._hold_norm = max(p, self._hold_norm - 0.04)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 24))
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), 4.0, 4.0)
        if self._peak_norm > 0.01:
            pw = max(4.0, w * self._peak_norm)
            col = QColor("#EF4444") if self._peak_norm > 0.94 else (QColor("#F59E0B") if self._peak_norm > 0.80 else QColor("#22C55E"))
            col.setAlpha(155)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(0.0, 0.0, pw, h), 4.0, 4.0)
        if self._rms_norm > 0.01:
            rw = max(4.0, w * self._rms_norm)
            p.setBrush(QColor(accent_hex()))
            p.drawRoundedRect(QRectF(0.0, 0.0, rw, h), 4.0, 4.0)
        if self._hold_norm > 0.02:
            hx = max(1.0, min(w - 2.0, w * self._hold_norm - 1.0))
            p.setBrush(QColor(255, 255, 255, 220))
            p.drawRect(QRectF(hx, 0.0, 2.0, h))
        p.end()


class StatusBadgeDetailPopup(QWidget):
    """Translucent floating detail popup anchored above the status badge when clicked/expanded."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._always_on_top: bool = False
        self._owner_window: QWidget | None = parent
        self._video_tokens: VideoStyleTokens = resolve_video_style_tokens("windows")
        self._dwm_key: tuple[bool, str, bool, bool] | None = None
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.card = OwnedGlassCard(material="menu", parent=self)
        self.card.setObjectName("StatusBadgePopupCard")
        self.apply_video_tokens(self._video_tokens)

        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(10, 10, 10, 10)
        cl.setSpacing(8)

        # Separated VIDEO card
        video_grp = QFrame(self.card)
        video_grp.setObjectName("PopupGroup")
        vl = QVBoxLayout(video_grp)
        vl.setContentsMargins(10, 8, 10, 8)
        vl.setSpacing(3)
        sec_v = QLabel("VIDEO")
        sec_v.setObjectName("PopupSection")
        self.lbl_video = QLabel("No media loaded")
        self.lbl_video.setObjectName("PopupPrimary")
        self.lbl_video.setWordWrap(True)
        self.lbl_video_metrics = QLabel("Output Bitrate: —")
        self.lbl_video_metrics.setObjectName("PopupSecondary")
        self.lbl_video_metrics.setWordWrap(True)
        vl.addWidget(sec_v)
        vl.addWidget(self.lbl_video)
        vl.addWidget(self.lbl_video_metrics)

        # Separated AUDIO card (Selected Track + divider + Live Output Device)
        audio_grp = QFrame(self.card)
        audio_grp.setObjectName("PopupGroup")
        al = QVBoxLayout(audio_grp)
        al.setContentsMargins(10, 8, 10, 8)
        al.setSpacing(3)
        sec_t = QLabel("SELECTED AUDIO TRACK")
        sec_t.setObjectName("PopupSection")
        self.lbl_track = QLabel("No media loaded")
        self.lbl_track.setObjectName("PopupPrimary")
        self.lbl_track.setWordWrap(True)
        self.lbl_track_metrics = QLabel("Bitrate: —  •  Sample Rate: —")
        self.lbl_track_metrics.setObjectName("PopupSecondary")
        self.lbl_track_metrics.setWordWrap(True)

        div = QFrame(audio_grp)
        div.setObjectName("PopupDivider")
        div.setFixedHeight(1)

        sec_d = QLabel("AUDIO OUTPUT (LIVE)")
        sec_d.setObjectName("PopupSection")
        self.lbl_device = QLabel("Default")
        self.lbl_device.setObjectName("PopupPrimary")
        self.lbl_device.setWordWrap(True)
        self.lbl_device_metrics = QLabel("Live Out: 0 kbps (Idle)")
        self.lbl_device_metrics.setObjectName("PopupSecondary")
        self.lbl_device_metrics.setWordWrap(True)
        self.live_meter = _LiveAudioMeterBar(audio_grp)

        al.addWidget(sec_t)
        al.addWidget(self.lbl_track)
        al.addWidget(self.lbl_track_metrics)
        al.addSpacing(3)
        al.addWidget(div)
        al.addSpacing(3)
        al.addWidget(sec_d)
        al.addWidget(self.lbl_device)
        al.addWidget(self.live_meter)
        al.addWidget(self.lbl_device_metrics)

        cl.addWidget(video_grp)
        cl.addWidget(audio_grp)

        root.addWidget(self.card)
        self.setMinimumWidth(360)
        self.setMaximumWidth(460)
        self.update_from_snapshot({})

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._video_tokens = tokens
        self.card.set_video_tokens(tokens)
        self.card.setStyleSheet(
            f"""
            QFrame#PopupGroup {{
                background-color: rgba(255, 255, 255, 10);
                border: 1px solid rgba(255, 255, 255, 22);
                border-radius: 9px;
            }}
            QFrame#PopupDivider {{
                background-color: rgba(255, 255, 255, 24);
                border: none;
            }}
            QLabel {{
                background: transparent;
                border: none;
                color: {tokens.text_secondary};
                font-size: 11px;
            }}
            QLabel#PopupSection {{
                font-size: 9.5px;
                font-weight: 700;
                letter-spacing: 0.6px;
                color: {tokens.accent_text};
                padding-top: 1px;
            }}
            QLabel#PopupPrimary {{
                color: {tokens.text_primary};
                font-weight: 600;
                font-size: 11.5px;
            }}
            QLabel#PopupSecondary {{
                color: {tokens.text_muted};
                font-family: "Consolas", "Cascadia Mono", "Segoe UI", monospace;
                font-size: 10.5px;
            }}
            """
        )
        if self.isVisible():
            self._sync_dwm_chrome()

    def _sync_dwm_chrome(self) -> None:
        key = (
            not self._video_tokens.is_light,
            self._video_tokens.dwm_bar_mode,
            self._video_tokens.effective_transparency,
            self._always_on_top,
        )
        if key == self._dwm_key:
            return
        self._dwm_key = key
        apply_owned_overlay_chrome(
            self,
            self._owner_window,
            tokens=self._video_tokens,
            mode=self._video_tokens.dwm_bar_mode,
            corner="none" if self._video_tokens.dwm_bar_mode in ("clear", "none") else "round",
            allow_topmost=self._always_on_top,
        )
        rad = float(self._video_tokens.menu_radius) if (self._video_tokens.menu_radius > 9 or self._video_tokens.dwm_bar_mode == "clear") else 0.0
        apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, self.devicePixelRatioF())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_dwm_chrome()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not forward_key_to_owner(self._owner_window, event):
            super().keyPressEvent(event)

    def set_always_on_top(self, ontop: bool) -> None:
        want = bool(ontop)
        if want == self._always_on_top:
            return
        self._always_on_top = want
        self._dwm_key = None  # setWindowFlag recreates native HWND; force DWM re-apply
        was_vis = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, want)
        if was_vis:
            self.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            rad = float(self._video_tokens.menu_radius) if (self._video_tokens.menu_radius > 9 or self._video_tokens.dwm_bar_mode == "clear") else 0.0
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, self.devicePixelRatioF())

    def update_from_snapshot(self, snapshot: dict[str, Any]) -> None:
        snap = snapshot or {}
        details = format_expanded_status_details(snap)
        self.lbl_video.setText(details["video_line"])
        self.lbl_video_metrics.setText(details.get("video_metrics_line", "Output Bitrate: —"))
        self.lbl_track.setText(details["track_line"])
        self.lbl_track_metrics.setText(details["track_metrics_line"])
        self.lbl_device.setText(details["device_line"])
        self.lbl_device_metrics.setText(details["device_metrics_line"])
        pk = snap.get("peak_db")
        rms = snap.get("rms_db")
        active = bool(snap.get("output_active", False)) and (pk is not None or rms is not None)
        self.live_meter.set_levels(pk if isinstance(pk, (int, float)) else None, rms if isinstance(rms, (int, float)) else None, active)
        lay = self.layout()
        if lay is not None:
            lay.invalidate()
            lay.activate()
        pw = max(380, min(450, self.width() or 420))
        ph = self._calc_height_for_width(pw)
        self.resize(pw, ph)

    def _calc_height_for_width(self, width: int) -> int:
        lay = self.layout()
        if lay is None:
            return max(160, self.sizeHint().height())
        if lay.hasHeightForWidth():
            return max(140, lay.totalHeightForWidth(width) + 4)
        return max(140, max(self.sizeHint().height(), lay.minimumSize().height()) + 4)

    def show_above_widget(
        self,
        anchor_widget: QWidget,
        bounds: QRect | None = None,
        *,
        clearance_top_y: int | None = None,
        gap: int = 18,
    ) -> None:
        if bounds is None or bounds.isEmpty():
            scr = anchor_widget.screen() or QApplication.primaryScreen()
            bounds = scr.availableGeometry() if scr else QRect(0, 0, 1920, 1080)

        pw = max(380, min(450, bounds.width() - 16))
        lay = self.layout()
        if lay is not None:
            lay.invalidate()
            lay.activate()
        ph = self._calc_height_for_width(pw)
        tl = anchor_widget.mapToGlobal(QPoint(0, 0))
        cx = tl.x() + anchor_widget.width() // 2
        x = cx - pw // 2
        base_top = min(tl.y(), int(clearance_top_y)) if clearance_top_y is not None else tl.y()
        y = base_top - ph - max(12, int(gap))

        x = max(bounds.x() + 8, min(x, bounds.right() - pw - 8))
        if y < bounds.y() + 8:
            y = tl.y() + anchor_widget.height() + max(12, int(gap))
        self.setGeometry(x, y, pw, ph)
        if not self.isVisible():
            self._fade_anim.stop()
            if self._video_tokens.effective_motion:
                self.setWindowOpacity(0.0)
                self.show()
                self._fade_anim.setDuration(140)
                self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._fade_anim.setStartValue(0.0)
                self._fade_anim.setEndValue(1.0)
                self._fade_anim.start()
            else:
                self.setWindowOpacity(1.0)
                self.show()
        self.raise_()


class FloatingControlBar(QWidget):
    """Unified translucent floating mini control bar used for both windowed and fullscreen playback."""

    play_pause_clicked = Signal()
    prev_clicked = Signal()
    next_clicked = Signal()
    chapter_clicked = Signal(int)  # -1 back, 1 forward
    wind_started = Signal(int)
    wind_ended = Signal()
    seek_requested = Signal(float)
    volume_changed = Signal(int)
    mute_clicked = Signal()
    effects_clicked = Signal()
    fullscreen_clicked = Signal()
    exit_fullscreen_clicked = Signal()
    status_badge_clicked = Signal()
    user_interacted = Signal()
    mouse_left = Signal()
    interaction_finished = Signal()

    def __init__(self, parent: QWidget | None = None, *, fullscreen_mode: bool = True) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        super().__init__(parent, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._owner_window: QWidget | None = parent
        self._video_tokens: VideoStyleTokens = resolve_video_style_tokens("windows")
        self._fullscreen_mode: bool = bool(fullscreen_mode)
        self._always_on_top: bool = False
        self._target_width: int = 760
        self._is_hovering: bool = False
        self._is_dragging_slider: bool = False
        self._popup_open: bool = False
        self._fading_out: bool = False
        self._prewarmed: bool = False
        self._dwm_applied_key: tuple[bool, str, bool, bool] | None = None
        self._last_tooltip: str | None = None
        self._last_dur: float | None = None
        self._last_elapsed_txt: str | None = None
        self._last_rem_txt: str | None = None
        self._last_total_txt: str | None = None
        self._last_paused: bool | None = None
        self._last_muted: bool | None = None
        self._last_vol_int: int | None = None
        self._last_badge_txt: str = "No Media | SDR | - | -"
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.finished.connect(self._on_fade_finished)

        self._icon_prev = _draw_crisp_icon("prev")
        self._icon_back = _draw_crisp_icon("rewind")
        self._icon_forward = _draw_crisp_icon("forward")
        self._icon_next = _draw_crisp_icon("next")
        self._icon_fs_enter = _draw_crisp_icon("enter_fs")
        self._icon_fs_exit = _draw_crisp_icon("exit_fs")
        self._icon_vol = _draw_crisp_icon("vol")
        self._icon_mute = _draw_crisp_icon("mute")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        card = OwnedGlassCard(material="bar", parent=self)
        self._card = card
        card_layout = QVBoxLayout(card)
        self._card_layout = card_layout
        card_layout.setContentsMargins(10, 4, 10, 5)
        card_layout.setSpacing(2)

        # Row 1: Elapsed | SeekSlider | -Remaining
        seek_row = QHBoxLayout()
        seek_row.setSpacing(6)
        self.lbl_elapsed = QLabel("00:00")
        self.lbl_elapsed.setMinimumWidth(42)
        self.seek_slider = SeekSlider()
        self.seek_slider.setMinimumWidth(0)
        self.seek_slider.setFixedHeight(16)
        self.seek_slider.seek_requested.connect(self.seek_requested.emit)
        self.lbl_remaining = QLabel("00:00")
        self.lbl_remaining.setMinimumWidth(48)
        self.lbl_remaining.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seek_row.addWidget(self.lbl_elapsed)
        seek_row.addWidget(self.seek_slider, 1)
        seek_row.addWidget(self.lbl_remaining)
        card_layout.addLayout(seek_row)

        # Row 2: Transport + Fullscreen + EQ + Status Badge + Volume + Total Time
        btn_row = QHBoxLayout()
        self._btn_row = btn_row
        btn_row.setSpacing(4)

        self.btn_play = AnimatedPlayPauseButton()
        self.btn_play.setFixedSize(32, 24)
        self.btn_prev = QPushButton()
        self.btn_prev.setIcon(self._icon_prev)
        name_key(self.btn_prev, TIP_PREV)
        self.btn_back = QPushButton()
        self.btn_back.setIcon(self._icon_back)
        name_key(self.btn_back, TIP_BACK)
        self.btn_forward = QPushButton()
        self.btn_forward.setIcon(self._icon_forward)
        name_key(self.btn_forward, TIP_FORWARD)
        self.btn_next = QPushButton()
        self.btn_next.setIcon(self._icon_next)
        name_key(self.btn_next, TIP_NEXT)
        self.btn_fullscreen = QPushButton()
        self.btn_exit = self.btn_fullscreen
        if self._fullscreen_mode:
            self.btn_fullscreen.setIcon(self._icon_fs_exit)
            self.btn_fullscreen.setToolTip("Exit Fullscreen (F / Esc)")
        else:
            self.btn_fullscreen.setIcon(self._icon_fs_enter)
            self.btn_fullscreen.setToolTip("Fullscreen (F)")
        self.btn_effects = QPushButton("EQ")
        self.btn_effects.setToolTip("Equalizer & Audio/Video Effects (Ctrl+E)")

        for b in (self.btn_prev, self.btn_back, self.btn_forward, self.btn_next, self.btn_fullscreen, self.btn_effects):
            b.setFixedHeight(24)
            if b is not self.btn_effects:
                b.setFixedWidth(26)

        self.status_badge = QPushButton(self._last_badge_txt)
        self.status_badge.setObjectName("StatusBadge")
        self.status_badge.setMinimumWidth(0)
        self.status_badge.setFixedHeight(22)
        self.status_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.status_badge.setToolTip("Click to inspect full video, audio track, and output device details")

        self.btn_mute = QPushButton()
        self.btn_mute.setIcon(self._icon_vol)
        self.btn_mute.setFixedSize(26, 24)
        self.btn_mute.setToolTip("Mute (M)")
        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 200)
        self.vol_slider.setValue(100)
        self.vol_slider.setFixedWidth(88)
        self.vol_lbl = QLabel("100%")
        self.vol_lbl.setMinimumWidth(34)
        self.lbl_vol = self.vol_lbl
        self.time_total_lbl = QLabel("00:00/00:00")
        self.time_total_lbl.setStyleSheet("color: #CBD5E1; font-size: 10px; padding-left: 4px;")

        btn_row.addWidget(self.btn_play)
        btn_row.addWidget(self.btn_prev)
        btn_row.addWidget(self.btn_back)
        btn_row.addWidget(self.btn_forward)
        btn_row.addWidget(self.btn_next)
        btn_row.addSpacing(4)
        btn_row.addWidget(self.btn_fullscreen)
        btn_row.addWidget(self.btn_effects)
        btn_row.addStretch(1)
        btn_row.addWidget(self.status_badge)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_mute)
        btn_row.addWidget(self.vol_slider)
        btn_row.addWidget(self.vol_lbl)
        btn_row.addWidget(self.time_total_lbl)
        card_layout.addLayout(btn_row)

        root.addWidget(card)
        self.setMinimumWidth(0)
        self.setFixedHeight(62)
        self.apply_video_tokens(self._video_tokens, owner=self._owner_window)

        self.btn_play.clicked.connect(self._on_play_btn_clicked)
        self.hold_keys = wire_back_and_forward(self, self.btn_back, self.btn_forward, self.chapter_clicked)
        self.btn_prev.clicked.connect(self.prev_clicked.emit)
        self.btn_next.clicked.connect(self.next_clicked.emit)
        self.btn_fullscreen.clicked.connect(self._on_fullscreen_btn_clicked)
        self.btn_effects.clicked.connect(self.effects_clicked.emit)
        self.status_badge.clicked.connect(self._on_status_badge_clicked)
        self.btn_mute.clicked.connect(self.mute_clicked.emit)
        self.vol_slider.valueChanged.connect(self._on_vol_changed)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        self.vol_slider.sliderPressed.connect(self._on_slider_pressed)
        self.vol_slider.sliderReleased.connect(self._on_slider_released)

    def apply_video_tokens(
        self,
        tokens: VideoStyleTokens,
        *,
        owner: QWidget | None = None,
        allow_topmost: bool | None = None,
    ) -> None:
        """Apply Windows Acrylic (Part A) material tokens without moving/resizing any control."""
        self._video_tokens = tokens
        if owner is not None:
            self._owner_window = owner
        self._card.set_video_tokens(tokens)
        self.seek_slider.apply_video_tokens(tokens)
        self._apply_icon_ink(tokens)
        btn_rad = 6 if tokens.app_style == "windows" else 11
        ink_hover_border = "rgba(15, 17, 21, 60)" if tokens.is_light else "rgba(255, 255, 255, 72)"
        handle_border = "rgba(15, 17, 21, 70)" if tokens.is_light else "rgba(255, 255, 255, 210)"
        self._card.setStyleSheet(
            f"""
            QPushButton {{
                background-color: {tokens.btn_bg};
                border: 1px solid {tokens.btn_border};
                border-radius: {btn_rad}px;
                color: {tokens.text_primary};
                font-size: 11px;
                font-weight: 600;
                padding: 2px 6px;
                min-height: 22px;
            }}
            QPushButton:hover {{
                background-color: {tokens.btn_hover_bg};
                border-color: {ink_hover_border};
            }}
            QPushButton:pressed {{
                background-color: {tokens.btn_press_bg};
            }}
            QPushButton#StatusBadge {{
                background-color: {tokens.chip_bg};
                border: 1px solid {tokens.chip_border};
                border-radius: {btn_rad}px;
                color: {tokens.text_primary};
                font-size: 10px;
                font-weight: 600;
                padding: 2px 9px;
                min-height: 20px;
            }}
            QPushButton#StatusBadge:hover {{
                background-color: {accent_css(42)};
                border-color: {accent_css(140)};
                color: {tokens.text_primary};
            }}
            QSlider::groove:horizontal {{
                background: {tokens.slider_track};
                height: 4px;
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {tokens.slider_fill};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: #FFFFFF;
                border: 1px solid {handle_border};
                width: 12px;
                height: 12px;
                margin: -4px 0;
                border-radius: 6px;
            }}
            QLabel {{
                background: transparent;
                border: none;
                font-size: 11px;
                color: {tokens.text_secondary};
            }}
            """
        )
        self.time_total_lbl.setStyleSheet(f"color: {tokens.text_muted}; font-size: 10px; padding-left: 4px;")
        if self.isVisible():
            self._sync_dwm_chrome(allow_topmost=self._always_on_top if allow_topmost is None else bool(allow_topmost))

    def _apply_icon_ink(self, tokens: VideoStyleTokens) -> None:
        """Re-render the transport glyphs in the theme's ink (dark on light glass, white on dark)."""
        col = "#1A1D23" if tokens.is_light else "#F8FAFC"
        if getattr(self, "_icon_ink", None) == col:
            return
        self._icon_ink = col
        self._icon_prev = _draw_crisp_icon("prev", color=col)
        self._icon_back = _draw_crisp_icon("rewind", color=col)
        self._icon_forward = _draw_crisp_icon("forward", color=col)
        self._icon_next = _draw_crisp_icon("next", color=col)
        self._icon_fs_enter = _draw_crisp_icon("enter_fs", color=col)
        self._icon_fs_exit = _draw_crisp_icon("exit_fs", color=col)
        self._icon_vol = _draw_crisp_icon("vol", color=col)
        self._icon_mute = _draw_crisp_icon("mute", color=col)
        self.btn_prev.setIcon(self._icon_prev)
        self.btn_back.setIcon(self._icon_back)
        self.btn_forward.setIcon(self._icon_forward)
        self.btn_next.setIcon(self._icon_next)
        self.btn_fullscreen.setIcon(self._icon_fs_exit if self._fullscreen_mode else self._icon_fs_enter)
        self.btn_mute.setIcon(self._icon_mute if self._last_muted else self._icon_vol)
        self.btn_play.glyph_color = QColor(col)
        self.btn_play.update()

    def _sync_dwm_chrome(self, *, allow_topmost: bool = False) -> None:
        key = (
            not self._video_tokens.is_light,
            self._video_tokens.dwm_bar_mode,
            self._video_tokens.effective_transparency,
            bool(allow_topmost),
        )
        if key == self._dwm_applied_key:
            return
        self._dwm_applied_key = key
        apply_owned_overlay_chrome(
            self,
            self._owner_window,
            tokens=self._video_tokens,
            mode=self._video_tokens.dwm_bar_mode,
            corner="none" if self._video_tokens.dwm_bar_mode in ("clear", "none") else "round",
            allow_topmost=allow_topmost,
        )
        rad = float(self._video_tokens.bar_radius) if (self._video_tokens.bar_radius > 9 or self._video_tokens.dwm_bar_mode == "clear") else 0.0
        apply_rounded_window_region(int(self.winId()), self.width(), self.height(), rad, self.devicePixelRatioF())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_dwm_chrome(allow_topmost=self._always_on_top)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not forward_key_to_owner(self._owner_window, event):
            super().keyPressEvent(event)

    def _on_play_btn_clicked(self) -> None:
        self.user_interacted.emit()
        self.play_pause_clicked.emit()

    def _on_fullscreen_btn_clicked(self) -> None:
        self.user_interacted.emit()
        if self._fullscreen_mode:
            self.exit_fullscreen_clicked.emit()
        else:
            self.fullscreen_clicked.emit()

    def _on_status_badge_clicked(self) -> None:
        self.user_interacted.emit()
        self.status_badge_clicked.emit()

    def set_always_on_top(self, ontop: bool) -> None:
        want = bool(ontop)
        if want == self._always_on_top:
            return
        self._always_on_top = want
        self._dwm_applied_key = None  # setWindowFlag recreates native HWND; force DWM re-apply
        was_vis = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, want)
        if was_vis:
            self.show()

    def set_popup_open(self, is_open: bool) -> None:
        self._popup_open = bool(is_open)

    def _update_status_badge_display(self, target_width: int | None = None) -> None:
        w = int(target_width if target_width is not None else (self._target_width or self.width() or 760))
        eff_w = max(28, self.btn_effects.sizeHint().width())
        vol_w = 48 if w < 500 else 88
        vol_lbl_w = max(34, self.vol_lbl.sizeHint().width()) if w >= 410 else 0
        total_lbl_w = max(64, self.time_total_lbl.sizeHint().width()) if w >= 640 else 0
        fixed_other_w = 32 + 26 + 26 + 26 + 26 + eff_w + 26 + vol_w + vol_lbl_w + total_lbl_w
        visible_items = 8 + (1 if w >= 410 else 0) + (1 if w >= 640 else 0)
        # Account for card margins (20), card border (2), addSpacing(4), btn_row spacing (4 * items), and slack
        overhead = 22 + 4 + 4 * (visible_items + 1) + 10
        avail = max(32, w - fixed_other_w - overhead)

        fm = self.status_badge.fontMetrics()
        text_budget = max(16, avail - 20)
        full = self._last_badge_txt
        disp = full if fm.horizontalAdvance(full) <= text_budget else fm.elidedText(
            full, Qt.TextElideMode.ElideRight, text_budget
        )
        self.status_badge.setMaximumWidth(avail)
        if self.status_badge.text() != disp:
            self.status_badge.setText(disp)
        if disp == full:
            self.status_badge.setToolTip("Click to inspect full video, audio track, and output device details")
        else:
            self.status_badge.setToolTip(f"{full}\n\nClick to inspect full video, audio track, and output device details")

    def set_status_badge_text(self, text: str) -> None:
        clean = str(text or "No Media | SDR | - | -")
        self._last_badge_txt = clean
        self._update_status_badge_display(self._target_width)

    def prewarm(self) -> None:
        """Pre-polish QSS and resolve initial layout so first reveal is fast."""
        if self._prewarmed:
            return
        self._prewarmed = True
        self.ensurePolished()
        for child in self.findChildren(QWidget):
            child.ensurePolished()
        if self.layout() is not None:
            self.layout().activate()

    def _on_slider_pressed(self) -> None:
        self._is_dragging_slider = True
        self.user_interacted.emit()

    def _on_slider_released(self) -> None:
        self._is_dragging_slider = False
        self.interaction_finished.emit()

    def is_pointer_busy(self) -> bool:
        return bool(self.underMouse() or self._is_hovering or self._is_dragging_slider or self._popup_open)

    def _on_fade_finished(self) -> None:
        if self._fading_out:
            self._fading_out = False
            self.hide()

    def fade_in(self, duration_ms: int = 150) -> None:
        if self.isVisible() and not self._fading_out and self.windowOpacity() >= 0.98:
            return
        self._fading_out = False
        self._fade_anim.stop()
        if not self._video_tokens.effective_motion:
            self.setWindowOpacity(1.0)
            if not self.isVisible():
                self.show()
            return
        start_op = 0.0 if not self.isVisible() else float(self.windowOpacity())
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
        self._fade_anim.setDuration(max(1, int(duration_ms)))
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.setStartValue(start_op)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.start()

    def fade_out(self, duration_ms: int = 150) -> None:
        if not self.isVisible() or self._fading_out:
            return
        if not self._video_tokens.effective_motion:
            self._fading_out = False
            self._fade_anim.stop()
            self.hide()
            return
        self._fading_out = True
        self._fade_anim.stop()
        self._fade_anim.setDuration(max(1, int(duration_ms)))
        self._fade_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fade_anim.setStartValue(float(self.windowOpacity()))
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def hide_immediately(self) -> None:
        self._fading_out = False
        self._is_hovering = False
        self._is_dragging_slider = False
        self._fade_anim.stop()
        if self.windowOpacity() != 1.0:
            self.setWindowOpacity(1.0)
        if self.isVisible():
            self.hide()

    def _on_vol_changed(self, val: int) -> None:
        self._last_vol_int = int(val)
        self.vol_lbl.setText(f"{val}%")
        self.volume_changed.emit(val)

    def set_paused_state(self, paused: bool) -> None:
        paused_b = bool(paused)
        self._last_paused = paused_b
        self.btn_play.set_paused(paused_b, animate=True)

    def sync_state(
        self,
        title: str,
        pos: float,
        dur: float,
        paused: bool,
        volume: float,
        muted: bool,
        repeat_mode: str = "off",
        shuffle: bool = False,
    ) -> None:
        tip = title or "RVL"
        if tip != self._last_tooltip:
            self._last_tooltip = tip
            self.setToolTip(tip)

        dur_f = max(0.0, float(dur))
        if dur_f != self._last_dur:
            self._last_dur = dur_f
            self.seek_slider.set_duration(dur_f)

        self.seek_slider.set_position(pos)

        rem = max(0.0, dur_f - pos)
        elapsed_txt = format_timestamp(pos)
        if elapsed_txt != self._last_elapsed_txt:
            self._last_elapsed_txt = elapsed_txt
            self.lbl_elapsed.setText(elapsed_txt)

        rem_txt = f"-{format_timestamp(rem)}" if dur_f > 0 else "00:00"
        if rem_txt != self._last_rem_txt:
            self._last_rem_txt = rem_txt
            self.lbl_remaining.setText(rem_txt)

        total_txt = f"-{format_timestamp(rem)}/{format_timestamp(dur_f)}" if dur_f > 0 else "00:00/00:00"
        if total_txt != self._last_total_txt:
            self._last_total_txt = total_txt
            self.time_total_lbl.setText(total_txt)

        paused_b = bool(paused)
        if paused_b != self._last_paused:
            self._last_paused = paused_b
            self.btn_play.set_paused(paused_b, animate=self.isVisible())

        muted_b = bool(muted)
        if muted_b != self._last_muted:
            self._last_muted = muted_b
            self.btn_mute.setIcon(self._icon_mute if muted_b else self._icon_vol)

        vol_i = int(round(volume))
        if vol_i != self._last_vol_int:
            self._last_vol_int = vol_i
            self.vol_slider.blockSignals(True)
            self.vol_slider.setValue(vol_i)
            self.vol_slider.blockSignals(False)
            self.vol_lbl.setText(f"{vol_i}%")

    def _apply_responsive_compaction(self, width: int) -> None:
        self._target_width = int(width)
        self.time_total_lbl.setVisible(width >= 640)
        target_vol_w = 48 if width < 500 else 88
        if self.vol_slider.width() != target_vol_w:
            self.vol_slider.setFixedWidth(target_vol_w)
        self.vol_lbl.setVisible(width >= 410)
        self._update_status_badge_display(width)
        self._btn_row.invalidate()
        self._card_layout.invalidate()
        self._btn_row.activate()
        self._card_layout.activate()
        self._card.updateGeometry()
        if self.layout() is not None:
            self.layout().invalidate()
            self.layout().activate()
        self.updateGeometry()

    def position_over_area(
        self,
        area_geom: QRect,
        *,
        bottom_margin: int = 14,
        max_width: int = 760,
        horizontal_pad: int = 16,
    ) -> None:
        if area_geom.width() <= 0 or area_geom.height() <= 0:
            return
        w = min(max_width, max(200, area_geom.width() - horizontal_pad))
        if area_geom.width() < 200:
            w = max(160, area_geom.width() - 8)
        h = 62
        x = area_geom.x() + (area_geom.width() - w) // 2
        y = area_geom.y() + area_geom.height() - h - bottom_margin
        self._apply_responsive_compaction(w)
        self.setFixedWidth(w)
        target = QRect(x, y, w, h)
        if self.geometry() != target:
            self.setGeometry(target)

    def position_over_screen(self, screen_geom: QRect) -> None:
        self.position_over_area(
            screen_geom,
            bottom_margin=18,
            max_width=760,
            horizontal_pad=160,
        )

    def enterEvent(self, event) -> None:
        self._is_hovering = True
        self.user_interacted.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._is_hovering = False
        self.mouse_left.emit()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self._card.set_cursor_local(event.position())
        self.user_interacted.emit()
        super().mouseMoveEvent(event)


class FullscreenController(FloatingControlBar):
    """Fullscreen translucent floating controller sharing the unified FloatingControlBar layout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, fullscreen_mode=True)
