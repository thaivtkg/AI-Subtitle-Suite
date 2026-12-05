# -*- coding: utf-8 -*-
from __future__ import annotations


# --- gui/drivers/qt_driver.py ---
# -*- coding: utf-8 -*-
"""
Qt Desktop Test Driver (Selenium WebDriver equivalent for PySide6 Desktop Apps).
Provides unified DOM-like element locating, user interaction simulation (click, type),
and assertions across hybrid QWidget and Qt Quick / QML hierarchies.
"""
from typing import Callable, Optional, Type, TypeVar, Any
from PySide6.QtCore import Qt, QObject, QPoint, QPointF
from PySide6.QtWidgets import QWidget, QLineEdit, QTextEdit, QLabel, QPushButton, QTableWidget, QApplication
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtTest import QTest

T = TypeVar("T", bound=QObject)


class QtDriver:
    """
    Selenium WebDriver equivalent for PySide6 Desktop Applications.
    Wraps qtbot / QTest primitives to provide a clean, declarative automation interface.
    """

    def __init__(self, root_window: QWidget, qtbot: Any = None):
        self.root_window = root_window
        self.qtbot = qtbot

    # =========================================================================
    # 1. ELEMENT LOCATORS (Selenium find_element / find_elements equivalents)
    # =========================================================================

    def find_widget(
        self,
        selector: str,
        parent: Optional[QWidget] = None,
        widget_type: Optional[Type[T]] = None,
        root: Optional[QWidget] = None,
    ) -> T:
        """
        Locates a QWidget by objectName (e.g., 'txt_current_sub_content' or '#txt_current_sub_content').
        Raises LookupError if not found (equivalent to NoSuchElementException).
        """
        search_root = root or parent or self.root_window
        obj_name = selector.lstrip("#")
        target_type = widget_type or QWidget

        found = search_root.findChild(target_type, obj_name)
        if found is None:
            # Fallback: search by accessibility name or custom property
            for child in search_root.findChildren(target_type):
                if (
                    child.objectName() == obj_name
                    or child.accessibleName() == obj_name
                    or child.property("automationId") == obj_name
                ):
                    return child

            raise LookupError(
                f"[QtDriver] Widget not found: selector='{selector}', "
                f"type={target_type.__name__}, search_root={search_root.objectName() or search_root.__class__.__name__}"
            )
        return found

    def find_widgets(
        self,
        selector: str,
        parent: Optional[QWidget] = None,
        widget_type: Optional[Type[T]] = None,
    ) -> list[T]:
        """Locates all QWidgets matching objectName or selector."""
        search_root = parent or self.root_window
        obj_name = selector.lstrip("#")
        target_type = widget_type or QWidget
        return [w for w in search_root.findChildren(target_type) if w.objectName() == obj_name]

    def find_qml_item(
        self,
        object_name: str,
        root_item: Optional[QQuickItem] = None,
        quick_widget: Optional[QQuickWidget] = None,
    ) -> QQuickItem:
        """
        Locates a QQuickItem inside QML scene by objectName.
        Raises LookupError if not found.
        """
        if root_item is None:
            qw = quick_widget or self.root_window.findChild(QQuickWidget)
            if qw is None or qw.rootObject() is None:
                raise LookupError(f"[QtDriver] Cannot find QQuickWidget or root QML object to search for '{object_name}'")
            root_item = qw.rootObject()

        # Qt C++ findChild on QQuickItem
        found = root_item.findChild(QQuickItem, object_name)
        if found is not None:
            return found

        # Recursive traversal through childItems() fallback
        def _search_children(parent_item: QQuickItem) -> Optional[QQuickItem]:
            for child in parent_item.childItems():
                if child.objectName() == object_name:
                    return child
                sub = _search_children(child)
                if sub is not None:
                    return sub
            return None

        found = _search_children(root_item)
        if found is None:
            raise LookupError(f"[QtDriver] QML item '{object_name}' not found in QML Scene Graph")
        return found

    # =========================================================================
    # 2. USER INTERACTIONS (Selenium click, send_keys, clear equivalents)
    # =========================================================================

    def click(self, target: QWidget | QQuickItem, delay_ms: int = 20) -> None:
        """Simulates native user mouse click on QWidget or QQuickItem."""
        if isinstance(target, QWidget):
            if self.qtbot:
                self.qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
            else:
                QTest.mouseClick(target, Qt.MouseButton.LeftButton)
        elif isinstance(target, QQuickItem):
            # Locate enclosing QQuickWidget
            qw = self.root_window.findChild(QQuickWidget)
            if qw is not None:
                center_f = target.mapToScene(QPointF(target.width() / 2, target.height() / 2))
                center_p = center_f.toPoint()
                QTest.mouseClick(qw, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center_p)
            elif hasattr(target, "clicked"):
                target.clicked.emit()
            elif hasattr(target, "triggered"):
                target.triggered.emit()

        if delay_ms > 0:
            self.wait_ms(delay_ms)

    def type_text(
        self,
        target: QWidget | QQuickItem,
        text: str,
        clear_first: bool = False,
        delay_ms: int = 20,
    ) -> None:
        """
        Simulates typing text into QLineEdit, QTextEdit, or QML TextInput/TextArea.
        Supports full Unicode text (Vietnamese, Japanese, Chinese) without crashing Qt C++ key mapping.
        """
        if isinstance(target, QLineEdit):
            target.setFocus()
            if clear_first:
                target.clear()
            target.insert(text)
        elif isinstance(target, QTextEdit):
            target.setFocus()
            if clear_first:
                target.clear()
            cursor = target.textCursor()
            cursor.insertText(text)
            target.setTextCursor(cursor)
        elif isinstance(target, QQuickItem):
            # QML TextInput / TextArea
            target.setProperty("focus", True)
            if clear_first:
                target.setProperty("text", "")
            if hasattr(target, "setProperty"):
                target.setProperty("text", text)

        if delay_ms > 0:
            self.wait_ms(delay_ms)

    def get_text(self, target: QWidget | QQuickItem) -> str:
        """Extracts text content uniformly from QWidget or QML item."""
        if isinstance(target, QTextEdit):
            return target.toPlainText()
        elif isinstance(target, (QLineEdit, QLabel, QPushButton)):
            return target.text()
        elif isinstance(target, QQuickItem):
            val = target.property("text")
            return str(val) if val is not None else ""
        elif hasattr(target, "text"):
            return str(target.text())
        elif hasattr(target, "toPlainText"):
            return str(target.toPlainText())
        return ""

    # =========================================================================
    # 3. SYNCHRONIZATION & WAITS (Selenium WebDriverWait equivalents)
    # =========================================================================

    def wait_until(
        self,
        condition_fn: Callable[[], bool],
        timeout_ms: int = 5000,
        poll_interval_ms: int = 50,
        message: str = "Condition not met before timeout",
    ) -> None:
        """Waits until callable returns True, processing Qt events cooperatively."""
        if self.qtbot:
            self.qtbot.waitUntil(condition_fn, timeout=timeout_ms)
        else:
            from PySide6.QtCore import QElapsedTimer
            timer = QElapsedTimer()
            timer.start()
            while not condition_fn():
                if timer.elapsed() > timeout_ms:
                    raise TimeoutError(f"[QtDriver] Timeout ({timeout_ms}ms): {message}")
                QTest.qWait(poll_interval_ms)

    def wait_ms(self, ms: int) -> None:
        """Cooperative wait processing the Qt Event Loop."""
        if self.qtbot:
            self.qtbot.wait(ms)
        else:
            QTest.qWait(ms)

    # =========================================================================
    # 4. ASSERTIONS
    # =========================================================================

    def assert_visible(self, target: QWidget | QQuickItem, expected: bool = True) -> None:
        if isinstance(target, QWidget):
            assert target.isVisible() == expected, f"[QtDriver] Expected {target.objectName()} visible={expected}, got {target.isVisible()}"
        elif isinstance(target, QQuickItem):
            vis = bool(target.property("visible"))
            assert vis == expected, f"[QtDriver] Expected QML item {target.objectName()} visible={expected}, got {vis}"

    def assert_enabled(self, target: QWidget | QQuickItem, expected: bool = True) -> None:
        if isinstance(target, QWidget):
            assert target.isEnabled() == expected, f"[QtDriver] Expected {target.objectName()} enabled={expected}, got {target.isEnabled()}"
        elif isinstance(target, QQuickItem):
            en = bool(target.property("enabled"))
            assert en == expected, f"[QtDriver] Expected QML item {target.objectName()} enabled={expected}, got {en}"

    def assert_text(self, target: QWidget | QQuickItem, expected_text: str) -> None:
        actual = self.get_text(target)
        assert actual == expected_text, f"[QtDriver] Expected text '{expected_text}', got '{actual}' on {target.objectName()}"



