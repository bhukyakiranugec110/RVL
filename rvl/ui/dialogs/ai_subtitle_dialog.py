"""AI Subtitles, Live Transcription, Offline Translation, Auto-Sync & Free Online Subtitle Libraries dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.ai.model_manager import MODEL_CATALOG, is_model_installed
from rvl.ai.online_subtitles import (
    FREE_SUBTITLE_LIBRARIES,
    SUBTITLE_LANGUAGES,
    OnlineSubtitleResult,
    OpenSubtitlesDownloadWorker,
    OpenSubtitlesSearchWorker,
    build_library_url,
    compute_opensubtitles_hash,
    import_downloaded_subtitle,
    parse_media_query,
)
from rvl.ai.subtitle_sync import (
    SubtitleAutoSyncWorker,
    SyncResult,
    extract_embedded_subtitle_segments,
    load_subtitle_segments,
    save_synced_srt,
    shift_and_scale_segments,
    upgrade_and_tidy_segments,
)
from rvl.ai.transcriber import (
    LiveAheadTranscriber,
    WhisperTranscribeWorker,
    is_whisper_pack_available,
    resolve_cpu_threads,
)
from rvl.ai.translator import NLLB_LANGUAGES, OfflineTranslateWorker, is_nllb_pack_available
from rvl.config.settings import AppConfig, ConfigStore
from rvl.engine.mpv_controller import MpvController
from rvl.engine.subtitle_utils import (
    SubtitleSegment,
    segments_to_srt,
    segments_to_vtt,
)
from rvl.ui.window_fit import fit_to_screen, make_tabs_scrollable


class AISubtitleDialog(QDialog):
    """Unified dialog: Offline Whisper AI Subtitles, Audio Auto-Sync & Repair, Free Online Libraries."""

    subtitle_generated = Signal(str, bool)  # path, as_secondary (final load)
    live_subtitle_updated = Signal(str, bool)  # path, as_secondary (silent sub-reload)
    sub_delay_requested = Signal(float)  # seconds (for live mpv sub-delay)
    open_preferences_requested = Signal(int)  # tab index in PreferencesDialog
    job_completed = Signal(str, str)

    def __init__(
        self,
        config: AppConfig,
        store: ConfigStore,
        mpv_ctrl: MpvController,
        media_path: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.store = store
        self.mpv_ctrl = mpv_ctrl
        self.media_path = media_path
        self._segments: list[SubtitleSegment] = []
        self._active_worker = None
        self._live_worker: LiveAheadTranscriber | None = None
        self._sync_worker: SubtitleAutoSyncWorker | None = None
        self._api_worker = None
        self._last_sub_path = ""
        self._last_sync_result: SyncResult | None = None
        self._sync_segments: list[SubtitleSegment] = []
        self._sync_source_label = ""
        self._online_results: list[OnlineSubtitleResult] = []

        self.setWindowTitle("AI Subtitles, Auto-Sync & Online Libraries")
        self.resize(920, 700)
        root = QVBoxLayout(self)

        # Top shared status banner + media selector
        status_row = QHBoxLayout()
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("BannerInfo")
        self.lbl_status.setWordWrap(True)
        btn_manage_models = QPushButton("Manage Models / API Key...")
        btn_manage_models.clicked.connect(lambda: self.open_preferences_requested.emit(7))
        status_row.addWidget(self.lbl_status, 1)
        status_row.addWidget(btn_manage_models)
        root.addLayout(status_row)

        media_row = QHBoxLayout()
        media_row.addWidget(QLabel("Active Media:"))
        self.edit_media = QLineEdit(media_path)
        self.edit_media.setPlaceholderText("Select a local video or audio file...")
        self.edit_media.textChanged.connect(self._on_media_changed)
        btn_m = QPushButton("Browse...")
        btn_m.clicked.connect(self._browse_media)
        media_row.addWidget(self.edit_media, 1)
        media_row.addWidget(btn_m)
        root.addLayout(media_row)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_ai_tab()
        self._build_sync_tab()
        self._build_online_tab()
        make_tabs_scrollable(self.tabs)
        self._opened_once = False

        # Bottom shared close bar
        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.close)
        root.addWidget(close_box)

        self._refresh_status_banner()
        self._update_parsed_query()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self, None if self._opened_once else QSize(1064, 900))
        self._opened_once = True

    def select_tab(self, index: int) -> None:
        if 0 <= index < self.tabs.count():
            self.tabs.setCurrentIndex(index)
        if index == 2:
            self._update_parsed_query()
        if index == 1:
            self._refresh_embedded_sub_tracks()
        self._refresh_status_banner()

    def set_media_path(self, media_path: str) -> None:
        self.media_path = media_path
        if media_path:
            self.edit_media.setText(media_path)
        self._refresh_status_banner()
        self._update_parsed_query()
        self._refresh_embedded_sub_tracks()

    # ---------------- TAB 0: AI SUBTITLES & LIVE ----------------

    def _build_ai_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        stt_box = QGroupBox("Speech-to-Text (faster-whisper, 100% Offline)")
        sf = QFormLayout(stt_box)

        opt_row = QHBoxLayout()
        self.cmb_model = QComboBox()
        for mid, spec in MODEL_CATALOG.items():
            if spec.kind == "whisper":
                self.cmb_model.addItem(f"{mid} ({spec.total_size_label})", mid)
        idx = self.cmb_model.findData(self.config.ai.whisper_model)
        if idx >= 0:
            self.cmb_model.setCurrentIndex(idx)

        self.cmb_device = QComboBox()
        self.cmb_device.addItem("CPU (Default)", "cpu")
        self.cmb_device.addItem("CUDA GPU", "cuda")
        didx = self.cmb_device.findData(self.config.ai.device)
        if didx >= 0:
            self.cmb_device.setCurrentIndex(didx)

        self.spn_threads = QSpinBox()
        self.spn_threads.setRange(0, 64)
        self.spn_threads.setSpecialValueText(f"Auto ({resolve_cpu_threads(0)})")
        self.spn_threads.setValue(int(getattr(self.config.ai, "cpu_threads", 0)))

        self.spn_beam = QSpinBox()
        self.spn_beam.setRange(1, 10)
        self.spn_beam.setValue(int(getattr(self.config.ai, "beam_size", 5)))

        self.edit_lang = QLineEdit()
        self.edit_lang.setPlaceholderText("Auto (en, hi, ja...)")
        self.edit_lang.setMaximumWidth(120)

        self.cmb_fmt = QComboBox()
        self.cmb_fmt.addItem("SRT (.srt)", "srt")
        self.cmb_fmt.addItem("WebVTT (.vtt)", "vtt")

        opt_row.addWidget(QLabel("Model:"))
        opt_row.addWidget(self.cmb_model)
        opt_row.addWidget(QLabel("Device:"))
        opt_row.addWidget(self.cmb_device)
        opt_row.addWidget(QLabel("Threads:"))
        opt_row.addWidget(self.spn_threads)
        opt_row.addWidget(QLabel("Beam:"))
        opt_row.addWidget(self.spn_beam)
        opt_row.addWidget(QLabel("Lang:"))
        opt_row.addWidget(self.edit_lang)
        opt_row.addWidget(self.cmb_fmt)

        extra_row = QHBoxLayout()
        self.edit_prompt = QLineEdit()
        self.edit_prompt.setPlaceholderText("Optional vocabulary/character names prompt for better accuracy...")
        self.chk_auto_tidy = QCheckBox("Auto-clean && smart-wrap cues")
        self.chk_auto_tidy.setChecked(bool(getattr(self.config.ai, "auto_tidy_generated_subs", True)))
        self.chk_auto_load = QCheckBox("Auto-load into player")
        self.chk_auto_load.setChecked(bool(getattr(self.config.ai, "auto_load_generated_subs", True)))
        extra_row.addWidget(self.edit_prompt, 1)
        extra_row.addWidget(self.chk_auto_tidy)
        extra_row.addWidget(self.chk_auto_load)

        btn_row = QHBoxLayout()
        self.btn_transcribe = QPushButton("Generate Subtitles")
        self.btn_whisper_en = QPushButton("Whisper Translate to English")
        self.btn_live = QPushButton("Start Live Ahead-of-Playhead")
        self.btn_cancel = QPushButton("Cancel")
        btn_row.addWidget(self.btn_transcribe)
        btn_row.addWidget(self.btn_whisper_en)
        btn_row.addWidget(self.btn_live)
        btn_row.addWidget(self.btn_cancel)

        lbl_tip = QLabel(
            "Tip: For Hollywood 5.1 movies with loud music/SFX, use small.en or large-v3-turbo (or Tab 3: Online Libraries) for best accuracy & timing."
        )
        lbl_tip.setWordWrap(True)
        self.prog = QProgressBar()
        self.lbl_prog = QLabel("Idle")

        sf.addRow("Options:", opt_row)
        sf.addRow("Glossary / Output:", extra_row)
        sf.addRow("Actions:", btn_row)
        sf.addRow("", lbl_tip)
        sf.addRow("Progress:", self.prog)
        sf.addRow("Status:", self.lbl_prog)
        layout.addWidget(stt_box)

        # Offline Translation (NLLB via CTranslate2 -> Dual Subtitles)
        tr_box = QGroupBox("Offline Subtitle Translation (CTranslate2 NLLB-200 -> Dual Subtitles)")
        tf = QHBoxLayout(tr_box)
        self.cmb_src_lang = QComboBox()
        self.cmb_tgt_lang = QComboBox()
        for code, label in NLLB_LANGUAGES:
            self.cmb_src_lang.addItem(label, code)
            self.cmb_tgt_lang.addItem(label, code)
        self.cmb_tgt_lang.setCurrentIndex(1)
        self.chk_load_dual = QCheckBox("Load as Dual Subtitles")
        self.chk_load_dual.setChecked(True)
        btn_translate = QPushButton("Translate Editor Cues...")
        tf.addWidget(QLabel("From:"))
        tf.addWidget(self.cmb_src_lang)
        tf.addWidget(QLabel("To:"))
        tf.addWidget(self.cmb_tgt_lang)
        tf.addWidget(self.chk_load_dual)
        tf.addWidget(btn_translate)
        layout.addWidget(tr_box)

        # Light Subtitle Editor
        ed_box = QGroupBox("Light Subtitle Editor (Clean / Upgrade / Fix Text & Timing)")
        el = QVBoxLayout(ed_box)
        ed_top = QHBoxLayout()
        btn_load_srt = QPushButton("Open .srt / .vtt / .sub...")
        btn_clean_ed = QPushButton("Clean && Upgrade Cues")
        btn_send_sync = QPushButton("Send to Auto-Sync")
        btn_apply_ed = QPushButton("Apply & Reload in Player")
        btn_export_ed = QPushButton("Export As...")
        ed_top.addWidget(btn_load_srt)
        ed_top.addWidget(btn_clean_ed)
        ed_top.addWidget(btn_send_sync)
        ed_top.addWidget(btn_apply_ed)
        ed_top.addWidget(btn_export_ed)
        ed_top.addStretch(1)
        el.addLayout(ed_top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Start (s)", "End (s)", "Text"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        el.addWidget(self.table, 1)
        layout.addWidget(ed_box, 1)

        self.btn_transcribe.clicked.connect(lambda: self._start_whisper("transcribe"))
        self.btn_whisper_en.clicked.connect(lambda: self._start_whisper("translate"))
        self.btn_live.clicked.connect(self._toggle_live)
        self.btn_cancel.clicked.connect(self._cancel_jobs)
        btn_translate.clicked.connect(self._start_translate)
        btn_load_srt.clicked.connect(self._load_subtitle_into_editor)
        btn_clean_ed.clicked.connect(self._clean_editor_cues)
        btn_send_sync.clicked.connect(self._send_editor_to_sync_tab)
        btn_apply_ed.clicked.connect(self._apply_editor_changes)
        btn_export_ed.clicked.connect(self._export_editor_subtitles)
        self.tabs.addTab(w, "AI Subtitles & Live")

    # ---------------- TAB 1: AUTO-SYNC & REPAIR ----------------

    def _build_sync_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        info = QLabel(
            "Automatically aligns out-of-sync subtitles to the video's speech audio using offline FFT cross-correlation "
            "and optional 23.976 / 24 / 25 fps drift correction. Also repairs overlaps, short cues, and line wrapping."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        src_box = QGroupBox("1. Subtitle Source to Align & Repair")
        sf = QVBoxLayout(src_box)
        src_btns = QHBoxLayout()
        btn_pick_sub = QPushButton("Load Subtitle File (.srt/.vtt/.sub/.smi/.ttml)...")
        btn_use_ed = QPushButton("Use Editor Cues")
        self.cmb_embedded_sub = QComboBox()
        self.cmb_embedded_sub.setMinimumWidth(220)
        btn_extract_emb = QPushButton("Use Embedded Track")
        src_btns.addWidget(btn_pick_sub)
        src_btns.addWidget(btn_use_ed)
        src_btns.addWidget(self.cmb_embedded_sub, 1)
        src_btns.addWidget(btn_extract_emb)
        sf.addLayout(src_btns)

        self.lbl_sync_source = QLabel("No subtitle loaded for sync yet.")
        sf.addWidget(self.lbl_sync_source)
        layout.addWidget(src_box)

        opt_box = QGroupBox("2. Analyze Audio Speech vs. Subtitles")
        of = QVBoxLayout(opt_box)
        row_o = QHBoxLayout()
        self.cmb_sync_window = QComboBox()
        for sec, label in ((30, "±30 sec"), (60, "±60 sec"), (120, "±120 sec"), (240, "±240 sec")):
            self.cmb_sync_window.addItem(label, float(sec))
        self.cmb_sync_window.setCurrentIndex(2)
        self.chk_sync_fps = QCheckBox("Detect FPS drift (23.976 / 24 / 25 fps)")
        self.chk_sync_fps.setChecked(True)
        self.chk_strip_hi = QCheckBox("Strip HI tags [music] / (sighs)")
        self.chk_strip_hi.setChecked(False)
        row_o.addWidget(QLabel("Max Search Window:"))
        row_o.addWidget(self.cmb_sync_window)
        row_o.addWidget(self.chk_sync_fps)
        row_o.addWidget(self.chk_strip_hi)
        row_o.addStretch(1)
        of.addLayout(row_o)

        act_row = QHBoxLayout()
        self.btn_analyze_sync = QPushButton("Analyze Audio & Find Sync")
        self.btn_cancel_sync = QPushButton("Cancel")
        act_row.addWidget(self.btn_analyze_sync)
        act_row.addWidget(self.btn_cancel_sync)
        act_row.addStretch(1)
        of.addLayout(act_row)

        self.sync_prog = QProgressBar()
        self.lbl_sync_prog = QLabel("Idle")
        of.addWidget(self.sync_prog)
        of.addWidget(self.lbl_sync_prog)
        layout.addWidget(opt_box)

        res_box = QGroupBox("3. Detected Offset & One-Click Fix")
        rf = QVBoxLayout(res_box)
        self.lbl_sync_result = QLabel("Run 'Analyze Audio & Find Sync' to measure offset and confidence.")
        self.lbl_sync_result.setWordWrap(True)
        rf.addWidget(self.lbl_sync_result)

        fix_btns = QHBoxLayout()
        self.btn_apply_live_delay = QPushButton("Apply Live Shift (sub-delay)")
        self.btn_apply_live_delay.setEnabled(False)
        self.btn_save_synced = QPushButton("Upgrade, Save .synced.srt & Load")
        self.btn_save_synced.setEnabled(False)
        btn_reset_delay = QPushButton("Reset Player Sub Delay (0 ms)")
        fix_btns.addWidget(self.btn_apply_live_delay)
        fix_btns.addWidget(self.btn_save_synced)
        fix_btns.addWidget(btn_reset_delay)
        fix_btns.addStretch(1)
        rf.addLayout(fix_btns)

        manual_row = QHBoxLayout()
        self.spn_manual_shift = QSpinBox()
        self.spn_manual_shift.setRange(-240000, 240000)
        self.spn_manual_shift.setSingleStep(50)
        self.spn_manual_shift.setSuffix(" ms")
        btn_apply_manual = QPushButton("Apply Manual Shift Live")
        btn_save_manual = QPushButton("Save Manual Shift to .synced.srt & Load")
        manual_row.addWidget(QLabel("Manual Fine-Tune:"))
        manual_row.addWidget(self.spn_manual_shift)
        manual_row.addWidget(btn_apply_manual)
        manual_row.addWidget(btn_save_manual)
        manual_row.addStretch(1)
        rf.addLayout(manual_row)
        layout.addWidget(res_box)
        layout.addStretch(1)

        btn_pick_sub.clicked.connect(self._pick_sync_subtitle_file)
        btn_use_ed.clicked.connect(self._send_editor_to_sync_tab)
        btn_extract_emb.clicked.connect(self._load_embedded_sub_for_sync)
        self.btn_analyze_sync.clicked.connect(self._start_auto_sync)
        self.btn_cancel_sync.clicked.connect(self._cancel_jobs)
        self.btn_apply_live_delay.clicked.connect(self._apply_detected_live_delay)
        self.btn_save_synced.clicked.connect(self._save_and_load_synced_srt)
        btn_reset_delay.clicked.connect(lambda: self.sub_delay_requested.emit(0.0))
        btn_apply_manual.clicked.connect(lambda: self.sub_delay_requested.emit(self.spn_manual_shift.value() / 1000.0))
        btn_save_manual.clicked.connect(self._save_manual_shifted_srt)
        self.tabs.addTab(w, "Auto-Sync & Repair")

    # ---------------- TAB 2: ONLINE SUBTITLE LIBRARIES ----------------

    def _build_online_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        note = QLabel(
            "Offline-first: RVL makes zero automatic network requests. Clicking a library opens your browser directly on "
            "the pre-filled movie search page, or use your own free OpenSubtitles.com API key below for in-app downloads."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("Movie / Show:"))
        self.edit_online_query = QLineEdit()
        self.edit_online_query.setPlaceholderText("e.g. Prisoners 2013 or Breaking Bad S01E01")
        q_row.addWidget(self.edit_online_query, 1)
        q_row.addWidget(QLabel("Language:"))
        self.cmb_online_lang = QComboBox()
        for iso2, iso3, label in SUBTITLE_LANGUAGES:
            self.cmb_online_lang.addItem(label, (iso2, iso3))
        pref_iso3 = getattr(self.config.ai, "preferred_online_lang", "eng")
        for i in range(self.cmb_online_lang.count()):
            if self.cmb_online_lang.itemData(i)[1] == pref_iso3:
                self.cmb_online_lang.setCurrentIndex(i)
                break
        q_row.addWidget(self.cmb_online_lang)
        layout.addLayout(q_row)

        # Free recommended libraries grid
        lib_box = QGroupBox("Recommended Free Subtitle Libraries (Open Search Page in Browser)")
        lg = QGridLayout(lib_box)
        for idx, lib in enumerate(FREE_SUBTITLE_LIBRARIES):
            r, c = divmod(idx, 2)
            btn = QPushButton(f"{lib.name}  [{lib.badge}]")
            btn.setToolTip(lib.description)
            btn.clicked.connect(lambda checked=False, _lib=lib: self._open_library_search(_lib))
            lbl = QLabel(lib.description)
            lbl.setWordWrap(True)
            cell = QVBoxLayout()
            cell.addWidget(btn)
            cell.addWidget(lbl)
            holder = QWidget()
            holder.setLayout(cell)
            lg.addWidget(holder, r, c)
        layout.addWidget(lib_box)

        # Safe local import for downloaded zip/srt
        imp_box = QGroupBox("Import Downloaded Subtitle (.zip / .srt / .vtt / .ass / .sub)")
        imp_row = QHBoxLayout(imp_box)
        btn_imp_sub = QPushButton("Import Downloaded File & Load into Player...")
        btn_imp_sub.clicked.connect(self._import_downloaded_sub_dialog)
        self.chk_auto_sync_after_imp = QCheckBox("Auto-open Sync tab after importing")
        self.chk_auto_sync_after_imp.setChecked(bool(getattr(self.config.ai, "auto_sync_imported_subs", True)))
        imp_row.addWidget(btn_imp_sub)
        imp_row.addWidget(self.chk_auto_sync_after_imp)
        imp_row.addStretch(1)
        layout.addWidget(imp_box)

        # Optional direct OpenSubtitles.com REST API v1 search
        api_box = QGroupBox("Direct In-App Download (Optional Free OpenSubtitles.com REST API)")
        al = QVBoxLayout(api_box)
        api_top = QHBoxLayout()
        self.lbl_api_state = QLabel("")
        btn_api_search = QPushButton("Search API")
        btn_api_dl = QPushButton("Download Selected & Load")
        self.btn_api_dl = btn_api_dl
        btn_api_dl.setEnabled(False)
        api_top.addWidget(self.lbl_api_state, 1)
        api_top.addWidget(btn_api_search)
        api_top.addWidget(btn_api_dl)
        al.addLayout(api_top)

        self.online_table = QTableWidget(0, 5)
        self.online_table.setHorizontalHeaderLabels(["Release / File", "Lang", "Downloads", "FPS", "Flags"])
        self.online_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.online_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.online_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.online_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.online_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.online_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.online_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        al.addWidget(self.online_table, 1)
        layout.addWidget(api_box, 1)

        btn_api_search.clicked.connect(self._search_opensubtitles_api)
        btn_api_dl.clicked.connect(self._download_selected_online_sub)
        self.tabs.addTab(w, "Online Libraries (Free)")

    # ---------------- HELPERS ----------------

    def _models_dir(self) -> Path:
        if self.config.ai.model_dir.strip():
            return Path(self.config.ai.model_dir.strip())
        return self.store.data_dir_for(self.config) / "models"

    def _refresh_status_banner(self) -> None:
        enabled = bool(getattr(self.config.ai, "enabled", True))
        w_ok = is_whisper_pack_available()
        n_ok = is_nllb_pack_available()
        mdir = self._models_dir()
        installed = [mid for mid in MODEL_CATALOG if is_model_installed(mdir, mid)]
        models_txt = ", ".join(installed) if installed else "none downloaded yet"
        self.lbl_status.setText(
            f"AI Subtitles: {'Enabled' if enabled else 'Disabled'} | "
            f"Whisper={'Ready' if w_ok else 'Missing'} | NLLB={'Ready' if n_ok else 'Missing'} | "
            f"Device={self.config.ai.device} | Installed models: {models_txt}"
        )
        has_key = bool(getattr(self.config.ai, "opensubtitles_api_key", "").strip())
        self.lbl_api_state.setText(
            "API key configured — ready for direct search/download."
            if has_key
            else "No API key set. Paste a free key from opensubtitles.com in Manage Models / API Key..."
        )

    def _on_media_changed(self, text: str) -> None:
        self.media_path = text.strip()
        self._update_parsed_query()

    def _update_parsed_query(self) -> None:
        media = self.edit_media.text().strip()
        if media:
            mq = parse_media_query(media)
            self.edit_online_query.setText(mq.query_str)

    def _browse_media(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Video / Audio File")
        if p:
            self.edit_media.setText(p)
            self._refresh_embedded_sub_tracks()

    def _refresh_embedded_sub_tracks(self) -> None:
        self.cmb_embedded_sub.clear()
        tracks = self.mpv_ctrl.get_prop("track-list", []) or []
        sub_idx = 0
        for t in tracks:
            if t.get("type") != "sub":
                continue
            if t.get("external"):
                continue
            codec = str(t.get("codec") or "")
            lang = str(t.get("lang") or "und")
            title = str(t.get("title") or "")
            label = f"#{sub_idx + 1} [{lang}] {codec}" + (f" — {title}" if title else "")
            self.cmb_embedded_sub.addItem(label, sub_idx)
            sub_idx += 1
        if self.cmb_embedded_sub.count() == 0:
            self.cmb_embedded_sub.addItem("No embedded subtitle tracks", -1)

    # ---------------- AI ACTIONS ----------------

    def _start_whisper(self, task: str) -> None:
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            QMessageBox.warning(self, "AI Subtitles", "Select a valid local video or audio file first.")
            return
        dur = float(self.mpv_ctrl.get_prop("duration", 0.0) or 0.0)
        self._segments.clear()
        self.table.setRowCount(0)
        worker = WhisperTranscribeWorker(
            media_path=media,
            models_dir=self._models_dir(),
            model_id=str(self.cmb_model.currentData()),
            device=str(self.cmb_device.currentData()),
            task=task,
            language=self.edit_lang.text().strip(),
            out_format=str(self.cmb_fmt.currentData()),
            total_duration=dur,
            cpu_threads=self.spn_threads.value(),
            beam_size=self.spn_beam.value(),
            initial_prompt=self.edit_prompt.text().strip(),
            auto_tidy=self.chk_auto_tidy.isChecked(),
        )
        self._active_worker = worker
        worker.signals.progress.connect(self._on_prog)
        worker.signals.segment_added.connect(self._append_segment_row)
        worker.signals.subtitle_saved.connect(self._on_sub_saved)
        worker.signals.finished.connect(self._on_whisper_done)
        QThreadPool.globalInstance().start(worker)

    def _toggle_live(self) -> None:
        if self._live_worker is not None:
            self._live_worker.cancel_event.set()
            self._live_worker = None
            self.btn_live.setText("Start Live Ahead-of-Playhead")
            return
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            QMessageBox.warning(self, "AI Subtitles", "Select a valid local video or audio file first.")
            return
        dur = float(self.mpv_ctrl.get_prop("duration", 60.0) or 60.0)
        worker = LiveAheadTranscriber(
            media_path=media,
            models_dir=self._models_dir(),
            model_id=str(self.cmb_model.currentData()),
            device=str(self.cmb_device.currentData()),
            get_playhead_fn=lambda: float(self.mpv_ctrl.get_prop("time-pos", 0.0) or 0.0),
            total_duration=dur,
            language=self.edit_lang.text().strip(),
            cpu_threads=self.spn_threads.value(),
            beam_size=min(5, self.spn_beam.value()),
            initial_prompt=self.edit_prompt.text().strip(),
            auto_tidy=self.chk_auto_tidy.isChecked(),
        )
        self._live_worker = worker
        self.btn_live.setText("Stop Live Transcription")
        worker.signals.progress.connect(self._on_prog)
        worker.signals.segment_added.connect(self._append_segment_row)
        worker.signals.subtitle_saved.connect(self._on_sub_saved)
        worker.signals.live_subtitle_updated.connect(self._on_live_sub_updated)
        worker.signals.finished.connect(self._on_live_done)
        QThreadPool.globalInstance().start(worker)

    def _cancel_jobs(self) -> None:
        if self._active_worker is not None:
            self._active_worker.cancel_event.set()
        if self._live_worker is not None:
            self._live_worker.cancel_event.set()
        if self._sync_worker is not None:
            self._sync_worker.cancel_event.set()
        if self._api_worker is not None:
            self._api_worker.cancel_event.set()

    def _on_prog(self, pct: int, msg: str) -> None:
        self.prog.setValue(pct)
        self.lbl_prog.setText(msg)

    def _append_segment_row(self, seg: SubtitleSegment) -> None:
        self._segments.append(seg)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(str(seg.index)))
        self.table.setItem(row, 1, QTableWidgetItem(f"{seg.start:.2f}"))
        self.table.setItem(row, 2, QTableWidgetItem(f"{seg.end:.2f}"))
        self.table.setItem(row, 3, QTableWidgetItem(seg.text))

    def _replace_editor_rows(self, segs: list[SubtitleSegment]) -> None:
        self._segments = list(segs)
        self.table.setRowCount(0)
        for s in segs:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(str(s.index)))
            self.table.setItem(row, 1, QTableWidgetItem(f"{s.start:.2f}"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{s.end:.2f}"))
            self.table.setItem(row, 3, QTableWidgetItem(s.text))

    def _on_sub_saved(self, path: str) -> None:
        self._last_sub_path = path
        if self.chk_auto_load.isChecked():
            self.subtitle_generated.emit(path, False)

    def _on_live_sub_updated(self, path: str) -> None:
        self._last_sub_path = path
        if self.chk_auto_load.isChecked():
            self.live_subtitle_updated.emit(path, False)

    def _on_whisper_done(self, ok: bool, msg: str) -> None:
        self._active_worker = None
        if ok:
            self.lbl_prog.setText(f"Saved: {msg}")
            self.job_completed.emit("AI Subtitles", msg)
        else:
            self.lbl_prog.setText(f"Error: {msg}")
            if msg != "Cancelled":
                QMessageBox.warning(self, "AI Subtitles", msg)

    def _on_live_done(self, ok: bool, msg: str) -> None:
        self._live_worker = None
        self.btn_live.setText("Start Live Ahead-of-Playhead")
        self.lbl_prog.setText(msg)

    def _collect_segments_from_table(self) -> list[SubtitleSegment]:
        out: list[SubtitleSegment] = []
        for r in range(self.table.rowCount()):
            try:
                start = float(self.table.item(r, 1).text())
                end = float(self.table.item(r, 2).text())
            except Exception:
                continue
            txt = self.table.item(r, 3).text() if self.table.item(r, 3) else ""
            out.append(SubtitleSegment(r + 1, max(0.0, start), max(start + 0.1, end), txt))
        return out

    def _editor_segments(self) -> list[SubtitleSegment]:
        segs = self._collect_segments_from_table()
        if not segs:
            self.lbl_prog.setText("There are no cues yet. Create subtitles or open a subtitle file first.")
        return segs

    def _clean_editor_cues(self) -> None:
        segs = self._editor_segments()
        if not segs:
            return
        cleaned, changes = upgrade_and_tidy_segments(
            segs,
            max_chars_per_line=42,
            max_lines=2,
            min_duration_sec=0.8,
            strip_hi_tags=self.chk_strip_hi.isChecked(),
            fix_overlaps=True,
        )
        self._replace_editor_rows(cleaned)
        self.lbl_prog.setText(f"Cleaned & upgraded {len(cleaned)} cues ({changes} adjustments).")

    def _start_translate(self) -> None:
        segs = self._collect_segments_from_table()
        if not segs:
            QMessageBox.information(self, "Translate", "Generate or open a subtitle file in the editor first.")
            return
        media = self.edit_media.text().strip() or self._last_sub_path or "subtitle.srt"
        tgt = str(self.cmb_tgt_lang.currentData())
        out_srt = str(Path(media).with_suffix(f".{tgt}.srt"))
        worker = OfflineTranslateWorker(
            segments=segs,
            out_srt_path=out_srt,
            models_dir=self._models_dir(),
            nllb_model_id=self.config.ai.nllb_model,
            src_lang=str(self.cmb_src_lang.currentData()),
            tgt_lang=tgt,
            device=str(self.cmb_device.currentData()),
        )
        self._active_worker = worker
        worker.signals.progress.connect(self._on_prog)
        worker.signals.finished.connect(self._on_translate_done)
        QThreadPool.globalInstance().start(worker)

    def _on_translate_done(self, ok: bool, msg: str) -> None:
        self._active_worker = None
        if ok:
            self.lbl_prog.setText(f"Translated: {msg}")
            self.subtitle_generated.emit(msg, self.chk_load_dual.isChecked())
            self.job_completed.emit("Subtitle Translation", msg)
        elif msg != "Cancelled":
            QMessageBox.warning(self, "Offline Translation", msg)

    def _load_subtitle_into_editor(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Open Subtitle",
            "",
            "Subtitles (*.srt *.vtt *.sub *.smi *.ttml *.dfxp);;All Files (*.*)",
        )
        if not p:
            return
        self._last_sub_path = p
        fps = float(self.mpv_ctrl.get_prop("container-fps") or 23.976)
        segs = load_subtitle_segments(p, fps=fps)
        self._replace_editor_rows(segs)
        self.lbl_prog.setText(f"Loaded {len(segs)} cues from {Path(p).name}")

    def _apply_editor_changes(self) -> None:
        segs = self._editor_segments()
        if not segs:
            return
        source = self._last_sub_path or self.edit_media.text().strip()
        if not source:
            self.lbl_prog.setText("Play a video first, or use Export As to save these cues.")
            return
        # Never over the opened file: it may be the user's own, and in another subtitle format.
        src = Path(source)
        target = str(src if src.name.lower().endswith(".edited.srt") else src.with_name(f"{src.stem}.edited.srt"))
        try:
            Path(target).write_text(segments_to_srt(segs), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Apply", f"RVL could not save next to the video:\n{exc.strerror}\n\nUse Export As to save somewhere else.")
            return
        self._last_sub_path = target
        self.subtitle_generated.emit(target, False)
        self.lbl_prog.setText(f"Applied {len(segs)} cues and saved them as {Path(target).name}")

    def _export_editor_subtitles(self) -> None:
        segs = self._editor_segments()
        if not segs:
            return
        out, _ = QFileDialog.getSaveFileName(self, "Export Subtitles", "subtitles.srt", "SRT (*.srt);;WebVTT (*.vtt)")
        if not out:
            return
        txt = segments_to_vtt(segs) if out.lower().endswith(".vtt") else segments_to_srt(segs)
        try:
            Path(out).write_text(txt, encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export", f"RVL could not save there:\n{exc.strerror}")
            return
        self.lbl_prog.setText(f"Exported: {out}")

    # ---------------- AUTO-SYNC ACTIONS ----------------

    def _set_sync_segments(self, segs: list[SubtitleSegment], label: str) -> None:
        self._sync_segments = list(segs)
        self._sync_source_label = label
        self._last_sync_result = None
        self.btn_apply_live_delay.setEnabled(False)
        self.btn_save_synced.setEnabled(False)
        self.lbl_sync_source.setText(f"Ready: {label} ({len(segs)} cues)")

    def _pick_sync_subtitle_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select Out-of-Sync Subtitle File",
            "",
            "Subtitles (*.srt *.vtt *.sub *.smi *.ttml *.dfxp);;All Files (*.*)",
        )
        if not p:
            return
        fps = float(self.mpv_ctrl.get_prop("container-fps") or 23.976)
        segs = load_subtitle_segments(p, fps=fps)
        if not segs:
            QMessageBox.warning(self, "Auto-Sync", "No readable subtitle cues found in that file.")
            return
        self._last_sub_path = p
        self._set_sync_segments(segs, Path(p).name)

    def _send_editor_to_sync_tab(self) -> None:
        segs = self._collect_segments_from_table()
        if not segs:
            QMessageBox.information(self, "Auto-Sync", "Open or generate subtitle cues in the editor first.")
            return
        self._set_sync_segments(segs, "Editor cues")
        self.tabs.setCurrentIndex(1)

    def _load_embedded_sub_for_sync(self) -> None:
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            QMessageBox.warning(self, "Auto-Sync", "Select a local media file first.")
            return
        sub_idx = int(self.cmb_embedded_sub.currentData() if self.cmb_embedded_sub.currentData() is not None else -1)
        if sub_idx < 0:
            QMessageBox.information(self, "Auto-Sync", "No embedded subtitle track available in this file.")
            return
        segs = extract_embedded_subtitle_segments(media, sub_stream_index=sub_idx)
        if not segs:
            QMessageBox.warning(
                self,
                "Auto-Sync",
                "Could not extract text cues (image-based PGS/VobSub tracks cannot be text-realigned — adjust live sub-delay instead).",
            )
            return
        self._set_sync_segments(segs, f"Embedded track #{sub_idx + 1}")

    def _start_auto_sync(self) -> None:
        media = self.edit_media.text().strip()
        if not media or not Path(media).is_file():
            QMessageBox.warning(self, "Auto-Sync", "Select a valid local video or audio file first.")
            return
        if not self._sync_segments:
            QMessageBox.information(self, "Auto-Sync", "Load a subtitle file, editor cues, or embedded track first.")
            return
        worker = SubtitleAutoSyncWorker(
            media_path=media,
            segments=self._sync_segments,
            max_offset_sec=float(self.cmb_sync_window.currentData()),
            try_fps_ratios=self.chk_sync_fps.isChecked(),
        )
        self._sync_worker = worker
        self.btn_analyze_sync.setEnabled(False)
        worker.signals.progress.connect(lambda pct, msg: (self.sync_prog.setValue(pct), self.lbl_sync_prog.setText(msg)))
        worker.signals.finished.connect(self._on_auto_sync_done)
        QThreadPool.globalInstance().start(worker)

    def _on_auto_sync_done(self, ok: bool, payload: object) -> None:
        self._sync_worker = None
        self.btn_analyze_sync.setEnabled(True)
        if not ok:
            msg = str(payload)
            self.lbl_sync_prog.setText(msg)
            if msg != "Cancelled":
                QMessageBox.warning(self, "Auto-Sync", msg)
            return
        res = payload
        assert isinstance(res, SyncResult)
        self._last_sync_result = res
        self.spn_manual_shift.setValue(res.offset_ms)
        self.btn_apply_live_delay.setEnabled(True)
        self.btn_save_synced.setEnabled(True)
        self.lbl_sync_result.setText(
            f"Detected Shift: {res.offset_ms:+d} ms ({res.offset_sec:+.3f} s) | "
            f"FPS Drift: {res.drift_label} | "
            f"Confidence: {res.confidence_pct:.0f}% ({res.quality_label}, z={res.peak_zscore:.1f}) | "
            f"Analyzed {res.audio_duration_sec:.0f}s audio & {res.cue_count} cues"
        )

    def _apply_detected_live_delay(self) -> None:
        if self._last_sync_result is None:
            return
        self.sub_delay_requested.emit(self._last_sync_result.offset_sec)
        self.lbl_sync_prog.setText(f"Applied live sub-delay: {self._last_sync_result.offset_ms:+d} ms")

    def _media_for_saving(self) -> str:
        media = self.edit_media.text().strip()
        if not media:
            QMessageBox.information(self, "Auto-Sync", "Choose the video these subtitles belong to first.")
        return media

    def _save_synced(self, segs: list[SubtitleSegment], media: str) -> Path | None:
        try:
            return save_synced_srt(segs, media, lang_tag="synced")
        except OSError as exc:
            QMessageBox.warning(self, "Auto-Sync", f"RVL could not save next to the video:\n{exc.strerror}")
            return None

    def _save_and_load_synced_srt(self) -> None:
        if self._last_sync_result is None or not self._sync_segments:
            return
        media = self._media_for_saving()
        if not media:
            return
        shifted = shift_and_scale_segments(
            self._sync_segments,
            offset_sec=self._last_sync_result.offset_sec,
            scale=self._last_sync_result.drift_scale,
        )
        upgraded, changes = upgrade_and_tidy_segments(
            shifted,
            max_chars_per_line=42,
            max_lines=2,
            min_duration_sec=0.8,
            strip_hi_tags=self.chk_strip_hi.isChecked(),
            fix_overlaps=True,
        )
        out = self._save_synced(upgraded, media)
        if out is None:
            return
        self._last_sub_path = str(out)
        self._replace_editor_rows(upgraded)
        self.sub_delay_requested.emit(0.0)
        self.subtitle_generated.emit(str(out), False)
        self.lbl_sync_prog.setText(f"Saved & loaded {out.name} ({changes} cue upgrades applied).")
        self.job_completed.emit("Subtitle Auto-Sync", str(out))

    def _save_manual_shifted_srt(self) -> None:
        if not self._sync_segments:
            QMessageBox.information(self, "Auto-Sync", "Load a subtitle file or cues first.")
            return
        media = self._media_for_saving()
        if not media:
            return
        offset_sec = self.spn_manual_shift.value() / 1000.0
        shifted = shift_and_scale_segments(self._sync_segments, offset_sec=offset_sec, scale=1.0)
        upgraded, changes = upgrade_and_tidy_segments(
            shifted,
            strip_hi_tags=self.chk_strip_hi.isChecked(),
            fix_overlaps=True,
        )
        out = self._save_synced(upgraded, media)
        if out is None:
            return
        self._replace_editor_rows(upgraded)
        self.sub_delay_requested.emit(0.0)
        self.subtitle_generated.emit(str(out), False)
        self.lbl_sync_prog.setText(f"Saved manual shift {self.spn_manual_shift.value():+d} ms to {out.name} ({changes} cleanups).")

    # ---------------- ONLINE LIBRARY ACTIONS ----------------

    def _open_library_search(self, lib) -> None:
        query = self.edit_online_query.text().strip()
        if not query:
            QMessageBox.information(self, "Online Subtitles", "Enter a movie or show title to search.")
            return
        iso2, iso3 = self.cmb_online_lang.currentData()
        url = build_library_url(lib, query, lang_iso2=iso2, lang_iso3=iso3)
        QDesktopServices.openUrl(QUrl(url))

    def _import_downloaded_sub_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select Downloaded Subtitle or Zip Archive",
            "",
            "Subtitles & Zip (*.zip *.srt *.vtt *.ass *.ssa *.sub *.smi *.ttml *.dfxp);;All Files (*.*)",
        )
        if not p:
            return
        media = self.edit_media.text().strip()
        _iso2, iso3 = self.cmb_online_lang.currentData()
        try:
            out_path = import_downloaded_subtitle(p, media_path=media, lang_iso3=iso3)
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))
            return

        self._last_sub_path = str(out_path)
        self.subtitle_generated.emit(str(out_path), False)
        self.job_completed.emit("Subtitle Imported", str(out_path))

        # Load cues for quick editing / auto-sync handoff
        if out_path.suffix.lower() in (".srt", ".vtt", ".sub", ".smi", ".ttml", ".dfxp"):
            fps = float(self.mpv_ctrl.get_prop("container-fps") or 23.976)
            segs = load_subtitle_segments(out_path, fps=fps)
            if segs:
                self._replace_editor_rows(segs)
                self._set_sync_segments(segs, out_path.name)
                if self.chk_auto_sync_after_imp.isChecked() and media and Path(media).is_file():
                    self.tabs.setCurrentIndex(1)
                    self.lbl_sync_prog.setText(f"Imported {out_path.name}. Click 'Analyze Audio & Find Sync' to verify timing.")

    def _search_opensubtitles_api(self) -> None:
        api_key = getattr(self.config.ai, "opensubtitles_api_key", "").strip()
        if not api_key:
            QMessageBox.information(
                self,
                "OpenSubtitles API Key",
                "Enter your free OpenSubtitles.com API key in Manage Models / API Key... (Preferences -> AI Pack), "
                "or use the one-click browser library buttons above.",
            )
            return
        query = self.edit_online_query.text().strip()
        media = self.edit_media.text().strip()
        mq = parse_media_query(media) if media else None
        movie_hash = compute_opensubtitles_hash(media) if media and Path(media).is_file() else None
        iso2, _iso3 = self.cmb_online_lang.currentData()

        self.online_table.setRowCount(0)
        self._online_results.clear()
        self.btn_api_dl.setEnabled(False)
        self.lbl_api_state.setText("Searching OpenSubtitles.com...")
        worker = OpenSubtitlesSearchWorker(
            api_key=api_key,
            query=query,
            lang_iso2=iso2,
            movie_hash=movie_hash,
            season=mq.season if mq else None,
            episode=mq.episode if mq else None,
        )
        self._api_worker = worker
        worker.signals.finished.connect(self._on_api_search_done)
        QThreadPool.globalInstance().start(worker)

    def _on_api_search_done(self, ok: bool, payload: object) -> None:
        self._api_worker = None
        if not ok:
            self.lbl_api_state.setText(f"Search failed: {payload}")
            QMessageBox.warning(self, "OpenSubtitles API", str(payload))
            return
        results = list(payload)  # type: ignore[arg-type]
        self._online_results = results
        self.online_table.setRowCount(0)
        for res in results:
            row = self.online_table.rowCount()
            self.online_table.insertRow(row)
            flags = []
            if res.from_trusted:
                flags.append("Trusted")
            if res.hearing_impaired:
                flags.append("HI")
            self.online_table.setItem(row, 0, QTableWidgetItem(res.release or res.file_name))
            self.online_table.setItem(row, 1, QTableWidgetItem(res.language))
            self.online_table.setItem(row, 2, QTableWidgetItem(str(res.download_count)))
            self.online_table.setItem(row, 3, QTableWidgetItem(f"{res.fps:.3f}" if res.fps else "-"))
            self.online_table.setItem(row, 4, QTableWidgetItem(", ".join(flags) or "-"))
        self.btn_api_dl.setEnabled(len(results) > 0)
        self.lbl_api_state.setText(f"Found {len(results)} result(s).")

    def _download_selected_online_sub(self) -> None:
        row = self.online_table.currentRow()
        if row < 0 or row >= len(self._online_results):
            QMessageBox.information(self, "OpenSubtitles API", "Select a subtitle row first.")
            return
        api_key = getattr(self.config.ai, "opensubtitles_api_key", "").strip()
        chosen = self._online_results[row]
        _iso2, iso3 = self.cmb_online_lang.currentData()
        self.lbl_api_state.setText(f"Downloading {chosen.file_name}...")
        self.btn_api_dl.setEnabled(False)
        worker = OpenSubtitlesDownloadWorker(
            api_key=api_key,
            file_id=chosen.file_id,
            media_path=self.edit_media.text().strip(),
            lang_iso3=iso3,
        )
        self._api_worker = worker
        worker.signals.finished.connect(self._on_api_download_done)
        QThreadPool.globalInstance().start(worker)

    def _on_api_download_done(self, ok: bool, payload: object) -> None:
        self._api_worker = None
        self.btn_api_dl.setEnabled(bool(self._online_results))
        if not ok:
            self.lbl_api_state.setText(f"Download failed: {payload}")
            QMessageBox.warning(self, "OpenSubtitles API", str(payload))
            return
        out_path = str(payload)
        self._last_sub_path = out_path
        self.lbl_api_state.setText(f"Saved & loaded: {Path(out_path).name}")
        self.subtitle_generated.emit(out_path, False)
        self.job_completed.emit("Subtitle Downloaded", out_path)
        segs = load_subtitle_segments(out_path)
        if segs:
            self._replace_editor_rows(segs)
            self._set_sync_segments(segs, Path(out_path).name)
            if self.chk_auto_sync_after_imp.isChecked() and self.edit_media.text().strip():
                self.tabs.setCurrentIndex(1)
