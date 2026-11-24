# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/uat/test_checkpoint_rollback_uat.py
# ============================================================================
import pytest
from tests.e2e.conftest import generate_fake_segments
from core.subtitle.global_undo_manager import GlobalUndoManager

def test_checkpoint_and_rollback(gen_service):
    """
    Test Phase 1: Checkpoint creation, Rollback matching, duplicate handling.
    """
    segments_initial = generate_fake_segments(100)
    gen_service.create_history_checkpoint(segments_initial, is_initial=True)
    segments_60 = generate_fake_segments(60)
    gen_service.create_history_checkpoint(segments_60)
    segments_50 = generate_fake_segments(50)
    gen_service.create_history_checkpoint(segments_50)
    segments_30_1 = generate_fake_segments(30)
    gen_service.create_history_checkpoint(segments_30_1)
    segments_10 = generate_fake_segments(10)
    gen_service.create_history_checkpoint(segments_10)
    segments_30_2 = generate_fake_segments(30)
    segments_30_2[0]['text'] = 'Duplicate 30'
    gen_service.create_history_checkpoint(segments_30_2)
    history = gen_service.checkpoint_history
    assert len(history) == 5
    assert gen_service.initial_state is not None
    cp_60 = gen_service.get_rollback_checkpoint(target_count=60)
    assert cp_60 is not None
    assert cp_60.generated_count == 60
    assert len(cp_60.segments_snapshot) == 60
    cp_init = gen_service.get_rollback_checkpoint(target_count=0)
    assert cp_init == gen_service.initial_state
    id_1 = history[2].checkpoint_id
    id_2 = history[4].checkpoint_id
    cp_30_1 = gen_service.get_rollback_checkpoint(checkpoint_id=id_1)
    assert cp_30_1.segments_snapshot[0]['text'] != 'Duplicate 30'
    cp_30_2 = gen_service.get_rollback_checkpoint(checkpoint_id=id_2)
    assert cp_30_2.segments_snapshot[0]['text'] == 'Duplicate 30'
    segments_60[0]['text'] = 'Mutated'
    assert cp_60.segments_snapshot[0]['text'] != 'Mutated'


# ============================================================================
# Merged from: tests/uat/test_external_srt_workflow.py
# ============================================================================
import pytest
import os
import uuid
import sys
import subprocess
from unittest.mock import MagicMock
from core.asr.generation_service import SubtitleGenerationService
from tests.e2e.conftest import MockProjectService, generate_fake_segments

def test_external_srt_workflow_lifecycle(temp_project_dir):
    project_service = MockProjectService(temp_project_dir)
    os.makedirs(os.path.join(temp_project_dir, 'artifacts', 'timing'), exist_ok=True)
    service = SubtitleGenerationService(None, project_service)
    source_id = f'ext_srt_{uuid.uuid4().hex[:8]}'
    project_service.current_project.state.active_subtitle_source_id = source_id
    project_service.current_project.state.subtitle_sources = [{'id': source_id, 'name': 'external.srt', 'original_path': '/fake/path/external.srt'}]
    segments = generate_fake_segments(100)
    service.create_history_checkpoint(segments, is_initial=True)
    assert service.initial_state is not None
    assert service.initial_state.source_id == source_id
    assert len(service.initial_state.segments_snapshot) == 100
    segments_modified = generate_fake_segments(100)
    for i in range(10, 20):
        segments_modified[i]['text'] = f'Range Generated {i}'
    service.create_history_checkpoint(segments_modified, is_initial=False, is_range=True)
    assert len(service.checkpoint_history) == 1
    assert service.checkpoint_history[0].source_id == source_id
    normalized_proj_dir = temp_project_dir.replace('\\', '/')
    code = f'''\nimport sys\nimport os\nsys.path.append('.')\nfrom core.asr.generation_service import SubtitleGenerationService\nfrom tests.e2e.conftest import MockProjectService\n\nproject_service = MockProjectService("{normalized_proj_dir}")\nproject_service.current_project.state.active_subtitle_source_id = "{source_id}"\nproject_service.current_project.state.subtitle_sources = [\n    {{"id": "{source_id}", "name": "external.srt"}}\n]\n\nservice = SubtitleGenerationService(None, project_service)\nservice._ensure_history_loaded()\n\nassert service.initial_state is not None, "Initial state should persist for source"\nassert service.initial_state.source_id == "{source_id}"\nassert len(service.checkpoint_history) == 1, "Checkpoint history should have 1 item"\nassert service.checkpoint_history[0].source_id == "{source_id}"\nprint("OK")\n'''
    script_path = os.path.join(os.environ['TEMP'], 'check_ext_srt.py')
    with open(script_path, 'w', encoding='utf-8') as f:
        f.write(code)
    result = subprocess.run([sys.executable, script_path], capture_output=True, text=True)
    assert result.returncode == 0, f'Subprocess failed: {result.stderr}'
    assert 'OK' in result.stdout


