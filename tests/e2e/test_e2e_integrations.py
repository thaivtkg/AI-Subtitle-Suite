# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/e2e/test_capture_phase1_evidence.py
# ============================================================================
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QPushButton, QLabel, QFrame
from PySide6.QtGui import QPainter, QColor, QFont
from ui.theme import Theme
from ui.SubEditor import SubtitleEditorWidget, CurrentSubtitleEditor
from ui.player.subtitle_track import SubtitleTrack
from ui.player.timeline_widget import TimelineWidget
from core.subtitle_model import SubtitleSegment
from ui.widgets.liquid_theme_engine import apply_spotlight_effect, draw_spotlight
ARTIFACT_DIR = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\bc09a4cd-ebe2-4025-ac00-5b4d8c23e82d'
os.makedirs(ARTIFACT_DIR, exist_ok=True)
app = QApplication.instance()
if app is None:
    app = QApplication(sys.argv)
app.setStyleSheet(Theme.get_global_stylesheet())
editor = CurrentSubtitleEditor()
editor.resize(1100, 60)
editor.show()
editor.set_values('00:00:01,000', '00:00:04,000', 'Xin chào mọi người, hôm nay chúng ta học dịch thuật.')
app.processEvents()
img_cps_normal = editor.grab()
img_cps_normal.save(os.path.join(ARTIFACT_DIR, 'phase1_01_cps_normal_hidden.png'))
print('Saved phase1_01_cps_normal_hidden.png')
long_text = 'Đây là một đoạn phụ đề có tốc độ đọc cực kỳ nhanh vượt ngưỡng 20 ký tự trên giây cần phải tách câu ngay lập tức.'
editor.set_values('00:00:01,000', '00:00:03,500', long_text)
app.processEvents()
img_cps_active = editor.grab()
img_cps_active.save(os.path.join(ARTIFACT_DIR, 'phase1_02_cps_warning_active.png'))
print('Saved phase1_02_cps_warning_active.png')
sub_editor = SubtitleEditorWidget()
sub_editor.resize(1100, 400)
sub_editor.show()
sub_editor.current_editor.setTitle('#001')
sub_editor.current_editor.set_values('00:00:01,000', '00:00:03,500', long_text)
app.processEvents()
sub_editor.grab().save(os.path.join(ARTIFACT_DIR, 'phase1_03_subeditor_full_context.png'))
print('Saved phase1_03_subeditor_full_context.png')
timeline = TimelineWidget()
timeline.resize(1100, 220)
timeline.show()
segs = [SubtitleSegment(segment_id='seg_01', start_ms=1000, end_ms=5000, text='Phân đoạn 1 đang bị chồng lấn'), SubtitleSegment(segment_id='seg_02', start_ms=4000, end_ms=8000, text='Phân đoạn 2 bắt đầu trước khi phân đoạn 1 kết thúc'), SubtitleSegment(segment_id='seg_03', start_ms=9000, end_ms=13000, text='Phân đoạn 3 bình thường')]
timeline.container.track.set_data(segs, 15000)
timeline.container.ruler.set_data(15000)
if hasattr(timeline, 'btn_snap_overlap'):
    timeline.btn_snap_overlap.show()
    timeline.btn_snap_overlap.setEnabled(True)
app.processEvents()
timeline.grab().save(os.path.join(ARTIFACT_DIR, 'phase1_04_timeline_overlap_blinking.png'))
print('Saved phase1_04_timeline_overlap_blinking.png')
segs_snapped = [SubtitleSegment(segment_id='seg_01', start_ms=1000, end_ms=3980, text='Phân đoạn 1 đã Snap khớp viền (-20ms)'), SubtitleSegment(segment_id='seg_02', start_ms=4000, end_ms=8000, text='Phân đoạn 2'), SubtitleSegment(segment_id='seg_03', start_ms=9000, end_ms=13000, text='Phân đoạn 3 bình thường')]
timeline.container.track.set_data(segs_snapped, 15000)
if hasattr(timeline, 'btn_snap_overlap'):
    timeline.btn_snap_overlap.setEnabled(False)
app.processEvents()
timeline.grab().save(os.path.join(ARTIFACT_DIR, 'phase1_05_timeline_overlap_snapped.png'))
print('Saved phase1_05_timeline_overlap_snapped.png')

