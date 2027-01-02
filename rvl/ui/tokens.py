"""Single source of truth for RVL Liquid Glass design tokens, presets, typography, and spacing."""

from __future__ import annotations

from dataclasses import dataclass
import ctypes
import re
import sys
import time

from PySide6.QtGui import QColor, QFont


# Spacing scale (px): 4, 8, 12, 16, 20, 24, 32, 40
SPACE_4 = 4
SPACE_8 = 8
SPACE_12 = 12
SPACE_16 = 16
SPACE_20 = 20
SPACE_24 = 24
SPACE_32 = 32
SPACE_40 = 40

# Corner radii scale
RADIUS_PANEL_LG = 36
RADIUS_PANEL_MD = 30
RADIUS_PANEL_SM = 26
RADIUS_CARD = 20
RADIUS_COVER = 28
RADIUS_CONTROL = 12
RADIUS_PILL = 999

APP_STYLE_LABELS: tuple[tuple[str, str], ...] = (
    ("windows", "Windows (Acrylic Glass)"),
    ("ios", "iOS (Liquid Glass)"),
)

APPEARANCE_PRESET_LABELS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Palette or Album Art, Default)"),
    ("aurora", "Aurora (Magenta · Violet · Ember)"),
    ("lagoon", "Lagoon (Cyan · Deep Blue · Mint)"),
    ("sunset_vice", "Sunset Vice (Coral · Pink · Gold)"),
)


@dataclass(frozen=True)
class ColorPalette:
    """One complete look. RVL Blue keeps every colour RVL was designed with; the others replace them all together."""

    id: str
    name: str
    base: str  # window background
    panel: str  # bars, menus, pop-ups and dialogs
    accent: str  # highlight colour
    second: str
    text: str
    ink: str  # text on top of the accent
    small: str  # small coloured text, always at least 4.5:1 on the panel
    glow: tuple[str, str, str, str]  # colour glow of the music screen; the home screen uses the first and third


RVL_BLUE = "rvl_blue"
COLOR_PALETTES: tuple[ColorPalette, ...] = (
    ColorPalette(
        RVL_BLUE, "RVL Blue", "#080A10", "#141620", "#38BDF8", "#6366F1", "#FFFFFF", "#FFFFFF", "#7DD3FC",
        ("#1E3A5F", "#312E81", "#0F4C5C", "#1E293B"),
    ),
    ColorPalette(
        "terracotta", "Terracotta", "#080719", "#15122B", "#D25A38", "#F0C88D", "#FFF4E0", "#060417", "#F0C88D",
        ("#A33F24", "#3B1F4F", "#9C7340", "#221A4A"),
    ),
    ColorPalette(
        "orange", "Orange", "#1E223D", "#2A2F52", "#F54F1B", "#E6D5B7", "#FFF8EC", "#14172B", "#E6D5B7",
        ("#AB370E", "#343C70", "#8C7A58", "#262B4E"),
    ),
    ColorPalette(
        "lime", "Lime", "#0B0F14", "#0B1A5C", "#D4F53C", "#2F5BFF", "#FFFFFF", "#0B0F14", "#D4F53C",
        ("#2F5BFF", "#0B1A5C", "#7E9A1E", "#16308F"),
    ),
    ColorPalette(
        "sunset", "Sunset", "#0E0A14", "#17111F", "#FF9E6B", "#F58CA8", "#FFF7F0", "#1A0F14", "#FF9E6B",
        ("#C4683E", "#A84F6D", "#5A2E55", "#2E1830"),
    ),
)
_IOS_BLUE = "#4FA3FF"  # RVL Blue's highlight in the iOS style
_BUTTON_BLUE = "#2563EB"  # RVL Blue's main buttons


@dataclass(frozen=True)
class VideoStyleTokens:
    """Shared material tokens for both Windows (Acrylic/Mica) and iOS (Liquid Glass) video players."""

    app_style: str  # "windows" | "ios"
    effective_transparency: bool
    effective_motion: bool
    is_light: bool
    accent: str
    accent_secondary: str  # the accent while the mouse is over it
    accent_ink: str  # text on top of the accent
    accent_text: str  # small coloured text on the panels
    selected_bg: str  # chosen or pointed-at rows and pressed-in buttons
    # Surfaces (Qt rgba / hex)
    menubar_bg: str
    menubar_border: str
    menubar_hover_bg: str
    bar_bg: str
    bar_bg_bot: str
    bar_border: str
    bar_highlight: str
    bar_radius: int
    btn_bg: str
    btn_border: str
    btn_hover_bg: str
    btn_press_bg: str
    chip_bg: str
    chip_border: str
    menu_bg: str
    menu_bg_bot: str
    menu_border: str
    menu_radius: int
    menu_hover_bg: str
    menu_sep: str
    dialog_bg: str
    dialog_bg_bot: str
    dialog_border: str
    dialog_radius: int
    section_bg: str
    section_border: str
    input_bg: str
    input_border: str
    tab_active_bg: str
    slider_track: str
    slider_fill: str
    dwm_bar_mode: str
    dwm_dialog_mode: str
    shadow_rgba: str
    text_primary: str
    text_secondary: str
    text_muted: str
    solid_fallback_rgba: str


