"""Verification & zero-regression suite for Đợt 3.7 (Remove Audio Review Tab)."""

from __future__ import annotations

import copy
from unittest.mock import MagicMock

from core.audio_review import ApplyAudioReviewDiffCommand
from core.audio_review.apply_diff_command import (
    ApplyAudioReviewDiffCommand as DirectApplyDiffCommand,
)
from core.project.project_state import WorkspaceState
from core.project.workspace_service import WorkspaceService
from ui.Gui import MainWindow
from ui.guidance.navigation_adapter import MainWindowRouter, NavigationAdapter
from ui.liquid_nav import LiquidNavWidget


def _mock_project_service(tmp_path):
    svc = MagicMock()
    svc.project_dir = str(tmp_path)
    svc.current_project = None
    return svc


def test_audio_review_tab_fully_removed_and_nav_intact(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        # 1. Sidebar & LiquidNavWidget have no Audio Review tab/route (ID 10 = Subtitle Final Review V1.1)
        nav = LiquidNavWidget()
        try:
            assert [t["id"] for t in nav.tabs] == [0, 1, 10, 3, 5, 6]
            assert all("Kiểm âm" not in t["tooltip"] for t in nav.tabs)
            assert all(t["id"] not in (7, 8, 9) for t in nav.tabs)
        finally:
            nav.close()

        assert [t["id"] for t in win.liquid_nav.tabs] == [0, 1, 10, 3, 5, 6]
        assert not hasattr(win, "page_audio_review")
        assert len(win.stack.widgets) == 7
        for removed_attr in (
            "_sync_audio_review_page",
            "_prepare_gpu_for_audio_review",
            "_on_apply_audio_review_changes",
            "_on_export_audio_review_flagged",
            "_on_audio_review_preview_range",
            "_audio_review_gap_preset",
        ):
            assert not hasattr(win, removed_attr)

        # 2. Guidance router & WorkspaceService mappings
        assert "audio_review" not in NavigationAdapter.ROUTE_MAP
        assert MainWindowRouter.INDEX_TO_NAV_INDEX.get(6) == 10
        assert WorkspaceService.PAGE_TO_NAV_MAP["audio_review"] == 1
        assert 7 not in WorkspaceService.NAV_TO_PAGE_MAP

        # 3. Remaining stack indices & menu actions work identically
        expected_stack = {
            0: 0,  # Dashboard
            1: 1,  # Studio Workspace
            3: 2,  # Queue & Output
            4: 3,  # Draft Center (menu)
            5: 4,  # Export Center
            6: 5,  # Settings
        }
        for nav_idx, stack_idx in expected_stack.items():
            win.switch_page(nav_idx, animate=False)
            assert win._active_nav_index == nav_idx
            assert win.stack.current_index == stack_idx

        proj_menu = win.btn_project_menu.menu()
        draft_action = next(a for a in proj_menu.actions() if "Draft" in a.text())
        draft_action.trigger()
        assert win.stack.current_index == 3
        assert win.lbl_page_title.text() == "Draft Center"

        shortcuts = {s.action_id: s.sequence for s in win.shortcut_provider.get_shortcuts()}
        assert shortcuts.get("help.hotkeys") == "F1"

        # 4. Removed tabs redirect safely to Studio Workspace (1)
        for old_tab in (7, 8, 9):
            win.switch_page(old_tab, animate=False)
            assert win._active_nav_index == 1
            assert win.stack.current_index == 1

        # 5. AI/background busy checks stay clean
        assert win._is_any_ai_process_running() is False
        assert win._is_any_background_task_running_for_reload() is False
    finally:
        win.close()


def test_shared_apply_diff_command_preserved_for_smart_merge_undo():
    assert ApplyAudioReviewDiffCommand is DirectApplyDiffCommand
    live = [{"id": "s1", "text": "before"}]
    cmd = ApplyAudioReviewDiffCommand(
        [{"id": "s1", "text": "before"}],
        [{"id": "s1", "text": "after"}],
        live,
    )
    cmd.redo()
    assert live == [{"id": "s1", "text": "after"}]
    cmd.undo()
    assert live == [{"id": "s1", "text": "before"}]


def test_legacy_project_with_audio_review_metadata_and_active_page_immutable(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    shadow_srt = tmp_path / "legacy_shadow.srt"
    shadow_srt.write_text("", encoding="utf-8")

    # Fixture created by older versions with audio_review_origin metadata and active_page='audio_review'
    canonical_before = [
        {
            "id": "seg_gap_1",
            "stt": "1",
            "start": "00:00:01,200",
            "end": "00:00:03,400",
            "start_ms": 1200,
            "end_ms": 3400,
            "text": "Câu bổ sung từ gap",
            "original_text": "あ、ほんとだ",
            "status": "translated",
            "metadata": {"type": "normal", "audio_review_origin": "gap"},
        },
        {
            "id": "seg_reb_2",
            "stt": "2",
            "start": "00:00:05,000",
            "end": "00:00:07,500",
            "start_ms": 5000,
            "end_ms": 7500,
            "text": "Câu tái tạo giữ nguyên",
            "original_text": "大丈夫ですよ",
            "status": "translated",
            "metadata": {"type": "normal", "audio_review_origin": "rebuild"},
        },
        {
            "id": "seg_jp_3",
            "stt": "3",
            "start": "00:00:09,000",
            "end": "00:00:11,000",
            "start_ms": 9000,
            "end_ms": 11000,
            "text": "Câu gốc tiếng Nhật",
            "original_text": "おはよう",
            "status": "draft",
            "metadata": {"type": "normal", "audio_review_origin": "japanese"},
        },
    ]

    ws_state = WorkspaceState(active_page="audio_review")
    nav_target = WorkspaceService.PAGE_TO_NAV_MAP.get(ws_state.active_page, 1)
    assert nav_target == 1

    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.switch_page(nav_target, animate=False)
        win.sub_editor.load_canonical_segments(copy.deepcopy(canonical_before), str(shadow_srt))

        loaded = win.sub_editor.all_segments
        assert len(loaded) == len(canonical_before)
        for idx, (orig, cur) in enumerate(zip(canonical_before, loaded)):
            assert cur["id"] == orig["id"]
            assert cur["stt"] == orig["stt"]
            assert cur["start"] == orig["start"]
            assert cur["end"] == orig["end"]
            assert cur["text"] == orig["text"]
            assert cur["original_text"] == orig["original_text"]
            assert cur["metadata"] == orig["metadata"], f"Row {idx} metadata mutated"

        # Editing and GlobalUndoManager still work normally on legacy Audio Review subtitles
        win.sub_editor.select_segment(0)
        win.sub_editor.current_editor.text_edit.setPlainText("Bản sửa mới")
        win.sub_editor.current_editor.commit_pending_edit()
        assert win.sub_editor.all_segments[0]["text"] == "Bản sửa mới"
        assert win.undo_manager.undo() is True
        assert win.sub_editor.all_segments[0]["text"] == "Câu bổ sung từ gap"
        assert win.undo_manager.redo() is True
        assert win.sub_editor.all_segments[0]["text"] == "Bản sửa mới"
    finally:
        win.close()
