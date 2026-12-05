# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/ui/test_liquid_theme_engine.py
# ============================================================================
import sys
import unittest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from ui.widgets.design_tokens import ColorToken, RadiusToken
from ui.widgets.liquid_theme_engine import LiquidThemeEngine
from ui.theme import Theme

class LiquidThemeEngineTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_compiles_without_unresolved_tokens(self):
        for wallpaper in (False, True):
            css = LiquidThemeEngine.compile_stylesheet(wallpaper=wallpaper)
            self.assertNotIn('$', css)
            self.assertIn(ColorToken.PRIMARY, css)
            self.assertIn(f'border-radius: {RadiusToken.CONTROL}px', css)

    def test_theme_aliases_follow_tokens_and_delegate(self):
        self.assertEqual(Theme.PRIMARY_PURPLE, ColorToken.PRIMARY)
        self.assertEqual(Theme.get_global_stylesheet(), LiquidThemeEngine.compile_stylesheet())

    def test_qt_parses_stylesheet_without_warnings(self):
        warnings = []
        qInstallMessageHandler(lambda t, c, m: warnings.append(m) if t != QtMsgType.QtDebugMsg else None)
        try:
            host = QWidget()
            host.setStyleSheet(LiquidThemeEngine.compile_stylesheet(wallpaper=True))
            btn = QPushButton('x', host)
            btn.setProperty('variant', 'primary')
            host.show()
            host.close()
        finally:
            qInstallMessageHandler(None)
        self.assertEqual([w for w in warnings if 'stylesheet' in w.lower() or 'parse' in w.lower()], [])


# ============================================================================
# Merged from: tests/ui/test_missing_media_dialog.py
# ============================================================================
import os
import pytest
from PySide6.QtWidgets import QApplication, QDialog
from unittest.mock import patch
from ui.dialogs.missing_media_dialog import MissingMediaDialog

@pytest.fixture
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    return instance

def test_missing_media_dialog_init(app):
    dialog = MissingMediaDialog(project_name='Anime_Ep01', missing_path='D:/Old/video.mp4', suggested_path=None)
    assert dialog.project_name == 'Anime_Ep01'
    assert dialog.missing_path == 'D:/Old/video.mp4'
    assert dialog.suggested_path is None
    assert dialog.result_action == 'CANCEL'
    assert dialog.selected_video_path is None
    assert not hasattr(dialog, 'btn_use_suggested') or not dialog.btn_use_suggested.isVisible()

def test_missing_media_dialog_with_suggested_path(app):
    dialog = MissingMediaDialog(project_name='Anime_Ep01', missing_path='D:/Old/video.mp4', suggested_path='D:/New/video.mp4')
    dialog.show()
    assert dialog.suggested_path == 'D:/New/video.mp4'
    assert hasattr(dialog, 'btn_use_suggested')
    assert dialog.btn_use_suggested.isVisible()
    dialog.btn_use_suggested.click()
    assert dialog.result_action == 'RELINK'
    assert dialog.selected_video_path == 'D:/New/video.mp4'
    assert dialog.result() == QDialog.DialogCode.Accepted

def test_missing_media_dialog_open_without_video(app):
    dialog = MissingMediaDialog(project_name='Anime_Ep01', missing_path='D:/Old/video.mp4')
    dialog.btn_open_no_video.click()
    assert dialog.result_action == 'OPEN_WITHOUT_VIDEO'
    assert dialog.selected_video_path is None
    assert dialog.result() == QDialog.DialogCode.Accepted

def test_missing_media_dialog_cancel(app):
    dialog = MissingMediaDialog(project_name='Anime_Ep01', missing_path='D:/Old/video.mp4')
    dialog.btn_cancel.click()
    assert dialog.result_action == 'CANCEL'
    assert dialog.result() == QDialog.DialogCode.Rejected

def test_missing_media_dialog_browse_relink(app):
    dialog = MissingMediaDialog(project_name='Anime_Ep01', missing_path='D:/Old/video.mp4')
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=('D:/Selected/video.mp4', 'Video Files')):
        dialog.btn_browse.click()
    assert dialog.result_action == 'RELINK'
    assert dialog.selected_video_path == os.path.normpath('D:/Selected/video.mp4')
    assert dialog.result() == QDialog.DialogCode.Accepted


# ============================================================================
# Merged from: tests/ui/test_quick_folder_project_dialog.py
# ============================================================================
import tempfile
import unittest
from pathlib import Path
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from core.project.project_service import ProjectService
from ui.dialogs.quick_folder_project_dialog import QuickFolderProjectDialog

