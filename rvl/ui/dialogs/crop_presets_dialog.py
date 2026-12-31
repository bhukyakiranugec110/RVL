"""Translucent glass dialog to choose, add, and save Video -> Crop aspect ratio presets."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from rvl.config.settings import (
    CROP_PRESETS,
    DEFAULT_ENABLED_CROPS,
    AppConfig,
    format_crop_label,
    normalize_crop_ratio,
)
from rvl.engine.dll_loader import get_resource_path
from rvl.engine.win32_shell import apply_overlay_dwm_backdrop, apply_rounded_window_region
from rvl.ui.icons import parse_ui_color
from rvl.ui.tokens import VideoStyleTokens, resolve_video_style_tokens


class CropPresetsDialog(QDialog):
    """Frameless translucent dialog to customize which Crop ratios appear in menus and cycling."""

    def __init__(
        self,
        config: AppConfig,
        parent: QWidget | None = None,
        *,
        tokens: VideoStyleTokens | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._drag_offset = None
        self.config = config
        self._video_tokens = tokens or resolve_video_style_tokens(
            getattr(config.interface, "app_style", "windows"),
            reduce_transparency=bool(getattr(config.interface, "reduce_transparency", False)),
            reduce_motion=bool(getattr(config.interface, "reduce_motion", False)),
            backdrop=getattr(config.interface, "win11_backdrop", "acrylic"),
        )
        self._dlg_bg = self._video_tokens.dialog_bg
        self._checkboxes: dict[str, QCheckBox] = {}
        self.setWindowTitle("Customize Crop Ratios")
        self.resize(400, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        ico_lbl = QLabel()
        ico_path = get_resource_path("assets", "icons", "rvl.ico")
        if ico_path.is_file():
            ico_lbl.setPixmap(QIcon(str(ico_path)).pixmap(16, 16))
        head.addWidget(ico_lbl)
        lbl_title = QLabel("Customize Crop Ratios")
        lbl_title.setObjectName("CropTitle")
        head.addWidget(lbl_title, 1)
        btn_x = QPushButton("\u2715")
        btn_x.setObjectName("CropHeadClose")
        btn_x.setFixedSize(28, 26)
        btn_x.setToolTip("Close")
        btn_x.clicked.connect(self.reject)
        head.addWidget(btn_x)
        root.addLayout(head)

        hint = QLabel("Select the aspect ratios to show in Video → Crop and cycle through:")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: rgba(255, 255, 255, 190); font-size: 11px; background: transparent;")
        root.addWidget(hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("CropScroll")
        self._list_host = QWidget()
        self._list_host.setObjectName("CropListHost")
        self._list_lay = QVBoxLayout(self._list_host)
        self._list_lay.setContentsMargins(8, 8, 8, 8)
        self._list_lay.setSpacing(6)

        enabled = list(getattr(config.video, "enabled_crops", DEFAULT_ENABLED_CROPS))
        enabled_set = set(enabled)
        ordered_ratios: list[str] = [r for r, _ in CROP_PRESETS]
        for r in enabled:
            if r not in ordered_ratios:
                ordered_ratios.append(r)

        for ratio in ordered_ratios:
            self._add_ratio_checkbox(ratio, checked=(ratio in enabled_set))
        self._list_lay.addStretch(1)
        scroll.setWidget(self._list_host)
        root.addWidget(scroll, 1)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.ed_custom = QLineEdit()
        self.ed_custom.setPlaceholderText("Add custom ratio (e.g. 2.40:1)")
        self.ed_custom.returnPressed.connect(self._add_custom_ratio)
        btn_add = QPushButton("Add")
        btn_add.clicked.connect(self._add_custom_ratio)
        add_row.addWidget(self.ed_custom, 1)
        add_row.addWidget(btn_add)
        root.addLayout(add_row)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(self._select_all)
        btn_none = QPushButton("Clear All")
        btn_none.clicked.connect(self._clear_all)
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._reset_defaults)
        quick_row.addWidget(btn_all)
        quick_row.addWidget(btn_none)
        quick_row.addWidget(btn_reset)
        quick_row.addStretch(1)
        root.addLayout(quick_row)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        foot.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Save")
        btn_save.setObjectName("CropSaveBtn")
        btn_save.clicked.connect(self.accept)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_save)
        self._grip = QSizeGrip(self)
        foot.addWidget(self._grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        root.addLayout(foot)

        self.apply_video_tokens(self._video_tokens)

    def _add_ratio_checkbox(self, ratio: str, *, checked: bool) -> QCheckBox:
        cb = self._checkboxes.get(ratio)
        if cb is not None:
            cb.setChecked(checked)
            return cb
        cb = QCheckBox(format_crop_label(ratio))
        cb.setChecked(checked)
        cb.setStyleSheet("background: transparent; color: #FFFFFF; font-size: 12px; spacing: 8px;")
        insert_idx = max(0, self._list_lay.count() - 1) if self._list_lay.count() > 0 else 0
        self._list_lay.insertWidget(insert_idx, cb)
        self._checkboxes[ratio] = cb
        return cb

    def _add_custom_ratio(self) -> None:
        norm = normalize_crop_ratio(self.ed_custom.text())
        if not norm:
            self.ed_custom.setStyleSheet("border: 1px solid #EF4444;")
            return
        self.ed_custom.setStyleSheet("")
        self._add_ratio_checkbox(norm, checked=True)
        self.ed_custom.clear()

    def _select_all(self) -> None:
        for cb in self._checkboxes.values():
            cb.setChecked(True)

    def _clear_all(self) -> None:
        for cb in self._checkboxes.values():
            cb.setChecked(False)

    def _reset_defaults(self) -> None:
        defs = set(DEFAULT_ENABLED_CROPS)
        for ratio, cb in self._checkboxes.items():
            cb.setChecked(ratio in defs)

    def selected_ratios(self) -> list[str]:
        return [ratio for ratio, cb in self._checkboxes.items() if cb.isChecked()]

    def _corner_radius(self) -> float:
        return 10.0 if self._video_tokens.app_style == "windows" else 22.0

    def apply_video_tokens(self, tokens: VideoStyleTokens) -> None:
        self._video_tokens = tokens
        self._dlg_bg = tokens.dialog_bg if tokens.effective_transparency else tokens.solid_fallback_rgba
        self.setStyleSheet(
            f"""
            QDialog {{ background: transparent; color: {tokens.text_primary}; }}
            QLabel {{ background: transparent; }}
            QLabel#CropTitle {{ color: {tokens.text_primary}; font-size: 14px; font-weight: 600; }}
            QPushButton#CropHeadClose {{ background: transparent; border: none; padding: 0; color: {tokens.text_secondary}; }}
            QPushButton#CropHeadClose:hover {{ background-color: rgba(232, 17, 35, 200); color: #FFFFFF; }}
            QScrollArea#CropScroll {{
                background: {tokens.section_bg};
                border: 1px solid {tokens.section_border};
                border-radius: 10px;
            }}
            QWidget#CropListHost {{ background: transparent; }}
            QLineEdit {{
                background: {tokens.input_bg};
                color: {tokens.text_primary};
                border: 1px solid {tokens.input_border};
                border-radius: 7px;
                padding: 5px 8px;
            }}
            QPushButton {{
                background: {tokens.btn_bg};
                color: {tokens.text_primary};
                border: 1px solid {tokens.btn_border};
                border-radius: 7px;
                padding: 5px 12px;
            }}
            QPushButton:hover {{ background: {tokens.btn_hover_bg}; }}
            QPushButton#CropSaveBtn {{
                background: {tokens.accent};
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 90);
                font-weight: 600;
            }}
            """
        )
        self.setWindowOpacity(1.0)
        self.update()
        if self.isVisible():
            self._sync_chrome()

    def _sync_chrome(self) -> None:
        hwnd = int(self.winId())
        apply_overlay_dwm_backdrop(
            hwnd,
            dark=True,
            mode="clear" if self._video_tokens.effective_transparency else "none",
            corner="none",
            enabled=True,
            extend_frame=False,
        )
        apply_rounded_window_region(
            hwnd,
            self.width(),
            self.height(),
            self._corner_radius(),
            self.devicePixelRatioF(),
        )

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.setBrush(parse_ui_color(self._dlg_bg))
        p.drawRoundedRect(r, self._corner_radius(), self._corner_radius())
        p.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setWindowOpacity(1.0)
        self._sync_chrome()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            apply_rounded_window_region(
                int(self.winId()),
                self.width(),
                self.height(),
                self._corner_radius(),
                self.devicePixelRatioF(),
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 44:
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
