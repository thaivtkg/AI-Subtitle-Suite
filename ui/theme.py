from ui.widgets.design_tokens import ColorToken as C, TypographyToken as T
from ui.widgets.liquid_theme_engine import LiquidThemeEngine


class Theme:
    """Backward-compatible color aliases.

    Values live in ui.widgets.design_tokens (single source of truth).
    Stylesheets are compiled by ui.widgets.liquid_theme_engine.LiquidThemeEngine.
    """

    BG_APP = C.BG_APP
    SURFACE = C.SURFACE
    SURFACE_MAIN = C.SURFACE
    SURFACE_ELEVATED = C.SURFACE_ELEVATED
    SURFACE_SOFT = C.SURFACE_SOFT

    PRIMARY_PURPLE = C.PRIMARY
    PRIMARY_HOVER = C.PRIMARY_HOVER
    PRIMARY_PRESSED = C.PRIMARY_PRESSED
    PRIMARY_PINK = C.PRIMARY_PINK
    PRIMARY_GRADIENT = C.PRIMARY_GRADIENT
    PRIMARY_GREEN = C.PRIMARY_GREEN

    CYAN = C.ACCENT
    ACCENT = C.ACCENT
    ACCENT_HOVER = C.ACCENT_HOVER
    SUCCESS = C.SUCCESS
    DANGER = C.DANGER
    WARNING = C.WARNING
    INFO = C.INFO

    TEXT_PRIMARY = C.TEXT_PRIMARY
    TEXT_SECONDARY = C.TEXT_SECONDARY
    TEXT_MUTED = C.TEXT_MUTED
    TEXT_DISABLED = C.TEXT_DISABLED
    BORDER = C.BORDER
    BORDER_MUTED = C.BORDER_MUTED

    FONT_FAMILY = T.FONT_FAMILY
    FONT_DISPLAY = T.FONT_DISPLAY
    FONT_MONO = T.FONT_MONO

    @staticmethod
    def mono_font(point_size: int = 9, bold: bool = False):
        """Return a tabular-friendly monospace QFont for timecodes and numeric metrics."""
        from PySide6.QtGui import QFont
        font = QFont("Cascadia Mono", point_size)
        font.setFamilies(["Cascadia Mono", "JetBrains Mono", "Consolas", "Courier New"])
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        if bold:
            font.setBold(True)
        return font

    @classmethod
    def get_global_stylesheet(cls):
        return LiquidThemeEngine.compile_stylesheet()

    @classmethod
    def get_liquid_stylesheet(cls):
        return LiquidThemeEngine.compile_stylesheet(wallpaper=True)