@dataclass(frozen=True)
class LiquidThemePalette:
    preset_id: str
    is_light: bool
    reduce_transparency: bool
    reduce_motion: bool
    canvas_base: str
    blobs: tuple[str, str, str, str]
    accent: str
    accent_secondary: str
    accent_ink: str  # icons on top of the accent
    accent_text: str  # small coloured text
    slider_fill: str
    home_glow: tuple[str, str]
    text_primary: str
    text_secondary: str
    text_muted: str
    # Glass material tokens (hex or rgba strings / QColor components)
    glass_reg_top: str
    glass_reg_mid: str
    glass_reg_bot: str
    glass_reg_border: str
    glass_reg_highlight: str
    glass_clear_bg: str
    glass_clear_border: str
    glass_dim_bg: str
    glass_dim_border: str
    solid_panel_bg: str
    pill_active_bg: str
    shadow_rgba: str


_PRESET_SEEDS: dict[str, dict[str, object]] = {
    "auto": {
        "is_light": False,
        "canvas_base": COLOR_PALETTES[0].base,
        "blobs": COLOR_PALETTES[0].glow,
        "accent": COLOR_PALETTES[0].accent,
        "accent_secondary": COLOR_PALETTES[0].second,
    },
    "aurora": {
        "is_light": False,
        "canvas_base": "#07040F",
        "blobs": ("#FF3D9A", "#7C3AED", "#FF8A3D", "#4C1D95"),
        "accent": "#FF3D9A",
        "accent_secondary": "#8B2CF5",
    },
    "lagoon": {
        "is_light": False,
        "canvas_base": "#050914",
        "blobs": ("#22D3EE", "#1D4ED8", "#5EEAD4", "#0F172A"),
        "accent": "#22D3EE",
        "accent_secondary": "#1D4ED8",
    },
    "sunset_vice": {
        "is_light": False,
        "canvas_base": "#0E050C",
        "blobs": ("#FF6B5B", "#FF3D9A", "#FBBF24", "#6D28D9"),
        "accent": "#FF3D9A",
        "accent_secondary": "#FF6B5B",
    },
    "frost": {
        "is_light": True,
        "canvas_base": "#EDF2FA",
        "blobs": ("#D8B4FE", "#BAE6FD", "#FBCFE8", "#C7D2FE"),
        "accent": "#0A84FF",
        "accent_secondary": "#5E5CE6",
    },
}


_OS_CACHE_TTL_SEC = 5.0
_os_reduced_motion_cache: tuple[float, bool] | None = None
_os_transparency_cache: tuple[float, bool] | None = None


def hz_frame_interval_ms(refresh_hz: float, *, max_hz: float = 240.0, fallback_ms: int = 16) -> int:
    """Return optimal QTimer interval (ms) matching a monitor's refresh rate (120->8ms, 180->6ms, 240->4ms)."""
    try:
        hz = float(refresh_hz or 0.0)
    except Exception:
        hz = 0.0
    if hz < 24.0:
        return int(fallback_ms)
    clamped = max(30.0, min(float(max_hz), hz))
    return max(4, int(round(1000.0 / clamped)))


def query_widget_refresh_hz(widget) -> float:
    """Query the refresh rate (Hz) of the QScreen containing *widget* (fast Qt native lookup)."""
    try:
        scr = widget.screen() if widget is not None else None
        if scr is not None:
            hz = float(scr.refreshRate() or 0.0)
            if hz >= 24.0:
                return hz
    except Exception:
        pass
    return 60.0


