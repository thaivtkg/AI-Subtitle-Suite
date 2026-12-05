# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/ui/test_bulk_delete_subtitles.py
# ============================================================================
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from PySide6.QtCore import QEvent, QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QStackedWidget, QWidget
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SelectionSource, SubtitleSelectionController
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.Gui import MainWindow
from ui.SubEditor import SubtitleEditorWidget
from ui.player.timeline_widget import TimelineWidget
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

def _make_segments(count: int, step_ms: int=2000) -> list[dict]:

    def _fmt(ms: int) -> str:
        s, rem = divmod(ms, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f'{h:02d}:{m:02d}:{s:02d},{rem:03d}'
    return [{'id': f'seg-{i + 1}', 'stt': str(i + 1), 'start': _fmt(i * step_ms), 'end': _fmt(i * step_ms + 1500), 'start_ms': i * step_ms, 'end_ms': i * step_ms + 1500, 'text': f'Dialogue {i + 1}', 'style_preset': 'normal'} for i in range(count)]

class _HarnessWindow(QWidget):
    """Lightweight MainWindow harness reusing real MainWindow methods without full heavy app init."""
    _get_selected_sub_indices = MainWindow._get_selected_sub_indices
    _update_timeline_batch_scan_button = MainWindow._update_timeline_batch_scan_button
    _on_timeline_delete_selected_requested = MainWindow._on_timeline_delete_selected_requested
    _on_delete_selected_subtitles = MainWindow._on_delete_selected_subtitles
    _sync_live_subtitle_on_undo_redo = MainWindow._sync_live_subtitle_on_undo_redo
    eventFilter = MainWindow.eventFilter

    def __init__(self, segments: list[dict], duration_ms: int=30000):
        super().__init__()
        self.undo_manager = GlobalUndoManager(self)
        self.selection_controller = SubtitleSelectionController(self)
        self.project_service = SimpleNamespace(current_project=SimpleNamespace(project_id='p1'), mark_dirty=MagicMock())
        self._ai_running = False
        self.stack = QStackedWidget(self)
        self.stack.addWidget(QWidget())
        self.stack.addWidget(QWidget())
        self.stack.setCurrentIndex(1)
        self.sub_editor = SubtitleEditorWidget(self)
        self.sub_editor.undo_manager = self.undo_manager
        self.sub_editor.selection_controller = self.selection_controller
        self.sub_editor.project_service = self.project_service
        self.timeline_widget = TimelineWidget(self)
        self.timeline_data_provider = TimelineDataProvider()
        self.timeline_controller = TimelineController(self.project_service, self.timeline_widget, self.timeline_data_provider, undo_manager=self.undo_manager, selection_controller=self.selection_controller)
        self.video_player = SimpleNamespace(sub_controller=SimpleNamespace(update_live_data=MagicMock()), refresh_current_subtitle=MagicMock(), toggle_playback=MagicMock())
        self.btn_timeline_batch_scan = QPushButton('Gen Sub đã chọn', self)
        self.btn_timeline_batch_scan.setEnabled(False)
        self.btn_timeline_batch_delete = QPushButton('Xóa đã chọn', self)
        self.btn_timeline_batch_delete.setObjectName('btn_timeline_batch_delete')
        self.btn_timeline_batch_delete.setEnabled(False)
        self.btn_timeline_batch_delete.clicked.connect(lambda: self._on_delete_selected_subtitles())
        self.selection_controller.selection_changed.connect(self.sub_editor.sync_selection)
        self.selection_controller.multi_selection_changed.connect(self.sub_editor.sync_multi_selection)
        self.selection_controller.selection_changed.connect(lambda *_: self._update_timeline_batch_scan_button())
        self.selection_controller.multi_selection_changed.connect(lambda *_: self._update_timeline_batch_scan_button())
        self.sub_editor.delete_requested.connect(self._on_delete_selected_subtitles)
        self.timeline_controller.delete_selected_requested.connect(self._on_timeline_delete_selected_requested)
        self.undo_manager.state_changed.connect(self.sub_editor.render_page)
        self.undo_manager.state_changed.connect(self._sync_live_subtitle_on_undo_redo)
        self.undo_manager.state_changed.connect(self.timeline_controller._refresh_ui)
        self.sub_editor.live_edit_applied.connect(lambda *_: self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments))
        self.sub_editor.all_segments = list(segments)
        self.sub_editor.render_page()
        self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, duration_ms)
        self.timeline_widget.load_project_data(duration_ms, self.timeline_data_provider.get_all_segments())

    def _is_any_ai_process_running(self) -> bool:
        return self._ai_running

    def isActiveWindow(self) -> bool:
        return True

def test_sub_editor_bulk_delete_non_contiguous_debounce_and_atomic_undo_redo(qapp):
    win = _HarnessWindow(_make_segments(7))
    try:
        win.sub_editor.select_segment(0)
        win.sub_editor.current_editor._debounce.start()
        assert win.sub_editor.current_editor._debounce.isActive()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            deleted = win._on_delete_selected_subtitles(explicit_indices=[0, 3, 6])
        assert deleted is True
        assert not win.sub_editor.current_editor._debounce.isActive()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-2', 'seg-3', 'seg-5', 'seg-6']
        assert [s['stt'] for s in win.sub_editor.all_segments] == ['1', '2', '3', '4']
        assert win.project_service.mark_dirty.called
        win.undo_manager.undo()
        assert [s['id'] for s in win.sub_editor.all_segments] == [f'seg-{i}' for i in range(1, 8)]
        assert [s['stt'] for s in win.sub_editor.all_segments] == [str(i) for i in range(1, 8)]
        win.undo_manager.redo()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-2', 'seg-3', 'seg-5', 'seg-6']
    finally:
        win.deleteLater()