# ============================================================================
# Merged from: tests/uat/test_full_workflow_uat.py
# ============================================================================
import pytest
import subprocess
import sys
import os

def test_full_workflow_e2e(temp_project_dir):
    """
    Simulates the exact workflow:
    GENERATE 100 -> MANUAL EDIT #20 -> GENERATE RANGE 40-60 -> ROLLBACK 30 -> UNDO -> REDO -> CLOSE -> REOPEN -> ROLLBACK INITIAL
    """
    script_1 = f'\nimport sys\nimport os\nimport copy\nsys.path.insert(0, r"{os.getcwd()}")\nfrom tests.e2e.conftest import MockProjectService, generate_fake_segments\nfrom core.asr.generation_service import SubtitleGenerationService\nfrom core.asr.subtitle_generation_request import SubtitleGenerationRequest\nfrom core.subtitle.global_undo_manager import GlobalUndoManager\nfrom ui.SubEditor import SubtitleEditorWidget\n\nfrom PySide6.QtWidgets import QApplication\napp = QApplication.instance() or QApplication(sys.argv)\nproject_dir = r"{temp_project_dir}"\nproject_service = MockProjectService(project_dir)\nservice = SubtitleGenerationService(None, project_service)\nservice.current_request = SubtitleGenerationRequest(request_id="req_1", project_id="uat_proj_1", source_fingerprint="video_hash_1", video_path="video.mp4", model_size="base", compute_type="int8", language="en", use_vad=False, min_silence_ms=500, word_timestamps=False, batch_mode="time")\n\nundo_manager = GlobalUndoManager()\nsub_editor = SubtitleEditorWidget()\nsub_editor.undo_manager = undo_manager\nundo_manager.state_changed.connect(sub_editor.render_page)\n\n# GENERATE 100\nsegments_100 = generate_fake_segments(100)\nsub_editor.all_segments = segments_100\nservice.create_history_checkpoint(segments_100, is_initial=True)\n\nstate_100 = copy.deepcopy(sub_editor.all_segments)\n\n# MANUAL EDIT #20\nsub_editor.all_segments[20]["text"] = "I manually edited this!"\nsub_editor.all_segments[20]["source"] = "manual"\nstate_edited = copy.deepcopy(sub_editor.all_segments)\n\n# GENERATE RANGE 40-60 (Assume it replaces 10 segments and adds 5 new ones, total = 95)\nsegments_range = generate_fake_segments(95)\nsegments_range[20] = state_edited[20] # Keep manual edit\nsub_editor.all_segments = segments_range\nservice.create_history_checkpoint(segments_range, is_range=True)\n\nstate_after_range = copy.deepcopy(sub_editor.all_segments)\n\n# Generate another one to have a 30 checkpoint to rollback to\nsegments_30 = generate_fake_segments(30)\nsub_editor.all_segments = segments_30\nservice.create_history_checkpoint(segments_30)\n\n# ROLLBACK 30\ncp_30 = service.get_rollback_checkpoint(target_count=30)\nservice.execute_rollback(None, sub_editor.all_segments, undo_manager, checkpoint_id=cp_30.checkpoint_id)\nstate_30 = copy.deepcopy(sub_editor.all_segments)\nassert len(state_30) == 30\n\n# UNDO\nundo_manager.undo()\nstate_after_undo = copy.deepcopy(sub_editor.all_segments)\nassert len(state_after_undo) == 30 # wait, undo of the 30-rollback takes us back to state before rollback (which was 30? No, before we generated 30, we were at 95. But wait, in the script we set sub_editor.all_segments = segments_30. The rollback command was given sub_editor.all_segments as before_segments. So before_segments was 30! Undo goes back to 30. That makes sense).\n\n# REDO\nundo_manager.redo()\nstate_after_redo = copy.deepcopy(sub_editor.all_segments)\nassert len(state_after_redo) == 30\n\n# Invariants\nassert len(service.checkpoint_history) == 2\nprint("Process 1 Completed Successfully")\n'
    script_path = os.path.join(temp_project_dir, 'process1.py')
    with open(script_path, 'w', encoding='utf-8') as f:
        f.write(script_1)
    result = subprocess.run([sys.executable, script_path], capture_output=True, text=True)
    assert result.returncode == 0, f'Process 1 failed: {result.stderr}'
    script_2 = f'\nimport sys\nimport os\nsys.path.insert(0, r"{os.getcwd()}")\nfrom tests.e2e.conftest import MockProjectService, generate_fake_segments\nfrom core.asr.generation_service import SubtitleGenerationService\nfrom core.asr.subtitle_generation_request import SubtitleGenerationRequest\nfrom core.subtitle.global_undo_manager import GlobalUndoManager\n\nfrom PySide6.QtWidgets import QApplication\napp = QApplication.instance() or QApplication(sys.argv)\nproject_dir = r"{temp_project_dir}"\nproject_service = MockProjectService(project_dir)\nservice = SubtitleGenerationService(None, project_service)\n\n# REOPEN -> ROLLBACK INITIAL\ncp_init = service.get_rollback_checkpoint(target_count=0)\nassert cp_init is not None\nassert cp_init.generated_count == 100\nassert cp_init.segments_snapshot[0]["id"] == "seg_0"\nprint("Process 2 Completed Successfully")\n'
    script_path2 = os.path.join(temp_project_dir, 'process2.py')
    with open(script_path2, 'w', encoding='utf-8') as f:
        f.write(script_2)
    result2 = subprocess.run([sys.executable, script_path2], capture_output=True, text=True)
    assert result2.returncode == 0, f'Process 2 failed: {result2.stderr}'


