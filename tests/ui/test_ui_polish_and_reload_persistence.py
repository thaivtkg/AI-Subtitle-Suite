import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QWidget

from core.project.project_state import ProjectState, TimingState
from core.runtime.runtime_paths import RuntimePaths
from main import _apply_win32_window_icon, _destroy_win32_icons, _reapply_win32_window_icon_handles
from ui.Gui import MainWindow
from ui.dialogs.asr_config_dialogs import ModelConfigDialog
from ui.pages.settings_page import SettingsCenterPage
from ui.subtitle_generation_panel import SubtitleGenerationPanel
from ui.subtitle_inspector_panel import (
    SubtitleInspectorPanel,
    VietnameseFontComboBox,
    get_vietnamese_prioritized_fonts,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_vietnamese_fonts_prioritized_and_combo_api_compatible(qapp):
    ordered = get_vietnamese_prioritized_fonts()
    assert ordered
    vi_set = set(QFontDatabase.families(QFontDatabase.WritingSystem.Vietnamese))
    if vi_set and any(f not in vi_set for f in ordered):
        assert ordered[0] in vi_set
        first_non_vi = next(i for i, f in enumerate(ordered) if f not in vi_set)
        assert all(f not in vi_set for f in ordered[first_non_vi:])

    combo = VietnameseFontComboBox()
    panel = SubtitleInspectorPanel()
    settings = SettingsCenterPage()
    try:
        assert isinstance(panel.cmb_font, VietnameseFontComboBox)
        emitted = []
        combo.currentFontChanged.connect(lambda f: emitted.append(f.family()))

        combo.setCurrentFont("Courier New")
        assert combo.currentFont().family() == "Courier New"
        assert "Courier New" in emitted

        combo.setCurrentFont(QFont("Tahoma"))
        assert combo.currentFont().family() == "Tahoma"
        assert combo.view().textElideMode() == Qt.TextElideMode.ElideNone

        assert settings.font_combo.count() >= 4
        assert settings.font_combo.view().textElideMode() == Qt.TextElideMode.ElideNone
        if vi_set:
            assert settings.font_combo.itemText(0) in vi_set
    finally:
        combo.deleteLater()
        panel.deleteLater()
        settings.deleteLater()


def test_model_config_dialog_prevents_combo_text_truncation(qapp):
    gen_service = MagicMock()
    gen_service.project_service.current_project = None
    panel = SubtitleGenerationPanel(gen_service)
    dlg = ModelConfigDialog(panel.take_model_config_widget())
    dlg.show()
    qapp.processEvents()
    try:
        assert dlg.width() >= 610
        for combo in (panel.cmb_model, panel.cmb_specialized_model, panel.cmb_compute, panel.cmb_language):
            assert combo.width() == 276
            assert combo.view().textElideMode() == Qt.TextElideMode.ElideNone
            fm = combo.fontMetrics()
            max_w = max((fm.horizontalAdvance(combo.itemText(i)) for i in range(combo.count())), default=0)
            assert combo.view().minimumWidth() >= max_w + 56
    finally:
        dlg.close()
        dlg.deleteLater()
        panel.deleteLater()


def test_win32_window_icon_and_reapply_handles(qapp):
    icon_path = str(RuntimePaths.get_resources_dir() / "app_icon.ico")
    assert os.path.isfile(icon_path)
    w = QWidget()
    handles = _apply_win32_window_icon(w, icon_path)
    try:
        if os.name == "nt":
            assert handles[0] != 0 and handles[1] != 0
        _reapply_win32_window_icon_handles(w, handles)
    finally:
        _destroy_win32_icons(handles)
        w.close()
        w.deleteLater()


def test_asr_mode_persists_model_selection_and_reload_saves_dirty_project(qapp):
    timing = TimingState()
    project = SimpleNamespace(state=ProjectState(task_mode="asr", timing=timing, dirty=False))
    project_service = MagicMock()
    project_service.current_project = project

    def _mark_dirty():
        project.state.dirty = True

    project_service.mark_dirty.side_effect = _mark_dirty
    gen_service = MagicMock()
    gen_service.project_service = project_service

    panel = SubtitleGenerationPanel(gen_service)
    try:
        idx_turbo = panel.cmb_model.findData("large-v3-turbo")
        idx_v3 = panel.cmb_model.findData("large-v3")
        assert idx_turbo >= 0 and idx_v3 >= 0
        panel.cmb_model.setCurrentIndex(idx_turbo)
        project.state.dirty = False
        panel.cmb_model.setCurrentIndex(idx_v3)
        assert timing.model_size == "large-v3"
        assert project.state.dirty is True

        # Reset dirty & ensure reload saves when project.state.dirty is True even if revision_tracker is clean
        host = MainWindow.__new__(MainWindow)
        host.project_service = project_service
        host.revision_tracker = SimpleNamespace(is_dirty=False)
        host._is_any_background_task_running_for_reload = lambda: False
        saved = []
        host.action_save_project = lambda: (saved.append(True) or True)
        host._in_process_reload_callback = lambda _w: None
        assert MainWindow.action_reload_app(host) is True
        assert saved == [True]
    finally:
        panel.deleteLater()


def test_settings_persist_asr_model_and_batch_import_timing_checkbox_across_reload(qapp):
    saved_store: dict = {}

    def _fake_load():
        return dict(saved_store)

    def _fake_save(data):
        saved_store.clear()
        saved_store.update(data)

    with patch("ui.Gui.load_settings", side_effect=_fake_load), \
         patch("ui.Gui.save_settings", side_effect=_fake_save):
        win = MainWindow()
        try:
            idx_v3 = win.generation_panel.cmb_model.findData("large-v3")
            assert idx_v3 >= 0
            win.generation_panel.cmb_model.setCurrentIndex(idx_v3)
            win.page_export.chk_batch_import_apply_timing.setChecked(True)
            win.close()
        finally:
            win.deleteLater()

        assert saved_store.get("asr_model_size") == "large-v3"
        assert saved_store.get("batch_import_apply_timing") is True

        win2 = MainWindow()
        try:
            assert win2.generation_panel.cmb_model.currentData() == "large-v3"
            assert win2.page_export.chk_batch_import_apply_timing.isChecked() is True
        finally:
            win2.close()
            win2.deleteLater()