def os_prefers_reduced_motion() -> bool:
    """Query Windows SPI_GETCLIENTAREAANIMATION (5s TTL cache) so ambient drift pauses if OS animations are off."""
    global _os_reduced_motion_cache
    if sys.platform != "win32":
        return False
    now = time.monotonic()
    if _os_reduced_motion_cache is not None and (now - _os_reduced_motion_cache[0]) < _OS_CACHE_TTL_SEC:
        return _os_reduced_motion_cache[1]
    res = False
    try:
        anim_enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(anim_enabled), 0)
        if ok:
            res = anim_enabled.value == 0
    except Exception:
        pass
    _os_reduced_motion_cache = (now, res)
    return res


_force_transparency: bool = False


def set_force_transparency(on: bool) -> None:
    """User choice: keep RVL's glass even while Windows 'Transparency effects' is off."""
    global _force_transparency
    _force_transparency = bool(on)


_accent_choice = ""
_glass_solidity = 30
_palette = COLOR_PALETTES[0]

ACCENT_PRESETS: tuple[tuple[str, str], ...] = (
    ("Use the Palette's Color", ""),
    ("Same as Windows", "windows"),
    ("Violet", "#A78BFA"),
    ("Pink", "#F472B6"),
    ("Red", "#F87171"),
    ("Orange", "#FB923C"),
    ("Gold", "#FBBF24"),
    ("Green", "#34D399"),
    ("Teal", "#2DD4BF"),
    ("Silver", "#CBD5E1"),
)


def set_look_choices(accent: str, glass_solidity: int, palette: str = RVL_BLUE) -> None:
    """User choices: own highlight colour ("" = the palette's), how solid the glass is (0 .. 100) and the palette."""
    global _accent_choice, _glass_solidity, _palette
    _accent_choice, _glass_solidity = str(accent or ""), max(0, min(100, int(glass_solidity)))
    _palette = palette_by_id(palette)


def palette_by_id(palette_id: str) -> ColorPalette:
    """The palette with this name; RVL Blue when the name is not known."""
    return next((p for p in COLOR_PALETTES if p.id == palette_id), COLOR_PALETTES[0])


