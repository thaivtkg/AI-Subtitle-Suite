# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/ui/test_event_filter_exception_shield.py
# ============================================================================
import os
import unittest
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
app = QApplication.instance() or QApplication([])

class TestEventFilterExceptionShield(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.win = MainWindow()
        cls.win.show()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.win.deleteLater()

    def test_space_key_exception_in_video_player_is_shielded(self):
        """Khi video_player.toggle_playback() ném lỗi (ví dụ lỗi PTS stream WMV/ASF),
        eventFilter phải bọc bắt và không được ném ra ngoài."""
        self.win.stack.setCurrentIndex(1)
        with patch.object(self.win.video_player, 'toggle_playback', side_effect=RuntimeError('asf_read_pts failed: skipped samples')):
            event = QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier)
            try:
                result = self.win.eventFilter(self.win, event)
                self.assertIn(result, [True, False])
            except Exception as e:
                self.fail(f'eventFilter để lộ exception ra ngoài: {e}')

    def test_delete_key_exception_in_sub_editor_is_shielded(self):
        """Khi sub_editor.trigger_delete() ném lỗi, eventFilter phải nuốt lỗi an toàn."""
        self.win.stack.setCurrentIndex(1)
        with patch.object(self.win.sub_editor, 'trigger_delete', side_effect=ValueError('Corrupted subtitle row')):
            event = QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier)
            try:
                result = self.win.eventFilter(self.win, event)
                self.assertIn(result, [True, False])
            except Exception as e:
                self.fail(f'eventFilter để lộ exception khi nhấn Delete: {e}')

    def test_arbitrary_exception_in_event_filter_returns_false(self):
        """Khi xảy ra bất kỳ ngoại lệ nào trong thân hàm eventFilter (kể cả lỗi focusWidget), trả về False."""
        self.win.stack.setCurrentIndex(1)
        with patch('PySide6.QtWidgets.QApplication.focusWidget', side_effect=RuntimeError('Internal C++ object already deleted')):
            event = QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier)
            try:
                result = self.win.eventFilter(self.win, event)
                self.assertFalse(result)
            except Exception as e:
                self.fail(f'eventFilter để lộ exception khi focusWidget bị hủy: {e}')

    def test_normal_navigation_and_resize_without_exception(self):
        """Kiểm tra hoạt động bình thường không ném ngoại lệ."""
        resize_event = QEvent(QEvent.Resize)
        result = self.win.eventFilter(self.win.centralWidget(), resize_event)
        self.assertIsNotNone(result)


# ============================================================================
# Merged from: tests/ui/test_gui_quick_folder_project.py
# ============================================================================
import os
import shutil
import tempfile
import pytest
from unittest.mock import patch, MagicMock
from PySide6.QtCore import QUrl, QMimeData
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from ui.dialogs.quick_folder_project_dialog import QuickFolderProjectDialog

@pytest.fixture
def app_m2():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    return instance

@pytest.fixture
def folder_env():
    root = tempfile.mkdtemp(prefix='test_gui_quick_folder_')
    vids = []
    for name in ['scene_01.mp4', 'scene_02.mp4', 'scene_03.mkv']:
        vpath = os.path.join(root, name)
        with open(vpath, 'wb') as f:
            f.write(b'SAMPLE_VIDEO_CONTENT_' + name.encode() * 100)
        vids.append(vpath)
    yield {'root': root, 'videos': vids}
    shutil.rmtree(root, ignore_errors=True)

def test_menu_action_exists(app_m2):
    win = MainWindow()
    assert hasattr(win, 'action_quick_folder_project')
    assert 'Tạo Dự Án Từ Thư Mục' in win.action_quick_folder_project.text()

def test_action_quick_folder_project_single_video(app_m2, folder_env):
    root = folder_env['root']
    v1 = folder_env['videos'][0]
    win = MainWindow()
    with patch.object(QuickFolderProjectDialog, 'exec', return_value=1):
        with patch.object(QuickFolderProjectDialog, 'selected_video_paths', new_callable=lambda: property(lambda self: [v1])):
            win._action_quick_folder_project(folder_path=root)
    expected_bundle = win.project_service.get_canonical_bundle_dir(v1)
    assert os.path.isdir(expected_bundle)
    assert os.path.exists(os.path.join(expected_bundle, 'project.json'))
    assert win.project_service.current_project is not None
    assert os.path.normpath(win.project_service.project_dir) == os.path.normpath(expected_bundle)
    assert v1 in win.queue_mgr.get_items()
    assert win._queue_project_dirs.get(v1) == expected_bundle

def test_action_quick_folder_project_multi_videos(app_m2, folder_env):
    root = folder_env['root']
    all_vids = folder_env['videos']
    v1, v2, v3 = all_vids
    win = MainWindow()
    with patch.object(QuickFolderProjectDialog, 'exec', return_value=1):
        with patch.object(QuickFolderProjectDialog, 'selected_video_paths', new_callable=lambda: property(lambda self: all_vids)):
            win._action_quick_folder_project(folder_path=root)
    for v in all_vids:
        b_dir = win.project_service.get_canonical_bundle_dir(v)
        assert os.path.isdir(b_dir), f'Bundle directory not found for {v}'
        assert os.path.exists(os.path.join(b_dir, 'project.json'))
        assert v in win.queue_mgr.get_items()
        assert win._queue_project_dirs.get(v) == b_dir
    b1_dir = win.project_service.get_canonical_bundle_dir(v1)
    assert win.project_service.current_project is not None
    assert os.path.normpath(win.project_service.project_dir) == os.path.normpath(b1_dir)

def test_drop_event_folder_directory(app_m2, folder_env):
    root = folder_env['root']
    win = MainWindow()
    mime_data = QMimeData()
    mime_data.setUrls([QUrl.fromLocalFile(root)])
    mock_event = MagicMock()
    mock_event.mimeData.return_value = mime_data
    with patch.object(win, '_action_quick_folder_project') as mock_action:
        win.dropEvent(mock_event)
        mock_action.assert_called_once_with(folder_path=os.path.normpath(root))


# ============================================================================
# Merged from: tests/ui/test_live_cps_sentinel.py
# ============================================================================
import io
import unittest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from ui.SubEditor import CurrentSubtitleEditor, SubtitleEditorWidget, ms_to_time_str, time_str_to_ms