def test_sub_editor_context_menu_shows_delete_action_and_emits_signal(qapp):
    win = _HarnessWindow(_make_segments(5))
    try:
        emitted = []
        win.sub_editor.delete_requested.disconnect()
        win.sub_editor.delete_requested.connect(emitted.append)
        sel_model = win.sub_editor.table.selectionModel()
        for r in (0, 2, 4):
            sel_model.select(win.sub_editor.table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        captured_labels = []
        from PySide6.QtWidgets import QMenu as _RealQMenu

        class _FakeMenu(_RealQMenu):

            def exec(self, *_args, **_kwargs):
                captured_labels.extend((a.text() for a in self.actions() if a.text()))
                return next((a for a in self.actions() if 'Xóa 3 câu đã chọn (Delete)' in a.text()))
        with patch('PySide6.QtWidgets.QMenu', _FakeMenu):
            win.sub_editor._show_table_context_menu(QPoint(5, 5))
        assert 'Xóa 3 câu đã chọn (Delete)' in captured_labels
        assert emitted == [[0, 2, 4]]
    finally:
        win.deleteLater()

def test_sub_editor_right_click_preserves_multi_selection_and_supports_review_action(qapp):
    win = _HarnessWindow(_make_segments(6))
    try:
        win.resize(900, 600)
        win.show()
        qapp.processEvents()

        table = win.sub_editor.table
        sel_model = table.selectionModel()
        for r in (0, 1, 2):
            sel_model.select(
                table.model().index(r, 0),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        qapp.processEvents()
        assert win.sub_editor._get_selected_source_indices() == [0, 1, 2]

        # Real right-click on already-selected row 1 must NOT collapse multi-selection
        row1_pos = table.visualRect(table.model().index(1, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, row1_pos)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, row1_pos)
        qapp.processEvents()
        assert win.sub_editor._get_selected_source_indices() == [0, 1, 2]

        review_emitted = []
        win.sub_editor.send_to_review_requested.connect(review_emitted.append)
        captured_labels = []
        from PySide6.QtWidgets import QMenu as _RealQMenu

        class _FakeReviewMenu(_RealQMenu):
            def exec(self, *_args, **_kwargs):
                captured_labels.extend(a.text() for a in self.actions() if a.text())
                return next(a for a in self.actions() if "Gửi 3 câu đã chọn sang Rà soát phụ đề" in a.text())

        with patch("PySide6.QtWidgets.QMenu", _FakeReviewMenu):
            win.sub_editor._show_table_context_menu(row1_pos)

        assert "Nhận diện âm thanh Whisper (3 câu đã chọn)" in captured_labels
        assert "Gửi 3 câu đã chọn sang Rà soát phụ đề" in captured_labels
        assert "Đánh dấu Đạt (3 câu)" in captured_labels
        assert not any("Gộp" in lbl for lbl in captured_labels)
        assert "Xóa 3 câu đã chọn (Delete)" in captured_labels
        assert review_emitted == [["seg-1", "seg-2", "seg-3"]]

        # Real right-click on unselected row 4 replaces selection with [4] and shows single-row actions
        row4_pos = table.visualRect(table.model().index(4, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, row4_pos)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, row4_pos)
        qapp.processEvents()
        assert win.sub_editor._get_selected_source_indices() == [4]

        single_labels = []

        class _FakeSingleMenu(_RealQMenu):
            def exec(self, *_args, **_kwargs):
                single_labels.extend(a.text() for a in self.actions() if a.text())
                return None

        with patch("PySide6.QtWidgets.QMenu", _FakeSingleMenu):
            win.sub_editor._show_table_context_menu(row4_pos)

        assert "Xóa câu này (Delete)" in single_labels
        assert "Gửi câu này sang Rà soát phụ đề" in single_labels
        assert "Đánh dấu Đạt" in single_labels
        assert not any("Gộp" in lbl for lbl in single_labels)
    finally:
        win.close()
        win.deleteLater()

def test_pagination_cross_page_timeline_selection_and_last_page_clamp(qapp):
    win = _HarnessWindow(_make_segments(12), duration_ms=40000)
    try:
        win.sub_editor.group_size = 5
        win.sub_editor.current_page = 0
        win.sub_editor.render_page()
        assert win.sub_editor.lbl_page.text() == '1 / 3'
        win.selection_controller.select_multiple([3, 4, 5, 6], {'seg-4', 'seg-5', 'seg-6', 'seg-7'}, SelectionSource.TIMELINE)
        assert win._get_selected_sub_indices() == [3, 4, 5, 6]
        assert win.btn_timeline_batch_delete.text() == 'Xóa (4 câu)'
        assert win.btn_timeline_batch_delete.isEnabled()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            win.btn_timeline_batch_delete.click()
        assert len(win.sub_editor.all_segments) == 8
        assert {'seg-4', 'seg-5', 'seg-6', 'seg-7'}.isdisjoint({s['id'] for s in win.sub_editor.all_segments})
        win.sub_editor.current_page = 1
        win.sub_editor.render_page()
        assert win.sub_editor.lbl_page.text() == '2 / 2'
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            win._on_delete_selected_subtitles(explicit_indices=[5, 6, 7])
        assert len(win.sub_editor.all_segments) == 5
        assert win.sub_editor.current_page == 0
        assert win.sub_editor.lbl_page.text() == '1 / 1'
        assert win.sub_editor.table.rowCount() == 5
    finally:
        win.deleteLater()

def test_delete_all_subtitles_updates_all_views_and_undo_restores_100_percent(qapp):
    win = _HarnessWindow(_make_segments(3))
    try:
        win.selection_controller.select_multiple([0, 1, 2], {'seg-1', 'seg-2', 'seg-3'}, SelectionSource.TIMELINE)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            assert win._on_delete_selected_subtitles() is True
        assert win.sub_editor.all_segments == []
        assert win.sub_editor.current_index == -1
        assert not win.sub_editor.editor_group.isEnabled()
        assert len(win.timeline_widget.container.track.segments) == 0
        assert not win.btn_timeline_batch_delete.isEnabled()
        assert not win.btn_timeline_batch_scan.isEnabled()
        win.video_player.sub_controller.update_live_data.assert_called_with([])
        assert win.video_player.refresh_current_subtitle.called
        win.undo_manager.undo()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-2', 'seg-3']
        assert len(win.timeline_widget.container.track.segments) == 3
    finally:
        win.deleteLater()

def test_range_filter_deletes_only_selected_visible_rows(qapp):
    win = _HarnessWindow(_make_segments(6, step_ms=30000), duration_ms=200000)
    try:
        win.sub_editor._active_time_range_ms = (60000, 120000)
        win.sub_editor.render_page()
        assert win.sub_editor._visible_source_indices == [2, 3]
        assert win.sub_editor.table.rowCount() == 2
        win.sub_editor.table.selectAll()
        assert win._get_selected_sub_indices() == [2, 3]
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            assert win._on_delete_selected_subtitles() is True
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-2', 'seg-5', 'seg-6']
    finally:
        win.deleteLater()

def test_confirmation_dialog_no_cancels_and_single_delete_is_instant(qapp):
    win = _HarnessWindow(_make_segments(4))
    try:
        win.selection_controller.select(1, 'seg-2', SelectionSource.EDITOR)
        with patch.object(QMessageBox, 'question') as mock_q:
            assert win._on_delete_selected_subtitles() is True
            mock_q.assert_not_called()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-3', 'seg-4']
        win.selection_controller.select_multiple([0, 2], {'seg-1', 'seg-4'}, SelectionSource.EDITOR)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.No) as mock_q:
            assert win._on_delete_selected_subtitles() is False
            mock_q.assert_called_once()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-3', 'seg-4']
    finally:
        win.deleteLater()

def test_focus_guard_and_ai_worker_guard_protect_against_unwanted_delete(qapp):
    win = _HarnessWindow(_make_segments(3))
    try:
        win.selection_controller.select(0, 'seg-1', SelectionSource.EDITOR)
        key_ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier)
        with patch.object(QApplication, 'focusWidget', return_value=win.sub_editor.current_editor.text_edit):
            handled = win.eventFilter(win.sub_editor.current_editor.text_edit, key_ev)
        assert handled is False
        assert len(win.sub_editor.all_segments) == 3
        win._ai_running = True
        with patch('ui.Gui.Toast.show_warning') as mock_warn:
            assert win._on_delete_selected_subtitles(explicit_indices=[0, 1]) is False
            mock_warn.assert_called_once()
        assert len(win.sub_editor.all_segments) == 3
    finally:
        win.deleteLater()