# ============================================================================
# Merged from: tests/uat/test_persistence_uat.py
# ============================================================================
import os
import json
import pytest
import subprocess
import sys
from tests.e2e.conftest import MockProjectService, generate_fake_segments
from core.asr.generation_service import SubtitleGenerationService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest

def test_persistence_reopen(temp_project_dir):
    """
    Test Phase 3: Checkpoint Persistence across Application Restart.
    """
    script_content = f'\nimport sys\nimport os\nsys.path.insert(0, r"{os.getcwd()}")\nfrom tests.e2e.conftest import MockProjectService, generate_fake_segments\nfrom core.asr.generation_service import SubtitleGenerationService\nfrom core.asr.subtitle_generation_request import SubtitleGenerationRequest\n\nproject_dir = r"{temp_project_dir}"\nproject_service = MockProjectService(project_dir)\nservice = SubtitleGenerationService(None, project_service)\nservice.current_request = SubtitleGenerationRequest(request_id="req_1", project_id="uat_proj_1", source_fingerprint="video_hash_1", video_path="video.mp4", model_size="base", compute_type="int8", language="en", use_vad=False, min_silence_ms=500, word_timestamps=False, batch_mode="time")\n\n# Generate 100\nservice.create_history_checkpoint(generate_fake_segments(100), is_initial=True)\n# Generate 60\nservice.create_history_checkpoint(generate_fake_segments(60))\n# Generate 30\nservice.create_history_checkpoint(generate_fake_segments(30))\n\nprint("Created 3 checkpoints")\n'
    script_path = os.path.join(temp_project_dir, 'process1.py')
    with open(script_path, 'w', encoding='utf-8') as f:
        f.write(script_content)
    result = subprocess.run([sys.executable, script_path], capture_output=True, text=True)
    assert result.returncode == 0, f'Process 1 failed: {result.stderr}'
    project_service = MockProjectService(temp_project_dir)
    service = SubtitleGenerationService(None, project_service)
    service.current_request = SubtitleGenerationRequest(request_id='req_1', project_id='uat_proj_1', source_fingerprint='video_hash_1', video_path='video.mp4', model_size='base', compute_type='int8', language='en', use_vad=False, min_silence_ms=500, word_timestamps=False, batch_mode='time')
    service.create_history_checkpoint(generate_fake_segments(10))
    service._ensure_history_loaded()
    assert service.initial_state is not None
    assert service.initial_state.generated_count == 100
    assert len(service.checkpoint_history) == 3
    assert service.checkpoint_history[0].generated_count == 60
    assert service.checkpoint_history[1].generated_count == 30
    assert service.checkpoint_history[2].generated_count == 10


