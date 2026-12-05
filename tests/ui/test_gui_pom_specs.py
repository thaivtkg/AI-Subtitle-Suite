# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/gui/specs/test_sub_editor_flow.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt

def test_flow_edit_text_syncs_to_table_and_model(sub_editor_driver):
    """
    User Flow:
    1. Select first segment via Page Object.
    2. Enter new text into CurrentSubtitleEditor.
    3. Verify text reflects in editor, table cell, and data model.
    """
    editor, page, driver = sub_editor_driver
    assert page.get_current_text() == 'Câu thứ nhất ban đầu'
    assert page.get_table_cell_text(0, 4) == 'Câu thứ nhất ban đầu'
    driver.assert_visible(page.txt_content, True)
    new_text = 'Nội dung biên tập tự động qua GUI Driver'
    page.type_current_text(new_text, clear_first=True, wait_debounce=True)
    assert page.get_current_text() == new_text
    assert page.get_table_cell_text(0, 4) == new_text
    assert editor.all_segments[0]['text'] == new_text

def test_flow_navigation_between_segments(sub_editor_driver):
    """
    User Flow:
    1. Select Row 0 -> verify title #1.
    2. Click '>' (Next Segment) -> verify advances to Row 1 and title #2.
    3. Click '<' (Previous Segment) -> verify returns to Row 0.
    """
    editor, page, driver = sub_editor_driver
    assert '#1' in page.get_current_title()
    assert page.get_current_text() == 'Câu thứ nhất ban đầu'
    page.click_next_segment()
    assert '#2' in page.get_current_title()
    assert page.get_current_text() == 'Câu thứ hai ban đầu'
    page.click_prev_segment()
    assert '#1' in page.get_current_title()
    assert page.get_current_text() == 'Câu thứ nhất ban đầu'

def test_flow_undo_redo_via_page_object(sub_editor_driver):
    """
    User Flow:
    1. Edit text on Row 0.
    2. Trigger Undo -> verify text and table restore to original.
    3. Trigger Redo -> verify new text is restored.
    """
    editor, page, driver = sub_editor_driver
    original_text = 'Câu thứ nhất ban đầu'
    modified_text = 'Phiên bản chỉnh sửa'
    page.type_current_text(modified_text, clear_first=True, wait_debounce=True)
    assert page.get_current_text() == modified_text
    assert page.get_table_cell_text(0, 4) == modified_text
    editor.undo_manager.undo()
    driver.wait_ms(50)
    assert page.get_current_text() == original_text
    assert page.get_table_cell_text(0, 4) == original_text
    assert editor.all_segments[0]['text'] == original_text
    editor.undo_manager.redo()
    driver.wait_ms(50)
    assert page.get_current_text() == modified_text
    assert page.get_table_cell_text(0, 4) == modified_text
    assert editor.all_segments[0]['text'] == modified_text

def test_flow_cursor_preservation_under_live_qtbot(sub_editor_driver):
    """
    User Flow (BUG-SUB-001 regression gate under POM):
    Simulates real user typing key by key and verifies cursor position is NOT reset to 0
    after debounce execution.
    """
    editor, page, driver = sub_editor_driver
    txt_widget = page.txt_content
    txt_widget.setFocus()
    txt_widget.setPlainText('Gõ kiểm tra con trỏ')
    cursor = txt_widget.textCursor()
    cursor.setPosition(len('Gõ kiểm tra con trỏ'))
    txt_widget.setTextCursor(cursor)
    driver.wait_ms(350)
    actual_pos = txt_widget.textCursor().position()
    assert actual_pos == len('Gõ kiểm tra con trỏ'), f"Cursor jumped to {actual_pos} instead of {len('Gõ kiểm tra con trỏ')}"

def test_flow_sub_editor_vertical_alignment_and_newline_sanitization(sub_editor_driver):
    """
    PLAN-SUBEDITOR-ALIGNMENT-AND-SANITIZATION-001 & PLAN-UI-DRIVER-E2E-VERIFICATION-001:
    Verify via QtDriver that leading/trailing newlines are stripped in both table_subtitles
    and CurrentSubtitleEditor, and table cells are vertically centered (Qt.AlignVCenter).
    """
    editor, page, driver = sub_editor_driver
    editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '\n\nEm cảm ơn ngài\n'}]
    editor.render_page()
    page.select_row(0)
    driver.wait_ms(50)
    assert page.get_table_cell_text(0, 4) == 'Em cảm ơn ngài'
    assert page.get_current_text() == 'Em cảm ơn ngài'
    assert bool(page.get_table_cell_alignment(0, 4) & int(Qt.AlignVCenter)) is True