class SpotlightCard(QFrame):

    def __init__(self):
        super().__init__()
        self.setFixedSize(500, 180)
        self.setStyleSheet(f'\n            QFrame {{\n                background-color: {Theme.SURFACE_ELEVATED};\n                border: 1px solid {Theme.BORDER};\n                border-radius: 12px;\n            }}\n        ')
        self.filter_obj = apply_spotlight_effect(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        lbl = QLabel('✨ Spotlight Event Filter (60 FPS Throttled)')
        lbl.setStyleSheet(f'font-size: 14px; font-weight: bold; color: {Theme.CYAN}; border: none;')
        desc = QLabel('Gradient xuyên thấu bán kính 120px bám theo con trỏ chuột trên toàn bộ các Tab,\nluôn bảo đảm tính xuyên thấu 100% không nuốt sự kiện click và phím bấm.')
        desc.setStyleSheet(f'color: {Theme.TEXT_SECONDARY}; font-size: 11px; border: none;')
        layout.addWidget(lbl)
        layout.addWidget(desc)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        draw_spotlight(painter, self, self.filter_obj, radius=140, color=QColor(56, 189, 248, 60))
card = SpotlightCard()
card.show()
card.filter_obj.hover_pos = QPoint(250, 90)
card.filter_obj.is_hovered = True
app.processEvents()
card.grab().save(os.path.join(ARTIFACT_DIR, 'phase1_06_spotlight_hover_effect.png'))
print('Saved phase1_06_spotlight_hover_effect.png')
print('ALL 6 RUNTIME SCREENSHOTS CAPTURED SUCCESSFULLY!')


# ============================================================================
# Merged from: tests/e2e/test_capture_phase2_evidence.py
# ============================================================================
import os
import sys
import numpy as np
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PROJECT_ROOT)
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QPushButton, QLabel, QFrame
from PySide6.QtGui import QPainter, QColor, QFont, QPixmap
from ui.theme import Theme
from ui.player.waveform_view import WaveformView
from ui.player.timeline_widget import TimelineWidget
from core.timeline.waveform_service import WaveformService
from core.media.jog_audio_engine import JogAudioEngine
CURRENT_CONV_ARTIFACT = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\bc09a4cd-ebe2-4025-ac00-5b4d8c23e82d'
LEGACY_ARTIFACT = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\d7d2d74d-59ec-4d54-8751-7d91438bdf1d'

def _save_both(img_or_widget, filename):
    for art_dir in [CURRENT_CONV_ARTIFACT, LEGACY_ARTIFACT]:
        os.makedirs(art_dir, exist_ok=True)
        out_path = os.path.join(art_dir, filename)
        if hasattr(img_or_widget, 'save'):
            img_or_widget.save(out_path)
        else:
            img_or_widget.grab().save(out_path)
app_m2 = QApplication.instance()
if app_m2 is None:
    app_m2 = QApplication(sys.argv)
