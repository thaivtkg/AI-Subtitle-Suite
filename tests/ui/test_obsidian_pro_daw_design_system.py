# -*- coding: utf-8 -*-
"""Verification suite for Option A: Obsidian Pro DAW design system upgrade."""

from PySide6.QtCore import Qt, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

from ui.liquid_nav import LiquidNavWidget
from ui.player.timeline_widget import TimelineWidget
from ui.player.video_player import VideoPlayerWidget
from ui.SubEditor import SubtitleEditorWidget
from ui.theme import Theme
from ui.toast import Toast
from ui.widgets.design_tokens import ColorToken, RadiusToken, SizeToken, TypographyToken
from ui.widgets.icons import _ICON_SVGS, get_icon
from ui.widgets.liquid_theme_engine import LiquidThemeEngine


def _relative_luminance(hex_color: str) -> float:
    c = QColor(hex_color)
    channels = []
    for v in (c.redF(), c.greenF(), c.blueF()):
        channels.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_obsidian_pro_daw_color_tokens():
    assert ColorToken.BG_APP == "#0C0D10"
    assert ColorToken.SURFACE == "#14161B"
    assert ColorToken.SURFACE_ELEVATED == "#1C1F26"
    assert ColorToken.SURFACE_SOFT == "#262A34"
    assert ColorToken.BORDER == "#232732"
    assert ColorToken.BORDER_MUTED == "#343A49"
    assert ColorToken.PRIMARY == "#5B5BF0"
    assert ColorToken.PRIMARY_HOVER == "#6E6EF5"
    assert ColorToken.ACCENT == "#38BDF8"
    assert ColorToken.SUCCESS == "#10B981"
    assert ColorToken.WARNING == "#F59E0B"
    assert ColorToken.DANGER == "#EF4444"
    assert ColorToken.TEXT_PRIMARY == "#F3F5F8"
    assert ColorToken.TEXT_SECONDARY == "#9CA3B2"
    assert ColorToken.TEXT_MUTED == "#6E7687"

    # Backward-compatible Theme aliases
    assert Theme.BG_APP == ColorToken.BG_APP
    assert Theme.SURFACE == ColorToken.SURFACE
    assert Theme.PRIMARY_PURPLE == ColorToken.PRIMARY
    assert Theme.CYAN == ColorToken.ACCENT


def test_obsidian_pro_daw_wcag_contrast_ratios():
    assert _contrast_ratio(ColorToken.TEXT_PRIMARY, ColorToken.BG_APP) >= 15.0
    assert _contrast_ratio(ColorToken.TEXT_SECONDARY, ColorToken.BG_APP) >= 7.0
    # Approved Option A token #6E7687 measures ~4.26:1 on #0C0D10 (large/hint text)
    assert _contrast_ratio(ColorToken.TEXT_MUTED, ColorToken.BG_APP) >= 4.2
    assert _contrast_ratio(ColorToken.ACCENT, ColorToken.BG_APP) >= 9.0
    assert _contrast_ratio(ColorToken.TEXT_PRIMARY, ColorToken.SURFACE) >= 14.0


def test_stylesheet_compiles_with_obsidian_tokens_and_zero_qt_warnings(qapp):
    css = LiquidThemeEngine.compile_stylesheet()
    assert "$" not in css
    assert ColorToken.BG_APP in css
    assert ColorToken.SURFACE in css
    assert ColorToken.BORDER_MUTED in css
    assert ColorToken.PRIMARY in css
    assert f"border: 1.5px solid {ColorToken.ACCENT}" in css
    assert TypographyToken.FONT_MONO in css
    assert f"border-radius: {RadiusToken.CONTROL}px" in css
    assert SizeToken.CONTROL_HEIGHT == 32

    warnings = []
    qInstallMessageHandler(
        lambda t, c, m: warnings.append(m) if t != QtMsgType.QtDebugMsg else None
    )
    try:
        host = QWidget()
        host.setStyleSheet(css)
        inp = QLineEdit(host)
        btn = QPushButton("Generate", host)
        btn.setProperty("variant", "primary")
        host.show()
        qapp.processEvents()
        host.close()
    finally:
        qInstallMessageHandler(None)
    assert [w for w in warnings if "stylesheet" in w.lower() or "parse" in w.lower()] == []