# ============================================================================
# Merged from: tests/uat/test_range_generation_uat.py
# ============================================================================
import pytest
from core.asr.range_validation import RangeValidator, ConflictStrategy
from tests.e2e.conftest import generate_fake_segments

def test_range_generation_validation():
    video_duration = 72000000
    existing = generate_fake_segments(50)
    r = RangeValidator.preview_range(0, 10000, video_duration, existing, False)
    assert r.is_valid
    r = RangeValidator.preview_range(10000, 20000, video_duration, existing, False)
    assert r.is_valid
    r = RangeValidator.preview_range(-1000, 10000, video_duration, existing, False)
    assert not r.is_valid
    assert 'NEGATIVE_TIME' in r.status.name
    r = RangeValidator.preview_range(20000, 10000, video_duration, existing, False)
    assert not r.is_valid
    assert 'START_BEYOND_END' in r.status.name
    r = RangeValidator.preview_range(10000, 10000, video_duration, existing, False)
    assert not r.is_valid
    assert 'START_BEYOND_END' in r.status.name
    r = RangeValidator.preview_range(10000, video_duration + 10000, video_duration, existing, False)
    assert not r.is_valid
    assert 'BEYOND_VIDEO_DURATION' in r.status.name
    r = RangeValidator.preview_range(10000, 10000000, video_duration, existing, False)
    assert r.is_valid
    assert 'RANGE_TOO_LONG_WARNING' in r.status.name

def test_range_conflict_and_manual_edits():
    video_duration = 72000000
    existing = generate_fake_segments(10)
    existing[2]['source'] = 'manual'
    r = RangeValidator.preview_range(3000, 6000, video_duration, existing, False)
    assert r.is_valid
    assert r.overlapping_count > 0
    assert r.manual_edits_count == 1
    from core.asr.generation_service import SubtitleGenerationService
    from core.asr.subtitle_generation_request import SubtitleGenerationRequest

    class DummyService(SubtitleGenerationService):

        def __init__(self):
            self._is_cancelled = False
            self.current_checkpoint = True
            self.artifact_service = type('MockArt', (), {'load_data': lambda self, x: {'segments': existing}, 'content_hash': lambda self, x: 'hash', 'save_data': lambda self, p, d: None})()
            self._range_editor_segments = existing
            self._is_range_generation = True
            self._range_conflict_strategy = ConflictStrategy.FILL_GAPS_ONLY

        def _get_history_path(self):
            return None

        def _save_history(self):
            pass

        def _ensure_history_loaded(self):
            pass

        def _assert_live_artifact_hash(self, a):
            pass

        def _load_timing_segment_ranges(self, p):
            return []

        def _ensure_timing_rows(self, a, t):
            pass
    srv = DummyService()