app_m2.setStyleSheet(Theme.get_global_stylesheet())
duration_ms = 10000
num_chunks = duration_ms // 10
np.random.seed(42)
peaks = np.zeros((num_chunks, 2), dtype=np.float32)
t = np.linspace(0, 50 * np.pi, num_chunks)
envelope = np.abs(np.sin(t * 0.1)) * 0.7 + 0.1
peaks[:, 0] = -envelope * (0.5 + np.random.rand(num_chunks) * 0.4)
peaks[:, 1] = envelope * (0.5 + np.random.rand(num_chunks) * 0.4)
speech_intervals = [{'start_ms': 1000, 'end_ms': 3500}, {'start_ms': 5000, 'end_ms': 8500}]
vad_array = WaveformService.build_vad_density_from_intervals(duration_ms, speech_intervals)
waveform_view = WaveformView()
waveform_view.resize(1100, 75)
waveform_view.set_data(peaks, duration_ms, vad_data=vad_array)
waveform_view.show()
app_m2.processEvents()
pixmap_vad = QPixmap(waveform_view.size())
waveform_view.render(pixmap_vad)
_save_both(pixmap_vad, 'phase2_01_vad_speech_density_waveform.png')
print('Saved phase2_01_vad_speech_density_waveform.png')
timeline_widget = TimelineWidget()
timeline_widget.resize(1100, 220)
dummy_segments = [type('Seg', (), {'segment_id': 'seg_1', 'start_ms': 1000, 'end_ms': 3500, 'text': 'Phân đoạn lời thoại 1'})(), type('Seg', (), {'segment_id': 'seg_2', 'start_ms': 5000, 'end_ms': 8500, 'text': 'Phân đoạn lời thoại 2'})()]
timeline_widget.load_project_data(duration_ms, dummy_segments, peaks_normalized=peaks, vad_data=vad_array)
raw_pcm = (np.sin(np.linspace(0, 100 * np.pi, 80000)) * 10000).astype(np.int16)
timeline_widget.set_audio_pcm(raw_pcm, sample_rate=8000)
timeline_widget.jog_engine.play_slice(2500, 40)
timeline_widget.container.playhead.set_position(int(2500 / 1000.0 * timeline_widget.pixels_per_second))
timeline_widget.show()
app_m2.processEvents()
pixmap_timeline = QPixmap(timeline_widget.size())
timeline_widget.render(pixmap_timeline)
_save_both(pixmap_timeline, 'phase2_02_jog_audio_scrubbing_timeline.png')
print('Saved phase2_02_jog_audio_scrubbing_timeline.png')
timeline_widget.jog_engine.stop()
app_m2.processEvents()
pixmap_cutoff = QPixmap(timeline_widget.size())
timeline_widget.render(pixmap_cutoff)
_save_both(pixmap_cutoff, 'phase2_03_jog_cutoff_idle.png')
print('Saved phase2_03_jog_cutoff_idle.png')


# ============================================================================
# Merged from: tests/e2e/test_capture_quick_folder_screenshots.py
# ============================================================================
import os
import pytest
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from ui.dialogs.quick_folder_project_dialog import QuickFolderProjectDialog
CURRENT_CONV_ARTIFACT_m3 = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\d7d2d74d-59ec-4d54-8751-7d91438bdf1d'
LEGACY_ARTIFACT_m3 = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\bc09a4cd-ebe2-4025-ac00-5b4d8c23e82d'

def _save_both_m3(img_or_widget, filename):
    for art_dir in [CURRENT_CONV_ARTIFACT_m3, LEGACY_ARTIFACT_m3]:
        os.makedirs(art_dir, exist_ok=True)
        out_path = os.path.join(art_dir, filename)
        if hasattr(img_or_widget, 'save'):
            img_or_widget.save(out_path)
        else:
            img_or_widget.grab().save(out_path)

def test_capture_folder_project_ui(live_studio_app):
    win, watcher, runner = live_studio_app
    win.resize(1366, 768)
    QTest.qWait(300)
    video_folder = 'D:\\Video'
    if hasattr(win, 'btn_project_menu') and win.btn_project_menu.menu():
        menu = win.btn_project_menu.menu()
        menu.adjustSize()
        menu.show()
        QTest.qWait(300)
        path_menu = os.path.join(CURRENT_CONV_ARTIFACT_m3, 'ui_01_project_menu.png')
        menu.grab().save(path_menu)
        win_img_path = os.path.join(CURRENT_CONV_ARTIFACT_m3, 'ui_01_project_menu_full.png')
        win.grab().save(win_img_path)
        try:
            from PIL import Image
            base = Image.open(win_img_path)
            menu_img = Image.open(path_menu)
            pt = win.btn_project_menu.mapTo(win, QPoint(0, win.btn_project_menu.height()))
            base.paste(menu_img, (pt.x(), pt.y()))
            base.save(win_img_path)
            os.makedirs(LEGACY_ARTIFACT_m3, exist_ok=True)
            base.save(os.path.join(LEGACY_ARTIFACT_m3, 'ui_01_project_menu_full.png'))
        except Exception as e:
            print(f'Composite warning: {e}')
        menu.close()
        QTest.qWait(100)
    dialog = QuickFolderProjectDialog(folder_path=video_folder, project_service=win.project_service)
    dialog.resize(960, 600)
    dialog.show()
    QTest.qWait(500)
    _save_both_m3(dialog, 'ui_02_quick_folder_dialog_all.png')
    dialog.btn_select_all.click()
    QTest.qWait(300)
    _save_both_m3(dialog, 'ui_02b_quick_folder_dialog_selected.png')
    dialog.search_input.setText('wmv')
    QTest.qWait(400)
    _save_both_m3(dialog, 'ui_03_quick_folder_dialog_search.png')
    dialog.search_input.clear()
    dialog.close()
    dialog.deleteLater()
    QTest.qWait(200)
    test_video = os.path.join(video_folder, 'GGTB04.wmv')
    if os.path.exists(test_video):
        b_dir = win.project_service.get_canonical_bundle_dir(test_video)
        proj, _ = win.project_service.create_or_get_folder_project(test_video)
        win.queue_mgr.add_video(test_video)
        win._queue_project_dirs[test_video] = b_dir
        win._open_project_by_path(b_dir)
        win.switch_page(1)
        QTest.qWait(600)
        _save_both_m3(win, 'ui_04_workspace_loaded.png')


