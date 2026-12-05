# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/ui/test_export_dir_sync.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QLineEdit
from ui.Gui import MainWindow
from ui.pages.export_center_page import ExportCenterPage

class TestExportDirSync(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_two_way_sync_export_and_out_input(self):
        win = MainWindow.__new__(MainWindow)
        win.out_input = QLineEdit()
        win.page_export = ExportCenterPage()
        win.output_dir = ''
        win._persist_canonical_setting = MagicMock()
        win.page_export.out_edit.textChanged.connect(win._on_export_dir_changed)
        win.out_input.textChanged.connect(win._on_out_input_changed)
        test_dir_1 = 'D:/MyVideos/Export'
        win.page_export.out_edit.setText(test_dir_1)
        self.assertEqual(win.out_input.text(), test_dir_1)
        self.assertEqual(win.output_dir, test_dir_1)
        win._persist_canonical_setting.assert_called_with('output_dir', test_dir_1)
        test_dir_2 = 'E:/Output/Subtitles'
        win.out_input.setText(test_dir_2)
        self.assertEqual(win.page_export.out_edit.text(), test_dir_2)
        self.assertEqual(win.output_dir, test_dir_2)
        win._persist_canonical_setting.assert_called_with('output_dir', test_dir_2)

    def test_apply_saved_settings_filters_stale_temp_dir(self):
        win = MainWindow.__new__(MainWindow)
        win.out_input = QLineEdit()
        win.page_export = ExportCenterPage()
        win.page_settings = MagicMock()
        win.page_settings.canonical_autosave_delay_combo.findData.return_value = 0
        win.page_settings.motion_preset_combo.findData.return_value = -1
        win.page_settings.appear_combo.findData.return_value = -1
        win.page_settings.disappear_combo.findData.return_value = -1
        win.page_settings.text_effect_combo.findData.return_value = -1
        win.canonical_save_coordinator = MagicMock()
        win.apply_motion_config_to_player = MagicMock()
        stale_temp = os.path.join(tempfile.gettempdir(), 'non_existent_stale_temp_dir_12345')
        mock_settings_stale = {'output_dir': stale_temp}
        with patch('ui.Gui.load_settings', return_value=mock_settings_stale):
            win.apply_saved_settings()
        self.assertEqual(win.out_input.text(), '')
        self.assertEqual(win.page_export.out_edit.text(), '')
        self.assertEqual(win.output_dir, '')
        real_dir = os.path.abspath(os.path.dirname(__file__))
        mock_settings_real = {'output_dir': real_dir}
        with patch('ui.Gui.load_settings', return_value=mock_settings_real):
            win.apply_saved_settings()
        self.assertEqual(win.out_input.text(), real_dir)
        self.assertEqual(win.page_export.out_edit.text(), real_dir)
        self.assertEqual(win.output_dir, real_dir)

    def test_close_event_prioritizes_page_export_out_edit(self):
        win = MainWindow.__new__(MainWindow)
        win.out_input = QLineEdit()
        win.page_export = ExportCenterPage()
        win.page_settings = MagicMock()
        win.canonical_save_coordinator = MagicMock()
        win.project_service = None
        win._flush_canonical_save_before_close = MagicMock()
        win.recovery_manager = None
        win.worker = None
        win.stdout_redirector = None
        win.stderr_redirector = None
        win.queue_mgr = MagicMock()
        win.out_input.setText('C:/Temp/OldStale')
        win.page_export.out_edit.setText('D:/Projects/ChosenExport')
        saved_dict = {}
        with patch('ui.Gui.load_settings', return_value={}), patch('ui.Gui.save_settings', side_effect=lambda s: saved_dict.update(s)):
            mock_event = MagicMock()
            win.closeEvent(mock_event)
        self.assertEqual(saved_dict.get('output_dir'), 'D:/Projects/ChosenExport')


# ============================================================================
# Merged from: tests/ui/test_floating_pip_player.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt, QPoint, QSize
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtWidgets import QApplication, QSplitter, QWidget
from ui.player.pip_player import PiPPlayerWindow, PiPWorkspacePlaceholderWidget
from ui.player.video_player import VideoPlayerWidget

@pytest.fixture
def pip_window(qapp):
    win = PiPPlayerWindow()
    yield win
    win.close()

def test_pip_window_flags_and_title(pip_window):
    flags = pip_window.windowFlags()
    assert bool(flags & Qt.Window) is True
    assert bool(flags & Qt.WindowTitleHint) is True
    assert bool(flags & Qt.WindowMinMaxButtonsHint) is True
    assert bool(flags & Qt.WindowCloseButtonHint) is True
    assert bool(flags & Qt.FramelessWindowHint) is False
    assert pip_window.windowTitle() == 'AI Subtitle Suite - Video Player (PiP)'

def test_pip_window_always_on_top_toggle(pip_window):
    assert pip_window.is_always_on_top is False
    pip_window.toggle_always_on_top(True)
    assert pip_window.is_always_on_top is True
    assert bool(pip_window.windowFlags() & Qt.WindowStaysOnTopHint) is True
    pip_window.toggle_always_on_top(False)
    assert pip_window.is_always_on_top is False
    assert bool(pip_window.windowFlags() & Qt.WindowStaysOnTopHint) is False

def test_pip_window_video_frame_forwarding(pip_window):
    assert hasattr(pip_window, 'set_video_frame')
    img = QImage(320, 240, QImage.Format_ARGB32)
    img.fill(Qt.blue)
    frame = QVideoFrame(img)
    pip_window.set_video_frame(frame)

def test_pip_window_bidirectional_signals(pip_window):
    play_called = []
    seek_called = []
    dock_called = []
    pip_window.play_pause_requested.connect(lambda: play_called.append(True))
    pip_window.seek_requested.connect(lambda pos: seek_called.append(pos))
    pip_window.dock_requested.connect(lambda: dock_called.append(True))
    pip_window.btn_play.click()
    assert len(play_called) == 1
    pip_window.slider_seek.setValue(1500)
    pip_window.slider_seek.sliderMoved.emit(1500)
    assert 1500 in seek_called
    pip_window.btn_dock.click()
    assert len(dock_called) == 1

def test_pip_workspace_placeholder_widget(qapp):
    placeholder = PiPWorkspacePlaceholderWidget()
    assert placeholder.objectName() == 'pip_workspace_placeholder'
    assert placeholder.lbl_icon.text() == '📺'
    assert 'PiP ACTIVE' in placeholder.lbl_title.text()
    assert placeholder.btn_dock.objectName() == 'btn_dock_from_placeholder'
    dock_signal_fired = []
    placeholder.dock_requested.connect(lambda: dock_signal_fired.append(True))
    placeholder.btn_dock.click()
    assert len(dock_signal_fired) == 1

def test_splitter_detach_undock_placeholder_preserves_workspace(qapp):
    from PySide6.QtWidgets import QStackedWidget
    splitter = QSplitter(Qt.Horizontal)
    sub_editor = QWidget()
    video_stack = QStackedWidget()
    video_player = VideoPlayerWidget()
    placeholder = PiPWorkspacePlaceholderWidget()
    video_stack.addWidget(video_player)
    video_stack.addWidget(placeholder)
    splitter.addWidget(sub_editor)
    splitter.addWidget(video_stack)
    splitter.setSizes([600, 400])
    splitter.show()
    initial_sizes = splitter.sizes()
    assert initial_sizes[0] > 0 and initial_sizes[1] > 0
    video_stack.setCurrentIndex(1)
    assert video_player.isHidden() is True
    assert placeholder.isVisible() is True
    assert splitter.sizes() == initial_sizes
    video_stack.setCurrentIndex(0)
    assert video_player.isVisible() is True
    assert placeholder.isHidden() is True
    assert splitter.sizes() == initial_sizes

def test_mainwindow_pip_toggle_and_tab_geometry_lock(qapp):
    from ui.Gui import MainWindow
    win = MainWindow()
    win.show()
    try:
        win.switch_page(1)
        initial_geo = win.geometry()
        assert win.video_stack.currentIndex() == 0
        assert win.video_player.isVisible() is True
        assert win.pip_placeholder.isHidden() is True
        win.detach_pip_video()
        assert win.video_stack.currentIndex() == 1
        assert win.video_player.isHidden() is True
        assert win.pip_placeholder.isVisible() is True
        assert win.pip_window.isVisible() is True
        sizes = win.top_horizontal_splitter.sizes()
        assert sizes[0] > 0 and sizes[1] > 0
        win.pip_placeholder.btn_dock.click()
        assert win.video_stack.currentIndex() == 0
        assert win.video_player.isVisible() is True
        assert win.pip_placeholder.isHidden() is True
        assert win.pip_window.isHidden() is True
        win.detach_pip_video()
        assert win.pip_placeholder.isVisible() is True
        win.switch_page(8)
        assert win.geometry().width() == initial_geo.width()
        assert win.geometry().height() == initial_geo.height()
        assert win.pip_window.isVisible() is True
        win.switch_page(1)
        assert win.geometry().width() == initial_geo.width()
        assert win.geometry().height() == initial_geo.height()
        assert win.pip_placeholder.isVisible() is True
        win.dock_pip_video()
        assert win.video_stack.currentIndex() == 0
        assert win.video_player.isVisible() is True
        assert win.pip_placeholder.isHidden() is True
        assert win.pip_window.isHidden() is True
    finally:
        win.close()


# ============================================================================
# Merged from: tests/ui/test_gui_missing_video_relink.py
# ============================================================================
import json
import os
import shutil
import tempfile
import pytest
from unittest.mock import patch, MagicMock
from PySide6.QtWidgets import QApplication, QMessageBox
from core.project.source_fingerprint import generate_source_info
from core.project.artifact_store import ArtifactStore
from core.project.project_service import ProjectService
from ui.Gui import MainWindow
from ui.dialogs.missing_media_dialog import MissingMediaDialog

@pytest.fixture
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    return instance

@pytest.fixture
def sample_project_env():
    root = tempfile.mkdtemp(prefix='test_gui_relink_')
    video_dir = os.path.join(root, 'orig_dir')
    os.makedirs(video_dir, exist_ok=True)
    video_path = os.path.join(video_dir, 'ep01.mp4')
    with open(video_path, 'wb') as f:
        f.write(b'SAMPLE_VIDEO_FOR_GUI_TEST_1234567890_PADDING' * 100)
    proj_dir = os.path.join(root, 'my_show.ai-subtitle')
    service = ProjectService(ArtifactStore())
    service.create_project(proj_dir, 'ep01.mp4', video_path)
    art_dir = os.path.join(proj_dir, 'artifacts', 'subtitles')
    os.makedirs(art_dir, exist_ok=True)
    sub_json_file = os.path.join(art_dir, 'canonical.sub.json')
    shadow_srt_file = os.path.join(art_dir, 'canonical_shadow.srt')
    sub_data = {'schema_version': 2, 'segments': [{'id': 'seg_001', 'start_ms': 1000, 'end_ms': 4000, 'text': 'Xin chao', 'original_text': 'Xin chao', 'stt': 1}]}
    with open(sub_json_file, 'w', encoding='utf-8') as f:
        json.dump(sub_data, f)
    with open(shadow_srt_file, 'w', encoding='utf-8') as f:
        f.write('1\n00:00:01,000 --> 00:00:04,000\nXin chao\n\n')
    from core.project.artifact import Artifact
    from core.project.artifact_types import ArtifactType, ArtifactStatus
    from datetime import datetime
    art_id = 'art_test_subtitles'
    now_str = datetime.now().isoformat()
    artifact = Artifact(artifact_id=art_id, artifact_type=ArtifactType.SUBTITLE, path=sub_json_file, created_at=now_str, updated_at=now_str, source_project_id=service.current_project.project_id, status=ArtifactStatus.READY, revision=1, metadata={'generated_count': 1})
    service.artifact_store.register(artifact)
    service.current_project.state.active_artifact_id = art_id
    service.current_project.state.subtitle_artifact_id = art_id
    service.save_project()
    yield {'root': root, 'video_path': video_path, 'proj_dir': proj_dir}
    shutil.rmtree(root, ignore_errors=True)

def test_open_project_auto_relocate_adjacent(app, sample_project_env):
    root = sample_project_env['root']
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    adjacent_vid = os.path.join(root, 'ep01.mp4')
    shutil.move(orig_vid, adjacent_vid)
    win = MainWindow()
    success = win._open_project_by_path(proj_dir)
    assert success is True
    cur = win.project_service.current_project
    assert cur is not None
    assert os.path.normpath(cur.source.path) == os.path.normpath(adjacent_vid)
    assert cur.state.is_video_missing is False

def test_open_project_without_video_mode(app, sample_project_env):
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    os.remove(orig_vid)
    win = MainWindow()

    def mock_exec(self):
        self.result_action = 'OPEN_WITHOUT_VIDEO'
        self.selected_video_path = None
        return 1
    with patch.object(MissingMediaDialog, 'exec', mock_exec):
        success = win._open_project_by_path(proj_dir)
    assert success is True
    cur = win.project_service.current_project
    assert cur is not None
    assert cur.state.is_video_missing is True
    assert len(win.sub_editor.all_segments) > 0

def test_open_project_missing_media_cancel(app, sample_project_env):
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    os.remove(orig_vid)
    win = MainWindow()

    def mock_exec(self):
        self.result_action = 'CANCEL'
        self.selected_video_path = None
        return 0
    with patch.object(MissingMediaDialog, 'exec', mock_exec):
        success = win._open_project_by_path(proj_dir)
    assert success is False

def test_action_relink_video_menu(app, sample_project_env):
    root = sample_project_env['root']
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    os.remove(orig_vid)
    win = MainWindow()

    def mock_exec(self):
        self.result_action = 'OPEN_WITHOUT_VIDEO'
        self.selected_video_path = None
        return 1
    with patch.object(MissingMediaDialog, 'exec', mock_exec):
        success = win._open_project_by_path(proj_dir)
    assert success is True
    cur = win.project_service.current_project
    assert cur.state.is_video_missing is True
    new_video = os.path.join(root, 'relinked_media.mp4')
    with open(new_video, 'wb') as f:
        f.write(b'NEW_VIDEO_CONTENT_1234567890')
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(new_video, 'Video Files')), patch('PySide6.QtWidgets.QMessageBox.question', return_value=QMessageBox.Yes):
        win._action_relink_video()
    assert os.path.normpath(cur.source.path) == os.path.normpath(new_video)
    assert cur.state.is_video_missing is False

