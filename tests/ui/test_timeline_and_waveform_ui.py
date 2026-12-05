# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/ui/test_jog_audio_micro_scrubbing.py
# ============================================================================
import os
import unittest
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import numpy as np
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from core.media.jog_audio_engine import JogAudioEngine
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.player.timeline_widget import TimelineWidget
app = QApplication.instance() or QApplication([])

class TestJogAudioMicroScrubbing(unittest.TestCase):

    def setUp(self):
        self.engine = JogAudioEngine(sample_rate=8000)
        self.raw_samples = (np.sin(np.linspace(0, 100 * np.pi, 40000)) * 10000).astype(np.int16)
        self.engine.load_pcm_data(self.raw_samples, sample_rate=8000)

    def tearDown(self):
        self.engine.stop()

    def test_extract_slice_calculates_correct_bounds(self):
        """40ms tại mốc 1000ms = [980ms, 1020ms] -> 320 mẫu (640 bytes)."""
        raw_bytes = self.engine.extract_slice(center_ms=1000, duration_ms=40)
        self.assertEqual(len(raw_bytes), 320 * 2)

    def test_extract_slice_clamps_at_zero_and_eof(self):
        """Mốc 0ms được kẹp từ 0 đến 20ms (160 mẫu)."""
        raw_bytes_zero = self.engine.extract_slice(center_ms=0, duration_ms=40)
        self.assertEqual(len(raw_bytes_zero), 160 * 2)
        raw_bytes_eof = self.engine.extract_slice(center_ms=10000, duration_ms=40)
        self.assertEqual(raw_bytes_eof, b'')
        self.engine.load_pcm_data(None)
        self.assertEqual(self.engine.extract_slice(1000, 40), b'')

    def test_play_slice_and_stop_lifecycle(self):
        """play_slice kích hoạt phát, stop() dừng ngay lập tức."""
        success = self.engine.play_slice(center_ms=1000, duration_ms=40)
        self.assertTrue(success)
        self.assertTrue(self.engine.is_playing)
        self.engine.stop()
        self.assertFalse(self.engine.is_playing)

    def test_stop_executes_within_ten_milliseconds(self):
        """Cơ chế ngắt an toàn phải hoàn tất trong < 10ms."""
        self.engine.play_slice(center_ms=1000, duration_ms=40)
        t0 = time.perf_counter()
        self.engine.stop()
        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0
        self.assertLess(elapsed_ms, 10.0)

    def test_legacy_wmv_pts_exception_shield(self):
        """Khi trích xuất slice gặp lỗi PTS / buffer hỏng, engine nuốt lỗi im lặng và trả về False."""
        with patch.object(self.engine, 'extract_slice', side_effect=RuntimeError('asf_read_pts failed')):
            success = self.engine.play_slice(center_ms=500, duration_ms=40)
            self.assertFalse(success)
            self.assertFalse(self.engine.is_playing)

class TestJogAudioTimelineIntegration(unittest.TestCase):

    def setUp(self):
        self.timeline = TimelineWidget()
        self.provider = TimelineDataProvider()
        self.rows = [{'id': 's1', 'stt': '1', 'start_ms': 1000, 'end_ms': 3000, 'text': 'one', 'status': 'generated'}]
        self.provider.load_runtime_data(self.rows, 10000)
        self.timeline.load_project_data(10000, self.provider.get_all_segments())
        self.undo = GlobalUndoManager()
        self.selection = SubtitleSelectionController()
        self.project = SimpleNamespace(current_project=SimpleNamespace(state=SimpleNamespace(active_artifact_id='sub')), artifact_store=SimpleNamespace(get=lambda _id: None), mark_dirty=lambda: None)
        self.controller = TimelineController(self.project, self.timeline, self.provider, self.undo, self.selection)
        self.timeline.show()

    def tearDown(self):
        self.undo.undo_stack.cleanChanged.disconnect()
        self.timeline.close()
        self.timeline.deleteLater()

    def test_timeline_widget_has_jog_engine(self):
        """TimelineWidget phải sở hữu thuộc tính jog_engine."""
        self.assertTrue(hasattr(self.timeline, 'jog_engine'))
        self.assertIsInstance(self.timeline.jog_engine, JogAudioEngine)

    def test_alt_drag_on_waveform_calls_jog_play_slice(self):
        """Kéo chuột kèm giữ Alt trên Waveform kích hoạt jog_engine.play_slice."""
        self.timeline.jog_engine.play_slice = MagicMock()
        ruler = self.timeline.container.ruler
        move_event = QMouseEvent(QEvent.MouseMove, QPointF(200, 10), Qt.LeftButton, Qt.LeftButton, Qt.AltModifier)
        self.controller.eventFilter(ruler, move_event)
        self.timeline.jog_engine.play_slice.assert_called()

    def test_mouse_release_calls_jog_stop(self):
        """Nhả chuột trái kích hoạt jog_engine.stop()."""
        self.timeline.jog_engine.stop = MagicMock()
        ruler = self.timeline.container.ruler
        release_event = QMouseEvent(QEvent.MouseButtonRelease, QPointF(200, 10), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        self.controller.eventFilter(ruler, release_event)
        self.timeline.jog_engine.stop.assert_called()

    def test_alt_key_release_calls_jog_stop(self):
        """Thả phím Alt kích hoạt jog_engine.stop()."""
        self.timeline.jog_engine.stop = MagicMock()
        ruler = self.timeline.container.ruler
        key_event = QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier)
        self.controller.eventFilter(ruler, key_event)
        self.timeline.jog_engine.stop.assert_called()


# ============================================================================
# Merged from: tests/ui/test_mainwindow_spotlight_and_vad_integration.py
# ============================================================================
import os
import pytest
import numpy as np
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent, QColor
from PySide6.QtWidgets import QApplication, QWidget
from ui.widgets.liquid_theme_engine import GlobalSpotlightOverlay
from core.timeline.waveform_service import WaveformService
from core.timeline.gaps import find_timeline_gaps

class DummySegmentWrapper:
    """Giả lập đối tượng wrapper không có method .get() như TimelineSegmentWrapper"""

    def __init__(self, start_ms, end_ms, segment_id='seg_1'):
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.segment_id = segment_id

def test_defect_feat_006_global_spotlight_overlay_attributes(qapp):
    """Kiểm tra overlay có đúng các thuộc tính xuyên thấu chuột và cờ nền trong suốt"""
    overlay = GlobalSpotlightOverlay()
    assert overlay.testAttribute(Qt.WA_TransparentForMouseEvents) is True
    assert overlay.testAttribute(Qt.WA_NoSystemBackground) is True
    assert overlay.testAttribute(Qt.WA_TranslucentBackground) is True
    assert overlay.focusPolicy() == Qt.NoFocus
    assert overlay.radius == 120
    assert overlay.spotlight_color == QColor(56, 189, 248, 25)
    overlay.update_cursor_pos(QPoint(150, 200))
    assert overlay.cursor_pos == QPoint(150, 200)
    overlay.clear_cursor_pos()
    assert overlay.cursor_pos is None

