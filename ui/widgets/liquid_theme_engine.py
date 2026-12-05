from PySide6.QtCore import QObject, QEvent, QElapsedTimer, QPoint, QPointF, Qt, QRect
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter, QRadialGradient, QColor

"""Single QSS compiler for AI Subtitle Studio.

Compiles stylesheet from ui.widgets.design_tokens. Supports optional wallpaper
mode for the liquid glass environment, while keeping content surfaces solid
and readable.
"""

import os
from string import Template
from ui.widgets.design_tokens import (
    ColorToken,
    RadiusToken,
    SizeToken,
    SpacingToken,
    TypographyToken,
)


def _get_check_icon_url() -> str:
    try:
        from core.runtime.runtime_paths import RuntimePaths
        res_file = RuntimePaths.get_resources_dir() / "check.svg"
        if res_file.exists():
            return str(res_file).replace("\\", "/")
    except Exception:
        pass
    candidates = [
        os.path.join(os.path.dirname(__file__), "..", "..", "resources", "check.svg"),
        os.path.join(os.path.dirname(__file__), "..", "..", "assets", "check.svg"),
    ]
    for c in candidates:
        norm = os.path.normpath(c)
        if os.path.exists(norm):
            return norm.replace("\\", "/")
    return "resources/check.svg"


def _get_chevron_down_icon_url() -> str:
    try:
        from core.runtime.runtime_paths import RuntimePaths
        res_file = RuntimePaths.get_resources_dir() / "chevron_down.svg"
        if res_file.exists():
            return str(res_file).replace("\\", "/")
    except Exception:
        pass
    candidates = [
        os.path.join(os.path.dirname(__file__), "..", "..", "resources", "chevron_down.svg"),
        os.path.join(os.path.dirname(__file__), "..", "..", "assets", "chevron_down.svg"),
    ]
    for c in candidates:
        norm = os.path.normpath(c)
        if os.path.exists(norm):
            return norm.replace("\\", "/")
    return "resources/chevron_down.svg"


def _vars() -> dict:
    return {
        "CHECK_ICON_URL": _get_check_icon_url(),
        "CHEVRON_DOWN_ICON_URL": _get_chevron_down_icon_url(),
        "BG_APP": ColorToken.BG_APP,
        "SURFACE": ColorToken.SURFACE,
        "SURFACE_ELEVATED": ColorToken.SURFACE_ELEVATED,
        "SURFACE_SOFT": ColorToken.SURFACE_SOFT,
        "BORDER": ColorToken.BORDER,
        "BORDER_MUTED": ColorToken.BORDER_MUTED,
        "PRIMARY": ColorToken.PRIMARY,
        "PRIMARY_HOVER": ColorToken.PRIMARY_HOVER,
        "PRIMARY_PRESSED": ColorToken.PRIMARY_PRESSED,
        "PRIMARY_PINK": ColorToken.PRIMARY_PINK,
        "PRIMARY_GREEN": ColorToken.PRIMARY_GREEN,
        "PRIMARY_GRADIENT": ColorToken.PRIMARY_GRADIENT,
        "ACCENT": ColorToken.ACCENT,
        "ACCENT_HOVER": ColorToken.ACCENT_HOVER,
        "SUCCESS": ColorToken.SUCCESS,
        "DANGER": ColorToken.DANGER,
        "WARNING": ColorToken.WARNING,
        "INFO": ColorToken.INFO,
        "TEXT_PRIMARY": ColorToken.TEXT_PRIMARY,
        "TEXT_SECONDARY": ColorToken.TEXT_SECONDARY,
        "TEXT_MUTED": ColorToken.TEXT_MUTED,
        "TEXT_DISABLED": ColorToken.TEXT_DISABLED,
        "GLASS_SURFACE": ColorToken.GLASS_SURFACE,
        "GLASS_EDGE": ColorToken.GLASS_EDGE,
        "GLASS_EDGE_TOP": ColorToken.GLASS_EDGE_TOP,
        "HOVER_OVERLAY": ColorToken.HOVER_OVERLAY,
        "SELECTED_SURFACE": ColorToken.SELECTED_SURFACE,
        "RADIUS_INNER": f"{RadiusToken.INNER}px",
        "RADIUS_CONTROL": f"{RadiusToken.CONTROL}px",
        "RADIUS_SURFACE": f"{RadiusToken.SURFACE}px",
        "RADIUS_FLOATING": f"{RadiusToken.FLOATING}px",
        "RADIUS_PILL": f"{RadiusToken.PILL}px",
        "SPACE_XS": f"{SpacingToken.XS}px",
        "SPACE_SM": f"{SpacingToken.SM}px",
        "SPACE_MD": f"{SpacingToken.MD}px",
        "SPACE_LG": f"{SpacingToken.LG}px",
        "SPACE_XL": f"{SpacingToken.XL}px",
        "CONTROL_HEIGHT": f"{SizeToken.CONTROL_HEIGHT}px",
        "ICON_BUTTON": f"{SizeToken.ICON_BUTTON}px",
        "SIDEBAR_WIDTH": f"{SizeToken.SIDEBAR_WIDTH}px",
        "TOPBAR_HEIGHT": f"{SizeToken.TOPBAR_HEIGHT}px",
        "FONT_FAMILY": TypographyToken.FONT_FAMILY,
        "FONT_DISPLAY": TypographyToken.FONT_DISPLAY,
        "FONT_MONO": TypographyToken.FONT_MONO,
        "FONT_CAPTION": f"{TypographyToken.CAPTION}px",
        "FONT_MONO_SIZE": f"{TypographyToken.MONO}px",
        "FONT_BODY": f"{TypographyToken.BODY}px",
        "FONT_SECTION_TITLE": f"{TypographyToken.SECTION_TITLE}px",
        "FONT_PAGE_TITLE": f"{TypographyToken.PAGE_TITLE}px",
    }


