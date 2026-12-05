# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_bulk_delete_command.py
# ============================================================================
from core.subtitle.delete_command import DeleteCommand
from core.subtitle.global_undo_manager import GlobalUndoManager

def _make_segments(count: int) -> list[dict]:
    return [{'id': f'seg-{i + 1}', 'stt': str(i + 1), 'start': f'00:00:{i * 2:02d},000', 'end': f'00:00:{i * 2 + 1:02d},500', 'start_ms': i * 2000, 'end_ms': i * 2000 + 1500, 'text': f'Line {i + 1}', 'style_preset': 'loud' if i % 2 else 'normal', 'translation': f'Dịch {i + 1}', 'words': [{'word': f'Line{i + 1}', 'start_ms': i * 2000, 'end_ms': i * 2000 + 1500}]} for i in range(count)]

def test_delete_command_single_int_backward_compatible():
    segs = _make_segments(4)
    mgr = GlobalUndoManager()
    cmd = DeleteCommand(1, segs)
    assert cmd.segment_index == 1
    assert cmd.indices == [1]
    assert cmd.text() == 'Xóa Subtitle'
    mgr.push(cmd)
    assert cmd.deleted_segment['id'] == 'seg-2'
    assert [s['id'] for s in segs] == ['seg-1', 'seg-3', 'seg-4']
    assert [s['stt'] for s in segs] == ['1', '2', '3']
    mgr.undo()
    assert [s['id'] for s in segs] == ['seg-1', 'seg-2', 'seg-3', 'seg-4']
    assert [s['stt'] for s in segs] == ['1', '2', '3', '4']
    mgr.redo()
    assert [s['id'] for s in segs] == ['seg-1', 'seg-3', 'seg-4']

def test_delete_command_bulk_non_contiguous_and_contiguous_atomic_undo_redo():
    segs = _make_segments(7)
    snapshot = [dict(s) for s in segs]
    mgr = GlobalUndoManager()
    cmd = DeleteCommand([5, 0, 3], segs)
    assert cmd.indices == [0, 3, 5]
    assert cmd.text() == 'Xóa 3 Subtitle'
    assert cmd.deleted_segment is None
    mgr.push(cmd)
    assert [s['id'] for s in segs] == ['seg-2', 'seg-3', 'seg-5', 'seg-7']
    assert [s['stt'] for s in segs] == ['1', '2', '3', '4']
    mgr.undo()
    assert [s['id'] for s in segs] == [s['id'] for s in snapshot]
    assert [s['stt'] for s in segs] == [str(i + 1) for i in range(7)]
    for orig, restored in zip(snapshot, segs):
        assert restored['text'] == orig['text']
        assert restored['translation'] == orig['translation']
        assert restored['style_preset'] == orig['style_preset']
        assert restored['words'] == orig['words']
    mgr.redo()
    assert [s['id'] for s in segs] == ['seg-2', 'seg-3', 'seg-5', 'seg-7']
    assert [s['stt'] for s in segs] == ['1', '2', '3', '4']

def test_delete_command_all_segments_and_full_restore():
    segs = _make_segments(3)
    mgr = GlobalUndoManager()
    mgr.push(DeleteCommand([0, 1, 2], segs))
    assert segs == []
    mgr.undo()
    assert [s['id'] for s in segs] == ['seg-1', 'seg-2', 'seg-3']
    assert [s['stt'] for s in segs] == ['1', '2', '3']

def test_delete_command_deduplicates_and_ignores_out_of_bounds_indices():
    segs = _make_segments(4)
    mgr = GlobalUndoManager()
    cmd = DeleteCommand([-1, 2, 2, 999, 0], segs)
    assert cmd.indices == [0, 2]
    assert cmd.text() == 'Xóa 2 Subtitle'
    mgr.push(cmd)
    assert [s['id'] for s in segs] == ['seg-2', 'seg-4']
    assert [s['stt'] for s in segs] == ['1', '2']
    mgr.undo()
    assert [s['id'] for s in segs] == ['seg-1', 'seg-2', 'seg-3', 'seg-4']


# ============================================================================
# Merged from: tests/core/test_draggable_subtitle_placement.py
# ============================================================================
import os
import tempfile
import unittest
from pathlib import Path