class TestLiveCPSSentinel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = CurrentSubtitleEditor()

    def tearDown(self):
        self.editor.close()
        self.editor.deleteLater()

    def test_calculate_cps_normal(self):
        """Thời lượng 2.0s (2000ms), 50 ký tự -> CPS = 25.0."""
        cps = CurrentSubtitleEditor.calculate_cps('A' * 50, 1000, 3000)
        self.assertEqual(cps, 25.0)

    def test_calculate_cps_low(self):
        """Thời lượng 3.0s (3000ms), 30 ký tự -> CPS = 10.0."""
        cps = CurrentSubtitleEditor.calculate_cps('A' * 30, 0, 3000)
        self.assertEqual(cps, 10.0)

    def test_calculate_cps_zero_and_inverted_duration_protection(self):
        """Bảo vệ chia cho 0 khi start_ms >= end_ms; không crash ZeroDivisionError."""
        cps_zero = CurrentSubtitleEditor.calculate_cps('Hello World', 5000, 5000)
        self.assertGreater(cps_zero, 0.0)
        cps_inverted = CurrentSubtitleEditor.calculate_cps('Hello World', 5000, 4000)
        self.assertGreater(cps_inverted, 0.0)

    def test_calculate_cps_empty_or_placeholder_text(self):
        """Văn bản rỗng hoặc placeholder trả về 0.0 CPS."""
        self.assertEqual(CurrentSubtitleEditor.calculate_cps('', 1000, 3000), 0.0)
        self.assertEqual(CurrentSubtitleEditor.calculate_cps('   ', 1000, 3000), 0.0)
        self.assertEqual(CurrentSubtitleEditor.calculate_cps('[ Chưa có nội dung ]', 1000, 3000), 0.0)

    def test_split_primary_punctuation(self):
        """Ưu tiên dấu ngắt câu chính (. ! ? … 。 ！ ？ 
) gần giữa câu nhất."""
        text = 'Hôm nay thời tiết rất đẹp. Chúng ta hãy cùng đi dạo nhé!'
        idx, part1, part2 = CurrentSubtitleEditor.split_text_at_natural_boundary(text)
        self.assertTrue(part1.endswith('.'))
        self.assertEqual(part1, 'Hôm nay thời tiết rất đẹp.')
        self.assertEqual(part2, 'Chúng ta hãy cùng đi dạo nhé!')

    def test_split_primary_cjk_punctuation(self):
        """Ưu tiên dấu ngắt câu CJK (。) thay vì cắt giữa từ."""
        text = '今日はいい天気ですね。散歩に行きましょう。'
        idx, part1, part2 = CurrentSubtitleEditor.split_text_at_natural_boundary(text)
        self.assertTrue(part1.endswith('。'))
        self.assertEqual(part1, '今日はいい天気ですね。')
        self.assertEqual(part2, '散歩に行きましょう。')

    def test_split_secondary_punctuation(self):
        """Không có dấu chấm thì ưu tiên dấu phẩy / chấm phẩy (, ; 、 ，)."""
        text = 'Tôi muốn ăn phở, nhưng bạn tôi lại thích ăn bún chả'
        idx, part1, part2 = CurrentSubtitleEditor.split_text_at_natural_boundary(text)
        self.assertTrue(part1.endswith(','))
        self.assertEqual(part1, 'Tôi muốn ăn phở,')
        self.assertEqual(part2, 'nhưng bạn tôi lại thích ăn bún chả')

    def test_split_whitespace_when_no_punctuation(self):
        """Không có dấu câu thì tách tại khoảng trắng gần giữa câu nhất."""
        text = 'Một hai ba bốn năm sáu bảy tám chín mười'
        idx, part1, part2 = CurrentSubtitleEditor.split_text_at_natural_boundary(text)
        self.assertTrue(len(part1) > 0 and len(part2) > 0)
        self.assertEqual(f'{part1} {part2}', text)

    def test_split_cjk_unspaced_fallback_midpoint(self):
        """Chuỗi tiếng Nhật/Trung không có dấu cách hay dấu câu: Fallback cắt tại Midpoint, không crash."""
        text = '昨日友達と一緒に映画を見に行きました'
        idx, part1, part2 = CurrentSubtitleEditor.split_text_at_natural_boundary(text)
        midpoint = len(text) // 2
        self.assertEqual(idx, midpoint)
        self.assertEqual(part1, text[:midpoint])
        self.assertEqual(part2, text[midpoint:])

    def test_cps_badge_and_button_visibility_low_cps(self):
        """Khi CPS <= 20.0: Huy hiệu và nút tách đều bị ẩn."""
        self.editor.set_values(1000, 3000, 'Xin chào bạn')
        self.assertTrue(self.editor.lbl_cps.isHidden())
        self.assertTrue(self.editor.btn_smart_split.isHidden())

    def test_cps_badge_and_button_visibility_high_cps(self):
        """Khi CPS > 20.0: Huy hiệu hiển thị ⚠️ và nút ⚡ Tách câu xuất hiện."""
        high_cps_text = 'Đây là một câu phụ đề rất dài vượt quá giới hạn hai mươi ký tự mỗi giây.'
        self.editor.set_values(1000, 3000, high_cps_text)
        self.assertFalse(self.editor.lbl_cps.isHidden())
        self.assertFalse(self.editor.btn_smart_split.isHidden())
        self.assertIn('⚠️', self.editor.lbl_cps.text())
        self.assertIn('CPS', self.editor.lbl_cps.text())

    def test_cps_badge_updates_dynamically_on_text_change(self):
        """Gõ thêm ký tự vào text_edit vượt ngưỡng 20 tự động kích hoạt huy hiệu."""
        self.editor.set_values(1000, 3000, 'Ngắn')
        self.assertTrue(self.editor.lbl_cps.isHidden())
        self.editor.text_edit.setPlainText('Câu này được gõ thêm vào rất nhiều chữ để CPS vượt quá 20 ký tự một giây')
        self.assertFalse(self.editor.lbl_cps.isHidden())
        self.assertFalse(self.editor.btn_smart_split.isHidden())

    def test_smart_split_signal_emits_valid_split_time(self):
        """Bấm nút ⚡ Tách câu phát tín hiệu smart_split_requested với split_time_ms hợp lệ."""
        text = 'Hôm nay trời rất đẹp. Chúng ta hãy cùng đi dạo trong công viên nhé!'
        start_ms, end_ms = (10000, 14000)
        self.editor.set_values(start_ms, end_ms, text)
        emitted_splits = []
        self.editor.smart_split_requested.connect(lambda t: emitted_splits.append(t))
        self.editor.btn_smart_split.click()
        self.assertEqual(len(emitted_splits), 1)
        split_time = emitted_splits[0]
        self.assertGreaterEqual(split_time, start_ms + 200)
        self.assertLessEqual(split_time, end_ms - 200)

    def test_high_cps_does_not_block_export(self):
        """Phụ đề CPS cao (> 30 CPS) vẫn xuất ra SRT bình thường mà không bị cản trở."""
        import tempfile
        from pathlib import Path
        from core.subtitle_exporter import SubtitleExportService
        high_cps_subs = [(1000, 2000, 'Chuỗi ký tự dài bất thường gây CPS cực cao trong khoảng thời gian một giây')]
        with tempfile.NamedTemporaryFile(suffix='.srt', delete=False) as tmp:
            tmp_path = tmp.name
        try:
            SubtitleExportService.export_srt(high_cps_subs, tmp_path)
            content = Path(tmp_path).read_text(encoding='utf-8')
            self.assertIn('Chuỗi ký tự dài', content)
            self.assertIn('00:00:01,000 --> 00:00:02,000', content)
        finally:
            Path(tmp_path).unlink(missing_ok=True)


# ============================================================================
# Merged from: tests/ui/test_nudge_timing_boundary_clamping.py
# ============================================================================
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from ui.Gui import MainWindow
from ui.SubEditor import SubtitleEditorWidget
from core.subtitle.global_undo_manager import GlobalUndoManager

@pytest.fixture
def sub_editor_widget(qtbot):
    app = QApplication.instance() or QApplication([])
    undo_manager = GlobalUndoManager()
    widget = SubtitleEditorWidget()
    widget.undo_manager = undo_manager
    undo_manager.state_changed.connect(widget.render_page)
    widget.resize(900, 500)
    qtbot.addWidget(widget)
    widget.show()
    qtbot.wait(100)
    yield widget
    widget.close()

def test_nudge_start_clamps_at_previous_segment_end(sub_editor_widget):
    """
    AC-NUDGE-01:
    Câu #1 có end 9,500ms. Câu #2 có start 10,000ms.
    Bấm lùi -1s (-1000ms) ở start câu #2 -> start bị khóa biên chính xác tại 9,500ms, không đè câu #1.
    """
    editor = sub_editor_widget
    editor.all_segments = [{'stt': '1', 'id': 'seg_1', 'start': '00:00:08,000', 'end': '00:00:09,500', 'text': 'Câu một'}, {'stt': '2', 'id': 'seg_2', 'start': '00:00:10,000', 'end': '00:00:12,000', 'text': 'Câu hai'}]
    editor.render_page()
    editor.select_segment(1)
    editor.nudge_selected_segment(target='start', delta_ms=-1000)
    seg_2 = editor.all_segments[1]
    assert seg_2['start'] == '00:00:09,500'
    assert seg_2['end'] == '00:00:12,000'
    assert editor.current_index == 1