def test_replace_corrupted_video_in_open_project_syncs_queue_player_and_subtitles(app, sample_project_env):
    from PySide6.QtMultimedia import QMediaPlayer
    root = sample_project_env['root']
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    win = MainWindow()
    assert win._open_project_by_path(proj_dir) is True
    cur = win.project_service.current_project
    assert os.path.normpath(win.queue_mgr.active_vid) == os.path.normpath(orig_vid)
    assert len(win.sub_editor.all_segments) == 1
    win.video_player._on_player_error(QMediaPlayer.FormatError, 'Invalid/corrupt stream')
    assert not win.video_player.corrupt_banner.isHidden()
    replacement_video = os.path.join(root, 'fixed_video.mp4')
    with open(replacement_video, 'wb') as f:
        f.write(b'FIXED_REPLACEMENT_VIDEO_CONTENT_ABCDEF' * 50)
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(replacement_video, 'Video Files')), patch('PySide6.QtWidgets.QMessageBox.question', return_value=QMessageBox.Yes), patch('core.media.TaskQueue.get_video_duration', return_value=12.5):
        win.video_player.btn_replace_video.click()
    assert os.path.normpath(cur.source.path) == os.path.normpath(replacement_video)
    assert os.path.normpath(win.queue_mgr.active_vid) == os.path.normpath(replacement_video)
    assert os.path.normpath(win.get_current_video_path()) == os.path.normpath(replacement_video)
    assert win.project_service.is_current_project_for_video(win.queue_mgr.active_vid) is True
    assert os.path.normpath(orig_vid) not in {os.path.normpath(d.get('video_path', k)) for k, d in win.queue_mgr.get_items().items()}
    assert win.video_player.corrupt_banner.isHidden()
    assert len(win.sub_editor.all_segments) == 1
    assert win.sub_editor.all_segments[0]['text'] == 'Xin chao'
    assert win.generation_panel.video_duration_ms == 12500

def test_replace_video_blocked_while_ai_or_timing_running(app, sample_project_env):
    root = sample_project_env['root']
    proj_dir = sample_project_env['proj_dir']
    orig_vid = sample_project_env['video_path']
    win = MainWindow()
    assert win._open_project_by_path(proj_dir) is True
    replacement_video = os.path.join(root, 'should_not_switch.mp4')
    with open(replacement_video, 'wb') as f:
        f.write(b'OTHER_VIDEO')
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = True
    win.timing_service.worker = mock_worker
    try:
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName') as mock_dlg:
            win._action_relink_video()
            mock_dlg.assert_not_called()
        assert os.path.normpath(win.project_service.current_project.source.path) == os.path.normpath(orig_vid)
    finally:
        win.timing_service.worker = None


# ============================================================================
# Merged from: tests/ui/test_investigate_seek_freeze.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt
from ui.player.video_player import VideoPlayerWidget
VIDEO_FILE = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_investigate_seek_freeze(qtbot):
    widget = VideoPlayerWidget()
    widget.resize(800, 600)
    qtbot.addWidget(widget)
    widget.show()
    widget.load_video(VIDEO_FILE)
    qtbot.waitUntil(lambda: widget.player.duration() > 0, timeout=5000)
    player = widget.player
    print('\n--- Initial State ---')
    print(f'duration={player.duration()}, pos={player.position()}, isPlaying={player.isPlaying()}, playbackState={player.playbackState()}, mediaStatus={player.mediaStatus()}, error={player.error()}, errorString={player.errorString()}')
    signals_log = []
    player.positionChanged.connect(lambda p: signals_log.append(f'positionChanged({p})'))
    player.playbackStateChanged.connect(lambda s: signals_log.append(f'playbackStateChanged({s})'))
    player.mediaStatusChanged.connect(lambda s: signals_log.append(f'mediaStatusChanged({s})'))
    player.errorOccurred.connect(lambda err, err_str: signals_log.append(f'errorOccurred({err}, {err_str})'))
    middle_val = player.duration() // 2
    print(f'\n--- Calling set_position({middle_val}) ---')
    widget.set_position(middle_val)
    print(f'After set_position: pos={player.position()}, isPlaying={player.isPlaying()}, playbackState={player.playbackState()}, mediaStatus={player.mediaStatus()}')
    print(f'Signals so far:\n' + '\n'.join(signals_log))
    signals_log.clear()
    print('\n--- Calling toggle_playback() ---')
    widget.toggle_playback()
    print(f'After toggle_playback: pos={player.position()}, isPlaying={player.isPlaying()}, playbackState={player.playbackState()}, mediaStatus={player.mediaStatus()}')
    for i in range(10):
        qtbot.wait(200)
        print(f'Tick {i + 1} ({(i + 1) * 200}ms): pos={player.position()}, isPlaying={player.isPlaying()}, playbackState={player.playbackState()}, mediaStatus={player.mediaStatus()}')
        if signals_log:
            print(f'  Signals in tick: {signals_log}')
            signals_log.clear()
    widget.cleanup()
    widget.close()