_QSS = Template("""
/* ==========================================================
   1. ROOT & GLOBAL RESET
   ========================================================== */
QWidget {
    font-family: $FONT_FAMILY;
    font-size: $FONT_BODY;
    color: $TEXT_PRIMARY;
    background-color: transparent;
}

QMainWindow, QDialog, QStackedWidget {
    background-color: $BG_APP;
}

QToolTip {
    background-color: $SURFACE_ELEVATED;
    color: $TEXT_PRIMARY;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_CONTROL;
    padding: $SPACE_XS $SPACE_SM;
    font-size: $FONT_CAPTION;
}

/* ==========================================================
   QMessageBox & Standard Dialog Styling
   ========================================================== */
QMessageBox {
    background-color: $SURFACE;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_SURFACE;
}
QMessageBox QLabel {
    color: $TEXT_PRIMARY;
    font-size: $FONT_BODY;
    background-color: transparent;
    padding: $SPACE_XS;
}
QMessageBox QPushButton {
    background-color: $SURFACE_ELEVATED;
    color: $TEXT_PRIMARY;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_CONTROL;
    padding: 6px 18px;
    font-size: $FONT_BODY;
    font-weight: 600;
    min-width: 68px;
    min-height: 24px;
}
QMessageBox QPushButton:hover {
    background-color: $PRIMARY_HOVER;
    color: #FFFFFF;
    border-color: $PRIMARY;
}
QMessageBox QPushButton:pressed {
    background-color: $PRIMARY;
    color: #FFFFFF;
}
QMessageBox QPushButton:default {
    background-color: $PRIMARY;
    color: #FFFFFF;
    border-color: $PRIMARY;
}

/* ==========================================================
   2. CONTENT SURFACES (SOLID, 16px, READABLE)
   ========================================================== */
.ContentSurface {
    background-color: $SURFACE;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_SURFACE;
}

.ContentElevated {
    background-color: $SURFACE_ELEVATED;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_SURFACE;
}

/* ==========================================================
   3. GLASS SURFACES (FUNCTIONAL LAYER ONLY, 24px)
   ========================================================== */
.GlassPanel,
QDockWidget > QWidget,
QDockWidget#SubtitleGenerationDock {
    background-color: $GLASS_SURFACE;
    border: 1px solid $GLASS_EDGE;
    border-top: 1px solid $GLASS_EDGE_TOP;
    border-radius: $RADIUS_FLOATING;
}

QDockWidget#SidebarDock {
    background: transparent;
    border: none;
    border-radius: 0px;
}

QDockWidget {
    background: transparent;
    color: $TEXT_PRIMARY;
}

QDockWidget::title {
    background: transparent;
    padding: $SPACE_SM $SPACE_MD;
    color: $TEXT_PRIMARY;
    font-weight: 600;
}

/* Window frame panels */
#SidebarFrame {
    background-color: $SURFACE;
    border-right: 1px solid $BORDER;
    border-top: none;
    border-bottom: none;
    border-left: none;
    border-radius: 0px;
}

#TopbarFrame {
    background-color: $SURFACE;
    border: none;
    border-bottom: 1px solid $BORDER;
}

#RightArea {
    background-color: $BG_APP;
    border: none;
}

#BottomFrame {
    background-color: $SURFACE;
    border: none;
    border-top: 1px solid $BORDER;
}

/* ==========================================================
   4. TYPOGRAPHY & LABELS
   ========================================================== */
QLabel[class="PageTitle"] {
    font-family: $FONT_DISPLAY;
    font-size: $FONT_PAGE_TITLE;
    font-weight: 600;
    color: $TEXT_PRIMARY;
}

QLabel[class="SectionTitle"] {
    font-family: $FONT_DISPLAY;
    font-size: $FONT_SECTION_TITLE;
    font-weight: 600;
    color: $TEXT_PRIMARY;
}

QLabel[class="Mono"],
QLineEdit[class="Mono"],
QPushButton[class="Mono"] {
    font-family: $FONT_MONO;
    font-size: $FONT_MONO_SIZE;
}

QLabel[class="Caption"] {
    font-size: $FONT_CAPTION;
    color: $TEXT_SECONDARY;
}

QLabel[class="Muted"] {
    color: $TEXT_MUTED;
}

QLabel[class="EmptyState"] {
    font-size: 15px;
    color: $TEXT_MUTED;
}

QLabel[class="Accent"] {
    color: $ACCENT;
    font-weight: 600;
}

QLabel[state="danger"] { color: $DANGER; }
QLabel[state="success"] { color: $SUCCESS; }
QLabel[state="warning"] { color: $WARNING; }
QLabel[state="muted"] { color: $TEXT_MUTED; }

/* ==========================================================
   5. GROUPING (SECTION SPACING INSTEAD OF BOXED BORDERS)
   ========================================================== */
QGroupBox {
    background: transparent;
    border: none;
    margin-top: $SPACE_LG;
    padding-top: $SPACE_SM;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 0px;
    padding: 0px;
    color: $TEXT_PRIMARY;
    font-size: $FONT_SECTION_TITLE;
    font-weight: 600;
}

QGroupBox:disabled::title {
    color: $TEXT_DISABLED;
}

/* ==========================================================
   6. TABS (8px STANDARD CONTROL GEOMETRY)
   ========================================================== */
QTabWidget::pane {
    border: none;
    background: transparent;
}

QTabBar::tab {
    background: transparent;
    color: $TEXT_SECONDARY;
    padding: 6px $SPACE_MD;
    margin: $SPACE_XS 2px;
    border: none;
    border-radius: $RADIUS_CONTROL;
    font-weight: 600;
    min-height: 20px;
}

QTabBar::tab:hover:!selected {
    background-color: $HOVER_OVERLAY;
    color: $TEXT_PRIMARY;
}

QTabBar::tab:selected {
    background-color: $SELECTED_SURFACE;
    color: $TEXT_PRIMARY;
    font-weight: 600;
}

QTabBar::scroller {
    width: 28px;
}

QTabBar QToolButton {
    background: transparent;
    border: none;
    color: $TEXT_PRIMARY;
}

QTabBar QToolButton:hover {
    background: $HOVER_OVERLAY;
}

/* ==========================================================
   7. BUTTONS (STANDARD 8px, PILL ONLY FOR PRIMARY ACTIONS)
   ========================================================== */
QPushButton {
    background-color: transparent;
    color: $TEXT_PRIMARY;
    border: 1px solid transparent;
    border-radius: $RADIUS_CONTROL;
    padding: 6px $SPACE_MD;
    font-weight: 600;
    min-height: 20px;
}

QPushButton:hover {
    background-color: $SURFACE_SOFT;
    border-color: $BORDER;
}

QPushButton:pressed {
    background-color: $SURFACE_ELEVATED;
}

QPushButton:disabled {
    color: $TEXT_DISABLED;
    background-color: transparent;
    border-color: transparent;
}

QPushButton:focus {
    border-color: $ACCENT;
}

/* Primary actions */
QPushButton#btn_primary,
QPushButton[variant="primary"],
QPushButton[variant="pill"] {
    background-color: $PRIMARY;
    color: #FFFFFF;
    border: 1px solid transparent;
    font-weight: 600;
}

QPushButton#btn_primary:hover,
QPushButton[variant="primary"]:hover,
QPushButton[variant="pill"]:hover {
    background-color: $PRIMARY_HOVER;
}

QPushButton#btn_primary:pressed,
QPushButton[variant="primary"]:pressed,
QPushButton[variant="pill"]:pressed {
    background-color: $PRIMARY_PRESSED;
}

QPushButton#btn_primary:focus,
QPushButton[variant="primary"]:focus,
QPushButton[variant="pill"]:focus {
    border: 1px solid $ACCENT;
}

QPushButton#btn_primary:disabled,
QPushButton[variant="primary"]:disabled,
QPushButton[variant="pill"]:disabled {
    background-color: $SURFACE_SOFT;
    color: $TEXT_DISABLED;
}

QPushButton[variant="pill"] {
    border-radius: $RADIUS_PILL;
}

/* Secondary controls */
QPushButton#btn_secondary,
QPushButton[variant="secondary"] {
    background-color: $SURFACE_ELEVATED;
    border: 1px solid $BORDER_MUTED;
}

QPushButton#btn_secondary:hover,
QPushButton[variant="secondary"]:hover {
    border-color: $ACCENT;
    background-color: $SURFACE_SOFT;
}

/* Semantic variants */
QPushButton[variant="success"] {
    background-color: $SUCCESS;
    color: $BG_APP;
    border: none;
}

QPushButton[variant="warning"],
QPushButton#btn_warning {
    background-color: $WARNING;
    color: $BG_APP;
    font-weight: 700;
    border: none;
}

QPushButton[variant="warning"]:hover,
QPushButton#btn_warning:hover {
    background-color: #D97706;
}

QPushButton[variant="danger"],
QPushButton#btn_danger {
    color: $DANGER;
    border: 1px solid $DANGER;
    background-color: transparent;
}

QPushButton[variant="danger"]:hover,
QPushButton#btn_danger:hover {
    background-color: $DANGER;
    color: #FFFFFF;
}

QPushButton[variant="danger"]:disabled,
QPushButton#btn_danger:disabled {
    color: $TEXT_DISABLED;
    border-color: $BORDER;
    background-color: $SURFACE_SOFT;
}

/* Compact icon / window buttons */
QPushButton[variant="icon"],
QPushButton[variant="window"],
QPushButton[variant="window-close"] {
    padding: 0px;
    color: $TEXT_SECONDARY;
    font-size: 16px;
    border-radius: $RADIUS_CONTROL;
    border: none;
}

QPushButton[variant="icon"]:hover,
QPushButton[variant="window"]:hover {
    background-color: $SURFACE_SOFT;
    color: $TEXT_PRIMARY;
}

QPushButton[variant="window-close"]:hover {
    background-color: $DANGER;
    color: #FFFFFF;
}

/* Handle toggle button for drawer */
QPushButton[variant="handle"] {
    background-color: $SURFACE_ELEVATED;
    border: 1px solid $BORDER;
    border-right: none;
    border-top-left-radius: $RADIUS_CONTROL;
    border-bottom-left-radius: $RADIUS_CONTROL;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    color: $TEXT_SECONDARY;
    padding: 0px;
    font-size: 16px;
}

QPushButton[variant="handle"]:hover {
    background-color: $SURFACE_SOFT;
    color: $TEXT_PRIMARY;
}

/* Liquid Nav Buttons (Sidebar Activity Bar with Spring Physics Underlay) */
QPushButton[variant="liquid-nav-btn"] {
    background-color: transparent;
    border: none;
    border-radius: $RADIUS_CONTROL;
    color: $TEXT_SECONDARY;
    font-size: 20px;
    font-weight: 500;
    padding: 0px;
}

QPushButton[variant="liquid-nav-btn"]:hover {
    background-color: transparent;
    border: none;
    color: $TEXT_PRIMARY;
}

QPushButton[variant="liquid-nav-btn"]:pressed {
    background-color: transparent;
    border: none;
    color: #FFFFFF;
}

QPushButton[variant="liquid-nav-btn"][active="true"] {
    background-color: transparent;
    border: none;
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton[variant="liquid-nav-btn"]:focus {
    border: none;
    outline: none;
}

/* Navigation item buttons (Sidebar Activity Bar - 8px Standard) */
QPushButton[variant="nav-item"] {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: $RADIUS_CONTROL;
    color: $TEXT_SECONDARY;
    font-size: 16px;
    font-weight: 500;
    padding: 0px;
}

QPushButton[variant="nav-item"]:hover {
    background-color: $HOVER_OVERLAY;
    border: 1px solid $GLASS_EDGE;
    color: $TEXT_PRIMARY;
}

QPushButton[variant="nav-item"]:pressed {
    background-color: $SURFACE_ELEVATED;
    color: #FFFFFF;
}

QPushButton[variant="nav-item"][active="true"] {
    background-color: $SELECTED_SURFACE;
    border: 1px solid rgba(56, 189, 248, 0.45);
    color: $ACCENT;
    font-weight: 600;
}

QPushButton[variant="nav-item"]:focus {
    border-color: $ACCENT;
}

/* Dropdown Menus (Project & Tools Menu in Topbar) */
QMenu {
    background-color: $SURFACE;
    border: 1px solid $BORDER_MUTED;
    border-radius: $RADIUS_CONTROL;
    padding: $SPACE_XS;
    color: $TEXT_PRIMARY;
}

QMenu::item {
    background: transparent;
    padding: 6px $SPACE_MD;
    margin: 1px 4px;
    border: 1px solid transparent;
    border-radius: $RADIUS_INNER;
    color: $TEXT_PRIMARY;
    font-size: $FONT_BODY;
}

QMenu::item:selected {
    background-color: $SURFACE_SOFT;
    border: 1px solid $BORDER;
    color: #FFFFFF;
}

QMenu::separator {
    height: 1px;
    background-color: $BORDER;
    margin: $SPACE_XS 0px;
}

/* ==========================================================
   8. INPUTS & CONTROLS (32px HEIGHT, 8px RADIUS, SOLID)
   ========================================================== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: $SURFACE_ELEVATED;
    color: $TEXT_PRIMARY;
    border: 1px solid $BORDER_MUTED;
    border-radius: $RADIUS_CONTROL;
    padding: 5px $SPACE_SM;
    min-height: 20px;
    selection-background-color: $PRIMARY;
}

QTextEdit, QPlainTextEdit {
    background-color: $SURFACE_ELEVATED;
    color: $TEXT_PRIMARY;
    border: 1px solid $BORDER_MUTED;
    border-radius: $RADIUS_CONTROL;
    padding: 4px $SPACE_SM;
    selection-background-color: $PRIMARY;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QTextEdit:focus, QPlainTextEdit:focus {
    border: 1.5px solid $ACCENT;
    background-color: $SURFACE_ELEVATED;
}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color: $TEXT_DISABLED;
}

QComboBox {
    padding-right: 24px;
}

QSpinBox, QDoubleSpinBox {
    padding-right: 28px;
}

QSpinBox QLineEdit, QDoubleSpinBox QLineEdit,
QSpinBox QLineEdit:focus, QDoubleSpinBox QLineEdit:focus {
    background: transparent;
    border: none;
    padding: 0px;
    min-height: 0px;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border-left: none;
    border-top-right-radius: $RADIUS_CONTROL;
    border-bottom-right-radius: $RADIUS_CONTROL;
    background: transparent;
}

QComboBox::down-arrow {
    image: url($CHEVRON_DOWN_ICON_URL);
    width: 10px;
    height: 10px;
    margin-right: 6px;
}

QComboBox QAbstractItemView {
    background-color: $SURFACE_ELEVATED;
    border: 1px solid $BORDER_MUTED;
    border-radius: $RADIUS_CONTROL;
    padding: $SPACE_XS;
    outline: 0px;
    selection-background-color: transparent;
    min-width: 110px;
}

QComboBox QAbstractItemView::item {
    padding: 6px $SPACE_SM;
    margin: 1px 2px;
    border-radius: $RADIUS_INNER;
    color: $TEXT_SECONDARY;
    min-height: 24px;
}

QComboBox QAbstractItemView::item:hover {
    background-color: $HOVER_OVERLAY;
    color: $TEXT_PRIMARY;
}

QComboBox QAbstractItemView::item:selected {
    background-color: $SURFACE_SOFT;
    border: 1px solid $BORDER_MUTED;
    border-radius: $RADIUS_INNER;
    color: $TEXT_PRIMARY;
    font-weight: 600;
}

/* ==========================================================
   9. CHECKBOX, RADIO, SLIDER (4px INNER RADIUS)
   ========================================================== */
QCheckBox, QRadioButton {
    spacing: $SPACE_SM;
    color: $TEXT_PRIMARY;
}

QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid $BORDER_MUTED;
    background-color: $SURFACE_ELEVATED;
}

QCheckBox::indicator {
    border-radius: $RADIUS_INNER;
}

QRadioButton::indicator {
    border-radius: 8px;
}

QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: $ACCENT;
}

QCheckBox::indicator:checked {
    background-color: $ACCENT;
    border-color: $ACCENT;
    image: url($CHECK_ICON_URL);
}

QRadioButton::indicator:checked {
    background-color: qradialgradient(
        cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 $ACCENT, stop:0.46 $ACCENT,
        stop:0.54 $SURFACE_ELEVATED, stop:1 $SURFACE_ELEVATED
    );
    border: 1.5px solid $ACCENT;
}

QCheckBox[settingsCheckbox="true"]:disabled {
    color: $TEXT_DISABLED;
}

QCheckBox[settingsCheckbox="true"]::indicator:unchecked {
    background-color: $SURFACE_SOFT;
    border: 1px solid $TEXT_MUTED;
    border-radius: $RADIUS_INNER;
}

QCheckBox[settingsCheckbox="true"]::indicator:unchecked:disabled {
    background-color: $SURFACE;
    border: 1px solid $TEXT_DISABLED;
}

QSlider::groove:horizontal {
    height: 4px;
    border-radius: 2px;
    background: $SURFACE_SOFT;
}

QSlider::sub-page:horizontal {
    background: $PRIMARY;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: $TEXT_PRIMARY;
    width: 12px;
    height: 12px;
    margin: -4px 0px;
    border-radius: 6px;
}

QSlider::handle:horizontal:hover {
    background: $ACCENT;
}

/* ==========================================================
   10. LISTS, TABLES, PROGRESS BARS
   ========================================================== */
QListWidget, QListView {
    background: transparent;
    border: none;
    outline: none;
}

QListWidget::item, QListView::item {
    padding: $SPACE_SM $SPACE_MD;
    margin-bottom: $SPACE_XS;
    border: 1px solid transparent;
    border-radius: $RADIUS_CONTROL;
    color: $TEXT_SECONDARY;
}

QListWidget::item:hover:!selected, QListView::item:hover:!selected {
    background-color: $HOVER_OVERLAY;
    border: 1px solid $GLASS_EDGE;
    color: $TEXT_PRIMARY;
}

QListWidget::item:selected, QListView::item:selected {
    background-color: $SELECTED_SURFACE;
    border: 1px solid rgba(56, 189, 248, 0.45);
    color: $TEXT_PRIMARY;
    font-weight: 600;
}

QTableWidget, QTableView {
    background-color: $SURFACE;
    color: $TEXT_PRIMARY;
    border: none;
    gridline-color: $BORDER;
    selection-background-color: #1A313E;
    selection-color: $TEXT_PRIMARY;
    outline: none;
}

QTableWidget::item, QTableView::item {
    outline: none;
    border: none;
    padding: 4px 8px;
}

/* Opaque alpha-blended Sky Cyan tint (#38BDF8 @ 16%/11% over $SURFACE #14161B)
   prevents Qt Windows 11 native QStyle from painting per-cell vertical indicator bars */
QTableWidget::item:selected, QTableView::item:selected {
    background-color: #1A313E;
    color: $TEXT_PRIMARY;
}

QTableWidget::item:selected:!active, QTableView::item:selected:!active {
    background-color: #182833;
    color: $TEXT_PRIMARY;
}

QTableWidget::item:hover:!selected, QTableView::item:hover:!selected {
    background-color: $SURFACE_ELEVATED;
}

QHeaderView::section {
    background-color: $SURFACE;
    color: $TEXT_SECONDARY;
    border: none;
    border-bottom: 1px solid $BORDER;
    padding: 6px $SPACE_SM;
    font-weight: 600;
}

QProgressBar {
    background-color: $SURFACE_SOFT;
    border: 1px solid $BORDER;
    border-radius: $RADIUS_INNER;
    min-height: 18px;
    text-align: center;
    color: #FFFFFF;
    font-size: 11px;
    font-weight: 700;
}

QProgressBar::chunk {
    background-color: $PRIMARY;
    border-radius: $RADIUS_INNER;
}

/* ==========================================================
   11. SCROLLBARS & SPLITTERS
   ========================================================== */
QScrollBar:vertical, QScrollBar:horizontal {
    border: none;
    background: transparent;
    margin: 0px;
}

QScrollBar:vertical { width: 8px; }
QScrollBar:horizontal { height: 8px; }

QScrollBar::handle {
    background: $SURFACE_SOFT;
    border-radius: $RADIUS_INNER;
}

QScrollBar::handle:hover {
    background: $TEXT_DISABLED;
}

QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {
    background: none;
    border: none;
}

QSplitter::handle {
    background-color: transparent;
    margin: 1px 0px;
}

QSplitter::handle:hover {
    background-color: $ACCENT;
}

QSplitter::handle:horizontal { width: 3px; }
QSplitter::handle:vertical { height: 3px; }
""")