def test_tabular_monospace_font_applied_to_timecodes(qapp):
    mono = Theme.mono_font(9)
    assert mono.fixedPitch() is True

    editor = SubtitleEditorWidget()
    editor._load_segments(
        [{"id": "s1", "stt": "1", "start": "00:01:35,270", "end": "00:01:38,070", "text": "Hello"}],
        "sample.srt",
    )
    try:
        assert editor.table.item(0, editor.COL_STT).font().fixedPitch() is True
        assert editor.table.item(0, editor.COL_START).font().fixedPitch() is True
        assert editor.table.item(0, editor.COL_END).font().fixedPitch() is True
        assert editor.table.item(0, editor.COL_DUR).font().fixedPitch() is True
        assert editor.current_editor.lbl_duration.font().fixedPitch() is True
    finally:
        editor.close()

    timeline = TimelineWidget()
    try:
        assert timeline.container.start_range_edit.font().fixedPitch() is True
        assert timeline.container.end_range_edit.font().fixedPitch() is True
        assert timeline.container.range_duration.font().fixedPitch() is True
    finally:
        timeline.close()

    player = VideoPlayerWidget()
    try:
        assert player.lbl_time.font().fixedPitch() is True
    finally:
        player.close()


def test_svg_icons_and_nav_rail_render_cleanly(qapp):
    required_icons = (
        "dashboard",
        "video",
        "check-circle",
        "list",
        "export",
        "settings",
        "help",
        "pin",
        "pip",
        "dock",
        "headphones",
        "alert-triangle",
        "x-circle",
        "info",
        "undo",
        "file-text",
    )
    for icon_name in required_icons:
        assert icon_name in _ICON_SVGS, f"Icon '{icon_name}' missing from _ICON_SVGS (would silently fall back)"
        icon = get_icon(icon_name, ColorToken.ACCENT, 16)
        assert not icon.isNull(), f"Icon '{icon_name}' failed to render"

    nav = LiquidNavWidget()
    try:
        for tab in nav.tabs:
            assert tab["icon_name"] in _ICON_SVGS, f"Nav tab {tab['id']} icon '{tab['icon_name']}' not registered"
        nav.show()
        nav.set_active_tab(1)
        qapp.processEvents()
        assert nav.active_index == 1
        assert set(nav.btn_map.keys()) == {0, 1, 2, 3, 5, 6, 10}
        assert nav.btn_map[10].toolTip() == "Rà soát phụ đề"

        emitted_tabs = []
        nav.tab_changed.connect(emitted_tabs.append)
        nav.set_active_tab(10)
        qapp.processEvents()
        assert nav.active_index == 2
        assert nav.tabs[nav.active_index]["id"] == 10

        QTest.mouseClick(nav.btn_map[10], Qt.LeftButton)
        qapp.processEvents()
        assert emitted_tabs == [10]
        assert nav.active_index == 2

        pix = nav.grab()
        assert not pix.isNull()
        assert nav.width() == 64
        assert round(pix.width() / pix.devicePixelRatio()) == 64
    finally:
        nav.close()


def test_toast_renders_with_svg_icons_for_all_types(qapp):
    parent = QWidget()
    try:
        for toast_type in ("success", "error", "warning", "info"):
            toast = Toast(parent, f"Message {toast_type}", type=toast_type, duration=100)
            toast.close()
    finally:
        parent.close()


def test_hidpi_svg_icons_render_at_2x_backing_scale(qapp):
    from PySide6.QtCore import QSize

    for name in ("play", "pause", "chevron-left", "chevron-right", "dashboard", "video"):
        icon = get_icon(name, "#FFFFFF", 16)
        assert not icon.isNull()
        # Verify 2x backing pixmap is stored inside QIcon for sharp HiDPI rendering
        pix = icon.pixmap(QSize(16, 16), 2.0)
        assert pix.width() == 32 and pix.height() == 32
        assert pix.devicePixelRatio() == 2.0


def test_radio_button_checked_state_is_visibly_distinct(qapp):
    from PySide6.QtWidgets import QRadioButton, QVBoxLayout

    css = LiquidThemeEngine.compile_stylesheet()
    assert "QRadioButton::indicator:checked" in css

    host = QWidget()
    host.setStyleSheet(css)
    lay = QVBoxLayout(host)
    rb_checked = QRadioButton("Checked")
    rb_checked.setChecked(True)
    rb_unchecked = QRadioButton("Unchecked")
    lay.addWidget(rb_checked)
    lay.addWidget(rb_unchecked)
    host.resize(220, 100)
    host.show()
    qapp.processEvents()
    try:
        img_c = rb_checked.grab().toImage()
        img_u = rb_unchecked.grab().toImage()
        diff = 0
        for y in range(min(img_c.height(), img_u.height())):
            for x in range(min(28, img_c.width(), img_u.width())):
                if img_c.pixelColor(x, y) != img_u.pixelColor(x, y):
                    diff += 1
        assert diff > 20, f"Checked QRadioButton indicator must be visibly distinct (diff={diff})"
    finally:
        host.close()