# ============================================================================
# Merged from: tests/uat/test_range_time_input_ui_uat.py
# ============================================================================
import pytest
from PySide6.QtWidgets import QApplication
from ui.subtitle_generation_panel import SubtitleGenerationPanel
from core.asr.generation_service import SubtitleGenerationService
from core.asr.range_time_input import parse_range_value_ms, format_range_value_ms

def test_range_time_input_ui_lifecycle(qapp, gen_service):
    panel = SubtitleGenerationPanel(gen_service)
    panel.video_duration_ms = 600000
    assert panel.cmb_range_unit.currentData() == 'seconds'
    assert panel._range_input_unit == 'seconds'
    panel.txt_start.setText('60,5')
    panel.txt_end.setText('70')
    start_ms = parse_range_value_ms(panel.txt_start.text(), panel._range_input_unit)
    end_ms = parse_range_value_ms(panel.txt_end.text(), panel._range_input_unit)
    assert start_ms == 60500
    assert end_ms == 70000
    min_idx = panel.cmb_range_unit.findData('minutes')
    panel.cmb_range_unit.setCurrentIndex(min_idx)
    assert panel._range_input_unit == 'minutes'
    assert parse_range_value_ms(panel.txt_start.text(), 'minutes') == 60500
    assert parse_range_value_ms(panel.txt_end.text(), 'minutes') == 70000
    panel.txt_start.setText('1,5')
    panel.txt_end.setText('5')
    assert parse_range_value_ms(panel.txt_start.text(), 'minutes') == 90000
    assert parse_range_value_ms(panel.txt_end.text(), 'minutes') == 300000
    sec_idx = panel.cmb_range_unit.findData('seconds')
    panel.cmb_range_unit.setCurrentIndex(sec_idx)
    assert panel._range_input_unit == 'seconds'
    assert panel.txt_start.text() == '90'
    assert panel.txt_end.text() == '300'
    panel.set_range(120000, 240000)
    assert panel.txt_start.text() == '120'
    assert panel.txt_end.text() == '240'
    panel.cmb_range_unit.setCurrentIndex(min_idx)
    panel.set_range(90000, 150000)
    assert panel.txt_start.text() == '1.5'
    assert panel.txt_end.text() == '2.5'
    panel.txt_start.setText('')
    panel.txt_end.setText('5')
    panel._on_preview_range_clicked()
    assert '#ff5252' in panel.txt_start.styleSheet()
    panel.txt_start.setText('1')
    assert panel.txt_start.styleSheet() == ''
    panel.txt_start.setText('abc')
    panel._on_preview_range_clicked()
    assert '#ff5252' in panel.txt_start.styleSheet()
    panel.txt_start.setText('5')
    panel.txt_end.setText('2')
    panel._on_preview_range_clicked()
    assert '#ff5252' in panel.txt_end.styleSheet()
    assert 'lớn hơn' in panel.txt_end.toolTip()


# ============================================================================
# Merged from: tests/uat/test_subtitle_range_view_uat.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QTableWidgetItem
from tests.e2e.conftest import generate_fake_segments
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.SubEditor import SubtitleEditorWidget