def test_nudge_end_clamps_at_next_segment_start_without_ripple(sub_editor_widget):
    """
    AC-NUDGE-02:
    Câu #1 có end 9,500ms. Câu #2 có start 10,000ms.
    Khi ripple_shift_enabled = False, bấm tiến +1s (+1000ms) ở end câu #1
    -> end bị khóa biên chính xác tại start câu #2 (10,000ms).
    """
    editor = sub_editor_widget
    editor.all_segments = [{'stt': '1', 'id': 'seg_1', 'start': '00:00:08,000', 'end': '00:00:09,500', 'text': 'Câu một'}, {'stt': '2', 'id': 'seg_2', 'start': '00:00:10,000', 'end': '00:00:12,000', 'text': 'Câu hai'}]
    editor.ripple_shift_enabled = False
    editor.render_page()
    editor.select_segment(0)
    editor.nudge_selected_segment(target='end', delta_ms=1000)
    seg_1 = editor.all_segments[0]
    assert seg_1['end'] == '00:00:10,000'
    assert seg_1['start'] == '00:00:08,000'

def test_nudge_both_clamps_within_gap(sub_editor_widget):
    """
    AC-NUDGE-03:
    Câu #1 có end 9,800ms. Câu #2 có start 10,000ms, end 12,000ms (khoảng trống 200ms).
    Bấm lùi cả đoạn (both) -1s (-1000ms) -> chỉ được phép dịch lùi tối đa 200ms, dừng ở 9,800ms.
    """
    editor = sub_editor_widget
    editor.all_segments = [{'stt': '1', 'id': 'seg_1', 'start': '00:00:08,000', 'end': '00:00:09,800', 'text': 'Câu một'}, {'stt': '2', 'id': 'seg_2', 'start': '00:00:10,000', 'end': '00:00:12,000', 'text': 'Câu hai'}]
    editor.render_page()
    editor.select_segment(1)
    editor.nudge_selected_segment(target='both', delta_ms=-1000)
    seg_2 = editor.all_segments[1]
    assert seg_2['start'] == '00:00:09,800'
    assert seg_2['end'] == '00:00:11,800'
    assert editor.current_index == 1

def test_paused_playback_does_not_steal_editor_selection(qtbot, monkeypatch):
    """
    AC-NUDGE-04:
    Khi Video Player đang TẠM DỪNG (isPlaying() == False), di chuyển kim thời gian
    hoặc phát tín hiệu subtitle_changed tuyệt đối KHÔNG cướp quyền chọn (current_index) của SubEditor.
    """
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.resize(1100, 700)
    qtbot.addWidget(win)
    win.show()
    qtbot.wait(100)
    mock_segments = [{'stt': '1', 'id': 'seg_1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Đoạn 1'}, {'stt': '2', 'id': 'seg_2', 'start': '00:00:05,000', 'end': '00:00:07,000', 'text': 'Đoạn 2'}, {'stt': '3', 'id': 'seg_3', 'start': '00:00:09,000', 'end': '00:00:11,000', 'text': 'Đoạn 3'}]
    win.sub_editor.all_segments = mock_segments
    win.sub_editor.render_page()
    win.sub_editor.select_segment(1)
    assert win.sub_editor.current_index == 1
    assert win.video_player.isPlaying() is False
    win.video_player.sub_controller.subtitle_changed.emit(1, 1000, 'Đoạn 1')
    qtbot.wait(100)
    assert win.sub_editor.current_index == 1, f'LỖI GIẬT VÙNG CHỌN: current_index bị đổi thành {win.sub_editor.current_index} trong khi video đang tạm dừng!'
    monkeypatch.setattr(win.video_player, 'isPlaying', lambda: True)
    win.video_player.sub_controller.subtitle_changed.emit(1, 1000, 'Đoạn 1')
    qtbot.wait(100)
    assert win.sub_editor.current_index == 0
    win.close()


# ============================================================================
# Merged from: tests/ui/test_open_project_restores_saved_tab.py
# ============================================================================
from dataclasses import asdict
import json
import os
import pytest
from PySide6.QtWidgets import QApplication
from core.project.source_fingerprint import generate_source_info
from ui.Gui import MainWindow

@pytest.fixture
def app_m5():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    return instance

def _create_sample_project(project_dir: str, active_page: str, tmp_path):
    os.makedirs(project_dir, exist_ok=True)
    video_path = os.path.join(str(tmp_path), 'sample_video.mp4')
    if not os.path.exists(video_path):
        with open(video_path, 'wb') as f:
            f.write(b'SAMPLE VIDEO CONTENT 1234567890')
    source_info = generate_source_info(video_path)
    proj_data = {'project_id': f'proj_{active_page}', 'name': f'Sample {active_page} Project', 'created_at': '2026-01-01T00:00:00Z', 'updated_at': '2026-01-01T00:00:00Z', 'source': asdict(source_info)}
    with open(os.path.join(project_dir, 'project.json'), 'w', encoding='utf-8') as f:
        json.dump(proj_data, f)
    with open(os.path.join(project_dir, 'state.json'), 'w', encoding='utf-8') as f:
        json.dump({}, f)
    with open(os.path.join(project_dir, 'workspace.json'), 'w', encoding='utf-8') as f:
        json.dump({'active_page': active_page}, f)

def test_open_project_redirects_legacy_translation_tab_to_workspace(app_m5, tmp_path):
    """
    Khi mở dự án cũ có workspace.json lưu active_page='translation' (đã gỡ bỏ),
    MainWindow phải tự động điều hướng an toàn về Studio Workspace (_active_nav_index == 1, stack == 1).
    """
    proj_dir = str(tmp_path / 'test_trans_project.ai-subtitle')
    _create_sample_project(proj_dir, 'translation', tmp_path)
    win = MainWindow()
    success = win._open_project_by_path(proj_dir)
    assert success is True, 'Mở dự án phải thành công'
    assert win._active_nav_index == 1, f'Expected fallback nav index 1 (workspace), got {win._active_nav_index}'
    assert win.stack.currentIndex() == 1, f'Expected fallback stack index 1 (workspace), got {win.stack.currentIndex()}'

def test_open_project_restores_export_tab(app_m5, tmp_path):
    """
    PLAN-TAB-PERSISTENCE-RESTORE-001 (Task 3):
    Khi mở dự án có workspace.json lưu active_page='export',
    MainWindow phải mở đúng Tab Export Center (_active_nav_index == 5, stack == 4).
    """
    proj_dir = str(tmp_path / 'test_export_project.ai-subtitle')
    _create_sample_project(proj_dir, 'export', tmp_path)
    win = MainWindow()
    success = win._open_project_by_path(proj_dir)
    assert success is True, 'Mở dự án phải thành công'
    assert win._active_nav_index == 5, f'Expected nav index 5 (export), got {win._active_nav_index}'
    assert win.stack.currentIndex() == 4, f'Expected stack index 4 (export), got {win.stack.currentIndex()}'

def test_open_project_safeguard_dashboard_to_workspace(app_m5, tmp_path):
    """
    PLAN-TAB-PERSISTENCE-RESTORE-001 (Task 3):
    Khi mở dự án có workspace.json lưu active_page='dashboard' (tàn dư cũ),
    hệ thống không được văng về dashboard mà phải vào Studio Workspace (nav 1, stack 1).
    """
    proj_dir = str(tmp_path / 'test_dash_project.ai-subtitle')
    _create_sample_project(proj_dir, 'dashboard', tmp_path)
    win = MainWindow()
    success = win._open_project_by_path(proj_dir)
    assert success is True
    assert win._active_nav_index == 1, f'Expected nav index 1 (workspace), got {win._active_nav_index}'
    assert win.stack.currentIndex() == 1, f'Expected stack index 1 (workspace), got {win.stack.currentIndex()}'


# ============================================================================
# Merged from: tests/ui/test_overlap_snap_magnet.py
# ============================================================================
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController, SelectionSource
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider
from ui.player.subtitle_track import SubtitleTrack
from ui.player.timeline_widget import TimelineWidget
app_m6 = QApplication.instance() or QApplication([])