class TestDraggableSubtitlePlacementContracts(unittest.TestCase):

    def _placement_api(self):
        import core
        api = getattr(core, 'subtitle_placement', None)
        self.assertIsNotNone(api, 'normalized placement contract is missing')
        return api

    def _overlay(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from ui.player.subtitle_overlay import SubtitleOverlay
        from ui.widgets.animation_types import SubtitleRenderInput
        app = QApplication.instance() or QApplication([])
        overlay = SubtitleOverlay()
        overlay.resize(640, 360)
        overlay.update_subtitle(SubtitleRenderInput(segment_id=1, start_ms=0, end_ms=1000, text='line one\nline two'), 0)
        return (app, overlay)

    def test_normalized_anchor_maps_to_video_pixels(self):
        api = self._placement_api()
        self.assertEqual(api.normalized_to_pixel_anchor(1920, 1080, 0.25, 0.75), (480, 810))

    def test_multiline_rendered_bounds_are_clamped_inside_video(self):
        app, overlay = self._overlay()
        self.assertTrue(hasattr(overlay, 'set_placement_state'), 'overlay placement API is missing')
        self.assertTrue(hasattr(overlay, 'calculate_layout'), 'shared overlay layout API is missing')
        overlay.set_placement_state('custom', 0.99, 0.99)
        layout = overlay.calculate_layout()
        self.assertTrue(overlay.is_inside_video(layout.rendered_bounds))
        app.processEvents()

    def test_resize_preserves_normalized_anchor(self):
        api = self._placement_api()
        self.assertEqual(api.normalized_to_pixel_anchor(1920, 1080, 0.25, 0.75), (480, 810))
        self.assertEqual(api.normalized_to_pixel_anchor(1280, 720, 0.25, 0.75), (320, 540))

    def test_hit_test_uses_rendered_subtitle_bounds(self):
        app, overlay = self._overlay()
        self.assertTrue(hasattr(overlay, 'calculate_layout'), 'shared overlay layout API is missing')
        self.assertTrue(hasattr(overlay, 'hit_test'), 'overlay hit-test API is missing')
        layout = overlay.calculate_layout()
        self.assertTrue(overlay.hit_test(layout.rendered_bounds.center()))
        self.assertFalse(overlay.hit_test((0, 0)))
        app.processEvents()

    def test_drag_completion_changes_preset_to_custom(self):
        api = self._placement_api()
        placement = api.SubtitlePlacementState(mode='bottom')
        updated = api.complete_drag(placement, 0.25, 0.75)
        self.assertEqual((updated.mode, updated.x, updated.y), ('custom', 0.25, 0.75))

    def test_switching_away_from_custom_retains_custom_coordinates(self):
        api = self._placement_api()
        placement = api.SubtitlePlacementState(mode='custom', x=0.25, y=0.75)
        placement = api.set_mode(placement, 'bottom')
        placement = api.set_mode(placement, 'custom')
        self.assertEqual((placement.x, placement.y), (0.25, 0.75))

    def test_inspector_programmatic_sync_does_not_emit_user_edit(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from ui.subtitle_inspector_panel import SubtitleInspectorPanel
        app = QApplication.instance() or QApplication([])
        panel = SubtitleInspectorPanel()
        emitted = []
        panel.style_changed.connect(emitted.append)
        self.assertTrue(hasattr(panel, 'set_placement_state'), 'guarded inspector sync API is missing')
        panel.set_placement_state('custom', 0.25, 0.75, emit=False)
        self.assertEqual(emitted, [])
        self.assertEqual(panel.get_current_style()['position'], 'custom')
        del app

    def test_project_persistence_round_trip(self):
        from core.project.project_service import ProjectService
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / 'video.mp4'
            video_path.write_bytes(b'test video')
            project_dir = Path(temp_dir) / 'project.ai-subtitle'
            service = ProjectService()
            project = service.create_project(str(project_dir), 'Test', str(video_path))
            self.assertTrue(hasattr(project.state, 'subtitle_placement'), 'project placement state is missing')
            project.state.subtitle_placement.mode = 'custom'
            project.state.subtitle_placement.x = 0.25
            project.state.subtitle_placement.y = 0.75
            service.save_project()
            reopened = service.open_project(str(project_dir))
            placement = reopened.state.subtitle_placement
            self.assertEqual((placement.mode, placement.x, placement.y), ('custom', 0.25, 0.75))

    def test_legacy_project_defaults_to_bottom(self):
        from core.project.project_state import ProjectState
        self.assertTrue(hasattr(ProjectState(), 'subtitle_placement'), 'legacy placement default is missing')
        placement = ProjectState().subtitle_placement
        self.assertEqual((placement.mode, placement.x, placement.y), ('bottom', 0.5, 0.85))

    def test_drag_moves_commit_dirty_state_only_on_release(self):
        api = self._placement_api()
        commits = []
        session = api.PlacementEditSession(on_commit=commits.append)
        session.move(0.2, 0.7)
        session.move(0.25, 0.75)
        self.assertEqual(commits, [])
        session.release()
        self.assertEqual(len(commits), 1)
        self.assertEqual((commits[0].x, commits[0].y), (0.25, 0.75))


# ============================================================================
# Merged from: tests/core/test_quality_inspector_panel.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from ui.quality_inspector_panel import QualityInspectorPanel
    from ui.theme import Theme
except (ImportError, ModuleNotFoundError):
    QApplication = None
    QTest = None
    QualityInspectorPanel = None

def lifecycle_fixture():
    return [{'id': 'one', 'start': 1000, 'end': 3000, 'text': 'normal'}, {'id': 'two', 'start': 4000, 'end': 4900, 'text': 'x' * 43}, {'id': 'three', 'start': 6000, 'end': 6600, 'text': 'short'}, {'id': 'four', 'start': 8000, 'end': 16000, 'text': 'long'}, {'id': 'five', 'start': 17000, 'end': 20000, 'text': 'x' * 43}, {'id': 'six', 'start': 21000, 'end': 24000, 'text': 'a\nb\nc'}, {'id': 'seven', 'start': 25000, 'end': 27000, 'text': 'overlap'}, {'id': 'eight', 'start': 26800, 'end': 29000, 'text': 'overlap'}, {'id': 'nine', 'start': 30000, 'end': 32000, 'text': 'gap'}, {'id': 'ten', 'start': 32050, 'end': 34000, 'text': 'gap'}]

@unittest.skipIf(QApplication is None or QTest is None, 'PySide6 is unavailable in bundled runtime')
class TestQualityInspectorPanel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_refresh_shows_summary_and_all_issues(self):
        panel = QualityInspectorPanel()
        panel.set_segments([{'id': 'one', 'start': 0, 'end': 400, 'text': 'x' * 20}, {'id': 'two', 'start': 350, 'end': 1000, 'text': 'ok'}])
        panel.refresh()
        self.assertEqual(panel.issue_list.count(), 4)
        self.assertIn('Error', panel.summary_label.text())
        self.assertIn('Warning', panel.summary_label.text())

    def test_severity_filter_and_jump_use_issue_index(self):
        panel = QualityInspectorPanel()
        jumped = []
        panel.jump_requested.connect(jumped.append)
        panel.set_segments([{'id': 'one', 'start': 0, 'end': 400, 'text': 'x' * 20}, {'id': 'two', 'start': 350, 'end': 1000, 'text': 'ok'}])
        panel.refresh()
        panel.filter_combo.setCurrentText('Errors')
        self.assertEqual(panel.issue_list.count(), 1)
        panel.issue_list.setCurrentRow(0)
        panel.jump_button.click()
        self.assertEqual(jumped, [0])

    def test_refresh_replaces_snapshot_results(self):
        panel = QualityInspectorPanel()
        segments = [{'id': 'one', 'start': 0, 'end': 2000, 'text': 'ok'}]
        panel.set_segments(segments)
        panel.refresh()
        self.assertEqual(panel.issue_list.count(), 0)
        segments[0]['text'] = 'x' * 43
        panel.set_segments(segments)
        panel.refresh()
        self.assertEqual(panel.issue_list.count(), 2)

    def test_issue_list_has_explicit_dark_readable_quality_theme(self):
        panel = QualityInspectorPanel()
        panel.set_segments([{'id': 'error', 'start': 0, 'end': 1000, 'text': 'x' * 21}, {'id': 'warning', 'start': 900, 'end': 2000, 'text': 'ok'}])
        panel.refresh()
        style = panel.issue_list.styleSheet()
        self.assertIn(f'background-color: {Theme.SURFACE}', style)
        self.assertIn(f'background-color: {Theme.SURFACE_SOFT}', style)
        self.assertIn(f'color: {Theme.TEXT_PRIMARY}', style)
        self.assertIn('QListWidget::item:selected', style)
        item_colors = {panel.issue_list.item(index).foreground().color().name().lower() for index in range(panel.issue_list.count())}
        self.assertIn(Theme.DANGER.lower(), item_colors)
        self.assertIn(Theme.WARNING.lower(), item_colors)

    def test_replacing_snapshot_clears_previous_results_and_disables_jump(self):
        panel = QualityInspectorPanel()
        panel.set_segments([{'id': 'old', 'start': 0, 'end': 400, 'text': 'x' * 20}])
        panel.refresh()
        self.assertGreater(panel.issue_list.count(), 0)
        panel.set_segments([])
        panel.refresh()
        self.assertEqual(panel.issue_list.count(), 0)
        self.assertEqual(panel.summary_label.text(), '0 Errors · 0 Warnings · 0 Info')
        self.assertFalse(panel.jump_button.isEnabled())
        self.assertIn('No active subtitles to inspect', panel.empty_state_label.text())

    def test_source_switch_replaces_old_issue_set(self):
        panel = QualityInspectorPanel()
        panel.set_segments([{'id': 'old', 'start': 0, 'end': 3000, 'text': 'x' * 43}])
        panel.refresh()
        self.assertIn('line_too_long', panel.issue_list.item(0).text())
        panel.set_segments([{'id': 'new', 'start': 0, 'end': 1000, 'text': 'x' * 21}])
        self.assertEqual(panel.issue_list.count(), 0)
        panel.refresh()
        self.assertEqual(panel.issue_list.count(), 1)
        self.assertIn('reading_speed', panel.issue_list.item(0).text())
        self.assertNotIn('line_too_long', panel.issue_list.item(0).text())

    def test_edit_marks_analysis_stale_without_false_clean_state(self):
        panel = QualityInspectorPanel()
        segments = lifecycle_fixture()
        panel.set_segments(segments)
        panel.refresh()
        self.assertIn('duration_too_short', [issue.rule_id for issue in panel._issues])
        edited = [dict(segment) for segment in segments]
        edited[2]['end'] = 6900
        mark_stale = getattr(panel, 'mark_segments_stale', None)
        self.assertTrue(callable(mark_stale))
        mark_stale(edited)
        self.assertEqual(getattr(panel, 'analysis_state', None), 'STALE')
        self.assertEqual(panel.issue_list.count(), 0)
        self.assertNotIn('No quality issues found', panel.empty_state_label.text())
        self.assertIn('Refresh to reanalyze', panel.empty_state_label.text())
        self.assertFalse(panel.jump_button.isEnabled())

    def test_refresh_after_edit_keeps_unrelated_issues(self):
        panel = QualityInspectorPanel()
        segments = lifecycle_fixture()
        panel.set_segments(segments)
        panel.refresh()
        edited = [dict(segment) for segment in segments]
        edited[2]['end'] = 6900
        panel.mark_segments_stale(edited)
        panel.refresh()
        issue_keys = {(issue.subtitle_index, issue.rule_id) for issue in panel._issues}
        self.assertNotIn((2, 'duration_too_short'), issue_keys)
        for expected in [(1, 'reading_speed'), (1, 'line_too_long'), (3, 'duration_too_long'), (4, 'line_too_long'), (5, 'too_many_lines'), (6, 'subtitle_overlap'), (8, 'gap_too_small')]:
            self.assertIn(expected, issue_keys)
        self.assertEqual(getattr(panel, 'analysis_state', None), 'CURRENT')

    def test_edit_violation_returns_after_refresh(self):
        panel = QualityInspectorPanel()
        segments = lifecycle_fixture()
        panel.set_segments(segments)
        panel.refresh()
        edited = [dict(segment) for segment in segments]
        edited[2]['end'] = 6900
        panel.mark_segments_stale(edited)
        panel.refresh()
        self.assertNotIn((2, 'duration_too_short'), {(issue.subtitle_index, issue.rule_id) for issue in panel._issues})
        edited[2]['end'] = 6500
        panel.mark_segments_stale(edited)
        self.assertEqual(panel.analysis_state, 'STALE')
        panel.refresh()
        self.assertIn((2, 'duration_too_short'), {(issue.subtitle_index, issue.rule_id) for issue in panel._issues})

    def test_edit_auto_reanalyzes_after_debounce(self):
        panel = QualityInspectorPanel()
        segments = lifecycle_fixture()
        panel.set_segments(segments)
        panel.refresh()
        edited = [dict(segment) for segment in segments]
        edited[2]['end'] = 6900
        panel.mark_segments_stale(edited)
        self.assertEqual(panel.analysis_state, 'STALE')
        QTest.qWait(350)
        self.assertEqual(panel.analysis_state, 'CURRENT')
        issue_keys = {(issue.subtitle_index, issue.rule_id) for issue in panel._issues}
        self.assertNotIn((2, 'duration_too_short'), issue_keys)
        self.assertIn((1, 'reading_speed'), issue_keys)

    def test_quality_inspector_liquid_overlay_stretches_to_full_width(self):
        from ui.liquid_physics import apply_liquid_overlay
        panel = QualityInspectorPanel()
        panel.resize(400, 500)
        panel.set_segments([{'id': 'w1', 'start': 0, 'end': 1000, 'text': 'x' * 46}, {'id': 'w2', 'start': 2000, 'end': 2200, 'text': 'quick'}])
        panel.refresh()
        overlay = apply_liquid_overlay(panel.issue_list)
        self.assertIsNotNone(overlay)
        panel.issue_list.resize(360, 400)
        panel.issue_list.viewport().resize(356, 396)
        overlay._sync_geometry()
        self.assertGreater(overlay._blob_w, 200.0)
        panel.issue_list.setCurrentRow(0)
        overlay._sync_active_target()
        self.assertGreater(overlay._blob_w, 200.0)
        self.assertEqual(overlay._blob_x, 4.0)

    def test_fix_small_gaps_button_and_video_duration_out_of_range(self):
        panel = QualityInspectorPanel()
        triggered = []
        panel.fix_small_gaps_requested.connect(lambda: triggered.append(True))
        panel.set_video_duration(2500)
        panel.set_segments([
            {'id': '1', 'start': 0, 'end': 1000, 'text': 'Câu 1'},
            {'id': '2', 'start': 1050, 'end': 3000, 'text': 'Câu 2'},
        ])
        panel.refresh()
        self.assertTrue(panel.fix_small_gaps_button.isEnabled())
        self.assertEqual(panel.fix_small_gaps_button.text(), 'Auto-fix Gap nhỏ (1)')
        self.assertIn('out_of_video_range', [i.rule_id for i in panel._issues])
        panel.fix_small_gaps_button.click()
        self.assertEqual(triggered, [True])


# ============================================================================
# Merged from: tests/core/test_subtitle_edit_commands.py
# ============================================================================
import unittest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from core.subtitle.edit_text_command import EditTextCommand
from core.subtitle.edit_timing_command import EditTimingCommand
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.SubEditor import SubtitleEditorWidget
app = QApplication.instance() or QApplication([])

class TestSubtitleCommands(unittest.TestCase):

    def setUp(self):
        self.data_provider = [{'start': 1000, 'end': 3000, 'text': 'Câu gốc 1'}, {'start': 4000, 'end': 6000, 'text': 'Câu gốc 2'}]
        self.undo_manager = GlobalUndoManager()

    def test_01_edit_text_command_undo_redo(self):
        cmd = EditTextCommand(0, self.data_provider[0]['text'], 'Câu đã sửa', self.data_provider)
        self.undo_manager.push(cmd)
        self.assertEqual(self.data_provider[0]['text'], 'Câu đã sửa')
        self.assertTrue(self.undo_manager.is_dirty)
        self.undo_manager.undo()
        self.assertEqual(self.data_provider[0]['text'], 'Câu gốc 1')
        self.undo_manager.redo()
        self.assertEqual(self.data_provider[0]['text'], 'Câu đã sửa')

    def test_02_edit_text_command_merge_typing(self):
        self.undo_manager.push(EditTextCommand(0, 'Câu gốc 1', 'Câu A', self.data_provider))
        self.undo_manager.push(EditTextCommand(0, 'Câu A', 'Câu AB', self.data_provider))
        self.undo_manager.push(EditTextCommand(0, 'Câu AB', 'Câu ABC', self.data_provider))
        self.assertEqual(self.data_provider[0]['text'], 'Câu ABC')
        self.assertEqual(self.undo_manager.undo_stack.count(), 1)
        self.undo_manager.undo()
        self.assertEqual(self.data_provider[0]['text'], 'Câu gốc 1')

    def test_03_edit_text_command_does_not_merge_across_segments(self):
        self.undo_manager.push(EditTextCommand(0, 'Câu gốc 1', 'Sửa 1', self.data_provider))
        self.undo_manager.push(EditTextCommand(1, 'Câu gốc 2', 'Sửa 2', self.data_provider))
        self.assertEqual(self.undo_manager.undo_stack.count(), 2)

    def test_04_edit_timing_command_undo_redo(self):
        cmd = EditTimingCommand(1, 4000, 6000, 4500, 7000, self.data_provider)
        self.undo_manager.push(cmd)
        self.assertEqual(self.data_provider[1]['start'], 4500)
        self.assertEqual(self.data_provider[1]['end'], 7000)
        self.undo_manager.undo()
        self.assertEqual(self.data_provider[1]['start'], 4000)
        self.assertEqual(self.data_provider[1]['end'], 6000)
        self.undo_manager.redo()
        self.assertEqual(self.data_provider[1]['start'], 4500)
        self.assertEqual(self.data_provider[1]['end'], 7000)

class TestEditorCommandIntegration(unittest.TestCase):

    def setUp(self):
        self.editor = SubtitleEditorWidget()
        self.undo_manager = GlobalUndoManager()
        self.editor.undo_manager = self.undo_manager
        self.undo_manager.state_changed.connect(self.editor.render_page)
        self.editor.all_segments = [{'start': 1000, 'end': 3000, 'text': 'Hello World'}, {'start': 4000, 'end': 5000, 'text': 'Second Line'}]
        self.editor.render_page()
        self.editor.show()

    def test_05_editor_text_change_pushes_command(self):
        self.editor.select_segment(0)
        self.editor.txt_content.setPlainText('Hello Universe')
        self.editor._apply_current_editor()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Hello Universe')
        self.assertEqual(self.editor.table.item(0, self.editor.COL_TRANSLATION).text(), 'Hello Universe')
        self.undo_manager.undo()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Hello World')
        self.assertEqual(self.editor.table.item(0, self.editor.COL_TRANSLATION).text(), 'Hello World')

    def test_06_editor_timing_change_pushes_command(self):
        self.editor.select_segment(0)
        self.editor.inp_end.setText('00:00:04,000')
        self.editor._apply_current_editor()
        self.assertEqual(self.editor.all_segments[0]['end'], 4000)
        self.assertEqual(self.editor.lbl_duration.text(), '3.000 s')
        self.undo_manager.undo()
        self.assertEqual(self.editor.all_segments[0]['end'], 3000)
        self.assertEqual(self.editor.lbl_duration.text(), '2.000 s')

    def test_07_invalid_timing_does_not_push_command(self):
        self.editor.select_segment(0)
        initial_stack_count = self.undo_manager.undo_stack.count()
        self.editor.inp_start.setText('00:00:05,000')
        self.editor._apply_current_editor()
        self.assertEqual(self.undo_manager.undo_stack.count(), initial_stack_count)
        self.assertEqual(self.editor.all_segments[0]['start'], 1000)

    def tearDown(self):
        self.editor.close()


# ============================================================================
# Merged from: tests/core/test_subtitle_editing_foundation.py
# ============================================================================
import unittest
from core.subtitle.base_command import SubtitleCommand
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SelectionSource, SubtitleSelectionController

class CountingCommand(SubtitleCommand):

    def __init__(self):
        super().__init__('Count')
        self.value = 0

    def redo(self):
        self.value += 1

    def undo(self):
        self.value -= 1

class TestSubtitleEditingFoundation(unittest.TestCase):

    def test_selection_emits_none_when_cleared_and_skips_duplicate_state(self):
        controller = SubtitleSelectionController()
        changes = []
        controller.selection_changed.connect(lambda *args: changes.append(args))
        controller.select(2, 'segment-2', SelectionSource.EDITOR)
        controller.select(2, 'segment-2', SelectionSource.TIMELINE)
        controller.clear_selection(SelectionSource.PLAYBACK)
        self.assertEqual(changes, [(2, 'segment-2', SelectionSource.EDITOR), (-1, None, SelectionSource.PLAYBACK)])
        self.assertEqual(controller.selected_index, -1)
        self.assertIsNone(controller.selected_segment_id)

    def test_global_undo_manager_runs_commands_and_tracks_dirty_state(self):
        manager = GlobalUndoManager()
        command = CountingCommand()
        state_changes = []
        manager.state_changed.connect(lambda: state_changes.append(None))
        manager.push(command)
        self.assertEqual(command.value, 1)
        self.assertTrue(manager.is_dirty)
        manager.mark_saved()
        self.assertFalse(manager.is_dirty)
        manager.undo()
        self.assertEqual(command.value, 0)
        self.assertTrue(manager.is_dirty)
        manager.redo()
        self.assertEqual(command.value, 1)
        self.assertEqual(len(state_changes), 3)


# ============================================================================
# Merged from: tests/core/test_subtitle_inspector_panel.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    from ui.subtitle_inspector_panel import SubtitleInspectorPanel
except (ImportError, ModuleNotFoundError):
    QApplication = None
    SubtitleInspectorPanel = None

@unittest.skipIf(QApplication is None, 'PySide6 is unavailable in bundled runtime')
class TestSubtitleInspectorPanel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_panel_emits_complete_default_style(self):
        panel = SubtitleInspectorPanel()
        received = []
        panel.style_changed.connect(received.append)
        panel.emit_current_style()
        self.assertEqual(received[-1]['font_size'], 40)
        self.assertEqual(received[-1]['font_color'], '#ffffff')
        self.assertEqual(received[-1]['outline_width'], 2)
        self.assertEqual(received[-1]['position'], 'bottom')

    def test_preview_toggle_emits_boolean(self):
        panel = SubtitleInspectorPanel()
        received = []
        panel.preview_toggled.connect(received.append)
        panel.chk_preview.setChecked(False)
        self.assertEqual(received[-1], False)


# ============================================================================
# Merged from: tests/core/test_subtitle_placement_sync.py
# ============================================================================
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestSubtitlePlacementSyncContracts(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_r1_inspector_user_edit_commits_project_state(self):
        from core.project.project_state import ProjectState
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        project = SimpleNamespace(state=ProjectState())
        service = ProjectService()
        window = MainWindow(project_service=service, media_import_service=MagicMock())
        service.current_project = project
        service.mark_dirty = MagicMock()
        panel = window.inspector_panel
        panel.cmb_position.setCurrentText('Custom')
        panel.spin_x.setValue(15.3)
        panel.spin_x.editingFinished.emit()
        panel.spin_y.setValue(76.2)
        panel.spin_y.editingFinished.emit()
        placement = project.state.subtitle_placement
        self.assertEqual(placement.mode, 'custom')
        self.assertAlmostEqual(placement.x, 0.153)
        self.assertAlmostEqual(placement.y, 0.762)
        window.close()

    def test_r2a_drag_commit_handler_updates_project_state_before_worker_handoff(self):
        from core.project.project_state import ProjectState
        from core.project.project_service import ProjectService
        from core.subtitle_placement import SubtitlePlacementState
        from ui.Gui import MainWindow
        from core.media.TaskQueue import HardsubWorker
        project_state = ProjectState()
        project = SimpleNamespace(state=project_state)
        service = ProjectService()
        window = MainWindow(project_service=service, media_import_service=MagicMock())
        service.current_project = project
        service.mark_dirty = MagicMock()
        handler = getattr(window, '_on_subtitle_placement_committed', None)
        self.assertTrue(callable(handler), 'production drag commit handler is missing')
        from PySide6.QtCore import QObject, Signal

        class DragCommitSource(QObject):
            committed = Signal(object)
        source = DragCommitSource()
        source.committed.connect(handler)
        final_placement = SubtitlePlacementState(mode='custom', x=0.153, y=0.762)
        source.committed.emit(final_placement)
        self.assertEqual(project_state.subtitle_placement, final_placement)
        worker = HardsubWorker('video.mp4', 'source.srt', 'output', 42, 'white', 'Arial', project_state=project_state)
        self.assertEqual(worker.project_state.subtitle_placement, final_placement)
        window.close()

    def test_r2b_production_overlay_signal_is_wired_to_main_window_handler(self):
        from core.project.project_state import ProjectState
        from core.project.project_service import ProjectService
        from core.subtitle_placement import SubtitlePlacementState
        from ui.Gui import MainWindow
        service = ProjectService()
        window = MainWindow(project_service=service, media_import_service=MagicMock())
        project = SimpleNamespace(state=ProjectState())
        service.current_project = project
        service.mark_dirty = MagicMock()
        final_placement = SubtitlePlacementState(mode='custom', x=0.153, y=0.762)
        window.video_player.subtitle_placement_committed.emit(final_placement)
        self.assertEqual(project.state.subtitle_placement, final_placement)
        window.close()

    def test_r2c_production_overlay_drag_reaches_project_state(self):
        from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
        from PySide6.QtGui import QMouseEvent
        from core.project.project_state import ProjectState
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        from ui.widgets.animation_types import SubtitleRenderInput
        service = ProjectService()
        window = MainWindow(project_service=service, media_import_service=MagicMock())
        project = SimpleNamespace(state=ProjectState())
        service.current_project = project
        service.mark_dirty = MagicMock()
        player = window.video_player
        overlay = player.subtitle_overlay
        overlay.resize(640, 360)
        overlay.update_subtitle(SubtitleRenderInput(segment_id=1, start_ms=0, end_ms=1000, text='line one\nline two'), 500)
        player.view.resize(640, 360)
        player.view.scene().setSceneRect(0, 0, 640, 360)
        player.overlay_proxy.setGeometry(QRectF(0, 0, 640, 360))
        player.set_position_edit_mode(True)
        layout = overlay.calculate_layout()
        self.assertIsNotNone(layout)
        overlay_origin = player.overlay_proxy.geometry().topLeft()
        press_local = layout.rendered_bounds.center()
        press_scene = overlay_origin + press_local
        press_view = player.view.mapFromScene(press_scene)
        target_anchor = QPointF(640 * 0.25, 360 * 0.75)
        drag_offset = layout.base_anchor - press_local
        release_scene = overlay_origin + target_anchor - drag_offset
        release_view = player.view.mapFromScene(release_scene)
        viewport = player.view.viewport()
        press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(press_view), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(release_view), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(release_view), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        player.eventFilter(viewport, press)
        player.eventFilter(viewport, move)
        player.eventFilter(viewport, release)
        placement = project.state.subtitle_placement
        self.assertEqual(placement.mode, 'custom')
        self.assertAlmostEqual(placement.x, 0.25, delta=0.02)
        self.assertAlmostEqual(placement.y, 0.75, delta=0.02)
        window.close()

    def test_r3_project_restore_syncs_overlay_and_inspector_without_dirty(self):
        from PySide6.QtWidgets import QApplication
        from core.project.project_service import ProjectService
        from core.subtitle_placement import SubtitlePlacementState
        from core.runtime.single_instance_guard import IpcAction, IpcRequest
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media_fixture = Path(__file__).parents[1] / 'resources' / 'tutorials' / 'assets' / 'getting_started_generation.gif'
            self.assertTrue(media_fixture.is_file(), 'valid media fixture is missing')
            project_dir = root / 'restore.ai-subtitle'
            service = ProjectService()
            project = service.create_project(str(project_dir), 'Restore', str(media_fixture))
            project.state.subtitle_placement = SubtitlePlacementState(mode='custom', x=0.153, y=0.762)
            service.save_project()
            service.current_project = None
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            before_revision = window.revision_tracker.edit_revision
            before_dirty = window.revision_tracker.is_dirty
            window.video_player.subtitle_overlay.set_placement_state('bottom', 0.5, 0.85)
            window.inspector_panel.set_placement_state('bottom', 0.5, 0.85, emit=False)
            window.workspace_service.restore_workspace = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window.handle_ipc_request(IpcRequest(IpcAction.OPEN_PROJECT, str(project_dir)))
            QApplication.processEvents()
            overlay_placement = window.video_player.subtitle_overlay.placement_state
            inspector_style = window.inspector_panel.get_current_style()
            self.assertEqual((overlay_placement.mode, overlay_placement.x, overlay_placement.y), ('custom', 0.153, 0.762))
            self.assertEqual(inspector_style['position'], 'custom')
            self.assertAlmostEqual(inspector_style['x'], 0.153)
            self.assertAlmostEqual(inspector_style['y'], 0.762)
            self.assertEqual(window.revision_tracker.edit_revision, before_revision)
            self.assertEqual(window.revision_tracker.is_dirty, before_dirty)
            window.close()

    def test_r4_queue_project_switch_restores_placement_without_dirty(self):
        from core.project.project_state import ProjectState
        from core.project.project_service import ProjectService
        from core.subtitle_placement import SubtitlePlacementState
        from ui.Gui import MainWindow
        media_fixture = Path(__file__).parents[1] / 'resources' / 'tutorials' / 'assets' / 'getting_started_generation.gif'
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video_a = root / 'video_a.gif'
            video_b = root / 'video_b.gif'
            shutil.copyfile(media_fixture, video_a)
            shutil.copyfile(media_fixture, video_b)
            service = ProjectService()
            project_a_dir = root / 'project_a.ai-subtitle'
            project_b_dir = root / 'project_b.ai-subtitle'
            project_a = service.create_project(str(project_a_dir), 'Project A', str(video_a))
            project_a.state.subtitle_placement = SubtitlePlacementState(mode='custom', x=0.153, y=0.762)
            service.save_project()
            project_b = service.create_project(str(project_b_dir), 'Project B', str(video_b))
            self.assertEqual(project_b.state.subtitle_placement, SubtitlePlacementState())
            service.open_project(str(project_a_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window.video_player.subtitle_overlay.set_placement_state('custom', 0.153, 0.762)
            window.inspector_panel.set_placement_state('custom', 0.153, 0.762, emit=False)
            window.queue_mgr._items = {str(video_a): {'srt_path': None, 'duration': 0}, str(video_b): {'srt_path': None, 'duration': 0}}
            window.queue_mgr.active_vid = str(video_a)
            window._queue_project_dirs = {str(video_a): str(project_a_dir), str(video_b): str(project_b_dir)}
            window.revision_tracker.reset_for_new_document()
            before_revision = window.revision_tracker.edit_revision
            before_dirty = window.revision_tracker.is_dirty
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(str(video_b))
            placement = service.current_project.state.subtitle_placement
            overlay_placement = window.video_player.subtitle_overlay.placement_state
            inspector_style = window.inspector_panel.get_current_style()
            self.assertEqual(placement, SubtitlePlacementState())
            self.assertEqual((overlay_placement.mode, overlay_placement.x, overlay_placement.y), ('bottom', 0.5, 0.85))
            self.assertEqual(inspector_style['position'], 'bottom')
            self.assertAlmostEqual(inspector_style['x'], 0.5)
            self.assertAlmostEqual(inspector_style['y'], 0.85)
            self.assertEqual(window.revision_tracker.edit_revision, before_revision)
            self.assertEqual(window.revision_tracker.is_dirty, before_dirty)
            window.revision_tracker.reset_for_new_document()
            window.close()

    def test_r5_fresh_queue_project_resets_stale_placement_without_dirty(self):
        from core.project.project_service import ProjectService
        from core.subtitle_placement import SubtitlePlacementState
        from ui.Gui import MainWindow
        media_fixture = Path(__file__).parents[1] / 'resources' / 'tutorials' / 'assets' / 'getting_started_generation.gif'
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            previous_video = root / 'previous.gif'
            fresh_video = root / 'fresh.gif'
            shutil.copyfile(media_fixture, previous_video)
            shutil.copyfile(media_fixture, fresh_video)
            service = ProjectService()
            previous_dir = root / 'previous.ai-subtitle'
            service.create_project(str(previous_dir), 'Previous', str(previous_video))
            service.current_project.state.subtitle_placement = SubtitlePlacementState(mode='custom', x=0.153, y=0.762)
            service.save_project()
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window.video_player.subtitle_overlay.set_placement_state('custom', 0.153, 0.762)
            window.inspector_panel.set_placement_state('custom', 0.153, 0.762, emit=False)
            window.queue_mgr._items = {str(fresh_video): {'srt_path': None, 'duration': 0}}
            window.queue_mgr.active_vid = str(fresh_video)
            window.revision_tracker.reset_for_new_document()
            before_revision = window.revision_tracker.edit_revision
            before_dirty = window.revision_tracker.is_dirty
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(str(fresh_video), fresh_project=True)
            placement = service.current_project.state.subtitle_placement
            overlay_placement = window.video_player.subtitle_overlay.placement_state
            inspector_style = window.inspector_panel.get_current_style()
            self.assertEqual(placement, SubtitlePlacementState())
            self.assertEqual((overlay_placement.mode, overlay_placement.x, overlay_placement.y), ('bottom', 0.5, 0.85))
            self.assertEqual(inspector_style['position'], 'bottom')
            self.assertAlmostEqual(inspector_style['x'], 0.5)
            self.assertAlmostEqual(inspector_style['y'], 0.85)
            self.assertEqual(window.revision_tracker.edit_revision, before_revision)
            self.assertEqual(window.revision_tracker.is_dirty, before_dirty)
            window.revision_tracker.reset_for_new_document()
            window.close()


# ============================================================================
# Merged from: tests/core/test_subtitle_quality.py
# ============================================================================
import copy
import unittest
from core.project.revision_tracker import RevisionTracker
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle import QualitySeverity, SubtitleQualityAnalyzer
from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import Severity

def segment(start, end, text='Readable'):
    return {'id': f's-{start}', 'start': start, 'end': end, 'text': text}

class TestSubtitleQualityAnalyzer(unittest.TestCase):

    def test_cps_threshold_is_strict_and_newline_is_not_counted(self):
        self.assertEqual(SubtitleQualityAnalyzer.analyze([segment(0, 1000, 'x' * 20)]), [])
        issues = SubtitleQualityAnalyzer.analyze([segment(0, 1000, 'x' * 21)])
        self.assertEqual([issue.rule_id for issue in issues], ['reading_speed'])
        self.assertIs(issues[0].severity, QualitySeverity.WARNING)
        self.assertEqual(SubtitleQualityAnalyzer.analyze([segment(0, 1000, 'x' * 10 + '\n' + 'x' * 10)]), [])

    def test_duration_boundaries_use_inspector_policy(self):
        self.assertNotIn('duration_too_short', self._rule_ids(segment(0, 800)))
        self.assertIn('duration_too_short', self._rule_ids(segment(0, 799)))
        self.assertNotIn('duration_too_long', self._rule_ids(segment(0, 7000)))
        self.assertIn('duration_too_long', self._rule_ids(segment(0, 7001)))

    def test_line_length_and_line_count_boundaries(self):
        self.assertNotIn('line_too_long', self._rule_ids(segment(0, 2000, 'x' * 42)))
        self.assertIn('line_too_long', self._rule_ids(segment(0, 2000, 'x' * 43)))
        self.assertNotIn('too_many_lines', self._rule_ids(segment(0, 2000, 'a\nb')))
        self.assertIn('too_many_lines', self._rule_ids(segment(0, 2000, 'a\nb\nc')))

    def test_pairwise_gap_and_overlap_semantics(self):
        self.assertEqual(self._rule_ids(segment_pair(0, 1000, 1100, 2000)), [])
        self.assertIn('gap_too_small', self._rule_ids(segment_pair(0, 1000, 1050, 2000)))
        self.assertNotIn('gap_too_small', self._rule_ids(segment_pair(0, 1000, 1000, 2000)))
        self.assertNotIn('gap_too_small', self._rule_ids(segment_pair(0, 1000, 1000, 2000)))
        issues = SubtitleQualityAnalyzer.analyze([segment(0, 1000), segment(900, 2000)])
        self.assertEqual([issue.rule_id for issue in issues], ['subtitle_overlap'])
        self.assertIs(issues[0].severity, QualitySeverity.ERROR)

    def test_order_empty_single_and_invalid_duration_are_safe(self):
        self.assertEqual(SubtitleQualityAnalyzer.analyze([]), [])
        self.assertEqual(SubtitleQualityAnalyzer.analyze([segment(0, 1000)]), [])
        invalid_issues = SubtitleQualityAnalyzer.analyze([segment(1000, 1000)])
        self.assertEqual([issue.rule_id for issue in invalid_issues], ['invalid_range'])
        self.assertIs(invalid_issues[0].severity, QualitySeverity.ERROR)
        self.assertEqual(invalid_issues[0].actual_value, 0)
        issues = SubtitleQualityAnalyzer.analyze([segment(0, 1000, 'x' * 43), segment(900, 2000, 'x' * 21)])
        self.assertEqual([issue.rule_id for issue in issues], ['reading_speed', 'line_too_long', 'subtitle_overlap'])

    def test_restored_error_and_empty_text_rules_with_video_duration_and_values(self):
        bad_fmt = SubtitleQualityAnalyzer.analyze([segment('bad', 1000, 'ok')])
        self.assertEqual([(i.rule_id, i.severity) for i in bad_fmt], [('invalid_timestamp_format', QualitySeverity.ERROR)])

        neg_start = SubtitleQualityAnalyzer.analyze([segment(-100, 1000, 'ok')])
        self.assertIn(('invalid_start', QualitySeverity.ERROR), [(i.rule_id, i.severity) for i in neg_start])

        out_of_range = SubtitleQualityAnalyzer.analyze([segment(1000, 5000, 'ok')], video_duration_ms=4000)
        self.assertEqual([(i.rule_id, i.severity, i.actual_value, i.expected_value) for i in out_of_range], [
            ('out_of_video_range', QualitySeverity.ERROR, 5000, 4000),
        ])

        empty_blank = SubtitleQualityAnalyzer.analyze([segment(0, 1200, '   ')])
        self.assertEqual([(i.rule_id, i.severity) for i in empty_blank], [('empty_text', QualitySeverity.WARNING)])

        # Placeholder timing slot counts as empty_text and must NOT trigger false reading_speed
        placeholder = SubtitleQualityAnalyzer.analyze([segment(0, 900, '[ Chưa có nội dung ]')])
        self.assertEqual([(i.rule_id, i.severity) for i in placeholder], [('empty_text', QualitySeverity.WARNING)])

    def test_info_rules_trailing_period_untranslated_and_whitespace(self):
        # trailing_period catches single '.' but ignores '...' and '…'
        dot_issues = SubtitleQualityAnalyzer.analyze([segment(0, 2000, 'Xin chào.')])
        self.assertEqual([(i.rule_id, i.severity, i.actual_value) for i in dot_issues], [
            ('trailing_period', QualitySeverity.INFO, '.'),
        ])
        self.assertEqual(SubtitleQualityAnalyzer.analyze([segment(0, 2000, 'Chờ đã...')]), [])
        self.assertEqual(SubtitleQualityAnalyzer.analyze([segment(0, 2000, 'Chờ đã…')]), [])

        # untranslated_text catches Hiragana / Katakana / Kanji
        jp_issues = SubtitleQualityAnalyzer.analyze([segment(0, 2000, 'Xin chào 魔王')])
        self.assertEqual([(i.rule_id, i.severity, i.actual_value) for i in jp_issues], [
            ('untranslated_text', QualitySeverity.INFO, 2),
        ])

        # whitespace_issue catches double spaces, edge spaces on lines, and blank inner lines
        for bad_ws in ('Xin  chào', 'Dòng 1 \nDòng 2', 'Dòng 1\n\nDòng 2'):
            ws_issues = SubtitleQualityAnalyzer.analyze([segment(0, 2500, bad_ws)])
            self.assertIn(('whitespace_issue', QualitySeverity.INFO), [(i.rule_id, i.severity) for i in ws_issues])

    def test_fix_small_gaps_closes_to_zero_or_widens_when_exceeding_max_duration(self):
        # 1. Normal small gap (50ms) -> closes cleanly to 0ms without mutating input
        raw = [
            {'id': 'a', 'start': '00:00:01,000', 'end': '00:00:02,000', 'start_ms': 1000, 'end_ms': 2000, 'text': 'Câu 1'},
            {'id': 'b', 'start': '00:00:02,050', 'end': '00:00:04,000', 'start_ms': 2050, 'end_ms': 4000, 'text': 'Câu 2'},
            # 2. Already 6980ms long + 50ms gap (> 7000ms) -> widens gap to 100ms instead of creating duration_too_long
            {'id': 'c', 'start': '00:00:10,000', 'end': '00:00:16,980', 'start_ms': 10000, 'end_ms': 16980, 'text': 'Câu dài'},
            {'id': 'd', 'start': '00:00:17,030', 'end': '00:00:19,000', 'start_ms': 17030, 'end_ms': 19000, 'text': 'Câu sau'},
        ]
        orig_end_0 = raw[0]['end']
        fixed, count = SubtitleQualityAnalyzer.fix_small_gaps(raw)
        self.assertEqual(raw[0]['end'], orig_end_0)
        self.assertEqual(count, 2)
        self.assertEqual(fixed[0]['end'], '00:00:02,050')
        self.assertEqual(fixed[0]['end_ms'], 2050)
        self.assertEqual(fixed[2]['end'], '00:00:16,930')
        self.assertEqual(fixed[2]['end_ms'], 16930)
        self.assertEqual(SubtitleQualityAnalyzer.analyze(fixed), [])

    def test_analysis_does_not_mutate_segments_or_revision_tracker(self):
        subtitles = [segment(0, 1000, 'x' * 43)]
        before = copy.deepcopy(subtitles)
        tracker = RevisionTracker(GlobalUndoManager())
        tracker.record_external_change()
        state = (tracker.edit_revision, tracker.last_saved_revision, tracker.is_dirty)
        SubtitleQualityAnalyzer.analyze(subtitles)
        self.assertEqual(subtitles, before)
        self.assertEqual((tracker.edit_revision, tracker.last_saved_revision, tracker.is_dirty), state)

    def test_existing_validator_defaults_remain_unchanged(self):
        self.assertEqual(SubtitleValidator.validate_segment(0, segment(0, 600))[0:0], [])
        overlap = SubtitleValidator.validate_all([segment(0, 1000), segment(900, 2000)])
        self.assertIs(overlap[0][0].severity, Severity.WARNING)

    @staticmethod
    def _rule_ids(value):
        return [issue.rule_id for issue in SubtitleQualityAnalyzer.analyze(value if isinstance(value, list) else [value])]

def segment_pair(current_start, current_end, next_start, next_end):
    return [segment(current_start, current_end), segment(next_start, next_end)]


# ============================================================================
# Merged from: tests/test_subtitle_time_range_filter.py
# ============================================================================
import unittest
from core.subtitle.subtitle_time_range_filter import TimeRangeValidationError, indices_for_time_range, parse_minute_range

class MinuteRangeParserTests(unittest.TestCase):

    def test_blank_both_disables_filter(self):
        self.assertIsNone(parse_minute_range('', ''))

    def test_integer_minutes_to_ms(self):
        r = parse_minute_range('1', '5')
        self.assertEqual((r.start_ms, r.end_ms), (60000, 300000))

    def test_decimal_dot_and_comma(self):
        self.assertEqual(parse_minute_range('1.5', '2.25').start_ms, 90000)
        self.assertEqual(parse_minute_range('1,5', '2,25').end_ms, 135000)

    def test_missing_second_input_rejected(self):
        with self.assertRaises(TimeRangeValidationError):
            parse_minute_range('1', '')

    def test_non_numeric_rejected(self):
        for value in ('abc', '-1', '1:30', '1.2.3', 'NaN', 'Infinity'):
            with self.subTest(value=value), self.assertRaises(TimeRangeValidationError):
                parse_minute_range(value, '5')

    def test_end_must_be_greater(self):
        for start, end in (('2', '2'), ('5', '1'), ('1.000001', '1.000002')):
            with self.subTest(start=start, end=end), self.assertRaises(TimeRangeValidationError):
                parse_minute_range(start, end)

    def test_duration_bound(self):
        with self.assertRaisesRegex(TimeRangeValidationError, 'vượt thời lượng video'):
            parse_minute_range('1', '3', max_duration_ms=120000)

    def test_intersects_boundary_and_keeps_crossing_segments(self):
        segments = [{'id': 'before', 'start': '00:00:30,000', 'end': '00:00:59,999'}, {'id': 'cross_start', 'start': '00:00:50,000', 'end': '00:01:10,000'}, {'id': 'inside', 'start': '00:01:30,000', 'end': '00:02:00,000'}, {'id': 'cross_end', 'start': '00:04:50,000', 'end': '00:05:10,000'}, {'id': 'after', 'start': '00:05:00,000', 'end': '00:05:30,000'}]
        r = parse_minute_range('1', '5')
        self.assertEqual(indices_for_time_range(segments, r), [1, 2, 3])
        self.assertEqual([s['id'] for s in segments], ['before', 'cross_start', 'inside', 'cross_end', 'after'])

    def test_no_filter_returns_all_indices(self):
        self.assertEqual(indices_for_time_range([{}, {}, {}], None), [0, 1, 2])

    def test_invalid_timing_can_still_be_found_by_start(self):
        segments = [{'start': '00:02:00,000', 'end': '00:01:00,000'}]
        self.assertEqual(indices_for_time_range(segments, (60000, 180000)), [0])
