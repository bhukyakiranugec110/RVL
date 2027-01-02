"""Unified Liquid Glass global QSS theme builder (Auto / Aurora / Lagoon / Sunset Vice / Frost Light)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from rvl.engine.win32_display import is_windows_dark_theme
from rvl.ui.material import solid_bg
from rvl.engine.dll_loader import get_resource_path
from rvl.ui.tokens import (
    RVL_BLUE,
    LiquidThemePalette,
    VideoStyleTokens,
    accent_css,
    accent_ink,
    color_palette,
    hint_text,
    resolve_liquid_palette,
    resolve_video_style_tokens,
    surface,
)


def resolve_is_dark(
    theme_setting: str,
    appearance_preset: str = "auto",
) -> bool:
    """RVL is dark-only (v0.4.3+): every style, preset and Windows theme resolves to dark."""
    return True


def apply_theme(
    app: QApplication,
    theme_setting: str = "system",
    win11_backdrop: str = "acrylic",
    touch_mode: bool = False,
    *,
    app_style: str = "windows",
    appearance_preset: str = "auto",
    reduce_transparency: bool = False,
    reduce_motion: bool = False,
    album_blobs: list[str] | tuple[str, ...] | None = None,
    album_accent: str = "",
) -> bool:
    """Apply Liquid Glass QPalette + global QSS across all windows, menus, and dialogs (dark-only)."""
    eff_preset = appearance_preset or "auto"
    if eff_preset == "frost":
        eff_preset = "auto"
    pal_tokens: LiquidThemePalette = resolve_liquid_palette(
        eff_preset,
        album_blobs=album_blobs,
        album_accent=album_accent,
        reduce_transparency=reduce_transparency,
        reduce_motion=reduce_motion,
    )
    dark = True
    vtok: VideoStyleTokens = resolve_video_style_tokens(
        app_style,
        reduce_transparency=reduce_transparency,
        reduce_motion=reduce_motion,
        is_light=False,
        backdrop=win11_backdrop,
    )
    own_palette = color_palette().id != RVL_BLUE
    # Menus, dialogs and sliders never take the album's colours. In RVL Blue a picked glow also colours them.
    if eff_preset == "auto" or own_palette:
        accent = vtok.accent
        accent2 = vtok.accent_secondary
    else:
        accent = pal_tokens.accent
        accent2 = pal_tokens.accent_secondary

    ink = accent_ink(accent)
    tick = get_resource_path("assets", "icons", "check_dark.png" if ink != "#FFFFFF" else "check_white.png").as_posix()

    # Each of setStyle / setPalette / setStyleSheet restyles every widget in the app, so only touch what changed.
    styles = QStyleFactory.keys()
    want_style = "windows11" if ("windows11" in styles and win11_backdrop != "none") else "Fusion"
    if app.property("_rvl_base_style") != want_style:
        if app.styleSheet():
            app.setStyleSheet("")  # the new sheet below restyles once, instead of the old sheet restyling first
        app.setStyle(want_style)
        app.setProperty("_rvl_base_style", want_style)

    pal = QPalette()
    if dark:
        pal.setColor(QPalette.ColorRole.Window, QColor(surface("#0B0715", 0.0)))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Base, QColor(surface("#120C20", 0.4)))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(surface("#19122B", 0.7)))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(surface("#140E24")))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Button, QColor(surface("#1E1730")))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor(accent))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    else:
        pal.setColor(QPalette.ColorRole.Window, QColor("#EEF2F9"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#F4F7FC"))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#111827"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor(accent))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    if app.palette() != pal:
        app.setPalette(pal)

    pad = "8px 16px" if touch_mode else "5px 12px"
    min_h = "min-height: 32px;" if touch_mode else ""
    font_sz = "14px" if touch_mode else "12px"
    font_stack = '"Inter", "SF Pro Display", "Segoe UI Variable Display", "Segoe UI", sans-serif'

    if dark:
        bd = str(win11_backdrop or "acrylic").strip().lower()
        win_bg = solid_bg(bd if bd in ("mica", "acrylic", "frost", "none") else "acrylic") if vtok.effective_transparency else solid_bg("none")
        text = vtok.text_primary
        list_bg = surface("#181B24")
        panel_bg = vtok.section_bg
        dim_bg = vtok.menu_bg
        input_bg = vtok.input_bg
        border_c = vtok.dialog_border
        sel_bg = vtok.selected_bg if (vtok.app_style == "windows" or eff_preset == "auto" or own_palette) else f"qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {accent}, stop:1 {accent2})"
        menu_rad = vtok.menu_radius
        menu_item_rad = 4 if vtok.app_style == "windows" else 10
        tab_rad = 4 if vtok.app_style == "windows" else 10
        btn_rad = 6 if vtok.app_style == "windows" else 12
        grp_rad = 8 if vtok.app_style == "windows" else 18
        mb_item_rad = 4 if vtok.app_style == "windows" else 8
        tab_sel_extra = f"border-bottom: 2px solid {accent};" if vtok.app_style == "windows" else f"border-color: rgba(255, 255, 255, 62);"
        tab_bg_unsel = "transparent" if vtok.app_style == "windows" else "rgba(255, 255, 255, 14)"
        tab_bdr_unsel = "transparent" if vtok.app_style == "windows" else "rgba(255, 255, 255, 22)"
        dlg_bg = vtok.solid_fallback_rgba if not vtok.effective_transparency else vtok.dialog_bg
        ac = QColor(accent)
        sel_soft = f"rgba({ac.red()}, {ac.green()}, {ac.blue()}, 85)"
        info = "background-color: rgba(12, 42, 77, 138); color: #BAE6FD; border: 1px solid rgba(2, 132, 199, 175)"
        extra = ""
        if own_palette:
            info = f"background-color: {accent_css(34)}; color: {text}; border: 1px solid {accent_css(150)}"
            light = resolve_video_style_tokens(
                app_style, reduce_transparency=reduce_transparency, backdrop=win11_backdrop, over_video=True
            )
            extra = f"""
        QMenu[overVideo="true"] {{ background-color: {light.menu_bg}; }}
        QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
        QPlainTextEdit:focus, QListWidget:focus, QTableWidget:focus, QTreeWidget:focus, QTreeView:focus,
        QCheckBox::indicator:focus {{ border-color: {accent}; }}
        """
        qss = f"""
        * {{ font-family: {font_stack}; }}
        QMainWindow, QWidget#MainRoot {{ background-color: {win_bg}; color: {text}; font-size: {font_sz}; }}
        QDialog {{ background-color: {dlg_bg}; color: {text}; font-size: {font_sz}; }}
        QMenuBar {{ background-color: {vtok.menubar_bg}; color: rgba(255, 255, 255, 235); border-bottom: 1px solid {vtok.menubar_border}; padding: 3px 6px; }}
        QMenuBar#GlassMenuBar {{ background: transparent; border: none; color: rgba(255, 255, 255, 240); padding: 2px 6px; }}
        QMenuBar::item {{ background: transparent; padding: 4px 10px; border-radius: {mb_item_rad}px; }}
        QLabel[quiet="true"] {{ color: {hint_text()}; }}
        QMenuBar::item:selected {{ background-color: {vtok.menubar_hover_bg}; color: {text}; }}
        QMenu {{ background-color: {dim_bg}; color: {text}; border: 1px solid {vtok.menu_border}; border-radius: {menu_rad}px; padding: 6px; }}
        QMenu::item {{ background-color: transparent; padding: 6px 14px; border-radius: {menu_item_rad}px; }}
        QMenu::item:selected {{ background-color: {sel_bg}; color: {text}; }}
        QMenu::separator {{ height: 1px; background-color: {vtok.menu_sep}; margin: 4px 8px; }}
        QToolTip {{ background: transparent; color: {text}; border: none; padding: 6px 10px; }}
        QWidget#ControlBar {{ background-color: {vtok.bar_bg}; border-top: 1px solid {vtok.bar_border}; }}
        QWidget#PlaylistPanel {{ background-color: {"rgba(255, 255, 255, 8)" if vtok.app_style == "windows" else surface("rgba(12, 14, 22, 112)")}; border-left: 1px solid rgba(255, 255, 255, 22); }}
        QPushButton, QToolButton {{
            background-color: {vtok.btn_bg}; color: {text};
            border: 1px solid {vtok.btn_border}; border-radius: {btn_rad}px; padding: {pad}; {min_h}
        }}
        QPushButton:hover, QToolButton:hover {{ background-color: {vtok.btn_hover_bg}; border-color: rgba(255, 255, 255, 68); }}
        QPushButton:pressed, QToolButton:pressed {{ background-color: {vtok.btn_press_bg}; }}
        QPushButton:checked, QToolButton:checked {{
            background-color: {sel_bg};
            border-color: rgba(255, 255, 255, 95); color: {text}; font-weight: 600;
        }}
        QPushButton#BarBtn {{
            background-color: {vtok.btn_bg}; color: {text};
            border: 1px solid {vtok.btn_border}; border-radius: {btn_rad}px;
            padding: {("6px 10px" if touch_mode else "3px 8px")}; font-size: 11px;
        }}
        QPushButton#BarBtn:hover {{ background-color: {vtok.btn_hover_bg}; }}
        QPushButton#BarBtn:checked {{ background-color: {sel_bg if own_palette else "rgba(255, 255, 255, 52)"}; border-color: rgba(255,255,255,95); color: {text}; }}
        QPushButton#PlayBtn {{
            background-color: {accent};
            border: 1px solid rgba(255, 255, 255, 95); color: {ink}; font-weight: 600;
            border-radius: {btn_rad}px; padding: {("6px 10px" if touch_mode else "3px 8px")};
        }}
        QGroupBox {{
            background-color: {panel_bg}; border: 1px solid {vtok.section_border};
            border-radius: {grp_rad}px; margin-top: 14px; padding: 12px 10px 10px 10px; font-weight: 600; color: {text};
        }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 14px; padding: 0 6px; color: rgba(255, 255, 255, 220); }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QListWidget, QTableWidget, QTreeWidget, QTreeView {{
            background-color: {input_bg}; color: {text}; border: 1px solid {vtok.input_border};
            border-radius: {btn_rad}px; padding: 5px 9px; selection-background-color: {sel_soft};
        }}
        QComboBox QAbstractItemView {{
            background-color: {list_bg}; color: {text}; border: 1px solid rgba(255, 255, 255, 36);
            border-radius: 6px; padding: 3px; outline: 0;
            selection-background-color: {accent}; selection-color: {ink};
        }}
        QComboBox QAbstractItemView::item {{
            background-color: transparent; color: {text}; padding: 5px 10px; border-radius: 4px;
        }}
        QComboBox QAbstractItemView::item:selected {{
            background-color: {accent}; color: {ink};
        }}
        QTabWidget::pane {{ border: 1px solid {vtok.section_border}; background-color: transparent; border-radius: {grp_rad}px; padding: 4px; }}
        QTabBar::tab {{
            background-color: {tab_bg_unsel}; color: rgba(255, 255, 255, 175);
            padding: 7px 14px; border: 1px solid {tab_bdr_unsel}; border-radius: {tab_rad}px; margin-right: 4px;
        }}
        QTabBar::tab:selected {{ background-color: {vtok.tab_active_bg}; color: {text}; font-weight: 700; {tab_sel_extra} }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 58); border-radius: 4px; min-height: 24px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: rgba(255, 255, 255, 58); border-radius: 4px; min-width: 24px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QSlider::groove:horizontal {{ background: {vtok.slider_track}; height: 5px; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ background: #FFFFFF; border: 1px solid rgba(255, 255, 255, 180); width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
        QSlider::groove:vertical {{ background: {vtok.slider_track}; width: 5px; border-radius: 2px; }}
        QSlider::add-page:vertical {{ background: {accent}; border-radius: 2px; }}
        QSlider::handle:vertical {{ background: #FFFFFF; border: 1px solid rgba(255, 255, 255, 180); width: 14px; height: 14px; margin: 0 -5px; border-radius: 7px; }}
        QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1px solid rgba(255, 255, 255, 72); background: rgba(255, 255, 255, 16); }}
        QCheckBox::indicator:checked {{ background: {accent}; border-color: rgba(255, 255, 255, 140); image: url("{tick}"); }}
        QLabel#BannerWarn {{ background-color: rgba(66, 32, 6, 138); color: #FDE68A; border: 1px solid rgba(217, 119, 6, 175); border-radius: 10px; padding: 7px 12px; }}
        QLabel#BannerInfo {{ {info}; border-radius: 10px; padding: 7px 12px; }}{extra}
        """
    else:
        win_bg = "#F4F6FB" if reduce_transparency else "#EEF2FA"
        panel_bg = "#FFFFFF" if reduce_transparency else "rgba(255, 255, 255, 132)"
        dim_bg = "#FFFFFF" if reduce_transparency else vtok.menu_bg
        border_c = "rgba(17, 24, 39, 28)"
        is_win = vtok.app_style == "windows"
        # Windows style keeps Win11 geometry (4-8px radii, underline tabs); iOS keeps soft pills.
        l_menu_rad = 8 if is_win else 14
        l_item_rad = 4 if is_win else 8
        l_btn_rad = 6 if is_win else 12
        l_grp_rad = 8 if is_win else 16
        l_tab_rad = 4 if is_win else 10
        l_bar_btn_rad = 6 if is_win else 10
        l_menu_sel = "rgba(15, 17, 21, 16)" if is_win else accent
        l_menu_sel_fg = "#0F1115" if is_win else "#FFFFFF"
        l_tab_unsel_bg = "transparent" if is_win else "rgba(17, 24, 39, 14)"
        l_tab_unsel_bdr = "transparent" if is_win else "rgba(17, 24, 39, 24)"
        l_tab_sel = (
            f"background-color: rgba(255, 255, 255, 200); color: #111827; font-weight: 700; border-color: transparent; border-bottom: 2px solid {accent};"
            if is_win
            else "background-color: #FFFFFF; color: #111827; font-weight: 700; border-color: rgba(17, 24, 39, 44);"
        )
        l_playlist_bg = "#F4F6FB" if reduce_transparency else "rgba(255, 255, 255, 150)"
        qss = f"""
        * {{ font-family: {font_stack}; }}
        QMainWindow, QDialog, QWidget#MainRoot {{ background-color: {win_bg}; color: #111827; font-size: {font_sz}; }}
        QMenuBar {{ background-color: rgba(255, 255, 255, 152); color: #111827; border-bottom: 1px solid rgba(17, 24, 39, 20); padding: 3px 6px; }}
        QMenuBar#GlassMenuBar {{ background: transparent; border: none; color: #111827; padding: 2px 6px; }}
        QMenuBar::item {{ background: transparent; padding: 4px 10px; border-radius: {l_item_rad}px; }}
        QMenuBar::item:selected {{ background-color: rgba(17, 24, 39, 18); }}
        QMenu {{ background-color: {dim_bg}; color: #111827; border: 1px solid {border_c}; border-radius: {l_menu_rad}px; padding: 6px; }}
        QMenu::item {{ background-color: transparent; padding: 6px 14px; border-radius: {l_item_rad}px; }}
        QMenu::item:selected {{ background-color: {l_menu_sel}; color: {l_menu_sel_fg}; }}
        QMenu::separator {{ height: 1px; background-color: rgba(15, 17, 21, 22); margin: 4px 8px; }}
        QToolTip {{ background-color: {dim_bg}; color: #111827; border: 1px solid {border_c}; border-radius: {l_item_rad + 4}px; padding: 5px 9px; }}
        QWidget#ControlBar {{ background-color: {vtok.bar_bg}; border-top: 1px solid rgba(17, 24, 39, 24); }}
        QWidget#PlaylistPanel {{ background-color: {l_playlist_bg}; border-left: 1px solid rgba(17, 24, 39, 24); }}
        QPushButton, QToolButton {{
            background-color: rgba(255, 255, 255, 138); color: #111827;
            border: 1px solid {border_c}; border-radius: {l_btn_rad}px; padding: {pad}; {min_h}
        }}
        QPushButton:hover, QToolButton:hover {{ background-color: rgba(255, 255, 255, 198); border-color: rgba(17, 24, 39, 54); }}
        QPushButton:checked, QToolButton:checked {{ background-color: {accent}; border-color: {accent}; color: #FFFFFF; font-weight: 600; }}
        QPushButton#BarBtn {{
            background-color: rgba(255, 255, 255, 144); color: #111827;
            border: 1px solid rgba(17, 24, 39, 30); border-radius: {l_bar_btn_rad}px;
            padding: {("6px 10px" if touch_mode else "3px 8px")}; font-size: 11px;
        }}
        QPushButton#BarBtn:hover {{ background-color: rgba(229, 231, 235, 180); }}
        QPushButton#BarBtn:checked {{ background-color: {accent}; border-color: {accent}; color: #FFFFFF; }}
        QPushButton#PlayBtn {{
            background-color: {accent}; border: 1px solid {accent}; color: #FFFFFF;
            font-weight: 600; border-radius: {l_btn_rad}px; padding: {("6px 10px" if touch_mode else "3px 8px")};
        }}
        QGroupBox {{
            background-color: {panel_bg}; border: 1px solid {border_c};
            border-radius: {l_grp_rad}px; margin-top: 14px; padding: 12px 10px 10px 10px; font-weight: 600; color: #111827;
        }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 14px; padding: 0 6px; color: #374151; }}
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QListWidget, QTableWidget, QTreeWidget, QTreeView {{
            background-color: rgba(255, 255, 255, 148); color: #111827; border: 1px solid {border_c};
            border-radius: {l_btn_rad}px; padding: 5px 9px; selection-background-color: {accent}; selection-color: {ink};
        }}
        QComboBox QAbstractItemView {{
            background-color: #181B24; color: #FFFFFF; border: 1px solid rgba(255, 255, 255, 36);
            border-radius: 6px; padding: 3px; outline: 0;
            selection-background-color: {accent}; selection-color: {ink};
        }}
        QTabWidget::pane {{ border: 1px solid {border_c}; background-color: rgba(255, 255, 255, 138); border-radius: {l_grp_rad}px; padding: 4px; }}
        QTabBar::tab {{
            background-color: {l_tab_unsel_bg}; color: #374151;
            padding: 7px 14px; border: 1px solid {l_tab_unsel_bdr}; border-radius: {l_tab_rad}px; margin-right: 4px;
        }}
        QTabBar::tab:selected {{ {l_tab_sel} }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: rgba(15, 17, 21, 60); border-radius: 4px; min-height: 24px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: rgba(15, 17, 21, 60); border-radius: 4px; min-width: 24px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QSlider::groove:horizontal {{ background: rgba(17, 24, 39, 32); height: 5px; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ background: #FFFFFF; border: 1px solid rgba(17, 24, 39, 55); width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
        QSlider::groove:vertical {{ background: rgba(17, 24, 39, 32); width: 5px; border-radius: 2px; }}
        QSlider::add-page:vertical {{ background: {accent}; border-radius: 2px; }}
        QSlider::handle:vertical {{ background: #FFFFFF; border: 1px solid rgba(17, 24, 39, 55); width: 14px; height: 14px; margin: 0 -5px; border-radius: 7px; }}
        QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px; border: 1px solid rgba(17, 24, 39, 72); background: rgba(255, 255, 255, 210); }}
        QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
        QLabel#BannerWarn {{ background-color: #FEF3C7; color: #92400E; border: 1px solid #F59E0B; border-radius: 12px; padding: 7px 12px; }}
        QLabel#BannerInfo {{ background-color: #E0F2FE; color: #075985; border: 1px solid #0284C7; border-radius: 12px; padding: 7px 12px; }}
        """
    if app.styleSheet() != qss:
        app.setStyleSheet(qss)
    return dark