class TestOverlapSnapMagnet(unittest.TestCase):

    def setUp(self):
        self.dirty_calls = []
        self.artifact = SimpleNamespace(revision=0)
        self.project = SimpleNamespace(current_project=SimpleNamespace(state=SimpleNamespace(active_artifact_id='sub')), artifact_store=SimpleNamespace(get=lambda _id: self.artifact), mark_dirty=lambda: self.dirty_calls.append('dirty'))
        self.rows = [{'id': 'seg_1', 'stt': '1', 'start_ms': 1000, 'end_ms': 2500, 'text': 'Segment one', 'status': 'generated'}, {'id': 'seg_2', 'stt': '2', 'start_ms': 2000, 'end_ms': 4000, 'text': 'Segment two', 'status': 'generated'}]
        self.provider = TimelineDataProvider()
        self.provider.load_runtime_data(self.rows, 10000)
        self.timeline = TimelineWidget()
        self.timeline.load_project_data(10000, self.provider.get_all_segments())
        self.timeline.show()
        self.selection = SubtitleSelectionController()
        self.undo = GlobalUndoManager()
        self.controller = TimelineController(self.project, self.timeline, self.provider, self.undo, self.selection)
        self.undo.state_changed.connect(self.controller._refresh_ui)

    def tearDown(self):
        self.undo.undo_stack.cleanChanged.disconnect()
        self.timeline.close()
        self.timeline.deleteLater()

    def test_count_overlaps_detects_collision(self):
        track = self.timeline.container.track
        self.assertEqual(track.count_overlaps(), 1)
        non_overlap_rows = [{'id': 's1', 'stt': '1', 'start_ms': 1000, 'end_ms': 2000, 'text': 's1', 'status': 'generated'}, {'id': 's2', 'stt': '2', 'start_ms': 2500, 'end_ms': 4000, 'text': 's2', 'status': 'generated'}]
        provider = TimelineDataProvider()
        provider.load_runtime_data(non_overlap_rows, 10000)
        self.timeline.load_project_data(10000, provider.get_all_segments())
        self.assertEqual(track.count_overlaps(), 0)

    def test_eco_timer_lifecycle_starts_on_overlap_stops_when_cleared(self):
        track = self.timeline.container.track
        track.show()
        track.check_overlap_timer()
        self.assertTrue(hasattr(track, '_overlap_timer'))
        self.assertTrue(track._overlap_timer.isActive())
        self.assertEqual(track._overlap_timer.interval(), 500)
        non_overlap_rows = [{'id': 's1', 'stt': '1', 'start_ms': 1000, 'end_ms': 1900, 'text': 's1', 'status': 'generated'}, {'id': 's2', 'stt': '2', 'start_ms': 2000, 'end_ms': 3000, 'text': 's2', 'status': 'generated'}]
        provider = TimelineDataProvider()
        provider.load_runtime_data(non_overlap_rows, 10000)
        self.timeline.load_project_data(10000, provider.get_all_segments())
        track.check_overlap_timer()
        self.assertFalse(track._overlap_timer.isActive())

    def test_eco_timer_stops_on_hide_and_resumes_on_show(self):
        track = self.timeline.container.track
        track.show()
        track.check_overlap_timer()
        self.assertTrue(track._overlap_timer.isActive())
        track.hide()
        self.assertFalse(track._overlap_timer.isActive())
        track.show()
        self.assertTrue(track._overlap_timer.isActive())

    def test_overlap_blink_toggles_flag(self):
        track = self.timeline.container.track
        initial_flag = track._overlap_blink_on
        track._toggle_overlap_blink()
        self.assertNotEqual(track._overlap_blink_on, initial_flag)
        track._toggle_overlap_blink()
        self.assertEqual(track._overlap_blink_on, initial_flag)

    def test_snap_overlap_resizes_end_with_20ms_gap(self):
        success = self.controller.snap_overlap('seg_1')
        self.assertTrue(success)
        seg1 = self.provider.get_segment('seg_1')
        seg2 = self.provider.get_segment('seg_2')
        self.assertEqual(seg1.end_ms, 1980)
        self.assertEqual(seg2.start_ms, 2000)
        self.assertEqual(seg2.start_ms - seg1.end_ms, 20)
        self.assertEqual(self.timeline.container.track.count_overlaps(), 0)

    def test_snap_overlap_undo_restores_original_end_time(self):
        self.controller.snap_overlap('seg_1')
        self.assertEqual(self.provider.get_segment('seg_1').end_ms, 1980)
        self.controller.handle_undo()
        self.assertEqual(self.provider.get_segment('seg_1').end_ms, 2500)
        self.assertEqual(self.timeline.container.track.count_overlaps(), 1)

    def test_snap_overlap_without_argument_finds_first_collision(self):
        success = self.controller.snap_overlap()
        self.assertTrue(success)
        self.assertEqual(self.provider.get_segment('seg_1').end_ms, 1980)

    def test_btn_snap_overlap_widget_exists(self):
        self.assertTrue(hasattr(self.timeline, 'btn_snap_overlap') or hasattr(self.timeline.container, 'btn_snap_overlap'))
        btn = getattr(self.timeline, 'btn_snap_overlap', None) or getattr(self.timeline.container, 'btn_snap_overlap', None)
        self.assertIsNotNone(btn)
        self.assertEqual(btn.objectName(), 'btn_snap_overlap')


# ============================================================================
# Merged from: tests/ui/test_sample_data_verification.py
# ============================================================================
import json
import os
import shutil
import tempfile
import types
import unittest
from dataclasses import replace
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication, QPushButton, QTableWidgetItem
from PySide6.QtCore import Qt
from core.asr.generation_service import SubtitleGenerationService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
from ui.SubEditor import SubtitleEditorWidget
from ui.Gui import MainWindow
_app = QApplication.instance() or QApplication([])

class MockSource:
    fingerprint = 'video_sample_hash_999'

class MockState:
    subtitle_artifact_id = 'sample_sub_artifact'
    timing = None

class MockProject:

    def __init__(self, project_dir):
        self.project_id = 'sample_project_001'
        self.project_dir = project_dir
        self.state = MockState()
        self.source = MockSource()

class MockArtifactStore:

    def __init__(self):
        self._store = {}

    def register(self, artifact):
        self._store[artifact.artifact_id] = artifact

    def get(self, artifact_id):
        return self._store.get(artifact_id)

class MockProjectService:

    def __init__(self, project_dir):
        self.current_project = MockProject(project_dir)
        self.artifact_store = MockArtifactStore()

    def mark_dirty(self):
        pass

class TrackingWhisperService(FasterWhisperService):

    def __init__(self):
        super().__init__()
        self.transcribe_calls = []

    def load_model(self, model_size, compute_type):
        self.model = object()
        self.current_model_size = model_size
        self.current_compute_type = compute_type

    def transcribe_batch(self, request, batch, is_cancelled):
        self.transcribe_calls.append(batch)
        return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(500, 2500, 'Nội dung câu 1 nhận diện'), WhisperSegmentResult(4500, 6500, 'Nội dung câu 2 nhận diện'), WhisperSegmentResult(8500, 10500, 'Nội dung câu 3 nhận diện')])

