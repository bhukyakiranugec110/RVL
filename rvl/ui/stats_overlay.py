"""Translucent floating full-telemetry Stats for Nerds overlay (2-column adaptive frosted HUD)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.tokens import os_prefers_transparency


def _fmt_bitrate(bps: float | int, fallback: str = "-") -> str:
    val = float(bps or 0.0)
    if val <= 0.0:
        return fallback
    if val >= 1_000_000.0:
        return f"{val / 1_000_000.0:.2f} Mbps"
    return f"{max(1, int(round(val / 1000.0)))} kbps"


def _fmt_bytes(num_bytes: float | int) -> str:
    b = float(num_bytes or 0.0)
    if b <= 0.0:
        return "-"
    if b >= 1024.0 ** 3:
        return f"{b / (1024.0 ** 3):.2f} GiB"
    if b >= 1024.0 ** 2:
        return f"{b / (1024.0 ** 2):.1f} MiB"
    if b >= 1024.0:
        return f"{b / 1024.0:.1f} KiB"
    return f"{int(b)} B"


def _fmt_time(seconds: float) -> str:
    sec = max(0, int(seconds or 0.0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _fmt_uptime(seconds: float) -> str:
    sec = max(0, int(seconds or 0.0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def _short_text(text: Any, limit: int) -> str:
    s = str(text if text is not None else "-")
    if not s:
        return "-"
    if len(s) > limit:
        return s[: max(1, limit - 3)] + "..."
    return s


def _pill_style(bg_rgba: str, border_rgba: str, text_hex: str = "#FFFFFF") -> str:
    return (
        'font-family: "Inter", "Segoe UI Variable", "Segoe UI", sans-serif;'
        "font-size: 9.5px; font-weight: 700;"
        f"color: {text_hex}; background-color: {bg_rgba};"
        f"border: 1px solid {border_rgba}; border-radius: 8px; padding: 1px 7px;"
    )


class _ColumnBuilder:
    """Compact key/value monospace table builder for one column of Stats for Nerds."""

    def __init__(self, fields: dict[str, QLabel], key_labels: list[QLabel]) -> None:
        self.widget = QWidget()
        self.widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.grid = QGridLayout(self.widget)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(9)
        self.grid.setVerticalSpacing(1)
        self.grid.setColumnStretch(1, 1)
        self._row = 0
        self._fields = fields
        self._key_labels = key_labels
        self._section_count = 0

    def section(self, title: str) -> None:
        lbl = QLabel(title)
        lbl.setObjectName("StatsSection")
        if self._section_count > 0:
            lbl.setStyleSheet("padding-top: 5px;")
        self.grid.addWidget(lbl, self._row, 0, 1, 2)
        self._row += 1
        self._section_count += 1

    def row(self, key: str, label_text: str) -> None:
        k_lbl = QLabel(label_text)
        k_lbl.setObjectName("StatsKey")
        k_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        v_lbl = QLabel("-")
        v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        v_lbl.setWordWrap(True)
        v_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.grid.addWidget(k_lbl, self._row, 0, Qt.AlignmentFlag.AlignTop)
        self.grid.addWidget(v_lbl, self._row, 1, Qt.AlignmentFlag.AlignTop)
        self._fields[key] = v_lbl
        self._key_labels.append(k_lbl)
        self._row += 1


class StatsOverlayWidget(QWidget):
    """Owned frameless translucent HUD exposing every live RVL, libmpv, HDR, display, DSP, cache, and system metric."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._last_snapshot: dict[str, Any] = {}
        self._last_area: QRect | None = None
        self._always_on_top: bool = False
        self._two_col: bool = True

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame()
        self.card.setObjectName("StatsOverlayCard")
        self.card.setStyleSheet(
            """
            QFrame#StatsOverlayCard {
                background-color: rgba(10, 12, 18, 188);
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 14px;
                color: #FFFFFF;
            }
            QLabel {
                background: transparent;
                border: none;
                color: rgba(242, 246, 252, 238);
                font-family: "Consolas", "Cascadia Mono", "Segoe UI", monospace;
                font-size: 9.8px;
            }
            QLabel#StatsHeader {
                font-family: "Inter", "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 11.5px;
                font-weight: 700;
                color: #7DD3FC;
            }
            QLabel#StatsKey {
                color: rgba(190, 204, 224, 205);
                font-weight: 600;
            }
            QLabel#StatsSection {
                font-family: "Inter", "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 9.5px;
                font-weight: 700;
                color: #93C5FD;
                letter-spacing: 0.4px;
                padding-top: 1px;
                padding-bottom: 1px;
            }
            QFrame#StatsDivider {
                background-color: rgba(255, 255, 255, 28);
                border: none;
                max-width: 1px;
                min-width: 1px;
            }
            """
        )

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(12, 8, 12, 9)
        card_layout.setSpacing(5)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(6)
        self.lbl_title = QLabel("Stats for Nerds — Full Telemetry")
        self.lbl_title.setObjectName("StatsHeader")
        self.lbl_state_pill = QLabel("Idle")
        self.lbl_hdr_pill = QLabel("SDR")
        self.lbl_out_pill = QLabel("Speakers")
        self.lbl_clip_pill = QLabel("IDLE")
        self.lbl_ver_pill = QLabel("RVL")
        hdr_row.addWidget(self.lbl_title)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.lbl_state_pill)
        hdr_row.addWidget(self.lbl_hdr_pill)
        hdr_row.addWidget(self.lbl_out_pill)
        hdr_row.addWidget(self.lbl_clip_pill)
        hdr_row.addWidget(self.lbl_ver_pill)
        card_layout.addLayout(hdr_row)

        self._fields: dict[str, QLabel] = {}
        self._left_keys: list[QLabel] = []
        self._right_keys: list[QLabel] = []

        # Left column: Media, Video, Sync, Display Profiler, HDR/Colorimetry, Renderer/Shaders
        left_b = _ColumnBuilder(self._fields, self._left_keys)
        left_b.section("MEDIA & CONTAINER")
        left_b.row("file", "File / Title:")
        left_b.row("container", "Container:")
        left_b.row("position", "Time / Prog:")
        left_b.row("playback_state", "State / Loop:")
        left_b.row("chapters", "Chap / Tracks:")

        left_b.section("VIDEO STREAM & DECODER")
        left_b.row("resolution", "Resolution:")
        left_b.row("geometry", "Crop / Geom:")
        left_b.row("video_codec", "Codec / HW:")
        left_b.row("video_rate", "Rate / Frames:")

        left_b.section("TIMING, DROPS & SYNC")
        left_b.row("drops", "Drops / Miss:")
        left_b.row("avsync", "A/V Sync:")
        left_b.row("pts", "PTS / VSync:")

        left_b.section("DISPLAY PROFILER & HARDWARE")
        left_b.row("disp_panel", "Panel / ID:")
        left_b.row("disp_spec", "Native Spec:")
        left_b.row("disp_gamut", "Gamut CIE:")
        left_b.row("disp_win", "Win11 Color:")
        left_b.row("disp_tune", "Tune / Motion:")

        left_b.section("HDR, COLORIMETRY & PICTURE")
        left_b.row("hdr_state", "HDR / Profile:")
        left_b.row("color_in", "In Color:")
        left_b.row("color_out", "Out Color:")
        left_b.row("hdr_meta", "HDR Meta:")
        left_b.row("tonemap", "Tone-Map:")
        left_b.row("picture_adj", "Picture Adj:")
        left_b.row("enhancements", "Enhance:")
        left_b.row("dither_deband", "Dither/Deband:")

        left_b.section("RENDERER, GPU & SHADERS")
        left_b.row("renderer", "VO / GPU:")
        left_b.row("scalers", "Scalers/Interp:")
        left_b.row("shaders", "GLSL / VF:")
        left_b.row("video_path", "Video Path:")

        # Right column: Subtitles, Audio Track, Audio Output/WASAPI, Audio DSP/Meters, Cache/Demuxer, Process/System
        right_b = _ColumnBuilder(self._fields, self._right_keys)
        right_b.section("SUBTITLES & STYLING")
        right_b.row("sub_track", "Track:")
        right_b.row("sub_sync", "Sync / Pos:")
        right_b.row("sub_style", "Font / HDR:")

        right_b.section("SELECTED AUDIO TRACK")
        right_b.row("audio_track", "Track / Codec:")
        right_b.row("audio_fmt", "Format / Depth:")
        right_b.row("audio_rate", "Rate / Bitrate:")
        right_b.row("audio_rg", "RG / Delay:")

        right_b.section("AUDIO OUTPUT & WASAPI")
        right_b.row("audio_device", "Endpoint:")
        right_b.row("audio_wasapi", "WASAPI / Buf:")
        right_b.row("audio_out", "Live Output:")
        right_b.row("audio_mix", "OS Mix Format:")
        right_b.row("audio_ao", "AO / SPDIF:")

        right_b.section("AUDIO DSP, EQ & METERS")
        right_b.row("meters", "Peak / RMS:")
        right_b.row("spatial", "Spatial / Cin:")
        right_b.row("eq_state", "EQ / Preamp:")
        right_b.row("dynamics", "Dyn / Width:")
        right_b.row("dsp_flags", "Active DSP:")
        right_b.row("audio_path", "Audio Path:")

        right_b.section("CACHE, DEMUXER & NETWORK")
        right_b.row("cache_dur", "Cache / State:")
        right_b.row("cache_bytes", "Bytes / Rate:")

        right_b.section("PROCESS & SYSTEM")
        right_b.row("engines", "RVL / Engines:")
        right_b.row("proc_mem", "Process RAM:")
        right_b.row("proc_cpu", "CPU / Uptime:")
        right_b.row("sys_mem", "System RAM:")
        right_b.row("ui_cfg", "UI / Refresh:")

        self._left_col = left_b.widget
        self._right_col = right_b.widget
        self._divider = QFrame()
        self._divider.setObjectName("StatsDivider")
        self._divider.setFrameShape(QFrame.Shape.VLine)

        self._body_grid = QGridLayout()
        self._body_grid.setContentsMargins(0, 0, 0, 0)
        self._body_grid.setHorizontalSpacing(11)
        self._body_grid.setVerticalSpacing(6)
        self._body_grid.addWidget(self._left_col, 0, 0, Qt.AlignmentFlag.AlignTop)
        self._body_grid.addWidget(self._divider, 0, 1)
        self._body_grid.addWidget(self._right_col, 0, 2, Qt.AlignmentFlag.AlignTop)
        self._body_grid.setColumnStretch(0, 1)
        self._body_grid.setColumnStretch(2, 1)
        card_layout.addLayout(self._body_grid)

        root.addWidget(self.card)
        self.update_snapshot({})

    def set_always_on_top(self, ontop: bool) -> None:
        want = bool(ontop)
        if want == self._always_on_top:
            return
        self._always_on_top = want
        was_vis = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, want)
        if was_vis:
            self.show()

    def _apply_column_layout(self, two_col: bool) -> None:
        if two_col == self._two_col:
            return
        self._two_col = two_col
        self._body_grid.removeWidget(self._left_col)
        self._body_grid.removeWidget(self._divider)
        self._body_grid.removeWidget(self._right_col)
        if two_col:
            self._divider.setVisible(True)
            self._body_grid.addWidget(self._left_col, 0, 0, Qt.AlignmentFlag.AlignTop)
            self._body_grid.addWidget(self._divider, 0, 1)
            self._body_grid.addWidget(self._right_col, 0, 2, Qt.AlignmentFlag.AlignTop)
            self._body_grid.setColumnStretch(0, 1)
            self._body_grid.setColumnStretch(2, 1)
        else:
            self._divider.setVisible(False)
            self._body_grid.addWidget(self._left_col, 0, 0, Qt.AlignmentFlag.AlignTop)
            self._body_grid.addWidget(self._right_col, 1, 0, Qt.AlignmentFlag.AlignTop)
            self._body_grid.setColumnStretch(0, 1)
            self._body_grid.setColumnStretch(2, 0)

    def _reflow_column(self, col_w: int, key_labels: list[QLabel], grid: QGridLayout) -> None:
        key_w = max((k.sizeHint().width() for k in key_labels), default=92)
        key_w = min(max(78, key_w), max(92, col_w // 3))
        for k in key_labels:
            k.setMinimumWidth(key_w)
            k.setMaximumWidth(key_w)
        val_w = max(140, col_w - key_w - 11)
        for r in range(grid.rowCount()):
            item = grid.itemAtPosition(r, 1)
            if item is None:
                continue
            w = item.widget()
            if isinstance(w, QLabel):
                w.setMinimumWidth(val_w)
                w.setMaximumWidth(val_w)
                h_line = w.heightForWidth(val_w)
                if h_line <= 0:
                    h_line = w.sizeHint().height()
                w.setMinimumHeight(max(12, h_line))
                w.setMaximumHeight(max(13, h_line + 2))

    def _reflow(self, area_global: QRect | None = None) -> None:
        if area_global is not None and area_global.width() > 0 and area_global.height() > 0:
            self._last_area = QRect(area_global)
        area = self._last_area
        if area is not None:
            avail_w = max(360, area.width() - 24)
            max_h = max(200, area.height() - 24)
        else:
            avail_w = 1236
            max_h = 920

        two_col = avail_w >= 760
        self._apply_column_layout(two_col)
        target_w = min(avail_w, 1236) if two_col else min(avail_w, 720)
        self.setMinimumWidth(target_w)
        self.setMaximumWidth(target_w)
        self.card.setMinimumWidth(target_w)
        self.card.setMaximumWidth(target_w)

        inner_w = target_w - 24  # 12 left + 12 right card padding
        if two_col:
            col_w = max(220, (inner_w - 23) // 2)  # 1px divider + 2 * 11px spacing
        else:
            col_w = max(220, inner_w)

        self._left_col.setFixedWidth(col_w)
        self._right_col.setFixedWidth(col_w)
        self._reflow_column(col_w, self._left_keys, self._left_col.layout())  # type: ignore[arg-type]
        self._reflow_column(col_w, self._right_keys, self._right_col.layout())  # type: ignore[arg-type]

        for lay in (self._left_col.layout(), self._right_col.layout(), self.card.layout(), self.layout()):
            if lay is not None:
                lay.invalidate()
                lay.activate()
        root_lay = self.layout()
        h = root_lay.sizeHint().height() if root_lay is not None else self.sizeHint().height()
        h = min(max_h, max(160, h))
        if area is not None:
            target = QRect(area.x() + 12, area.y() + 12, target_w, h)
            if self.geometry() != target:
                self.setGeometry(target)
        else:
            self.resize(target_w, h)

    def position_over_area(self, area_global: QRect) -> None:
        if area_global.width() <= 0 or area_global.height() <= 0:
            return
        self._reflow(area_global)

    def update_snapshot(self, snap: dict[str, Any]) -> None:
        self._last_snapshot = dict(snap or {})
        idle = bool(snap.get("idle", True))
        paused = bool(snap.get("paused", False))
        is_audio = bool(snap.get("is_audio_only", False))

        # Header pills
        if idle:
            self.lbl_state_pill.setText("Idle")
            self.lbl_state_pill.setStyleSheet(_pill_style("rgba(100,116,139,95)", "rgba(148,163,184,150)"))
        elif paused:
            self.lbl_state_pill.setText("Audio Paused" if is_audio else "Paused")
            self.lbl_state_pill.setStyleSheet(_pill_style("rgba(217,119,6,110)", "rgba(251,191,36,170)"))
        else:
            self.lbl_state_pill.setText("Audio-Only" if is_audio else "Playing")
            self.lbl_state_pill.setStyleSheet(_pill_style("rgba(14,165,233,105)", "rgba(56,189,248,175)"))

        hdr_short = str(snap.get("hdr_short") or "SDR")
        self.lbl_hdr_pill.setText(hdr_short)
        if "HDR" in hdr_short.upper() and "SDR" not in hdr_short.upper():
            self.lbl_hdr_pill.setStyleSheet(_pill_style("rgba(168,85,247,120)", "rgba(216,180,254,180)"))
        else:
            self.lbl_hdr_pill.setStyleSheet(_pill_style("rgba(51,65,85,120)", "rgba(148,163,184,135)"))

        ep_type = str(snap.get("device_type") or "Speakers")
        self.lbl_out_pill.setText(ep_type)
        if snap.get("is_bluetooth"):
            self.lbl_out_pill.setStyleSheet(_pill_style("rgba(37,99,235,120)", "rgba(96,165,250,180)"))
        else:
            self.lbl_out_pill.setStyleSheet(_pill_style("rgba(15,118,110,110)", "rgba(45,212,191,150)"))

        clip_st = str(snap.get("clip_status") or "IDLE")
        self.lbl_clip_pill.setText(clip_st)
        if clip_st == "CLIP":
            self.lbl_clip_pill.setStyleSheet(_pill_style("rgba(220,38,38,165)", "rgba(248,113,113,220)"))
        elif clip_st in ("LIMITING", "HOT"):
            self.lbl_clip_pill.setStyleSheet(_pill_style("rgba(217,119,6,145)", "rgba(251,191,36,200)"))
        elif clip_st == "SAFE":
            self.lbl_clip_pill.setStyleSheet(_pill_style("rgba(22,163,74,125)", "rgba(74,222,128,180)"))
        else:
            self.lbl_clip_pill.setStyleSheet(_pill_style("rgba(71,85,105,110)", "rgba(148,163,184,125)"))

        rvl_ver = str(snap.get("rvl_version") or "-")
        self.lbl_ver_pill.setText(f"RVL v{rvl_ver}")
        self.lbl_ver_pill.setStyleSheet(_pill_style("rgba(30,41,59,150)", "rgba(125,211,252,140)", "#BAE6FD"))

        # --- LEFT COLUMN ---
        fname = _short_text(snap.get("media_filename") or ("No media loaded" if idle else "-"), 56)
        mtitle = str(snap.get("media_title") or "")
        if mtitle and mtitle != fname and not idle:
            self._fields["file"].setText(f"{fname}  [{_short_text(mtitle, 34)}]")
        else:
            self._fields["file"].setText(fname)
        self._fields["container"].setText(
            f"{snap.get('file_format') or '-'}  |  {_fmt_bytes(snap.get('file_size_bytes', 0))}  |  Net: {'Yes' if snap.get('demuxer_via_network') else 'Local'}"
            if not idle
            else "-"
        )
        dur = float(snap.get("duration_s") or 0.0)
        pos = float(snap.get("time_pos_s") or 0.0)
        rem = float(snap.get("time_remaining_s") or 0.0)
        pct = float(snap.get("percent_pos") or 0.0)
        self._fields["position"].setText(
            f"{_fmt_time(pos)} / {_fmt_time(dur)}  (-{_fmt_time(rem)})  |  {pct:.1f}%"
            if not idle
            else "-"
        )
        spd = float(snap.get("speed") or 1.0)
        vol = float(snap.get("volume") or 0.0)
        mute_txt = " (Muted)" if snap.get("muted") else ""
        lp_f = snap.get("loop_file", "no")
        lp_p = snap.get("loop_playlist", "no")
        ab_a, ab_b = str(snap.get("ab_loop_a", "no")), str(snap.get("ab_loop_b", "no"))
        ab_txt = f"  AB:{ab_a}-{ab_b}" if (ab_a != "no" or ab_b != "no") else ""
        st_lbl = "Idle" if idle else ("Paused" if paused else ("Buffering" if snap.get("paused_for_cache") else ("Seeking" if snap.get("seeking") else "Playing")))
        self._fields["playback_state"].setText(f"{st_lbl}  |  {spd:.2f}x  |  Vol {vol:.0f}%{mute_txt}  |  Loop F:{lp_f} P:{lp_p}{ab_txt}")
        ch_idx = int(snap.get("chapter_index", -1))
        ch_cnt = int(snap.get("chapter_count") or 0)
        ch_title = _short_text(snap.get("chapter_title") or "", 26)
        ch_str = f"{ch_idx + 1}/{ch_cnt} ({ch_title})" if (ch_cnt > 0 and ch_idx >= 0) else (f"{ch_cnt}" if ch_cnt > 0 else "None")
        ed_cnt = int(snap.get("edition_count") or 0)
        ed_str = f"  |  Ed:{int(snap.get('edition_index', 0)) + 1}/{ed_cnt}" if ed_cnt > 1 else ""
        self._fields["chapters"].setText(
            f"Ch: {ch_str}  |  Tracks V:{snap.get('video_track_count', 0)} A:{snap.get('audio_track_count', 0)} S:{snap.get('sub_track_count', 0)}{ed_str}"
        )

        # Video stream & decoder
        res_str = str(snap.get("resolution_str") or "No Media")
        dw, dh = int(snap.get("display_width") or 0), int(snap.get("display_height") or 0)
        ow, oh = int(snap.get("dwidth") or 0), int(snap.get("dheight") or 0)
        par = float(snap.get("par") or 1.0)
        dar = float(snap.get("video_aspect") or 0.0)
        self._fields["resolution"].setText(
            f"{res_str} -> {ow}x{oh}  |  PAR {par:.3f} DAR {dar:.2f}  |  Scr {dw}x{dh}"
            if (not idle and not is_audio)
            else f"{res_str}  |  Scr {dw}x{dh}"
        )
        crop_s = str(snap.get("video_crop") or "None")
        det_r = str(snap.get("detected_picture_rect") or "-")
        ps_v = float(snap.get("panscan") or 0.0)
        zm_v = float(snap.get("zoom") or 0.0)
        rot = int(snap.get("rotate") or 0)
        flp = ("H" if snap.get("hflip") else "") + ("V" if snap.get("vflip") else "") or "-"
        di = "Yes" if snap.get("deinterlace_active") else "No"
        self._fields["geometry"].setText(f"Crop:{crop_s} (Det:{det_r}) | PS:{ps_v:.2f} Z:{zm_v:.2f} Rot:{rot}° Flip:{flp} DI:{di}")
        vcodec = str(snap.get("video_codec") or "N/A").split("(")[0].strip() or "N/A"
        hw = str(snap.get("hwdec") or "sw")
        hwi = str(snap.get("hwdec_interop") or "-")
        pix = str(snap.get("pixel_format") or "-")
        sw_pix = str(snap.get("sw_pixel_format") or "-")
        hw_pix = str(snap.get("hw_pixel_format") or "-")
        pix_txt = f"{sw_pix}->{hw_pix}" if (hw_pix != "-" and hw_pix != sw_pix) else pix
        self._fields["video_codec"].setText(
            "Audio-Only" if is_audio else (f"{vcodec} | hw:{hw} ({hwi}) | {pix_txt}" if not idle else "N/A")
        )
        fps = float(snap.get("fps") or 0.0)
        cfps = float(snap.get("container_fps") or 0.0)
        dfps = float(snap.get("display_fps") or 0.0)
        vbit = _fmt_bitrate(float(snap.get("video_bitrate_bps") or 0.0))
        fcnt = int(snap.get("frame_count_est") or 0)
        self._fields["video_rate"].setText(
            f"{vbit} | {cfps:.3f}->{fps:.2f} fps (Disp {dfps:.2f} Hz) | ~{fcnt:,} fr"
            if (not idle and not is_audio)
            else "-"
        )

        # Timing, drops & sync
        drops = int(snap.get("drops") or 0)
        vo_drops = int(snap.get("vo_drops") or 0)
        miss = int(snap.get("mistimed_frames") or 0)
        self._fields["drops"].setText(f"Decoder: {drops}  |  VO: {vo_drops}  |  Mistimed: {miss}")
        av_ms = float(snap.get("avsync_ms") or 0.0)
        tav_ms = float(snap.get("total_avsync_change_ms") or 0.0)
        vsync_m = str(snap.get("video_sync_mode") or "audio")
        self._fields["avsync"].setText(f"{av_ms:+.2f} ms (cum {tav_ms:+.1f} ms)  |  Mode: {vsync_m}")
        vpts = float(snap.get("video_pts") or 0.0)
        apts = float(snap.get("audio_pts") or 0.0)
        vsr = float(snap.get("vsync_ratio") or 1.0)
        if vpts > 0.0 and apts > 0.0:
            self._fields["pts"].setText(f"V-PTS {vpts:.2f}s | A-PTS {apts:.2f}s (Δ {(vpts - apts) * 1000.0:+.1f} ms) | Ratio {vsr:.3f}")
        else:
            self._fields["pts"].setText(f"V-PTS {vpts:.2f}s | A-PTS {apts:.2f}s | Ratio {vsr:.3f}")

        # Display profiler & hardware
        pnp = str(snap.get("display_pnp_id") or snap.get("display_model_name") or "-")
        plbl = str(snap.get("display_panel_label") or snap.get("display_panel_class") or "-")
        diag = float(snap.get("display_diagonal_in") or 0.0)
        conn = "Internal eDP" if snap.get("display_is_internal") else "External"
        gdi = str(snap.get("display_gdi_name") or "-")
        conf = str(snap.get("display_confidence") or "-")
        self._fields["disp_panel"].setText(f"{pnp} · {plbl} · {diag:.1f}\" ({conn}) · {gdi} [{conf}]")
        bpc = int(snap.get("display_bits_per_color") or 0)
        bpc_txt = f"{bpc}-bit+FRC" if bpc == 6 else (f"{bpc}-bit" if bpc > 0 else "-")
        cr = int(snap.get("display_contrast_ratio") or 0)
        cr_txt = "inf" if cr < 0 else (f"{cr}:1" if cr > 0 else "-")
        pk_n = int(snap.get("display_peak_nits") or 0)
        rhz = float(snap.get("display_refresh_hz") or 0.0)
        self._fields["disp_spec"].setText(f"{dw}x{dh} @ {rhz:.2f} Hz | {bpc_txt} | {pk_n} nits | {cr_txt} | Tgt {snap.get('display_effective_target_peak', 0)}n")
        self._fields["disp_gamut"].setText(
            f"sRGB {float(snap.get('display_gamut_srgb_pct') or 0):.1f}% | "
            f"P3 {float(snap.get('display_gamut_p3_pct') or 0):.1f}% | "
            f"Adobe {float(snap.get('display_gamut_adobe_pct') or 0):.1f}% | "
            f"NTSC {float(snap.get('display_gamut_ntsc_pct') or 0):.1f}%"
        )
        acm = int(snap.get("display_active_color_mode") or 0)
        acm_s = {0: "SDR", 1: "WCG/ACM", 2: "HDR"}.get(acm, str(acm))
        hdr_cap = "Yes" if snap.get("display_hdr_capable") else "No"
        hdr_on = "ON" if snap.get("display_hdr_enabled") else "OFF"
        sdr_w = float(snap.get("display_sdr_white_nits") or 80.0)
        wcg_enf = "Yes" if snap.get("display_wide_color_enforced") else "No"
        self._fields["disp_win"].setText(f"Mode:{acm_s} | HDR Cap:{hdr_cap} On:{hdr_on} | WCG:{wcg_enf} | SDR-W:{sdr_w:.0f}n")
        hwb = int(snap.get("hw_screen_brightness") or -1)
        hwb_s = "OS" if hwb < 0 else f"{hwb}%"
        self._fields["disp_tune"].setText(
            f"Tune:{snap.get('display_tuning_mode')} | Room:{snap.get('viewing_room')} | "
            f"Motion:{snap.get('cinema_motion_mode')} | GrainDeb:{'On' if snap.get('film_grain_safe_deband') else 'Off'} | BL:{hwb_s}"
        )

        # HDR, colorimetry & picture
        self._fields["hdr_state"].setText(
            f"{snap.get('hdr_detail') or 'SDR'} | cfg:{snap.get('hdr_mode')} | Prof:{snap.get('color_profile_name') or '-'}"
        )
        sig_pk = float(snap.get("sig_peak") or 0.0)
        self._fields["color_in"].setText(
            f"{snap.get('src_primaries', '-')}/{snap.get('src_gamma', '-')}/{snap.get('src_colormatrix', '-')} | "
            f"Lvl:{snap.get('src_levels', '-')} Chroma:{snap.get('src_chroma_loc', '-')} SigPk:{sig_pk:.2f}"
        )
        icc_s = "Auto" if snap.get("icc_profile_auto") else "Off"
        tlut = _short_text(snap.get("target_lut_name") or "None", 18)
        ulut = _short_text(snap.get("lut_name") or "None", 18)
        self._fields["color_out"].setText(
            f"{snap.get('out_primaries', '-')}/{snap.get('out_gamma', '-')}/{snap.get('out_colormatrix', '-')} | "
            f"Lvl:{snap.get('out_levels', '-')} ICC:{icc_s} LUT:{ulut} TLUT:{tlut}"
        )
        mcll = int(snap.get("max_cll") or 0)
        mfall = int(snap.get("max_fall") or 0)
        min_l = float(snap.get("min_luma") or 0.0)
        max_l = float(snap.get("max_luma") or 0.0)
        cpk = str(snap.get("hdr_compute_peak") or "auto")
        hpct = float(snap.get("hdr_peak_percentile") or 0.0)
        self._fields["hdr_meta"].setText(
            f"CLL/FALL:{mcll}/{mfall} | Luma:{min_l:.3f}-{max_l:.0f}n | DynPeak:{cpk} ({hpct:.3f}%)"
        )
        self._fields["tonemap"].setText(
            f"{snap.get('tone_mapping', '-')} | {snap.get('target_peak', 'auto')}n / {snap.get('target_contrast', 'auto')}:1 | "
            f"TRC:{snap.get('target_trc', '-')} Gamut:{snap.get('gamut_mapping_mode', '-')} | "
            f"CR:{float(snap.get('hdr_contrast_recovery') or 0):.2f} Sm:{float(snap.get('hdr_contrast_smoothness') or 0):.1f}"
        )
        self._fields["picture_adj"].setText(
            f"B:{float(snap.get('brightness') or 0):+.1f} C:{float(snap.get('contrast') or 0):+.1f} "
            f"S:{float(snap.get('saturation') or 0):+.1f} G:{float(snap.get('gamma') or 0):+.1f} H:{float(snap.get('hue') or 0):+.1f} "
            f"| Sh:{float(snap.get('shadows') or 0):+.2f} Hi:{float(snap.get('highlights') or 0):+.2f}"
        )
        self._fields["enhancements"].setText(
            f"Exp:{float(snap.get('exposure_boost') or 0):+.2f} FC:{float(snap.get('filmic_contrast') or 0):.2f} "
            f"Vib:{float(snap.get('vibrance') or 0):+.2f} ADR:{float(snap.get('adaptive_dr') or 0):.2f} "
            f"Shrp:{float(snap.get('sharpen') or 0):.2f} HDR-L/B:{float(snap.get('hdr_shadow_lift') or 0):.2f}/{float(snap.get('hdr_bright_boost') or 0):.2f}"
        )
        self._fields["dither_deband"].setText(
            f"Dither:{snap.get('dither', '-')} ({snap.get('dither_depth', 'auto')}) | Deband:{snap.get('deband_summary', 'OFF')}"
        )

        # Renderer, GPU & Shaders
        igpu = "iGPU" if snap.get("is_integrated_gpu") else "dGPU"
        self._fields["renderer"].setText(
            f"{snap.get('vo', '-')} ({snap.get('gpu_context', '-')}/{snap.get('gpu_api', '-')}) | {igpu} | FBO:{snap.get('fbo_format', '-')} | Prof:{snap.get('profile', '-')}"
        )
        byp = "Auto-Bypass" if snap.get("upscale_bypassed") else "Active"
        interp_s = f"ON({snap.get('tscale', '-')})" if snap.get("interpolation") else "OFF"
        self._fields["scalers"].setText(f"{snap.get('scalers', '-')} ({byp}) | Interp:{interp_s}")
        sh_names = str(snap.get("shader_names") or "None")
        vf_list = snap.get("vf_names") or []
        vf_txt = ", ".join(str(x) for x in vf_list) if vf_list else "None"
        nr_txt = f"{snap.get('noise_reduction', 'off')}" + (f"({snap.get('noise_reduction_mode')})" if snap.get("noise_reduction", "off") != "off" else "")
        self._fields["shaders"].setText(f"GLSL: {_short_text(sh_names, 64)} | VF: {_short_text(vf_txt, 28)} | NR:{nr_txt}")
        self._fields["video_path"].setText(_short_text(snap.get("video_signal_path") or "-", 140))

        # --- RIGHT COLUMN ---
        # Subtitles
        sid = str(snap.get("sub_id") or "off")
        if sid == "off":
            self._fields["sub_track"].setText("Off / None")
        else:
            st_parts = [f"#{sid}"]
            if snap.get("sub_lang"):
                st_parts.append(str(snap["sub_lang"]))
            if snap.get("sub_codec"):
                st_parts.append(str(snap["sub_codec"]))
            if snap.get("sub_title"):
                st_parts.append(_short_text(snap["sub_title"], 22))
            if snap.get("sub_external"):
                st_parts.append("[Ext]")
            if snap.get("dual_sub_enabled"):
                st_parts.append(f"Dual:{snap.get('secondary_sid', 'no')}")
            self._fields["sub_track"].setText(" · ".join(st_parts) + f" | Vis:{'On' if snap.get('sub_visibility') else 'Off'}")
        self._fields["sub_sync"].setText(
            f"Delay:{float(snap.get('sub_delay_ms') or 0):+.0f} ms | Speed:{float(snap.get('sub_speed') or 1):.2f}x | "
            f"PosY:{float(snap.get('sub_pos_y') or 100):.0f}% | BlackBars:{'On' if snap.get('sub_use_margins') else 'Off'}"
        )
        self._fields["sub_style"].setText(
            f"{snap.get('sub_font', '-')} {float(snap.get('sub_font_size') or 0):.0f}pt {snap.get('sub_color', '-')} | "
            f"HDR Peak:{int(snap.get('sub_hdr_peak') or 203)}n (Img:{int(snap.get('image_subs_hdr_peak') or 203)}n)"
        )

        # Selected audio track
        self._fields["audio_track"].setText(_short_text(snap.get("track_full_label") or "-", 72))
        l_tag = "Lossless" if snap.get("is_lossless_audio") else "Lossy"
        bd = int(snap.get("track_bit_depth") or 0)
        bd_s = f"{bd}-bit" if bd > 0 else "-"
        self._fields["audio_fmt"].setText(
            f"{snap.get('track_channel_layout', '-')} ({int(snap.get('track_channels') or 0)}ch) | "
            f"{snap.get('track_format', '-')} | {bd_s} | {l_tag}"
        )
        live_tag = "live" if snap.get("track_bitrate_is_live") else "hdr"
        self._fields["audio_rate"].setText(
            f"{snap.get('track_sample_rate_str', 'Unavailable')} | {snap.get('track_bitrate_str', 'Unavailable')} ({live_tag})"
        )
        self._fields["audio_rg"].setText(
            f"RG:{snap.get('replaygain_mode', 'no')} ({float(snap.get('replaygain_preamp') or 0):+.1f} dB) | "
            f"Delay:{float(snap.get('audio_delay_s') or 0) * 1000.0:+.0f} ms | Pitch:{'On' if snap.get('audio_pitch_correction') else 'Off'} | Gap:{snap.get('gapless', '-')}"
        )

        # Audio output & WASAPI
        dev_name = _short_text(snap.get("device_name") or "Default", 44)
        enum_n = str(snap.get("enumerator_name") or "")
        enum_s = f" ({enum_n})" if enum_n else ""
        self._fields["audio_device"].setText(f"{dev_name}{enum_s} [{snap.get('active_output_profile', '-')}]")
        w_mode = "WASAPI Exclusive" if snap.get("is_exclusive") else "WASAPI Shared"
        self._fields["audio_wasapi"].setText(
            f"{w_mode} | Per:{float(snap.get('period_ms') or 0):.1f}ms (min {float(snap.get('min_period_ms') or 0):.1f}) | "
            f"Buf:{float(snap.get('audio_buffer_s') or 0.2):.2f}s | BT:{'Yes' if snap.get('is_bluetooth') else 'No'}"
        )
        self._fields["audio_out"].setText(
            f"{snap.get('device_bitrate_str', 'Unavailable')} | {snap.get('device_sample_rate_str', 'Unavailable')} | "
            f"{int(snap.get('device_channels') or 0)}ch {int(snap.get('device_bits_per_sample') or 0)}-bit ({snap.get('device_out_format', '-')})"
        )
        mix_bps = _fmt_bitrate(float(snap.get("device_mix_bitrate_bps") or 0.0))
        self._fields["audio_mix"].setText(
            f"{int(snap.get('device_mix_rate_hz') or 0)} Hz | {int(snap.get('device_mix_channels') or 0)}ch "
            f"{int(snap.get('device_mix_bits') or 0)}-bit (valid {int(snap.get('device_valid_bits_per_sample') or 0)}) | {mix_bps}"
        )
        ao_v = float(snap.get("ao_volume") or -1.0)
        ao_v_s = f"{ao_v:.0f}%" if ao_v >= 0 else "-"
        self._fields["audio_ao"].setText(
            f"AO Vol:{ao_v_s} Mute:{'Y' if snap.get('ao_mute') else 'N'} | SPDIF:{snap.get('audio_spdif', 'off')} | "
            f"Wait:{float(snap.get('audio_wait_open') or 0):.2f}s"
        )

        # Audio DSP, EQ & live meters
        pk_s = str(snap.get("peak_db_str") or "-")
        rms_s = str(snap.get("rms_db_str") or "-")
        crest = snap.get("crest_db")
        hr = snap.get("headroom_to_limiter_db")
        cr_s = f"{float(crest):.1f} dB" if crest is not None else "-"
        hr_s = f"{float(hr):+.1f} dB" if hr is not None else "-"
        self._fields["meters"].setText(
            f"Pk:{pk_s} | RMS:{rms_s} | Crest:{cr_s} | Lim:{float(snap.get('limiter_ceiling_db') or -0.8):.1f}dBTP (HR:{hr_s})"
        )
        self._fields["spatial"].setText(
            f"{snap.get('audio_output_mode', '-')} ({snap.get('sofa_name', 'KEMAR')} +{float(snap.get('hrtf_gain_db') or 0):.1f}dB) | "
            f"LFE:{float(snap.get('lfe_mix') or 0):.2f} HPF:{float(snap.get('subsonic_hpf_hz') or 0):.0f}Hz | "
            f"Dlg:+{float(snap.get('dialogue_boost_db') or 0):.1f} Room:{int(round(float(snap.get('cinema_room_ext') or 0) * 100))}% VB:{snap.get('virtual_bass_mode', 'off')}"
        )
        eq_on = "ON" if snap.get("eq_enabled") else "OFF"
        ep_s = " 2-Pass" if snap.get("eq_2pass") else ""
        self._fields["eq_state"].setText(
            f"{eq_on} ({int(snap.get('eq_bands_count') or 20)}B{ep_s}, {snap.get('eq_engine', 'auto')}/{snap.get('eq_freq_mode', 'iso')}) | "
            f"Preset:{_short_text(snap.get('eq_preset_name') or 'Flat', 20)} | Pre:{float(snap.get('preamp_db') or 0):+.1f} dB"
        )
        self._fields["dynamics"].setText(
            f"Cin:{snap.get('cinema_dynamic_mode', 'theatrical')} | Comp:{'On' if snap.get('compressor_enabled') else 'Off'} "
            f"DRC:{'On' if snap.get('drc_dialogue_clarity') else 'Off'} Norm:{'On' if snap.get('normalizer_enabled') else 'Off'} | "
            f"Wide:{snap.get('widener_mode', 'ms') if snap.get('stereo_widener_enabled') else 'Off'} "
            f"Ch:{snap.get('stereo_mode', 'auto')} Bal:{float(snap.get('balance') or 0):+.2f} "
            f"B/T:{float(snap.get('bass_db') or 0):+.1f}/{float(snap.get('treble_db') or 0):+.1f} "
            f"Res:{snap.get('resample_quality', 'soxr')}"
        )
        self._fields["dsp_flags"].setText(
            f"[{int(snap.get('af_count') or 0)} af] {_short_text(snap.get('dsp_summary') or '-', 170)}"
        )
        self._fields["audio_path"].setText(_short_text(snap.get("audio_signal_path") or "-", 240))

        # Cache, demuxer & network
        cdur = float(snap.get("demuxer_cache_duration_s") or 0.0)
        cpct = int(snap.get("cache_buffering_pct") or 0)
        eof_s = "EOF" if snap.get("demuxer_eof") else ("UNDERRUN" if snap.get("demuxer_underrun") else "OK")
        self._fields["cache_dur"].setText(f"{cdur:.1f} s buffered  |  State: {cpct}% ({eof_s})")
        fw_b = _fmt_bytes(snap.get("demuxer_fw_bytes", 0))
        tot_b = _fmt_bytes(snap.get("demuxer_total_bytes", 0))
        ir = _fmt_bitrate(float(snap.get("demuxer_raw_input_rate_bps") or 0.0) * 8.0)
        cspd = _fmt_bytes(snap.get("cache_speed_bps", 0)) + "/s" if float(snap.get("cache_speed_bps") or 0) > 0 else "-"
        self._fields["cache_bytes"].setText(f"FW:{fw_b} / Tot:{tot_b}  |  In:{ir}  |  Spd:{cspd}")

        # Process & system
        mpv_v = _short_text(snap.get("mpv_version") or "-", 26)
        ff_v = _short_text(snap.get("ffmpeg_version") or "-", 24)
        la_v = _short_text(snap.get("libass_version") or "-", 12)
        self._fields["engines"].setText(f"RVL v{rvl_ver} | mpv {mpv_v} | FF {ff_v} | libass {la_v}")
        self._fields["proc_mem"].setText(
            f"PID {int(snap.get('pid') or 0)} | WS {float(snap.get('proc_ws_mb') or 0):.1f} MiB "
            f"(Priv {float(snap.get('proc_private_mb') or 0):.1f} | Pk {float(snap.get('proc_peak_ws_mb') or 0):.1f})"
        )
        self._fields["proc_cpu"].setText(
            f"CPU {float(snap.get('proc_cpu_pct') or 0):.1f}% | Threads {int(snap.get('proc_threads') or 0)} | "
            f"Up {_fmt_uptime(float(snap.get('proc_uptime_s') or 0))}"
        )
        self._fields["sys_mem"].setText(
            f"{float(snap.get('sys_ram_used_gb') or 0):.2f} / {float(snap.get('sys_ram_total_gb') or 0):.2f} GiB "
            f"({float(snap.get('sys_ram_pct') or 0):.0f}% used)"
        )
        wmode = "Fullscreen/Top" if self._always_on_top else "Windowed"
        self._fields["ui_cfg"].setText(
            f"Style:{snap.get('app_style', '-')} | Backdrop:{snap.get('win11_backdrop', '-')} "
            f"| RedTrans:{'Y' if snap.get('reduce_transparency') else 'N'} | {wmode} | {int(snap.get('refresh_rate_ms') or 500)} ms"
        )

        self._reflow()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_overlay_dwm_backdrop(
            int(self.winId()),
            dark=True,
            mode="acrylic",
            corner="round",
            tint_abgr=0x3C101218,
            enabled=os_prefers_transparency(),
            extend_frame=False,
        )
        apply_rounded_window_region(int(self.winId()), self.width(), self.height(), 14.0, self.devicePixelRatioF())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), 14.0, self.devicePixelRatioF())
