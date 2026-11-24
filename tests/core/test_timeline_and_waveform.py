# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_segment_focus.py
# ============================================================================
import copy
import os
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController, SelectionSource
from core.timeline.timeline_commands import ResizeEndCommand, ResizeStartCommand
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from core.timeline.timeline_integration import TimelineVideoSync
from ui.player.video_player import VideoPlayerWidget
from ui.player.subtitle_track import EditMode
from ui.player.timeline_widget import TimelineWidget

class MediaEngine(QObject):
    """External media backend; positions are delivered without a clock or codec."""
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playingChanged = Signal(bool)

    def __init__(self):
        super().__init__()
        self.current_position = 0
        self.playing = False
        self.seeks = []

    def setAudioOutput(self, _output):
        pass

    def setVideoOutput(self, _output):
        pass

    def setSource(self, _source):
        pass

    def duration(self):
        return 10000

    def position(self):
        return self.current_position

    def isPlaying(self):
        return self.playing

    def play(self):
        self.playing = True
        self.playingChanged.emit(True)

    def pause(self):
        self.playing = False
        self.playingChanged.emit(False)

    def stop(self):
        self.pause()

    def setPosition(self, value):
        self.seeks.append(value)
        self.deliver(value)

    def deliver(self, value):
        self.current_position = value
        self.positionChanged.emit(value)

class LightweightPlayer(VideoPlayerWidget):

    def init_ui(self):
        self.slider_seek = QSlider(self)
        self.lbl_time = QLabel(self)
        self.btn_play = QPushButton(self)
        self.empty_state_lbl = QLabel(self)
        self.subtitle_overlay = SimpleNamespace(clear_subtitle=lambda: None)
        self.video_item = None