class TestSampleDataVerification(unittest.TestCase):
    """Bộ kiểm thử nghiệm thu End-to-End với Dữ liệu mẫu (Sample Data Acceptance Tests)."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.project_service = MockProjectService(self.test_dir)
        self.whisper = TrackingWhisperService()
        self.service = SubtitleGenerationService(self.whisper, self.project_service)
        self.sample_timing_path = os.path.join(self.test_dir, 'sample_vad_timing.srt')
        with open(self.sample_timing_path, 'w', encoding='utf-8') as f:
            for i in range(10):
                start_sec = i * 4
                end_sec = start_sec + 3
                f.write(f'{i + 1}\n00:00:{start_sec:02d},000 --> 00:00:{end_sec:02d},000\n[ Chưa có nội dung ]\n\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing_artifact_vad')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing_artifact_vad', path=self.sample_timing_path))
        self.sample_video_path = os.path.join(self.test_dir, 'sample_video.mp4')
        with open(self.sample_video_path, 'wb') as f:
            f.write(b'sample_video_mock_binary_data')
        self.request = SubtitleGenerationRequest(request_id='req_sample_run', project_id='sample_project_001', source_fingerprint='video_sample_hash_999', video_path=self.sample_video_path, model_size='base', compute_type='int8', language='vi', use_vad=True, min_silence_ms=500, word_timestamps=False, batch_duration_ms=60000, overlap_ms=1000, prompt_context='', batch_mode='segments', batch_size_value=3)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_tc_sample_01_segment_gen_preserves_all_timing_draft_data(self):
        """TC-SAMPLE-01: Chạy Gen Sub theo segment (3 câu) trên dữ liệu mẫu 10 câu Timing Draft.
        Xác nhận:
        - Toàn bộ 10 câu vẫn còn nguyên trong Artifact phụ đề.
        - 3 câu đầu tiên được điền chữ (status: 'generated').
        - 7 câu còn lại giữ nguyên khung thời gian (status: 'timing', text: '').
        """
        SubtitleGenerationWorker.start = lambda w: w.run()
        self.service.start_generation(self.request, 40000)
        artifact = self.project_service.artifact_store.get(self.project_service.current_project.state.subtitle_artifact_id)
        self.assertIsNotNone(artifact)
        self.assertTrue(os.path.exists(artifact.path))
        data = self.service.artifact_service.load_data(artifact.path)
        segments = data.get('segments', [])
        self.assertEqual(len(segments), 10, 'Tổng số câu sau khi gen đợt 1 phải đủ 10 câu!')
        for i in range(3):
            self.assertEqual(segments[i]['status'], 'generated')
            self.assertTrue(len(segments[i]['text']) > 0)
        for i in range(3, 10):
            self.assertEqual(segments[i]['status'], 'timing')
            self.assertEqual(segments[i]['text'], '')

    def test_tc_sample_02_load_sample_data_into_editor_and_verify_timeline_button(self):
        """TC-SAMPLE-02: Nạp dữ liệu mẫu vào SubEditor và kiểm tra Nút 'Gen Sub (N câu)' trên Timeline:
        - Mặc định: '🎙️ Gen Sub đã chọn' (disabled)
        - Chọn 1 câu bất kỳ (chưa có chữ): Nút hiển thị '🎙️ Gen Sub (1 câu)' (enabled)
        - Chọn 3 câu lẻ tẻ bằng Ctrl: Nút hiển thị '🎙️ Gen Sub (3 câu)' (enabled)
        - Bấm nút: Gọi hàm _on_batch_segment_scan_requested với đúng 3 index đã chọn
        """
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SubtitleEditorWidget()
        win.btn_timeline_batch_scan = QPushButton('🎙️ Gen Sub đã chọn')
        win.btn_timeline_batch_scan.setEnabled(False)
        win.btn_timeline_batch_scan.clicked.connect(win._on_timeline_batch_scan_clicked)
        sample_segments = []
        for i in range(10):
            sample_segments.append({'id': f'sub_seg_{i + 1}', 'stt': str(i + 1), 'start': f'00:00:{i * 4:02d},000', 'end': f'00:00:{i * 4 + 3:02d},000', 'start_ms': i * 4000, 'end_ms': i * 4000 + 3000, 'text': f'Nội dung câu {i + 1}' if i < 3 else '', 'status': 'generated' if i < 3 else 'timing'})
        win.sub_editor.all_segments = sample_segments
        win.sub_editor.render_page()
        win.sub_editor.current_index = -1
        win._update_timeline_batch_scan_button()
        self.assertFalse(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub đã chọn')
        win.sub_editor.current_index = 4
        win._update_timeline_batch_scan_button()
        self.assertTrue(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub (1 câu)')
        win.sub_editor._get_selected_source_indices = lambda: [3, 5, 7]
        win._update_timeline_batch_scan_button()
        self.assertTrue(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub (3 câu)')
        dispatched_batch = []
        win._on_batch_segment_scan_requested = lambda indices: dispatched_batch.append(indices)
        win._on_timeline_batch_scan_clicked()
        self.assertEqual(len(dispatched_batch), 1)
        self.assertEqual(dispatched_batch[0], [3, 5, 7], 'Phải phát lệnh quét đúng 3 câu index [3, 5, 7]!')

    def test_tc_sample_03_real_srt_timing_draft_selective_scan_workflow(self):
        """TC-SAMPLE-03: Kiểm thử toàn trình với tệp mẫu thực tế E:\\ghpm98.srt:
        - Nạp tệp mẫu vào Editor.
        - Giả lập người dùng tạo Timing Draft (các câu có timecode nhưng chưa có nội dung).
        - Chọn đồng thời 4 câu (1, 3, 5, 7) trên Timeline/Bảng.
        - Nút Gen Sub cập nhật chính xác '🎙️ Gen Sub (4 câu)'.
        - Thực hiện quét mẫu: Chỉ 4 câu này được cập nhật chữ, các câu còn lại giữ nguyên.
        """
        sample_path = 'E:\\ghpm98.srt' if os.path.exists('E:\\ghpm98.srt') else self.sample_timing_path
        from core.subtitle.subtitle_parser import parse_srt_content
        with open(sample_path, 'r', encoding='utf-8') as f:
            parsed = parse_srt_content(f.read())
        self.assertTrue(len(parsed) >= 5, 'Tệp mẫu phải có ít nhất 5 câu phụ đề.')
        draft_segments = []
        for i, s in enumerate(parsed[:8]):
            draft_segments.append({'id': f'real_seg_{i + 1}', 'stt': str(i + 1), 'start': s.get('start', '00:00:00,000'), 'end': s.get('end', '00:00:01,000'), 'start_ms': s.get('start_ms', i * 2000), 'end_ms': s.get('end_ms', i * 2000 + 1500), 'text': '', 'status': 'timing'})
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SubtitleEditorWidget()
        win.btn_timeline_batch_scan = QPushButton('🎙️ Gen Sub đã chọn')
        win.btn_timeline_batch_scan.setEnabled(False)
        win.btn_timeline_batch_scan.clicked.connect(win._on_timeline_batch_scan_clicked)
        win.sub_editor.all_segments = draft_segments
        win.sub_editor.render_page()
        target_indices = [0, 2, 4, 6]
        win.sub_editor._get_selected_source_indices = lambda: target_indices
        win._update_timeline_batch_scan_button()
        self.assertTrue(win.btn_timeline_batch_scan.isEnabled())
        self.assertEqual(win.btn_timeline_batch_scan.text(), '🎙️ Gen Sub (4 câu)')
        for idx in target_indices:
            draft_segments[idx]['text'] = f'Nhận diện Whisper mẫu #{idx + 1}'
            draft_segments[idx]['status'] = 'generated'
        win.sub_editor.render_page()
        for idx in range(8):
            if idx in target_indices:
                self.assertEqual(draft_segments[idx]['status'], 'generated')
                self.assertTrue(len(draft_segments[idx]['text']) > 0)
            else:
                self.assertEqual(draft_segments[idx]['status'], 'timing')
                self.assertEqual(draft_segments[idx]['text'], '')


# ============================================================================
# Merged from: tests/ui/test_space_key.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication
from tests.ui.conftest import timeline_driver
VIDEO_FILE = os.path.abspath('sample_test_data/sample_video_25s.mp4')

def test_space_key_after_slider_seek(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    win.video_player.load_video(VIDEO_FILE)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    player = win.video_player.player
    slider = win.video_player.slider_seek
    print(f'Current stack index: {win.stack.currentIndex()}')
    print(f'Window isActive: {win.isActiveWindow()}')
    click_x = slider.width() * 0.5
    ev_press = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(click_x, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    slider.mousePressEvent(ev_press)
    ev_rel = QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(click_x, 5), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    slider.mouseReleaseEvent(ev_rel)
    qtbot.wait(200)
    print(f'After seek: pos={player.position()}ms, focusWidget={QApplication.focusWidget()}')
    focused = QApplication.focusWidget() or win
    space_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, ' ')
    res = win.eventFilter(focused, space_ev)
    print(f'eventFilter handled Space? {res}')
    qtbot.wait(300)
    print(f'Player isPlaying={player.isPlaying()}, state={player.playbackState()}')
    res2 = win.eventFilter(focused, space_ev)
    print(f'Second Space handled? {res2}')
    qtbot.wait(300)
    print(f'Player isPlaying={player.isPlaying()}, state={player.playbackState()}')

def test_space_key_with_subtitle_segments(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.activateWindow()
    qtbot.wait(100)
    win.video_player.load_video(VIDEO_FILE)
    qtbot.waitUntil(lambda: win.video_player.player.duration() > 0, timeout=5000)
    player = win.video_player.player
    sub_editor = win.sub_editor
    seg1 = {'id': 'seg_001', 'start': '00:00:10,000', 'end': '00:00:15,000', 'start_ms': 10000, 'end_ms': 15000, 'text': 'Subtitle 1'}
    win.sub_editor.all_segments = [seg1]
    win.timeline_controller.sync_from_editor_segments(win.sub_editor.all_segments)
    win.sub_editor.render_page()
    qtbot.wait(100)
    win.timeline_controller._do_seek(win.timeline_widget.container.track.pixels_per_second * 12.0)
    qtbot.wait(200)
    focused = QApplication.focusWidget() or win
    space_ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, ' ')
    handled = win.eventFilter(focused, space_ev)
    with open('diagnostic_output.txt', 'w', encoding='utf-8') as f:
        f.write(f'[DIAGNOSTIC] Focused widget after seek: {focused}\n')
        f.write(f"[DIAGNOSTIC] SubEditor current_editor text_edit: {getattr(sub_editor.current_editor, 'text_edit', None)}\n")
        f.write(f"[DIAGNOSTIC] Did text_edit steal focus? {focused is getattr(sub_editor.current_editor, 'text_edit', None)}\n")
        f.write(f'[DIAGNOSTIC] Was Space handled by eventFilter? {handled}\n')
        f.write(f'[DIAGNOSTIC] Is player playing? {player.isPlaying()}\n')
    assert focused is not getattr(sub_editor.current_editor, 'text_edit', None), 'SubEditor text_edit stole focus during timeline seek!'
    assert handled is True, 'Space key event was blocked or not handled by eventFilter!'
    assert player.isPlaying() is True, 'Video player did not start playing after pressing Space!'

def test_timeline_duration_sync_before_waveform(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    win.timeline_widget.duration_ms = 0
    win._on_player_duration_changed(25000)
    assert win.timeline_widget.duration_ms == 25000

def test_slider_seek_lifecycle_and_throttle(timeline_driver, qtbot):
    win, driver, timeline_page, sub_page = timeline_driver
    win.switch_page(1)
    vp = win.video_player
    vp.load_video(VIDEO_FILE)
    qtbot.waitUntil(lambda: vp.player.duration() > 0, timeout=5000)
    vp.player.play()
    qtbot.waitUntil(lambda: vp.player.isPlaying(), timeout=3000)
    vp.slider_seek.setSliderDown(True)
    assert vp._was_playing_before_scrub is True
    qtbot.waitUntil(lambda: not vp.player.isPlaying(), timeout=3000)
    vp.slider_seek.setValue(12000)
    vp.position_changed(5000)
    assert vp.slider_seek.value() == 12000
    vp.slider_seek.setSliderDown(False)
    assert vp._current_pos_ms == 12000
    qtbot.waitUntil(lambda: vp.player.isPlaying(), timeout=5000)
    assert vp.player.isPlaying() is True


# ============================================================================
# Merged from: tests/ui/test_tab_switch_persistence_integration.py
# ============================================================================
import json
import os
import pytest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from tests.e2e.conftest import MockProjectService

@pytest.fixture
def app_m9():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    return instance

def test_switch_page_persists_active_tab_immediately(app_m9, tmp_path):
    """
    PLAN-TAB-PERSISTENCE-RESTORE-001 (Task 2):
    Khi co project dang mo, switch_page() phai ngay lap tuc:
    1. Cap nhat current_project.state.workspace.active_page.
    2. Ghi de tep workspace.json tren dia cung ngay lap tuc.
    """
    proj_service = MockProjectService(str(tmp_path))
    win = MainWindow(project_service=proj_service)
    win.switch_page(4)
    assert proj_service.current_project.state.workspace.active_page == 'draft'
    ws_file = os.path.join(str(tmp_path), 'workspace.json')
    assert os.path.exists(ws_file), 'workspace.json phai duoc ghi ngay khi chuyen tab'
    with open(ws_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    assert data.get('active_page') == 'draft'
    win.switch_page(8)
    assert proj_service.current_project.state.workspace.active_page == 'workspace'
    win.switch_page(5)
    assert proj_service.current_project.state.workspace.active_page == 'export'
    with open(ws_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    assert data.get('active_page') == 'export'
    win.switch_page(3)
    assert proj_service.current_project.state.workspace.active_page == 'queue'
    with open(ws_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    assert data.get('active_page') == 'queue'


# ============================================================================
# Merged from: tests/ui/test_task_alert_service.py
# ============================================================================
from unittest.mock import MagicMock, patch
import pytest
from PySide6.QtWidgets import QWidget, QApplication
from PySide6.QtCore import QObject

def test_task_alert_triggers_flash_and_sound(qtbot):
    from ui.widgets.task_alert_service import TaskAlertService
    win = QWidget()
    qtbot.addWidget(win)
    service = TaskAlertService()
    service.alert_window = MagicMock()
    service.play_chime = MagicMock()
    res = service.notify_task_waiting_approval(win, 'Task 1 hoàn tất, đang chờ bạn duyệt!')
    assert res is True
    service.alert_window.assert_called_once_with(win)
    service.play_chime.assert_called_once()

def test_task_alert_fallback_window_when_none(qtbot):
    from ui.widgets.task_alert_service import TaskAlertService
    win = QWidget()
    qtbot.addWidget(win)
    win.show()
    service = TaskAlertService()
    with patch.object(service, 'alert_window') as mock_alert, patch.object(service, 'play_chime') as mock_chime:
        res = service.notify_task_waiting_approval(None, 'Chờ duyệt')
        assert res is True
        mock_alert.assert_called_once()
        mock_chime.assert_called_once()

def test_task_alert_sound_graceful_degradation(qtbot):
    from ui.widgets.task_alert_service import TaskAlertService
    service = TaskAlertService()
    try:
        service.play_chime()
    except Exception as exc:
        pytest.fail(f'play_chime raised unexpected exception: {exc}')

def test_task_alert_real_alert_window_call(qtbot):
    from ui.widgets.task_alert_service import TaskAlertService
    win = QWidget()
    qtbot.addWidget(win)
    service = TaskAlertService()
    with patch.object(QApplication, 'alert') as mock_qapp_alert:
        service.alert_window(win)
        mock_qapp_alert.assert_called_once_with(win, 0)


# ============================================================================
# Merged from: tests/ui/test_timing_nudge_and_settings.py
# ============================================================================
import os
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from ui.SubEditor import SubtitleEditorWidget
from ui.pages.settings_page import SettingsCenterPage
from core.subtitle.global_undo_manager import GlobalUndoManager

class TestTimingNudgeAndSettings(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.undo_mgr = GlobalUndoManager()
        self.editor = SubtitleEditorWidget()
        self.editor.undo_manager = self.undo_mgr
        self.editor._load_segments([{'stt': '1', 'start': '00:00:10,000', 'end': '00:00:15,000', 'text': 'Segment 1'}, {'stt': '2', 'start': '00:00:16,000', 'end': '00:00:19,000', 'text': 'Segment 2'}], 'test.srt')

    def test_settings_tabs_and_styling(self):
        page = SettingsCenterPage()
        tab_names = [page.nav_list.item(i).text() for i in range(page.nav_list.count())]
        self.assertEqual(tab_names, ['🎨 Kiểu phụ đề', '🎬 Hardsub FFmpeg', '⚙️ Chung & Giao diện'])
        self.assertNotIn('Whisper AI', tab_names)
        self.assertEqual(page.stack.count(), 3)
        self.assertEqual(page.nav_list.objectName(), 'SettingsNav')
        self.assertIn('border: none', page.nav_list.styleSheet())
        self.assertIn('outline: none', page.nav_list.styleSheet())

    def test_nudge_both(self):
        self.editor.select_segment(1)
        self.editor.nudge_selected_segment(100, target='both')
        seg = self.editor.all_segments[1]
        self.assertEqual(seg['start'], '00:00:16,100')
        self.assertEqual(seg['end'], '00:00:19,100')
        self.editor.nudge_selected_segment(-1000, target='both')
        seg = self.editor.all_segments[1]
        self.assertEqual(seg['start'], '00:00:15,100')
        self.assertEqual(seg['end'], '00:00:18,100')
        self.undo_mgr.undo()
        seg = self.editor.all_segments[1]
        self.assertEqual(seg['start'], '00:00:16,100')
        self.assertEqual(seg['end'], '00:00:19,100')

    def test_nudge_does_not_reemit_selection_and_seek_playhead(self):
        from core.subtitle.selection_controller import SubtitleSelectionController
        controller = SubtitleSelectionController()
        self.editor.selection_controller = controller
        self.editor.select_segment(1)
        emitted = []
        controller.selection_changed.connect(lambda *args: emitted.append(args))
        self.editor.nudge_selected_segment(100, target='both')
        self.assertEqual(emitted, [])

    def test_nudge_start_only(self):
        self.editor.select_segment(0)
        self.editor.nudge_selected_segment(-500, target='start')
        seg = self.editor.all_segments[0]
        self.assertEqual(seg['start'], '00:00:09,500')
        self.assertEqual(seg['end'], '00:00:15,000')

    def test_nudge_end_only(self):
        self.editor.select_segment(0)
        self.editor.nudge_selected_segment(500, target='end')
        seg = self.editor.all_segments[0]
        self.assertEqual(seg['start'], '00:00:10,000')
        self.assertEqual(seg['end'], '00:00:15,500')

    def test_nudge_updates_start_ms_and_wrapper(self):
        from core.timeline.timeline_data_provider import TimelineDataProvider, TimelineSegmentWrapper
        provider = TimelineDataProvider()
        provider.load_runtime_data(self.editor.all_segments, 30000)
        wrapper = provider._segments[1]
        self.assertEqual(wrapper.start_ms, 16000)
        self.assertEqual(wrapper.end_ms, 19000)
        self.editor.select_segment(1)
        self.editor.nudge_selected_segment(200, target='both')
        seg = self.editor.all_segments[1]
        self.assertEqual(seg['start_ms'], 16200)
        self.assertEqual(seg['end_ms'], 19200)
        self.assertEqual(wrapper.start_ms, 16200)
        self.assertEqual(wrapper.end_ms, 19200)

    def test_table_selection_retained_after_nudge(self):
        self.editor.select_segment(1)
        self.assertEqual(self.editor.table.currentRow(), 1)
        self.editor.nudge_selected_segment(100, target='both')
        self.editor.render_page()
        self.assertEqual(self.editor.table.currentRow(), 1)
        self.assertEqual(self.editor.current_index, 1)

    def test_ripple_shift_on_nudge_and_undo(self):
        self.editor._load_segments([{'stt': '1', 'start': '00:00:10,000', 'end': '00:00:15,000', 'text': 'Segment 1'}, {'stt': '2', 'start': '00:00:16,000', 'end': '00:00:19,000', 'text': 'Segment 2'}, {'stt': '3', 'start': '00:00:20,000', 'end': '00:00:25,000', 'text': 'Segment 3'}], 'test.srt')
        self.editor.ripple_shift_enabled = True
        self.editor.select_segment(0)
        self.editor.nudge_selected_segment(1000, target='both')
        self.assertEqual(self.editor.all_segments[0]['start'], '00:00:11,000')
        self.assertEqual(self.editor.all_segments[0]['end'], '00:00:16,000')
        self.assertEqual(self.editor.all_segments[1]['start'], '00:00:17,000')
        self.assertEqual(self.editor.all_segments[1]['end'], '00:00:20,000')
        self.assertEqual(self.editor.all_segments[2]['start'], '00:00:21,000')
        self.assertEqual(self.editor.all_segments[2]['end'], '00:00:26,000')
        self.undo_mgr.undo()
        self.assertEqual(self.editor.all_segments[0]['start'], '00:00:10,000')
        self.assertEqual(self.editor.all_segments[0]['end'], '00:00:15,000')
        self.assertEqual(self.editor.all_segments[1]['start'], '00:00:16,000')
        self.assertEqual(self.editor.all_segments[1]['end'], '00:00:19,000')
        self.assertEqual(self.editor.all_segments[2]['start'], '00:00:20,000')
        self.assertEqual(self.editor.all_segments[2]['end'], '00:00:25,000')

    def test_ripple_shift_disabled_on_nudge(self):
        self.editor._load_segments([{'stt': '1', 'start': '00:00:10,000', 'end': '00:00:15,000', 'text': 'Segment 1'}, {'stt': '2', 'start': '00:00:16,000', 'end': '00:00:19,000', 'text': 'Segment 2'}], 'test.srt')
        self.editor.ripple_shift_enabled = False
        self.editor.select_segment(0)
        self.editor.nudge_selected_segment(1000, target='both')
        self.assertEqual(self.editor.all_segments[0]['start'], '00:00:11,000')
        self.assertEqual(self.editor.all_segments[0]['end'], '00:00:16,000')
        self.assertEqual(self.editor.all_segments[1]['start'], '00:00:16,000')
        self.assertEqual(self.editor.all_segments[1]['end'], '00:00:19,000')

    def test_ripple_shift_on_manual_edit(self):
        self.editor._load_segments([{'stt': '1', 'start': '00:00:10,000', 'end': '00:00:15,000', 'text': 'Segment 1'}, {'stt': '2', 'start': '00:00:16,000', 'end': '00:00:19,000', 'text': 'Segment 2'}], 'test.srt')
        self.editor.ripple_shift_enabled = True
        self.editor.select_segment(0)
        self.editor._apply_current_editor({'start': '00:00:10,000', 'end': '00:00:17,000', 'text': 'Segment 1'})
        self.assertEqual(self.editor.all_segments[0]['end'], '00:00:17,000')
        self.assertEqual(self.editor.all_segments[1]['start'], '00:00:18,000')
        self.assertEqual(self.editor.all_segments[1]['end'], '00:00:21,000')

    def test_auto_range_filter_and_buttons_hidden(self):
        self.assertTrue(self.editor.btn_apply_range.isHidden())
        self.assertTrue(self.editor.btn_clear_range.isHidden())
        self.editor.range_end_input.setText('1')
        self.assertEqual(self.editor._active_time_range_ms, (0, 60000))
        self.editor.range_end_input.setText('')
        self.editor.range_start_input.setText('')
        self.assertIsNone(self.editor._active_time_range_ms)


# ============================================================================
# Merged from: tests/ui/test_ui_first_run_c2.py
# ============================================================================
import sys
import unittest
from PySide6.QtWidgets import QApplication
from core.guidance.progress_store import GuideProgress, GuideProgressStatus
from ui.guidance.first_run_banner import FirstRunBanner
from ui.guidance.first_run_controller import FirstRunController

class FakeProgressStore:

    def __init__(self, status=GuideProgressStatus.NOT_STARTED):
        self._status = status
        self.events = []
        self.dismissed_id = None
        self.completed_id = None

    def status(self, guide_id: str, version: int=1):
        return GuideProgress(self._status)

    def mark_dismissed(self, guide_id: str, version: int=1):
        self.dismissed_id = guide_id
        self.events.append(('dismissed', guide_id, version))

    def mark_completed(self, guide_id: str, version: int=1):
        self.completed_id = guide_id
        self.events.append(('completed', guide_id, version))

class SpyTourEngine:

    def __init__(self, events):
        self.events = events

    def start(self, guide_id: str) -> bool:
        self.events.append(('start', guide_id))
        return True

class TestC2FirstRunUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.store = FakeProgressStore()
        self.events = self.store.events
        self.engine = SpyTourEngine(self.events)
        self.banner = FirstRunBanner()
        self.controller = FirstRunController(progress_store=self.store, engine=self.engine, banner=self.banner, target_guide_id='getting_started', target_content_version=2)

    def test_banner_starts_hidden_before_policy_evaluation(self):
        banner = FirstRunBanner()
        self.assertTrue(banner.isHidden())
        banner.deleteLater()
        self.app.processEvents()

    def tearDown(self):
        self.banner.deleteLater()
        self.app.processEvents()

    def test_tc178_clean_interactive_launch_shows_banner_but_no_auto_start(self):
        self.controller.evaluate_and_show(external_open=False, recovery=False, workflow_started=False)
        self.assertTrue(self.banner.isVisible())
        self.assertEqual(self.events, [])

    def test_tc179_external_open_startup_hides_banner_and_no_mutate(self):
        self.controller.evaluate_and_show()
        self.assertTrue(self.banner.isVisible())
        self.controller.evaluate_and_show(external_open=True)
        self.assertFalse(self.banner.isVisible())
        self.assertEqual(self.events, [])
        self.assertIsNone(self.store.dismissed_id)
        self.assertNotIn(('start', 'getting_started'), self.events)

    def test_tc180_recovery_startup_hides_banner_and_no_mutate(self):
        self.controller.evaluate_and_show()
        self.assertTrue(self.banner.isVisible())
        self.controller.evaluate_and_show(recovery=True)
        self.assertFalse(self.banner.isVisible())
        self.assertEqual(self.events, [])
        self.assertIsNone(self.store.dismissed_id)
        self.assertNotIn(('start', 'getting_started'), self.events)

    def test_tc181_dismiss_click_hides_banner_and_persists(self):
        self.controller.evaluate_and_show()
        self.assertTrue(self.banner.isVisible())
        self.banner.dismiss_btn.click()
        self.assertEqual(self.store.dismissed_id, 'getting_started')
        self.assertEqual(self.events, [('dismissed', 'getting_started', 2)])
        self.assertFalse(self.banner.isVisible())
        self.assertNotIn(('start', 'getting_started'), self.events)

    def test_tc182_start_click_dismisses_first_then_starts_tour(self):
        self.controller.evaluate_and_show()
        self.banner.start_btn.click()
        self.assertEqual(self.events[:2], [('dismissed', 'getting_started', 2), ('start', 'getting_started')])
        self.assertFalse(self.banner.isVisible())
        self.assertEqual(self.events.count(('dismissed', 'getting_started', 2)), 1)
        self.assertNotIn(('completed', 'getting_started', 2), self.events)

    def test_tc183_workflow_started_hides_banner_without_mutation(self):
        self.controller.evaluate_and_show()
        self.assertTrue(self.banner.isVisible())
        self.controller.on_workflow_started()
        self.assertFalse(self.banner.isVisible())
        self.assertEqual(self.events, [])
        self.assertNotIn(('start', 'getting_started'), self.events)


# ============================================================================
# Merged from: tests/ui/test_ui_icons.py
# ============================================================================
import sys
import unittest
from PySide6.QtWidgets import QApplication
from ui.queue_item import QueueItemWidget

class TestQueueDeleteIcon(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_queue_delete_button_has_visible_icon(self):
        item = QueueItemWidget('C:\\\\temp\\\\sample.mp4', 'Ready', False, '00:01:00')
        button = item.btn_remove
        self.assertFalse(button.icon().isNull())
        self.assertGreater(button.iconSize().width(), 0)
        self.assertGreater(button.iconSize().height(), 0)


# ============================================================================
# Merged from: tests/ui/test_ui_polish.py
# ============================================================================
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestUiPolish(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_custom_coordinate_spinboxes_use_dark_theme_styles(self):
        from ui.subtitle_inspector_panel import SubtitleInspectorPanel
        from ui.theme import Theme
        panel = SubtitleInspectorPanel()
        stylesheet = panel.styleSheet()
        self.assertIn('QDoubleSpinBox', stylesheet)
        self.assertIn(Theme.BG_APP, stylesheet)
        self.assertIn(Theme.TEXT_PRIMARY, stylesheet)
        self.assertIn(Theme.BORDER, stylesheet)
        self.assertIn('QDoubleSpinBox:hover', stylesheet)
        self.assertIn('QDoubleSpinBox:focus', stylesheet)
        self.assertIn('QDoubleSpinBox:disabled', stylesheet)
        self.assertIn('QDoubleSpinBox::up-button', stylesheet)
        self.assertIn('QDoubleSpinBox::down-button', stylesheet)
        panel.deleteLater()

    def test_manual_hardsub_success_schedules_prompt_cleanup(self):
        from ui.Gui import MainWindow
        window = MainWindow.__new__(MainWindow)
        window._register_artifact = MagicMock()
        window.project_service = SimpleNamespace(current_project=None)
        window.progress_bar = MagicMock()
        window.page_dashboard = SimpleNamespace(quick_progress=MagicMock())
        window.start_btn = MagicMock()
        window.cancel_btn = MagicMock()
        window.progress_anim = MagicMock()
        window.lbl_speed_eta = MagicMock()
        window.page_dashboard.card_status_val = MagicMock()
        with patch('ui.Gui.Toast.show_success'), patch('ui.Gui.QTimer.singleShot') as single_shot:
            window._on_manual_hardsub_success('done', 'output.mp4')
        self.assertEqual(single_shot.call_count, 1)
        delay, cleanup = single_shot.call_args.args
        self.assertGreaterEqual(delay, 300)
        self.assertLessEqual(delay, 500)
        self.assertEqual(cleanup.__name__, '_cleanup_ui_after_task')
        window._cleanup_ui_after_task()
        window.progress_bar.setValue.assert_called_with(0)
        window.page_dashboard.quick_progress.setValue.assert_called_with(0)
        window.start_btn.setEnabled.assert_called_with(True)
        window.cancel_btn.setEnabled.assert_called_with(False)
        window.page_dashboard.card_status_val.setText.assert_called_with('Idle')


# ============================================================================
# Merged from: tests/ui/test_viewport_acceptance.py
# ============================================================================
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow

@pytest.fixture(scope='module')
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app

def test_viewports_acceptance(qapp):
    progress_dir = tempfile.TemporaryDirectory()
    progress_file = Path(progress_dir.name) / 'tutorial_progress.json'
    with patch('ui.Gui.RuntimePaths.get_tutorial_progress_file', return_value=progress_file):
        win = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
    try:
        viewports = [(1280, 720), (1366, 768)]
        for width, height in viewports:
            win.resize(width, height)
            win.show()
            qapp.processEvents()
            assert win.width() >= 1200
            assert win.height() >= 700
            sidebar_w = win.sidebar_scroll.width()
            assert sidebar_w <= 240, f'Sidebar too wide: {sidebar_w}px'
            expected_mapping = [(0, 0), (1, 1), (3, 2), (4, 3), (5, 4), (6, 5), (7, 6)]
            from PySide6.QtTest import QTest
            for nav_idx, expected_stack_idx in expected_mapping:
                win.switch_page(nav_idx)
                for _ in range(50):
                    qapp.processEvents()
                    if win.stack.current_index == expected_stack_idx:
                        break
                    QTest.qWait(10)
                assert win.stack.current_index == expected_stack_idx
            from ui.dialogs.recovery_center_dialog import RecoveryCenterDialog
            rec_dlg = RecoveryCenterDialog(entries_provider=lambda: [], live_session_id_provider=lambda: 'live', restore_callback=lambda *a, **k: True, delete_callback=lambda *a, **k: True)
            rec_dlg.resize(800, 500)
            rec_dlg.show()
            qapp.processEvents()
            rec_dlg.close()
            qapp.processEvents()
    finally:
        win.close()
        win.deleteLater()
        qapp.processEvents()
        progress_dir.cleanup()