def test_defect_feat_006_spotlight_integrated_in_mainwindow(qapp, tmp_path):
    """Kiểm tra MainWindow đã tích hợp GlobalSpotlightOverlay và đồng bộ qua eventFilter"""
    from ui.Gui import MainWindow
    from tests.e2e.conftest import MockProjectService
    win = MainWindow(project_service=MockProjectService(str(tmp_path)))
    win.resize(1000, 700)
    win.show()
    assert hasattr(win, 'spotlight_overlay')
    assert isinstance(win.spotlight_overlay, GlobalSpotlightOverlay)
    assert win.spotlight_overlay.isVisible()
    mouse_event = QMouseEvent(QEvent.MouseMove, QPointF(200, 300), QPointF(200, 300), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    win.eventFilter(win, mouse_event)
    assert win.spotlight_overlay.cursor_pos is not None
    leave_event = QEvent(QEvent.Leave)
    win.eventFilter(win, leave_event)
    assert win.spotlight_overlay.cursor_pos is None
    win.switch_page(8)
    assert win.spotlight_overlay.isVisible()
    win.close()

def test_defect_feat_003_waveform_service_polymorphic_input():
    """Kiểm tra WaveformService.build_vad_density_from_intervals hỗ trợ cả dict, wrapper object và string timecodes"""
    duration_ms = 10000
    dict_intervals = [{'start_ms': 1000, 'end_ms': 3000}, {'start': 5000, 'end': 7000}]
    vad_dict = WaveformService.build_vad_density_from_intervals(duration_ms, dict_intervals)
    assert isinstance(vad_dict, np.ndarray)
    assert len(vad_dict) == 1000
    assert vad_dict[200] >= 0.85
    obj_intervals = [DummySegmentWrapper(1000, 3000), DummySegmentWrapper(5000, 7000)]
    vad_obj = WaveformService.build_vad_density_from_intervals(duration_ms, obj_intervals)
    assert isinstance(vad_obj, np.ndarray)
    assert vad_obj[200] >= 0.85
    assert vad_obj[400] <= 0.15
    str_intervals = [{'start': '00:00:01,000', 'end': '00:00:03,000'}]
    vad_str = WaveformService.build_vad_density_from_intervals(duration_ms, str_intervals)
    assert isinstance(vad_str, np.ndarray)
    assert vad_str[200] >= 0.85
    vad_empty = WaveformService.build_vad_density_from_intervals(duration_ms, [])
    assert isinstance(vad_empty, np.ndarray)
    assert np.all(vad_empty == 0.1)

def test_defect_feat_003_gaps_polymorphic_input():
    """Kiểm tra find_timeline_gaps hỗ trợ cả dict và wrapper object"""
    duration_ms = 5000
    dict_segs = [{'start_ms': 1000, 'end_ms': 2000, 'segment_id': 's1'}]
    gaps_dict = find_timeline_gaps(duration_ms, dict_segs)
    assert len(gaps_dict) == 2
    assert gaps_dict[0].start_ms == 0 and gaps_dict[0].end_ms == 1000
    assert gaps_dict[1].start_ms == 2000 and gaps_dict[1].end_ms == 5000
    obj_segs = [DummySegmentWrapper(1000, 2000, 's1')]
    gaps_obj = find_timeline_gaps(duration_ms, obj_segs)
    assert len(gaps_obj) == 2
    assert gaps_obj[0].start_ms == 0 and gaps_obj[0].end_ms == 1000
    assert gaps_obj[1].start_ms == 2000 and gaps_obj[1].end_ms == 5000

def test_defect_feat_003_timeline_widget_auto_derives_vad(qapp):
    """Kiểm tra TimelineWidget.load_project_data tự động suy biến VAD khi caller truyền vad_data=None"""
    from ui.player.timeline_widget import TimelineWidget
    widget = TimelineWidget()
    duration_ms = 5000
    segs = [DummySegmentWrapper(1000, 3000)]
    peaks = np.zeros((500, 2), dtype=np.float32)
    widget.load_project_data(duration_ms, segs, peaks_normalized=peaks, vad_data=None)
    waveform = widget.container.waveform
    assert waveform.vad_data is not None
    assert len(waveform.vad_data) == 500
    color_speech = waveform.get_heatmap_color(0.0, 0.5, speech_prob=waveform.vad_data[200])
    assert color_speech.name().upper() == '#2DD4BF'
    color_silence = waveform.get_heatmap_color(0.0, 0.5, speech_prob=waveform.vad_data[50])
    assert color_silence.name().upper() == '#334155'

def test_defect_feat_003_mainwindow_waveform_ready_slot_integration(qapp, tmp_path):
    """Kiểm tra luồng _on_waveform_ready_slot nạp đầy đủ 3 phân tầng VAD cho waveform"""
    from ui.Gui import MainWindow
    from tests.e2e.conftest import MockProjectService
    win = MainWindow(project_service=MockProjectService(str(tmp_path)))
    duration_ms = 4000
    peaks = np.zeros((400, 2), dtype=np.float32)
    win.sub_editor.all_segments = [{'start_ms': 1000, 'end_ms': 2500, 'text': 'Segment 1'}]
    video_path = str(tmp_path / 'test.mp4')
    win.queue_mgr.active_vid = video_path
    win._on_waveform_ready_slot(video_path, duration_ms, peaks)
    waveform = win.timeline_widget.container.waveform
    assert waveform.vad_data is not None
    prob_speech = waveform.vad_data[150]
    assert prob_speech >= 0.65
    assert waveform.get_heatmap_color(0.0, 0.5, speech_prob=prob_speech).name().upper() == '#2DD4BF'
    win.close()


# ============================================================================
# Merged from: tests/ui/test_manual_timing_creation.py
# ============================================================================
import pytest
from unittest.mock import MagicMock
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit
from ui.Gui import MainWindow
from core.asr.generation_range import GenerationRangeStatus

@pytest.fixture(scope='session')
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app

@pytest.fixture
def app_window(qapp):
    win = MainWindow()
    win.show()
    qapp.processEvents()
    yield win
    try:
        if hasattr(win, 'video_player') and hasattr(win.video_player, 'cleanup'):
            win.video_player.cleanup()
    except Exception:
        pass
    try:
        qapp.removeEventFilter(win)
    except Exception:
        pass
    win.close()
    win.deleteLater()
    qapp.processEvents()

def test_manual_timing_at_playhead_advances_and_supports_undo_redo(app_window, qapp):
    """Workflow 1: Clicking btn_add_manual_timing adds segment at playhead,
    advances after an existing segment if parked inside one, updates SubEditor & TimelineTrack,
    and supports undo/redo."""
    win = app_window
    win.timeline_widget.duration_ms = 20000
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:04,000', 'start_ms': 1000, 'end_ms': 4000, 'text': 'Hello world', 'style_preset': 'normal'}
    win.sub_editor.all_segments = [seg1]
    win.timeline_controller.sync_from_editor_segments(win.sub_editor.all_segments)
    win.sub_editor.render_page()
    win._get_current_playhead_ms = MagicMock(return_value=2000)
    win._get_current_video_duration_ms = MagicMock(return_value=20000)
    win.btn_add_manual_timing.click()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 2
    added = win.sub_editor.all_segments[1]
    assert added['start'] == '00:00:04,000'
    assert added['end'] == '00:00:06,000'
    assert added['start_ms'] == 4000
    assert added['end_ms'] == 6000
    track_segs = win.timeline_widget.container.track.segments
    assert len(track_segs) == 2
    assert track_segs[1].start_ms == 4000
    assert track_segs[1].end_ms == 6000
    win.undo_manager.undo()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 1
    win.undo_manager.redo()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 2
    assert win.sub_editor.all_segments[1]['start'] == '00:00:04,000'
    assert win.sub_editor.all_segments[1]['end'] == '00:00:06,000'

def test_manual_timing_gap_range_creation(app_window, qapp):
    """Workflow 2: Selecting a Gap / range enables create_manual_gap_button,
    and clicking it creates the exact segment [start_ms, end_ms] in chronological order."""
    win = app_window
    win.timeline_widget.duration_ms = 20000
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Start', 'style_preset': 'normal'}
    seg2 = {'id': 'seg2', 'stt': '2', 'start': '00:00:07,000', 'end': '00:00:09,000', 'start_ms': 7000, 'end_ms': 9000, 'text': 'End', 'style_preset': 'normal'}
    win.sub_editor.all_segments = [seg1, seg2]
    win.timeline_data_provider.load_runtime_data(win.sub_editor.all_segments, 20000)
    win.timeline_widget.load_project_data(20000, win.timeline_data_provider.get_all_segments())
    win.timeline_controller.sync_from_editor_segments(win.sub_editor.all_segments)
    win.sub_editor.render_page()
    gaps = win.timeline_widget.container.track.gaps
    target_gap = next((g for g in gaps if g.start_ms == 3000 and g.end_ms == 7000), None)
    assert target_gap is not None
    win.timeline_widget.select_gap(target_gap)
    qapp.processEvents()
    assert win.timeline_widget.range_validation.status == GenerationRangeStatus.VALID
    assert win.timeline_widget.container.create_manual_gap_button.isEnabled() is True
    win.timeline_widget.container.create_manual_gap_button.click()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 3
    new_seg = win.sub_editor.all_segments[1]
    assert new_seg['start'] == '00:00:03,000'
    assert new_seg['end'] == '00:00:07,000'
    assert new_seg['start_ms'] == 3000
    assert new_seg['end_ms'] == 7000
    assert win.timeline_widget.generation_range is None
    assert len(win.timeline_widget.container.track.segments) == 3


def test_parse_timecode_ms_accepts_flexible_formats_and_rejects_invalid():
    from core.asr.generation_range import parse_timecode_ms
    assert parse_timecode_ms('00:01:23,500') == 83500
    assert parse_timecode_ms('00:01:23.5') == 83500
    assert parse_timecode_ms('0:01:23') == 83000
    assert parse_timecode_ms('01:23,250') == 83250
    assert parse_timecode_ms('01:23.5') == 83500
    assert parse_timecode_ms('01:23') == 83000
    assert parse_timecode_ms('12.5') == 12500
    assert parse_timecode_ms('12,05') == 12050
    assert parse_timecode_ms('10') == 10000
    for bad in ('', '   ', '10 seconds', '00:60:00,000', '00:00:60,000', '60:00', '-5'):
        with pytest.raises(ValueError):
            parse_timecode_ms(bad)


def test_direct_start_end_manual_timing_without_selecting_gap(app_window, qapp):
    """Entering Start and End directly on the Timeline bar (without clicking a gap first)
    enables live preview/button and creates the corresponding timing on Enter or click."""
    win = app_window
    win.sub_editor.all_segments = []
    win.timeline_data_provider.load_runtime_data([], 60000)
    win.timeline_widget.load_project_data(60000, [])
    win.timeline_controller.sync_from_editor_segments([])
    qapp.processEvents()

    tl = win.timeline_widget
    # Bar is visible immediately after media loads
    assert not tl.gap_row.isHidden()
    assert not tl.container.start_range_edit.isReadOnly()
    assert not tl.container.end_range_edit.isReadOnly()

    # Live typing in short MM:SS / seconds format enables button without leaving focus
    tl.container.start_range_edit.setText('00:05.5')
    tl.container.start_range_edit.textEdited.emit('00:05.5')
    assert tl.container.create_manual_gap_button.isEnabled() is False

    tl.container.end_range_edit.setText('9.25')
    tl.container.end_range_edit.textEdited.emit('9.25')
    assert tl.range_validation.status == GenerationRangeStatus.VALID
    assert tl.container.create_manual_gap_button.isEnabled() is True
    assert tl.container.waveform._selected_range_ms == (5500, 9250)

    # Pressing Enter on End creates the exact timing immediately
    tl.container.end_range_edit.returnPressed.emit()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 1
    seg = win.sub_editor.all_segments[0]
    assert seg['start_ms'] == 5500
    assert seg['end_ms'] == 9250
    assert seg['start'] == '00:00:05,500'
    assert seg['end'] == '00:00:09,250'

    # Even when the newly created segment is focused (readOnly=True), clicking
    # create_manual_gap_button switches straight into manual Start/End input mode
    tl.container.track.set_selection({seg['id']})
    tl.refresh_segment_focus()
    assert tl.container.start_range_edit.isReadOnly() is True
    assert tl.container.create_manual_gap_button.isEnabled() is True

    tl.container.create_manual_gap_button.click()
    qapp.processEvents()
    assert tl.container.start_range_edit.isReadOnly() is False
    assert tl.container.end_range_edit.isReadOnly() is False

    tl.container.start_range_edit.setText('00:12')
    tl.container.start_range_edit.textEdited.emit('00:12')
    tl.container.end_range_edit.setText('00:15,500')
    tl.container.end_range_edit.textEdited.emit('00:15,500')
    tl.container.create_manual_gap_button.click()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 2
    assert win.sub_editor.all_segments[1]['start_ms'] == 12000
    assert win.sub_editor.all_segments[1]['end_ms'] == 15500

def test_live_tap_to_time_mark_in_and_mark_out(app_window, qapp):
    """Workflow 3: Calling _on_manual_mark_in() at 10000ms and _on_manual_mark_out()
    at 12500ms creates a manual segment [00:00:10,000 -> 00:00:12,500]."""
    win = app_window
    win.timeline_widget.duration_ms = 30000
    win.sub_editor.all_segments = []
    win.timeline_controller.sync_from_editor_segments([])
    win._get_current_playhead_ms = MagicMock(return_value=10000)
    win._on_manual_mark_in()
    assert win._manual_mark_in_ms == 10000
    assert win.timeline_widget.container.waveform._selected_range_ms == (10000, 10250)
    win._get_current_playhead_ms = MagicMock(return_value=12500)
    win._on_manual_mark_out()
    qapp.processEvents()
    assert win._manual_mark_in_ms is None
    assert win.timeline_widget.container.waveform._selected_range_ms == (10000, 12500)
    assert len(win.sub_editor.all_segments) == 1
    created = win.sub_editor.all_segments[0]
    assert created['start'] == '00:00:10,000'
    assert created['end'] == '00:00:12,500'
    assert created['start_ms'] == 10000
    assert created['end_ms'] == 12500

def test_focus_guard_on_mark_in_out(app_window, qapp):
    """Focus guard: When focus is inside a QLineEdit or QTextEdit,
    mark in and mark out do not intercept characters."""
    win = app_window
    line_edit = QLineEdit(win)
    win.setCentralWidget(line_edit)
    line_edit.setFocus()
    qapp.processEvents()
    assert isinstance(QApplication.focusWidget(), QLineEdit)
    win._manual_mark_in_ms = None
    win._get_current_playhead_ms = MagicMock(return_value=5000)
    win._on_manual_mark_in()
    assert win._manual_mark_in_ms is None
    win._manual_mark_in_ms = 5000
    win._on_manual_mark_out()
    assert win._manual_mark_in_ms == 5000

def test_empty_sub_editor_add_timing_creates_canonical_srt_strings(app_window, qapp):
    """Adding timing when editor is empty produces valid SRT formatted strings."""
    win = app_window
    win.sub_editor.all_segments = []
    win._get_current_playhead_ms = MagicMock(return_value=500)
    win._get_current_video_duration_ms = MagicMock(return_value=30000)
    idx = win.sub_editor.trigger_add(500, 30000)
    assert idx == 0
    assert len(win.sub_editor.all_segments) == 1
    seg = win.sub_editor.all_segments[0]
    assert seg['start'] == '00:00:00,500'
    assert seg['end'] == '00:00:02,500'
    assert isinstance(seg['start'], str)
    assert isinstance(seg['end'], str)


# ============================================================================
# Merged from: tests/ui/test_project_open_merge_timeline_fixes.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from core.subtitle_controller import SubtitleController
from core.subtitle.merge_command import MergeCommand
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController
from ui.SubEditor import SubtitleEditorWidget
from ui.widgets.animated_stack import AnimatedStack

class TestProjectOpenMergeAndTimelineFixes(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_subtitle_controller_loads_non_utf8_byte_0xf3_without_error(self):
        ctrl = SubtitleController()
        with tempfile.TemporaryDirectory() as tmp:
            srt_path = os.path.join(tmp, 'legacy_cp1252.srt')
            payload = ('1\n00:00:01,000 --> 00:00:03,000\nAdiós amigo mio ' + 'x' * 20 + 'ó\n\n').encode('cp1252')
            with open(srt_path, 'wb') as f:
                f.write(payload)
            ctrl.load_srt(srt_path)
            self.assertEqual(len(ctrl.subtitles), 1)
            self.assertIn('Adiós', ctrl.subtitles[0][2])

    def test_merge_selected_rows_1_and_2_even_when_row_2_focused(self):
        undo_mgr = GlobalUndoManager()
        sel_ctrl = SubtitleSelectionController()
        editor = SubtitleEditorWidget()
        editor.undo_manager = undo_mgr
        editor.selection_controller = sel_ctrl
        undo_mgr.state_changed.connect(editor.render_page)
        editor.all_segments = [{'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:02,000', 'start_ms': 1000, 'end_ms': 2000, 'text': 'Mot'}, {'id': 's2', 'stt': '2', 'start': '00:00:02,200', 'end': '00:00:03,000', 'start_ms': 2200, 'end_ms': 3000, 'text': 'Hai'}, {'id': 's3', 'stt': '3', 'start': '00:00:03,500', 'end': '00:00:05,000', 'start_ms': 3500, 'end_ms': 5000, 'text': 'Ba'}]
        editor.render_page()
        sel_model = editor.table.selectionModel()
        sel_model.select(editor.table.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        sel_model.select(editor.table.model().index(1, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        editor.current_index = 1
        editor.trigger_merge()
        self.assertEqual(len(editor.all_segments), 2)
        self.assertEqual(editor.all_segments[0]['text'], 'Mot Hai')
        self.assertEqual(editor.all_segments[0]['end'], '00:00:03,000')
        self.assertEqual(editor.all_segments[1]['text'], 'Ba')
        undo_mgr.undo()
        self.assertEqual(len(editor.all_segments), 3)
        self.assertEqual([s['text'] for s in editor.all_segments], ['Mot', 'Hai', 'Ba'])
        editor.deleteLater()

    def test_merge_three_contiguous_rows_and_reject_non_contiguous(self):
        undo_mgr = GlobalUndoManager()
        editor = SubtitleEditorWidget()
        editor.undo_manager = undo_mgr
        undo_mgr.state_changed.connect(editor.render_page)
        editor.all_segments = [{'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:02,000', 'text': 'A'}, {'id': 's2', 'stt': '2', 'start': '00:00:02,100', 'end': '00:00:03,000', 'text': 'B'}, {'id': 's3', 'stt': '3', 'start': '00:00:03,100', 'end': '00:00:04,000', 'text': 'C'}]
        editor.render_page()
        sel_model = editor.table.selectionModel()
        sel_model.select(editor.table.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        sel_model.select(editor.table.model().index(2, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        editor.trigger_merge()
        self.assertEqual(len(editor.all_segments), 3)
        sel_model.select(editor.table.model().index(1, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        editor.trigger_merge()
        self.assertEqual(len(editor.all_segments), 1)
        self.assertEqual(editor.all_segments[0]['text'], 'A B C')
        self.assertEqual(editor.all_segments[0]['end'], '00:00:04,000')
        undo_mgr.undo()
        self.assertEqual([s['text'] for s in editor.all_segments], ['A', 'B', 'C'])
        editor.deleteLater()

    def test_animated_stack_disables_opacity_effect_when_idle(self):
        stack = AnimatedStack()
        p0 = QWidget()
        p1 = QWidget()
        stack.addWidget(p0)
        stack.addWidget(p1)
        stack.resize(300, 200)
        stack.show()
        self.app.processEvents()
        self.assertFalse(p0.graphicsEffect().isEnabled())
        self.assertFalse(p1.graphicsEffect().isEnabled())
        stack.setCurrentIndex(1, duration=0)
        self.assertIs(stack.currentWidget(), p1)
        self.assertTrue(p1.isVisible())
        self.assertFalse(p0.isVisible())
        self.assertFalse(p1.graphicsEffect().isEnabled())
        self.assertFalse(p0.graphicsEffect().isEnabled())
        stack.close()

    def test_mainwindow_timeline_multi_select_shift_ctrl_marquee_and_draft_load(self):
        from ui.Gui import MainWindow
        win = MainWindow()
        try:
            segs = [{'id': 'seg-1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'One'}, {'id': 'seg-2', 'stt': '2', 'start': '00:00:04,000', 'end': '00:00:06,000', 'start_ms': 4000, 'end_ms': 6000, 'text': 'Two'}, {'id': 'seg-3', 'stt': '3', 'start': '00:00:07,000', 'end': '00:00:09,000', 'start_ms': 7000, 'end_ms': 9000, 'text': 'Three'}]
            win.sub_editor.all_segments = segs
            win.sub_editor.render_page()
            win.timeline_data_provider.load_runtime_data(segs, 12000)
            win.timeline_widget.load_project_data(12000, win.timeline_data_provider.get_all_segments())
            win.timeline_widget.resize(1200, 220)
            win.show()
            self.app.processEvents()
            track = win.timeline_widget.container.track
            x1 = track._ms_to_x(2000)
            x2 = track._ms_to_x(5000)
            x3 = track._ms_to_x(8000)
            QTest.mouseClick(track, Qt.LeftButton, Qt.NoModifier, QPoint(x1, 20))
            self.assertEqual(track.selected_ids, {'seg-1'})
            QTest.mouseClick(track, Qt.LeftButton, Qt.ControlModifier, QPoint(x2, 20))
            self.assertEqual(track.selected_ids, {'seg-1', 'seg-2'})
            self.assertEqual(win.sub_editor._get_selected_source_indices(), [0, 1])
            QTest.mouseClick(track, Qt.LeftButton, Qt.NoModifier, QPoint(x1, 20))
            QTest.mouseClick(track, Qt.LeftButton, Qt.ShiftModifier, QPoint(x3, 20))
            self.assertEqual(track.selected_ids, {'seg-1', 'seg-2', 'seg-3'})
            self.assertEqual(win.sub_editor._get_selected_source_indices(), [0, 1, 2])
            x_empty_start = track._ms_to_x(200)
            x_drag_end = track._ms_to_x(5500)
            QTest.mousePress(track, Qt.LeftButton, Qt.NoModifier, QPoint(x_empty_start, 20))
            QTest.mouseMove(track, QPoint(x_drag_end, 20))
            QTest.mouseRelease(track, Qt.LeftButton, Qt.NoModifier, QPoint(x_drag_end, 20))
            self.assertEqual(track.selected_ids, {'seg-1', 'seg-2'})
            self.assertEqual(win.sub_editor._get_selected_source_indices(), [0, 1])
            with tempfile.TemporaryDirectory() as tmp:
                vid_path = os.path.join(tmp, 'demo_video.mp4')
                draft_path = os.path.join(tmp, 'demo_video.ai-subtitle-draft')
                with open(vid_path, 'wb') as vf:
                    vf.write(b'fake')
                with open(draft_path, 'w', encoding='utf-8') as df:
                    df.write('{"segments": [{"id": "d1", "stt": "1", "start": "00:00:00,000", "end": "00:00:01,000", "start_ms": 0, "end_ms": 1000, "text": "Hi"}]}')
                win.queue_mgr.add_video(vid_path)
                with patch('ui.toast.Toast.show_info'):
                    ok = win._load_draft_from_center(draft_path, silent=True)
                self.assertTrue(ok)
                self.assertEqual(win.stack.currentIndex(), 1)
                self.assertEqual(win.lbl_page_title.text(), 'Studio Workspace')
        finally:
            win.close()
            win.deleteLater()

    def test_media_file_rejected_by_subtitle_loaders(self):
        with tempfile.TemporaryDirectory() as tmp:
            mp4_path = os.path.join(tmp, 'rendered_hardsub.mp4')
            with open(mp4_path, 'wb') as f:
                f.write(b'\x00\x00\x00\x18ftypmp42\xf3\xff\xfe' * 100)
            ctrl = SubtitleController()
            ctrl.load_srt(mp4_path)
            self.assertEqual(ctrl.subtitles, [])
            editor = SubtitleEditorWidget()
            editor.all_segments = [{'id': '1', 'stt': '1', 'start': '00:00:00,000', 'end': '00:00:01,000', 'text': 'Keep'}]
            editor.load_srt_file(mp4_path)
            self.assertEqual(len(editor.all_segments), 1)
            editor.deleteLater()

    def test_hardsub_artifact_does_not_overwrite_active_artifact_and_workspace_recovers_draft(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from core.project.artifact import Artifact
        from core.project.artifact_store import ArtifactStore
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.workspace_service import WorkspaceService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as tmp:
            draft_path = os.path.join(tmp, 'demo.ai-subtitle-draft')
            hardsub_path = os.path.join(tmp, 'demo_hardsub.mp4')
            with open(draft_path, 'w', encoding='utf-8') as f:
                f.write('{"segments": [{"id": "s1", "start_ms": 0, "end_ms": 1000, "text": "OK"}]}')
            with open(hardsub_path, 'wb') as f:
                f.write(b'\x00\x00\x00\x18ftypisom\xf3')
            store = ArtifactStore()
            draft_art = Artifact(artifact_id='draft-1', artifact_type=ArtifactType.DRAFT, path=draft_path, created_at='2026-11-19T00:00:00+00:00', updated_at='2026-11-19T00:00:00+00:00', source_project_id='proj-1', status=ArtifactStatus.READY)
            hardsub_art = Artifact(artifact_id='hardsub-1', artifact_type=ArtifactType.HARDSUB, path=hardsub_path, created_at='2026-11-19T00:01:00+00:00', updated_at='2026-11-19T00:01:00+00:00', source_project_id='proj-1', status=ArtifactStatus.READY)
            store.register(draft_art)
            store.register(hardsub_art)
            proj = SimpleNamespace(project_id='proj-1', state=SimpleNamespace(active_artifact_id='hardsub-1', subtitle_artifact_id=None, timing=None))
            ps = SimpleNamespace(current_project=proj, artifact_store=store)
            ws = WorkspaceService(MagicMock(), ps)
            resolved = ws._resolve_subtitle_artifact_path(proj)
            self.assertEqual(resolved, os.path.normpath(draft_path))
            win = MainWindow()
            try:
                win.project_service = MagicMock()
                win.project_service.current_project = SimpleNamespace(project_id='proj-1', state=SimpleNamespace(active_artifact_id='draft-1', timing_status='READY', text_status='DRAFT', timing=None))
                win.artifact_store = ArtifactStore()
                win._register_artifact(hardsub_path, ArtifactType.HARDSUB, mark_dirty=False)
                self.assertEqual(win.project_service.current_project.state.active_artifact_id, 'draft-1')
                self.assertEqual(win.project_service.current_project.state.text_status, 'DRAFT')
            finally:
                win.close()
                win.deleteLater()

    def test_legacy_hardsub_typed_draft_recovers_on_load_and_self_heals_on_save(self):
        import json
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from core.project.artifact import Artifact
        from core.project.artifact_store import ArtifactStore
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.workspace_service import WorkspaceService
        from ui.Gui import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            old_draft = os.path.join(tmp, 'artifacts', 'draft', 'old.ai-subtitle-draft')
            saved_fix_draft = os.path.join(tmp, 'artifacts', 'timing', 'fixed.ai-subtitle-draft')
            os.makedirs(os.path.dirname(old_draft), exist_ok=True)
            os.makedirs(os.path.dirname(saved_fix_draft), exist_ok=True)
            with open(old_draft, 'w', encoding='utf-8') as f:
                json.dump({'segments': [{'id': 's1', 'start': 0, 'end': 1000, 'text': 'OLD'}]}, f)
            with open(saved_fix_draft, 'w', encoding='utf-8') as f:
                json.dump({'segments': [{'id': 's1', 'start': 0, 'end': 1000, 'text': 'FIXED'}]}, f)

            store = ArtifactStore()
            store.register(Artifact(
                artifact_id='old-draft',
                artifact_type=ArtifactType.DRAFT,
                path=old_draft,
                created_at='2026-11-14T00:00:00+00:00',
                updated_at='2026-11-14T00:00:00+00:00',
                source_project_id='proj-1',
                status=ArtifactStatus.READY,
            ))
            legacy_art = Artifact(
                artifact_id='legacy-hardsub-draft',
                artifact_type=ArtifactType.HARDSUB,
                path=saved_fix_draft,
                created_at='2026-11-17T00:00:00+00:00',
                updated_at='2026-11-17T00:00:00+00:00',
                source_project_id='proj-1',
                status=ArtifactStatus.READY,
            )
            store.register(legacy_art)

            proj = SimpleNamespace(
                project_id='proj-1',
                name='JMSZ38',
                state=SimpleNamespace(
                    active_artifact_id='legacy-hardsub-draft',
                    subtitle_artifact_id=None,
                    timing=None,
                    active_subtitle_source_id='ext_1',
                    subtitle_source_segments={'ext_1': [{'id': 's1', 'start': 0, 'end': 1000, 'text': 'OLD'}]},
                ),
            )
            ps = SimpleNamespace(
                current_project=proj,
                project_dir=tmp,
                artifact_store=store,
                save_project=MagicMock(return_value=True),
            )
            ws = WorkspaceService(MagicMock(), ps)

            # 1. Reload resolves the legacy HARDSUB-typed .ai-subtitle-draft instead of reverting to old_draft
            self.assertEqual(ws._resolve_subtitle_artifact_path(proj), os.path.normpath(saved_fix_draft))

            # 2. Saving self-heals artifact_type HARDSUB -> DRAFT and syncs subtitle_source_segments
            win = MainWindow()
            try:
                win.project_service = ps
                win.workspace_service = MagicMock()
                win.sub_editor.all_segments = [{'id': 's1', 'start': '00:00:00,000', 'end': '00:00:01,000', 'text': 'FIXED_V2'}]
                ok = win._save_current_project(reason='manual', notify_user=False)
                self.assertTrue(ok)
                self.assertEqual(legacy_art.artifact_type, ArtifactType.DRAFT)
                self.assertEqual(proj.state.active_artifact_id, 'legacy-hardsub-draft')
                self.assertEqual(proj.state.subtitle_source_segments['ext_1'][0]['text'], 'FIXED_V2')
                with open(saved_fix_draft, 'r', encoding='utf-8') as f:
                    reloaded = json.load(f)
                self.assertEqual(reloaded['segments'][0]['text'], 'FIXED_V2')
                self.assertEqual(ws._resolve_subtitle_artifact_path(proj), os.path.normpath(saved_fix_draft))
            finally:
                win.close()
                win.deleteLater()


# ============================================================================
# Merged from: tests/ui/test_spotlight_hover_filter.py
# ============================================================================
import os
import unittest
import time
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent, QWheelEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QLineEdit
from ui.widgets.liquid_theme_engine import SpotlightEventFilter, apply_spotlight_effect
app_m5 = QApplication.instance() or QApplication([])

class TestSpotlightHoverFilter(unittest.TestCase):

    def setUp(self):
        self.widget = QWidget()
        self.widget.resize(300, 200)
        self.filter = apply_spotlight_effect(self.widget)

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()

    def test_apply_spotlight_effect_attaches_filter(self):
        self.assertIsNotNone(self.filter)
        self.assertIsInstance(self.filter, SpotlightEventFilter)
        self.assertTrue(self.widget.hasMouseTracking())
        self.assertIs(getattr(self.widget, '_spotlight_filter', None), self.filter)

    def test_mouse_move_tracks_position(self):
        event = QMouseEvent(QEvent.MouseMove, QPointF(50, 75), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        consumed = self.filter.eventFilter(self.widget, event)
        self.assertFalse(consumed)
        self.assertTrue(self.filter.is_hovered)
        self.assertEqual(self.filter.hover_pos, QPoint(50, 75))

    def test_mouse_leave_resets_hover_state(self):
        move_event = QMouseEvent(QEvent.MouseMove, QPointF(100, 100), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        self.filter.eventFilter(self.widget, move_event)
        self.assertTrue(self.filter.is_hovered)
        self.assertIsNotNone(self.filter.hover_pos)
        leave_event = QEvent(QEvent.Leave)
        consumed = self.filter.eventFilter(self.widget, leave_event)
        self.assertFalse(consumed)
        self.assertFalse(self.filter.is_hovered)
        self.assertIsNone(self.filter.hover_pos)

    def test_transparency_rule_never_consumes_clicks_or_wheels(self):
        """Tất cả các sự kiện nhấn chuột, nhả chuột, cuộn chuột đều phải trả về False."""
        press_event = QMouseEvent(QEvent.MouseButtonPress, QPointF(20, 20), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        self.assertFalse(self.filter.eventFilter(self.widget, press_event))
        release_event = QMouseEvent(QEvent.MouseButtonRelease, QPointF(20, 20), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        self.assertFalse(self.filter.eventFilter(self.widget, release_event))
        wheel_event = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(0, 120), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
        self.assertFalse(self.filter.eventFilter(self.widget, wheel_event))
        key_event = QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, 'a')
        self.assertFalse(self.filter.eventFilter(self.widget, key_event))

    def test_throttling_60fps_prevents_excessive_repaints(self):
        """Kiểm tra tần suất cập nhật không vượt quá 60 FPS (khoảng cách giữa các repaint >= 16ms)."""
        self.filter.last_update_ms = 0
        self.filter.timer.restart()
        repaints = 0
        for i in range(10):
            event = QMouseEvent(QEvent.MouseMove, QPointF(10 + i, 10 + i), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
            prev_last = self.filter.last_update_ms
            self.filter.eventFilter(self.widget, event)
            if self.filter.last_update_ms != prev_last:
                repaints += 1
        self.assertLessEqual(repaints, 2)


# ============================================================================
# Merged from: tests/ui/test_timeline_export_audio.py
# ============================================================================
import os
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QWidget
from core.runtime.runtime_paths import RuntimePaths
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.player.timeline_widget import TimelineWidget

def _make_sample_mp4(tmp_path) -> str:
    video_path = str(tmp_path / 'ui_export_sample.mp4')
    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    cmd = [ffmpeg_exe, '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=5', '-f', 'lavfi', '-i', 'color=c=black:s=64x64:d=5', '-ac', '2', '-ar', '44100', '-c:v', 'libx264', '-t', '5', '-c:a', 'aac', video_path]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return video_path

def _load_segments(timeline: TimelineWidget, duration_ms: int, rows: list[dict]):
    dp = TimelineDataProvider()
    dp.load_runtime_data(rows, duration_ms)
    timeline.load_project_data(duration_ms, dp.get_all_segments(), [])

def test_timeline_export_audio_button_placement_and_states(qtbot):
    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    timeline.show()
    _load_segments(timeline, 10000, [{'id': 's1', 'start_ms': 1000, 'end_ms': 2500, 'text': 'Line 1'}, {'id': 's2', 'start_ms': 3000, 'end_ms': 4500, 'text': 'Line 2'}])
    gap_layout = timeline.gap_row.layout()
    widgets = [gap_layout.itemAt(i).widget() for i in range(gap_layout.count())]
    idx_play = widgets.index(timeline.container.play_segment_button)
    idx_export = widgets.index(timeline.container.export_audio_button)
    idx_moan = widgets.index(timeline.container.moan_filter_button)
    idx_hint = widgets.index(timeline.container.range_validation)
    assert idx_export == idx_play + 1
    assert idx_moan == idx_export + 1
    assert idx_hint == idx_moan + 1
    assert timeline.container.export_audio_button.objectName() == 'btn_export_segment_audio'
    assert timeline.container.moan_filter_button.objectName() == 'btn_timeline_moan_filter'
    assert timeline.container.moan_filter_button.isCheckable()
    assert timeline.container.moan_filter_button.isEnabled()
    assert not timeline.container.export_audio_button.isEnabled()
    assert not timeline.container.export_audio_button.isVisible()
    timeline.container.track.set_selection({'s1'})
    timeline.refresh_segment_focus()
    assert timeline.container.play_segment_button.isVisible()
    assert timeline.container.export_audio_button.isVisible()
    assert timeline.container.export_audio_button.isEnabled()
    assert timeline.container.export_audio_button.text() == 'Xuất Audio'
    assert timeline.container.range_validation.text() == 'Kéo mép trái/phải để chỉnh thời gian.'
    emitted = []
    timeline.export_audio_requested.connect(lambda: emitted.append(True))
    timeline.container.export_audio_button.click()
    assert emitted == [True]
    timeline.container.track.set_selection({'s1', 's2'})
    timeline.refresh_segment_focus()
    assert not timeline.container.play_segment_button.isEnabled()
    assert timeline.container.export_audio_button.isVisible()
    assert timeline.container.export_audio_button.isEnabled()
    assert '2' in timeline.container.export_audio_button.text()
    timeline.set_generation_range(2600, 2900)
    assert not timeline.container.export_audio_button.isEnabled()
    assert not timeline.container.export_audio_button.isVisible()

def test_mainwindow_export_single_and_batch_audio_flow(qtbot, tmp_path):
    from ui.Gui import MainWindow
    video_path = _make_sample_mp4(tmp_path)
    out_wav = str(tmp_path / 'single_export.wav')
    batch_dir = str(tmp_path / 'batch_mp3')
    os.makedirs(batch_dir, exist_ok=True)
    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    host = QWidget()
    qtbot.addWidget(host)
    host._audio_export_worker = None
    host._last_audio_export_dir = ''
    host.project_service = SimpleNamespace(current_project=SimpleNamespace(source=SimpleNamespace(video_path=video_path)))
    host.queue_mgr = None
    host.video_player = None
    host.timeline_widget = timeline
    host.sub_editor = SimpleNamespace(all_segments=[{'id': 's1', 'stt': 1, 'start_ms': 500, 'end_ms': 1800, 'text': '[ Chưa có nội dung ]'}, {'id': 's2', 'stt': 2, 'start_ms': 2000, 'end_ms': 3400, 'text': 'Second line'}])
    host._selected = [0]
    host._get_selected_sub_indices = lambda: list(host._selected)
    host._resolve_active_export_video_path = lambda: MainWindow._resolve_active_export_video_path(host)
    host._collect_exportable_segments = lambda: MainWindow._collect_exportable_segments(host)
    from PySide6.QtWidgets import QDialog
    from ui.dialogs.segment_audio_export_dialog import SegmentAudioExportDialog
    with patch.object(SegmentAudioExportDialog, 'exec', return_value=QDialog.Accepted), patch.object(SegmentAudioExportDialog, 'get_options', return_value={'audio_format': 'wav', 'merge': False, 'merge_gap_ms': 300, 'include_srt': False}), patch.object(QFileDialog, 'getSaveFileName', return_value=(out_wav, 'WAV Audio (*.wav)')), patch('ui.toast.Toast.show_success') as mock_ok, patch('ui.toast.Toast.show_warning') as mock_warn:
        MainWindow._on_export_segment_audio_requested(host)
        t0 = time.time()
        while host._audio_export_worker is not None and time.time() - t0 < 20:
            QApplication.processEvents()
            time.sleep(0.05)
        assert mock_warn.call_count == 0
        assert mock_ok.call_count == 1
        assert os.path.isfile(out_wav) and os.path.getsize(out_wav) > 1000
    host._selected = [1, 0]
    assert [x[0] for x in host._collect_exportable_segments()] == [1, 2]
    with patch.object(SegmentAudioExportDialog, 'exec', return_value=QDialog.Accepted), patch.object(SegmentAudioExportDialog, 'get_options', return_value={'audio_format': 'mp3', 'merge': False, 'merge_gap_ms': 300, 'include_srt': False}), patch.object(QFileDialog, 'getExistingDirectory', return_value=batch_dir), patch('ui.toast.Toast.show_success') as mock_ok, patch('ui.toast.Toast.show_warning') as mock_warn:
        MainWindow._on_export_segment_audio_requested(host)
        t0 = time.time()
        while host._audio_export_worker is not None and time.time() - t0 < 20:
            QApplication.processEvents()
            time.sleep(0.05)
        assert mock_warn.call_count == 0
        assert mock_ok.call_count == 1
        exported = sorted(os.listdir(batch_dir))
        assert len(exported) == 2
        assert all((f.endswith('.mp3') for f in exported))
    merged_wav = str(tmp_path / 'merged_by_stt.wav')
    with patch.object(SegmentAudioExportDialog, 'exec', return_value=QDialog.Accepted), patch.object(SegmentAudioExportDialog, 'get_options', return_value={'audio_format': 'wav', 'merge': True, 'merge_gap_ms': 300, 'include_srt': False}), patch.object(QFileDialog, 'getSaveFileName', return_value=(merged_wav, 'WAV Audio (*.wav)')), patch('ui.toast.Toast.show_success') as mock_ok, patch('ui.toast.Toast.show_warning') as mock_warn:
        MainWindow._on_export_segment_audio_requested(host)
        t0 = time.time()
        while host._audio_export_worker is not None and time.time() - t0 < 20:
            QApplication.processEvents()
            time.sleep(0.05)
        assert mock_warn.call_count == 0
        assert mock_ok.call_count == 1
        assert os.path.isfile(merged_wav) and os.path.getsize(merged_wav) > 2000
        import wave
        with wave.open(merged_wav, 'rb') as wf:
            dur_s = wf.getnframes() / float(wf.getframerate())
            assert 2.85 <= dur_s <= 3.15
    merged_mp3 = str(tmp_path / 'merged_by_stt.mp3')
    with patch.object(SegmentAudioExportDialog, 'exec', return_value=QDialog.Accepted), patch.object(SegmentAudioExportDialog, 'get_options', return_value={'audio_format': 'mp3', 'merge': True, 'merge_gap_ms': 300, 'include_srt': False}), patch.object(QFileDialog, 'getSaveFileName', return_value=(merged_mp3, 'MP3 Audio (*.mp3)')), patch('ui.toast.Toast.show_success') as mock_ok, patch('ui.toast.Toast.show_warning') as mock_warn:
        MainWindow._on_export_segment_audio_requested(host)
        t0 = time.time()
        while host._audio_export_worker is not None and time.time() - t0 < 20:
            QApplication.processEvents()
            time.sleep(0.05)
        assert mock_warn.call_count == 0
        assert mock_ok.call_count == 1
        assert os.path.isfile(merged_mp3) and os.path.getsize(merged_mp3) > 1500


# ============================================================================
# Merged from: tests/ui/test_vad_speech_density_waveform.py
# ============================================================================
import os
import unittest
import numpy as np
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QRect
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication
from ui.player.waveform_view import WaveformView
from ui.player.timeline_widget import TimelineWidget
from core.timeline.waveform_service import WaveformService
app_m7 = QApplication.instance() or QApplication([])

class TestVADSpeechDensityWaveform(unittest.TestCase):

    def setUp(self):
        self.waveform = WaveformView()
        self.timeline = TimelineWidget()

    def tearDown(self):
        self.waveform.close()
        self.timeline.close()
        self.waveform.deleteLater()
        self.timeline.deleteLater()

    def test_get_heatmap_color_vad_tier_speech(self):
        """prob >= 0.65 -> Sapphire Teal (#2DD4BF)."""
        color = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.85)
        self.assertEqual(color.name().upper(), '#2DD4BF')
        color_edge = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.65)
        self.assertEqual(color_edge.name().upper(), '#2DD4BF')

    def test_get_heatmap_color_vad_tier_transition(self):
        """0.35 <= prob < 0.65 -> Amber / Orange (#F59E0B)."""
        color = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.5)
        self.assertEqual(color.name().upper(), '#F59E0B')
        color_edge = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.35)
        self.assertEqual(color_edge.name().upper(), '#F59E0B')

    def test_get_heatmap_color_vad_tier_silence(self):
        """prob < 0.35 -> Obsidian Gray (#334155)."""
        color = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.1)
        self.assertEqual(color.name().upper(), '#334155')
        color_zero = self.waveform.get_heatmap_color(min_peak=-0.5, max_peak=0.5, speech_prob=0.0)
        self.assertEqual(color_zero.name().upper(), '#334155')

    def test_get_heatmap_color_fallback_when_prob_is_none(self):
        """Khi speech_prob is None, fallback về màu theo biên độ (Legacy compatibility)."""
        color_loud = self.waveform.get_heatmap_color(min_peak=-0.8, max_peak=0.8, speech_prob=None)
        self.assertEqual(color_loud.name().upper(), '#EF4444')
        color_whisper = self.waveform.get_heatmap_color(min_peak=-0.1, max_peak=0.1, speech_prob=None)
        self.assertEqual(color_whisper.name().upper(), '#06B6D4')

    def test_set_vad_data_stores_array(self):
        probs = np.array([0.1, 0.5, 0.9, 0.2], dtype=np.float32)
        self.waveform.set_vad_data(probs)
        self.assertIsNotNone(self.waveform.vad_data)
        np.testing.assert_array_equal(self.waveform.vad_data, probs)

    def test_timeline_widget_forwards_vad_data(self):
        probs = np.zeros(100, dtype=np.float32)
        probs[20:60] = 0.9
        dummy_peaks = np.zeros((100, 2), dtype=np.float32)
        self.timeline.load_project_data(1000, [], peaks_normalized=dummy_peaks, vad_data=probs)
        self.assertIsNotNone(self.timeline.container.waveform.vad_data)
        np.testing.assert_array_equal(self.timeline.container.waveform.vad_data, probs)

    def test_paint_event_runs_without_exception_with_vad_data(self):
        """Vẽ waveform với VAD data lên Pixmap để xác nhận 100% không crash."""
        duration_ms = 2000
        num_chunks = duration_ms // 10
        peaks = np.zeros((num_chunks, 2), dtype=np.float32)
        peaks[:, 0] = -0.5
        peaks[:, 1] = 0.5
        probs = np.full(num_chunks, 0.1, dtype=np.float32)
        probs[50:150] = 0.85
        self.waveform.set_data(peaks, duration_ms)
        self.waveform.set_vad_data(probs)
        self.waveform.resize(300, 75)
        pixmap = QPixmap(300, 75)
        self.waveform.render(pixmap)
        self.assertFalse(pixmap.isNull())

    def test_waveform_service_vad_density_from_speech_intervals(self):
        """WaveformService.build_vad_density_array xây dựng mảng xác suất 10ms từ danh sách khoảng tiếng nói."""
        duration_ms = 1000
        speech_intervals = [{'start_ms': 200, 'end_ms': 600}]
        vad_array = WaveformService.build_vad_density_from_intervals(duration_ms, speech_intervals)
        self.assertEqual(len(vad_array), 100)
        self.assertGreaterEqual(vad_array[40], 0.65)
        self.assertLess(vad_array[0], 0.35)


# ============================================================================
# Merged from: tests/ui/test_waveform_discrete_bars_and_autoscroll.py
# ============================================================================
import pytest
import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget
from ui.player.waveform_view import WaveformView
from ui.player.timeline_widget import TimelineWidget
from core.timeline.timeline_integration import TimelineVideoSync
from core.timeline.timeline_state import TimelineStateManager

def test_waveform_auto_gain_calculation():
    view = WaveformView()
    quiet_peaks = np.full((100, 2), 0.05)
    quiet_peaks[:, 0] = -0.05
    gain_quiet = view._calculate_visual_gain(quiet_peaks)
    assert gain_quiet > 1.5
    assert gain_quiet <= 4.0
    loud_peaks = np.full((100, 2), 0.85)
    loud_peaks[:, 0] = -0.85
    gain_loud = view._calculate_visual_gain(loud_peaks)
    assert gain_loud == 1.0
    view.set_data(quiet_peaks, duration_ms=1000)
    assert view.visual_gain == gain_quiet
    view.close()

def test_waveform_render_discrete_bars_no_crash(qapp):
    view = WaveformView()
    peaks = np.array([[-0.1, 0.1], [-0.5, 0.5], [-0.02, 0.02], [-0.8, 0.8]])
    view.set_data(peaks, duration_ms=40)
    view.resize(300, 75)
    view.repaint()
    view.close()

class MockPlayer(QObject):
    timeline_position_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.player = MockMediaPlayer()

    def cancel_segment_playback(self, pause=True):
        pass

    def play_segment(self, start, end):
        pass

class MockMediaPlayer(QObject):
    playingChanged = Signal(bool)

    def __init__(self):
        super().__init__()
        self._pos = 0

    def position(self):
        return self._pos

def test_autoscroll_resets_on_playing_changed(qapp):
    timeline = TimelineWidget()
    timeline.load_project_data(duration_ms=60000, segments=[])
    timeline.resize(400, 150)
    player = MockPlayer()
    state_mgr = TimelineStateManager()
    sync = TimelineVideoSync(player, timeline, state_mgr)
    timeline.auto_scroll_enabled = False
    assert timeline.auto_scroll_enabled is False
    player.player.playingChanged.emit(True)
    assert timeline.auto_scroll_enabled is True
    timeline.close()

def test_playhead_edge_guard_auto_scroll(qapp):
    timeline = TimelineWidget()
    timeline.load_project_data(duration_ms=120000, segments=[])
    timeline.resize(400, 150)
    timeline.show()
    timeline.auto_scroll_enabled = False
    timeline.update_playhead(10000)
    assert timeline.auto_scroll_enabled is True
    assert timeline.horizontalScrollBar().value() > 0
    timeline.close()

def test_playhead_overlay_stops_at_subtitle_track_bottom(qapp):
    timeline = TimelineWidget()
    timeline.load_project_data(duration_ms=20000, segments=[])
    timeline.resize(600, 300)
    timeline.show()
    timeline._show_range_row()
    qapp.processEvents()
    container = timeline.container
    expected_bottom = container.track.y() + container.track.height()
    assert container.gap_row.isVisible()
    assert container.playhead.y() == 0
    assert container.playhead.height() == expected_bottom
    playhead_bottom_in_tl = container.playhead.mapTo(timeline, container.playhead.rect().bottomLeft()).y()
    assert playhead_bottom_in_tl < container.gap_row.y()
    gap_geo_before = container.gap_row.geometry()
    timeline.update_playhead(10000)
    qapp.processEvents()
    assert container.gap_row.geometry() == gap_geo_before
    timeline.close()


# ============================================================================
# Merged from: tests/ui/test_waveform_heatmap.py
# ============================================================================
import pytest
import numpy as np
from PySide6.QtGui import QColor
from ui.player.waveform_view import WaveformView

def test_tc_heatmap_01_color_by_energy():
    """TC-HEATMAP-01: Xác định màu sắc sóng âm theo biên độ RMS / năng lượng"""
    view = WaveformView()
    assert hasattr(view, 'get_heatmap_color')
    loud_color = view.get_heatmap_color(min_peak=-0.85, max_peak=0.85)
    assert loud_color.name() == QColor(239, 68, 68).name()
    whisper_color = view.get_heatmap_color(min_peak=-0.08, max_peak=0.08)
    assert whisper_color.name() == QColor(6, 182, 212).name()
    normal_color = view.get_heatmap_color(min_peak=-0.4, max_peak=0.4)
    assert normal_color.name() == QColor(16, 185, 129).name()

def test_heatmap_toggle_disabled():
    """Khi heatmap_enabled=False, trả về màu mặc định của theme"""
    view = WaveformView()
    view.heatmap_enabled = False
    color = view.get_heatmap_color(min_peak=-0.9, max_peak=0.9)
    assert color != QColor(239, 68, 68)


def test_timeline_pin_start_and_end_buttons_placement_and_states(qtbot):
    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    timeline.show()

    gap_layout = timeline.gap_row.layout()
    widgets = [gap_layout.itemAt(i).widget() for i in range(gap_layout.count())]
    idx_start = widgets.index(timeline.container.start_range_edit)
    idx_pin_start = widgets.index(timeline.container.btn_pin_start)
    idx_end = widgets.index(timeline.container.end_range_edit)
    idx_pin_end = widgets.index(timeline.container.btn_pin_end)
    idx_play = widgets.index(timeline.container.play_segment_button)
    idx_export = widgets.index(timeline.container.export_audio_button)
    idx_moan = widgets.index(timeline.container.moan_filter_button)

    assert idx_pin_start == idx_start + 1
    assert idx_pin_end == idx_end + 1
    assert idx_export == idx_play + 1
    assert idx_moan == idx_export + 1
    assert timeline.container.btn_pin_start.objectName() == 'btn_pin_start_playhead'
    assert timeline.container.btn_pin_end.objectName() == 'btn_pin_end_playhead'
    assert not timeline.btn_pin_start.isEnabled()
    assert not timeline.btn_pin_end.isEnabled()

    timeline.load_project_data(60000, [])
    assert timeline.btn_pin_start.isEnabled()
    assert timeline.btn_pin_end.isEnabled()

    timeline.clear()
    assert not timeline.btn_pin_start.isEnabled()
    assert not timeline.btn_pin_end.isEnabled()
    assert timeline._current_playhead_ms == 0


def test_timeline_pin_start_keeps_playing_and_pin_end_pauses_before_reading_and_creates_timing(app_window, qapp):
    win = app_window
    win.sub_editor.all_segments = []
    win.timeline_data_provider.load_runtime_data([], 60000)
    win.timeline_widget.load_project_data(60000, [])
    win.timeline_controller.sync_from_editor_segments([])
    qapp.processEvents()

    tl = win.timeline_widget
    assert tl.playhead_ms_provider is not None

    # Mock playback state & verify call order: End pin MUST pause BEFORE reading playhead!
    call_log = []
    state = {'playing': True, 'pos_ms': 12345}

    def _pause_main():
        call_log.append('pause')
        state['playing'] = False
        if 'freeze_to' in state and state['freeze_to'] is not None:
            state['pos_ms'] = state['freeze_to']
            state['freeze_to'] = None

    def _get_pos():
        call_log.append('read_pos')
        return state['pos_ms']

    win.video_player.cancel_segment_playback = MagicMock(side_effect=lambda **kw: call_log.append('cancel_seg'))
    win.video_player.player.pause = _pause_main
    win.video_player._aux_player = MagicMock()
    win.video_player.get_current_time_ms = _get_pos
    win.timeline_controller.state_manager.playhead_ms = 0

    # 1. Pin Start while playing: must NOT pause, must NOT modify End
    tl.btn_pin_start.click()
    qapp.processEvents()
    assert state['playing'] is True
    assert 'pause' not in call_log
    assert tl.container.start_range_edit.text() == '00:00:12,345'
    assert tl.container.end_range_edit.text() == ''

    # 2. Pin End: pauses FIRST, reads frozen 15800ms, enables Tạo Timing & highlights waveform
    call_log.clear()
    state['freeze_to'] = 15800
    tl.btn_pin_end.click()
    qapp.processEvents()
    assert state['playing'] is False
    assert call_log.index('pause') < call_log.index('read_pos')
    assert tl.container.start_range_edit.text() == '00:00:12,345'
    assert tl.container.end_range_edit.text() == '00:00:15,800'
    assert tl.container.waveform._selected_range_ms == (12345, 15800)
    assert tl.container.create_manual_gap_button.isEnabled() is True

    # 3. Pin End again (e.g. scrubbed slightly): keeps Start, overwrites End
    state['pos_ms'] = 15400
    tl.btn_pin_end.click()
    qapp.processEvents()
    assert tl.container.start_range_edit.text() == '00:00:12,345'
    assert tl.container.end_range_edit.text() == '00:00:15,400'
    assert tl.container.waveform._selected_range_ms == (12345, 15400)

    # 4. Pressing Enter creates the manual timing segment in sub_editor
    tl.container.end_range_edit.returnPressed.emit()
    qapp.processEvents()
    assert len(win.sub_editor.all_segments) == 1
    created = win.sub_editor.all_segments[0]
    assert created['start_ms'] == 12345
    assert created['end_ms'] == 15400

    # 5. While an existing segment is focused (readOnly=True), Pin Start unlocks & clears old End without pausing
    tl.container.track.set_selection({created['id']})
    tl.refresh_segment_focus()
    assert tl.container.start_range_edit.isReadOnly() is True
    state['playing'] = True
    state['pos_ms'] = 20000
    call_log.clear()
    tl.btn_pin_start.click()
    qapp.processEvents()
    assert state['playing'] is True
    assert 'pause' not in call_log
    assert tl.container.start_range_edit.isReadOnly() is False
    assert tl.container.start_range_edit.text() == '00:00:20,000'
    assert tl.container.end_range_edit.text() == ''

    # 6. While focused, Pin End pauses, unlocks, clears old Start, fills End & prompts for Start
    tl.container.track.set_selection({created['id']})
    tl.refresh_segment_focus()
    assert tl.container.end_range_edit.isReadOnly() is True
    state['playing'] = True
    state['pos_ms'] = 25500
    call_log.clear()
    tl.btn_pin_end.click()
    qapp.processEvents()
    assert state['playing'] is False
    assert tl.container.start_range_edit.isReadOnly() is False
    assert tl.container.start_range_edit.text() == ''
    assert tl.container.end_range_edit.text() == '00:00:25,500'
    assert 'Start' in tl.container.range_validation.text()


def test_waveform_selection_badge_stays_inside_selected_rect(qapp):
    """Selection time badge on WaveformView must progressively shorten or hide so it never overflows selected_rect."""
    from PySide6.QtGui import QFont, QFontMetrics

    wf = WaveformView()
    wf.resize(1200, 90)
    wf.duration_ms = 2_000_000
    wf.set_selected_range(1_688_530, 1_690_270)
    fm = QFontMetrics(QFont("Segoe UI", 9, QFont.Bold))

    # Wide box: full timestamp + ms fits strictly inside
    wide_rect = QRect(100, 1, 360, 88)
    badge = wf._compute_selection_badge_layout(wide_rect, fm)
    assert badge is not None
    rect, text = badge
    assert text == "1688.530s - 1690.270s (1740ms)"
    assert rect.left() >= wide_rect.left()
    assert rect.right() <= wide_rect.right()

    # Medium box (reproduces reported screenshot ~180px): compacts and stays strictly inside
    med_rect = QRect(100, 1, 180, 88)
    badge_med = wf._compute_selection_badge_layout(med_rect, fm)
    assert badge_med is not None
    rect_med, text_med = badge_med
    assert rect_med.left() >= med_rect.left()
    assert rect_med.right() <= med_rect.right()
    assert "1688.53" in text_med or "1.74s" in text_med

    # Narrow box (~60px): falls back to duration only, stays strictly inside
    narrow_rect = QRect(100, 1, 60, 88)
    badge_narrow = wf._compute_selection_badge_layout(narrow_rect, fm)
    assert badge_narrow is not None
    rect_n, text_n = badge_narrow
    assert rect_n.left() >= narrow_rect.left()
    assert rect_n.right() <= narrow_rect.right()
    assert "1.74s" in text_n

    # Ultra-tiny box (<24px inner): hides badge cleanly instead of overflowing
    tiny_rect = QRect(100, 1, 20, 88)
    assert wf._compute_selection_badge_layout(tiny_rect, fm) is None
    wf.close()


def test_waveform_ready_wires_jog_audio_pcm_for_alt_drag(qapp, tmp_path, monkeypatch):
    """Opening a video caches 8kHz PCM and loads it into timeline_widget.jog_engine so Alt+drag produces audio."""
    from core.timeline.waveform_service import WaveformService
    from core.runtime.runtime_paths import RuntimePaths
    from ui.Gui import MainWindow

    video = tmp_path / "tone.mp4"
    video.write_bytes(b"fake-video")
    fake_pcm = (np.sin(np.linspace(0, 200, 8000)) * 12000).astype(np.int16)

    monkeypatch.setattr(RuntimePaths, "get_user_data_dir", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(WaveformService, "_extract_raw_pcm_8k", staticmethod(lambda _p: fake_pcm))

    peaks = WaveformService.generate_waveform_peaks(str(video))
    assert peaks.shape == (100, 2)
    pcm = WaveformService.load_or_extract_jog_pcm(str(video))
    assert pcm is not None and len(pcm) == 8000

    # Verify _on_waveform_ready_slot delivers pending PCM into timeline_widget.jog_engine
    win = MainWindow.__new__(MainWindow)
    win.queue_mgr = SimpleNamespace(active_vid=str(video))
    win.generation_panel = SimpleNamespace(set_video_duration=lambda _d: None)
    win.timeline_data_provider = SimpleNamespace(load_runtime_data=lambda _s, _d: None, get_all_segments=lambda: [])
    win.sub_editor = SimpleNamespace(all_segments=[])
    win.timeline_widget = TimelineWidget()
    win._emit_debug_event = lambda *_a, **_kw: None
    win._pending_jog_pcm = {os.path.normpath(str(video)).casefold(): pcm}

    MainWindow._on_waveform_ready_slot(win, str(video), 1000, peaks)
    assert win.timeline_widget.jog_engine.pcm_data is not None
    raw = win.timeline_widget.jog_engine.extract_slice(500, 60)
    assert len(raw) > 0
    win.timeline_widget.clear()
    assert win.timeline_widget.jog_engine.pcm_data is None
    win.timeline_widget.close()


def test_contextual_snap_edge_to_playhead_button_visibility_and_resize(qapp):
    """Contextual Start/End-to-Playhead button shows/hides by playhead position and resizes via ResizeStart/ResizeEnd."""
    from core.timeline.timeline_controller import TimelineController
    from core.timeline.timeline_data_provider import TimelineDataProvider
    from core.subtitle.global_undo_manager import GlobalUndoManager
    from types import SimpleNamespace

    tl = TimelineWidget()
    tl.resize(900, 240)
    tl.show()
    qapp.processEvents()

    provider = TimelineDataProvider()
    provider.load_runtime_data(
        [{'id': 'seg210', 'stt': '210', 'start': '00:00:05,000', 'end': '00:00:09,000', 'text': ''}],
        20000,
    )
    tl.load_project_data(20000, provider.get_all_segments())

    # Minimal mock project service supporting ResizeStartCommand / ResizeEndCommand
    artifact = SimpleNamespace(revision=1)
    project_service = SimpleNamespace(
        current_project=SimpleNamespace(state=SimpleNamespace(active_artifact_id='a1', subtitle_artifact_id='a1')),
        artifact_store=SimpleNamespace(get=lambda _aid: artifact),
        mark_dirty=lambda: None,
    )
    undo_mgr = GlobalUndoManager()
    controller = TimelineController(project_service, tl, provider, undo_manager=undo_mgr)

    btn = tl.btn_snap_edge_to_playhead
    # 1. No segment selected -> hidden
    assert btn.isHidden() is True

    # 2. Select seg210 [5000, 9000], playhead inside at 7500 -> shows "⇤ Kéo Start → Kim"
    tl.container.track.set_selection({'seg210'})
    tl.update_playhead(7500)
    tl.refresh_segment_focus()
    assert btn.isHidden() is False
    assert "Start" in btn.text()

    # Click -> Start moves to 7500 and button hides since Start == Playhead!
    btn.click()
    qapp.processEvents()
    seg = provider.get_segment('seg210')
    assert seg.start_ms == 7500
    assert seg.end_ms == 9000
    assert btn.isHidden() is True

    # 3. Move playhead outside right at 11200 -> shows "⇥ Kéo End → Kim"
    tl.update_playhead(11200)
    assert btn.isHidden() is False
    assert "End" in btn.text()

    # Click -> End moves to 11200 and button hides since End == Playhead!
    btn.click()
    qapp.processEvents()
    seg = provider.get_segment('seg210')
    assert seg.start_ms == 7500
    assert seg.end_ms == 11200
    assert btn.isHidden() is True

    # 4. Undo restores End to 9000
    controller.handle_undo()
    assert provider.get_segment('seg210').end_ms == 9000

    # 5. Playhead outside left at 4000 -> shows "⇤ Kéo Start → Kim"
    tl.update_playhead(4000)
    assert btn.isHidden() is False
    assert "Start" in btn.text()
    btn.click()
    qapp.processEvents()
    assert provider.get_segment('seg210').start_ms == 4000

    # Verify contextual 3-button budget across all timeline bottom-bar states
    action_buttons = [
        tl.btn_snap_overlap,
        tl.btn_snap_edge_to_playhead,
        tl.container.create_manual_gap_button,
        tl.container.generate_gap_button,
        tl.container.play_segment_button,
        tl.container.export_audio_button,
        tl.container.moan_filter_button,
    ]
    def _visible_buttons():
        return [b for b in action_buttons if not b.isHidden()]

    # Focused + playhead on edge (no overlap): Play + Xuất Audio + Rõ thoại = 3
    assert len(_visible_buttons()) == 3
    assert set(_visible_buttons()) == {tl.container.play_segment_button, tl.container.export_audio_button, tl.container.moan_filter_button}

    # Focused + playhead off-edge (no overlap): Kéo Start/End + Play + Xuất Audio = 3
    tl.update_playhead(5000)
    assert len(_visible_buttons()) == 3
    assert set(_visible_buttons()) == {tl.btn_snap_edge_to_playhead, tl.container.play_segment_button, tl.container.export_audio_button}

    # Focused + playhead off-edge + overlap: Kéo Start/End keeps priority over project-wide Snap viền = 3
    tl._on_overlap_status_changed(1)
    assert len(_visible_buttons()) == 3
    assert set(_visible_buttons()) == {tl.btn_snap_edge_to_playhead, tl.container.play_segment_button, tl.container.export_audio_button}

    # Focused + playhead on edge + overlap: Snap viền takes the slot = 3
    tl.update_playhead(4000)
    assert len(_visible_buttons()) == 3
    assert set(_visible_buttons()) == {tl.btn_snap_overlap, tl.container.play_segment_button, tl.container.export_audio_button}

    # Overlap resolved + gap / manual input mode (no segment selected): Tạo Timing + Generate + Rõ thoại = 3
    tl._on_overlap_status_changed(0)
    tl.clear_gap_selection()
    tl.container.track.set_selection(set())
    tl.refresh_segment_focus()
    assert len(_visible_buttons()) == 3
    assert set(_visible_buttons()) == {tl.container.create_manual_gap_button, tl.container.generate_gap_button, tl.container.moan_filter_button}
    assert btn.isHidden() is True
    tl.close()