def test_subtitle_range_view_full_lifecycle(qapp, temp_project_dir, gen_service):
    """
    Automated UAT verifying the entire Subtitle Time Range View lifecycle:
    1. Validation rules:
       - Blank inputs handling
       - Partial input rejection
       - Non-numeric / negative values rejection
       - end <= start rejection
       - end > video duration rejection
       - Decimal minutes with '.' and ',' support
    2. Non-destructive filtering (all_segments preserved)
    3. Row-to-source mapping & editing filtered rows (seg_30)
    4. Pagination over filtered rows
    5. Timeline selection synchronization (inside & outside filter)
    6. Undo/Redo & Rollback with active filter
    7. Clear filter restoration (both blank + apply, or clear button)
    8. ComboBox list box sizing verification (no text truncation)
    """
    undo_manager = GlobalUndoManager()
    sub_editor = SubtitleEditorWidget()
    sub_editor.undo_manager = undo_manager
    undo_manager.state_changed.connect(sub_editor.render_page)
    segments_100 = generate_fake_segments(100)
    sub_editor.all_segments = segments_100
    gen_service.create_history_checkpoint(segments_100, is_initial=True)
    sub_editor.render_page()
    assert len(sub_editor.all_segments) == 100
    assert sub_editor.table.rowCount() == 100
    sub_editor.range_start_input.setText('1')
    sub_editor.range_end_input.setText('')
    sub_editor.apply_time_filter()
    assert not sub_editor.lbl_range_validation.isHidden()
    assert 'phút kết thúc' in sub_editor.lbl_range_validation.text().lower()
    assert sub_editor._active_time_range_ms is None
    sub_editor.range_start_input.setText('abc')
    sub_editor.range_end_input.setText('5')
    sub_editor.apply_time_filter()
    assert not sub_editor.lbl_range_validation.isHidden()
    assert 'không hợp lệ' in sub_editor.lbl_range_validation.text().lower()
    assert sub_editor._active_time_range_ms is None
    sub_editor.range_start_input.setText('5')
    sub_editor.range_end_input.setText('2')
    sub_editor.apply_time_filter()
    assert not sub_editor.lbl_range_validation.isHidden()
    assert 'lớn hơn' in sub_editor.lbl_range_validation.text().lower()
    assert sub_editor._active_time_range_ms is None
    sub_editor._video_duration_ms = lambda: 180000
    sub_editor.range_start_input.setText('1')
    sub_editor.range_end_input.setText('5')
    sub_editor.apply_time_filter()
    assert not sub_editor.lbl_range_validation.isHidden()
    assert 'vượt thời lượng video' in sub_editor.lbl_range_validation.text().lower()
    assert sub_editor._active_time_range_ms is None
    sub_editor._video_duration_ms = lambda: 0
    sub_editor.range_start_input.setText('1,0')
    sub_editor.range_end_input.setText('2,0')
    sub_editor.apply_time_filter()
    assert sub_editor.lbl_range_validation.isHidden()
    assert sub_editor._active_time_range_ms == (60000, 120000)
    visible_indices = sub_editor._get_visible_source_indices()
    assert len(visible_indices) == 30
    assert visible_indices[0] == 30
    assert visible_indices[-1] == 59
    assert sub_editor.table.rowCount() == 30
    assert '30 / 100' in sub_editor.lbl_range_count.text()
    assert len(sub_editor.all_segments) == 100
    row_0_stt_item = sub_editor.table.item(0, sub_editor.COL_STT)
    assert row_0_stt_item.text() == '31'
    assert row_0_stt_item.data(Qt.UserRole) == 'seg_30'
    row_0_text_item = sub_editor.table.item(0, sub_editor.COL_TEXT)
    row_0_text_item.setText('Edited Text 30')
    sub_editor.on_table_edit(0, sub_editor.COL_TEXT)
    assert sub_editor.all_segments[30]['text'] == 'Edited Text 30'
    assert sub_editor.all_segments[30]['id'] == 'seg_30'
    assert sub_editor.all_segments[0]['text'] == 'Fake subtitle 0'
    sub_editor.group_combo.setCurrentText('10 dòng')
    assert sub_editor.group_size == 10
    assert sub_editor.current_page == 0
    assert sub_editor.table.rowCount() == 10
    assert sub_editor.table.item(0, sub_editor.COL_STT).text() == '31'
    assert sub_editor.table.item(9, sub_editor.COL_STT).text() == '40'
    sub_editor.next_page()
    assert sub_editor.current_page == 1
    assert sub_editor.table.rowCount() == 10
    assert sub_editor.table.item(0, sub_editor.COL_STT).text() == '41'
    assert sub_editor.table.item(9, sub_editor.COL_STT).text() == '50'
    sub_editor.sync_selection(45, 'seg_45')
    assert sub_editor.current_page == 1
    assert sub_editor.table.currentRow() == 5
    sub_editor.sync_selection(30, 'seg_30')
    assert sub_editor.current_page == 0
    assert sub_editor.table.currentRow() == 0
    sub_editor.sync_selection(5, 'seg_5')
    assert sub_editor.current_index == 5
    assert sub_editor.current_editor.text_edit.toPlainText() == 'Fake subtitle 5'
    assert sub_editor.table.currentRow() == -1
    assert sub_editor.all_segments[30]['text'] == 'Edited Text 30'
    undo_manager.undo()
    assert sub_editor.all_segments[30]['text'] == 'Fake subtitle 30'
    undo_manager.redo()
    assert sub_editor.all_segments[30]['text'] == 'Edited Text 30'
    segments_20 = generate_fake_segments(20)
    gen_service.create_history_checkpoint(segments_20)
    cp_20 = gen_service.checkpoint_history[0]
    gen_service.execute_rollback(target_count=None, data_provider=sub_editor.all_segments, undo_manager=undo_manager, checkpoint_id=cp_20.checkpoint_id)
    assert len(sub_editor.all_segments) == 20
    assert len(sub_editor._get_visible_source_indices()) == 0
    assert '0 / 20' in sub_editor.lbl_range_count.text()
    sub_editor.clear_time_filter()
    assert sub_editor._active_time_range_ms is None
    assert sub_editor.range_start_input.text() == ''
    assert sub_editor.range_end_input.text() == ''
    assert len(sub_editor._get_visible_source_indices()) == 20
    sub_editor.range_start_input.setText('0')
    sub_editor.range_end_input.setText('1')
    sub_editor.apply_time_filter()
    assert sub_editor._active_time_range_ms == (0, 60000)
    sub_editor.range_start_input.setText('')
    sub_editor.range_end_input.setText('')
    sub_editor.apply_time_filter()
    assert sub_editor._active_time_range_ms is None
    assert len(sub_editor._get_visible_source_indices()) == 20
    assert sub_editor.group_combo.sizeAdjustPolicy() == QComboBox.SizeAdjustPolicy.AdjustToContents
    assert sub_editor.group_combo.minimumWidth() >= 100