def test_table_selection_hover_scoped_and_no_windows11_cell_bars(qapp):
    from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem

    css = LiquidThemeEngine.compile_stylesheet()
    assert "QTableWidget::item:hover:!selected" in css
    assert "QPushButton[variant=\"primary\"]:focus" in css

    table = QTableWidget(2, 4)
    table.setShowGrid(False)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(36)
    table.setStyleSheet(css)
    for col in range(4):
        table.setItem(0, col, QTableWidgetItem(f"Cell {col}"))
    table.selectRow(0)
    table.resize(420, 120)
    table.show()
    qapp.processEvents()
    try:
        img = table.grab().toImage()
        y_mid = min(img.height() - 5, int(65 * (img.devicePixelRatio() / 1.25)) if img.devicePixelRatio() else 65)
        stray_bars = [
            x
            for x in range(img.width())
            if (
                abs(img.pixelColor(x, y_mid).red() - 17) < 12
                and abs(img.pixelColor(x, y_mid).green() - 168) < 12
                and abs(img.pixelColor(x, y_mid).blue() - 192) < 12
            )
        ]
        assert stray_bars == [], f"Unexpected Windows 11 per-cell vertical indicator bars at x={stray_bars}"
    finally:
        table.close()


def test_current_subtitle_editor_does_not_crush_text_edit_when_cps_warning_visible(qapp):
    editor = SubtitleEditorWidget()
    editor.resize(760, 420)
    editor.show()
    editor._load_segments(
        [
            {
                "id": "s1",
                "stt": "1024",
                "start": "00:44:36,200",
                "end": "00:44:37,100",
                "text": "Câu dài quá mức để kiểm tra cảnh báo CPS cao trên thanh editor!",
            }
        ],
        "sample.srt",
    )
    editor.select_segment(0)
    qapp.processEvents()
    try:
        assert not editor.current_editor.lbl_cps.isHidden()
        assert not editor.current_editor.btn_smart_split.isHidden()
        assert editor.current_editor.text_edit.width() >= 500
    finally:
        editor.close()


def test_timeline_gap_row_fits_1280px_window_without_clipping(qapp):
    from core.timeline.timeline_data_provider import TimelineDataProvider

    provider = TimelineDataProvider()
    provider.load_runtime_data(
        [{"id": "s1", "stt": "1024", "start": "00:00:05,000", "end": "00:00:09,000", "text": "Test"}],
        60000,
    )
    timeline = TimelineWidget()
    timeline.resize(1216, 220)
    timeline.show()
    try:
        timeline.load_project_data(60000, provider.get_all_segments())
        timeline.container.track.set_selection({"s1"})
        timeline.update_playhead(7000)
        timeline.refresh_segment_focus()
        qapp.processEvents()
        gap_row = timeline.container.gap_row
        assert not gap_row.isHidden()
        assert gap_row.sizeHint().width() <= 1216, (
            f"Timeline gap_row ({gap_row.sizeHint().width()}px) overflows 1216px viewport at 1280px window width"
        )
        assert gap_row.height() <= 44, (
            f"Timeline gap_row height ({gap_row.height()}px) exploded vertically"
        )
    finally:
        timeline.close()


def test_missing_media_dialog_scoped_cards_and_escaped_ampersand(qapp):
    from PySide6.QtWidgets import QFrame
    from ui.dialogs.missing_media_dialog import MissingMediaDialog

    dlg = MissingMediaDialog(
        project_name="EP14",
        missing_path="D:/Missing/EP14.mp4",
        suggested_path="D:/Found/EP14.mp4",
    )
    try:
        missing_card = dlg.findChild(QFrame, "missing_path_card")
        sugg_card = dlg.findChild(QFrame, "suggested_path_card")
        assert missing_card is not None
        assert sugg_card is not None
        assert "QFrame#missing_path_card" in missing_card.styleSheet()
        assert "#1E293B" not in missing_card.styleSheet()
        assert "QFrame#suggested_path_card" in sugg_card.styleSheet()
        assert "&&" in dlg.btn_open_no_video.text()
    finally:
        dlg.close()
