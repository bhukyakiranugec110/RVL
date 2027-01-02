"""Defaults: how RVL opens, plays, looks and reacts, plus saved setups. Every change is used and saved at once."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from rvl.ai.online_subtitles import SUBTITLE_LANGUAGES
from rvl.config.settings import (
    BUILTIN_VIDEO_COLOR_PROFILES,
    RESET_AREAS,
    SETUP_PARTS,
    apply_audio_profile_to_config,
    clean_setup_name,
    pick_video_look,
)
from rvl.config.video_looks import AUTO_LOOK_TEXT, NO_EFFECTS
from rvl.engine.option_mapper import BUILTIN_EQ_PRESETS_20
from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.defaults_choices import (
    BACKDROP_CHOICES,
    END_CHOICES,
    RESUME_CHOICES,
    SKIP_CHOICES,
    VIEW_CHOICES,
    VOLUME_CHOICES,
    WINDOW_CHOICES,
    end_choice,
    window_choice,
)
from rvl.ui.frost import mark_frosted, paint_frosted_window
from rvl.ui.tokens import (
    ACCENT_PRESETS,
    APPEARANCE_PRESET_LABELS,
    VideoStyleTokens,
    accent_ink,
    palette_accent,
    ui_font,
)
from rvl.ui.palette_dots import PaletteDots
from rvl.ui.window_fit import _ScrollGuard, fit_to_screen

PAGES: tuple[str, ...] = ("Opening RVL", "Playing", "Look", "Picture & sound", "Controls", "My setups", "Reset")

_AUTO_LOOK = "@auto"  # in the Video profile list: let RVL choose


class DefaultsDialog(QDialog):
    """One window for everything RVL remembers. ``owner`` is the player window, which applies the changes."""

    def __init__(self, owner: Any, *, tokens: VideoStyleTokens, page: int = 0) -> None:
        super().__init__(owner)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        mark_frosted(self)
        self.setWindowTitle("RVL Defaults")
        self.owner = owner
        self.config = owner.config
        self._tokens = tokens
        self._drag_offset = None
        self._loading = False
        self._refreshers: list[Callable[[], None]] = []
        self._look_timer = QTimer(self)  # one restyle per burst of slider steps, not one per step
        self._look_timer.setSingleShot(True)
        self._look_timer.setInterval(160)
        self._look_timer.timeout.connect(lambda: self.owner._apply_look_choices())

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 12)
        root.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel("Defaults")
        title.setObjectName("DefTitle")
        title.setFont(ui_font(16, QFont.Weight.DemiBold))
        head.addWidget(title)
        sub = QLabel("Changes are saved as you make them")
        sub.setObjectName("DefHint")
        head.addWidget(sub, 1, Qt.AlignmentFlag.AlignVCenter)
        self.btn_close = QPushButton("\u2715")
        self.btn_close.setObjectName("DefClose")
        self.btn_close.setFixedSize(30, 26)
        self.btn_close.setToolTip("Close")
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_close)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        rail = QVBoxLayout()
        rail.setSpacing(4)
        self._rail = QButtonGroup(self)
        self._rail.setExclusive(True)
        for i, name in enumerate(PAGES):
            b = QPushButton(name.replace("&", "&&"))
            b.setObjectName("DefNav")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setMinimumWidth(150)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._rail.addButton(b, i)
            rail.addWidget(b)
        rail.addStretch(1)
        body.addLayout(rail)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(foot)

        # Each page is made when it is first shown, so the window opens, and changes its colours, faster.
        self._builders: dict[int, Callable[[], None]] = dict(
            enumerate(
                (
                    self._page_opening,
                    self._page_playing,
                    self._page_look,
                    self._page_sound,
                    self._page_controls,
                    self._page_setups,
                    self._page_reset,
                )
            )
        )
        for _ in PAGES:
            self._new_page()
        self._rail.idClicked.connect(self.show_page)
        self.resize(820, 600)
        self.apply_video_tokens(tokens)
        self.refresh()
        self.show_page(page)

    # ---------------- building blocks ----------------

    def _new_page(self) -> None:
        area = QScrollArea()
        area.setObjectName("DefScroll")
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.viewport().setAutoFillBackground(False)
        page = QWidget()
        page.setObjectName("DefPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(8)
        area.setWidget(page)
        page.setAutoFillBackground(False)
        self.stack.addWidget(area)

    def _build_page(self, index: int) -> None:
        build = self._builders.pop(index, None)
        if build is None:
            return
        area = self.stack.widget(index)
        self._guard = _ScrollGuard(area)
        self._page = area.widget().layout()
        known = len(self._refreshers)
        build()
        self._page.addStretch(1)
        for load in self._refreshers[known:]:
            load()

    def _row(self, title: str, hint: str, control: QWidget) -> QFrame:
        card = QFrame()
        card.setObjectName("DefRow")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("DefRowTitle")
        text.addWidget(t)
        if hint:
            h = QLabel(hint)
            h.setObjectName("DefHint")
            h.setWordWrap(True)
            text.addWidget(h)
        lay.addLayout(text, 1)
        control.setAccessibleName(title)
        lay.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self._page.addWidget(card)
        return card

    def _combo(
        self, title: str, hint: str, items: Callable[[], list[tuple[Any, str]]], get: Callable[[], Any], put: Callable[[Any], None]
    ) -> QComboBox:
        cmb = QComboBox()
        cmb.setMinimumWidth(230)
        cmb.setMaximumWidth(280)
        cmb.installEventFilter(self._guard)

        def load() -> None:
            cmb.blockSignals(True)
            cmb.clear()
            for value, label in items():
                cmb.addItem(label, value)
            cur = get()
            idx = next((i for i in range(cmb.count()) if cmb.itemData(i) == cur), -1)
            if idx < 0:  # a value set elsewhere that is not in the list: show it instead of a wrong choice
                cmb.addItem(str(cur), cur)
                idx = cmb.count() - 1
            cmb.setCurrentIndex(idx)
            cmb.blockSignals(False)

        cmb.activated.connect(lambda i: put(cmb.itemData(i)))
        self._refreshers.append(load)
        self._row(title, hint, cmb)
        return cmb

    def _switch(self, title: str, hint: str, get: Callable[[], bool], put: Callable[[bool], None]) -> QCheckBox:
        from rvl.ui.ios_effects_sheet import _IosToggleSwitch

        sw = _IosToggleSwitch("")
        sw.setFixedWidth(50)
        sw.setAutoDefault(False)

        def load() -> None:
            sw.blockSignals(True)
            sw.setChecked(bool(get()))
            sw.blockSignals(False)
            sw._knob_pos = 1.0 if sw.isChecked() else 0.0
            sw.update()

        sw.clicked.connect(lambda checked: put(bool(checked)))
        self._refreshers.append(load)
        self._row(title, hint, sw)
        return sw

    def _button(self, title: str, hint: str, text: str, run: Callable[[], None]) -> QPushButton:
        b = QPushButton(text)
        b.setMinimumWidth(130)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _c=False: run())
        self._row(title, hint, b)
        return b

    def _set(self, section: str, key: str, value: Any) -> None:
        setattr(getattr(self.config, section), key, value)
        self._save()

    def _save(self, *, live: bool = False) -> None:
        """Keep the change; ``live`` also sends picture, sound and subtitle settings to the player."""
        if live:
            self.owner._on_live_config_updated()
            self.owner._refresh_open_effects()
        else:
            self.owner.store.save(self.config)
            self.owner._sync_ui_from_config()

    # ---------------- pages ----------------

    def _page_opening(self) -> None:
        ic = lambda: self.config.interface  # noqa: E731 - read again each time: a reset replaces values
        self._combo("Window", "How big RVL is when it opens.", lambda: list(WINDOW_CHOICES), lambda: window_choice(ic()), self._put_window)
        self._combo(
            "First screen", "What you see when you open RVL without picking a file.",
            lambda: list(VIEW_CHOICES), lambda: ic().start_view, lambda v: self._set("interface", "start_view", v),
        )
        self._combo(
            "Settings", "Pick one of your setups to start with it every time, whatever you changed before.",
            lambda: [("", "The way I left them"), *((n, n) for n in ic().setups)],
            lambda: ic().start_setup, lambda v: self._set("interface", "start_setup", v),
        )
        self._combo(
            "Volume", "How loud RVL is when it opens.",
            lambda: [(-1, "Same as last time"), *((v, f"Always {v}%") for v in (20, 30, 40, 50, 60, 70, 80, 90, 100))],
            lambda: self.config.audio.start_volume, lambda v: self._set("audio", "start_volume", int(v)),
        )
        self._combo(
            "Speed", "The playback speed RVL opens with.",
            lambda: [(v, "Normal" if v == 1.0 else f"{v:g}x") for v in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)],
            lambda: ic().start_speed, self._put_speed,
        )
        self._switch(
            "Keep one RVL window", "A file you open plays in the RVL that is already open. Used the next time RVL starts.",
            lambda: ic().single_instance_mode == "reuse", self._put_single,
        )
        self._switch(
            "Look for updates", "Checks GitHub for a new RVL version when RVL opens.",
            lambda: ic().auto_check_updates, lambda v: self._set("interface", "auto_check_updates", v),
        )
        self._button(
            "Default player", "Open your videos and music in RVL when you double-click them.",
            "Choose...", lambda: self.owner.open_default_player_dialog(from_startup=False),
        )

    def _page_playing(self) -> None:
        cfg = self.config
        self._combo(
            "Videos you stopped earlier", "", lambda: list(RESUME_CHOICES),
            lambda: cfg.interface.resume_playback, lambda v: self._set("interface", "resume_playback", v),
        )
        self._combo("When something ends", "", lambda: list(END_CHOICES), lambda: end_choice(cfg), self._put_end)
        self._switch("Shuffle", "Play lists in a mixed order.", lambda: cfg.playlist.shuffle, self._put_shuffle)
        self._combo(
            "Audio language", "Used when a video has more than one. Starts with the next video.",
            lambda: self._languages("Whatever the video starts with", cfg.audio.preferred_audio_langs),
            lambda: tuple(cfg.audio.preferred_audio_langs), lambda v: self._put_langs("audio", "preferred_audio_langs", v),
        )
        self._switch("Show subtitles", "", lambda: cfg.subtitles.visibility, self._put_subs)
        self._combo(
            "Subtitle language", "Used when a video has more than one. Starts with the next video.",
            lambda: self._languages("Whatever the video starts with", cfg.subtitles.preferred_sub_langs),
            lambda: tuple(cfg.subtitles.preferred_sub_langs), lambda v: self._put_langs("subtitles", "preferred_sub_langs", v),
        )
        self._switch(
            "Remember changes for each video", "Crop, subtitle choice, delays and similar come back when you open that video again.",
            lambda: cfg.video.per_file_settings_enabled, lambda v: self._set("video", "per_file_settings_enabled", v),
        )
        self._switch(
            "Keep the screen on", "The screen does not turn off while something is playing.",
            lambda: cfg.interface.inhibit_sleep, lambda v: self._set("interface", "inhibit_sleep", v),
        )

    def _page_look(self) -> None:
        ic = self.config.interface
        self._combo(
            "App style", "RVL stays in the style you pick.", lambda: [("windows", "Windows"), ("ios", "iOS")],
            lambda: ic.app_style, lambda v: self.owner._set_app_style(v),
        )
        self._combo(
            "Window backdrop", "The material behind RVL's windows and menus.", lambda: list(BACKDROP_CHOICES),
            lambda: ic.win11_backdrop, lambda v: self.owner._choose_window_backdrop(v),
        )
        self.palette_dots = PaletteDots()
        self.palette_dots.chosen.connect(lambda pid: self.owner._set_color_palette(pid))
        self._refreshers.append(lambda: self.palette_dots.set_current(ic.color_palette))
        self._row("Color palette", "Changes the whole look with one click.", self.palette_dots)
        self._row("Highlight color", "Sliders, selected items and buttons. Your own pick stays when you change the palette.", self._swatches())
        self.sld_glass = QSlider(Qt.Orientation.Horizontal)
        self.sld_glass.setRange(0, 100)
        self.sld_glass.setPageStep(10)
        self.sld_glass.setFixedWidth(150)
        self.sld_glass.setAccessibleName("Glass")
        self.sld_glass.installEventFilter(self._guard)
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        for w in (QLabel("Clear"), self.sld_glass, QLabel("Solid")):
            lay.addWidget(w)
        self._row("Glass", "How much you can see through RVL's panels.", box)
        self.sld_glass.valueChanged.connect(self._put_glass)
        self._refreshers.append(self._load_glass)
        self._combo(
            "Background colors", "The color glow on the home and music screens.",
            lambda: [(k, n.split(" (")[0]) for k, n in APPEARANCE_PRESET_LABELS],
            lambda: ic.appearance_preset, lambda v: self.owner._set_appearance_preset(v),
        )
        self._switch(
            "Solid panels", "No see-through at all: easiest to read and lightest on the battery.",
            lambda: ic.reduce_transparency, lambda _v: self.owner._toggle_reduce_transparency(),
        )
        self._switch("Less movement", "Turns off moving backgrounds and slides.", lambda: ic.reduce_motion, lambda _v: self.owner._toggle_reduce_motion())

    def _page_sound(self) -> None:
        cfg = self.config
        self._combo(
            "Video profile", "Automatic gives movies, series, anime and short videos each their own colors. None removes every video effect.",
            lambda: [
                (_AUTO_LOOK, AUTO_LOOK_TEXT),
                ("", "Keep my last one"),
                *((n, n) for n in dict.fromkeys([NO_EFFECTS, *cfg.video.saved_looks, *BUILTIN_VIDEO_COLOR_PROFILES])),
            ],
            lambda: _AUTO_LOOK if cfg.video.auto_look else cfg.video.default_color_profile, self._put_color,
        )
        self._combo("Sound", "Which equalizer and effects RVL uses.", self._sound_choices, self._sound_choice, self._put_sound)
        for title, key in (("Movies", "movie_audio_profile"), ("Music", "music_audio_profile"), ("Other videos", "regular_audio_profile")):
            cmb = self._combo(
                f"Sound for {title.lower()}", "Used while Sound is set to automatic.",
                lambda: [(n, n) for n in self._profile_names()],
                lambda k=key: getattr(cfg.audio, k), lambda v, k=key: self._put_auto_sound(k, v),
            )
            self._refreshers.append(lambda c=cmb: c.setEnabled(self._sound_choice() == ("auto", "")))
        self._button("More picture and sound", "HDR, upscaling, equalizer, surround and the rest.", "Open effects", lambda: self.owner.open_effects_dialog(0))

    def _page_controls(self) -> None:
        ic = self.config.interface
        self._combo(
            "Skip length", "Left and right arrow keys and the skip buttons.",
            lambda: [(v, f"{v} seconds") for v in SKIP_CHOICES], lambda: ic.skip_seconds, lambda v: self.owner._set_skip_seconds(int(v)),
        )
        self._combo(
            "Volume step", "Up and down arrow keys and the mouse wheel.",
            lambda: [(v, f"{v}%") for v in VOLUME_CHOICES], lambda: ic.volume_step, lambda v: self._set("interface", "volume_step", int(v)),
        )
        self._combo(
            "Hide the controls after", "In full screen, when the mouse is still.",
            lambda: [(v, f"{v / 1000:g} seconds") for v in (1000, 1400, 2000, 3000, 5000, 8000)],
            lambda: ic.auto_hide_cursor_ms, lambda v: self._set("interface", "auto_hide_cursor_ms", int(v)),
        )
        self._switch("Touch mode", "Bigger buttons, with swipe, tap and pinch.", lambda: ic.touch_mode, lambda _v: self.owner.toggle_touch_mode())
        self._button("Keyboard shortcuts", "Change any key.", "Change...", lambda: self.owner.open_preferences_page("Hotkeys"))
        self._button("Mouse buttons and wheel", "Choose what each click and the wheel do.", "Change...", lambda: self.owner.open_preferences_page("Mouse Map"))

    def _page_setups(self) -> None:
        intro = QLabel(
            "A setup is a saved copy of your settings. Make one for movies, one for music, one for late at night, "
            "and switch with one click here or in the Defaults menu."
        )
        intro.setObjectName("DefHint")
        intro.setWordWrap(True)
        self._page.addWidget(intro)
        card = QFrame()
        card.setObjectName("DefRow")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        line = QHBoxLayout()
        self.edit_setup = QLineEdit()
        self.edit_setup.setPlaceholderText("Name, for example Movie night")
        self.edit_setup.setMaxLength(40)
        self.edit_setup.returnPressed.connect(self._save_setup)
        self.btn_save_setup = QPushButton("Save current settings")
        self.btn_save_setup.setAutoDefault(False)
        self.btn_save_setup.clicked.connect(self._save_setup)
        line.addWidget(self.edit_setup, 1)
        line.addWidget(self.btn_save_setup)
        lay.addLayout(line)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        self._part_checks: dict[str, QCheckBox] = {}
        for i, (part, label) in enumerate(SETUP_PARTS):
            chk = QCheckBox(label)
            chk.setChecked(True)
            self._part_checks[part] = chk
            grid.addWidget(chk, i // 2, i % 2)
        lay.addLayout(grid)
        self._page.addWidget(card)
        self._setup_list = QVBoxLayout()
        self._setup_list.setSpacing(8)
        self._page.addLayout(self._setup_list)
        self._refreshers.append(self._load_setups)

    def _page_reset(self) -> None:
        intro = QLabel("Put one part of RVL back to how it was when new. Your files, library and history are never touched.")
        intro.setObjectName("DefHint")
        intro.setWordWrap(True)
        self._page.addWidget(intro)
        for area, title, hint in RESET_AREAS:
            self._button(title, hint, "Reset", lambda a=area, t=title: self._ask_reset(a, t))
        self._button("Everything above", "All of these at once. Your saved setups stay.", "Reset all", lambda: self._ask_reset("all", "everything"))

    # ---------------- choices that need more than one setting ----------------

    def _put_window(self, choice: str) -> None:
        self.owner._set_window_choice(choice)

    def _put_speed(self, value: float) -> None:
        self.config.interface.start_speed = float(value)
        self.owner._set_speed(float(value))
        self._save()

    def _put_single(self, on: bool) -> None:
        self.config.interface.single_instance = on
        self._set("interface", "single_instance_mode", "reuse" if on else "new_window")

    def _put_end(self, choice: str) -> None:
        self.owner._set_end_choice(choice)

    def _put_shuffle(self, on: bool) -> None:
        self.owner._set_shuffle_state(on)

    def _put_subs(self, on: bool) -> None:
        self.config.subtitles.visibility = on
        self._save(live=True)

    def _languages(self, first: str, current: list[str]) -> list[tuple[Any, str]]:
        out: list[tuple[Any, str]] = [((), first)]
        cur = tuple(current)
        for iso2, iso3, label in SUBTITLE_LANGUAGES:
            if iso2 == "all":
                continue
            mine = cur if cur and cur[0].lower() in (iso2, iso3) else (iso3, iso2)
            out.append((mine, label))
        if cur and all(v != cur for v, _l in out):
            out.append((cur, ", ".join(cur)))
        return out

    def _put_langs(self, section: str, key: str, value: Any) -> None:
        setattr(getattr(self.config, section), key, list(value))
        self._save(live=True)

    def _put_color(self, name: str) -> None:
        v = self.config.video
        v.auto_look = name == _AUTO_LOOK
        v.default_color_profile = "" if v.auto_look else name
        if v.default_color_profile:
            pick_video_look(v, name)
        self._save(live=True)

    def _profile_names(self) -> list[str]:
        return list(dict.fromkeys([*self.config.audio.custom_audio_profiles, *BUILTIN_EQ_PRESETS_20]))

    def _sound_choices(self) -> list[tuple[Any, str]]:
        return [
            (("auto", ""), "Automatic: fits what is playing"),
            (("last", ""), "Keep my last one"),
            *((("name", n), f"Always {n}") for n in self._profile_names()),
        ]

    def _sound_choice(self) -> tuple[str, str]:
        a = self.config.audio
        if a.content_auto_mode:
            return ("auto", "")
        if a.default_audio_profile and (a.start_profile_always or not a.user_tuned):
            return ("name", a.default_audio_profile)
        return ("last", "")

    def _put_sound(self, value: Any) -> None:
        kind, name = value
        a = self.config.audio
        a.content_auto_mode = kind == "auto"
        a.start_profile_always = kind == "name"
        a.user_tuned = kind == "last"
        if kind == "name":
            a.default_audio_profile = name
            apply_audio_profile_to_config(a, name)
        self._save(live=True)
        self.refresh()

    def _put_auto_sound(self, key: str, name: str) -> None:
        setattr(self.config.audio, key, name)
        self.owner._last_classified_key = ""  # pick the sound for the current file again
        self.owner._maybe_apply_smart_content_profile()
        self._save(live=True)

    # ---------------- look ----------------

    def _swatches(self) -> QWidget:
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self._swatch: dict[str, QPushButton] = {}
        for i, (name, value) in enumerate((*ACCENT_PRESETS, ("Your own color...", "custom"))):
            b = QPushButton({"custom": "+", "windows": "W"}.get(value, ""))
            b.setFixedSize(30, 30)
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setToolTip(name)
            b.setAccessibleName(name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, v=value: self._pick_custom() if v == "custom" else self._put_accent(v))
            self._swatch[value] = b
            grid.addWidget(b, i // 6, i % 6)
        self.btn_palette_color = QPushButton("Use the palette's color")
        self.btn_palette_color.setObjectName("DefSmall")
        self.btn_palette_color.setAutoDefault(False)
        self.btn_palette_color.clicked.connect(lambda: self._put_accent(""))
        keep = self.btn_palette_color.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # the page does not jump when the button comes and goes
        self.btn_palette_color.setSizePolicy(keep)
        grid.addWidget(self.btn_palette_color, 2, 0, 1, 6)
        self._refreshers.append(self._load_swatches)
        return box

    def _load_swatches(self) -> None:
        from rvl.engine.win32_display import get_windows_accent_hex

        ic = self.config.interface
        cur = ic.accent_color
        known = {v for _n, v in ACCENT_PRESETS}
        for value, b in self._swatch.items():
            own = value == "custom"
            if own:
                col = cur if cur not in known else "#3A4152"
            elif value == "windows":
                col = get_windows_accent_hex()
            else:
                col = value or palette_accent(ic.app_style)
            on = (own and cur not in known) or value == cur
            b.setChecked(on)
            ring = "#FFFFFF" if on else "rgba(255, 255, 255, 50)"
            b.setStyleSheet(
                f"QPushButton {{ background: {col}; color: {accent_ink(col)}; border: {3 if on else 1}px solid {ring}; "
                "border-radius: 15px; padding: 0; font-size: 13px; font-weight: 700; }"
                "QPushButton:focus { border: 3px dotted #FFFFFF; }"
            )
        self.btn_palette_color.setVisible(bool(cur))

    def _put_accent(self, value: str) -> None:
        self.owner._set_accent_color(value)

    def _pick_custom(self) -> None:
        self.owner.pick_accent_color(self)
        self._load_swatches()

    def _load_glass(self) -> None:
        self.sld_glass.blockSignals(True)
        self.sld_glass.setValue(int(self.config.interface.glass_solidity))
        self.sld_glass.blockSignals(False)
        self.sld_glass.setEnabled(not self.config.interface.reduce_transparency)

    def _put_glass(self, value: int) -> None:
        self.config.interface.glass_solidity = int(value)
        self._look_timer.start()

    # ---------------- setups and reset ----------------

    def _load_setups(self) -> None:
        while self._setup_list.count():
            w = self._setup_list.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        ic = self.config.interface
        if not ic.setups:
            none = QLabel("No setups yet.")
            none.setObjectName("DefHint")
            self._setup_list.addWidget(none)
        labels = dict(SETUP_PARTS)
        for name, data in ic.setups.items():
            card = QFrame()
            card.setObjectName("DefRow")
            lay = QHBoxLayout(card)
            lay.setContentsMargins(14, 8, 10, 8)
            text = QVBoxLayout()
            text.setSpacing(2)
            t = QLabel(name + ("  (RVL opens with this one)" if name == ic.start_setup else ""))
            t.setTextFormat(Qt.TextFormat.PlainText)
            t.setObjectName("DefRowTitle")
            h = QLabel(", ".join(labels[p] for p, _l in SETUP_PARTS if p in data))
            h.setObjectName("DefHint")
            h.setWordWrap(True)
            text.addWidget(t)
            text.addWidget(h)
            lay.addLayout(text, 1)
            for label, tip, run in (
                ("Use", "Switch to this setup now", lambda n=name: self._use_setup(n)),
                ("Update", "Save the current settings into this setup", lambda n=name: self._update_setup(n)),
                ("Rename", "Give it another name", lambda n=name: self._rename_setup(n)),
                ("Delete", "Remove this setup", lambda n=name: self._delete_setup(n)),
            ):
                b = QPushButton(label)
                b.setObjectName("DefUse" if label == "Use" else "DefSmall")
                b.setToolTip(tip)
                b.setAutoDefault(False)
                b.clicked.connect(lambda _c=False, r=run: r())
                lay.addWidget(b)
            self._setup_list.addWidget(card)

    def _ask(self, text: str, yes: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("RVL Defaults")
        box.setText(text)
        ok = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        hit = box.clickedButton() is ok
        box.deleteLater()
        return hit

    def _save_setup(self) -> None:
        name = clean_setup_name(self.edit_setup.text())
        parts = [p for p, chk in self._part_checks.items() if chk.isChecked()]
        if not name:
            self.edit_setup.setFocus()
            self.owner.mpv.show_osd("Type a name for the setup first")
            return
        if not parts:
            self.owner.mpv.show_osd("Tick at least one thing to save")
            return
        if name in self.config.interface.setups and not self._ask(f"Replace your setup \u201c{name}\u201d?", "Replace"):
            return
        self.owner.save_setup(name, parts)
        self.edit_setup.clear()
        self.refresh()

    def _use_setup(self, name: str) -> None:
        self.owner.use_setup(name)
        self.refresh()

    def _update_setup(self, name: str) -> None:
        if self._ask(f"Save your current settings into \u201c{name}\u201d?", "Save"):
            self.owner.save_setup(name, list(self.config.interface.setups.get(name, {})))
            self.refresh()

    def _rename_setup(self, name: str) -> None:
        text, ok = QInputDialog.getText(self, "Rename setup", "New name:", text=name)
        new = clean_setup_name(text)
        ic = self.config.interface
        if not ok or not new or new == name:
            return
        if new in ic.setups:
            self.owner.mpv.show_osd("Another setup already has that name")
            return
        ic.setups = {new if k == name else k: v for k, v in ic.setups.items()}
        if ic.start_setup == name:
            ic.start_setup = new
        self._save()
        self.refresh()

    def _delete_setup(self, name: str) -> None:
        if not self._ask(f"Delete your setup \u201c{name}\u201d? Your current settings stay as they are.", "Delete"):
            return
        ic = self.config.interface
        ic.setups.pop(name, None)
        if ic.start_setup == name:
            ic.start_setup = ""
        self._save()
        self.refresh()

    def _ask_reset(self, area: str, title: str) -> None:
        if self._ask(f"Put {title.lower()} back to how RVL was when new?", "Reset"):
            self.owner.reset_defaults_area(area)
            self.refresh()

    # ---------------- window ----------------

    def show_page(self, index: int) -> None:
        index = max(0, min(self.stack.count() - 1, int(index)))
        self._build_page(index)
        self.stack.setCurrentIndex(index)
        btn = self._rail.button(index)
        if btn is not None:
            btn.setChecked(True)

    def refresh(self) -> None:
        """Show the settings as they are now (they can also change in menus, Effects or Preferences)."""
        for load in self._refreshers:
            load()

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._tokens = tokens
        acc, ink = tokens.accent, accent_ink(tokens.accent)
        ios = tokens.app_style == "ios"
        rad = 12 if ios else 7
        c = QColor(acc)
        soft = f"rgba({c.red()}, {c.green()}, {c.blue()}, 64)"
        self.setStyleSheet(
            f"""
            QDialog {{ background: transparent; color: {tokens.text_primary}; }}
            QLabel {{ background: transparent; color: {tokens.text_primary}; }}
            QScrollArea#DefScroll, QWidget#DefPage {{ background: transparent; border: none; }}
            QLabel#DefHint {{ color: {tokens.text_secondary}; font-size: 11px; }}
            QLabel#DefRowTitle {{ font-size: 13px; font-weight: 600; }}
            QFrame#DefRow {{ background-color: {tokens.section_bg}; border: 1px solid {tokens.section_border}; border-radius: {rad}px; }}
            QPushButton#DefClose {{ background: transparent; border: none; padding: 0; color: {tokens.text_secondary}; }}
            QPushButton#DefClose:hover {{ background-color: rgba(232, 17, 35, 200); color: #FFFFFF; }}
            QPushButton#DefNav {{ background: transparent; border: none; border-radius: {rad}px; padding: 9px 14px; text-align: left; font-size: 13px; color: {tokens.text_secondary}; }}
            QPushButton#DefNav:hover {{ background-color: rgba(255, 255, 255, 16); color: {tokens.text_primary}; }}
            QPushButton#DefNav:checked {{ background-color: {soft}; color: #FFFFFF; font-weight: 600; }}
            QPushButton#DefSmall {{ padding: 4px 9px; font-size: 11px; }}
            QPushButton#DefUse {{ padding: 4px 12px; font-size: 11px; font-weight: 600; background-color: {acc}; color: {ink}; border: none; }}
            """
        )
        self.update()
        if self.isVisible():
            self._sync_chrome()

    def _radius(self) -> float:
        return 10.0 if self._tokens.app_style == "windows" else 22.0

    def _sync_chrome(self) -> None:
        hwnd = int(self.winId())
        apply_overlay_dwm_backdrop(hwnd, dark=True, mode="none", corner="none", enabled=True, extend_frame=False)
        apply_rounded_window_region(hwnd, self.width(), self.height(), self._radius(), self.devicePixelRatioF())

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        paint_frosted_window(p, self, self._tokens, self._radius())
        p.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self, QSize(max(820, self.width()), max(600, self.height())))
        self._sync_chrome()
        self.refresh()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.WindowActivate and self.isVisible():
            self.refresh()  # something may have been changed in a menu, Effects or Preferences meanwhile
        return super().event(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            apply_rounded_window_region(int(self.winId()), self.width(), self.height(), self._radius(), self.devicePixelRatioF())

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.update()

    def closeEvent(self, event) -> None:
        if self._look_timer.isActive():
            self._look_timer.stop()
            self.owner._apply_look_choices()
        super().closeEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 46:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)