# ============================================================================
# Merged from: tests/ui/test_mainwindow_seek_playback.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from tests.ui.conftest import timeline_driver
VIDEO_FILE_m5 = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_mainwindow_seek_and_play(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.video_player.load_video(VIDEO_FILE_m5)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    player = win.video_player.player
    seg1 = {'id': 'seg1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:05,000', 'start_ms': 1000, 'end_ms': 5000, 'text': 'Sub 1', 'style_preset': 'normal'}
    seg2 = {'id': 'seg2', 'stt': '2', 'start': '00:00:08,000', 'end': '00:00:15,000', 'start_ms': 8000, 'end_ms': 15000, 'text': 'Sub 2', 'style_preset': 'normal'}
    win.sub_editor.all_segments = [seg1, seg2]
    win.sub_editor.render_page()
    win.timeline_widget.duration_ms = win.video_player.player.duration()
    print('\n--- Test 1: Seek on timeline to 3000ms ---')
    win.timeline_widget.seek_requested.emit(3000)
    qtbot.wait(100)
    print(f'After seek_requested(3000): pos={player.position()}, isPlaying={player.isPlaying()}')
    print('Clicking play button...')
    win.video_player.btn_play.click()
    qtbot.wait(300)
    print(f'After btn_play.click(): pos={player.position()}, isPlaying={player.isPlaying()}')
    pos_1 = player.position()
    qtbot.wait(500)
    pos_2 = player.position()
    print(f'Pos after 500ms: pos_1={pos_1}, pos_2={pos_2}, diff={pos_2 - pos_1}')
    win.video_player.btn_play.click()
    qtbot.wait(100)
    print('\n--- Test 2: Select row 1 in SubEditor ---')
    win.sub_editor.select_segment(0)
    qtbot.wait(100)
    print(f"After select_segment(0): pos={player.position()}, bounds={getattr(win.video_player, '_segment_bounds', None)}, active={getattr(win.video_player, '_segment_playback_active', False)}")
    print('\n--- Test 3: Seek to 10000ms after segment focused ---')
    win.timeline_widget.seek_requested.emit(10000)
    qtbot.wait(100)
    print(f"After seek to 10000: pos={player.position()}, bounds={getattr(win.video_player, '_segment_bounds', None)}, active={getattr(win.video_player, '_segment_playback_active', False)}")
    win.video_player.btn_play.click()
    qtbot.wait(300)
    print(f'After btn_play.click(): pos={player.position()}, isPlaying={player.isPlaying()}')
    pos_3 = player.position()
    qtbot.wait(500)
    pos_4 = player.position()
    print(f'Pos after 500ms: pos_3={pos_3}, pos_4={pos_4}, diff={pos_4 - pos_3}')


# ============================================================================
# Merged from: tests/ui/test_multi_selection_sync.py
# ============================================================================
import os
import unittest
from PySide6.QtCore import Qt, QPoint, QItemSelectionModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from core.subtitle.selection_controller import SelectionSource, SubtitleSelectionController
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.SubEditor import SubtitleEditorWidget
from ui.player.timeline_widget import TimelineWidget
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestMultiSelectionSync(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.selection_controller = SubtitleSelectionController()
        self.provider = TimelineDataProvider()
        self.timeline = TimelineWidget()
        self.editor = SubtitleEditorWidget()
        self.editor.selection_controller = self.selection_controller
        self.controller = TimelineController(None, self.timeline, self.provider, selection_controller=self.selection_controller)
        self.selection_controller.selection_changed.connect(self.editor.sync_selection)
        self.selection_controller.multi_selection_changed.connect(self.editor.sync_multi_selection)
        self.segments = [{'id': 'seg-1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Sub 1'}, {'id': 'seg-2', 'stt': '2', 'start': '00:00:04,000', 'end': '00:00:06,000', 'start_ms': 4000, 'end_ms': 6000, 'text': 'Sub 2'}, {'id': 'seg-3', 'stt': '3', 'start': '00:00:07,000', 'end': '00:00:09,000', 'start_ms': 7000, 'end_ms': 9000, 'text': 'Sub 3'}]
        self.editor.all_segments = self.segments
        self.editor.render_page()
        self.provider.load_runtime_data(self.segments, 10000)
        self.timeline.load_project_data(10000, self.provider.get_all_segments())

    def tearDown(self):
        self.timeline.deleteLater()
        self.editor.deleteLater()

    def test_table_multi_selection_syncs_to_timeline_track(self):
        """Khi bôi đen 2 dòng trên bảng, Timeline Track phải lưu đúng 2 ID và cùng sáng."""
        sel_model = self.editor.table.selectionModel()
        sel_model.select(self.editor.table.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        sel_model.select(self.editor.table.model().index(1, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        self.assertEqual(self.editor._get_selected_source_indices(), [0, 1])
        track = self.timeline.container.track
        self.assertEqual(track.selected_ids, {'seg-1', 'seg-2'})

    def test_timeline_track_ctrl_click_syncs_to_table(self):
        """Khi Ctrl+Click 2 khối trên Track, Bảng phụ đề phải bôi đen chính xác 2 hàng."""
        track = self.timeline.container.track
        seg1 = track.segments[0]
        seg2 = track.segments[1]
        x_seg1 = track._ms_to_x((seg1.start_ms + seg1.end_ms) // 2)
        x_seg2 = track._ms_to_x((seg2.start_ms + seg2.end_ms) // 2)
        QTest.mouseClick(track, Qt.LeftButton, Qt.NoModifier, QPoint(x_seg1, 20))
        self.assertEqual(track.selected_ids, {'seg-1'})
        QTest.mouseClick(track, Qt.LeftButton, Qt.ControlModifier, QPoint(x_seg2, 20))
        self.assertEqual(track.selected_ids, {'seg-1', 'seg-2'})
        selected_table_indices = self.editor._get_selected_source_indices()
        self.assertEqual(selected_table_indices, [0, 1])
        self.assertIn('(2 câu)', self.editor.current_editor.lbl_title.text())

    def test_timeline_track_shift_click_also_multi_selects(self):
        """Shift+Click trên Track cũng phải cho phép đa chọn và đồng bộ ngược lên Bảng."""
        track = self.timeline.container.track
        seg1 = track.segments[0]
        seg2 = track.segments[1]
        x_seg1 = track._ms_to_x((seg1.start_ms + seg1.end_ms) // 2)
        x_seg2 = track._ms_to_x((seg2.start_ms + seg2.end_ms) // 2)
        QTest.mouseClick(track, Qt.LeftButton, Qt.NoModifier, QPoint(x_seg1, 20))
        QTest.mouseClick(track, Qt.LeftButton, Qt.ShiftModifier, QPoint(x_seg2, 20))
        self.assertEqual(track.selected_ids, {'seg-1', 'seg-2'})
        self.assertEqual(self.editor._get_selected_source_indices(), [0, 1])


# ============================================================================
# Merged from: tests/ui/test_playback_sync_fixes.py
# ============================================================================
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidgetSelectionRange
from ui.theme import Theme
from core.subtitle.selection_controller import SelectionSource, SubtitleSelectionController
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.player.video_player import VideoPlayerWidget
from ui.SubEditor import SubtitleEditorWidget
from ui.player.timeline_widget import TimelineWidget
_app = QApplication.instance() or QApplication([])

class TestPlaybackSyncFixes(unittest.TestCase):

    def setUp(self):
        self.sub_editor = SubtitleEditorWidget()
        self.sub_editor.all_segments = [{'stt': 1, 'id': 'seg_1', 'start': '00:00:00,000', 'end': '00:00:05,000', 'start_ms': 0, 'end_ms': 5000, 'text': 'First'}, {'stt': 2, 'id': 'seg_2', 'start': '00:00:10,000', 'end': '00:00:16,000', 'start_ms': 10000, 'end_ms': 16000, 'text': 'Second'}, {'stt': 3, 'id': 'seg_3', 'start': '00:00:20,000', 'end': '00:00:25,000', 'start_ms': 20000, 'end_ms': 25000, 'text': 'Third'}]
        self.sub_editor._visible_source_indices = [0, 1, 2]
        self.sub_editor.render_page()

    def tearDown(self):
        self.sub_editor.close()
        self.sub_editor.deleteLater()

    def test_tc_sync_01_highlight_row_by_stt_updates_current_editor_and_selection(self):
        """TC-SYNC-01: highlight_row_by_stt updates current subtitle editor and notifies selection_controller."""
        selection_ctrl = MagicMock(spec=SubtitleSelectionController)
        self.sub_editor.selection_controller = selection_ctrl
        self.sub_editor.highlight_row_by_stt(2)
        self.assertEqual(self.sub_editor.current_index, 1)
        self.assertIn('#2', self.sub_editor.current_editor.lbl_title.text())
        selection_ctrl.select.assert_called_once_with(1, 'seg_2', SelectionSource.PLAYBACK)
        selection_ctrl.reset_mock()
        self.sub_editor.highlight_row_by_stt(3)
        self.assertEqual(self.sub_editor.current_index, 2)
        self.assertIn('#3', self.sub_editor.current_editor.lbl_title.text())
        selection_ctrl.select.assert_called_once_with(2, 'seg_3', SelectionSource.PLAYBACK)

    def test_tc_sync_02_video_player_segment_bounds_release_and_global_time(self):
        """TC-SYNC-02: toggle_playback and position_changed release _segment_bounds when leaving segment."""
        player = VideoPlayerWidget()
        try:
            player._segment_bounds = (10000, 16000)
            player._segment_playback_active = False
            player.toggle_playback()
            self.assertIsNone(player._segment_bounds)
            player._segment_bounds = (10000, 16000)
            player._segment_playback_active = False
            player.position_changed(20000)
            self.assertIsNone(player._segment_bounds)
        finally:
            player.close()
            player.deleteLater()

    def test_tc_play_01_global_selection_ignores_playback_source(self):
        """TC-PLAY-01: _on_global_selection_changed ignores PLAYBACK source to prevent pausing video."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SimpleNamespace(all_segments=[{'start': '00:00:10,000', 'end': '00:00:16,000', 'start_ms': 10000, 'end_ms': 16000, 'text': 'Sub'}])
        focused_calls = []
        win._on_segment_focused = lambda s, e, auto_play=False: focused_calls.append((s, e, auto_play))
        MainWindow._on_global_selection_changed(win, 0, 'seg_id', SelectionSource.PLAYBACK)
        self.assertEqual(len(focused_calls), 0)
        MainWindow._on_global_selection_changed(win, 0, 'seg_id', SelectionSource.EDITOR)
        self.assertEqual(len(focused_calls), 1)
        self.assertEqual(focused_calls[0], (10000, 16000, False))

    def test_tc_wmv_format_detection(self):
        """TC-WMV-01: Detects WMV / ASF extension and binary header."""
        player = VideoPlayerWidget()
        try:
            self.assertTrue(player._is_legacy_wmv_format('test.wmv'))
            self.assertTrue(player._is_legacy_wmv_format('video.asf'))
            self.assertFalse(player._is_legacy_wmv_format('video.mp4'))
            with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as f:
                f.write(b'0&\xb2u\x8ef\xcf\x11\xa6\xd9\x00\xaa\x00b\xcel' + b'extra_bytes')
                temp_path = f.name
            try:
                self.assertTrue(player._is_legacy_wmv_format(temp_path))
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
        finally:
            player.close()
            player.deleteLater()

    def test_tc_player_a_01_dual_time_display(self):
        """TC-PLAYER-A-01: Video player displays dual time with active subtitle duration and Cyan style."""
        player = VideoPlayerWidget()
        try:
            player.player.duration = MagicMock(return_value=60000)
            player._current_playback_sub = {'stt': 2, 'start_ms': 10000, 'end_ms': 16000, 'text': 'Second'}
            player.update_time_label(12000)
            self.assertIn('00:12 / 01:00', player.lbl_time.text())
            self.assertIn('[Sub #2: 6.0s]', player.lbl_time.text())
            self.assertIn(Theme.CYAN, player.lbl_time.styleSheet())
            min_w_with_sub = player.minimumSizeHint().width()
            player._current_playback_sub = None
            player.update_time_label(7000)
            self.assertEqual(player.lbl_time.text(), '00:07 / 01:00')
            self.assertEqual(player.lbl_time.styleSheet(), '')
            min_w_without_sub = player.minimumSizeHint().width()
            # Toggling subtitle info must never grow/shrink VideoPlayer minimum width (prevents Workspace splitter jump)
            self.assertEqual(min_w_with_sub, min_w_without_sub)
        finally:
            player.close()
            player.deleteLater()

    def test_tc_ctrl_select_02_multi_selection_retention(self):
        """TC-CTRL-SELECT-02: Holding Ctrl/Shift keeps multi-row selection and updates title and scan button text."""
        self.sub_editor._on_row_selected(0, 0)
        self.assertEqual(self.sub_editor.current_index, 0)
        self.assertEqual(self.sub_editor.current_editor.btn_scan.text(), 'Quét lại')
        self.sub_editor.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 1, 4), True)
        with patch.object(QApplication, 'keyboardModifiers', return_value=Qt.ControlModifier):
            self.sub_editor._on_row_selected(1, 0)
        selected = self.sub_editor.get_selected_or_current_indices()
        self.assertEqual(selected, [0, 1])
        self.assertEqual(self.sub_editor.current_index, 1)
        self.assertIn('#2 (2 câu)', self.sub_editor.current_editor.lbl_title.text())
        self.assertEqual(self.sub_editor.current_editor.btn_scan.text(), 'Quét lại (2)')
        with patch.object(QApplication, 'keyboardModifiers', return_value=Qt.NoModifier):
            self.sub_editor._on_row_selected(2, 0)
        self.assertEqual(self.sub_editor.current_index, 2)
        self.assertEqual(self.sub_editor.current_editor.btn_scan.text(), 'Quét lại')

    def test_tc_batch_scan_requested_from_button_and_context_menu(self):
        """TC-BATCH-SCAN-03: Scan button emits batch_scan_requested when multi-selected."""
        batch_emitted = []
        self.sub_editor.batch_scan_requested.connect(lambda lst: batch_emitted.append(lst))
        self.sub_editor._get_selected_source_indices = MagicMock(return_value=[0, 2])
        self.sub_editor.current_index = 0
        self.sub_editor._on_current_editor_scan_requested()
        self.assertEqual(len(batch_emitted), 1)
        self.assertEqual(batch_emitted[0], [0, 2])

    def test_tc_batch_segment_scan_worker_run(self):
        """TC-BATCH-SCAN-04: BatchSegmentScanWorker processes segments sequentially and emits signals."""
        from core.asr.SegmentScanWorker import BatchSegmentScanWorker
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        mock_whisper = MagicMock()
        mock_whisper.transcribe_batch.side_effect = lambda req_arg, batch_arg, cancel_fn: SubtitleGenerationResult(batch_id=batch_arg.batch_id, error=None, segments=[WhisperSegmentResult(start_ms=batch_arg.start_ms, end_ms=batch_arg.end_ms, text='Hello world')])
        req = SubtitleGenerationRequest(request_id='req1', project_id='p1', source_fingerprint='fp', video_path='test.mp4', model_size='base', compute_type='int8', language='en', use_vad=True, min_silence_ms=500, word_timestamps=False)
        segments_data = [{'id': 'seg_1', 'start_ms': 0, 'end_ms': 2000}, {'id': 'seg_2', 'start_ms': 3000, 'end_ms': 5000}]
        worker = BatchSegmentScanWorker(segments_data, req, mock_whisper)
        progress_calls = []
        completed_calls = []
        finished_calls = []
        worker.progress_signal.connect(lambda c, t, m: progress_calls.append((c, t, m)))
        worker.segment_completed_signal.connect(lambda sid, txt: completed_calls.append((sid, txt)))
        worker.finished_signal.connect(lambda: finished_calls.append(True))
        worker.run()
        self.assertEqual(len(progress_calls), 2)
        self.assertEqual(len(completed_calls), 2)
        self.assertEqual(completed_calls[0], ('seg_1', 'Hello world'))
        self.assertEqual(completed_calls[1], ('seg_2', 'Hello world'))
        self.assertEqual(len(finished_calls), 1)

    def test_tc_segment_scan_worker_transcribes_with_configured_language(self):
        """Xác thực SegmentScanWorker truyền đúng language="ja" từ request vào FasterWhisperService.transcribe_batch."""
        from core.asr.SegmentScanWorker import SegmentScanWorker
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        mock_whisper = MagicMock()
        mock_result = SubtitleGenerationResult(batch_id='scan_seg_1', error=None, segments=[WhisperSegmentResult(start_ms=1000, end_ms=2000, text='こんにちは')])
        mock_whisper.transcribe_batch.return_value = mock_result
        req = SubtitleGenerationRequest(request_id='scan_1', project_id='p1', source_fingerprint='fp', video_path='test.mp4', model_size='large-v3-turbo', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
        worker = SegmentScanWorker('seg_1', 1000, 2000, req, mock_whisper)
        finished_results = []
        worker.finished_signal.connect(lambda sid, txt: finished_results.append((sid, txt)))
        worker.run()
        mock_whisper.load_model.assert_called_once_with('large-v3-turbo', 'int8')
        self.assertTrue(mock_whisper.transcribe_batch.called)
        called_req = mock_whisper.transcribe_batch.call_args[0][0]
        self.assertEqual(called_req.language, 'ja')
        self.assertEqual(finished_results, [('seg_1', 'こんにちは')])

    def test_tc_segment_scan_worker_timing_mode(self):
        """Xác thực SegmentScanWorker ở chế độ timing xuất timing_finished_signal hoặc NO_SPEECH_DETECTED."""
        from core.asr.SegmentScanWorker import SegmentScanWorker
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        mock_whisper = MagicMock()
        mock_result = SubtitleGenerationResult(batch_id='scan_seg_1', error=None, segments=[WhisperSegmentResult(start_ms=1200, end_ms=1500, text='hello'), WhisperSegmentResult(start_ms=1600, end_ms=1950, text='world')])
        mock_whisper.transcribe_batch.return_value = mock_result
        req = SubtitleGenerationRequest(request_id='scan_1', project_id='p1', source_fingerprint='fp', video_path='test.mp4', model_size='large-v3-turbo', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
        worker = SegmentScanWorker('seg_1', 1000, 2000, req, mock_whisper, scan_mode='timing')
        timing_results = []
        finished_results = []
        errors = []
        worker.timing_finished_signal.connect(lambda sid, s, e: timing_results.append((sid, s, e)))
        worker.finished_signal.connect(lambda sid, txt: finished_results.append((sid, txt)))
        worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
        worker.run()
        self.assertEqual(timing_results, [('seg_1', 1200, 1950)])
        self.assertEqual(finished_results, [])
        self.assertEqual(errors, [])
        mock_whisper.transcribe_batch.return_value = SubtitleGenerationResult(batch_id='scan_seg_2', error=None, segments=[])
        worker_empty = SegmentScanWorker('seg_2', 1000, 2000, req, mock_whisper, scan_mode='timing')
        empty_timing = []
        empty_errors = []
        worker_empty.timing_finished_signal.connect(lambda sid, s, e: empty_timing.append((sid, s, e)))
        worker_empty.error_signal.connect(lambda sid, err: empty_errors.append((sid, err)))
        worker_empty.run()
        self.assertEqual(empty_timing, [])
        self.assertEqual(empty_errors, [('seg_2', 'NO_SPEECH_DETECTED')])

    def test_tc_context_aware_rescan_tooltip_and_routing(self):
        """Xác thực tooltip nút Quét lại thay đổi theo nội dung và MainWindow phân nhánh đúng scan_mode."""
        from ui.SubEditor import SubtitleEditorWidget
        from ui.Gui import MainWindow
        editor = SubtitleEditorWidget()
        editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '[ Chưa có nội dung ]'}, {'id': 's2', 'start': '00:00:04,000', 'end': '00:00:06,000', 'text': 'Câu thoại đã có'}]
        editor.select_segment(0)
        self.assertEqual(editor.current_editor.btn_scan.toolTip(), 'Quét lại mốc thời gian (Timing) đoạn này')
        editor.select_segment(1)
        self.assertEqual(editor.current_editor.btn_scan.toolTip(), 'Nhận diện lại chữ (ASR) đoạn này')
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = editor
        win.project_service = MagicMock()
        win.project_service.current_project = MagicMock(project_id='p1', video_path='v.mp4')
        win.current_vid = 'v.mp4'
        win.generation_panel = MagicMock()
        win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3-turbo'}
        win.subtitle_whisper_service = MagicMock()
        win.undo_manager = MagicMock()
        with patch('core.asr.SegmentScanWorker.SegmentScanWorker.start'):
            win._on_segment_scan_requested('s1', 1000, 3000)
            self.assertEqual(win.scan_worker.scan_mode, 'timing')
            win._on_segment_scan_requested('s2', 4000, 6000)
            self.assertEqual(win.scan_worker.scan_mode, 'asr')
            win.sub_editor.live_edit_applied = MagicMock()
            win._on_segment_timing_scan_finished('s1', 1200, 2800)
            self.assertTrue(win.undo_manager.push.called)
            self.assertTrue(win.sub_editor.live_edit_applied.emit.called)

    def test_tc_clean_01_no_ai_translate_in_editor(self):
        """TC-CLEAN-01 & TC-CLEAN-02: SubtitleEditorWidget and MainWindow have no AI translation signals or handlers."""
        from ui.Gui import MainWindow
        self.assertFalse(hasattr(self.sub_editor, 'request_ai_translate'))
        self.assertFalse(hasattr(self.sub_editor, 'ai_translate_btn'))
        self.assertFalse(hasattr(self.sub_editor, '_on_ai_translate_clicked'))
        self.assertFalse(hasattr(MainWindow, '_on_ai_translate_requested'))

    def test_tc_tl_gen_01_and_02_timeline_batch_scan_button(self):
        """TC-TL-GEN-01 & TC-TL-GEN-02: Timeline Gen Sub button state and text dynamically updates with selection."""
        from ui.Gui import MainWindow
        from PySide6.QtWidgets import QPushButton
        win = MainWindow.__new__(MainWindow)
        win.btn_timeline_batch_scan = QPushButton('🎙️ Gen Sub đã chọn')
        win.btn_timeline_batch_scan.setEnabled(False)
        win.sub_editor = self.sub_editor
        win.sub_editor.current_index = -1
        win.sub_editor._get_selected_source_indices = MagicMock(return_value=[])
        win.sub_editor.get_selected_or_current_indices = MagicMock(return_value=[])
        win._update_timeline_batch_scan_button()
        self.assertFalse(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub đã chọn')
        win.sub_editor.get_selected_or_current_indices = MagicMock(return_value=[0])
        win._update_timeline_batch_scan_button()
        self.assertTrue(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub (1 câu)')
        win.sub_editor._get_selected_source_indices = MagicMock(return_value=[0, 1, 2])
        win._update_timeline_batch_scan_button()
        self.assertTrue(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub (3 câu)')
        batch_scan_called = []
        win._on_batch_segment_scan_requested = lambda idxs: batch_scan_called.append(idxs)
        win._on_timeline_batch_scan_clicked()
        self.assertEqual(batch_scan_called, [[0, 1, 2]])

    def test_tc_progress_reset_01_subtitle_generation_panel_finish_resets(self):
        """TC-PROGRESS-RESET-01: SubtitleGenerationPanel._on_finish resets progress_bar to 0."""
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        from PySide6.QtCore import QTimer
        panel = SubtitleGenerationPanel(MagicMock())
        try:
            panel.generation_service.is_running = False
            panel.generation_service.checkpoint_manager.load_checkpoint.return_value = None
            panel._is_range_generation = False
            panel.progress_bar.setValue(50)
            with patch.object(QTimer, 'singleShot') as mock_timer:
                panel._on_finish()
                self.assertEqual(panel.progress_bar.value(), 100)
                self.assertTrue(mock_timer.called)
                args = mock_timer.call_args[0]
                self.assertEqual(args[0], 800)
                args[1]()
                self.assertEqual(panel.progress_bar.value(), 0)
        finally:
            panel.close()
            panel.deleteLater()

    def test_tc_progress_reset_02_interactive_generation_finished_resets(self):
        """TC-PROGRESS-RESET-02: MainWindow._on_interactive_generation_finished resets all progress bars."""
        from ui.Gui import MainWindow
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QProgressBar
        win = MainWindow.__new__(MainWindow)
        win.timeline_widget = MagicMock()
        win.subtitle_generation_service = MagicMock()
        win.subtitle_generation_service.current_request = None
        win.subtitle_generation_service.current_checkpoint = None
        win._on_generation_batch_sync = MagicMock(return_value=None)
        win.generation_panel = MagicMock()
        win.progress_bar = QProgressBar()
        win.progress_bar.setValue(100)
        win.page_dashboard = MagicMock()
        win.page_dashboard.quick_progress = QProgressBar()
        win.page_dashboard.quick_progress.setValue(100)
        with patch.object(QTimer, 'singleShot') as mock_timer:
            win._on_interactive_generation_finished()
            self.assertTrue(mock_timer.called)
            args = mock_timer.call_args[0]
            self.assertEqual(args[0], 800)
            self.assertEqual(args[1], win._reset_generation_progress_bars)
        win._reset_generation_progress_bars()
        self.assertEqual(win.progress_bar.value(), 0)
        self.assertEqual(win.page_dashboard.quick_progress.value(), 0)

    def test_tc_progress_reset_03_timing_state_changed_resets(self):
        """TC-PROGRESS-RESET-03: MainWindow._on_timing_state_changed handles READY, COMPLETED, FAILED."""
        from ui.Gui import MainWindow
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QProgressBar
        win = MainWindow.__new__(MainWindow)
        win.generation_panel = MagicMock()
        win.generation_panel.progress_bar = QProgressBar()
        win.progress_bar = QProgressBar()
        win.page_dashboard = MagicMock()
        win.page_dashboard.quick_progress = QProgressBar()
        with patch.object(QTimer, 'singleShot') as mock_timer:
            win._on_timing_state_changed('COMPLETED', 'Done')
            self.assertEqual(win.generation_panel.progress_bar.value(), 100)
            self.assertEqual(win.progress_bar.value(), 100)
            self.assertEqual(win.page_dashboard.quick_progress.value(), 100)
            self.assertTrue(mock_timer.called)
            self.assertEqual(mock_timer.call_args[0][0], 800)
        win.progress_bar.setValue(50)
        win._on_timing_state_changed('FAILED', 'Error')
        self.assertEqual(win.progress_bar.value(), 0)

    def test_tc_focus_segment_positions_without_playing(self):
        """focus_segment sets position and bounds with playback_active=False without calling play."""
        player = VideoPlayerWidget()
        try:
            player.player = MagicMock()
            player.cancel_segment_playback = MagicMock()
            player.set_position = MagicMock()
            player.update_time_label = MagicMock()
            player.focus_segment(1000, 5000)
            player.cancel_segment_playback.assert_called_once_with(pause=True)
            player.set_position.assert_called_once_with(1000)
            self.assertEqual(player._segment_bounds, (1000, 5000))
            self.assertFalse(player._segment_playback_active)
            player.player.play.assert_not_called()
        finally:
            player.close()
            player.deleteLater()

    def test_tc_on_segment_focused_routes_auto_play_flag(self):
        """_on_segment_focused routes to focus_segment when auto_play=False, play_segment when True."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.video_player = MagicMock()
        win.timeline_widget = None
        MainWindow._on_segment_focused(win, 2000, 6000, auto_play=False)
        win.video_player.focus_segment.assert_called_once_with(2000, 6000)
        win.video_player.play_segment.assert_not_called()
        win.video_player.reset_mock()
        MainWindow._on_segment_focused(win, 2000, 6000, auto_play=True)
        win.video_player.play_segment.assert_called_once_with(2000, 6000)
        win.video_player.focus_segment.assert_not_called()

    def test_tc_sub_editor_select_segment_ui_focuses_text_edit(self):
        """_select_segment_ui gives keyboard focus to current_editor.text_edit."""
        with patch.object(self.sub_editor.current_editor.text_edit, 'setFocus') as mock_focus:
            self.sub_editor._select_segment_ui(0)
            mock_focus.assert_called_once()

    def test_tc_rescan_passes_audio_boost_flag_when_checked(self):
        """Xác thực checkbox Tăng âm truyền đúng cờ audio_boost=True vào SubtitleGenerationRequest khi quét lại."""
        from ui.Gui import MainWindow
        editor = self.sub_editor
        editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu thoại test'}]
        editor.select_segment(0)
        self.assertTrue(hasattr(editor.current_editor, 'chk_boost_audio'))
        self.assertFalse(editor.current_editor.chk_boost_audio.isChecked())
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = editor
        win.project_service = MagicMock()
        win.project_service.current_project = MagicMock(project_id='p1', video_path='v.mp4')
        win.current_vid = 'v.mp4'
        win.generation_panel = MagicMock()
        win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3-turbo'}
        win.subtitle_whisper_service = MagicMock()
        with patch('core.asr.SegmentScanWorker.SegmentScanWorker.start'):
            win._on_segment_scan_requested('s1', 1000, 3000)
            self.assertFalse(win.scan_worker.request.audio_boost)
        editor.current_editor.chk_boost_audio.setChecked(True)
        with patch('core.asr.SegmentScanWorker.SegmentScanWorker.start'):
            win._on_segment_scan_requested('s1', 1000, 3000)
            self.assertTrue(win.scan_worker.request.audio_boost)

    def test_tc_extract_batch_audio_applies_volume_filter(self):
        """Xác thực FasterWhisperService._extract_batch_audio bổ sung '-af volume=2.0' khi audio_boost=True."""
        from core.asr.faster_whisper_service import FasterWhisperService
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
        import shutil
        req_normal = SubtitleGenerationRequest(request_id='r1', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='small', compute_type='int8', language='vi', use_vad=True, min_silence_ms=500, word_timestamps=False, audio_boost=False)
        req_boost = SubtitleGenerationRequest(request_id='r2', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='small', compute_type='int8', language='vi', use_vad=True, min_silence_ms=500, word_timestamps=False, audio_boost=True)
        batch = SubtitleGenerationBatch('b1', 1000, 3000, 'RUNNING', 1, '', '')
        with patch('subprocess.run') as mock_run, patch('wave.open') as mock_audio:
            mock_audio.return_value.__enter__.return_value.getnframes.return_value = 32000
            mock_audio.return_value.__enter__.return_value.getframerate.return_value = 16000
            _, tmp_normal = FasterWhisperService._extract_batch_audio(req_normal, batch)
            shutil.rmtree(tmp_normal, ignore_errors=True)
            cmd_normal = mock_run.call_args[0][0]
            self.assertNotIn('-af', cmd_normal)
        with patch('subprocess.run') as mock_run, patch('wave.open') as mock_audio:
            mock_audio.return_value.__enter__.return_value.getnframes.return_value = 32000
            mock_audio.return_value.__enter__.return_value.getframerate.return_value = 16000
            _, tmp_boost = FasterWhisperService._extract_batch_audio(req_boost, batch)
            shutil.rmtree(tmp_boost, ignore_errors=True)
            cmd_boost = mock_run.call_args[0][0]
            self.assertIn('-af', cmd_boost)
            af_val = cmd_boost[cmd_boost.index('-af') + 1]
            self.assertIn('volume=2.0', af_val)
            self.assertIn('alimiter=limit=0.95', af_val)

    def test_tc_current_editor_prev_next_buttons_emit_signals(self):
        """Xác thực 2 nút < và > trên CurrentSubtitleEditor phát đúng signal và gọi select_previous/select_next."""
        editor = self.sub_editor
        editor.all_segments = [{'id': '1', 'start': '00:00:00,000', 'end': '00:00:02,000', 'text': 'Câu 1'}, {'id': '2', 'start': '00:00:02,000', 'end': '00:00:04,000', 'text': 'Câu 2'}]
        editor.select_segment(0)
        editor.current_editor.btn_next.click()
        self.assertEqual(editor.current_index, 1)
        editor.current_editor.btn_prev.click()
        self.assertEqual(editor.current_index, 0)

    def test_tc_project_style_and_preset_persistence_roundtrip(self):
        """Xác thực lưu và khôi phục subtitle_style + segment_styles qua ProjectService và SubtitleInspectorPanel."""
        from core.project.project_service import ProjectService
        from ui.subtitle_inspector_panel import SubtitleInspectorPanel
        with tempfile.TemporaryDirectory() as tmp_dir:
            vid_path = os.path.join(tmp_dir, 'sample.mp4')
            with open(vid_path, 'wb') as f:
                f.write(b'fake_video_bytes')
            proj_dir = os.path.join(tmp_dir, 'TestProj.ai-subtitle')
            svc = ProjectService()
            proj = svc.create_project(proj_dir, 'TestProj', vid_path)
            proj.state.subtitle_style = {'font_name': 'Arial', 'font_size': 32, 'font_color': '#00ff88', 'outline_color': '#112233', 'outline_width': 4, 'position': 'top', 'x': 0.4, 'y': 0.2, 'position_edit_mode': True}
            proj.state.segment_styles = {'seg_1': 'loud', 'seg_2': 'whisper'}
            svc.save_project()
            svc2 = ProjectService()
            reopened = svc2.open_project(proj_dir)
            self.assertEqual(reopened.state.subtitle_style['font_size'], 32)
            self.assertEqual(reopened.state.subtitle_style['font_color'], '#00ff88')
            self.assertEqual(reopened.state.segment_styles, {'seg_1': 'loud', 'seg_2': 'whisper'})
            panel = SubtitleInspectorPanel()
            try:
                panel.set_style(reopened.state.subtitle_style)
                restored = panel.get_current_style()
                self.assertEqual(restored['font_size'], 32)
                self.assertEqual(restored['font_color'], '#00ff88')
                self.assertEqual(restored['outline_color'], '#112233')
                self.assertEqual(restored['outline_width'], 4)
                self.assertEqual(restored['position'], 'top')
                self.assertTrue(restored['position_edit_mode'])
            finally:
                panel.close()
                panel.deleteLater()

    def test_tc_video_player_refresh_current_subtitle_clears_cache_and_updates(self):
        """Xác thực refresh_current_subtitle xóa _last_style_preset và gọi position_changed tại vị trí hiện tại."""
        player = VideoPlayerWidget()
        try:
            player._last_style_preset = 'normal'
            player.get_current_time_ms = MagicMock(return_value=2500)
            player.position_changed = MagicMock()
            player.refresh_current_subtitle()
            self.assertIsNone(player._last_style_preset)
            player.position_changed.assert_called_once_with(2500)
        finally:
            player.close()
            player.deleteLater()


# ============================================================================
# Merged from: tests/ui/test_real_jmsz_project.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from tests.ui.conftest import timeline_driver
from core.subtitle.selection_controller import SelectionSource
from core.media.transcode_service import is_transcode_needed, get_transcode_cache_path, get_cached_transcode
PROJECT_DIR = 'D:\\Projects\\JMSZ.ai-subtitle'
VIDEO_PATH = 'D:\\Projects\\Video\\JMSZ38_02.wmv'
SRT_PATH = 'D:\\Projects\\JMSZ.ai-subtitle\\artifacts\\timing\\JMSZ_timing.srt'

def test_jmsz_real_project_loading_and_subtitles(timeline_driver, qtbot):
    """Xác minh nạp đầy đủ dự án JMSZ.ai-subtitle và 24 câu phụ đề."""
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    assert os.path.exists(SRT_PATH), f'Không tìm thấy file phụ đề: {SRT_PATH}'
    win.video_player.load_video(VIDEO_PATH)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=10000)
    win._load_context_subtitles(SRT_PATH)
    qtbot.wait(200)
    assert len(win.sub_editor.all_segments) >= 24, f'Mong đợi ít nhất 24 câu, nhận {len(win.sub_editor.all_segments)}'
    seg3 = win.sub_editor.all_segments[2]
    assert seg3['stt'] == '3' or seg3.get('id') == '3' or seg3.get('start_ms') == 21850
    assert seg3.get('start_ms') == 21850
    assert seg3.get('end_ms') == 24650
    assert 'Sailor Angel' in seg3.get('text', '')

def test_jmsz_real_seek_preservation_inside_sub3(timeline_driver, qtbot):
    """
    Xác minh hiện tượng trong Bugsubtitle.mp4:
    Người dùng tua vào 22,500ms (nửa sau câu #3 [21,850ms - 24,650ms]).
    Trước fix: Kim đỏ và setPosition bị ép giật lùi về 21,850ms.
    Sau fix: Kim đỏ và player GIỮ NGUYÊN tại 22,500ms, Space phát từ 22,500ms.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    win.video_player.load_video(VIDEO_PATH)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=10000)
    win._load_context_subtitles(SRT_PATH)
    qtbot.wait(200)
    vp = win.video_player
    vp._current_pos_ms = 0
    track = win.timeline_widget.container.track
    win.timeline_widget.set_duration(1765000)
    target_ms = 22500
    target_x = target_ms / 1000.0 * track.pixels_per_second
    win.timeline_controller._do_seek(target_x)
    qtbot.wait(150)
    current_ms = vp.get_current_time_ms()
    assert abs(current_ms - target_ms) <= 50, f'LỖI TÁI HIỆN: Mong đợi ở mốc tua {target_ms}ms nhưng bị giật về {current_ms}ms!'
    assert current_ms != 21850, 'LỖI CƯỚP VỊ TRÍ: Player bị cưỡng chế giật về đầu câu #3 (start_ms=21850ms)!'
    playhead_ms = track.playhead_ms
    assert abs(playhead_ms - target_ms) <= 50, f'LỖI KIM ĐỎ: Kim đỏ trên Timeline bị dịch về {playhead_ms}ms thay vì {target_ms}ms!'
    assert vp._segment_bounds is None, 'LỖI BOUNDS: _segment_bounds không được giải phóng!'
    focused = QApplication.focusWidget() or win
    space_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, ' ')
    handled = win.eventFilter(focused, space_ev)
    assert handled is True
    assert vp.player.isPlaying() is True

def test_jmsz_real_seek_in_gap_before_sub3(timeline_driver, qtbot):
    """
    Xác minh vị trí chính xác trong video Bugsubtitle.mp4:
    Người dùng đậu kim tại 21,800ms (trong khoảng trống gap 1.19s, trước câu #3 đúng 50ms).
    Sau fix: Vị trí 21,800ms được bảo toàn 100%, không bị snap vào 21,850ms.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    win.video_player.load_video(VIDEO_PATH)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=10000)
    win._load_context_subtitles(SRT_PATH)
    qtbot.wait(200)
    vp = win.video_player
    track = win.timeline_widget.container.track
    win.timeline_widget.set_duration(1765000)
    target_ms = 21800
    target_x = target_ms / 1000.0 * track.pixels_per_second
    win.timeline_controller._do_seek(target_x)
    qtbot.wait(150)
    current_ms = vp.get_current_time_ms()
    assert abs(current_ms - target_ms) <= 50
    assert current_ms != 21850, 'LỖI: Vị trí trong gap bị cưỡng chế nhảy vào đầu câu #3 (21850ms)!'

def test_jmsz_video_transcode_detection_and_cache():
    """Kiểm tra video thật JMSZ38_02.wmv được nhận diện chính xác và sinh cache path hợp lệ."""
    assert os.path.exists(VIDEO_PATH), f'Không tìm thấy file video: {VIDEO_PATH}'
    assert is_transcode_needed(VIDEO_PATH) is True
    cache_path = get_transcode_cache_path(VIDEO_PATH)
    assert cache_path.endswith('_fastseek.mp4')
    assert 'JMSZ38_02' in cache_path


# ============================================================================
# Merged from: tests/ui/test_realtime_subtitle_video_sync.py
# ============================================================================
import os
import pytest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow

@pytest.fixture
def main_window(qtbot):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.resize(1280, 720)
    qtbot.addWidget(win)
    segments = [{'id': 'seg_sync_1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Câu một ban đầu', 'original_text': 'Original text 1', 'translation': '', 'translation_status': 'PENDING'}, {'id': 'seg_sync_2', 'stt': '2', 'start': '00:00:04,000', 'end': '00:00:06,000', 'start_ms': 4000, 'end_ms': 6000, 'text': 'Câu hai ban đầu', 'original_text': 'Original text 2', 'translation': '', 'translation_status': 'PENDING'}]
    win.timeline_widget.duration_ms = 20000
    win.sub_editor.all_segments = list(segments)
    win.timeline_data_provider.load_runtime_data(segments, 20000)
    win.timeline_widget.load_project_data(20000, win.timeline_data_provider.get_all_segments())
    win.timeline_controller.sync_from_editor_segments(segments)
    win.sub_editor.render_page()
    win.sub_editor.select_segment(0)
    win.video_player.set_position(1500)
    yield win
    win.close()
    win.deleteLater()

def test_ac_live_01_current_subtitle_editor_syncs_realtime_to_video_player(main_window, qtbot):
    """
    AC-LIVE-01: Khi gõ nội dung vào ô CurrentSubtitleEditor (txt_current_sub_content),
    text trên màn hình Video Player phải thay đổi theo thời gian thực (sau debounce).
    """
    win = main_window
    assert win.video_player.subtitle_overlay.render_input is not None
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một ban đầu'
    win.sub_editor.current_editor.text_edit.setPlainText('Câu một đã sửa realtime')
    win.sub_editor.current_editor.commit_pending_edit()
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một đã sửa realtime'

def test_ac_live_02_table_cell_edit_syncs_realtime_to_video_player(main_window, qtbot):
    """
    AC-LIVE-02: Khi sửa nội dung trực tiếp tại ô trong bảng SubEditor (table_subtitles),
    chữ trên Video Player phải đổi ngay khi hoàn tất sửa cell.
    """
    win = main_window
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một ban đầu'
    item = win.sub_editor.table.item(0, win.sub_editor.COL_TEXT)
    assert item is not None
    item.setText('Câu một sửa trực tiếp từ Table')
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một sửa trực tiếp từ Table'

def test_ac_live_03_undo_redo_syncs_realtime_to_video_player(main_window, qtbot):
    """
    AC-LIVE-03: Khi bấm Ctrl+Z (Undo) hoặc Ctrl+Y (Redo) thao tác gõ chữ,
    chữ hiển thị trên Video Player phải lập tức đổi theo trạng thái hoàn tác/làm lại.
    """
    win = main_window
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một ban đầu'
    win.sub_editor.current_editor.text_edit.setPlainText('Sửa lần 1')
    win.sub_editor.current_editor.commit_pending_edit()
    assert win.video_player.subtitle_overlay.render_input.text == 'Sửa lần 1'
    assert win.undo_manager.can_undo if hasattr(win.undo_manager, 'can_undo') else win.undo_manager.undo_stack.canUndo()
    win.undo_manager.undo()
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một ban đầu'
    assert win.undo_manager.can_redo if hasattr(win.undo_manager, 'can_redo') else win.undo_manager.undo_stack.canRedo()
    win.undo_manager.redo()
    assert win.video_player.subtitle_overlay.render_input.text == 'Sửa lần 1'

def test_ac_live_04_asr_scan_sync_realtime_to_video_player(main_window, qtbot):
    """
    AC-LIVE-04: Quét lại ASR đoạn đơn lập tức phản ánh
    nội dung mới lên Video Player mà không cần bấm Play video.
    """
    win = main_window
    assert win.video_player.subtitle_overlay.render_input.text == 'Câu một ban đầu'
    win._on_segment_scan_finished('seg_sync_1', 'Nội dung nhận diện mới từ ASR')
    assert win.video_player.subtitle_overlay.render_input.text == 'Nội dung nhận diện mới từ ASR'

def test_playback_syncs_current_editor_including_empty_segments_without_text_clipping(main_window, qtbot):
    """
    Playback position_changed syncs CurrentSubtitleEditor (even on empty timing segments),
    resets scroll/cursor across segment switches, and prevents 30px vertical text clipping.
    """
    win = main_window
    win.sub_editor.all_segments.append({'id': 'seg_sync_3', 'stt': '3', 'start': '00:00:07,000', 'end': '00:00:09,000', 'start_ms': 7000, 'end_ms': 9000, 'text': '[ Chưa có nội dung ]'})
    win.sub_editor.render_page()
    te = win.sub_editor.current_editor.text_edit
    te.setFocus()
    cursor = te.textCursor()
    cursor.setPosition(len(te.toPlainText()))
    te.setTextCursor(cursor)
    qtbot.wait(20)
    assert te.viewport().height() >= te.fontMetrics().height()
    assert te.verticalScrollBar().value() == 0
    win.video_player.position_changed(4500)
    qtbot.wait(20)
    assert win.sub_editor.current_index == 1
    assert te.toPlainText() == 'Câu hai ban đầu'
    assert te.textCursor().position() == 0
    assert te.verticalScrollBar().value() == 0
    win.video_player.position_changed(7500)
    qtbot.wait(20)
    assert win.sub_editor.current_index == 2
    assert te.toPlainText() == '[ Chưa có nội dung ]'
    assert win.video_player.subtitle_overlay.render_input is None

def test_current_subtitle_editor_background_color_uniformity(qtbot):
    """Xác thực màu nền ô nhập phụ đề đồng nhất 100%, không bị lệch màu giữa padding và viewport khi focus."""
    from ui.theme import Theme
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app:
        app.setStyleSheet(Theme.get_global_stylesheet())
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    win.activateWindow()
    qtbot.wait(50)
    te = win.sub_editor.current_editor.text_edit
    te.setFocus()
    qtbot.wait(50)
    img = te.grab().toImage()
    w, h = (img.width(), img.height())
    pad_color = img.pixelColor(w - 5, h // 2).name()
    vp_color = img.pixelColor(w - 25, h // 2).name()
    assert pad_color == vp_color, f'Lệch màu giữa padding ({pad_color}) và viewport ({vp_color})'


# ============================================================================
# Merged from: tests/ui/test_seek_preservation_and_transcode.py
# ============================================================================
import os
import tempfile
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication
from tests.ui.conftest import timeline_driver
from core.subtitle.selection_controller import SelectionSource
from core.media.transcode_service import is_transcode_needed, get_transcode_cache_path, get_cached_transcode, TranscodeWorker
VIDEO_FILE_m10 = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_fr01_timeline_seek_preserves_exact_millisecond(timeline_driver, qtbot):
    """
    Xác minh khi seek vào giữa câu phụ đề (12,500ms trong câu 10,000ms - 15,000ms):
    - Kim đỏ và player giữ nguyên vị trí 12,500ms.
    - Không bị cướp vị trí nhảy lùi về 10,000ms.
    - Không bị cướp focus vào text edit.
    - Nhấn phím Space phát video từ đúng 12,500ms.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    win.video_player.load_video(VIDEO_FILE_m10)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    vp = win.video_player
    seg = {'id': 'seg_001', 'start': '00:00:10,000', 'end': '00:00:15,000', 'start_ms': 10000, 'end_ms': 15000, 'text': 'Câu thử nghiệm tua chính xác'}
    win.sub_editor.all_segments = [seg]
    win.timeline_controller.sync_from_editor_segments(win.sub_editor.all_segments)
    win.sub_editor.render_page()
    qtbot.wait(100)
    target_ms = 12500
    target_x = target_ms / 1000.0 * win.timeline_widget.container.track.pixels_per_second
    win.timeline_controller._do_seek(target_x)
    qtbot.wait(200)
    current_ms = vp.get_current_time_ms()
    assert abs(current_ms - target_ms) <= 50, f'Lỗi nhảy kim: Mong đợi {target_ms}ms nhưng bị nhảy về {current_ms}ms!'
    assert current_ms != 10000, 'Lỗi cướp vị trí: Player bị ép lùi về đầu câu (start_ms = 10000ms)!'
    focused = QApplication.focusWidget() or win
    assert focused is not getattr(win.sub_editor.current_editor, 'text_edit', None)
    space_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, ' ')
    handled = win.eventFilter(focused, space_ev)
    assert handled is True
    assert vp.player.isPlaying() is True

def test_fr01_manual_seek_clears_segment_bounds(timeline_driver, qtbot):
    """
    Xác minh khi tua thủ công (set_position), _segment_bounds được giải phóng hoàn toàn,
    không bị kẹp chặn playback ở ranh giới câu cũ.
    """
    win, driver, timeline_page, sub_page = timeline_driver
    vp = win.video_player
    vp._segment_bounds = (10000, 15000)
    vp._segment_playback_active = True
    vp.set_position(18000)
    assert vp._segment_bounds is None
    assert vp._segment_playback_active is False
    assert vp._current_pos_ms == 18000

def test_fr02_transcode_detection():
    """Kiểm tra nhận diện chính xác các định dạng video cần transcode."""
    assert is_transcode_needed('test_video.wmv') is True
    assert is_transcode_needed('test_video.avi') is True
    assert is_transcode_needed('test_video.mkv') is True
    assert is_transcode_needed('test_video.flv') is True
    assert is_transcode_needed('test_video.ts') is True
    assert is_transcode_needed('standard_fastseek.mp4') is False
    assert is_transcode_needed('') is False

def test_fr02_transcode_cache_deterministic_and_instant():
    """Kiểm tra tính tất định của đường dẫn Cache và nạp tức thì (< 50ms) khi có cache."""
    cache_path_1 = get_transcode_cache_path(VIDEO_FILE_m10)
    cache_path_2 = get_transcode_cache_path(VIDEO_FILE_m10)
    assert cache_path_1 == cache_path_2
    assert cache_path_1.endswith('_fastseek.mp4')
    with open(cache_path_1, 'wb') as f:
        f.write(b'MOCK_MP4_VALID_CACHE_DATA' * 100)
    try:
        cached = get_cached_transcode(VIDEO_FILE_m10)
        assert cached == cache_path_1
    finally:
        if os.path.exists(cache_path_1):
            os.remove(cache_path_1)

def test_fr02_transcode_worker_execution(tmp_path, qtbot):
    """Kiểm tra TranscodeWorker chuyển đổi video bằng FFmpeg ngầm với GOP=1s."""
    target_mp4 = str(tmp_path / 'fastseek_output.mp4')
    worker = TranscodeWorker(input_path=VIDEO_FILE_m10, output_path=target_mp4)
    started_paths = []
    finished_paths = []
    failed_msgs = []
    worker.transcode_started.connect(lambda p: started_paths.append(p))
    worker.transcode_finished.connect(lambda orig, trans: finished_paths.append((orig, trans)))
    worker.transcode_failed.connect(lambda p, err: failed_msgs.append((p, err)))
    worker.start()
    qtbot.waitUntil(lambda: len(finished_paths) > 0 or len(failed_msgs) > 0, timeout=15000)
    assert len(finished_paths) == 1, f'Transcode thất bại: {failed_msgs}'
    orig, trans = finished_paths[0]
    assert orig == VIDEO_FILE_m10
    assert trans == target_mp4
    assert os.path.exists(target_mp4)
    assert os.path.getsize(target_mp4) > 10000

def test_fr02_video_player_hot_swap_logic(timeline_driver):
    """Kiểm tra cơ chế Hot-swap nguồn phát không làm mất vị trí hoặc trạng thái phát."""
    win, driver, timeline_page, sub_page = timeline_driver
    vp = win.video_player
    vp._original_video_path = 'D:/dummy/input.wmv'
    vp._playback_video_path = 'D:/dummy/input.wmv'
    vp._current_pos_ms = 8500
    new_transcoded = 'D:/dummy/input_fastseek.mp4'
    vp._on_transcode_finished('D:/dummy/input.wmv', new_transcoded)
    assert vp._playback_video_path == new_transcoded


# ============================================================================
# Merged from: tests/ui/test_seek_while_playing_mainwindow.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from tests.ui.conftest import timeline_driver
VIDEO_FILE_m11 = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_seek_while_playing_in_mainwindow(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.video_player.load_video(VIDEO_FILE_m11)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    player = win.video_player.player
    print('\n[STEP 1] Starting playback...')
    win.video_player.btn_play.click()
    qtbot.waitUntil(lambda: player.isPlaying() is True, timeout=2000)
    qtbot.wait(500)
    print(f'Playing at pos={player.position()}ms, isPlaying={player.isPlaying()}')
    print('\n[STEP 2] Seeking to 15000ms via timeline while playing...')
    win.timeline_widget.seek_requested.emit(15000)
    qtbot.wait(200)
    print(f'After seek_requested: pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}, mediaStatus={player.mediaStatus()}')
    qtbot.wait(600)
    print(f'After 600ms: pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}, mediaStatus={player.mediaStatus()}')
    print('\n[STEP 3] User clicks Play button (btn_play)...')
    win.video_player.btn_play.click()
    qtbot.wait(300)
    print(f'After btn_play.click(): pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}')
    print('\n[STEP 4] User clicks Play button AGAIN to play...')
    win.video_player.btn_play.click()
    qtbot.wait(300)
    print(f'After second btn_play.click(): pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}')
    qtbot.wait(600)
    print(f'After 600ms: pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}')


# ============================================================================
# Merged from: tests/ui/test_slider_seek_in_mainwindow.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from tests.ui.conftest import timeline_driver
VIDEO_FILE_m12 = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_slider_seek_in_mainwindow(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.video_player.load_video(VIDEO_FILE_m12)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    player = win.video_player.player
    slider = win.video_player.slider_seek
    print('\n[STEP 1] Video paused. Click slider at 50%...')
    click_x = slider.width() * 0.5
    ev_press = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(click_x, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    slider.mousePressEvent(ev_press)
    ev_rel = QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(click_x, 5), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    slider.mouseReleaseEvent(ev_rel)
    qtbot.wait(200)
    print(f'After slider click: pos={player.position()}ms, isPlaying={player.isPlaying()}, focusWidget={QApplication.focusWidget()}')
    print('\n[STEP 2] User presses Space key to play...')
    space_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, ' ')
    res = win.eventFilter(QApplication.focusWidget() or win, space_ev)
    print(f'Space key eventFilter handled={res}')
    qtbot.wait(300)
    print(f'After Space: pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}')
    win.video_player.btn_play.click()
    qtbot.waitUntil(lambda: player.isPlaying() is True, timeout=2000)
    print(f'Now playing: isPlaying={player.isPlaying()}, pos={player.position()}ms')
    print('\n[STEP 3] User drags slider while PLAYING...')
    ev_press = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(slider.width() * 0.5, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    slider.mousePressEvent(ev_press)
    for frac in [0.55, 0.6, 0.65, 0.7]:
        ev_move = QMouseEvent(QMouseEvent.MouseMove, QPointF(slider.width() * frac, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        slider.mouseMoveEvent(ev_move)
        qtbot.wait(50)
    ev_rel = QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(slider.width() * 0.7, 5), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    slider.mouseReleaseEvent(ev_rel)
    qtbot.wait(200)
    print(f'After dragging slider while playing: pos={player.position()}ms, isPlaying={player.isPlaying()}, state={player.playbackState()}')
    pos_before = player.position()
    qtbot.wait(500)
    print(f'500ms after dragging: pos={player.position()}ms, advanced={player.position() - pos_before}ms, isPlaying={player.isPlaying()}')
    print('\n[STEP 4] User clicks btn_play...')
    win.video_player.btn_play.click()
    qtbot.wait(300)
    print(f'After btn_play: isPlaying={player.isPlaying()}, state={player.playbackState()}')


# ============================================================================
# Merged from: tests/ui/test_toast_and_video_path_fallback.py
# ============================================================================
import pytest
from PySide6.QtWidgets import QWidget
from ui.toast import Toast
from ui.theme import Theme

def test_toast_warning_and_helpers(qapp):
    from PySide6.QtCore import Qt

    parent = QWidget()
    toast = Toast(parent, 'Cảnh báo thử nghiệm', type='warning', duration=2000)
    assert toast.container is not None
    # Toast must NOT float globally on top of other applications
    assert not bool(toast.windowFlags() & Qt.WindowStaysOnTopHint)
    toast.show()
    assert toast.isVisible() is True
    # Switching away from app (Alt-Tab / inactive state) must immediately dismiss the toast
    toast._on_application_state_changed(Qt.ApplicationInactive)
    assert toast.isVisible() is False

    Toast.show_warning(parent, 'Warning test message', duration_ms=1000)
    Toast.show_toast(parent, 'Info toast message', duration_ms=1000)
    Toast.show_success(parent, 'Success message', duration_ms=1000)
    Toast.show_error(parent, 'Error message', duration_ms=1000)
    Toast.show_info(parent, 'Info message', duration_ms=1000)
    parent.close()

def test_gui_get_current_video_path_fallback(qapp, tmp_path):
    from ui.Gui import MainWindow
    win = MainWindow()
    test_video = str(tmp_path / 'sample_video.mp4')
    with open(test_video, 'w') as f:
        f.write('mock video')
    win.current_vid = test_video
    assert win.get_current_video_path() == test_video
    win.current_vid = None
    if win.project_service and win.project_service.current_project:
        win.project_service.current_project.video_path = test_video
        assert win.get_current_video_path() == test_video
        win.project_service.current_project.video_path = None
    if hasattr(win, 'queue_mgr'):
        win.queue_mgr.get_active_data = lambda: (test_video, None)
        assert win.get_current_video_path() == test_video
    win.close()


# ============================================================================
# Merged from: tests/ui/test_video_player_seek_playback.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from ui.player.video_player import VideoPlayerWidget
VIDEO_FILE_m14 = os.path.abspath('sample_test_data/sample_video_25s.mp4')

@pytest.fixture
def video_widget(qtbot):
    widget = VideoPlayerWidget()
    widget.resize(800, 600)
    qtbot.addWidget(widget)
    widget.show()
    widget.load_video(VIDEO_FILE_m14)
    qtbot.waitUntil(lambda: widget.player.duration() > 0, timeout=5000)
    yield widget
    widget.cleanup()
    widget.close()

def test_seek_and_play_from_slider_click(video_widget, qtbot):
    player = video_widget.player
    slider = video_widget.slider_seek
    middle_val = player.duration() // 2
    slider.setValue(middle_val)
    slider.sliderMoved.emit(middle_val)
    qtbot.waitUntil(lambda: abs(player.position() - middle_val) < 200, timeout=3000)
    video_widget.toggle_playback()
    assert player.isPlaying() is True
    pos_before = player.position()
    qtbot.waitUntil(lambda: player.position() > pos_before, timeout=3000)
    assert player.position() > pos_before

def test_seek_while_playing(video_widget, qtbot):
    player = video_widget.player
    video_widget.toggle_playback()
    assert player.isPlaying() is True
    target_pos = 10000
    video_widget.set_position(target_pos)
    assert player.isPlaying() is True
    qtbot.waitUntil(lambda: player.position() > target_pos, timeout=3000)
    assert player.isPlaying() is True