_WALLPAPER = Template("""
QMainWindow {
    background-color: #000000;
    border-image: url(liquid_wallpaper.jpg) 0 0 0 0 stretch stretch;
}
QMainWindow > QDockWidget#SidebarDock,
QDockWidget#SubtitleGenerationDock {
    background: transparent;
}
""")


class LiquidThemeEngine:
    @staticmethod
    def compile_stylesheet(wallpaper: bool = False) -> str:
        v = _vars()
        return _QSS.substitute(v) + (_WALLPAPER.substitute(v) if wallpaper else "")


class SpotlightEventFilter(QObject):
    """Event filter tạo hiệu ứng spotlight bắt sáng theo con trỏ chuột (FR-03).
    - Throttling 60 FPS: chỉ trigger repaint nếu delta >= 16ms kể từ frame trước.
    - Xuyên thấu tuyệt đối (Transparency Rule): Luôn return False cho mouse press, release,
      wheel, context menu, key events để widget con xử lý 100% tự nhiên không bị chặn.
    - Khi chuột rời widget (QEvent.Leave), xóa hover_pos (None) và update().
    """
    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.timer = QElapsedTimer()
        self.timer.start()
        self.hover_pos: QPoint | None = None
        self.last_update_ms = 0
        self.is_hovered = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        t = event.type()
        if t == QEvent.MouseMove:
            self.is_hovered = True
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            self.hover_pos = pos
            elapsed = self.timer.elapsed()
            if elapsed - self.last_update_ms >= 16:
                self.last_update_ms = elapsed
                if isinstance(watched, QWidget):
                    watched.update()
            return False

        elif t == QEvent.Enter:
            self.is_hovered = True
            if hasattr(event, "position"):
                self.hover_pos = event.position().toPoint()
            elif hasattr(event, "pos"):
                self.hover_pos = event.pos()
            if isinstance(watched, QWidget):
                watched.update()
            return False

        elif t == QEvent.Leave:
            self.is_hovered = False
            self.hover_pos = None
            if isinstance(watched, QWidget):
                watched.update()
            return False

        return False