def color_palette() -> ColorPalette:
    """The palette in use."""
    return _palette


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(*(round(x + (y - x) * t) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


_RGBA_RE = re.compile(r"rgba?\((\d+), *(\d+), *(\d+)(?:, *(\d+))?\)")


def surface(designed: str, lift: float = 1.0, *, over_video: bool = False) -> str:
    """A dark background colour ("#RRGGBB" or "rgba(r, g, b, a)") in the palette in use; RVL Blue returns it as it is.

    ``lift`` goes from the palette's window background (0) to its panel colour (1). Over a playing video the colour
    stays close to RVL's neutral glass, so the panels do not change how the picture looks.
    """
    if _palette.id == RVL_BLUE:
        return designed
    m = _RGBA_RE.fullmatch(designed)
    old = QColor(*(int(v) for v in m.groups()[:3])) if m else QColor(designed)
    new = _mix(QColor(_palette.base), QColor(_palette.panel), lift)
    if over_video:
        h, s, _l, _a = new.getHslF()
        new = _mix(old, QColor.fromHslF(max(0.0, h), s, old.lightnessF()), 0.35)
    if m and m.group(4) is not None:
        return f"rgba({new.red()}, {new.green()}, {new.blue()}, {m.group(4)})"
    return new.name().upper()


def small_text(designed: str) -> str:
    """Small coloured text: as designed in RVL Blue. In the others the user's own highlight where it is easy to read
    on the panels, else the palette's readable colour."""
    if _palette.id == RVL_BLUE:
        return designed
    own = accent_hex() if _accent_choice else ""
    return own if own and contrast(own, _palette.panel) >= 5.5 else _palette.small


def hint_text(designed: str = "#94A3B8") -> str:
    """Quiet grey notes: RVL's blue-grey, or the palette's own text colour at reduced strength."""
    return designed if _palette.id == RVL_BLUE else f"#B4{_palette.text[1:]}"


def home_hint_color() -> str:
    """The line under the logo on the home screen."""
    return "#B8B2CC" if _palette.id == RVL_BLUE else f"#D2{_palette.text[1:]}"


def palette_accent(app_style: str = "windows") -> str:
    """The palette's own highlight colour, whatever the user picked on top of it."""
    return _IOS_BLUE if _palette.id == RVL_BLUE and app_style == "ios" else _palette.accent


def accent_hex(app_style: str = "windows") -> str:
    """The highlight colour in use, lightened where needed so it stays visible on dark panels."""
    base = palette_accent(app_style)
    pick = _accent_choice
    if pick == "windows":
        from rvl.engine.win32_display import get_windows_accent_hex

        pick = get_windows_accent_hex(base)
    c = QColor(pick or base)
    if not c.isValid():
        return base
    if pick and c.lightnessF() < 0.5:
        c.setHslF(max(0.0, c.hslHueF()), c.hslSaturationF(), 0.58)
    return c.name().upper()


def contrast(a: str, b: str) -> float:
    """WCAG contrast between two solid colours (1 .. 21)."""

    def lum(c: QColor) -> float:
        r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c.getRgbF()[:3])
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((lum(QColor(a)), lum(QColor(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def accent_ink(accent: str) -> str:
    """Text colour on top of the highlight colour: white, or dark ink on light choices such as Gold and Silver."""
    own = next((p for p in COLOR_PALETTES if p.accent == accent.upper()), None)
    if own is not None:
        return own.ink
    if _palette.id != RVL_BLUE:
        return max(("#FFFFFF", _palette.ink), key=lambda ink: contrast(ink, accent))
    c = QColor(accent)
    light = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
    return "#0B1220" if light > 0.66 else "#FFFFFF"


def accent_css(alpha: int, app_style: str = "windows") -> str:
    """The highlight colour as a see-through fill."""
    c = QColor(accent_hex(app_style))
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


def _hover(accent: str) -> str:
    return QColor(accent).lighter(112).name()


def switch_colors() -> tuple[str, str]:
    """An on/off switch that is on: its colour and its knob. Green in RVL Blue, the highlight colour in the others."""
    if _palette.id == RVL_BLUE:
        return "#34C759", "#FFFFFF"
    return accent_hex(), accent_ink(accent_hex())


def main_button_color(app_style: str = "windows") -> str:
    """Colour of main buttons: RVL's button blue, or the highlight colour of the palette or the user."""
    return _BUTTON_BLUE if _palette.id == RVL_BLUE and not _accent_choice else accent_hex(app_style)


def main_button_qss(selector: str, app_style: str = "windows", extra: str = "") -> str:
    """Style of the one main button in a window."""
    bg = main_button_color(app_style)
    return (
        f"{selector} {{ background-color: {bg}; color: {accent_ink(bg)}; border: 1px solid rgba(255, 255, 255, 95); font-weight: 600; {extra} }}"
        f"{selector}:hover {{ background-color: {_hover(bg)}; }}"
    )


def glass_alpha(designed: int) -> int:
    """Opacity (0-255) for a glass surface after the user's clear/solid choice. 30 keeps the designed value."""
    if _glass_solidity <= 30:
        return round(designed * (0.45 + 0.55 * _glass_solidity / 30.0))
    return round(designed + (250 - designed) * (_glass_solidity - 30) / 70.0)


def os_prefers_transparency() -> bool:
    """True when RVL may draw glass: Windows allows transparency, or the user asked for it anyway."""
    return _force_transparency or windows_transparency_enabled()


def windows_transparency_enabled() -> bool:
    """Query Windows 'Transparency effects' setting (5s TTL cache); defaults True if unavailable."""
    global _os_transparency_cache
    if sys.platform != "win32":
        return True
    now = time.monotonic()
    if _os_transparency_cache is not None and (now - _os_transparency_cache[0]) < _OS_CACHE_TTL_SEC:
        return _os_transparency_cache[1]
    res = True
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "EnableTransparency")
            res = bool(int(val) != 0)
    except Exception:
        pass
    _os_transparency_cache = (now, res)
    return res


def resolve_video_style_tokens(
    app_style: str = "windows",
    *,
    reduce_transparency: bool = False,
    reduce_motion: bool = False,
    is_light: bool = False,
    backdrop: str = "acrylic",
    os_transparency: bool | None = None,
    os_reduced_motion: bool | None = None,
    over_video: bool = False,
) -> VideoStyleTokens:
    """Resolve unified material tokens for Part A (Windows) and Part B (iOS Liquid Glass)."""
    style = "ios" if str(app_style or "").strip().lower() == "ios" else "windows"
    bd = str(backdrop or "acrylic").strip().lower()
    if bd not in ("mica", "acrylic", "frost", "none"):
        bd = "acrylic"
    os_trans = os_prefers_transparency() if os_transparency is None else bool(os_transparency)
    os_red_mot = os_prefers_reduced_motion() if os_reduced_motion is None else bool(os_reduced_motion)
    # "none" (what Reduce Transparency resolves to) forces solid opaque panels immediately alongside Reduce Transparency.
    eff_trans = (not bool(reduce_transparency)) and os_trans and (bd != "none")
    eff_motion = (not bool(reduce_motion)) and (not os_red_mot)
    light = False  # RVL is dark-only
    plain = _palette.id == RVL_BLUE
    solid_fallback = surface("rgba(22, 24, 32, 244)")
    is_acrylic = bd == "acrylic"

    def ink(a: int) -> str:
        return f"rgba(255, 255, 255, {a})"

    text = _palette.text
    text_primary, text_secondary, text_muted = text, f"#D8{text[1:]}", f"#{'9E' if plain else 'B4'}{text[1:]}"
    shadow = "rgba(0, 0, 0, 115)"

    def glass(mica_rgba: str, acrylic_rgba: str, lift: float = 1.0) -> str:
        if not eff_trans:
            return solid_fallback
        rgb, a = (acrylic_rgba if is_acrylic else mica_rgba).rstrip(")").rsplit(",", 1)
        alpha = int(a)
        if bd == "frost":
            # Milky tint over the picture that rvl_frost.glsl has already blurred and dimmed
            rgb, alpha = "rgba(44, 51, 66", alpha * 3 // 4
        return surface(f"{rgb}, {glass_alpha(alpha)})", lift, over_video=over_video)

    blur_mode = "clear" if eff_trans else "none"
    accent = accent_hex(style)
    hover = _BUTTON_BLUE if plain else _hover(accent)
    accent_text = small_text(accent)
    dialog_bg = surface("rgba(20, 23, 32, 255)") if eff_trans else solid_fallback
    dialog_bg_bot = surface("rgba(16, 18, 26, 255)", 0.7) if eff_trans else solid_fallback

    if style == "ios":
        return VideoStyleTokens(
            app_style="ios",
            effective_transparency=eff_trans,
            effective_motion=eff_motion,
            is_light=light,
            accent=accent,
            accent_secondary=hover,
            accent_ink=accent_ink(accent),
            accent_text=accent_text,
            selected_bg=ink(28) if plain else accent_css(74, style),
            menubar_bg=glass("rgba(22, 24, 34, 128)", "rgba(10, 12, 16, 48)"),
            menubar_border="rgba(255, 255, 255, 22)" if eff_trans else "rgba(255, 255, 255, 18)",
            menubar_hover_bg=ink(26),
            bar_bg=glass("rgba(24, 26, 36, 138)", "rgba(10, 12, 16, 68)"),
            bar_bg_bot=glass("rgba(14, 16, 24, 152)", "rgba(6, 8, 12, 86)", 0.7),
            bar_border="rgba(255, 255, 255, 26)" if eff_trans else "rgba(255, 255, 255, 20)",
            bar_highlight="rgba(255, 255, 255, 38)",
            bar_radius=30,
            btn_bg=ink(14),
            btn_border=ink(34),
            btn_hover_bg=ink(30),
            btn_press_bg=ink(10),
            chip_bg=ink(16),
            chip_border=ink(36),
            menu_bg=glass("rgba(24, 26, 36, 156)", "rgba(12, 14, 18, 84)"),
            menu_bg_bot=glass("rgba(16, 18, 26, 166)", "rgba(8, 10, 14, 96)", 0.7),
            menu_border="rgba(255, 255, 255, 28)",
            menu_radius=22,
            menu_hover_bg=ink(28),
            menu_sep=ink(24),
            dialog_bg=dialog_bg,
            dialog_bg_bot=dialog_bg_bot,
            dialog_border="rgba(255, 255, 255, 32)",
            dialog_radius=34,
            section_bg=ink(10),
            section_border=ink(26),
            input_bg=ink(12),
            input_border=ink(30),
            tab_active_bg=ink(26),
            slider_track=ink(72),
            slider_fill=accent,
            dwm_bar_mode=blur_mode,
            dwm_dialog_mode="none",
            shadow_rgba=shadow,
            text_primary=text_primary,
            text_secondary=text_secondary,
            text_muted=text_muted,
            solid_fallback_rgba=solid_fallback,
        )

    # Part A: Windows translucent panels — Mica (cool frosted slate) vs Acrylic (airy clear glass) vs Solid
    return VideoStyleTokens(
        app_style="windows",
        effective_transparency=eff_trans,
        effective_motion=eff_motion,
        is_light=light,
        accent=accent,
        accent_secondary=hover,
        accent_ink=accent_ink(accent),
        accent_text=accent_text,
        selected_bg=ink(24) if plain else accent_css(74, style),
        menubar_bg=glass("rgba(24, 26, 36, 132)", "rgba(10, 12, 16, 46)"),
        menubar_border="rgba(255, 255, 255, 18)",
        menubar_hover_bg=ink(22),
        bar_bg=glass("rgba(24, 26, 36, 148)", "rgba(10, 12, 16, 72)"),
        bar_bg_bot=glass("rgba(18, 20, 28, 158)", "rgba(8, 10, 14, 88)", 0.7),
        bar_border="rgba(255, 255, 255, 26)",
        bar_highlight=ink(28),
        bar_radius=8,
        btn_bg=ink(10),
        btn_border=ink(24),
        btn_hover_bg=ink(28),
        btn_press_bg=ink(8),
        chip_bg=ink(14),
        chip_border=ink(32),
        menu_bg=glass("rgba(24, 26, 36, 162)", "rgba(12, 14, 18, 86)"),
        menu_bg_bot=glass("rgba(18, 20, 28, 172)", "rgba(8, 10, 14, 98)", 0.7),
        menu_border=ink(28),
        menu_radius=8,
        menu_hover_bg=ink(24),
        menu_sep=ink(22),
        dialog_bg=dialog_bg,
        dialog_bg_bot=dialog_bg_bot,
        dialog_border=ink(32),
        dialog_radius=10,
        section_bg=ink(8),
        section_border=ink(22),
        input_bg=ink(11),
        input_border=ink(26),
        tab_active_bg=ink(22),
        slider_track=ink(56),
        slider_fill=accent,
        dwm_bar_mode=blur_mode,
        dwm_dialog_mode="none",
        shadow_rgba=shadow,
        text_primary=text_primary,
        text_secondary=text_secondary,
        text_muted="#99FFFFFF" if plain else text_muted,
        solid_fallback_rgba=solid_fallback,
    )


def glass_ink(is_light: bool, alpha: int = 255) -> QColor:
    """Foreground colour for strokes/text painted on glass: near-black in light mode, white in dark."""
    c = QColor(15, 17, 21) if is_light else QColor(_palette.text)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def glass_ink_css(is_light: bool, alpha: int = 255) -> str:
    c = glass_ink(is_light, alpha)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alpha()})"


def _pick_vivid_accent(blobs: list[str], fallback: str = COLOR_PALETTES[0].accent) -> str:
    for hx in blobs:
        c = QColor(hx)
        if c.isValid() and c.saturationF() >= 0.25 and c.lightnessF() >= 0.35:
            return c.name()
    return fallback


def resolve_liquid_palette(
    preset_id: str = "auto",
    *,
    album_blobs: list[str] | tuple[str, ...] | None = None,
    album_accent: str = "",
    reduce_transparency: bool = False,
    reduce_motion: bool = False,
) -> LiquidThemePalette:
    """Build complete runtime Liquid Glass palette from preset, optional album art colors & accessibility flags.

    "auto" follows the album art in RVL Blue and the colour palette in every other palette. A glow the user picked
    (any other preset) always stays.
    """
    pid = preset_id if preset_id in _PRESET_SEEDS else "auto"
    seed = _PRESET_SEEDS[pid]
    is_light = bool(seed["is_light"])
    base = str(seed["canvas_base"])
    default_blobs: tuple[str, str, str, str] = seed["blobs"]  # type: ignore[assignment]
    accent = str(seed["accent"])
    accent_sec = str(seed["accent_secondary"])

    blobs = default_blobs
    if pid == "auto":
        if album_blobs and len(album_blobs) >= 4:
            blobs = (str(album_blobs[0]), str(album_blobs[1]), str(album_blobs[2]), str(album_blobs[3]))
        # Keep 'auto' foreground controls crisp white/silver (Apple Music dark glass, zero pink UI flood)
        accent = "#FFFFFF"
        accent_sec = "#CBD5E1"
        home_glow = ("#1E293B", "#0F172A")
    else:
        home_glow = (accent, accent_sec)
    on_accent, accent_text, slider_fill, text = ("#0F172A" if pid == "auto" else "#FFFFFF"), accent, "#FFFFFF", "FFFFFF"

    if _palette.id != RVL_BLUE:
        accent = accent_hex()
        on_accent, accent_text, slider_fill, text = accent_ink(accent), small_text(accent), accent, _palette.text[1:]
        accent_sec = QColor(accent).lighter(114).name() if on_accent != "#FFFFFF" else QColor(accent).darker(125).name()
        if pid == "auto":
            pid, base, blobs, home_glow = _palette.id, _palette.base, _palette.glow, (_palette.glow[0], _palette.glow[2])

    eff_reduce_motion = bool(reduce_motion or os_prefers_reduced_motion())

    if is_light:
        return LiquidThemePalette(
            preset_id=pid,
            is_light=True,
            reduce_transparency=bool(reduce_transparency),
            reduce_motion=eff_reduce_motion,
            canvas_base=base,
            blobs=blobs,
            accent=accent,
            accent_secondary=accent_sec,
            accent_ink=on_accent,
            accent_text=accent_text,
            slider_fill=accent,
            home_glow=home_glow,
            text_primary="#111827",
            text_secondary="#374151",
            text_muted="#4B5563",
            glass_reg_top="rgba(255, 255, 255, 218)" if reduce_transparency else "rgba(255, 255, 255, 148)",
            glass_reg_mid="rgba(248, 250, 252, 232)" if reduce_transparency else "rgba(255, 255, 255, 118)",
            glass_reg_bot="rgba(244, 246, 251, 244)" if reduce_transparency else "rgba(255, 255, 255, 132)",
            glass_reg_border="rgba(17, 24, 39, 30)",
            glass_reg_highlight="rgba(255, 255, 255, 215)",
            glass_clear_bg="rgba(255, 255, 255, 195)" if reduce_transparency else "rgba(255, 255, 255, 106)",
            glass_clear_border="rgba(17, 24, 39, 24)",
            glass_dim_bg="rgba(248, 250, 252, 242)" if reduce_transparency else "rgba(248, 250, 252, 168)",
            glass_dim_border="rgba(17, 24, 39, 36)",
            solid_panel_bg="#F4F6FB",
            pill_active_bg="rgba(10, 132, 255, 34)",
            shadow_rgba="rgba(15, 23, 42, 42)",
        )

    return LiquidThemePalette(
        preset_id=pid,
        is_light=False,
        reduce_transparency=bool(reduce_transparency),
        reduce_motion=eff_reduce_motion,
        canvas_base=base,
        blobs=blobs,
        accent=accent,
        accent_secondary=accent_sec,
        accent_ink=on_accent,
        accent_text=accent_text,
        slider_fill=slider_fill,
        home_glow=home_glow,
        text_primary=f"#{text}",
        text_secondary=f"#D2{text}",
        text_muted=f"#A6{text}",
        glass_reg_top=surface("#141620") if reduce_transparency else "rgba(255, 255, 255, 16)",
        glass_reg_mid=surface("#141620") if reduce_transparency else "rgba(255, 255, 255, 6)",
        glass_reg_bot=surface("#141620") if reduce_transparency else "rgba(255, 255, 255, 10)",
        glass_reg_border="rgba(255, 255, 255, 34)",
        glass_reg_highlight="rgba(255, 255, 255, 76)",
        glass_clear_bg=surface("#181B28") if reduce_transparency else "rgba(255, 255, 255, 12)",
        glass_clear_border="rgba(255, 255, 255, 36)",
        glass_dim_bg=surface("rgba(12, 14, 22, 214)" if reduce_transparency else "rgba(12, 14, 22, 118)"),
        glass_dim_border="rgba(255, 255, 255, 44)",
        solid_panel_bg=surface("#141620"),
        pill_active_bg="rgba(255, 255, 255, 46)",
        shadow_rgba="rgba(0, 0, 0, 92)",
    )


def ui_font(
    pixel_size: int = 13,
    weight: QFont.Weight | int = QFont.Weight.Normal,
    *,
    tight_tracking: bool = False,
    tabular: bool = False,
) -> QFont:
    """Create crisp geometric sans QFont matching Inter / SF Pro / Segoe UI Variable."""
    f = QFont()
    f.setFamilies(["Inter", "SF Pro Display", "Segoe UI Variable Display", "Segoe UI Variable", "Segoe UI"])
    f.setPixelSize(max(9, int(pixel_size)))
    w_enum = weight if isinstance(weight, QFont.Weight) else QFont.Weight(int(weight))
    f.setWeight(w_enum)
    if tight_tracking:
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97.0)
    if tabular:
        f.setStyleHint(QFont.StyleHint.SansSerif)
    return f


_FEAT_RE = re.compile(r"\s*[\(\[]\s*(?:feat\.?|ft\.?|with)\s+([^\)\]]+)[\)\]]", re.IGNORECASE)
_FROM_RE = re.compile(r"\s*[\(\[]\s*(?:from\s+[\"']?([^\"'\)\]]+)[\"']?|original\s+score[^)\]]*)[\)\]]", re.IGNORECASE)


def _dedup_artist_list(parts: list[str]) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for p in parts:
        for raw_tok in re.split(r"\s*(?:,|;|/|&amp;|&|\band\b)\s*", p or "", flags=re.IGNORECASE):
            tok = raw_tok.strip()
            if not tok:
                continue
            key = tok.lower()
            if key not in seen:
                seen.add(key)
                tokens.append(tok)
    return ", ".join(tokens)


_VID_EXT_RE = re.compile(r"\.(?:mkv|mp4|avi|mov|wmv|flv|webm|m4v|ts|m2ts|mpg|mpeg)$", re.IGNORECASE)
_VID_NOISE_RE = re.compile(
    r"(?:\b(?:2160p|1440p|1080p|720p|480p|4k|uhd|hdr10\+?|hdr|dv|dovi|sdr|web[\-\s]?dl|webrip|bluray|bdrip|remux|"
    r"hevc|x265|x264|h\.?265|h\.?264|av1|10bit|8bit|dts[\-\s]?hd|truehd|atmos|eac3|ac3|ddp?\s*5\.1|aac|flac|"
    r"proper|repack|extended|unrated|directors?\.?cut|multi|dual)\b)",
    re.IGNORECASE,
)


def clean_video_title(raw_title: str, fallback: str = "Untitled Video") -> str:
    """Strip extension, underscores/dots, resolution/release tags from a video filename or metadata title."""
    txt = (raw_title or "").strip()
    if not txt:
        return fallback
    txt = _VID_EXT_RE.sub("", txt)
    txt = re.sub(r"[\[\(][^\]\)]*(?:2160p|1440p|1080p|720p|480p|4k|hdr|web[\-\s]?dl|bluray|x265|x264|hevc|remux)[^\]\)]*[\]\)]", " ", txt, flags=re.IGNORECASE)
    # Extract trailing release year cleanly without breaking e.g. 'Blade Runner 2049'
    txt = re.sub(r"[._]+", " ", txt)
    year_m = re.search(r"\s+\(?((?:19|20)\d{2})\)?(?:\s+|$)", txt)
    if year_m and _VID_NOISE_RE.search(txt[year_m.end():]):
        txt = txt[:year_m.start()]
    else:
        txt = _VID_NOISE_RE.split(txt, maxsplit=1)[0]
    txt = re.sub(r"[\-\s]+$", "", re.sub(r"\s+", " ", txt)).strip()
    return txt or fallback


def short_codec_name(raw_codec: str) -> str:
    """Turn verbose libmpv/FFmpeg codec description into clean concise name (e.g. 'FLAC')."""
    txt = (raw_codec or "").strip()
    if not txt:
        return "AUDIO"
    if "(" in txt:
        txt = txt.split("(", 1)[0].strip()
    return (txt.split()[0] if txt else "AUDIO").upper()


def split_song_title_and_subtitle(
    raw_title: str,
    raw_artist: str,
    raw_album: str = "",
    raw_date: str = "",
) -> tuple[str, str, str]:
    """Return clean (song_title, deduplicated_artists, album_year) without trailing (feat...)/[From...]."""
    title = (raw_title or "").strip()
    artists = (raw_artist or "").strip()
    album = (raw_album or "").strip()

    feats = _FEAT_RE.findall(title)
    clean_title = _FEAT_RE.sub("", title)
    froms = [f.strip() for f in _FROM_RE.findall(clean_title) if f and f.strip()]
    clean_title = _FROM_RE.sub("", clean_title).strip(" -–—")
    if not clean_title:
        clean_title = title or "Unknown Title"

    merged_artists = _dedup_artist_list([artists, *feats]) if (artists or feats) else ""
    if not merged_artists and " - " in clean_title:
        lhs, rhs = clean_title.split(" - ", 1)
        if lhs.strip() and rhs.strip():
            clean_title = lhs.strip()
            merged_artists = rhs.strip()

    if froms and not album:
        album = froms[0]

    year = (raw_date or "").strip()[:4]
    album_line = album
    if album_line and year and year not in album_line:
        album_line = f"{album_line} · {year}"
    elif not album_line and year:
        album_line = year

    return clean_title, merged_artists or "Unknown Artist", album_line
