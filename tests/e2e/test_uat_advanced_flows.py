# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/uat/test_drawer_interaction_uat.py
# ============================================================================
import pytest
from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from tests.e2e.conftest import MockProjectService

@pytest.fixture
def gui_app(qapp, tmp_path):
    project_service = MockProjectService(str(tmp_path))
    window = MainWindow(project_service=project_service)
    window.resize(1000, 600)
    window.show()
    QTest.qWait(100)
    return window

def test_drawer_interaction_and_z_order(gui_app):
    window = gui_app
    window._toggle_ai_drawer()
    QTest.qWait(500)
    assert window.overlay_host.isVisible()
    assert window.generation_drawer.pos().x() < window.width() - 50
    drawer = window.generation_drawer
    nav_list = drawer.findChild(object, 'NavRail')
    dock_tabs = window.dock_tabs
    assert nav_list is not None
    assert dock_tabs is not None
    assert window.generation_action_footer is not None
    assert window.generation_action_footer.isVisible()
    assert window.generation_panel.btn_generate.isVisible()
    context_item_rect = nav_list.visualItemRect(nav_list.item(1))
    QTest.mouseClick(nav_list.viewport(), Qt.LeftButton, pos=context_item_rect.center())
    QTest.qWait(100)
    assert dock_tabs.currentIndex() == 1
    assert window.generation_action_footer.isVisible()
    style_item_rect = nav_list.visualItemRect(nav_list.item(2))
    QTest.mouseClick(nav_list.viewport(), Qt.LeftButton, pos=style_item_rect.center())
    QTest.qWait(100)
    assert dock_tabs.currentIndex() == 2
    assert window.generation_action_footer.isVisible()
    quality_item_rect = nav_list.visualItemRect(nav_list.item(3))
    QTest.mouseClick(nav_list.viewport(), Qt.LeftButton, pos=quality_item_rect.center())
    QTest.qWait(100)
    assert dock_tabs.currentIndex() == 3
    assert window.generation_action_footer.isVisible()
    log_item_rect = nav_list.visualItemRect(nav_list.item(4))
    QTest.mouseClick(nav_list.viewport(), Qt.LeftButton, pos=log_item_rect.center())
    QTest.qWait(100)
    assert dock_tabs.currentIndex() == 4
    assert window.generation_action_footer.isVisible()
    QTest.mouseClick(nav_list.viewport(), Qt.LeftButton, pos=style_item_rect.center())
    QTest.qWait(100)
    assert dock_tabs.currentIndex() == 2
    style_page = window.page_settings
    assert style_page is not None
    combo = style_page.motion_preset_combo
    combo.setCurrentIndex(1)
    assert combo.currentIndex() == 1
    QTest.mouseClick(drawer, Qt.LeftButton, pos=QPoint(50, 50))
    QTest.qWait(100)
    assert window.overlay_host.isVisible()
    assert window.generation_drawer.pos().x() < window.width() - 50
    QTest.mouseClick(window.overlay_host, Qt.LeftButton, pos=QPoint(50, 50))
    QTest.qWait(500)
    assert not window.overlay_host.isVisible()


# ============================================================================
# Merged from: tests/uat/test_drawer_workspace_regression.py
# ============================================================================
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from tests.e2e.conftest import MockProjectService

def _is_inside(widget, ancestor):
    while widget is not None:
        if widget is ancestor:
            return True
        widget = widget.parentWidget()
    return False

def test_drawer_stays_above_timeline_dock_in_workspace(qapp, tmp_path):
    window = MainWindow(project_service=MockProjectService(str(tmp_path)))
    window.resize(1200, 800)
    window.show()
    QTest.qWait(100)
    window.switch_page(1)
    QTest.qWait(100)
    assert window.timeline_dock.isVisible()
    window._toggle_ai_drawer()
    QTest.qWait(500)
    drawer = window.generation_drawer
    probe = drawer.mapToGlobal(QPoint(drawer.width() // 2, drawer.height() - 20))
    hit = QApplication.widgetAt(probe)
    assert _is_inside(hit, drawer), f'drawer covered by {hit!r}'
    assert not _is_inside(hit, window.timeline_dock)
    window.switch_page(0)
    window.switch_page(1)
    QTest.qWait(100)
    hit = QApplication.widgetAt(probe)
    assert _is_inside(hit, drawer), f'drawer covered by {hit!r}'
    assert window.generation_panel._get_current_segments() is window.sub_editor.all_segments
    from tests.e2e.conftest import generate_fake_segments
    window.sub_editor.save_draft = lambda *a, **k: None
    assert window.generation_panel._replace_editor_segments(generate_fake_segments(3))
    assert len(window.sub_editor.all_segments) == 3
    assert len(window.timeline_data_provider.get_all_segments()) == 3
    window.close()


# ============================================================================
# Merged from: tests/uat/test_ui_sync_uat.py
# ============================================================================
import pytest
from tests.e2e.conftest import generate_fake_segments
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.restore_generation_command import RestoreGenerationCommand
from ui.SubEditor import SubtitleEditorWidget

def test_ui_sync_after_rollback_undo_redo(qapp, temp_project_dir, gen_service):
    """
    Test that the UI (Table, Current Subtitle, all_segments) stays fully synchronized
    after Rollback, Undo, and Redo.
    """
    undo_manager = GlobalUndoManager()
    sub_editor = SubtitleEditorWidget()
    sub_editor.undo_manager = undo_manager
    undo_manager.state_changed.connect(sub_editor.render_page)
    segments_100 = generate_fake_segments(100)
    sub_editor.all_segments = segments_100
    sub_editor.render_page()
    assert sub_editor.table.rowCount() == 100
    sub_editor.current_index = 20
    sub_editor._load_current_editor()
    seg_20 = segments_100[20]
    from ui.SubEditor import ms_to_time_str
    expected_start = ms_to_time_str(seg_20['start'])
    assert sub_editor.inp_start.text() == expected_start
    segments_30 = generate_fake_segments(30)
    cmd = RestoreGenerationCommand(sub_editor.all_segments, segments_30, sub_editor.all_segments)
    undo_manager.push(cmd)
    qapp.processEvents()
    assert len(sub_editor.all_segments) == 30
    assert sub_editor.table.rowCount() == 30
    sub_editor.current_index = 20
    sub_editor._load_current_editor()
    seg_20_new = segments_30[20]
    from ui.SubEditor import ms_to_time_str
    expected_start_new = ms_to_time_str(seg_20_new['start'])
    assert sub_editor.inp_start.text() == expected_start_new
    undo_manager.undo()
    qapp.processEvents()
    assert len(sub_editor.all_segments) == 100
    assert sub_editor.table.rowCount() == 100
    sub_editor.current_index = 20
    sub_editor._load_current_editor()
    assert sub_editor.inp_start.text() == expected_start
    undo_manager.redo()
    qapp.processEvents()
    assert len(sub_editor.all_segments) == 30
    assert sub_editor.table.rowCount() == 30
    sub_editor.current_index = 20
    sub_editor._load_current_editor()
    assert sub_editor.inp_start.text() == expected_start_new