def apply_spotlight_effect(widget: QWidget) -> SpotlightEventFilter:
    """Gắn SpotlightEventFilter vào widget để theo dõi hover bắt sáng với 60 FPS throttling."""
    filter_obj = SpotlightEventFilter(widget)
    widget.installEventFilter(filter_obj)
    widget.setMouseTracking(True)
    widget._spotlight_filter = filter_obj
    return filter_obj


def draw_spotlight(
    painter: QPainter,
    widget: QWidget,
    filter_obj: SpotlightEventFilter,
    radius: int = 120,
    color: QColor = None,
):
    """Vẽ radial spotlight gradient mềm mại quanh vị trí con trỏ chuột."""
    if not filter_obj.is_hovered or filter_obj.hover_pos is None:
        return
    pos = filter_obj.hover_pos
    if color is None:
        color = QColor(56, 189, 248, 25)
    gradient = QRadialGradient(QPointF(pos), radius)
    gradient.setColorAt(0.0, color)
    gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.save()
    painter.setBrush(gradient)
    painter.setPen(Qt.NoPen)
    painter.drawRect(widget.rect())
    painter.restore()


class GlobalSpotlightOverlay(QWidget):
    """Lớp phủ toàn cục tạo hiệu ứng đèn rọi Spotlight Chuột 60 FPS (FR-03).
    - Xuyên thấu sự kiện chuột 100% (WA_TransparentForMouseEvents = True)
    - Throttling 60 FPS (delta >= 16ms)
    - Quầng sáng Sky Cyan (#38BDF8) bán kính radius=120px
    """
    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setObjectName("global_spotlight_overlay")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.timer = QElapsedTimer()
        self.timer.start()
        self.last_update_ms = 0
        self.cursor_pos: QPoint | None = None
        self.radius = 120
        self.spotlight_color = QColor(56, 189, 248, 25)
        self.is_active = False

    def update_cursor_pos(self, pos: QPoint | None):
        """Cập nhật tọa độ chuột với throttling 60 FPS (>= 16ms)."""
        if not self.is_active or pos is None:
            return
        self.cursor_pos = pos
        elapsed = self.timer.elapsed()
        if elapsed - self.last_update_ms >= 16:
            self.last_update_ms = elapsed
            self.update()

    def clear_cursor_pos(self):
        """Xóa tọa độ chuột khi rời khỏi ứng dụng."""
        if self.cursor_pos is not None:
            self.cursor_pos = None
            self.update()

    def paintEvent(self, event):
        if not self.is_active or self.cursor_pos is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        gradient = QRadialGradient(QPointF(self.cursor_pos), float(self.radius))
        gradient.setColorAt(0.0, self.spotlight_color)
        gradient.setColorAt(1.0, QColor(56, 189, 248, 0))
        painter.setBrush(gradient)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(self.cursor_pos, self.radius, self.radius)
        painter.end()