# ============================================================================
# Merged from: tests/uat/test_timing_draft_sync_uat.py
# ============================================================================
import pytest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from core.asr.generation_service import SubtitleGenerationService
from tests.e2e.conftest import MockProjectService, generate_fake_segments
from core.subtitle.global_undo_manager import GlobalUndoManager
import os
import copy

def test_timing_draft_sync_after_rollback(qapp, temp_project_dir):
    """
    Test that explicitly verifies the 'Timing Draft' state, 'Timeline Render State',
    and 'Table/Editor' are perfectly synchronized after a Rollback.
    """
    project_service = MockProjectService(temp_project_dir)
    gui = MainWindow(project_service=project_service)
    gen_service = SubtitleGenerationService(gui.generation_panel, project_service)
    gui.generation_panel.generation_service = gen_service
    segments_100 = generate_fake_segments(100)
    gui.sub_editor.all_segments = copy.deepcopy(segments_100)
    gen_service.create_history_checkpoint(segments_100, is_initial=True)
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    gui.undo_manager.state_changed.emit()
    qapp.processEvents()
    assert len(gui.sub_editor.all_segments) == 100
    assert gui.sub_editor.table.rowCount() == 100
    assert len(gui.timeline_data_provider.get_all_segments()) == 100
    assert len(gui.timeline_widget.container.track.segments) == 100
    original_seg = dict(gui.sub_editor.all_segments[10])
    gui.sub_editor.all_segments[10]['start'] += 1000
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    qapp.processEvents()
    assert gui.sub_editor.all_segments[10]['start'] == original_seg['start'] + 1000
    assert gui.timeline_data_provider.get_all_segments()[10].start_ms == original_seg['start'] + 1000
    assert gui.timeline_widget.container.track.segments[10].start_ms == original_seg['start'] + 1000
    segments_130 = generate_fake_segments(130)
    gui.sub_editor.all_segments = copy.deepcopy(segments_130)
    gen_service.create_history_checkpoint(segments_130, is_initial=False)
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    gui.undo_manager.state_changed.emit()
    qapp.processEvents()
    assert len(gui.timeline_data_provider.get_all_segments()) == 130
    cp_initial = gen_service.initial_state
    gen_service.execute_rollback(0, gui.sub_editor.all_segments, gui.undo_manager, checkpoint_id=cp_initial.checkpoint_id)
    gui.sub_editor.render_page()
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    gui.undo_manager.state_changed.emit()
    qapp.processEvents()
    snapshot_data = cp_initial.segments_snapshot
    assert len(gui.sub_editor.all_segments) == 100
    assert gui.sub_editor.all_segments[10]['start'] == original_seg['start']
    assert snapshot_data[10]['start'] == original_seg['start']
    assert gui.sub_editor.table.rowCount() == 100
    timeline_draft_data = gui.timeline_data_provider.get_all_segments()
    assert len(timeline_draft_data) == 100
    assert timeline_draft_data[10].start_ms == original_seg['start']
    timeline_render_data = gui.timeline_widget.container.track.segments
    assert len(timeline_render_data) == 100
    assert timeline_render_data[10].start_ms == original_seg['start']
    gui.sub_editor.current_index = 10
    gui.sub_editor._load_current_editor()
    from ui.SubEditor import ms_to_time_str
    expected_start_str = ms_to_time_str(original_seg['start'])
    assert gui.sub_editor.inp_start.text() == expected_start_str
    print('ALL 5 LAYERS ARE SYNCED AFTER ROLLBACK!')
    gui.undo_manager.undo()
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    gui.undo_manager.state_changed.emit()
    qapp.processEvents()
    assert len(gui.sub_editor.all_segments) == 130
    assert len(gui.timeline_data_provider.get_all_segments()) == 130
    assert len(gui.timeline_widget.container.track.segments) == 130
    gui.undo_manager.redo()
    gui.timeline_data_provider.load_runtime_data(gui.sub_editor.all_segments, 3600000)
    gui.timeline_widget.load_project_data(3600000, gui.timeline_data_provider.get_all_segments(), None)
    gui.undo_manager.state_changed.emit()
    qapp.processEvents()
    assert len(gui.sub_editor.all_segments) == 100
    assert len(gui.timeline_data_provider.get_all_segments()) == 100
    assert len(gui.timeline_widget.container.track.segments) == 100
    print('Undo/Redo correctly propagates to Timing Draft and Timeline Render State.')