class TestSegmentFocus(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dirty_calls = []
        self.artifact = SimpleNamespace(revision=0)
        self.project = SimpleNamespace(current_project=SimpleNamespace(state=SimpleNamespace(active_artifact_id='sub')), artifact_store=SimpleNamespace(get=lambda _id: self.artifact), mark_dirty=lambda: self.dirty_calls.append('dirty'))
        self.rows = [{'id': 'first', 'stt': '1', 'start_ms': 1000, 'end_ms': 3000, 'text': 'one', 'status': 'generated'}, {'id': 'next', 'stt': '2', 'start_ms': 4000, 'end_ms': 6000, 'text': 'two', 'status': 'generated'}]
        self.provider = TimelineDataProvider()
        self.provider.load_runtime_data(self.rows, 10000)
        self.timeline = TimelineWidget()
        self.timeline.load_project_data(10000, self.provider.get_all_segments())
        self.selection = SubtitleSelectionController()
        self.undo = GlobalUndoManager()
        self.controller = TimelineController(self.project, self.timeline, self.provider, self.undo, self.selection)
        self.undo.state_changed.connect(self.controller._refresh_ui)
        with patch('ui.player.video_player.QMediaPlayer', MediaEngine):
            self.player = LightweightPlayer()
        self.sync = TimelineVideoSync(self.player, self.timeline, self.controller.state_manager)
        self.selection.select(0, 'first', SelectionSource.EDITOR)

    def tearDown(self):
        self.undo.undo_stack.cleanChanged.disconnect()
        self.player.cleanup()
        self.player.player.playingChanged.disconnect()
        self.player.player.positionChanged.disconnect()
        self.player.close()
        self.timeline.close()
        self.player.deleteLater()
        self.timeline.deleteLater()

    def play_segment(self):
        button = getattr(self.timeline.container, 'play_segment_button', None)
        self.assertIsNotNone(button, 'selected subtitle must offer Play Segment')
        self.assertTrue(button.isEnabled())
        button.click()

    def test_single_selection_displays_current_range_without_dirty_or_undo(self):
        self.assertEqual(self.timeline.container.start_range_edit.text(), '00:00:01,000')
        self.assertEqual(self.timeline.container.end_range_edit.text(), '00:00:03,000')
        self.assertEqual(self.timeline.container.range_duration.text(), '00:00:02,000')
        self.assertTrue(self.timeline.container.start_range_edit.isReadOnly())
        self.assertEqual(self.timeline.container.waveform._selected_range_ms, (1000, 3000))
        self.assertEqual(self.dirty_calls, [])
        self.assertEqual(self.undo.undo_stack.count(), 0)

    def test_gap_and_manual_range_clear_canonical_subtitle_focus(self):
        for action in (lambda: self.timeline.select_gap(self.timeline.container.track.gaps[1]), lambda: self.timeline.set_generation_range(3200, 3700)):
            self.selection.select(0, 'first', SelectionSource.EDITOR)
            action()
            self.assertIsNone(self.selection.selected_segment_id)
            self.assertEqual(self.timeline.container.track.selected_ids, set())
            self.assertIsNotNone(self.timeline.generation_range)
            self.assertFalse(self.timeline.container.start_range_edit.isReadOnly())

    def test_selecting_subtitle_clears_generation_range(self):
        self.timeline.set_generation_range(3200, 3700)
        self.selection.select(0, 'first', SelectionSource.EDITOR)
        self.assertIsNone(self.timeline.generation_range)
        self.assertEqual(self.timeline.container.waveform._selected_range_ms, (1000, 3000))
        self.assertEqual(self.timeline.container.start_range_edit.text(), '00:00:01,000')

    def test_ctrl_multi_selection_disables_single_focus_and_preserves_multi_selection(self):
        QTest.mouseClick(self.timeline.container.track, Qt.LeftButton, Qt.ControlModifier, QPoint(500, 30))
        self.assertEqual(self.timeline.container.track.selected_ids, {'first', 'next'})
        self.assertIsNone(self.selection.selected_segment_id)
        self.assertIsNone(self.timeline.container.waveform._selected_range_ms)
        button = getattr(self.timeline.container, 'play_segment_button', None)
        self.assertIsNotNone(button)
        self.assertFalse(button.isEnabled())

    def test_empty_selection_disables_focus(self):
        self.selection.clear_selection()
        self.assertIsNone(self.timeline.container.waveform._selected_range_ms)
        button = getattr(self.timeline.container, 'play_segment_button', None)
        self.assertIsNotNone(button)
        self.assertFalse(button.isEnabled())

    def test_play_segment_seeks_exact_start_and_pauses_at_or_after_end(self):
        for end_position in (3000, 3100):
            self.play_segment()
            self.assertEqual(self.player.player.seeks[-1], 1000)
            self.assertTrue(self.player.player.isPlaying())
            self.player.player.deliver(2999)
            self.assertTrue(self.player.player.isPlaying())
            self.player.player.deliver(end_position)
            self.assertFalse(self.player.player.isPlaying())
            self.player.toggle_playback()
            self.player.player.deliver(5000)
            self.assertTrue(self.player.player.isPlaying())
            self.player.player.pause()

    def test_inside_seek_keeps_guard_and_outside_seek_clears_it(self):
        self.play_segment()
        self.player.set_position(2000)
        self.player.player.deliver(3000)
        self.assertFalse(self.player.player.isPlaying())
        self.play_segment()
        self.player.set_position(3500)
        self.player.player.deliver(5000)
        self.assertTrue(self.player.player.isPlaying())

    def test_user_pause_does_not_leave_guard_for_normal_playback(self):
        self.play_segment()
        self.player.player.pause()
        self.player.toggle_playback()
        self.player.player.deliver(5000)
        self.assertTrue(self.player.player.isPlaying())

    def test_selection_change_terminates_focused_playback(self):
        self.play_segment()
        self.selection.select(1, 'next', SelectionSource.EDITOR)
        self.assertFalse(self.player.player.isPlaying())
        self.player.toggle_playback()
        self.player.player.deliver(7000)
        self.assertTrue(self.player.player.isPlaying())

    def test_reload_clear_and_media_cleanup_do_not_leave_playback_guard(self):
        for reset in (self.timeline.clear, lambda: self.timeline.load_project_data(10000, []), self.player.cleanup):
            self.timeline.load_project_data(10000, self.provider.get_all_segments())
            self.controller.sync_selection(0, 'first')
            self.play_segment()
            reset()
            self.player.toggle_playback()
            self.player.player.deliver(5000)
            self.assertTrue(self.player.player.isPlaying())
            self.player.player.pause()

    def test_trim_extend_use_one_command_and_refresh_focus_after_undo_redo(self):
        for mode, delta, expected in ((EditMode.RESIZE_LEFT, 500, (1500, 3000)), (EditMode.RESIZE_LEFT, -500, (500, 3000)), (EditMode.RESIZE_RIGHT, -500, (1000, 2500)), (EditMode.RESIZE_RIGHT, 500, (1000, 3500))):
            with self.subTest(mode=mode, delta=delta):
                neighbor = copy.deepcopy(self.provider.get_segment('next').get_raw_dict())
                self.controller.handle_edit_commit('first', mode, delta)
                self.assertEqual(self.timeline.container.waveform._selected_range_ms, expected)
                self.assertEqual(self.selection.selected_segment_id, 'first')
                self.assertEqual(self.undo.undo_stack.count(), 1)
                self.assertEqual(self.dirty_calls, ['dirty'])
                self.assertEqual(self.provider.get_segment('next').get_raw_dict(), neighbor)
                self.controller.handle_undo()
                self.assertEqual(self.timeline.container.waveform._selected_range_ms, (1000, 3000))
                self.controller.handle_redo()
                self.assertEqual(self.timeline.container.waveform._selected_range_ms, expected)
                self.controller.handle_undo()
                self.undo.clear()
                self.dirty_calls.clear()

    def test_resize_rejects_media_bounds_and_minimum_duration(self):
        for command in (ResizeStartCommand(self.project, self.provider, 'first', -1001), ResizeStartCommand(self.project, self.provider, 'first', 1901), ResizeEndCommand(self.project, self.provider, 'first', -1901), ResizeEndCommand(self.project, self.provider, 'first', 7001)):
            self.assertFalse(command.can_execute())

    def test_begin_resize_pauses_focused_playback_before_any_mutation(self):
        self.play_segment()
        QTest.mousePress(self.timeline.container.track, Qt.LeftButton, Qt.NoModifier, QPoint(100, 30))
        self.assertFalse(self.player.player.isPlaying())
        self.assertEqual(self.provider.get_segment('first').start_ms, 1000)
        self.assertEqual(self.dirty_calls, [])
        QTest.mouseRelease(self.timeline.container.track, Qt.LeftButton, Qt.NoModifier, QPoint(100, 30))

    def test_trim_recomputes_gap_and_play_uses_edited_bounds(self):
        self.controller.handle_edit_commit('first', EditMode.RESIZE_LEFT, 500)
        self.assertEqual([(g.start_ms, g.end_ms) for g in self.timeline.container.track.gaps], [(0, 1500), (3000, 4000), (6000, 10000)])
        self.play_segment()
        self.assertEqual(self.player.player.seeks[-1], 1500)
        self.player.player.deliver(3000)
        self.assertFalse(self.player.player.isPlaying())

    def test_delete_clears_selection_and_playback(self):
        self.play_segment()
        self.controller._trigger_delete()
        self.assertIsNone(self.selection.selected_segment_id)
        self.assertIsNone(self.timeline.container.waveform._selected_range_ms)
        self.assertIsNone(self.provider.get_segment('first'))
        self.assertFalse(self.player.player.isPlaying())

    def test_generated_subtitle_artifact_can_be_resized_without_timing_artifact(self):
        self.project.current_project.state.active_artifact_id = None
        self.project.current_project.state.subtitle_artifact_id = 'sub'
        self.controller.handle_edit_commit('first', EditMode.RESIZE_LEFT, 500)
        self.assertEqual(self.provider.get_segment('first').start_ms, 1500)

    def test_timeline_seek_inside_current_segment_keeps_playback_guard(self):
        self.play_segment()
        self.controller._do_seek(self.timeline.container.track.pixels_per_second * 2)
        self.assertTrue(self.player.player.isPlaying())
        self.player.player.deliver(3000)
        self.assertFalse(self.player.player.isPlaying())

    def test_edge_drag_preview_is_transient_and_release_commits_once(self):
        track = self.timeline.container.track
        track.snap_enabled = False
        start_x = int(track.pixels_per_second)
        end_x = start_x + int(track.pixels_per_second / 2)
        QTest.mousePress(track, Qt.LeftButton, Qt.NoModifier, QPoint(start_x, 30))
        move = QMouseEvent(QEvent.MouseMove, QPointF(end_x, 30), QPointF(end_x, 30), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(track, move)
        self.assertEqual(self.provider.get_segment('first').start_ms, 1000)
        self.assertEqual(self.undo.undo_stack.count(), 0)
        self.assertEqual(self.dirty_calls, [])
        QTest.mouseRelease(track, Qt.LeftButton, Qt.NoModifier, QPoint(end_x, 30))
        self.assertEqual(self.provider.get_segment('first').start_ms, 1500)
        self.assertEqual(self.undo.undo_stack.count(), 1)
        self.assertEqual(self.dirty_calls, ['dirty'])
        self.assertEqual(self.selection.selected_segment_id, 'first')

    def test_extend_shrinks_derived_gap_without_asr_or_neighbor_mutation(self):
        neighbor = copy.deepcopy(self.provider.get_segment('next').get_raw_dict())
        self.controller.handle_edit_commit('first', EditMode.RESIZE_RIGHT, 500)
        self.assertEqual([(g.start_ms, g.end_ms) for g in self.timeline.container.track.gaps], [(0, 1000), (3500, 4000), (6000, 10000)])
        self.assertEqual(self.provider.get_segment('next').get_raw_dict(), neighbor)
        self.assertEqual(self.timeline.container.end_range_edit.text(), '00:00:03,500')
        self.assertEqual(self.timeline.container.range_duration.text(), '00:00:02,500')

    def test_split_follows_existing_retained_identity_and_merge_selects_result(self):
        self.timeline.container.track.playhead_ms = 2000
        self.controller._trigger_split()
        self.assertEqual(self.selection.selected_segment_id, 'first')
        self.assertEqual(self.timeline.container.waveform._selected_range_ms, (1000, 2000))
        children = [s.segment_id for s in self.provider.get_all_segments() if s.start_ms < 3000]
        self.timeline.container.track.set_selection(set(children))
        self.controller._on_track_selection_changed()
        self.controller._trigger_merge()
        segment = self.provider.get_segment(self.selection.selected_segment_id)
        self.assertIsNotNone(segment)
        self.assertEqual(self.timeline.container.waveform._selected_range_ms, (1000, 3000))

    def test_media_change_cancels_guard_and_missing_selection_never_falls_back_to_another_row(self):
        self.play_segment()
        with tempfile.NamedTemporaryFile() as media:
            self.player.load_video(media.name)
        self.assertFalse(self.player.player.isPlaying())
        self.player.toggle_playback()
        self.player.player.deliver(5000)
        self.assertTrue(self.player.player.isPlaying())
        self.controller.sync_selection(0, 'deleted-id')
        self.assertIsNone(self.timeline.focused_segment)
        self.assertFalse(self.timeline.container.play_segment_button.isEnabled())

class TestSegmentFocusCanonicalIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from core.project.artifact_store import ArtifactStore
        from core.project.project_service import ProjectService
        from core.asr.subtitle_artifact_service import SubtitleArtifactService
        from ui.Gui import MainWindow
        self.temp = tempfile.TemporaryDirectory()
        media_path = os.path.join(self.temp.name, 'media.mp4')
        with open(media_path, 'wb') as handle:
            handle.write(b'test media')
        self.service = ProjectService(ArtifactStore())
        self.service.create_project(os.path.join(self.temp.name, 'project.ai-subtitle'), 'project', media_path)
        self.artifact_service = SubtitleArtifactService(self.service)
        self.artifact = self.artifact_service.create_artifact_with_data({'version': 1, 'segments': [{'id': 'first', 'stt': '1', 'start_ms': 1000, 'end_ms': 3000, 'text': 'one', 'status': 'generated', 'words': [{'word': 'one', 'start': 1.0, 'end': 3.0}], 'metadata': {'source': 'ASR'}}]})
        self.window = MainWindow(project_service=self.service)
        self.window.sub_editor.all_segments = self.artifact_service.load_data(self.artifact.path)['segments']
        self.window.timeline_widget.load_project_data(10000, [])
        self.window.timeline_controller.sync_from_editor_segments(self.window.sub_editor.all_segments)
        self.window.selection_controller.select(0, 'first', SelectionSource.EDITOR)
        self.window.undo_manager.clear()
        self.window.revision_tracker.reset_for_new_document()

    def tearDown(self):
        self.window.undo_manager.undo_stack.cleanChanged.disconnect()
        self.service.close_project()
        self.window.undo_manager.clear()
        self.window.revision_tracker.reset_for_new_document()
        self.window.close()
        self.window.deleteLater()
        self.temp.cleanup()

    def test_timeline_resize_is_one_revision_and_one_dirty_call_in_real_window(self):
        self.service.current_project.state.active_artifact_id = self.artifact.artifact_id
        with patch.object(self.service, 'mark_dirty', wraps=self.service.mark_dirty) as dirty:
            self.window.timeline_controller.handle_edit_commit('first', EditMode.RESIZE_LEFT, 500)
        self.assertEqual(dirty.call_count, 1)
        self.assertEqual(self.window.revision_tracker.edit_revision, 1)
        self.assertEqual(self.window.undo_manager.undo_stack.count(), 1)
        self.assertEqual(self.window.sub_editor.inp_start.text(), '00:00:01,500')
        self.assertEqual(self.window.timeline_widget.container.waveform._selected_range_ms, (1500, 3000))

    def test_save_reload_preserves_generated_segment_timing_and_identity_without_focus_data(self):
        from core.project.artifact_store import ArtifactStore
        from core.project.project_service import ProjectService
        self.window.timeline_controller.handle_edit_commit('first', EditMode.RESIZE_RIGHT, 500)
        self.assertTrue(self.window._save_current_project(notify_user=False))
        reopened = ProjectService(ArtifactStore())
        reopened.open_project(self.service.project_dir)
        artifact = reopened.artifact_store.get(reopened.current_project.state.subtitle_artifact_id)
        with open(artifact.path, encoding='utf-8') as handle:
            rows = json.load(handle)['segments']
        self.assertEqual((rows[0]['start_ms'], rows[0]['end_ms'], rows[0]['id'], rows[0]['text']), (1000, 3500, 'first', 'one'))
        self.assertFalse(any(('focus' in key for key in rows[0])))
        self.assertEqual(rows[0]['metadata'], {'source': 'ASR'})
        self.assertEqual(rows[0]['words'], [{'word': 'one', 'start': 1.0, 'end': 3.0}])
        self.window.timeline_widget.clear()
        self.assertFalse(self.window.timeline_widget.container.play_segment_button.isEnabled())

    def test_full_generation_reload_keeps_canonical_identity_and_metadata_for_timing_edit(self):
        shadow = self.window._on_generation_batch_sync()
        self.window._load_generated_subtitles_into_ui(shadow)
        row = self.window.sub_editor.all_segments[0]
        self.assertEqual(row['id'], 'first')
        self.assertEqual(row['metadata'], {'source': 'ASR'})


# ============================================================================
# Merged from: tests/core/test_waveform_service_silent.py
# ============================================================================
import numpy as np
import pytest
from unittest.mock import patch, MagicMock
from core.timeline.waveform_service import WaveformService

def test_waveform_service_silent_video_returns_flat_peaks(tmp_path):
    dummy_video = tmp_path / 'silent_video.mp4'
    dummy_video.write_bytes(b'dummy mp4 video bytes')
    mock_process = MagicMock()
    mock_process.communicate.return_value = (b'', b'')
    with patch('subprocess.Popen', return_value=mock_process):
        peaks = WaveformService.generate_waveform_peaks(str(dummy_video), force_rebuild=True)
    assert isinstance(peaks, np.ndarray)
    assert peaks.shape == (100, 2)
    assert np.all(peaks == 0.0)

def test_waveform_service_too_short_video_returns_flat_peaks(tmp_path):
    dummy_video = tmp_path / 'short_video.mp4'
    dummy_video.write_bytes(b'dummy mp4 video bytes')
    mock_process = MagicMock()
    mock_process.communicate.return_value = (b'\x00\x01\x00\x02', b'')
    with patch('subprocess.Popen', return_value=mock_process):
        peaks = WaveformService.generate_waveform_peaks(str(dummy_video), force_rebuild=True)
    assert isinstance(peaks, np.ndarray)
    assert peaks.shape == (100, 2)
    assert np.all(peaks == 0.0)


# ============================================================================
# Merged from: tests/test_range_time_input.py
# ============================================================================
import unittest
from core.asr.range_time_input import RangeInputError, format_range_value_ms, parse_range_value_ms

class RangeTimeInputTests(unittest.TestCase):

    def test_seconds_accepts_dot_and_comma(self):
        self.assertEqual(parse_range_value_ms('60.5', 'seconds'), 60500)
        self.assertEqual(parse_range_value_ms('60,5', 'seconds'), 60500)

    def test_minutes_accepts_dot_and_comma(self):
        self.assertEqual(parse_range_value_ms('1.5', 'minutes'), 90000)
        self.assertEqual(parse_range_value_ms('1,5', 'minutes'), 90000)

    def test_integer_and_zero(self):
        self.assertEqual(parse_range_value_ms('70', 'seconds'), 70000)
        self.assertEqual(parse_range_value_ms('0', 'minutes'), 0)

    def test_rejects_empty_input(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('', 'seconds')

    def test_rejects_negative_input(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('-1', 'minutes')

    def test_rejects_text(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('one', 'seconds')

    def test_rejects_unit_suffix_because_unit_is_explicit(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('60s', 'seconds')

    def test_rejects_scientific_notation(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('1e3', 'seconds')

    def test_rejects_multiple_decimal_separators(self):
        with self.assertRaises(RangeInputError):
            parse_range_value_ms('1,2.3', 'minutes')

    def test_rounds_to_nearest_millisecond(self):
        self.assertEqual(parse_range_value_ms('0.0005', 'seconds'), 1)

    def test_format_seconds(self):
        self.assertEqual(format_range_value_ms(60500, 'seconds'), '60.5')

    def test_format_minutes(self):
        self.assertEqual(format_range_value_ms(90000, 'minutes'), '1.5')

    def test_unit_conversion_format_is_compact_and_millisecond_safe(self):
        shown = format_range_value_ms(60500, 'minutes')
        self.assertEqual(shown, '1.008333')
        self.assertEqual(parse_range_value_ms(shown, 'minutes'), 60500)


# ============================================================================
# Merged from: tests/timeline/test_timeline.py
# ============================================================================
import unittest
import uuid
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from core.timeline.timeline_data_provider import TimelineDataProvider
from core.timeline.timeline_commands import MoveSegmentCommand, ResizeStartCommand, SplitSegmentCommand, MergeSegmentsCommand, DeleteSegmentCommand

class MockArtifact:

    def __init__(self):
        self.revision = 0

class MockArtifactStore:

    def __init__(self):
        self._store = {'valid_art_id': MockArtifact()}

    def get(self, art_id):
        return self._store.get(art_id)

class MockTimingState:

    def __init__(self):
        self.timing_artifact_id = 'valid_art_id'

class MockProjectState:

    def __init__(self):
        self.active_artifact_id = 'valid_art_id'
        self.timing = MockTimingState()

class MockProject:

    def __init__(self):
        self.state = MockProjectState()

class MockProjectService:

    def __init__(self):
        self.current_project = MockProject()
        self.artifact_store = MockArtifactStore()
        self.is_dirty = False

    def mark_dirty(self):
        self.is_dirty = True

class TestTimelineSegmentTimingNormalization(unittest.TestCase):

    def test_stale_zero_cached_milliseconds_follow_canonical_strings(self):
        provider = TimelineDataProvider()
        provider.load_runtime_data([{'id': 'seg-85', 'start': '00:06:43,062', 'end': '00:06:50,422', 'start_ms': 0, 'end_ms': 0, 'text': '...'}], 900000)
        segment = provider.get_segment('seg-85')
        self.assertEqual(segment.start_ms, 403062)
        self.assertEqual(segment.end_ms, 410422)
        self.assertEqual(int(segment.start_ms / 1000 * 100), 40306)

    def test_zero_start_is_valid_when_end_is_positive(self):
        provider = TimelineDataProvider()
        provider.load_runtime_data([{'id': 'seg-zero', 'start': '00:00:00,000', 'end': '00:00:02,500', 'start_ms': 0, 'end_ms': 2500, 'text': '...'}], 10000)
        segment = provider.get_segment('seg-zero')
        self.assertEqual((segment.start_ms, segment.end_ms), (0, 2500))

    def test_numeric_source_timing_is_preserved(self):
        provider = TimelineDataProvider()
        provider.load_runtime_data([{'id': 'seg-numeric', 'start': 403062, 'end': 410422, 'text': '...'}], 900000)
        segment = provider.get_segment('seg-numeric')
        self.assertEqual((segment.start_ms, segment.end_ms), (403062, 410422))

class TestTimelineCommands(unittest.TestCase):

    def setUp(self):
        self.ps = MockProjectService()
        self.dp = TimelineDataProvider()
        raw_data = [{'id': 'seg_1', 'start_ms': 0, 'end_ms': 5000, 'text': 'Câu một'}, {'id': 'seg_2', 'start_ms': 5000, 'end_ms': 10000, 'text': 'Câu hai'}]
        self.dp.load_runtime_data(raw_data, 15000)

    def test_01_move_undo_redo_exact_state(self):
        """Chứng minh Move Command giữ đúng trạng thái khi Undo/Redo"""
        cmd = MoveSegmentCommand(self.ps, self.dp, 'seg_1', 1000)
        self.assertTrue(cmd.can_execute())
        cmd.execute()
        self.assertEqual(self.dp.get_segment('seg_1').start_ms, 1000)
        self.assertEqual(self.dp.get_segment('seg_1').end_ms, 6000)
        cmd.undo()
        self.assertEqual(self.dp.get_segment('seg_1').start_ms, 0, 'Undo không khôi phục đúng start_ms')
        cmd.redo()
        self.assertEqual(self.dp.get_segment('seg_1').start_ms, 1000, 'Redo không khôi phục đúng start_ms')

    def test_02_split_structural_integrity(self):
        """Chứng minh Split tạo khối mới và Undo xóa sạch khối đó"""
        cmd = SplitSegmentCommand(self.ps, self.dp, 'seg_1', 2500)
        self.assertTrue(cmd.can_execute())
        cmd.execute()
        self.assertEqual(len(self.dp.get_all_segments()), 3)
        self.assertEqual(self.dp.get_segment('seg_1').end_ms, 2500)
        cmd.undo()
        self.assertEqual(len(self.dp.get_all_segments()), 2, 'Bóng ma khối mới chưa bị xóa khi Undo')
        self.assertEqual(self.dp.get_segment('seg_1').end_ms, 5000)

    def test_03_merge_text_and_timing_integrity(self):
        """Chứng minh Merge gộp chữ chuẩn và Redo tái lập đúng Snapshot"""
        cmd = MergeSegmentsCommand(self.ps, self.dp, ['seg_1', 'seg_2'])
        self.assertTrue(cmd.can_execute())
        cmd.execute()
        self.assertEqual(len(self.dp.get_all_segments()), 1)
        seg1 = self.dp.get_segment('seg_1')
        self.assertEqual(seg1.end_ms, 10000)
        self.assertEqual(seg1.text, 'Câu một Câu hai')
        cmd.undo()
        self.assertEqual(len(self.dp.get_all_segments()), 2)
        self.assertEqual(self.dp.get_segment('seg_2').text, 'Câu hai')
        cmd.redo()
        self.assertEqual(len(self.dp.get_all_segments()), 1)

    def test_04_delete_restoration(self):
        """Chứng minh Delete có thể Undo để khôi phục khối"""
        cmd = DeleteSegmentCommand(self.ps, self.dp, ['seg_2'])
        cmd.execute()
        self.assertIsNone(self.dp.get_segment('seg_2'))
        cmd.undo()
        self.assertIsNotNone(self.dp.get_segment('seg_2'))
        self.assertEqual(self.dp.get_segment('seg_2').end_ms, 10000)

    def test_05_revision_failure_rollback(self):
        """Chứng minh tính Atomic (Transaction fail nếu Artifact mất)"""
        self.ps.current_project.state.timing.timing_artifact_id = 'invalid_id'
        cmd = MoveSegmentCommand(self.ps, self.dp, 'seg_1', 1000)
        with self.assertRaises(RuntimeError) as context:
            cmd.execute()
        self.assertTrue('Lỗi Integrity' in str(context.exception))
        self.assertEqual(self.ps.artifact_store.get('valid_art_id').revision, 0)


# ============================================================================
# Merged from: tests/timeline/test_timeline_gaps.py
# ============================================================================
import os
import unittest
from copy import deepcopy
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from core.timeline.gaps import find_timeline_gaps
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from core.timeline.timeline_undo_manager import UndoRedoManager
from core.subtitle.selection_controller import SubtitleSelectionController
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ui.player.timeline_widget import TimelineWidget

def segment(segment_id, start_ms, end_ms, text=''):
    return SimpleNamespace(segment_id=segment_id, start_ms=start_ms, end_ms=end_ms, text=text)

class TestTimelineGaps(unittest.TestCase):

    def test_empty_media_has_no_gaps(self):
        self.assertEqual(find_timeline_gaps(0, []), [])
        self.assertEqual(find_timeline_gaps(-1, []), [])

    def test_media_without_subtitles_is_one_gap(self):
        self.assertEqual([(g.start_ms, g.end_ms, g.duration_ms, g.previous_id, g.next_id) for g in find_timeline_gaps(10000, [])], [(0, 10000, 10000, None, None)])

    def test_first_internal_and_last_gaps_ignore_text(self):
        gaps = find_timeline_gaps(10000, [segment('a', 1000, 3000), segment('b', 5000, 8000, 'hi')])
        self.assertEqual([(g.start_ms, g.end_ms, g.previous_id, g.next_id) for g in gaps], [(0, 1000, None, 'a'), (3000, 5000, 'a', 'b'), (8000, 10000, 'b', None)])

    def test_overlap_union_uses_actual_nearest_boundary_segment(self):
        gaps = find_timeline_gaps(10000, [segment('long', 1000, 6000), segment('inside', 2000, 3000), segment('next', 7000, 8000)])
        self.assertEqual((gaps[1].start_ms, gaps[1].end_ms, gaps[1].previous_id, gaps[1].next_id), (6000, 7000, 'long', 'next'))

    def test_touching_ranges_and_one_ms_gap(self):
        gaps = find_timeline_gaps(2001, [segment('a', 0, 1000), segment('b', 1000, 2000)])
        self.assertEqual([(g.start_ms, g.end_ms) for g in gaps], [(2000, 2001)])

    def test_invalid_and_out_of_bounds_ranges_are_clamped(self):
        gaps = find_timeline_gaps(1000, [segment('before', -100, 100), segment('zero', 300, 300), segment('after', 900, 1200), segment('outside', 1100, 1300)])
        self.assertEqual([(g.start_ms, g.end_ms, g.previous_id, g.next_id) for g in gaps], [(100, 900, 'before', 'after')])

    def test_malformed_timing_does_not_block_valid_coverage(self):
        gaps = find_timeline_gaps(1000, [segment('bad', None, 300), segment('bad-text', 'x', 500), segment('valid', 300, 700)])
        self.assertEqual([(g.start_ms, g.end_ms) for g in gaps], [(0, 300), (700, 1000)])

class TestTimelineGapSelection(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_click_gap_shows_details_and_waveform_range_without_mutation(self):
        raw = [segment('a', 0, 1000, '')]
        timeline = TimelineWidget()
        timeline.load_project_data(3000, raw)
        track = timeline.container.track
        track.resize(300, 60)
        QTest.mouseClick(track, Qt.LeftButton, pos=track.rect().center())
        self.assertEqual((timeline.selected_gap.start_ms, timeline.selected_gap.end_ms), (1000, 3000))
        self.assertEqual(timeline.container.waveform._selected_range_ms, (1000, 3000))
        self.assertEqual(timeline.container.start_range_edit.text(), '00:00:01,000')
        self.assertEqual(timeline.container.end_range_edit.text(), '00:00:03,000')
        self.assertEqual(timeline.container.range_duration.text(), '00:00:02,000')
        self.assertTrue(timeline.container.generate_gap_button.isEnabled())
        self.assertEqual((raw[0].start_ms, raw[0].end_ms), (0, 1000))

    def test_reload_or_subtitle_click_clears_selected_gap(self):
        timeline = TimelineWidget()
        timeline.load_project_data(3000, [segment('a', 0, 1000)])
        track = timeline.container.track
        track.resize(300, 60)
        QTest.mouseClick(track, Qt.LeftButton, pos=track.rect().center())
        self.assertIsNotNone(timeline.selected_gap)
        QTest.mouseClick(track, Qt.LeftButton, pos=QPoint(50, 30))
        self.assertIsNone(timeline.selected_gap)
        QTest.mouseClick(track, Qt.LeftButton, pos=track.rect().center())
        timeline.load_project_data(3000, [segment('a', 0, 3000)])
        self.assertIsNone(timeline.selected_gap)
        self.assertIsNone(timeline.container.waveform._selected_range_ms)

    def test_one_ms_gap_marker_is_clickable_without_changing_timing(self):
        timeline = TimelineWidget()
        timeline.load_project_data(2001, [segment('a', 0, 2000)])
        track = timeline.container.track
        track.resize(201, 60)
        QTest.mouseClick(track, Qt.LeftButton, pos=QPoint(200, 2))
        self.assertEqual((timeline.selected_gap.start_ms, timeline.selected_gap.end_ms), (2000, 2001))

    def test_gap_details_remain_visible_at_compact_timeline_height(self):
        timeline = TimelineWidget()
        timeline.setMinimumHeight(160)
        timeline.resize(800, 160)
        timeline.load_project_data(3000, [])
        timeline.show()
        timeline.select_gap(timeline.container.track.gaps[0])
        self.app.processEvents()
        self.assertFalse(timeline.container.gap_row.visibleRegion().isEmpty())

    def test_gap_selection_clears_segment_selection_without_dirty_or_undo(self):
        timeline = TimelineWidget()
        provider = TimelineDataProvider()
        raw = [{'id': 'a', 'start_ms': 0, 'end_ms': 1000, 'text': ''}]
        provider.load_runtime_data(raw, 3000)
        before_selection = deepcopy(raw)
        timeline.load_project_data(3000, provider.get_all_segments())
        selection = SubtitleSelectionController()
        undo = UndoRedoManager()
        project = SimpleNamespace(mark_dirty=lambda: self.fail('gap selection dirtied project'))
        controller = TimelineController(project, timeline, provider, undo_manager=undo, selection_controller=selection)
        selection.select(0, 'a')
        timeline.select_gap(timeline.container.track.gaps[0])
        self.assertIsNone(selection.selected_segment_id)
        self.assertEqual(timeline.container.track.selected_ids, set())
        self.assertEqual(timeline.container.waveform._selected_range_ms, (1000, 3000))
        self.assertEqual(undo._undo_stack, [])
        self.assertEqual(raw, before_selection)


# ============================================================================
# Merged from: tests/timeline/test_timeline_selection_frame.py
# ============================================================================
import os
import unittest
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    import numpy as np
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from ui.player.waveform_view import WaveformView
    from core.subtitle.selection_controller import SelectionSource, SubtitleSelectionController
    from core.timeline.timeline_data_provider import TimelineDataProvider
    from core.timeline.timeline_controller import TimelineController
    from ui.theme import Theme
    from ui.SubEditor import SubtitleEditorWidget
    from ui.player.timeline_widget import TimelineWidget
except (ImportError, ModuleNotFoundError):
    np = None
    QColor = None
    QImage = None
    QApplication = None
    WaveformView = None
    SelectionSource = None
    SubtitleSelectionController = None
    TimelineDataProvider = None
    TimelineController = None
    Theme = None
    SubtitleEditorWidget = None
    TimelineWidget = None

@unittest.skipIf(QApplication is None, 'PySide6 is unavailable in bundled runtime')
class TestWaveformSelectionFrame(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.waveform = WaveformView()
        self.waveform.resize(1000, 100)
        self.waveform.set_data(np.zeros((1000, 2)), 10000)

    def test_selected_range_is_stored_in_milliseconds(self):
        self.waveform.set_selected_range(1000, 2500)
        self.assertEqual(self.waveform._selected_range_ms, (1000, 2500))

    def test_selected_range_geometry_uses_default_zoom(self):
        self.waveform.set_selected_range(1000, 2500)
        rect = self.waveform._selected_range_rect()
        self.assertEqual(self.waveform._ms_to_x(1000), 100)
        self.assertEqual(self.waveform._ms_to_x(2500), 250)
        self.assertEqual(rect.left(), 100)
        self.assertEqual(rect.width(), 150)

    def test_selected_range_geometry_reacts_to_zoom(self):
        self.waveform.set_selected_range(1000, 2500)
        self.waveform.set_zoom(200)
        rect = self.waveform._selected_range_rect()
        self.assertEqual(self.waveform._ms_to_x(1000), 200)
        self.assertEqual(self.waveform._ms_to_x(2500), 500)
        self.assertEqual(rect.left(), 200)
        self.assertEqual(rect.width(), 300)

    def test_invalid_range_is_cleared_and_clear_removes_rect(self):
        self.waveform.set_selected_range(1000, 2500)
        self.waveform.set_selected_range(5000, 5000)
        self.assertIsNone(self.waveform._selected_range_ms)
        self.assertIsNone(self.waveform._selected_range_rect())
        self.waveform.set_selected_range(1000, 2500)
        self.waveform.clear_selected_range()
        self.assertIsNone(self.waveform._selected_range_ms)
        self.assertIsNone(self.waveform._selected_range_rect())

    def test_selected_range_is_clamped_to_duration(self):
        self.waveform.set_selected_range(-100, 12000)
        self.assertEqual(self.waveform._selected_range_ms, (0, 10000))

    def test_timeline_scrollbar_has_expanded_horizontal_hit_area(self):
        timeline = TimelineWidget()
        self.assertIn('QScrollBar::handle:horizontal', timeline.styleSheet())
        self.assertIn('height: 14px', timeline.styleSheet())
        self.assertIn('min-width: 72px', timeline.styleSheet())

    def test_selected_range_is_painted_when_it_overlaps_viewport(self):
        self.waveform.set_selected_range(1000, 2500)
        image = QImage(1000, 100, QImage.Format_ARGB32)
        image.fill(QColor('#000000'))
        self.waveform.render(image)
        cyan = QColor(Theme.CYAN)
        cyan_pixels = 0
        for x in range(image.width()):
            for y in range(image.height()):
                pixel = QColor(image.pixel(x, y))
                if pixel.red() == cyan.red() and pixel.green() == cyan.green() and (pixel.blue() == cyan.blue()):
                    cyan_pixels += 1
        self.assertGreater(cyan_pixels, 0)

class _FakeTrack:

    def __init__(self, segments):
        self.segments = segments
        self.selected_ids = set()
        self.selection_calls = []

    def set_selection(self, selected_ids):
        self.selected_ids = set(selected_ids)
        self.selection_calls.append(set(selected_ids))

    def update(self):
        pass

class _FakeWaveform:

    def __init__(self):
        self.selected_range = None
        self.clear_calls = 0

    def set_selected_range(self, start_ms, end_ms):
        self.selected_range = (start_ms, end_ms)

    def clear_selected_range(self):
        self.selected_range = None
        self.clear_calls += 1

class _FakeTimeline:

    def __init__(self, segments):
        self.container = SimpleNamespace(track=_FakeTrack(segments), waveform=_FakeWaveform())
        self.centered_times = []

    def center_on_time(self, time_ms):
        self.centered_times.append(time_ms)

@unittest.skipIf(TimelineController is None, 'TimelineController dependencies are unavailable')
class TestTimelineControllerSelectionFrame(unittest.TestCase):

    def setUp(self):
        self.segment = SimpleNamespace(segment_id='seg-1', start_ms=1000, end_ms=2500)
        self.ui = _FakeTimeline([self.segment])
        self.controller = TimelineController.__new__(TimelineController)
        self.controller.ui = self.ui

    def test_editor_selection_syncs_track_waveform_and_centers_midpoint(self):
        self.controller.sync_selection(0, 'seg-1', SelectionSource.EDITOR)
        self.assertEqual(self.ui.container.track.selected_ids, {'seg-1'})
        self.assertEqual(self.ui.container.waveform.selected_range, (1000, 2500))
        self.assertEqual(self.ui.centered_times, [1750])

    def test_playback_selection_updates_waveform_without_editor_centering(self):
        self.controller.sync_selection(0, 'seg-1', SelectionSource.PLAYBACK)
        self.assertEqual(self.ui.container.waveform.selected_range, (1000, 2500))
        self.assertEqual(self.ui.centered_times, [])

    def test_invalid_selection_clears_track_and_waveform(self):
        self.controller.sync_selection(0, 'seg-1', SelectionSource.EDITOR)
        self.controller.sync_selection(-1, None, SelectionSource.PROGRAMMATIC)
        self.assertEqual(self.ui.container.track.selected_ids, set())
        self.assertIsNone(self.ui.container.waveform.selected_range)
        self.assertEqual(self.ui.container.waveform.clear_calls, 1)

@unittest.skipIf(TimelineWidget is None or SubtitleEditorWidget is None, 'Timeline UI dependencies are unavailable')
class TestTimelineProductionSelectionBoundary(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_editor_segments_refresh_stale_timeline_before_selection(self):
        timeline = TimelineWidget()
        timeline.load_project_data(10000, [], np.zeros((1000, 2)))
        provider = TimelineDataProvider()
        controller = TimelineController.__new__(TimelineController)
        controller.ui = timeline
        controller.data_provider = provider
        editor = SubtitleEditorWidget()
        editor.live_edit_applied.connect(lambda *_: controller.sync_from_editor_segments(editor.all_segments))
        editor.all_segments = [{'id': 'seg-1', 'start': 1000, 'end': 2500, 'start_ms': 1000, 'end_ms': 2500, 'text': 'Hello'}]
        editor.render_page()
        self.assertEqual(len(provider.get_all_segments()), 1)
        self.assertEqual(len(timeline.container.track.segments), 1)
        controller.sync_selection(0, 'seg-1', SelectionSource.EDITOR)
        self.assertEqual(timeline.container.track.selected_ids, {'seg-1'})
        self.assertEqual(timeline.container.waveform._selected_range_ms, (1000, 2500))

    def test_stale_cached_timing_drives_real_selection_range_and_center(self):
        timeline = TimelineWidget()
        timeline.load_project_data(900000, [], np.zeros((1000, 2)))
        provider = TimelineDataProvider()
        controller = TimelineController.__new__(TimelineController)
        controller.ui = timeline
        controller.data_provider = provider
        controller.selection_controller = None
        editor_segments = [{'id': 'seg-85', 'start': '00:06:43,062', 'end': '00:06:50,422', 'start_ms': 0, 'end_ms': 0, 'text': '...'}]
        controller.sync_from_editor_segments(editor_segments)
        centered_times = []
        timeline.center_on_time = centered_times.append
        controller.sync_selection(0, 'seg-85', SelectionSource.EDITOR)
        self.assertEqual(timeline.container.waveform._selected_range_ms, (403062, 410422))
        self.assertEqual(centered_times, [406742])

    def test_repeated_editor_activation_centers_after_playback_selection(self):
        segment = SimpleNamespace(segment_id='seg-1', start_ms=1000, end_ms=2500)
        timeline = _FakeTimeline([segment])
        controller = TimelineController.__new__(TimelineController)
        controller.ui = timeline
        selection_controller = SubtitleSelectionController()
        selection_controller.selection_changed.connect(controller.sync_selection)
        selection_controller.editor_activation_requested.connect(controller.sync_editor_activation)
        selection_controller.select(0, 'seg-1', SelectionSource.PLAYBACK)
        selection_controller.request_editor_activation(0, 'seg-1')
        selection_controller.select(0, 'seg-1', SelectionSource.EDITOR)
        self.assertEqual(timeline.centered_times, [1750])