def test_flow_rescan_button_click_via_qt_driver_triggers_large_v3_and_vram_guard(main_window_driver, monkeypatch):
    """
    BUG-SCAN-ID-001 & PLAN-RESCAN-LARGEV3-VRAM-GUARD-AND-LOG-COMPRESSION-001:
    Click real btn_current_sub_scan via QtDriver on a segment without explicit 'id' (only 'stt').
    Verify scan_mode=='asr', model_size=='large-v3', compute_type=='float16', and callback updates table.
    """
    from unittest.mock import MagicMock
    from core.project.model_manager import ModelManager
    from core.asr.SegmentScanWorker import SegmentScanWorker
    win, driver, sub_page, _cat_page, _timeline_page = main_window_driver
    win.project_service.current_project = MagicMock(project_id='p_e2e', video_path='dummy.mp4')
    win.current_vid = 'dummy.mp4'
    win.subtitle_whisper_service.device = 'cuda'
    win.sub_editor.all_segments = [{'stt': 1, 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu cũ'}]
    win.sub_editor.render_page()
    sub_page.select_row(0)
    driver.wait_ms(50)
    monkeypatch.setattr(ModelManager, 'is_installed', staticmethod(lambda m: True))
    monkeypatch.setattr(SegmentScanWorker, 'start', lambda self: None)
    sub_page.click_scan()
    driver.wait_ms(50)
    assert hasattr(win, 'scan_worker') and win.scan_worker is not None
    assert win.scan_worker.scan_mode == 'asr'
    assert win.scan_worker.request.model_size == 'large-v3'
    assert win.scan_worker.request.compute_type in ('float16', 'int8_float16')
    assert win.scan_worker.request.use_vad is True
    win._on_segment_scan_finished(win.scan_worker.segment_id, 'Câu mới từ large-v3')
    driver.wait_ms(50)
    assert sub_page.get_table_cell_text(0, 4) == 'Câu mới từ large-v3'
    assert sub_page.get_current_text() == 'Câu mới từ large-v3'
    win.project_service.current_project = None

def test_flow_activity_log_view_filters_and_noise_suppression_via_qt_driver(main_window_driver):
    """
    BUG-LOG-PREFIX-002 & GAP-UI-DRIVER-003:
    Verify ActivityLogView objectName locators, noise suppression, single prefix on _on_timing_log,
    and source filter switching ('CAT' vs 'ASR') via QtDriver.
    """
    from PySide6.QtWidgets import QComboBox, QPushButton, QTextEdit
    win, driver, _sub_page, _cat_page, _timeline_page = main_window_driver
    source_filter = driver.find_widget('activity_source_filter', root=win.log_box, widget_type=QComboBox)
    clear_btn = driver.find_widget('activity_clear_button', root=win.log_box, widget_type=QPushButton)
    log_text = driver.find_widget('activity_log_text', root=win.log_box, widget_type=QTextEdit)
    driver.click(clear_btn)
    driver.wait_ms(50)
    win.append_log('llama_kv_cache_iswa: using full-size SWA cache')
    win.append_log('[MODEL_COMMIT] target=0')
    win.append_log('[CAT] Câu #1: Ngươi tìm ta đây rốt cuộc có chuyện gì?')
    win._on_timing_log('[ASR] VRAM đạt 75% (>65%) ➔ Tự động chuyển sang int8_float16.')
    driver.wait_ms(50)
    plain = log_text.toPlainText()
    assert 'llama_kv_cache_iswa' not in plain
    assert '[MODEL_COMMIT]' not in plain
    assert '[TIMING] [ASR]' not in plain
    assert 'Ngươi tìm ta đây rốt cuộc có chuyện gì?' in plain
    assert 'Tự động chuyển sang int8_float16' in plain
    source_filter.setCurrentText('CAT')
    driver.wait_ms(50)
    assert 'Ngươi tìm ta đây rốt cuộc có chuyện gì?' in log_text.toPlainText()
    assert 'Tự động chuyển sang int8_float16' not in log_text.toPlainText()
    source_filter.setCurrentText('ASR')
    driver.wait_ms(50)
    assert 'Tự động chuyển sang int8_float16' in log_text.toPlainText()
    assert 'Ngươi tìm ta đây rốt cuộc có chuyện gì?' not in log_text.toPlainText()

def test_flow_workspace_model_banner_visibility_and_sync(main_window_driver):
    """
    Verify top-bar Model & ASR/VAD banners and two separate config dialogs:
    - Both banners hidden outside Studio Workspace (Dashboard / Queue / Translation).
    - Visible inside Studio Workspace (tab 1) and sync immediately when switching models or VAD preset.
    - ModelConfigDialog and AsrVadConfigDialog are separate dialogs hosting detached panel sections cleanly.
    """
    from PySide6.QtWidgets import QDialog
    win, driver, _sub_page, _cat_page, _timeline_page = main_window_driver
    model_banner = getattr(win, 'btn_workspace_model_banner', None)
    vad_banner = getattr(win, 'btn_workspace_vad_banner', None)
    assert model_banner is not None
    assert vad_banner is not None
    model_dlg = getattr(win, 'model_config_dialog', None)
    vad_dlg = getattr(win, 'asr_vad_config_dialog', None)
    assert isinstance(model_dlg, QDialog)
    assert isinstance(vad_dlg, QDialog)
    assert model_dlg is not vad_dlg
    assert model_dlg.isAncestorOf(win.generation_panel.model_group)
    assert vad_dlg.isAncestorOf(win.generation_panel.asr_vad_group)
    assert not model_dlg.isAncestorOf(win.generation_panel.asr_vad_group)
    assert not vad_dlg.isAncestorOf(win.generation_panel.model_group)
    win.switch_page(0, animate=False)
    driver.wait_ms(30)
    assert model_banner.isVisible() is False
    assert vad_banner.isVisible() is False
    win.switch_page(1, animate=False)
    driver.wait_ms(30)
    assert model_banner.isVisible() is True
    assert vad_banner.isVisible() is True
    active_model = win.generation_panel._get_effective_model_size()
    assert active_model in model_banner.text()
    assert 'VAD:' in vad_banner.text()
    idx_k21 = win.generation_panel.cmb_specialized_model.findData('kotoba-whisper-v2.1')
    assert idx_k21 > 0
    win.generation_panel.cmb_specialized_model.setCurrentIndex(idx_k21)
    driver.wait_ms(30)
    assert 'kotoba-whisper-v2.1' in model_banner.text()
    assert 'Chuyên ngữ' in model_banner.text()
    assert '350ms / 0.25' in vad_banner.text()
    idx_cfg9 = win.generation_panel.cmb_vad_preset.findData('cfg9')
    assert idx_cfg9 >= 0
    win.generation_panel.cmb_vad_preset.setCurrentIndex(idx_cfg9)
    driver.wait_ms(30)
    assert 'Giọng vang / Reverb · 200ms / 0.10' in vad_banner.text()
    from PySide6.QtWidgets import QApplication, QPushButton
    driver.click(win.btn_workspace_model_banner)
    driver.wait_ms(30)
    assert model_dlg.isVisible() is True
    assert vad_dlg.isVisible() is False
    driver.click(win.btn_workspace_vad_banner)
    driver.wait_ms(40)
    assert vad_dlg.isVisible() is True
    assert model_dlg.isVisible() is False
    assert not model_dlg.isModal() and (not vad_dlg.isModal())
    assert QApplication.activeModalWidget() not in (model_dlg, vad_dlg)
    for dlg in (model_dlg, vad_dlg):
        close_btn = dlg.findChild(QPushButton, 'btn_dialog_close')
        assert close_btn is not None
        assert close_btn.text() == '✕'
        assert close_btn.width() >= 30
        assert close_btn.height() >= 26
        assert close_btn.fontMetrics().horizontalAdvance('✕') <= close_btn.width()
    _, _, pad_hint_lbl = win.generation_panel._vad_row_widgets['speech_pad']
    assert pad_hint_lbl.width() >= pad_hint_lbl.sizeHint().width()
    from unittest.mock import patch
    from ui.dialogs.hotkeys_cheatsheet_dialog import HotkeysCheatsheetDialog
    with patch.object(HotkeysCheatsheetDialog, 'exec', return_value=0):
        win.action_show_hotkeys()
    driver.wait_ms(20)
    assert vad_dlg.isVisible() is False
    assert model_dlg.isVisible() is False
    driver.click(win.btn_workspace_model_banner)
    driver.wait_ms(30)
    assert model_dlg.isVisible() is True
    assert vad_dlg.isVisible() is False
    driver.click(model_dlg.findChild(QPushButton, 'btn_dialog_close'))
    driver.wait_ms(30)
    assert model_dlg.isVisible() is False
    assert vad_dlg.isVisible() is False
    p = win.generation_panel
    win.overlay_host.show()
    win.overlay_host.resize(900, 650)
    win.generation_drawer.resize(620, 620)
    driver.wait_ms(40)
    assert p.btn_open_model_config_dialog.height() == 34
    assert p.btn_open_asr_vad_dialog.height() == 34
    assert abs(p.btn_open_model_config_dialog.width() - p.btn_open_asr_vad_dialog.width()) <= 2
    assert abs(p.btn_range_timeline.width() - p.btn_range_preview.width()) <= 2
    assert p.btn_range_timeline.height() == p.btn_range_preview.height() == 34
    assert abs(p.txt_start.width() - p.btn_range_timeline.width()) <= 2
    assert abs(p.txt_end.width() - p.btn_range_preview.width()) <= 2
    assert abs(p.txt_start.width() - p.txt_end.width()) <= 2
    assert p.txt_start.height() == p.txt_end.height() == 32
    unit_left = p.cmb_range_unit.mapTo(p.range_group, p.cmb_range_unit.rect().topLeft()).x()
    unit_right = p.cmb_range_unit.mapTo(p.range_group, p.cmb_range_unit.rect().topRight()).x()
    start_left = p.txt_start.mapTo(p.range_group, p.txt_start.rect().topLeft()).x()
    timeline_left = p.btn_range_timeline.mapTo(p.range_group, p.btn_range_timeline.rect().topLeft()).x()
    end_left = p.txt_end.mapTo(p.range_group, p.txt_end.rect().topLeft()).x()
    preview_left = p.btn_range_preview.mapTo(p.range_group, p.btn_range_preview.rect().topLeft()).x()
    start_right = p.txt_start.mapTo(p.range_group, p.txt_start.rect().topRight()).x()
    timeline_right = p.btn_range_timeline.mapTo(p.range_group, p.btn_range_timeline.rect().topRight()).x()
    end_right = p.txt_end.mapTo(p.range_group, p.txt_end.rect().topRight()).x()
    preview_right = p.btn_range_preview.mapTo(p.range_group, p.btn_range_preview.rect().topRight()).x()
    assert abs(unit_left - start_left) <= 2
    assert abs(start_left - timeline_left) <= 2
    assert abs(start_right - timeline_right) <= 2
    assert abs(end_left - preview_left) <= 2
    assert abs(unit_right - end_right) <= 2
    assert abs(unit_right - preview_right) <= 2
    assert p.cmb_range_unit.width() > 210
    assert p.cmb_mode.width() > 210
    assert p.cmb_batch_mode.width() == p.spin_batch_val.width()
    assert p.cmb_range_unit.height() == p.cmb_mode.height() == p.cmb_batch_mode.height() == p.spin_batch_val.height() == 32
    win.overlay_host.hide()
    driver.click(win.generation_panel.btn_open_model_config_dialog)
    driver.wait_ms(30)
    assert model_dlg.isVisible() is True
    assert not model_dlg.isModal()
    assert QApplication.activeModalWidget() is not model_dlg
    model_dlg.accept()
    driver.wait_ms(20)
    win.switch_page(5, animate=False)
    driver.wait_ms(30)
    assert model_banner.isVisible() is False
    assert vad_banner.isVisible() is False
    win.switch_page(2, animate=False)
    driver.wait_ms(30)
    assert model_banner.isVisible() is False
    assert vad_banner.isVisible() is False
    win.generation_panel.cmb_specialized_model.setCurrentIndex(0)
    win.switch_page(1, animate=False)
    driver.wait_ms(30)
    assert model_banner.isVisible() is True
    assert vad_banner.isVisible() is True
    assert 'Model:' in model_banner.text()


# ============================================================================
# Merged from: tests/gui/specs/test_timeline_flow.py
# ============================================================================
from unittest.mock import MagicMock
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTextEdit
from PySide6.QtTest import QTest

def test_flow_gap_manual_timing_creation(timeline_driver):
    """
    User Flow (Workflow 2: Gap Selection & Creation):
    1. Load 2 segments with a 4000ms gap between them [3000ms -> 7000ms].
    2. Select the gap in TimelineWidget.
    3. Verify '➕ Tạo Timing thủ công' button is enabled.
    4. Click the button via Page Object.
    5. Assert new segment [3000ms -> 7000ms] is inserted chronologically.
    6. Verify TimelineTrack and SubEditor stay synchronized (3 segments).
    """
    win, driver, timeline_page, sub_page = timeline_driver
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Phân đoạn đầu', 'style_preset': 'normal'}
    seg2 = {'id': 'seg2', 'stt': '2', 'start': '00:00:07,000', 'end': '00:00:09,000', 'start_ms': 7000, 'end_ms': 9000, 'text': 'Phân đoạn cuối', 'style_preset': 'normal'}
    timeline_page.load_segments([seg1, seg2], duration_ms=20000)
    assert timeline_page.get_segment_count() == 2
    gaps = timeline_page.get_gaps()
    assert len(gaps) >= 1
    timeline_page.select_gap_by_range(3000, 7000)
    assert timeline_page.btn_create_manual_gap.isEnabled() is True
    timeline_page.click_create_manual_gap()
    assert timeline_page.get_segment_count() == 3
    assert len(win.sub_editor.all_segments) == 3
    created_seg = win.sub_editor.all_segments[1]
    assert created_seg['start'] == '00:00:03,000'
    assert created_seg['end'] == '00:00:07,000'
    assert created_seg['start_ms'] == 3000
    assert created_seg['end_ms'] == 7000
    assert win.timeline_widget.generation_range is None

def test_flow_live_tap_to_time_mark_in_and_out(timeline_driver):
    """
    User Flow (Workflow 3: Live Tap-to-Time Mark In / Mark Out):
    1. Start with empty subtitles.
    2. Park playhead at 10000ms and trigger Mark In ('[').
    3. Verify Mark In timestamp is pinned to 10000ms.
    4. Seek playhead to 12500ms and trigger Mark Out (']').
    5. Verify Mark In is cleared and new segment [10000ms -> 12500ms] is generated.
    6. Verify TimelineTrack and SubEditor reflect the new segment.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    timeline_page.load_segments([], duration_ms=30000)
    win._get_current_video_duration_ms = MagicMock(return_value=30000)
    win._get_current_playhead_ms = MagicMock(return_value=10000)
    timeline_page.press_mark_in(ensure_unfocused=True)
    assert timeline_page.get_manual_mark_in_ms() == 10000
    assert timeline_page.waveform._selected_range_ms == (10000, 10250)
    win._get_current_playhead_ms.return_value = 12500
    timeline_page.press_mark_out(ensure_unfocused=True)
    assert timeline_page.get_manual_mark_in_ms() is None
    assert timeline_page.get_segment_count() == 1
    assert len(win.sub_editor.all_segments) == 1
    created_seg = win.sub_editor.all_segments[0]
    assert created_seg['start'] == '00:00:10,000'
    assert created_seg['end'] == '00:00:12,500'
    assert created_seg['start_ms'] == 10000
    assert created_seg['end_ms'] == 12500

def test_flow_focus_guard_on_mark_in_out(timeline_driver):
    """
    User Flow (Focus Guard Integrity):
    When focus is inside an editor (QTextEdit or QLineEdit), pressing '[' or ']'
    must NOT trigger Mark In / Mark Out, preventing accidental timing triggers while typing.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Nội dung đang gõ', 'style_preset': 'normal'}
    timeline_page.load_segments([seg1], duration_ms=20000)
    win.sub_editor.select_segment(0)
    driver.wait_ms(50)
    txt_widget = sub_page.txt_content
    txt_widget.setFocus()
    driver.wait_ms(30)
    assert QApplication.focusWidget() == txt_widget
    win._get_current_playhead_ms = MagicMock(return_value=5000)
    win._manual_mark_in_ms = None
    timeline_page.press_mark_in(ensure_unfocused=False)
    assert timeline_page.get_manual_mark_in_ms() is None
    win._manual_mark_in_ms = 5000
    timeline_page.press_mark_out(ensure_unfocused=False)
    assert timeline_page.get_manual_mark_in_ms() == 5000
    win._manual_mark_in_ms = None

def test_flow_add_manual_timing_toolbar_at_playhead(timeline_driver):
    """
    User Flow (Workflow 1: Toolbar '➕ Thêm Timing' Button):
    1. Load 1 segment [1000ms -> 4000ms].
    2. Park playhead at 2000ms (inside existing segment).
    3. Click '➕ Thêm Timing' on the toolbar via Page Object.
    4. Assert new 2000ms segment is appended right after the active segment [4000ms -> 6000ms].
    5. Verify TimelineTrack and SubEditor are synced with 2 segments.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:04,000', 'start_ms': 1000, 'end_ms': 4000, 'text': 'Câu một', 'style_preset': 'normal'}
    timeline_page.load_segments([seg1], duration_ms=20000)
    win._get_current_video_duration_ms = MagicMock(return_value=20000)
    win._get_current_playhead_ms = MagicMock(return_value=2000)
    timeline_page.click_add_manual_timing_toolbar()
    assert timeline_page.get_segment_count() == 2
    assert len(win.sub_editor.all_segments) == 2
    new_seg = win.sub_editor.all_segments[1]
    assert new_seg['start'] == '00:00:04,000'
    assert new_seg['end'] == '00:00:06,000'
    assert new_seg['start_ms'] == 4000
    assert new_seg['end_ms'] == 6000

def test_flow_timeline_bulk_delete_button_and_atomic_undo(timeline_driver):
    """
    User Flow (Bulk Delete via Timeline Toolbar btn_timeline_batch_delete):
    1. Load 4 segments.
    2. Multi-select non-contiguous segments #1 and #3 via SelectionController (Timeline).
    3. Verify btn_timeline_batch_delete shows 'Xóa (2 câu)' and is enabled.
    4. Click btn_timeline_batch_delete via POM Page Object (confirm Yes).
    5. Verify 2 segments remain with renumbered STT and synced Timeline.
    6. Trigger Undo -> all 4 segments restored atomically.
    """
    from unittest.mock import patch
    from PySide6.QtWidgets import QMessageBox
    from core.subtitle.selection_controller import SelectionSource
    win, driver, timeline_page, sub_page = timeline_driver
    segs = [{'id': f'bd-{i}', 'stt': str(i), 'start': f'00:00:{i * 3:02d},000', 'end': f'00:00:{i * 3 + 2:02d},000', 'start_ms': i * 3000, 'end_ms': i * 3000 + 2000, 'text': f'Câu {i}', 'style_preset': 'normal'} for i in range(1, 5)]
    timeline_page.load_segments(segs, duration_ms=20000)
    win.selection_controller.select_multiple([0, 2], {'bd-1', 'bd-3'}, SelectionSource.TIMELINE)
    timeline_page.wait_ms(30)
    btn_del = timeline_page.btn_timeline_batch_delete
    assert btn_del is not None
    assert btn_del.isEnabled() is True
    assert btn_del.text() == 'Xóa (2 câu)'
    with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
        timeline_page.click_batch_delete()
    assert [s['id'] for s in win.sub_editor.all_segments] == ['bd-2', 'bd-4']
    assert [s['stt'] for s in win.sub_editor.all_segments] == ['1', '2']
    assert timeline_page.get_segment_count() == 2
    win.undo_manager.undo()
    timeline_page.wait_ms(30)
    assert [s['id'] for s in win.sub_editor.all_segments] == ['bd-1', 'bd-2', 'bd-3', 'bd-4']
    assert timeline_page.get_segment_count() == 4


def test_flow_e2e_pin_playhead_start_end_pause_and_create_timing(timeline_driver):
    """
    E2E User Journey (Playhead Pin In / Pin Out Auto-Pause -> Re-pin -> Enter Create -> Undo):
    1. Load 1 focused segment [1000ms -> 3000ms] with active main + aux playback.
    2. Click '📌 In' at 5200ms -> must NOT pause playback, unlocks manual Start/End, fills 00:00:05,200, clears stale End.
    3. Click '📌 Out' at 8900ms -> MUST pause main + aux playback BEFORE reading playhead_ms (0 ms drift),
       fills 00:00:08,900, highlights waveform, enables create button, focuses End input.
    4. Re-pin '📌 Out' after nudging playhead back to 8400ms -> preserves Start, overwrites End to 00:00:08,400.
    5. Press Enter on End -> inserts [5200ms, 8400ms] into SubEditor & Timeline; Undo restores cleanly.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    seg1 = {
        'id': 'pin-seg-1',
        'stt': '1',
        'start': '00:00:01,000',
        'end': '00:00:03,000',
        'start_ms': 1000,
        'end_ms': 3000,
        'text': 'Câu có sẵn',
        'style_preset': 'normal',
    }
    timeline_page.load_segments([seg1], duration_ms=20000)
    win.sub_editor.select_segment(0)
    timeline_page.wait_ms(30)
    assert timeline_page.start_range_edit.isReadOnly() is True

    events = []
    current_pos = {'ms': 5200}

    def _fake_playhead():
        events.append(('read_playhead', current_pos['ms']))
        return current_pos['ms']

    def _fake_cancel_seg(pause=False):
        events.append(('cancel_segment_playback', pause))

    def _fake_player_pause():
        events.append(('player_pause', current_pos['ms']))

    def _fake_aux_pause():
        events.append(('aux_pause', current_pos['ms']))

    win._get_current_video_duration_ms = MagicMock(return_value=20000)
    win._get_current_playhead_ms = _fake_playhead
    win.timeline_widget.playhead_ms_provider = _fake_playhead
    win.video_player.cancel_segment_playback = _fake_cancel_seg
    win.video_player.player.pause = _fake_player_pause
    win.video_player._aux_player = MagicMock()
    win.video_player._aux_player.pause = _fake_aux_pause

    # Step 1: Click 📌 In while playing -> must NOT pause main playback or trigger cancel_segment_playback(pause=True)
    timeline_page.click_pin_start()
    assert not any(ev[0] in ('player_pause', 'cancel_segment_playback') for ev in events), f"Unexpected pause on Pin In: {events}"
    assert timeline_page.start_range_edit.isReadOnly() is False
    assert timeline_page.start_range_edit.text() == '00:00:05,200'
    assert timeline_page.end_range_edit.text() == ''
    assert timeline_page.btn_create_manual_gap.isEnabled() is False

    # Step 2: Advance playhead and click 📌 Out -> pause MUST execute BEFORE reading playhead
    events.clear()
    current_pos['ms'] = 8900
    timeline_page.click_pin_end()
    event_names = [ev[0] for ev in events]
    assert 'player_pause' in event_names
    assert 'aux_pause' in event_names
    assert 'read_playhead' in event_names
    assert event_names.index('player_pause') < event_names.index('read_playhead')
    assert event_names.index('aux_pause') < event_names.index('read_playhead')
    assert timeline_page.start_range_edit.text() == '00:00:05,200'
    assert timeline_page.end_range_edit.text() == '00:00:08,900'
    assert timeline_page.waveform._selected_range_ms == (5200, 8900)
    assert timeline_page.btn_create_manual_gap.isEnabled() is True

    # Step 3: User clicked slightly late -> nudge back to 8400ms and re-pin 📌 Out
    current_pos['ms'] = 8400
    timeline_page.click_pin_end()
    assert timeline_page.start_range_edit.text() == '00:00:05,200'
    assert timeline_page.end_range_edit.text() == '00:00:08,400'
    assert timeline_page.waveform._selected_range_ms == (5200, 8400)

    # Step 4: Press Enter on End -> creates exact timing [5200, 8400]
    timeline_page.press_enter_on_end_range()
    assert len(win.sub_editor.all_segments) == 2
    assert timeline_page.get_segment_count() == 2
    created = win.sub_editor.all_segments[1]
    assert created['start_ms'] == 5200
    assert created['end_ms'] == 8400
    assert created['start'] == '00:00:05,200'
    assert created['end'] == '00:00:08,400'

    # Step 5: Undo reverts cleanly
    win.undo_manager.undo()
    timeline_page.wait_ms(30)
    assert len(win.sub_editor.all_segments) == 1
    assert timeline_page.get_segment_count() == 1


def test_flow_e2e_pin_end_first_when_focused_and_disabled_without_media(timeline_driver):
    """
    E2E User Journey (Edge Cases for Playhead Pin Buttons):
    1. When duration_ms == 0 (no media), both 📌 In and 📌 Out are disabled.
    2. When a segment is focused (readOnly=True), clicking 📌 Out first pauses playback,
       clears stale Start, fills End, prompts for Start, and waits until 📌 In is clicked
       before enabling manual timing creation.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    win.timeline_widget.clear()
    timeline_page.wait_ms(20)
    assert timeline_page.btn_pin_start.isEnabled() is False
    assert timeline_page.btn_pin_end.isEnabled() is False

    seg1 = {
        'id': 'edge-seg-1',
        'stt': '1',
        'start': '00:00:01,000',
        'end': '00:00:03,000',
        'start_ms': 1000,
        'end_ms': 3000,
        'text': 'Câu đầu',
        'style_preset': 'normal',
    }
    timeline_page.load_segments([seg1], duration_ms=20000)
    win.sub_editor.select_segment(0)
    timeline_page.wait_ms(30)
    assert timeline_page.btn_pin_start.isEnabled() is True
    assert timeline_page.btn_pin_end.isEnabled() is True

    playhead = {'ms': 6500}
    win._get_current_video_duration_ms = MagicMock(return_value=20000)
    win._get_current_playhead_ms = lambda: playhead['ms']
    win.timeline_widget.playhead_ms_provider = lambda: playhead['ms']
    pause_spy = MagicMock()
    win.video_player.player.pause = pause_spy

    # Pin Out first while focused on seg1
    timeline_page.click_pin_end()
    assert pause_spy.called is True
    assert timeline_page.start_range_edit.isReadOnly() is False
    assert timeline_page.start_range_edit.text() == ''
    assert timeline_page.end_range_edit.text() == '00:00:06,500'
    assert 'Start' in timeline_page.container.range_validation.text()
    assert timeline_page.btn_create_manual_gap.isEnabled() is False

    # Now pin Start at 4200ms and create timing via button
    playhead['ms'] = 4200
    timeline_page.click_pin_start()
    assert timeline_page.start_range_edit.text() == '00:00:04,200'
    assert timeline_page.end_range_edit.text() == '00:00:06,500'
    assert timeline_page.btn_create_manual_gap.isEnabled() is True
    timeline_page.click_create_manual_gap()
    assert len(win.sub_editor.all_segments) == 2
    assert (win.sub_editor.all_segments[1]['start_ms'], win.sub_editor.all_segments[1]['end_ms']) == (4200, 6500)


def test_flow_e2e_subeditor_filter_chips_badges_and_time_range_intersection(timeline_driver):
    """
    E2E User Journey (SubEditor 4 Quick Filter Chips + Time-Range Intersection + Live Badge Update):
    1. Load 6 subtitles spanning 0–2 minutes covering normal, empty, placeholder, overlap pair, <500ms, and >6000ms.
    2. Verify initial badge counts on all 4 chips and that switching chips filters display-only without mutating all_segments or STTs.
    3. Combine with minute range filter [0 -> 1 min] and verify intersection counts & visible rows.
    4. Edit an empty subtitle inline -> verify live badge count drops to 0 while canonical all_segments preserves all 6 rows.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    segs = [
        {'id': 'fc-1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Câu bình thường', 'style_preset': 'normal'},
        {'id': 'fc-2', 'stt': '2', 'start': '00:00:05,000', 'end': '00:00:07,000', 'start_ms': 5000, 'end_ms': 7000, 'text': '', 'style_preset': 'normal'},
        {'id': 'fc-3', 'stt': '3', 'start': '00:00:10,000', 'end': '00:00:14,000', 'start_ms': 10000, 'end_ms': 14000, 'text': 'Chồng lấn A', 'style_preset': 'normal'},
        {'id': 'fc-4', 'stt': '4', 'start': '00:00:13,500', 'end': '00:00:15,500', 'start_ms': 13500, 'end_ms': 15500, 'text': 'Chồng lấn B', 'style_preset': 'normal'},
        {'id': 'fc-5', 'stt': '5', 'start': '00:00:20,000', 'end': '00:00:20,300', 'start_ms': 20000, 'end_ms': 20300, 'text': 'Rất ngắn', 'style_preset': 'normal'},
        {'id': 'fc-6', 'stt': '6', 'start': '00:01:10,000', 'end': '00:01:17,500', 'start_ms': 70000, 'end_ms': 77500, 'text': '[ Chưa có nội dung ]', 'style_preset': 'normal'},
    ]
    timeline_page.load_segments(segs, duration_ms=120000)

    # Initial badges on full project
    assert sub_page.chip_filter_all.text() == 'Tất cả (6)'
    assert sub_page.chip_filter_empty.text() == 'Câu trống (2)'
    assert sub_page.chip_filter_overlap.text() == 'Chồng lấn (2)'
    assert sub_page.chip_filter_duration.text() == 'Ngắn / Dài (2)'
    assert sub_page.get_visible_stts() == ['1', '2', '3', '4', '5', '6']

    # Click each chip and verify exact STTs & untouched canonical data
    sub_page.click_filter_chip('empty')
    assert sub_page.get_visible_stts() == ['2', '6']
    assert len(win.sub_editor.all_segments) == 6

    sub_page.click_filter_chip('overlap')
    assert sub_page.get_visible_stts() == ['3', '4']
    assert len(win.sub_editor.all_segments) == 6

    sub_page.click_filter_chip('duration')
    assert sub_page.get_visible_stts() == ['5', '6']
    assert len(win.sub_editor.all_segments) == 6

    # Combine with minute filter [0 -> 1 min]: fc-6 (01:10) excluded -> 5 total, 1 empty, 2 overlap, 1 duration
    sub_page.set_time_range_minutes('0', '1')
    assert sub_page.chip_filter_all.text() == 'Tất cả (5)'
    assert sub_page.chip_filter_empty.text() == 'Câu trống (1)'
    assert sub_page.chip_filter_overlap.text() == 'Chồng lấn (2)'
    assert sub_page.chip_filter_duration.text() == 'Ngắn / Dài (1)'
    assert sub_page.get_visible_stts() == ['5']

    # Switch to empty chip within [0 -> 1 min] -> only STT #2 shown
    sub_page.click_filter_chip('empty')
    assert sub_page.get_visible_stts() == ['2']

    # Fill text for STT #2 -> live badge updates to Câu trống (0), canonical 6 rows intact
    sub_page.select_row(0)
    sub_page.type_current_text('Đã điền lời thoại mới')
    assert sub_page.chip_filter_empty.text() == 'Câu trống (0)'
    assert sub_page.get_visible_stts() == []
    assert len(win.sub_editor.all_segments) == 6
    assert win.sub_editor.all_segments[1]['text'] == 'Đã điền lời thoại mới'

    # Clear minute filter and return to 'all' -> all 6 restored with original STTs
    sub_page.set_time_range_minutes('', '')
    sub_page.click_filter_chip('all')
    assert sub_page.chip_filter_all.text() == 'Tất cả (6)'
    assert sub_page.chip_filter_empty.text() == 'Câu trống (1)'
    assert sub_page.get_visible_stts() == ['1', '2', '3', '4', '5', '6']