def test_timeline_controller_unifies_delete_into_single_undo_manager(qapp):
    win = _HarnessWindow(_make_segments(4))
    try:
        track = win.timeline_widget.container.track
        track.set_selection({'seg-2', 'seg-4'})
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            track.action_delete_requested.emit({'seg-2', 'seg-4'})
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-3']
        assert len(win.timeline_widget.container.track.segments) == 2
        win.undo_manager.undo()
        assert [s['id'] for s in win.sub_editor.all_segments] == ['seg-1', 'seg-2', 'seg-3', 'seg-4']
    finally:
        win.deleteLater()


# ============================================================================
# Merged from: tests/ui/test_current_subtitle_editor_cursor.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from ui.SubEditor import SubtitleEditorWidget
from core.subtitle.global_undo_manager import GlobalUndoManager

class TestCurrentSubtitleEditorCursor(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = SubtitleEditorWidget()
        self.undo_manager = GlobalUndoManager()
        self.editor.undo_manager = self.undo_manager
        self.undo_manager.state_changed.connect(self.editor.render_page)
        self.editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:02,500', 'text': 'Câu một ban đầu'}, {'stt': '2', 'start': '00:00:03,000', 'end': '00:00:04,500', 'text': 'Câu hai'}]
        self.editor.render_page()
        self.editor.select_segment(0)

    def tearDown(self):
        self.editor.deleteLater()

    def test_tc_edt_01_continuous_typing_preserves_cursor(self):
        """TC-EDT-01: User types and after debounce emission, cursor must NOT reset to 0."""
        self.editor.current_editor.text_edit.setFocus()
        self.editor.current_editor.text_edit.setPlainText('Kiểm tra gõ tiếng Việt')
        cursor = self.editor.current_editor.text_edit.textCursor()
        cursor.setPosition(len('Kiểm tra gõ tiếng Việt'))
        self.editor.current_editor.text_edit.setTextCursor(cursor)
        self.editor.current_editor._emit_changed()
        actual_pos = self.editor.current_editor.text_edit.textCursor().position()
        self.assertEqual(actual_pos, len('Kiểm tra gõ tiếng Việt'))
        self.assertEqual(self.editor.all_segments[0]['text'], 'Kiểm tra gõ tiếng Việt')

    def test_tc_edt_02_rapid_backspacing_preserves_cursor(self):
        """TC-EDT-02: Rapid backspacing preserves cursor position instead of jumping to index 0."""
        self.editor.current_editor.text_edit.setFocus()
        self.editor.current_editor.text_edit.setPlainText('0123456789')
        cursor = self.editor.current_editor.text_edit.textCursor()
        cursor.setPosition(10)
        self.editor.current_editor.text_edit.setTextCursor(cursor)
        self.editor.current_editor._emit_changed()
        self.editor.current_editor.text_edit.setPlainText('01234')
        cursor = self.editor.current_editor.text_edit.textCursor()
        cursor.setPosition(5)
        self.editor.current_editor.text_edit.setTextCursor(cursor)
        self.editor.current_editor._emit_changed()
        actual_pos = self.editor.current_editor.text_edit.textCursor().position()
        self.assertEqual(actual_pos, 5)
        self.assertEqual(self.editor.all_segments[0]['text'], '01234')

    def test_tc_edt_03_mid_sentence_edit_preserves_cursor(self):
        """TC-EDT-03: Editing in the middle of a sentence preserves cursor position."""
        self.editor.current_editor.text_edit.setFocus()
        self.editor.current_editor.text_edit.setPlainText('Câu ban đầu')
        cursor = self.editor.current_editor.text_edit.textCursor()
        cursor.setPosition(4)
        self.editor.current_editor.text_edit.setTextCursor(cursor)
        self.editor.current_editor.text_edit.setPlainText('Câu chèn ban đầu')
        cursor.setPosition(9)
        self.editor.current_editor.text_edit.setTextCursor(cursor)
        self.editor.current_editor._emit_changed()
        actual_pos = self.editor.current_editor.text_edit.textCursor().position()
        self.assertEqual(actual_pos, 9)
        self.assertEqual(self.editor.all_segments[0]['text'], 'Câu chèn ban đầu')

    def test_tc_edt_04_undo_redo_syncs_current_editor_and_table(self):
        """TC-EDT-04: Undo/Redo reflects in both CurrentSubtitleEditor and table."""
        self.editor.current_editor.text_edit.setPlainText('Nội dung mới')
        self.editor.current_editor._emit_changed()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Nội dung mới')
        self.assertEqual(self.editor.table.item(0, self.editor.COL_TEXT).text(), 'Nội dung mới')
        self.undo_manager.undo()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Câu một ban đầu')
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu một ban đầu')
        self.assertEqual(self.editor.table.item(0, self.editor.COL_TEXT).text(), 'Câu một ban đầu')
        self.undo_manager.redo()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Nội dung mới')
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Nội dung mới')
        self.assertEqual(self.editor.table.item(0, self.editor.COL_TEXT).text(), 'Nội dung mới')

    def test_tc_edt_05_row_navigation_loads_correct_segment(self):
        """TC-EDT-05: Row navigation updates CurrentSubtitleEditor title and text."""
        self.editor.select_segment(1)
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu hai')
        self.assertEqual(self.editor.current_editor.lbl_title.text(), '#2')
        self.editor.select_segment(0)
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu một ban đầu')
        self.assertEqual(self.editor.current_editor.lbl_title.text(), '#1')


# ============================================================================
# Merged from: tests/ui/test_hotkeys_dialog.py
# ============================================================================
import unittest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton
from ui.dialogs.hotkeys_cheatsheet_dialog import HotkeysCheatsheetDialog

class TestHotkeysDialog(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_hotkeys_dialog_initialization(self):
        """HotkeysCheatsheetDialog khởi tạo thành công với kích thước chuẩn và layout."""
        dialog = HotkeysCheatsheetDialog()
        self.assertEqual(dialog.width(), 580)
        self.assertEqual(dialog.height(), 610)
        self.assertFalse(dialog.isModal())
        btn_close = dialog.findChild(QPushButton)
        self.assertIsNotNone(btn_close)
        self.assertEqual(btn_close.text(), '✕')
        self.assertEqual(btn_close.width(), 30)
        self.assertEqual(btn_close.height(), 26)
        self.assertIn('padding: 0px', btn_close.styleSheet())
        dialog.close()

    def test_hotkeys_dialog_header_drag(self):
        """Kéo chuột trên header (y <= 48) kích hoạt di chuyển cửa sổ."""
        dialog = HotkeysCheatsheetDialog()
        pos = QPointF(100, 20)
        event = QMouseEvent(QEvent.Type.MouseButtonPress, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        dialog.mousePressEvent(event)
        self.assertIsNotNone(dialog._drag_pos)
        rel_event = QMouseEvent(QEvent.Type.MouseButtonRelease, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        dialog.mouseReleaseEvent(rel_event)
        self.assertIsNone(dialog._drag_pos)
        dialog.close()

    def test_hotkeys_dialog_excludes_cat_studio_group(self):
        """Nhóm CAT Translation Studio đã bị gỡ bỏ khỏi bảng phím tắt."""
        from PySide6.QtWidgets import QLabel
        dialog = HotkeysCheatsheetDialog()
        labels = [lbl.text() for lbl in dialog.findChildren(QLabel)]
        self.assertFalse(any(('CAT TRANSLATION STUDIO' in t for t in labels)))
        self.assertFalse(any(('AI Translate' in t for t in labels)))
        self.assertFalse(any(('Add to Glossary' in t for t in labels)))
        dialog.close()

    def test_hotkeys_dialog_includes_manual_timing_shortcuts(self):
        """Bảng phím tắt hiển thị đầy đủ phím tắt tạo Timing thủ công (Insert, [, ], Shift + Kéo Waveform, Enter)."""
        from PySide6.QtWidgets import QLabel
        dialog = HotkeysCheatsheetDialog()
        labels = [lbl.text() for lbl in dialog.findChildren(QLabel)]
        joined = ' '.join(labels)
        for token in ('Insert', '[', ']', 'Mark In', 'Mark Out', 'Enter', 'Start / End'):
            self.assertIn(token, joined)
        dialog.close()


# ============================================================================
# Merged from: tests/ui/test_one_key_split_and_replay.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QWidget
from unittest.mock import MagicMock
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.SubEditor import SubtitleEditorWidget

@pytest.fixture
def sub_editor_setup(qapp):
    widget = SubtitleEditorWidget()
    undo_mgr = GlobalUndoManager()
    widget.undo_manager = undo_mgr
    widget.all_segments = [{'id': 'seg_1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:05,000', 'text': 'Hello magical world', 'style_preset': 'normal'}]
    widget.current_index = 0
    return (widget, undo_mgr)

def test_tc_shortcut_01_split_at_playhead_success(sub_editor_setup):
    """TC-SHORTCUT-01: Bấm phím X khi playhead nằm giữa phân đoạn (>= 200ms)"""
    widget, undo_mgr = sub_editor_setup
    playhead_ms = 2500
    widget.trigger_split(playhead_ms)
    assert len(widget.all_segments) == 2
    seg1, seg2 = (widget.all_segments[0], widget.all_segments[1])
    assert seg1['start'] == '00:00:01,000'
    assert seg1['end'] == '00:00:02,500'
    assert seg2['start'] == '00:00:02,500'
    assert seg2['end'] == '00:00:05,000'
    assert seg2['style_preset'] == 'normal'
    assert seg1['id'] != seg2['id']
    assert widget.current_index == 1

def test_tc_shortcut_03_split_near_edge_or_gap_ignored(sub_editor_setup):
    """TC-SHORTCUT-03: Bấm phím X khi sát mép (< 200ms) hoặc khoảng trống -> bỏ qua an toàn"""
    widget, undo_mgr = sub_editor_setup
    widget.trigger_split(1100)
    assert len(widget.all_segments) == 1
    widget.trigger_split(4900)
    assert len(widget.all_segments) == 1
    widget.trigger_split(6000)
    assert len(widget.all_segments) == 1

def test_tc_shortcut_02_focus_guard_typing(qapp):
    """TC-SHORTCUT-02: Bấm phím X khi đang focus trong ô soạn thảo -> không kích hoạt cắt"""
    from ui.Gui import MainWindow
    win = QWidget()
    text_edit = QTextEdit(win)
    win.show()
    text_edit.setFocus()
    qapp.processEvents()
    assert QApplication.focusWidget() == text_edit
    mock_main = MagicMock()
    mock_main.isActiveWindow.return_value = True
    ev_press_x = QKeyEvent(QEvent.KeyPress, Qt.Key_X, Qt.NoModifier, 'x')
    consumed = MainWindow.eventFilter(mock_main, text_edit, ev_press_x)
    assert consumed is not True
    mock_main.trigger_split_at_playhead.assert_not_called()
    win.close()

def test_tc_shortcut_04_replay_hotkey(qapp):
    """TC-SHORTCUT-04: Bấm phím R khi đang chọn phân đoạn -> replay đoạn đó"""
    from ui.Gui import MainWindow
    win = QWidget()
    win.show()
    win.setFocus()
    qapp.processEvents()
    mock_main = MagicMock()
    mock_main.isActiveWindow.return_value = True
    ev_press_r = QKeyEvent(QEvent.KeyPress, Qt.Key_R, Qt.NoModifier, 'r')
    consumed = MainWindow.eventFilter(mock_main, win, ev_press_r)
    assert consumed is True
    mock_main.replay_focused_segment.assert_called_once()
    win.close()


# ============================================================================
# Merged from: tests/ui/test_subeditor_arrow_navigation.py
# ============================================================================
import unittest
from unittest.mock import MagicMock
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController
from ui.SubEditor import SubtitleEditorWidget
from ui.dialogs.hotkeys_cheatsheet_dialog import HotkeysCheatsheetDialog

class TestSubEditorArrowNavigation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.undo_manager = GlobalUndoManager()
        self.selection_controller = SubtitleSelectionController()
        self.editor = SubtitleEditorWidget()
        self.editor.undo_manager = self.undo_manager
        self.editor.selection_controller = self.selection_controller
        self.selection_controller.selection_changed.connect(self.editor.sync_selection)
        self.editor.all_segments = [{'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:04,000', 'start_ms': 1000, 'end_ms': 4000, 'text': 'Câu một ban đầu'}, {'id': 's2', 'stt': '2', 'start': '00:00:05,000', 'end': '00:00:08,000', 'start_ms': 5000, 'end_ms': 8000, 'text': 'Câu hai tiếp theo'}, {'id': 's3', 'stt': '3', 'start': '00:00:09,000', 'end': '00:00:12,000', 'start_ms': 9000, 'end_ms': 12000, 'text': 'Câu ba kết thúc'}]
        self.editor.render_page()
        self.editor.select_segment(0)

    def tearDown(self):
        self.editor.close()

    def test_tc_arrow_001_alt_down_commits_and_navigates_to_next(self):
        """TC-ARROW-001: Bấm Alt+Down trong ô text_edit tự động commit câu 1 và chuyển sang câu 2 với text được bôi đen."""
        text_edit = self.editor.current_editor.text_edit
        text_edit.setFocus()
        text_edit.setPlainText('Câu một đã sửa')
        key_event = QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.AltModifier)
        res = self.editor.eventFilter(text_edit, key_event)
        self.assertTrue(res)
        self.assertEqual(self.editor.all_segments[0]['text'], 'Câu một đã sửa')
        self.assertEqual(self.editor.current_index, 1)
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu hai tiếp theo')
        self.assertTrue(self.editor.current_editor.text_edit.textCursor().hasSelection())

    def test_tc_arrow_002_alt_up_commits_and_navigates_to_prev(self):
        """TC-ARROW-002: Bấm Alt+Up trong ô text_edit câu 2 tự động commit và lùi về câu 1."""
        self.editor.select_segment(1)
        text_edit = self.editor.current_editor.text_edit
        text_edit.setFocus()
        text_edit.setPlainText('Câu hai sửa dở')
        key_event = QKeyEvent(QEvent.KeyPress, Qt.Key_Up, Qt.AltModifier)
        res = self.editor.eventFilter(text_edit, key_event)
        self.assertTrue(res)
        self.assertEqual(self.editor.all_segments[1]['text'], 'Câu hai sửa dở')
        self.assertEqual(self.editor.current_index, 0)
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu một ban đầu')
        self.assertTrue(self.editor.current_editor.text_edit.textCursor().hasSelection())

    def test_tc_arrow_003_table_focus_preservation_on_arrow_navigation(self):
        """TC-ARROW-003: Khi duyệt trên bảng phụ đề, bảng giữ nguyên focus (không bị cướp về text_edit)."""
        self.editor.show()
        self.editor.activateWindow()
        self.app.processEvents()
        self.editor.table.setFocus()
        self.app.processEvents()
        self.assertTrue(self.editor.table.hasFocus())
        self.editor.select_segment(1)
        self.app.processEvents()
        self.assertTrue(self.editor.table.hasFocus())
        self.assertFalse(self.editor.current_editor.text_edit.hasFocus())
        self.editor.select_segment(2)
        self.app.processEvents()
        self.assertTrue(self.editor.table.hasFocus())

    def test_tc_arrow_004_shortcuts_registration(self):
        """TC-ARROW-004: Kiểm tra các phím tắt Alt+Up / Alt+Down đã được đăng ký đầy đủ trên SubEditor."""
        self.assertTrue(hasattr(self.editor, 'shortcut_prev_alt_up'))
        self.assertTrue(hasattr(self.editor, 'shortcut_next_alt_down'))
        self.assertEqual(self.editor.shortcut_prev_alt_up.key().toString(), 'Alt+Up')
        self.assertEqual(self.editor.shortcut_next_alt_down.key().toString(), 'Alt+Down')

    def test_tc_arrow_005_hotkeys_cheatsheet_sync(self):
        """TC-ARROW-005: Bảng cheatsheet F1 hiển thị đồng bộ phím tắt Alt + ▲ / ▼."""
        dialog = HotkeysCheatsheetDialog()
        labels = [lbl.text() for lbl in dialog.findChildren(QLabel)]
        text_content = ' '.join(labels)
        self.assertIn('Alt', text_content)
        self.assertIn('▲ / ▼', text_content)
        dialog.close()


# ============================================================================
# Merged from: tests/ui/test_subeditor_text_alignment.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt
from core.subtitle.subtitle_parser import parse_srt_content
from ui.SubEditor import SubtitleEditorWidget, CurrentSubtitleEditor

def test_parse_srt_content_strips_leading_and_trailing_newlines():
    """Tác vụ 1: parse_srt_content phải làm sạch dòng trống ngầm ở đầu/cuối câu phụ đề."""
    srt_sample = '1\n00:00:01,000 --> 00:00:03,000\n\nEm cảm ơn ngài\n\n2\n00:00:04,000 --> 00:00:06,000\nThứ này hợp với nàng hơn cái kia nhiều đấy.\n'
    segments = parse_srt_content(srt_sample)
    assert len(segments) == 2
    assert segments[0]['text'] == 'Em cảm ơn ngài'
    assert segments[1]['text'] == 'Thứ này hợp với nàng hơn cái kia nhiều đấy.'

def test_multiline_subtitle_preserves_internal_newlines():
    """DoD: Phụ đề nhiều dòng hợp lệ (thoại 2 người) phải giữ nguyên ngắt dòng bên trong."""
    srt_multiline = '1\n00:00:01,000 --> 00:00:03,000\n\n- Chào anh\n- Chào em\n\n'
    segments = parse_srt_content(srt_multiline)
    assert len(segments) == 1
    assert segments[0]['text'] == '- Chào anh\n- Chào em'

def test_subeditor_table_item_vertical_alignment_and_stripped_text(qapp):
    """Tác vụ 2: Table SubEditor hiển thị text sạch và căn giữa dọc Qt.AlignVCenter."""
    sub_editor = SubtitleEditorWidget()
    sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '\n\nEm cảm ơn ngài\n'}]
    sub_editor.render_page()
    item = sub_editor.table.item(0, sub_editor.COL_TEXT)
    assert item is not None
    assert item.text() == 'Em cảm ơn ngài'
    assert bool(item.textAlignment() & Qt.AlignVCenter)
    assert bool(item.textAlignment() & Qt.AlignLeft)
    sub_editor.close()

def test_current_subtitle_editor_strips_text_on_set_values(qapp):
    """Tác vụ 3: CurrentSubtitleEditor tự làm sạch khoảng trắng/dòng trống khi nạp giá trị."""
    editor = CurrentSubtitleEditor()
    editor.set_values(start='00:00:01,000', end='00:00:03,000', text='\n\nEm cảm ơn ngài\n', original_text='\n\nArigatou gozaimasu\n')
    assert editor.text_edit.toPlainText() == 'Em cảm ơn ngài'
    assert editor.text_original.toPlainText() == 'Arigatou gozaimasu'
    editor.close()


def test_subeditor_quick_filter_chips_badges_filtering_and_minute_combination(qapp):
    """Kiểm thử 4 Filter Chips: Tất cả / Câu trống / Chồng lấn / Ngắn-Dài, badge trực tiếp và bảo toàn all_segments."""
    import copy
    editor = SubtitleEditorWidget()
    editor.undo_manager = GlobalUndoManager()
    segments = [
        {'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:01,300', 'text': 'Quá ngắn'},             # empty=F, ov=F, dur=T (300ms < 500)
        {'id': 's2', 'stt': '2', 'start': '00:00:02,000', 'end': '00:00:05,000', 'text': ''},                     # empty=T, ov=T (overlaps s3), dur=F
        {'id': 's3', 'stt': '3', 'start': '00:00:04,500', 'end': '00:00:12,000', 'text': 'Bị chồng + quá dài'},   # empty=F, ov=T, dur=T (7500ms > 6000)
        {'id': 's4', 'stt': '4', 'start': '00:01:02,000', 'end': '00:01:04,000', 'text': '[ Chưa có nội dung ]'}, # empty=T, ov=F, dur=F (in min 1..2)
        {'id': 's5', 'stt': '5', 'start': '00:01:05,000', 'end': '00:01:07,000', 'text': 'Câu chuẩn'},            # all only (in min 1..2)
    ]
    editor.all_segments = copy.deepcopy(segments)
    editor.render_page()

    # Exclusive QButtonGroup + default state + accurate badges
    assert editor._quality_filter_group.exclusive() is True
    assert editor.chip_filter_all.isChecked() is True
    assert editor.chip_filter_all.text() == 'Tất cả (5)'
    assert editor.chip_filter_empty.text() == 'Câu trống (2)'
    assert editor.chip_filter_overlap.text() == 'Chồng lấn (2)'
    assert editor.chip_filter_duration.text() == 'Ngắn / Dài (2)'
    assert editor.table.rowCount() == 5

    # 1. Empty chip preserves canonical all_segments & original STT
    editor.chip_filter_empty.click()
    assert editor._active_quality_filter == 'empty'
    assert editor.table.rowCount() == 2
    assert len(editor.all_segments) == 5
    assert '2' in editor.table.item(0, editor.COL_STT).text()
    assert '4' in editor.table.item(1, editor.COL_STT).text()

    # 2. Overlap chip shows both segments in overlapping pair
    editor.chip_filter_overlap.click()
    assert editor.table.rowCount() == 2
    assert '2' in editor.table.item(0, editor.COL_STT).text()
    assert '3' in editor.table.item(1, editor.COL_STT).text()

    # 3. Duration chip (< 500ms or > 6000ms)
    editor.chip_filter_duration.click()
    assert editor.table.rowCount() == 2
    assert '1' in editor.table.item(0, editor.COL_STT).text()
    assert '3' in editor.table.item(1, editor.COL_STT).text()

    # 4. Combine with minute range filter [1, 2) -> badge counts dynamically scope to minute range!
    editor.range_start_input.setText('1')
    editor.range_end_input.setText('2')
    editor.apply_time_filter()
    assert editor.chip_filter_all.text() == 'Tất cả (2)'
    assert editor.chip_filter_empty.text() == 'Câu trống (1)'
    assert editor.chip_filter_overlap.text() == 'Chồng lấn (0)'
    assert editor.chip_filter_duration.text() == 'Ngắn / Dài (0)'
    assert editor.table.rowCount() == 0  # duration filter still active -> 0 in min [1,2)

    editor.chip_filter_empty.click()
    assert editor.table.rowCount() == 1
    assert '4' in editor.table.item(0, editor.COL_STT).text()

    # 5. Live badge refresh when text edited & overlaps fixed
    editor.clear_time_filter()
    editor.all_segments[1]['text'] = 'Đã gõ chữ'
    editor.fix_overlaps(mode='keep_prev', all_overlaps=True)
    assert editor.chip_filter_empty.text() == 'Câu trống (1)'
    assert editor.chip_filter_overlap.text() == 'Chồng lấn (0)'

    # 6. Loading new segments resets chip back to 'all'
    editor.load_canonical_segments(
        [{'id': 'n1', 'start_ms': 1000, 'end_ms': 2500, 'text': 'Mới'}],
        'new.srt',
    )
    assert editor._active_quality_filter == 'all'
    assert editor.chip_filter_all.isChecked() is True
    assert editor.chip_filter_all.text() == 'Tất cả (1)'
    editor.close()


def test_subeditor_untranslated_filter_chip_detects_info_cjk_and_full_sub_gen_and_updates_live(qapp):
    """Chip 'Chưa dịch (N)' lọc đúng câu còn chữ gốc / sau Full Subtitle Gen, loại trừ Câu trống, và tự cập nhật live."""
    import copy

    editor = SubtitleEditorWidget()
    editor.undo_manager = GlobalUndoManager()
    segments = [
        {'id': 'u1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:02,500', 'text': ''},
        {'id': 'u2', 'stt': '2', 'start': '00:00:03,000', 'end': '00:00:04,500', 'text': '[ Chưa có nội dung ]'},
        {'id': 'u3', 'stt': '3', 'start': '00:00:05,000', 'end': '00:00:07,000', 'text': 'おはよう', 'original_text': 'おはよう'},
        {'id': 'u4', 'stt': '4', 'start': '00:00:08,000', 'end': '00:00:10,000', 'text': 'Xin chào ありがとう'},
        {'id': 'u5', 'stt': '5', 'start': '00:01:02,000', 'end': '00:01:04,000', 'text': 'What is happening here?', 'original_text': 'What is happening here?'},
        {'id': 'u6', 'stt': '6', 'start': '00:01:05,000', 'end': '00:01:07,000', 'text': 'Chào buổi sáng'},
    ]
    editor.all_segments = copy.deepcopy(segments)
    editor.render_page()

    assert editor.chip_filter_empty.text() == 'Câu trống (2)'
    assert editor.chip_filter_untranslated.text() == 'Chưa dịch (3)'

    # Clicking 'Chưa dịch (3)' displays only u3, u4, u5 while preserving canonical all_segments
    editor.chip_filter_untranslated.click()
    assert editor._active_quality_filter == 'untranslated'
    assert editor.table.rowCount() == 3
    assert [editor.table.item(r, editor.COL_STT).text().strip() for r in range(3)] == ['3', '4', '5']
    assert len(editor.all_segments) == 6

    # Combine with minute time-range filter [1, 2) -> only u5 matches in that minute
    editor.range_start_input.setText('1')
    editor.range_end_input.setText('2')
    editor.apply_time_filter()
    assert editor.chip_filter_untranslated.text() == 'Chưa dịch (1)'
    assert editor.table.rowCount() == 1
    assert editor.table.item(0, editor.COL_STT).text().strip() == '5'

    # Clear minute filter and simulate live Full Subtitle Gen + translation updates
    editor.clear_time_filter()
    editor.all_segments[0]['text'] = 'こんにちは'
    editor.all_segments[0]['original_text'] = 'こんにちは'
    editor.update_row_text_in_place(0, 'こんにちは')
    assert editor.chip_filter_empty.text() == 'Câu trống (1)'
    assert editor.chip_filter_untranslated.text() == 'Chưa dịch (4)'

    editor.all_segments[2]['text'] = 'Chào buổi sáng nhé'
    editor.update_row_text_in_place(2, 'Chào buổi sáng nhé')
    assert editor.chip_filter_untranslated.text() == 'Chưa dịch (3)'

    # Loading new segments resets back to 'all'
    editor.load_canonical_segments(
        [{'id': 'n1', 'start_ms': 1000, 'end_ms': 2500, 'text': 'Mới'}],
        'new.srt',
    )
    assert editor._active_quality_filter == 'all'
    assert editor.chip_filter_untranslated.text() == 'Chưa dịch (0)'
    editor.close()