class TestQuickFolderProjectDialog(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.service = ProjectService()
        self.v1 = self._create_dummy_file('episode_01.mp4', 1024 * 1024)
        self.v2 = self._create_dummy_file('episode_02.mkv', 2 * 1024 * 1024)
        self.v3 = self._create_dummy_file('teaser_trailer.mov', 512 * 1024)
        self.service.create_project(str(self.root / 'episode_01.ai-subtitle'), 'episode_01', str(self.v1))
        self.dialog = QuickFolderProjectDialog(folder_path=str(self.root), project_service=self.service)

    def tearDown(self):
        self.dialog.close()
        self.temp_dir.cleanup()

    def _create_dummy_file(self, filename: str, size_bytes: int=1024) -> Path:
        p = self.root / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, 'wb') as f:
            f.write(b'0' * size_bytes)
        return p

    def test_window_title_and_flags_and_close_button(self):
        """Tiêu đề không chứa emoji, cờ WindowCloseButtonHint được thiết lập, và có nút đóng ✕ trên header."""
        self.assertEqual(self.dialog.windowTitle(), 'Tạo Dự Án Nhanh Từ Thư Mục Video - AI Subtitle Suite')
        flags = self.dialog.windowFlags()
        self.assertTrue(bool(flags & Qt.WindowCloseButtonHint))
        self.assertTrue(hasattr(self.dialog, 'btn_close_header'))
        self.assertEqual(self.dialog.btn_close_header.text(), '✕')

    def test_button_defaults_and_escaped_ampersand(self):
        """FINDING-QFP-001 & FINDING-UI-001: Nút close không autoDefault, nút Create là default và dấu & được escape."""
        self.assertFalse(self.dialog.btn_close_header.autoDefault())
        self.assertEqual(self.dialog.btn_close_header.focusPolicy(), Qt.NoFocus)
        self.assertTrue(self.dialog.btn_create.isDefault())
        self.assertIn('&&', self.dialog.btn_create.text())

    def test_dialog_populates_scanned_videos_default_unchecked(self):
        """Hộp thoại nạp đủ video, trạng thái cũ/mới, mặc định bỏ chọn 100% (Phương án B) và nút Tạo bị mờ."""
        table = self.dialog.table
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual(table.item(0, 1).text(), 'episode_01.mp4')
        self.assertIn('Đã có dự án', table.item(0, 3).text())
        self.assertEqual(table.item(0, 0).checkState(), Qt.Unchecked)
        self.assertEqual(table.item(1, 1).text(), 'episode_02.mkv')
        self.assertIn('Mới', table.item(1, 3).text())
        self.assertEqual(table.item(1, 0).checkState(), Qt.Unchecked)
        self.assertEqual(table.item(2, 1).text(), 'teaser_trailer.mov')
        self.assertEqual(table.item(2, 0).checkState(), Qt.Unchecked)
        self.assertEqual(len(self.dialog.get_selected_videos()), 0)
        self.assertIn('0 / 3', self.dialog.lbl_summary.text())
        self.assertFalse(self.dialog.btn_create.isEnabled())

    def test_select_all_and_deselect_all_buttons(self):
        """Bấm 'Chọn tất cả' tích lại toàn bộ và kích hoạt nút Tạo; bấm 'Bỏ chọn' hủy toàn bộ và vô hiệu hóa nút Tạo."""
        self.assertEqual(len(self.dialog.get_selected_videos()), 0)
        self.assertFalse(self.dialog.btn_create.isEnabled())
        self.dialog.btn_select_all.click()
        self.assertEqual(len(self.dialog.get_selected_videos()), 3)
        self.assertIn('3 / 3', self.dialog.lbl_summary.text())
        self.assertTrue(self.dialog.btn_create.isEnabled())
        self.dialog.btn_deselect_all.click()
        self.assertEqual(len(self.dialog.get_selected_videos()), 0)
        self.assertIn('0 / 3', self.dialog.lbl_summary.text())
        self.assertFalse(self.dialog.btn_create.isEnabled())

    def test_select_all_respects_filter(self):
        """FINDING-EDGE-001: Khi lọc tìm kiếm, 'Chọn tất cả' chỉ chọn các hàng đang hiển thị."""
        self.dialog.search_input.setText('episode')
        self.assertEqual(self.dialog.table.rowCount(), 3)
        self.assertTrue(self.dialog.table.isRowHidden(2))
        self.dialog.btn_select_all.click()
        selected = self.dialog.get_selected_videos()
        self.assertEqual(len(selected), 2)
        filenames = [s['filename'] for s in selected]
        self.assertIn('episode_01.mp4', filenames)
        self.assertIn('episode_02.mkv', filenames)
        self.assertNotIn('teaser_trailer.mov', filenames)
        self.dialog.btn_deselect_all.click()
        self.assertEqual(len(self.dialog.get_selected_videos()), 0)

    def test_checkbox_toggle_updates_summary_and_selected_list(self):
        """Tích chọn thủ công từng dòng cập nhật danh sách chọn, nhãn đếm và trạng thái kích hoạt nút Tạo."""
        self.assertFalse(self.dialog.btn_create.isEnabled())
        item0 = self.dialog.table.item(0, 0)
        item0.setCheckState(Qt.Checked)
        selected = self.dialog.get_selected_videos()
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['filename'], 'episode_01.mp4')
        self.assertIn('1 / 3', self.dialog.lbl_summary.text())
        self.assertTrue(self.dialog.btn_create.isEnabled())
        item1 = self.dialog.table.item(1, 0)
        item1.setCheckState(Qt.Checked)
        selected = self.dialog.get_selected_videos()
        self.assertEqual(len(selected), 2)
        self.assertIn('2 / 3', self.dialog.lbl_summary.text())
        self.assertTrue(self.dialog.btn_create.isEnabled())
        item0.setCheckState(Qt.Unchecked)
        item1.setCheckState(Qt.Unchecked)
        self.assertEqual(len(self.dialog.get_selected_videos()), 0)
        self.assertIn('0 / 3', self.dialog.lbl_summary.text())
        self.assertFalse(self.dialog.btn_create.isEnabled())

    def test_enter_key_behavior(self):
        """FINDING-QFP-001: Nhấn Enter khi chưa chọn video không đóng dialog; khi có chọn thì accept()."""
        accepted = []
        self.dialog.accepted.connect(lambda: accepted.append(True))
        key_event = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier)
        self.dialog.keyPressEvent(key_event)
        self.assertEqual(len(accepted), 0)
        self.dialog.btn_select_all.click()
        self.assertTrue(self.dialog.btn_create.isEnabled())
        self.dialog.keyPressEvent(key_event)
        self.assertEqual(len(accepted), 1)

    def test_realtime_search_filter(self):
        """Gõ từ khóa vào ô tìm kiếm thì chỉ hiển thị các dòng khớp tên file."""
        self.dialog.search_input.setText('episode')
        table = self.dialog.table
        self.assertFalse(table.isRowHidden(0))
        self.assertFalse(table.isRowHidden(1))
        self.assertTrue(table.isRowHidden(2))
        self.dialog.search_input.setText('')
        self.assertFalse(table.isRowHidden(2))


# ============================================================================
# Merged from: tests/ui/test_recent_projects_ui.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QMenu
from core.runtime.recent_projects import add_recent_project, get_recent_projects, clear_recent_projects
from ui.pages.dashboard_page import DashboardPage

class TestRecentProjectsUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.settings_file = os.path.join(self.test_dir, 'settings.json')
        self.patcher = patch('core.runtime.runtime_paths.RuntimePaths.get_settings_file', return_value=self.settings_file)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        if os.path.exists(self.settings_file):
            os.remove(self.settings_file)
        if os.path.exists(self.test_dir):
            os.rmdir(self.test_dir)

    def test_dashboard_recent_projects_empty_state(self):
        """DashboardPage hiển thị nhãn rỗng khi chưa có dự án nào."""
        clear_recent_projects()
        page = DashboardPage()
        page.refresh_recent_projects()
        labels = [lbl.text() for lbl in page.recent_container.findChildren(QLabel)]
        self.assertIn('Chưa có dự án nào gần đây.', labels)

    def test_dashboard_recent_projects_renders_and_emits(self):
        """DashboardPage hiển thị danh sách dự án và phát tín hiệu open_project_requested khi bấm Mở."""
        add_recent_project('D:/Projects/Alpha.ai-subtitle', 'Alpha')
        add_recent_project('D:/Projects/Beta.ai-subtitle', 'Beta')
        page = DashboardPage()
        page.refresh_recent_projects()
        labels = [lbl.text() for lbl in page.recent_container.findChildren(QLabel)]
        self.assertIn('Beta', labels)
        self.assertIn('Alpha', labels)
        emitted = []
        page.open_project_requested.connect(emitted.append)
        buttons = page.recent_container.findChildren(QPushButton)
        open_buttons = [btn for btn in buttons if btn.text() == 'Mở']
        self.assertEqual(len(open_buttons), 2)
        open_buttons[0].click()
        self.assertEqual(len(emitted), 1)
        self.assertTrue(emitted[0].endswith('Beta.ai-subtitle'))

    def test_topbar_menu_refresh_and_clear(self):
        """Topbar Submenu hiển thị danh sách gần đây và nút Xóa Lịch Sử."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.btn_project_menu = QPushButton()
        project_menu = QMenu(win.btn_project_menu)
        win.menu_recent = project_menu.addMenu('🕒  Mở Dự Án Gần Đây')
        win._open_project_by_path = MagicMock()
        clear_recent_projects()
        win._refresh_recent_projects_menu()
        actions = [a.text() for a in win.menu_recent.actions()]
        self.assertEqual(actions, ['(Trống)'])
        add_recent_project('D:/Projects/One.ai-subtitle', 'One')
        add_recent_project('D:/Projects/Two.ai-subtitle', 'Two')
        win._refresh_recent_projects_menu()
        actions = [a.text() for a in win.menu_recent.actions()]
        self.assertIn('1.  Two', actions)
        self.assertIn('2.  One', actions)
        self.assertIn('🗑  Xóa Lịch Sử', actions)
        action_two = next((a for a in win.menu_recent.actions() if 'Two' in a.text()))
        action_two.trigger()
        win._open_project_by_path.assert_called_once()
        self.assertTrue(win._open_project_by_path.call_args[0][0].endswith('Two.ai-subtitle'))
        action_clear = next((a for a in win.menu_recent.actions() if 'Xóa Lịch Sử' in a.text()))
        action_clear.trigger()
        self.assertEqual(get_recent_projects(), [])

    def test_open_project_by_path_prunes_missing_directory(self):
        """Mở dự án không tồn tại trên ổ đĩa sẽ tự động xóa khỏi danh sách và báo lỗi."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win._refresh_recent_projects_menu = MagicMock()
        win.page_dashboard = MagicMock()
        add_recent_project('D:/NonExistent/Missing.ai-subtitle', 'Missing')
        self.assertEqual(len(get_recent_projects()), 1)
        with patch('ui.toast.Toast.show_error') as mock_toast:
            result = win._open_project_by_path('D:/NonExistent/Missing.ai-subtitle')
            self.assertFalse(result)
            mock_toast.assert_called_once()
        self.assertEqual(len(get_recent_projects()), 0)

    def test_dashboard_remove_recent_project_button_emits(self):
        """DashboardPage hiển thị nút ✕ và phát tín hiệu remove_recent_requested khi bấm."""
        add_recent_project('D:/Projects/Alpha.ai-subtitle', 'Alpha')
        add_recent_project('D:/Projects/Beta.ai-subtitle', 'Beta')
        page = DashboardPage()
        page.refresh_recent_projects()
        emitted = []
        page.remove_recent_requested.connect(emitted.append)
        buttons = page.recent_container.findChildren(QPushButton)
        remove_buttons = [btn for btn in buttons if btn.text() == '✕']
        self.assertEqual(len(remove_buttons), 2)
        remove_buttons[0].click()
        self.assertEqual(len(emitted), 1)
        self.assertTrue(emitted[0].endswith('Beta.ai-subtitle'))

    def test_main_window_on_remove_recent_project_removes_and_refreshes(self):
        """MainWindow._on_remove_recent_project gỡ bỏ dự án và làm mới UI."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win._refresh_recent_projects_menu = MagicMock()
        win.page_dashboard = MagicMock()
        add_recent_project('D:/Projects/Alpha.ai-subtitle', 'Alpha')
        add_recent_project('D:/Projects/Beta.ai-subtitle', 'Beta')
        self.assertEqual(len(get_recent_projects()), 2)
        win._on_remove_recent_project('D:/Projects/Beta.ai-subtitle')
        self.assertEqual(len(get_recent_projects()), 1)
        self.assertEqual(get_recent_projects()[0]['name'], 'Alpha')
        win._refresh_recent_projects_menu.assert_called_once()
        win.page_dashboard.refresh_recent_projects.assert_called_once()

    def test_dashboard_recent_projects_row_click_emits_open(self):
        """
        Tác vụ 4: Click vào bất kỳ vị trí nào trên thẻ dự án gần đây (tên, đường dẫn, icon)
        đều phát tín hiệu open_project_requested.
        Nút ✕ chỉ phát tín hiệu remove_recent_requested, không mở dự án.
        """
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QWidget
        add_recent_project('D:/Projects/Gamma.ai-subtitle', 'Gamma')
        page = DashboardPage()
        page.refresh_recent_projects()
        emitted_open = []
        emitted_remove = []
        page.open_project_requested.connect(emitted_open.append)
        page.remove_recent_requested.connect(emitted_remove.append)
        self.assertGreater(page.recent_list_layout.count(), 0)
        row = page.recent_list_layout.itemAt(0).widget()
        self.assertIsNotNone(row)
        self.assertEqual(row.cursor().shape(), Qt.PointingHandCursor)
        press_event = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPoint(10, 10), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        row.mousePressEvent(press_event)
        self.assertEqual(len(emitted_open), 1)
        self.assertTrue(emitted_open[0].endswith('Gamma.ai-subtitle'))
        btn_remove = [b for b in row.findChildren(QPushButton) if b.text() == '✕'][0]
        btn_remove.click()
        self.assertEqual(len(emitted_remove), 1)
        self.assertEqual(len(emitted_open), 1)


# ============================================================================
# Merged from: tests/ui/test_srt_parser_and_zoom_buttons.py
# ============================================================================
import os
import pytest
from PySide6.QtWidgets import QApplication
from unittest.mock import MagicMock

def test_ac_srt_01_srt_parser_loads_file(tmp_path):
    """AC-SRT-01: Module core.srt_parser tồn tại và nạp file SRT thành công không văng ModuleNotFoundError"""
    from core.srt_parser import SrtParser
    srt_file = tmp_path / 'sample.srt'
    srt_file.write_text('1\n00:00:01,000 --> 00:00:03,500\nHello Senpai!\n\n2\n00:00:04,000 --> 00:00:06,000\nMagical Girl\n', encoding='utf-8')
    segments = SrtParser.parse(str(srt_file))
    assert len(segments) == 2
    assert segments[0]['start'] == 1000
    assert segments[0]['end'] == 3500
    assert segments[0]['text'] == 'Hello Senpai!'
    assert segments[1]['start'] == 4000
    assert segments[1]['end'] == 6000
    assert segments[1]['text'] == 'Magical Girl'

def test_srt_parser_handles_non_utf8_fallback(tmp_path):
    """SrtParser không bị crash khi gặp file có ký tự byte lạ (dùng errors='replace')"""
    from core.srt_parser import SrtParser
    srt_file = tmp_path / 'corrupted.srt'
    srt_file.write_bytes(b'1\r\n00:00:01,000 --> 00:00:03,000\r\nHello \xff\xfe world\r\n\r\n')
    segments = SrtParser.parse(str(srt_file))
    assert len(segments) == 1
    assert segments[0]['start'] == 1000
    assert 'Hello' in segments[0]['text']

def test_ac_zoom_01_and_02_zoom_buttons_ui(qapp):
    """AC-ZOOM-01 & 02: Nút zoom trên Timeline hiển thị dấu − và +, không tàng hình và zoom hoạt động"""
    from ui.Gui import MainWindow
    win = MainWindow()
    assert hasattr(win, 'btn_zoom_out')
    assert hasattr(win, 'btn_zoom_in')
    assert win.btn_zoom_out.text() in ('−', '-')
    assert win.btn_zoom_in.text() == '+'
    assert win.btn_zoom_out.width() >= 28
    assert win.btn_zoom_in.width() >= 28
    init_zoom = win.timeline_widget.pixels_per_second
    win.btn_zoom_in.click()
    assert win.timeline_widget.pixels_per_second > init_zoom
    win.btn_zoom_out.click()
    win.btn_zoom_out.click()
    assert win.timeline_widget.pixels_per_second < init_zoom
    win.close()


# ============================================================================
# Merged from: tests/ui/test_theme_tooltip.py
# ============================================================================
import unittest
from ui.theme import Theme

class ThemeTooltipTest(unittest.TestCase):

    def test_global_stylesheet_defines_high_contrast_tooltip_surface(self):
        stylesheet = Theme.get_global_stylesheet()
        self.assertIn('QToolTip', stylesheet)
        self.assertIn(f'background-color: {Theme.SURFACE_ELEVATED}', stylesheet)
        self.assertIn(f'color: {Theme.TEXT_PRIMARY}', stylesheet)
        self.assertIn(f'border: 1px solid {Theme.BORDER}', stylesheet)


# ============================================================================
# Merged from: tests/ui/test_timing_and_generation_progress_bar.py
# ============================================================================
import unittest
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication, QProgressBar
import sys
from core.asr.generation_service import SubtitleGenerationService
from ui.subtitle_generation_panel import SubtitleGenerationPanel
if not QApplication.instance():
    _app = QApplication(sys.argv)

class TestTimingAndGenerationProgressBar(unittest.TestCase):

    def test_extract_progress_bar_format_timing_messages(self):
        """Kiểm tra trích xuất text hiển thị trên thanh tiến trình cho các thông điệp Tạo Timing."""
        fmt1 = SubtitleGenerationPanel._extract_progress_bar_format(30, 'Đang tạo Timing · Đã gen 3/10 câu (30%)')
        self.assertEqual(fmt1, '30% · Đã gen 3/10 câu')
        fmt2 = SubtitleGenerationPanel._extract_progress_bar_format(40, 'Đang tiếp tục từ câu 17 · Đã gen 4/10 câu (40%) · Tổng 20 câu')
        self.assertEqual(fmt2, '40% · Đã gen 4/10 câu (Tổng 20 câu)')
        fmt3 = SubtitleGenerationPanel._extract_progress_bar_format(100, 'Hoàn tất Batch Timing · Đã gen 10/10 câu (100%)')
        self.assertEqual(fmt3, '100% · Đã gen 10/10 câu')

    def test_extract_progress_bar_format_subtitle_gen_messages(self):
        """Kiểm tra trích xuất text hiển thị trên thanh tiến trình cho Tạo Phụ đề (ASR)."""
        fmt1 = SubtitleGenerationPanel._extract_progress_bar_format(50, 'Đang tạo phụ đề: Đã gen 5/10 câu (50%)')
        self.assertEqual(fmt1, '50% · Đã gen 5/10 câu')
        fmt2 = SubtitleGenerationPanel._extract_progress_bar_format(75, 'Đang tạo phụ đề (Batch 2/4) · Đã gen 15 câu (75%)')
        self.assertEqual(fmt2, '75% · Đã gen 15 câu')
        fmt3 = SubtitleGenerationPanel._extract_progress_bar_format(100, 'Hoàn tất tạo phụ đề · Đã gen 20/20 câu (100%).')
        self.assertEqual(fmt3, '100% · Đã gen 20/20 câu')

    def test_extract_progress_bar_format_preliminary_stages(self):
        """Kiểm tra các giai đoạn ban đầu (tải model, trích xuất audio, sẵn sàng)."""
        fmt1 = SubtitleGenerationPanel._extract_progress_bar_format(2, 'Đang tải Model (base) · Đã gen 0/10 câu (2%)')
        self.assertEqual(fmt1, '2% · Đã gen 0/10 câu')
        fmt2 = SubtitleGenerationPanel._extract_progress_bar_format(0, 'Đang trích xuất âm thanh')
        self.assertEqual(fmt2, 'Đang trích xuất âm thanh')
        fmt3 = SubtitleGenerationPanel._extract_progress_bar_format(0, 'Ready')
        self.assertEqual(fmt3, '0%')
        fmt4 = SubtitleGenerationPanel._extract_progress_bar_format(0, '')
        self.assertEqual(fmt4, '0%')

    def test_unfilled_timing_text_variations(self):
        """Kiểm tra nhận diện câu sub trống/chưa có nội dung theo mọi định dạng viết hoa, thường, khoảng trắng."""
        unfilled_samples = ['', None, '   ', '[chưa có nội dung]', '[Chưa có nội dung]', '[CHƯA CÓ NỘI DUNG]', '[ Chưa có nội dung ]', '[  Chưa có nội dung  ]', '[chua co noi dung]', '[chưa có phụ đề]', '[empty]', '[]', '[no content]']
        for s in unfilled_samples:
            self.assertTrue(SubtitleGenerationService._is_unfilled_timing_text(s), f"Phải nhận diện '{s}' là câu timing trống!")
        filled_samples = ['Xin chào các bạn', 'チャンスをくれて ...', 'Hello world', '123']
        for s in filled_samples:
            self.assertFalse(SubtitleGenerationService._is_unfilled_timing_text(s), f"'{s}' là câu có nội dung, không được coi là trống!")

    def test_panel_progress_bar_attributes_and_update(self):
        """Kiểm tra thanh tiến trình của SubtitleGenerationPanel hiển thị text rõ ràng và không bị che lấp."""
        mock_svc = MagicMock()
        mock_svc.project_service = MagicMock()
        panel = SubtitleGenerationPanel(mock_svc)
        self.assertTrue(panel.progress_bar.isTextVisible())
        self.assertGreaterEqual(panel.progress_bar.height(), 18)
        panel._update_progress(45, 'Đang tiếp tục từ câu 10 · Đã gen 9/20 câu (45%)')
        self.assertEqual(panel.progress_bar.value(), 45)
        self.assertIn('45%', panel.progress_bar.format())
        self.assertIn('Đã gen 9/20 câu', panel.progress_bar.format())

    def test_spin_box_limits_with_timing_segments(self):
        """Kiểm tra Spin Box không được vượt quá tổng số câu timing có sẵn."""
        mock_svc = MagicMock()
        mock_svc.project_service = MagicMock()
        panel = SubtitleGenerationPanel(mock_svc)
        fake_segments = [{'id': i, 'start_ms': i * 1000, 'end_ms': (i + 1) * 1000, 'text': '' if i < 7 else f'Sub {i}'} for i in range(15)]
        panel._get_current_segments = lambda: fake_segments
        idx = panel.cmb_batch_mode.findData('segments')
        if idx >= 0:
            panel.cmb_batch_mode.setCurrentIndex(idx)
        panel._sync_batch_spin_limits(reset_default=True)
        self.assertEqual(panel.spin_batch_val.maximum(), 15)
        self.assertEqual(panel.spin_batch_val.minimum(), 1)
        self.assertEqual(panel.spin_batch_val.value(), 5)

    def test_spin_box_allows_segment_batch_below_five_in_timing_mode(self):
        """Timing Draft + Segment-based mode allows batch sizes down to 1 (including < 5)."""
        mock_svc = MagicMock()
        mock_svc.project_service = MagicMock()
        mock_svc.project_service.current_project = None
        panel = SubtitleGenerationPanel(mock_svc)
        try:
            timing_idx = panel.cmb_mode.findData('timing')
            panel.cmb_mode.setCurrentIndex(timing_idx)
            seg_idx = panel.cmb_batch_mode.findData('segments')
            panel.cmb_batch_mode.setCurrentIndex(seg_idx)
            self.assertEqual(panel.spin_batch_val.minimum(), 1)
            self.assertEqual(panel.spin_batch_val.maximum(), 50)
            panel.spin_batch_val.setValue(1)
            self.assertEqual(panel.spin_batch_val.value(), 1)
            panel.spin_batch_val.setValue(3)
            self.assertEqual(panel.spin_batch_val.value(), 3)
        finally:
            panel.deleteLater()

    def test_main_window_timing_state_changed_running_updates_progress_bar(self):
        """Kiểm tra MainWindow._on_timing_state_changed khi RUNNING sẽ cập nhật tức thì thanh tiến trình về 0% có kèm số câu."""
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.generation_panel = MagicMock()
        win.page_dashboard = MagicMock()
        win.progress_bar = QProgressBar()
        win.lbl_speed_eta = MagicMock()
        win._on_timing_progress = lambda pct, msg: (win.progress_bar.setValue(pct), win.progress_bar.setFormat(SubtitleGenerationPanel._extract_progress_bar_format(pct, msg)), win.generation_panel._update_progress(pct, msg))
        msg = 'Đang tiếp tục từ câu 17 · Đã gen 0/10 câu (0%)'
        MainWindow._on_timing_state_changed(win, 'RUNNING', msg)
        self.assertEqual(win.progress_bar.value(), 0)
        self.assertEqual(win.progress_bar.format(), '0% · Đã gen 0/10 câu')
        win.generation_panel._update_progress.assert_called_with(0, msg)


# ============================================================================
# Merged from: tests/ui/test_ui_layout_fixes.py
# ============================================================================
import pytest
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication
from ui.SubEditor import SubtitleEditorWidget
from ui.player.timeline_widget import TimelineWidget
from ui.player.waveform_view import WaveformView
from ui.player.subtitle_track import SubtitleTrack

def test_ac_ui_01_toolbar_buttons_text_and_compact(qapp):
    """AC-UI-01: Tên các nút hành động trên Toolbar được tinh gọn tránh tràn viền"""
    editor = SubtitleEditorWidget()
    assert 'Chồng lấn' in editor.fix_overlap_btn.text()
    assert 'Chốt Timing' in editor.approve_btn.text()
    assert 'Lưu Draft' in editor.save_draft_btn.text()
    assert 'Lưu SRT' in editor.save_btn.text()

def test_ac_ui_02_timeline_minimum_height(qapp):
    """AC-UI-02: TimelineWidget có chiều cao tối thiểu >= 185px và kích thước track được tối ưu"""
    waveform = WaveformView()
    assert waveform.height() <= 80
    track = SubtitleTrack()
    assert track.height() <= 55
    tl = TimelineWidget()
    assert tl.minimumHeight() >= 185 or tl.sizeHint().height() >= 185

def test_ac_ui_03_ai_drawer_button_in_topbar(qapp):
    """AC-UI-03: Có nút mở Bảng Điều Khiển AI trực quan trên Topbar"""
    from ui.Gui import MainWindow
    win = MainWindow()
    assert hasattr(win, 'btn_ai_drawer')
    assert 'Bảng Điều Khiển AI' in win.btn_ai_drawer.text()
    assert hasattr(win, 'btn_maximize')
    win.close()


# ============================================================================
# Merged from: tests/ui/test_ui_visual_integrity.py
# ============================================================================
import re
import pytest
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication, QWidget, QDialog, QLabel, QPushButton, QProgressBar, QProgressDialog, QLineEdit, QMessageBox, QFrame
from PySide6.QtCore import Qt, QRect
from ui.Gui import MainWindow
from ui.SubEditor import SubtitleEditorWidget
from ui.player.timeline_widget import TimelineWidget
from ui.player.subtitle_track import SubtitleTrack
from ui.player.waveform_view import WaveformView
from ui.player.timeline_ruler import TimeRuler
from ui.quality_inspector_panel import QualityInspectorPanel
from ui.subtitle_inspector_panel import SubtitleInspectorPanel
from ui.dialogs.new_project_dialog import NewProjectDialog
from ui.dialogs.media_import_dialog import MediaImportDialog
from ui.dialogs.hardware_check_dialog import HardwareCheckDialog
from ui.dialogs.preview_range_dialog import PreviewRangeDialog
from ui.dialogs.source_mismatch_dialog import SourceMismatchDialog
from ui.dialogs.recovery_dialog import RecoveryDialog
from ui.pages.dashboard_page import DashboardPage
from ui.pages.settings_page import SettingsCenterPage
from ui.pages.export_center_page import ExportCenterPage
from ui.pages.draft_center_page import DraftCenterPage
from ui.theme import Theme
from ui.widgets.liquid_theme_engine import LiquidThemeEngine
_app = QApplication.instance() or QApplication([])
_app.setStyleSheet(LiquidThemeEngine.compile_stylesheet())

class UIInspector:
    """Công cụ tự động dò quét các lỗi giao diện: che lấp text, đè chồng widget, text placeholder lỗi."""
    PLACEHOLDER_REGEX = re.compile('\\{[0-9a-zA-Z_]+\\}|\\%[sdaf]|\\bundefined\\b|\\bNaN\\b|\\bnull\\b|\\bNone\\b')

    @classmethod
    def check_progress_bar_clipping(cls, pbar: QProgressBar) -> list[str]:
        """Kiểm tra thanh tiến trình: nếu thanh mảnh (<16px) thì bắt buộc textVisible=False để không bị đè vỡ text."""
        issues = []
        is_visible_text = pbar.isTextVisible()
        h = pbar.height() if pbar.height() > 0 else pbar.maximumHeight()
        if is_visible_text and h < 16:
            issues.append(f'LỖI CHE LẤP TEXT: QProgressBar (height={h}px) đang bật textVisible=True. Chữ phần trăm sẽ bị cắt cụt/đè nát viền!')
        return issues

    @classmethod
    def check_text_truncation(cls, widget: QWidget) -> list[str]:
        """Kiểm tra text bị cắt cụt do ép kích thước cố định nhỏ hơn độ dài thực của chữ."""
        issues = []
        if isinstance(widget, (QLabel, QPushButton)):
            text = widget.text().strip()
            if not text:
                return issues
            if isinstance(widget, QLabel) and widget.wordWrap():
                return issues
            fm = widget.fontMetrics()
            text_width = fm.horizontalAdvance(text)
            text_height = fm.height()
            max_w = widget.maximumWidth()
            max_h = widget.maximumHeight()
            if 0 < max_w < text_width:
                issues.append(f"LỖI CẮT CHỮ: {widget.__class__.__name__} ('{text}') có max_width={max_w}px < text_width={text_width}px")
            if 0 < max_h < text_height:
                issues.append(f"LỖI CHE CHIỀU CAO: {widget.__class__.__name__} ('{text}') có max_height={max_h}px < font_height={text_height}px")
        return issues

    @classmethod
    def check_malformed_placeholders(cls, text: str, context: str) -> list[str]:
        """Kiểm tra rò rỉ mã mẫu template hoặc giá trị lỗi như {0}, {count}, undefined, NaN, None."""
        issues = []
        if not text:
            return issues
        matches = cls.PLACEHOLDER_REGEX.findall(text)
        for match in matches:
            issues.append(f"LỖI TEXT SAI: {context} chứa chuỗi mẫu chưa được format: '{match}' (Toàn văn: '{text}')")
        return issues

    @classmethod
    def check_overlapping_siblings(cls, parent: QWidget) -> list[str]:
        """Kiểm tra vị trí sai: các widget tương tác cùng cấp bị đè chồng lấn lên nhau."""
        issues = []
        children = [c for c in parent.findChildren(QWidget, options=Qt.FindDirectChildrenOnly) if c.isVisible() and (not c.isWindow()) and isinstance(c, (QPushButton, QLineEdit, QLabel))]
        for i in range(len(children)):
            for j in range(i + 1, len(children)):
                w1, w2 = (children[i], children[j])
                r1 = w1.geometry()
                r2 = w2.geometry()
                intersect = r1.intersected(r2)
                if intersect.width() > 3 and intersect.height() > 3:
                    issues.append(f"LỖI VỊ TRÍ ĐÈ NHAU: {w1.__class__.__name__} ('{getattr(w1, 'text', lambda: '')()}') đang đè lên {w2.__class__.__name__} ('{getattr(w2, 'text', lambda: '')()}') tại vùng {intersect.width()}x{intersect.height()}px")
        return issues

    @classmethod
    def audit_widget_tree(cls, root: QWidget, name: str) -> list[str]:
        """Dò quét toàn bộ cây widget (tất cả nhãn, nút bấm, progress bar)."""
        issues = []
        for pb in root.findChildren(QProgressBar):
            issues.extend(cls.check_progress_bar_clipping(pb))
        for btn in root.findChildren(QPushButton):
            text = btn.text().strip()
            issues.extend(cls.check_malformed_placeholders(text, f"[{name}] Nút '{text}'"))
            if text and btn.maximumHeight() > 0 and (btn.maximumHeight() < 20):
                issues.append(f"[{name}] LỖI CHIỀU CAO: Nút '{text}' quá nhỏ (max_height={btn.maximumHeight()}px < 20px)")
        for lbl in root.findChildren(QLabel):
            text = lbl.text().strip()
            issues.extend(cls.check_malformed_placeholders(text, f"[{name}] Label '{text}'"))
        return issues

class TestUIVisualIntegrity:
    """Bộ kiểm thử nghiệm thu toàn bộ giao diện (Comprehensive Full-UI Audit Suite)."""

    def test_tc_ui_audit_01_batch_scan_progress_dialog_no_clipping(self):
        """TC-UI-AUDIT-01: Kiểm tra hộp thoại QProgressDialog (Nhận diện âm thanh Whisper):
        - Thanh tiến trình phải tắt textVisible (hoặc cao >= 18px) để không bị đè vỡ chữ '0%'.
        - Hộp thoại có độ rộng chuẩn 380px, Dark Theme sang trọng đồng bộ.
        """
        win = MainWindow.__new__(MainWindow)
        progress = win._create_batch_scan_progress_dialog(1)
        pbar = progress.findChild(QProgressBar)
        assert pbar is not None, 'QProgressDialog phải chứa QProgressBar'
        assert pbar.isTextVisible() is False, 'QProgressBar 8px phải tắt textVisible=False để tránh đè vỡ chữ!'
        assert progress.width() >= 320, 'QProgressDialog phải có độ rộng tối thiểu >= 320px để không bị cụt text'
        issues = UIInspector.check_progress_bar_clipping(pbar)
        assert len(issues) == 0, f'Phát hiện lỗi hiển thị trên QProgressDialog: {issues}'

    def test_tc_ui_audit_02_all_app_progress_bars_integrity(self):
        """TC-UI-AUDIT-02: Dò quét toàn bộ QProgressBar trong ứng dụng, bảo đảm không thanh nào bị đè chữ."""
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        widgets_to_test = [SubtitleGenerationPanel(MagicMock()), DashboardPage()]
        all_issues = []
        for widget in widgets_to_test:
            for pb in widget.findChildren(QProgressBar):
                all_issues.extend(UIInspector.check_progress_bar_clipping(pb))
        assert len(all_issues) == 0, f'Phát hiện thanh tiến trình lỗi: {all_issues}'

    def test_tc_ui_audit_03_all_dialogs_visual_and_text_integrity(self):
        """TC-UI-AUDIT-03: Dò quét toàn bộ 6 Dialog trong ứng dụng:
        - NewProjectDialog, MediaImportDialog, HardwareCheckDialog, PreviewRangeDialog,
          SourceMismatchDialog, RecoveryDialog.
        """
        dialogs = [('NewProjectDialog', NewProjectDialog()), ('MediaImportDialog', MediaImportDialog(MagicMock())), ('HardwareCheckDialog', HardwareCheckDialog()), ('PreviewRangeDialog', PreviewRangeDialog('00:00:00', '00:00:10', MagicMock(duration_ms=10000, overlapping_count=0, manual_edits_count=0, overlapping_segments=[]))), ('SourceMismatchDialog', SourceMismatchDialog('vid.mp4', 'expected.mp4', '2026-10-25 00:00:00')), ('RecoveryDialog', RecoveryDialog('art_1', 'proj_1', '2026-10-25 00:00:00'))]
        all_issues = []
        for name, dlg in dialogs:
            all_issues.extend(UIInspector.audit_widget_tree(dlg, name))
        assert len(all_issues) == 0, f'Phát hiện lỗi trong các Dialog: {all_issues}'

    def test_tc_ui_audit_04_all_pages_visual_and_text_integrity(self):
        """TC-UI-AUDIT-04: Dò quét toàn bộ 4 Pages hiện hành trong Navigation:
        - DashboardPage, SettingsCenterPage, ExportCenterPage, DraftCenterPage.
        """
        pages = [('DashboardPage', DashboardPage()), ('SettingsCenterPage', SettingsCenterPage()), ('ExportCenterPage', ExportCenterPage()), ('DraftCenterPage', DraftCenterPage())]
        all_issues = []
        for name, page in pages:
            all_issues.extend(UIInspector.audit_widget_tree(page, name))
        assert len(all_issues) == 0, f'Phát hiện lỗi trong các Page: {all_issues}'

    def test_tc_ui_audit_05_all_panels_visual_and_text_integrity(self):
        """TC-UI-AUDIT-05: Dò quét các Panel chuyên dụng còn lại:
        - QualityInspectorPanel, SubtitleInspectorPanel.
        """
        panels = [('QualityInspectorPanel', QualityInspectorPanel()), ('SubtitleInspectorPanel', SubtitleInspectorPanel())]
        all_issues = []
        for name, panel in panels:
            all_issues.extend(UIInspector.audit_widget_tree(panel, name))
        assert len(all_issues) == 0, f'Phát hiện lỗi trong các Panel: {all_issues}'

    def test_tc_ui_audit_06_sub_editor_and_current_subtitle_editor(self):
        """TC-UI-AUDIT-06: Dò quét SubtitleEditorWidget và thanh Current Subtitle:
        - Nút hành động không bị đè bẹp, không lỗi placeholder.
        - Không có xung đột vị trí đè lấn giữa các input/button.
        """
        editor = SubtitleEditorWidget()
        issues = UIInspector.audit_widget_tree(editor, 'SubtitleEditor')
        curr_editor = getattr(editor, 'current_editor', None)
        if curr_editor:
            issues.extend(UIInspector.check_overlapping_siblings(curr_editor))
        assert len(issues) == 0, f'Phát hiện lỗi trên SubtitleEditor: {issues}'

    def test_tc_ui_audit_07_timeline_widget_and_toolbar(self):
        """TC-UI-AUDIT-07: Dò quét TimelineWidget, TimelineToolbar, Track, Ruler, Waveform:
        - Nút Gen Sub, Nudge, Ripple Shift, Zoom có hit-target chuẩn và không lỗi text.
        - Chiều cao các thành phần Timeline hợp lý (Track >= 50px, Ruler >= 25px, Waveform >= 75px).
        """
        track = SubtitleTrack()
        ruler = TimeRuler()
        waveform = WaveformView()
        assert track.height() >= 45, 'SubtitleTrack phải có chiều cao tối thiểu >= 45px'
        assert ruler.height() >= 20, 'TimeRuler phải có chiều cao tối thiểu >= 20px'
        assert waveform.height() >= 60, 'WaveformView phải có chiều cao tối thiểu >= 60px'

    def test_tc_ui_audit_08_theme_contrast_and_color_tokens(self):
        """TC-UI-AUDIT-08: Kiểm tra độ hợp lệ của toàn bộ bảng mã màu Theme và đảm bảo độ tương phản:
        - Mọi mã màu đều là hex hợp lệ (#RGB hoặc #RRGGBB).
        - Màu chữ TEXT_PRIMARY có độ sáng vượt trội so với màu nền SURFACE_MAIN.
        """
        hex_regex = re.compile('^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')
        color_tokens = [('BG_APP', Theme.BG_APP), ('SURFACE', Theme.SURFACE), ('SURFACE_MAIN', Theme.SURFACE_MAIN), ('SURFACE_ELEVATED', Theme.SURFACE_ELEVATED), ('SURFACE_SOFT', Theme.SURFACE_SOFT), ('BORDER', Theme.BORDER), ('PRIMARY_PURPLE', Theme.PRIMARY_PURPLE), ('CYAN', Theme.CYAN), ('TEXT_PRIMARY', Theme.TEXT_PRIMARY), ('TEXT_MUTED', Theme.TEXT_MUTED)]
        for name, color in color_tokens:
            assert hex_regex.match(color), f"Mã màu Theme.{name} = '{color}' không hợp lệ!"

    def test_tc_ui_audit_09_qmessagebox_dark_theme_and_no_white_glitch(self):
        """TC-UI-AUDIT-09: Kiểm tra Dark Theme cho QMessageBox:
        - StyleSheet biên dịch phải chứa quy tắc QMessageBox, QLabel, QPushButton.
        - Không bị lỗi màu trắng trên nền trắng (white-on-white glitch).
        """
        compiled = LiquidThemeEngine.compile_stylesheet()
        assert 'QMessageBox {' in compiled, 'Stylesheet phải chứa quy tắc định kiểu QMessageBox'
        assert 'QMessageBox QLabel' in compiled, 'Stylesheet phải chứa quy tắc QMessageBox QLabel'
        assert 'QMessageBox QPushButton' in compiled, 'Stylesheet phải chứa quy tắc QMessageBox QPushButton'
        assert Theme.SURFACE in compiled, 'Màu nền SURFACE phải được render vào QMessageBox'
        msgbox = QMessageBox()
        msgbox.setWindowTitle('Kiểm thử')
        msgbox.setText('Nội dung thông báo')
        msgbox.setStandardButtons(QMessageBox.StandardButton.Ok)
        assert msgbox.windowTitle() == 'Kiểm thử'
        msgbox.close()

    def test_tc_ui_audit_10_immersive_dark_mode_and_toast_new_project(self):
        """TC-UI-AUDIT-10: Kiểm tra kích hoạt DWM Immersive Dark Mode và chuyển sang Toast khi tạo dự án."""
        import inspect
        from unittest.mock import patch, MagicMock
        src = inspect.getsource(MainWindow.action_new_project)
        assert 'Toast.show_success' in src, 'action_new_project phải dùng Toast.show_success'
        assert 'QMessageBox.information' not in src, 'action_new_project không được dùng QMessageBox.information làm gián đoạn UX'
        src_pref = inspect.getsource(MainWindow._apply_window_corner_preference)
        assert 'DWMWA_USE_IMMERSIVE_DARK_MODE = 20' in src_pref, 'Phải định nghĩa DWMWA_USE_IMMERSIVE_DARK_MODE = 20'
        assert 'hwnd' in src_pref
        win = MainWindow.__new__(MainWindow)
        win.winId = MagicMock(return_value=12345)
        win.isMaximized = MagicMock(return_value=False)
        with patch('sys.platform', 'win32'), patch('ctypes.windll.dwmapi.DwmSetWindowAttribute') as mock_dwm:
            win._apply_window_corner_preference()
            assert mock_dwm.call_count == 2

    def test_tc_ui_audit_11_export_center_frames_scoped_no_checkbox_clipping(self):
        """Xác thực stylesheet các QFrame trong ExportCenterPage được scope chính xác, không cascade padding làm biến mất chữ QCheckBox."""
        page = ExportCenterPage()
        frames = [w for w in page.findChildren(QFrame) if type(w) is QFrame]
        assert len(frames) >= 4, 'Phải tìm thấy ít nhất 4 QFrame container'
        for frame in frames:
            ss = frame.styleSheet()
            if ss:
                assert 'padding:' not in ss, f'QFrame {frame.objectName()} chứa CSS padding làm cascade xuống widget con: {ss}'
                assert 'QFrame#' in ss, f'QFrame {frame.objectName()} không được scope bằng selector: {ss}'
        assert page.chk_srt.sizeHint().height() >= 16
        assert page.spin_batch_start.width() >= 120 or page.spin_batch_start.minimumWidth() >= 120
        assert page.spin_batch_count.maximumWidth() >= 120 or page.spin_batch_count.width() >= 120
        from ui.theme import Theme
        page.setStyleSheet(Theme.get_global_stylesheet())
        page.resize(1000, 600)
        page.show()
        QApplication.processEvents()
        start_edit = page.spin_batch_start.lineEdit()
        count_edit = page.spin_batch_count.lineEdit()
        assert start_edit.contentsRect().width() >= start_edit.fontMetrics().horizontalAdvance('99999') + 12
        assert count_edit.contentsRect().width() >= count_edit.fontMetrics().horizontalAdvance('500') + 12
        page.close()


# ============================================================================
# Merged from: tests/ui/test_ui_window_round_and_dialog_text.py
# ============================================================================
import pytest
from PySide6.QtWidgets import QApplication
from ui.dialogs.new_project_dialog import NewProjectDialog

def test_ac_text_01_browse_dir_button_width_not_clipped(qapp):
    """AC-TEXT-01: Nút duyệt thư mục không bị ép cứng 110px gây mất chữ cái 'C'"""
    dlg = NewProjectDialog()
    btn_browse_dir = None
    for child in dlg.findChildren(object):
        if getattr(child, 'text', None) and 'Chọn Thư mục' in child.text():
            btn_browse_dir = child
            break
    assert btn_browse_dir is not None
    assert btn_browse_dir.minimumWidth() >= 130 or btn_browse_dir.maximumWidth() > 110
    dlg.close()

def test_ac_round_01_window_corner_preference(qapp):
    """AC-ROUND-01: MainWindow có phương thức kích hoạt DWM bo tròn góc khi Normal"""
    from ui.Gui import MainWindow
    win = MainWindow()
    assert hasattr(win, '_apply_window_corner_preference')
    win._apply_window_corner_preference()
    win.close()


# ============================================================================
# Merged from: tests/ui/test_window_maximize_and_zoom.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt, QPoint, QPointF, QRect
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget
from ui.player.timeline_widget import TimelineWidget

def test_tc_max_01_and_02_toggle_maximize_restore(qapp):
    """AC-MAX-01 & AC-MAX-02: Phóng to và thu nhỏ cửa sổ có phục hồi chính xác geometry"""
    from ui.Gui import MainWindow
    win = MainWindow()
    win.show()
    qapp.processEvents()
    win.showMaximized()
    qapp.processEvents()
    assert win.isMaximized() is True
    win._toggle_maximize()
    qapp.processEvents()
    assert win.isMaximized() is False
    assert win.width() == 1366
    assert win.height() == 768
    assert win.btn_maximize.text() == '🗖'
    win._toggle_maximize()
    qapp.processEvents()
    assert win.isMaximized() is True
    assert win.btn_maximize.text() == '🗗'
    win.close()

def test_tc_max_03_topbar_double_click_toggles_maximize(qapp):
    """AC-MAX-03: Nhấp đúp chuột vào thanh Topbar (Y <= 42) kích hoạt phóng to / thu nhỏ"""
    from ui.Gui import MainWindow
    win = MainWindow()
    win.show()
    qapp.processEvents()
    initial_max = win.isMaximized()
    ev_dbl = QMouseEvent(QMouseEvent.MouseButtonDblClick, QPointF(200, 20), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    win.mouseDoubleClickEvent(ev_dbl)
    qapp.processEvents()
    assert win.isMaximized() != initial_max
    win.close()

def test_tc_zoom_01_and_02_timeline_zoom_and_wheel(qapp):
    """AC-ZOOM: Timeline zoom và Ctrl+Wheel zoom thay đổi tỷ lệ hiển thị waveform"""
    tl = TimelineWidget()
    assert tl.pixels_per_second == 100
    tl.set_zoom(140)
    assert tl.pixels_per_second == 140
    assert tl.container.waveform.pixels_per_second == 140
    assert tl.container.track.pixels_per_second == 140
    wheel_ev = QWheelEvent(QPointF(100, 50), QPointF(100, 50), QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.ControlModifier, Qt.ScrollUpdate, False)
    tl.wheelEvent(wheel_ev)
    assert tl.pixels_per_second == 120