# --- gui/pages/base_page.py ---
# -*- coding: utf-8 -*-
"""
Base Page Object for PySide6 Desktop GUI Automation.
Wraps the QtDriver and provides common page behaviors.
"""
from typing import Optional, Any
from PySide6.QtWidgets import QWidget



class BasePage:
    """Base class for all Page Objects in the AI Subtitle Suite GUI test suite."""

    def __init__(self, driver: QtDriver):
        self.driver = driver
        self.window = driver.root_window

    def wait_ms(self, ms: int) -> None:
        self.driver.wait_ms(ms)

    def wait_until(self, condition_fn, timeout_ms: int = 5000, message: str = "") -> None:
        self.driver.wait_until(condition_fn, timeout_ms=timeout_ms, message=message)



# --- gui/pages/sub_editor_page.py ---
# -*- coding: utf-8 -*-
"""
Page Object for Subtitle Editor (SubtitleEditorWidget & CurrentSubtitleEditor).
Encapsulates UI interaction with table rows, editor input fields, timing controls,
and manual timing buttons.
"""
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget, QTextEdit, QLineEdit, QLabel, QPushButton




class SubEditorPage(BasePage):
    """Page Object for Subtitle Editor in Subtitle Studio."""

    # Locators (objectName identifiers)
    LOC_TXT_CONTENT = "txt_current_sub_content"
    LOC_INP_START = "inp_current_sub_start"
    LOC_INP_END = "inp_current_sub_end"
    LOC_LBL_DURATION = "lbl_current_sub_duration"
    LOC_LBL_TITLE = "lbl_current_sub_title"
    LOC_BTN_SCAN = "btn_current_sub_scan"
    LOC_TABLE = "table_subtitles"
    LOC_BTN_PREV = "btn_prev_segment"
    LOC_BTN_NEXT = "btn_next_segment"
    LOC_BTN_ADD_TIMING = "btn_add_manual_timing"
    LOC_CHIP_FILTER_ALL = "chip_filter_all"
    LOC_CHIP_FILTER_EMPTY = "chip_filter_empty"
    LOC_CHIP_FILTER_OVERLAP = "chip_filter_overlap"
    LOC_CHIP_FILTER_DURATION = "chip_filter_duration"
    LOC_CHIP_FILTER_UNTRANSLATED = "chip_filter_untranslated"
    LOC_TIME_RANGE_START = "subtitleTimeRangeStart"
    LOC_TIME_RANGE_END = "subtitleTimeRangeEnd"

    def __init__(self, driver: QtDriver, sub_editor_widget=None):
        super().__init__(driver)
        self.sub_editor = sub_editor_widget or self.window.findChild(sub_editor_widget.__class__ if sub_editor_widget else object, "sub_editor") or getattr(self.window, "sub_editor", None)

    # -------------------------------------------------------------------------
    # Element Getters
    # -------------------------------------------------------------------------

    @property
    def txt_content(self) -> QTextEdit:
        return self.driver.find_widget(self.LOC_TXT_CONTENT, widget_type=QTextEdit)

    @property
    def inp_start(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_INP_START, widget_type=QLineEdit)

    @property
    def inp_end(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_INP_END, widget_type=QLineEdit)

    @property
    def lbl_duration(self) -> QLabel:
        return self.driver.find_widget(self.LOC_LBL_DURATION, widget_type=QLabel)

    @property
    def lbl_title(self) -> QLabel:
        return self.driver.find_widget(self.LOC_LBL_TITLE, widget_type=QLabel)

    @property
    def btn_scan(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_BTN_SCAN, widget_type=QPushButton)

    @property
    def table(self) -> QTableWidget:
        return self.driver.find_widget(self.LOC_TABLE, widget_type=QTableWidget)

    @property
    def btn_prev(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_BTN_PREV, widget_type=QPushButton)

    @property
    def btn_next(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_BTN_NEXT, widget_type=QPushButton)

    @property
    def btn_add_timing(self) -> Optional[QPushButton]:
        try:
            return self.driver.find_widget(self.LOC_BTN_ADD_TIMING, widget_type=QPushButton)
        except LookupError:
            return None

    @property
    def chip_filter_all(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_CHIP_FILTER_ALL, widget_type=QPushButton)

    @property
    def chip_filter_empty(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_CHIP_FILTER_EMPTY, widget_type=QPushButton)

    @property
    def chip_filter_overlap(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_CHIP_FILTER_OVERLAP, widget_type=QPushButton)

    @property
    def chip_filter_duration(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_CHIP_FILTER_DURATION, widget_type=QPushButton)

    @property
    def chip_filter_untranslated(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_CHIP_FILTER_UNTRANSLATED, widget_type=QPushButton)

    @property
    def time_range_start(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_TIME_RANGE_START, widget_type=QLineEdit)

    @property
    def time_range_end(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_TIME_RANGE_END, widget_type=QLineEdit)

    def click_filter_chip(self, mode: str) -> SubEditorPage:
        chip_map = {
            "all": self.chip_filter_all,
            "empty": self.chip_filter_empty,
            "overlap": self.chip_filter_overlap,
            "duration": self.chip_filter_duration,
            "untranslated": self.chip_filter_untranslated,
        }
        assert mode in chip_map, f"Unknown filter chip mode: {mode}"
        self.driver.click(chip_map[mode])
        self.wait_ms(30)
        return self

    def set_time_range_minutes(self, start_min: str, end_min: str) -> SubEditorPage:
        self.time_range_start.setText(str(start_min))
        self.time_range_end.setText(str(end_min))
        self.wait_ms(30)
        return self

    def get_visible_stts(self) -> List[str]:
        tbl = self.table
        stts = []
        for row in range(tbl.rowCount()):
            item = tbl.item(row, 0)
            if item is not None:
                raw = item.text().replace("❌", "").replace("⚠", "").strip()
                stts.append(raw)
        return stts

    # -------------------------------------------------------------------------
    # User Actions
    # -------------------------------------------------------------------------

    def select_row(self, row_index: int) -> SubEditorPage:
        """Selects a subtitle row in the table."""
        tbl = self.table
        assert 0 <= row_index < tbl.rowCount(), f"Row index {row_index} out of range [0, {tbl.rowCount()})"
        item = tbl.item(row_index, 0)
        if item is not None:
            rect = tbl.visualItemRect(item)
            if self.driver.qtbot:
                self.driver.qtbot.mouseClick(tbl.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            else:
                tbl.selectRow(row_index)
        else:
            tbl.selectRow(row_index)
        self.wait_ms(50)
        return self

    def type_current_text(self, text: str, clear_first: bool = True, wait_debounce: bool = True) -> SubEditorPage:
        """Types new subtitle text into CurrentSubtitleEditor."""
        self.driver.type_text(self.txt_content, text, clear_first=clear_first)
        if wait_debounce:
            # Wait for 250ms debounce timer + 50ms buffer
            self.wait_ms(300)
        return self

    def get_current_text(self) -> str:
        """Returns the text currently displayed in CurrentSubtitleEditor."""
        return self.driver.get_text(self.txt_content)

    def get_current_start_time(self) -> str:
        return self.driver.get_text(self.inp_start)

    def get_current_end_time(self) -> str:
        return self.driver.get_text(self.inp_end)

    def get_current_duration(self) -> str:
        return self.driver.get_text(self.lbl_duration)

    def get_current_title(self) -> str:
        return self.driver.get_text(self.lbl_title)

    def get_table_row_count(self) -> int:
        return self.table.rowCount()

    def get_table_cell_text(self, row: int, col: int = 4) -> str:
        """Returns text of specified cell in table (col 4 = COL_TEXT)."""
        item = self.table.item(row, col)
        return item.text() if item is not None else ""

    def get_table_cell_alignment(self, row: int, col: int = 4) -> int:
        """Returns the Qt alignment flags for the specified cell in table_subtitles."""
        item = self.table.item(row, col)
        return int(item.textAlignment()) if item is not None else 0

    def click_prev_segment(self) -> SubEditorPage:
        self.driver.click(self.btn_prev)
        return self

    def click_next_segment(self) -> SubEditorPage:
        self.driver.click(self.btn_next)
        return self

    def click_scan(self) -> SubEditorPage:
        self.driver.click(self.btn_scan)
        return self

    def click_add_manual_timing(self) -> SubEditorPage:
        btn = self.btn_add_timing
        assert btn is not None, "btn_add_manual_timing must exist on toolbar"
        self.driver.click(btn)
        return self



# --- gui/pages/timeline_page.py ---
# -*- coding: utf-8 -*-
"""
Page Object for Waveform Timeline (TimelineWidget, SubtitleTrack, WaveformView, TimeRuler).
Encapsulates UI interactions with playhead seeking, gap detection & creation,
and live tap-to-time (Mark In / Mark Out) shortcuts.
"""
from typing import Optional, List, Any
from unittest.mock import MagicMock
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QLineEdit, QLabel, QApplication, QTextEdit
from PySide6.QtTest import QTest




class TimelineWidgetPage(BasePage):
    """Page Object for Timeline and Waveform in Subtitle Studio."""

    # Locators (objectName identifiers)
    LOC_TIMELINE_WIDGET = "timeline_widget"
    LOC_TIMELINE_CONTAINER = "timeline_container"
    LOC_TIMELINE_RULER = "timeline_ruler"
    LOC_TIMELINE_WAVEFORM = "timeline_waveform"
    LOC_TIMELINE_TRACK = "timeline_track"
    LOC_TIMELINE_GAP_ROW = "timeline_gap_row"
    LOC_START_RANGE_EDIT = "timeline_start_range_edit"
    LOC_END_RANGE_EDIT = "timeline_end_range_edit"
    LOC_BTN_PIN_START = "btn_pin_start_playhead"
    LOC_BTN_PIN_END = "btn_pin_end_playhead"
    LOC_BTN_CREATE_MANUAL_GAP = "btn_create_manual_gap"
    LOC_BTN_ADD_MANUAL_TIMING = "btn_add_manual_timing"
    LOC_BTN_TIMELINE_BATCH_DELETE = "btn_timeline_batch_delete"

    def __init__(self, driver: QtDriver, timeline_widget=None):
        super().__init__(driver)
        self._timeline_widget = timeline_widget or getattr(self.window, "timeline_widget", None)

    # -------------------------------------------------------------------------
    # Element Getters
    # -------------------------------------------------------------------------

    @property
    def timeline_widget(self):
        if self._timeline_widget is not None:
            return self._timeline_widget
        return self.driver.find_widget(self.LOC_TIMELINE_WIDGET)

    @property
    def container(self):
        return self.timeline_widget.container

    @property
    def track(self):
        return self.container.track

    @property
    def waveform(self):
        return self.container.waveform

    @property
    def ruler(self):
        return self.container.ruler

    @property
    def btn_create_manual_gap(self) -> QPushButton:
        return self.container.create_manual_gap_button

    @property
    def btn_pin_start(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_BTN_PIN_START, widget_type=QPushButton)

    @property
    def btn_pin_end(self) -> QPushButton:
        return self.driver.find_widget(self.LOC_BTN_PIN_END, widget_type=QPushButton)

    @property
    def start_range_edit(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_START_RANGE_EDIT, widget_type=QLineEdit)

    @property
    def end_range_edit(self) -> QLineEdit:
        return self.driver.find_widget(self.LOC_END_RANGE_EDIT, widget_type=QLineEdit)

    def click_pin_start(self) -> TimelineWidgetPage:
        """Clicks '📌 In' next to Start on the Timeline gap row."""
        assert self.btn_pin_start.isEnabled() is True, "btn_pin_start must be enabled"
        self.driver.click(self.btn_pin_start)
        self.wait_ms(30)
        return self

    def click_pin_end(self) -> TimelineWidgetPage:
        """Clicks '📌 Out' next to End on the Timeline gap row (auto-pauses playback first)."""
        assert self.btn_pin_end.isEnabled() is True, "btn_pin_end must be enabled"
        self.driver.click(self.btn_pin_end)
        self.wait_ms(30)
        return self

    def press_enter_on_end_range(self) -> TimelineWidgetPage:
        """Submits the manual Start/End range by pressing Enter on end_range_edit."""
        self.end_range_edit.returnPressed.emit()
        self.wait_ms(50)
        return self

    @property
    def btn_add_manual_timing(self) -> Optional[QPushButton]:
        try:
            return self.driver.find_widget(self.LOC_BTN_ADD_MANUAL_TIMING, widget_type=QPushButton)
        except LookupError:
            return None

    @property
    def btn_timeline_batch_delete(self) -> Optional[QPushButton]:
        try:
            return self.driver.find_widget(self.LOC_BTN_TIMELINE_BATCH_DELETE, widget_type=QPushButton)
        except LookupError:
            return None

    def click_batch_delete(self) -> TimelineWidgetPage:
        """Clicks the 'Xóa đã chọn' button on the Timeline toolbar."""
        btn = self.btn_timeline_batch_delete
        assert btn is not None, "btn_timeline_batch_delete not found"
        assert btn.isEnabled() is True, "btn_timeline_batch_delete must be enabled to click"
        self.driver.click(btn)
        self.wait_ms(50)
        return self

    # -------------------------------------------------------------------------
    # Timeline Actions & State Inspection
    # -------------------------------------------------------------------------

    def load_segments(self, segments: list, duration_ms: int = 20000) -> TimelineWidgetPage:
        """Loads segments into SubEditor and synchronizes TimelineTrack and DataProvider."""
        self.timeline_widget.duration_ms = duration_ms
        if hasattr(self.window, "sub_editor"):
            self.window.sub_editor.all_segments = list(segments)
        if hasattr(self.window, "timeline_data_provider"):
            self.window.timeline_data_provider.load_runtime_data(segments, duration_ms)
        if hasattr(self.timeline_widget, "load_project_data"):
            dp_segs = self.window.timeline_data_provider.get_all_segments() if hasattr(self.window, "timeline_data_provider") else segments
            self.timeline_widget.load_project_data(duration_ms, dp_segs)
        if hasattr(self.window, "timeline_controller"):
            self.window.timeline_controller.sync_from_editor_segments(segments)
        if hasattr(self.window, "sub_editor") and hasattr(self.window.sub_editor, "render_page"):
            self.window.sub_editor.render_page()
        self.wait_ms(30)
        return self

    def get_playhead_position_ms(self) -> int:
        """Returns the current playhead position in milliseconds."""
        if hasattr(self.window, "_get_current_playhead_ms"):
            fn = self.window._get_current_playhead_ms
            val = fn() if callable(fn) else fn
            return int(val)
        if hasattr(self.waveform, "playhead_ms"):
            return int(self.waveform.playhead_ms)
        return 0

    def seek_to_ms(self, target_ms: int) -> TimelineWidgetPage:
        """Positions playhead at the given millisecond mark."""
        if hasattr(self.window, "_get_current_playhead_ms"):
            if isinstance(self.window._get_current_playhead_ms, MagicMock):
                self.window._get_current_playhead_ms.return_value = target_ms
            elif hasattr(self.window, "video_player"):
                self.window.video_player.seek_position(target_ms)
        if hasattr(self.timeline_widget, "seek_requested"):
            self.timeline_widget.seek_requested.emit(target_ms)
        if hasattr(self.waveform, "set_playhead_position"):
            self.waveform.set_playhead_position(target_ms)
        self.wait_ms(20)
        return self

    def get_segment_count(self) -> int:
        """Returns the number of subtitle blocks rendered on the timeline track."""
        return len(self.track.segments)

    def get_gaps(self) -> List[Any]:
        """Returns list of gap objects currently detected between segments."""
        return list(getattr(self.track, "gaps", []))

    def select_gap_by_index(self, gap_index: int) -> TimelineWidgetPage:
        """Selects a gap by its index in track.gaps."""
        gaps = self.get_gaps()
        assert 0 <= gap_index < len(gaps), f"Gap index {gap_index} out of range [0, {len(gaps)})"
        target_gap = gaps[gap_index]
        self.timeline_widget.select_gap(target_gap)
        self.wait_ms(30)
        return self

    def select_gap_by_range(self, start_ms: int, end_ms: int) -> TimelineWidgetPage:
        """Finds and selects the gap matching [start_ms, end_ms]."""
        gaps = self.get_gaps()
        target = next((g for g in gaps if g.start_ms == start_ms and g.end_ms == end_ms), None)
        assert target is not None, f"No gap found with range [{start_ms}, {end_ms}]. Available: {[(g.start_ms, g.end_ms) for g in gaps]}"
        self.timeline_widget.select_gap(target)
        self.wait_ms(30)
        return self

    def click_create_manual_gap(self) -> TimelineWidgetPage:
        """Clicks the '➕ Tạo Timing thủ công' button in the gap row."""
        assert self.btn_create_manual_gap.isEnabled() is True, "btn_create_manual_gap must be enabled to click"
        self.driver.click(self.btn_create_manual_gap)
        self.wait_ms(50)
        return self

    def create_timing_from_gap(self, gap_index: int) -> TimelineWidgetPage:
        """High-level flow: Selects gap and clicks manual gap timing button."""
        self.select_gap_by_index(gap_index)
        self.click_create_manual_gap()
        return self

    def click_add_manual_timing_toolbar(self) -> TimelineWidgetPage:
        """Clicks '➕ Thêm Timing' on the timeline toolbar."""
        btn = self.btn_add_manual_timing
        assert btn is not None, "btn_add_manual_timing not found on window"
        self.driver.click(btn)
        self.wait_ms(50)
        return self

    # -------------------------------------------------------------------------
    # Live Tap-to-Time (Mark In / Mark Out)
    # -------------------------------------------------------------------------

    def press_mark_in(self, ensure_unfocused: bool = True) -> TimelineWidgetPage:
        """
        Triggers '[' (Mark In).
        If ensure_unfocused is True, clears focus from text inputs first to satisfy the focus guard.
        """
        if ensure_unfocused:
            focus_w = QApplication.focusWidget()
            if isinstance(focus_w, (QLineEdit, QTextEdit)):
                focus_w.clearFocus()
                self.timeline_widget.setFocus()

        if hasattr(self.window, "_on_manual_mark_in"):
            self.window._on_manual_mark_in()
        else:
            QTest.keyClick(self.timeline_widget, Qt.Key_BracketLeft)
        self.wait_ms(30)
        return self

    def press_mark_out(self, ensure_unfocused: bool = True) -> TimelineWidgetPage:
        """
        Triggers ']' (Mark Out).
        If ensure_unfocused is True, clears focus from text inputs first.
        """
        if ensure_unfocused:
            focus_w = QApplication.focusWidget()
            if isinstance(focus_w, (QLineEdit, QTextEdit)):
                focus_w.clearFocus()
                self.timeline_widget.setFocus()

        if hasattr(self.window, "_on_manual_mark_out"):
            self.window._on_manual_mark_out()
        else:
            QTest.keyClick(self.timeline_widget, Qt.Key_BracketRight)
        self.wait_ms(30)
        return self

    def get_manual_mark_in_ms(self) -> Optional[int]:
        """Returns the pinned mark in timestamp if active, else None."""
        return getattr(self.window, "_manual_mark_in_ms", None)