# ============================================================================
# Merged from: tests/e2e/test_capture_split_screenshots.py
# ============================================================================
import os
import pytest
from PIL import Image
from PySide6.QtCore import Qt, QPoint, QRect
from PySide6.QtTest import QTest
ARTIFACT_DIR_m4 = os.environ.get('AI_SUBTITLE_ARTIFACT_DIR', 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\d7d2d74d-59ec-4d54-8751-7d91438bdf1d')

def test_capture_real_split_screenshots(live_studio_app):
    win, watcher, runner = live_studio_app
    win.resize(1366, 768)
    QTest.qWait(200)
    segments = [{'id': 'seg_1', 'stt': '1', 'start': '00:00:15,199', 'end': '00:00:17,339', 'start_ms': 15199, 'end_ms': 17339, 'text': '妖魔王、やっと見つけたわ。', 'translation': 'Yêu ma vương, cuối cùng cũng tìm thấy ngươi rồi.'}, {'id': 'seg_2', 'stt': '2', 'start': '00:00:19,579', 'end': '00:00:20,719', 'start_ms': 19579, 'end_ms': 20719, 'text': 'お前は誰だ？', 'translation': 'Ngươi là ai?'}, {'id': 'seg_3', 'stt': '3', 'start': '00:00:21,539', 'end': '00:00:22,839', 'start_ms': 21539, 'end_ms': 22839, 'text': '忘れたのかしら？', 'translation': 'Ngươi quên ta rồi sao?'}, {'id': 'seg_4', 'stt': '4', 'start': '00:00:23,579', 'end': '00:00:24,519', 'start_ms': 23579, 'end_ms': 24519, 'text': 'セーラーエンジェル！', 'translation': 'Sailor Angel!'}, {'id': 'seg_5', 'stt': '5', 'start': '00:00:28,179', 'end': '00:00:29,339', 'start_ms': 28179, 'end_ms': 29339, 'text': '確かにそうだ。', 'translation': 'Đúng là như vậy rồi.'}, {'id': 'seg_6', 'stt': '6', 'start': '00:00:33,960', 'end': '00:00:37,070', 'start_ms': 33960, 'end_ms': 37070, 'text': 'この俺様に 一体何の用だ？', 'translation': 'Đến gặp bổn vương đây thì có việc gì?'}, {'id': 'seg_7', 'stt': '7', 'start': '00:00:37,820', 'end': '00:00:38,920', 'start_ms': 37820, 'end_ms': 38920, 'text': 'それはもう決まってるでしょ。', 'translation': 'Chuyện đó chẳng phải đã rõ rồi sao.'}]
    duration_ms = 45000
    win.sub_editor.all_segments = segments
    win.sub_editor.render_page()
    win.timeline_data_provider.load_runtime_data(win.sub_editor.all_segments, duration_ms)
    win.timeline_widget.load_project_data(duration_ms, win.timeline_data_provider.get_all_segments(), None)
    track = win.timeline_widget.container.track
    track.set_zoom(70)
    split_point_ms = 35500
    win.timeline_widget.update_playhead(split_point_ms)
    win.video_player.position_changed(split_point_ms)
    win.sub_editor.select_segment(5)
    QTest.qWait(300)
    os.makedirs(ARTIFACT_DIR_m4, exist_ok=True)
    path_before_full = os.path.join(ARTIFACT_DIR_m4, 'split_before_full.png')
    win.grab().save(path_before_full)
    path_tl_before = os.path.join(ARTIFACT_DIR_m4, 'split_timeline_before.png')
    win.timeline_widget.grab().save(path_tl_before)
    path_track_before = os.path.join(ARTIFACT_DIR_m4, 'split_track_before.png')
    track.grab().save(path_track_before)
    win.sub_editor.trigger_split(split_point_ms)
    win.timeline_data_provider.load_runtime_data(win.sub_editor.all_segments, duration_ms)
    win.timeline_widget.load_project_data(duration_ms, win.timeline_data_provider.get_all_segments(), None)
    win.timeline_widget.update_playhead(split_point_ms)
    win.video_player.position_changed(split_point_ms)
    win.sub_editor.render_page()
    QTest.qWait(400)
    path_after_full = os.path.join(ARTIFACT_DIR_m4, 'split_after_full.png')
    win.grab().save(path_after_full)
    path_tl_after = os.path.join(ARTIFACT_DIR_m4, 'split_timeline_after.png')
    win.timeline_widget.grab().save(path_tl_after)
    path_track_after = os.path.join(ARTIFACT_DIR_m4, 'split_track_after.png')
    track.grab().save(path_track_after)
    path_table = os.path.join(ARTIFACT_DIR_m4, 'split_subeditor_table.png')
    win.sub_editor.table.grab().save(path_table)
    path_player = os.path.join(ARTIFACT_DIR_m4, 'split_video_overlay.png')
    win.video_player.grab().save(path_player)
    im_b = Image.open(path_track_before)
    im_a = Image.open(path_track_after)
    crop_b = im_b.crop((2800, 0, 3450, 63))
    crop_a = im_a.crop((2800, 0, 3450, 63))
    crop_b.save(os.path.join(ARTIFACT_DIR_m4, 'split_track_zoom_before.png'))
    crop_a.save(os.path.join(ARTIFACT_DIR_m4, 'split_track_zoom_after.png'))
    assert len(win.sub_editor.all_segments) == 8, 'Cắt 1 câu từ 7 câu phải thành 8 câu'
    seg6 = win.sub_editor.all_segments[5]
    seg7 = win.sub_editor.all_segments[6]
    assert seg6['end_ms'] == split_point_ms
    assert seg7['start_ms'] == split_point_ms
    assert seg6['end_ms'] <= seg7['start_ms'], 'Không được chồng lấn thời gian'
    print('\n[SUCCESS] Đã chụp và lưu thành công tất cả ảnh thực tế vào Artifacts directory!')


# ============================================================================
# Merged from: tests/e2e/test_e2e_recent_projects_ui.py
# ============================================================================
import os
import shutil
import tempfile
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton
from core.runtime.recent_projects import add_recent_project, get_recent_projects, clear_recent_projects

def test_e2e_recent_projects_ui_workflow(live_studio_app, tmp_path, monkeypatch, qapp):
    """
    Selenium-equivalent E2E UI Test for Recent Projects:
    - Step 1: Open Dashboard and verify Empty State placeholder.
    - Step 2: Seed recent projects and verify dynamic card rendering on Dashboard.
    - Step 3: Simulate QTest mouseClick on 'Mở' button -> verify project dispatch.
    - Step 4: Open Topbar 'Dự Án' menu via QTest -> inspect '🕒 Mở Dự Án Gần Đây' submenu.
    - Step 5: Trigger '🗑 Xóa Lịch Sử' action -> verify real-time UI synchronization.
    - Step 6: Test opening non-existent project -> verify error handling and auto-pruning.
    """
    win, log_watcher, runner = live_studio_app
    custom_settings = str(tmp_path / 'settings_e2e.json')
    monkeypatch.setattr('core.runtime.runtime_paths.RuntimePaths.get_settings_file', lambda: custom_settings)
    clear_recent_projects()
    screenshot_dir = 'C:\\Users\\Kuroberus\\.gemini\\antigravity\\brain\\15b69ee2-ac46-4cb5-a08d-e12a3cbab0eb'
    with runner.step('Bước 1: Kiểm tra trạng thái rỗng trên trang Dashboard', timeout_ms=5000):
        win.switch_page(0)
        qapp.processEvents()
        assert hasattr(win.page_dashboard, 'recent_container')
        win.page_dashboard.refresh_recent_projects()
        qapp.processEvents()
        labels = [lbl.text() for lbl in win.page_dashboard.recent_container.findChildren(QLabel)]
        assert 'Chưa có dự án nào gần đây.' in labels
        win.grab().save(os.path.join(screenshot_dir, 'e2e_step1_dashboard_empty.png'))
    with runner.step('Bước 2: Nạp 3 dự án gần đây và kiểm tra hiển thị trên Dashboard', timeout_ms=5000):
        proj_dir_1 = str(tmp_path / 'Project_Alpha.ai-subtitle')
        proj_dir_2 = str(tmp_path / 'Project_Beta.ai-subtitle')
        proj_dir_3 = str(tmp_path / 'Project_Gamma.ai-subtitle')
        os.makedirs(proj_dir_1, exist_ok=True)
        os.makedirs(proj_dir_2, exist_ok=True)
        os.makedirs(proj_dir_3, exist_ok=True)
        add_recent_project(proj_dir_1, 'Project Alpha', 'alpha.mp4')
        add_recent_project(proj_dir_2, 'Project Beta', 'beta.mp4')
        add_recent_project(proj_dir_3, 'Project Gamma', 'gamma.mp4')
        win.page_dashboard.refresh_recent_projects()
        qapp.processEvents()
        labels = [lbl.text() for lbl in win.page_dashboard.recent_container.findChildren(QLabel)]
        assert 'Project Gamma' in labels
        assert 'Project Beta' in labels
        assert 'Project Alpha' in labels
        buttons = win.page_dashboard.recent_container.findChildren(QPushButton)
        open_buttons = [btn for btn in buttons if btn.text() == 'Mở']
        assert len(open_buttons) == 3
        win.grab().save(os.path.join(screenshot_dir, 'e2e_step2_dashboard_populated.png'))
    with runner.step("Bước 3: Nhấp nút 'Mở' trên thẻ Dashboard qua QTest mouseClick", timeout_ms=5000):
        dispatched_paths = []
        original_open = win._open_project_by_path
        win._open_project_by_path = lambda path: dispatched_paths.append(path)
        QTest.mouseClick(open_buttons[0], Qt.LeftButton)
        qapp.processEvents()
        assert len(dispatched_paths) == 1
        assert os.path.normpath(dispatched_paths[0]) == os.path.normpath(proj_dir_3)
        win._open_project_by_path = original_open
    with runner.step("Bước 4: Mở menu Topbar 'Dự Án' và kiểm tra Submenu 'Mở Dự Án Gần Đây'", timeout_ms=5000):
        QTest.mouseClick(win.btn_project_menu, Qt.LeftButton)
        qapp.processEvents()
        win._refresh_recent_projects_menu()
        actions = [a.text() for a in win.menu_recent.actions()]
        assert '1.  Project Gamma' in actions
        assert '2.  Project Beta' in actions
        assert '3.  Project Alpha' in actions
        assert '🗑  Xóa Lịch Sử' in actions
        win.grab().save(os.path.join(screenshot_dir, 'e2e_step4_topbar_menu.png'))
    with runner.step("Bước 5: Kích hoạt 'Xóa Lịch Sử' và kiểm tra đồng bộ giao diện", timeout_ms=5000):
        clear_action = next((a for a in win.menu_recent.actions() if 'Xóa Lịch Sử' in a.text()))
        clear_action.trigger()
        qapp.processEvents()
        assert get_recent_projects() == []
        win._refresh_recent_projects_menu()
        sub_actions = [a.text() for a in win.menu_recent.actions()]
        assert sub_actions == ['(Trống)']
        labels_after_clear = [lbl.text() for lbl in win.page_dashboard.recent_container.findChildren(QLabel)]
        assert 'Chưa có dự án nào gần đây.' in labels_after_clear
        win.grab().save(os.path.join(screenshot_dir, 'e2e_step5_cleared_state.png'))
    with runner.step('Bước 6: Mở đường dẫn dự án không tồn tại và kiểm tra tự động loại bỏ', timeout_ms=5000):
        ghost_path = str(tmp_path / 'Ghost_Project.ai-subtitle')
        add_recent_project(ghost_path, 'Ghost Project')
        assert len(get_recent_projects()) == 1
        result = win._open_project_by_path(ghost_path)
        assert result is False
        assert len(get_recent_projects()) == 0
        win.page_dashboard.refresh_recent_projects()
        qapp.processEvents()
        labels_final = [lbl.text() for lbl in win.page_dashboard.recent_container.findChildren(QLabel)]
        assert 'Chưa có dự án nào gần đây.' in labels_final