# ============================================================================
# Merged from: tests/uat/test_undo_redo_uat.py
# ============================================================================
import pytest
from tests.e2e.conftest import generate_fake_segments
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.SubEditor import SubtitleEditorWidget

def test_undo_redo(qapp, temp_project_dir, gen_service):
    """
    Test Phase 2: Undo and Redo operations strictly restoring the correct snapshots.
    """
    undo_manager = GlobalUndoManager()
    sub_editor = SubtitleEditorWidget()
    sub_editor.undo_manager = undo_manager
    undo_manager.state_changed.connect(sub_editor.render_page)
    segments_100 = generate_fake_segments(100)
    sub_editor.all_segments = segments_100
    gen_service.create_history_checkpoint(segments_100, is_initial=True)
    segments_30 = generate_fake_segments(30)
    gen_service.create_history_checkpoint(segments_30)
    cp_30 = gen_service.checkpoint_history[0]
    gen_service.execute_rollback(target_count=None, data_provider=sub_editor.all_segments, undo_manager=undo_manager, checkpoint_id=cp_30.checkpoint_id)
    assert len(sub_editor.all_segments) == 30
    assert sub_editor.all_segments[0]['id'] == 'seg_0'
    undo_manager.undo()
    assert len(sub_editor.all_segments) == 100
    assert sub_editor.all_segments[99]['id'] == 'seg_99'
    assert sub_editor.all_segments[99]['text'] == 'Fake subtitle 99'
    undo_manager.redo()
    assert len(sub_editor.all_segments) == 30
    assert sub_editor.all_segments[-1]['id'] == 'seg_29'
    assert sub_editor.all_segments[-1]['text'] == 'Fake subtitle 29'
