"""Subtitle Review V1.2 Session Gating, Scope Isolation & Right-Click Preservation Tests (T01-T22)."""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QMessageBox
import pytest

from core.media.playback_coordinator import PlaybackMode
from core.project.workspace_service import WorkspaceService
from core.review import ReviewStateStore, ReviewStatus
from ui.Gui import MainWindow
from ui.toast import Toast


def _mock_project_service(tmp_path):
    svc = MagicMock()
    svc.project_dir = str(tmp_path)
    svc.current_project = None
    return svc


def _make_segments(count: int, step_ms: int = 3000, duration_ms: int = 2000) -> list[dict]:
    segs = []
    for i in range(count):
        s = i * step_ms
        e = s + duration_ms
        h1, rem1 = divmod(s, 3600000)
        m1, rem1 = divmod(rem1, 60000)
        sec1, ms1 = divmod(rem1, 1000)
        h2, rem2 = divmod(e, 3600000)
        m2, rem2 = divmod(rem2, 60000)
        sec2, ms2 = divmod(rem2, 1000)
        segs.append(
            {
                "id": f"seg_{i + 1:05d}",
                "stt": str(i + 1),
                "start": f"{h1:02d}:{m1:02d}:{sec1:02d},{ms1:03d}",
                "end": f"{h2:02d}:{m2:02d}:{sec2:02d},{ms2:03d}",
                "start_ms": s,
                "end_ms": e,
                "text": f"Phụ đề câu số {i + 1}",
                "original_text": f"原文 {i + 1}",
                "style_preset": "normal",
            }
        )
    return segs


def _create_window(qtbot, tmp_path, monkeypatch, *, seg_count: int = 10, create_video: bool = True):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    segs = _make_segments(seg_count)
    shadow = tmp_path / "project.srt"
    shadow.write_text("", encoding="utf-8")
    win.sub_editor.load_canonical_segments(segs, str(shadow))
    if create_video:
        mp4 = tmp_path / "media.mp4"
        mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(mp4)
        win.video_player._playback_video_path = str(mp4)
    monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: max(60_000, seg_count * 3500))
    return win, segs


def test_t01_direct_open_tab10_is_true_empty_even_with_801_subs_and_video(qtbot, tmp_path, monkeypatch):
    win, _segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=801, create_video=True)
    try:
        win.switch_page(10, animate=False)
        page = win.page_subtitle_review
        assert win._active_nav_index == 10
        assert win.playback_coordinator.mode == PlaybackMode.NONE
        assert win.playback_coordinator.is_review_owner() is False
        assert win.video_stack.parentWidget() is win.workspace_player_host
        assert win.video_stack.parentWidget() is not page.review_player_host
        assert page.has_active_session() is False
        assert page.table.rowCount() == 0
        assert page.current_playlist is None
        assert page.empty_player_placeholder.isHidden() is False
        assert page.btn_approve.isEnabled() is False
        assert page.btn_apply_edit.isEnabled() is False

        # Clicking "Mở Video Workspace" returns to Tab 1
        page.btn_open_workspace.click()
        assert win._active_nav_index == 1
    finally:
        win.close()


def test_t02_t03_t04_t05_right_click_preserve_multisel_cross_page_and_toolbar(
    qtbot, qapp, tmp_path, monkeypatch
):
    win, segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=120, create_video=True)
    try:
        win.switch_page(1, animate=False)
        win.resize(1280, 760)
        win.show()
        qapp.processEvents()

        se = win.sub_editor
        table = se.table
        sm = table.selectionModel()

        # Select rows 1, 3, 5 in view (STTs 2, 4, 6)
        table.clearSelection()
        for row in (1, 3, 5):
            sm.select(table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        assert se._get_selected_source_indices() == [1, 3, 5]

        # T02: Real right-click INSIDE existing multi-selection MUST preserve selection
        row3_pos = table.visualRect(table.model().index(3, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, row3_pos)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, row3_pos)
        qapp.processEvents()
        assert se._get_selected_source_indices() == [1, 3, 5]

        play_calls = []
        monkeypatch.setattr(win.video_player.player, "play", lambda: play_calls.append("play"))

        _RealQMenu = QMenu
        captured = []

        class _TriggerReviewMenu(_RealQMenu):
            def exec(self, *_a, **_kw):
                captured.extend(a.text() for a in self.actions() if a.text())
                return next(a for a in self.actions() if "Gửi 3 câu đã chọn sang Rà soát phụ đề" in a.text())

        with patch("PySide6.QtWidgets.QMenu", _TriggerReviewMenu):
            se._show_table_context_menu(row3_pos)

        assert "Gửi 3 câu đã chọn sang Rà soát phụ đề" in captured
        assert win._active_nav_index == 10
        assert win.playback_coordinator.mode == PlaybackMode.REVIEW
        assert play_calls == []

        page = win.page_subtitle_review
        assert page.has_active_session() is True
        assert page.selected_scope_ids == ["seg_00002", "seg_00004", "seg_00006"]
        assert page.table.rowCount() == 3
        assert [page.table.item(r, 0).text() for r in range(3)] == ["2", "4", "6"]

        # End Review & return to Workspace; T03 right-click OUTSIDE selection picks single row
        win._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
        assert page.has_active_session() is False

        row7_pos = table.visualRect(table.model().index(7, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, row7_pos)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, row7_pos)
        qapp.processEvents()
        assert se._get_selected_source_indices() == [7]

        single_labels = []

        class _InspectSingleMenu(_RealQMenu):
            def exec(self, *_a, **_kw):
                single_labels.extend(a.text() for a in self.actions() if a.text())
                return None

        with patch("PySide6.QtWidgets.QMenu", _InspectSingleMenu):
            se._show_table_context_menu(row7_pos)
        assert "Gửi câu này sang Rà soát phụ đề" in single_labels

        # T04: Cross-page non-contiguous ID resolution (rows across pages) & T05 toolbar contract
        resolved = se.resolve_review_ids_for_indices([2, 105, 118])
        assert resolved == ["seg_00003", "seg_00106", "seg_00119"]
        se.select_segment(10)
        se.btn_send_to_review.click()
        assert win._active_nav_index == 10
        assert page.selected_scope_ids == ["seg_00011"]
        assert [page.table.item(0, 0).text()] == ["11"]
    finally:
        win.close()


def test_t06_reject_invalid_ids_empty_selection_or_missing_video_without_switching_tab(
    qtbot, tmp_path, monkeypatch
):
    warn_calls = []
    monkeypatch.setattr(Toast, "show_warning", lambda *a, **_kw: warn_calls.append(a))
    win, _segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=5, create_video=False)
    try:
        win.switch_page(1, animate=False)
        page = win.page_subtitle_review

        # No video loaded -> stays on Tab 1
        win._on_send_to_review_requested(["seg_00001"])
        assert win._active_nav_index == 1
        assert page.has_active_session() is False
        assert len(warn_calls) == 1

        # Add real video, test empty IDs & deleted/nonexistent IDs -> stays on Tab 1
        mp4 = tmp_path / "valid.mp4"
        mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(mp4)

        win._on_send_to_review_requested([])
        win._on_send_to_review_requested(["does_not_exist"])
        assert win._active_nav_index == 1
        assert page.has_active_session() is False
    finally:
        win.close()


def test_t07_t08_t09_t10_lifecycle_replace_epoch_gate_and_legacy_sidecar_no_auto_activate(
    qtbot, tmp_path, monkeypatch
):
    # Pre-seed legacy/noisy sidecar BEFORE MainWindow opens
    sidecar = ReviewStateStore.sidecar_path(str(tmp_path))
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump(
            {
                "version": 1,
                "mode": "selected_block",
                "selected_ids": ["seg_00001", "seg_00002"],
                "records": {
                    "seg_00001": {"segment_id": "seg_00001", "status": "approved", "reviewed_ranges": []},
                },
            },
            f,
        )

    win, _segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=8, create_video=True)
    try:
        page = win.page_subtitle_review
        # T10: Pre-seeded sidecar must NOT auto-activate Review when opening Tab 10 directly
        win.switch_page(10, animate=False)
        assert page.has_active_session() is False
        assert page.table.rowCount() == 0

        # Send group A
        win.switch_page(1, animate=False)
        win._on_send_to_review_requested(["seg_00001", "seg_00003"])
        assert page.has_active_session() is True
        assert page.selected_scope_ids == ["seg_00001", "seg_00003"]
        page.table.selectRow(1)
        page.btn_approve.click()
        assert page.review_state.get_record("seg_00003").status == ReviewStatus.APPROVED

        # T07: Switching tabs keeps lease/session until explicit End Review, which resets EMPTY while keeping QC record
        win.switch_page(1, animate=False)
        assert page.has_active_session() is True
        win._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
        assert page.has_active_session() is False
        win.switch_page(10, animate=False)
        assert page.has_active_session() is False
        assert page.table.rowCount() == 0
        reloaded = ReviewStateStore.load(str(tmp_path))
        assert reloaded.state.get_record("seg_00003").status == ReviewStatus.APPROVED

        # T08: Sending group B replaces old snapshot completely
        win._on_send_to_review_requested(["seg_00005", "seg_00006"])
        assert page.selected_scope_ids == ["seg_00005", "seg_00006"]
        assert [page.table.item(r, 0).text() for r in range(2)] == ["5", "6"]

        # T09: Stale epoch must NEVER re-activate after explicit deactivation
        stale_epoch = win._review_activation_epoch
        win._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
        assert page.activate_selection(
            ["seg_00001"], win.sub_editor.all_segments, 60_000, session_epoch=stale_epoch
        ) is False
        assert page.has_active_session() is False
    finally:
        win.close()


def test_t11_t12_empty_actions_blocked_and_active_edit_undo_add_work(qtbot, tmp_path, monkeypatch):
    win, segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=5, create_video=True)
    try:
        page = win.page_subtitle_review
        win.switch_page(10, animate=False)
        assert page.has_active_session() is False

        # T11: Clicking controls / shortcut when EMPTY causes ZERO mutation & zero dirty flag
        orig_texts = [s["text"] for s in win.sub_editor.all_segments]
        page.btn_approve.click()
        page.btn_apply_edit.click()
        page.btn_add_missing.click()
        win._on_review_edit_segment_requested("seg_00001", "SHOULD NOT APPLY", 0, 1000)
        win._on_review_add_missing_speech_requested(100, 500, "SHOULD NOT ADD")
        assert [s["text"] for s in win.sub_editor.all_segments] == orig_texts
        assert len(win.sub_editor.all_segments) == 5

        # T12: Activate selection -> edit -> undo -> add missing speech all work inside scope
        win._on_send_to_review_requested(["seg_00002", "seg_00004"])
        page.table.selectRow(0)
        page.edit_text.setPlainText("Sửa V1.2")
        page.btn_apply_edit.click()
        assert win.sub_editor.all_segments[1]["text"] == "Sửa V1.2"
        assert win.undo_manager.undo() is True
        assert win.sub_editor.all_segments[1]["text"] == "Phụ đề câu số 2"

        page.edit_start.setText("00:00:08,200")
        page.edit_end.setText("00:00:08,900")
        page.edit_text.setPlainText("Chèn V1.2")
        page.btn_add_missing.click()
        assert len(win.sub_editor.all_segments) == 6
        assert any(s["text"] == "Chèn V1.2" for s in win.sub_editor.all_segments)
    finally:
        win.close()


def test_t13_t14_t15_t16_padding_mode_b_switch_export_denominator_and_capture_workspace(
    qtbot, tmp_path, monkeypatch
):
    win, segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=30, create_video=True)
    try:
        page = win.page_subtitle_review
        win.switch_page(1, animate=False)
        monkeypatch.setattr(win.video_player.player, "position", lambda: 12345)

        # Send only 3 items near row 10 [9, 10, 11] with neighbor padding
        win._on_send_to_review_requested(["seg_00010", "seg_00011", "seg_00012"])
        # Simulate Review playhead moving elsewhere (99999ms)
        monkeypatch.setattr(win.video_player.player, "position", lambda: 99999)
        page.spin_padding_ms.setValue(4000)
        assert page.selected_scope_ids == ["seg_00010", "seg_00011", "seg_00012"]
        # T13: Neighbors (seg_00009, seg_00013) MUST NOT appear in Mode A table!
        assert page.table.rowCount() == 3
        assert [page.table.item(r, 0).text() for r in range(3)] == ["10", "11", "12"]
        # Playlist blocks never exceed adjacent unselected neighbor boundaries
        assert page.current_playlist is not None
        assert page.current_playlist.blocks[0].source_start_ms >= segs[8]["end_ms"]

        # T16: WorkspaceService.capture_workspace() preserves Workspace playhead (12345) while on Tab 10
        mock_proj = MagicMock(name="DemoProj")
        mock_proj.state = MagicMock()
        mock_proj.state.workspace = MagicMock()
        win.project_service.current_project = mock_proj
        ws_svc = WorkspaceService(win, win.project_service)
        ws_svc.capture_workspace()
        assert mock_proj.state.workspace.playback_position_ms == 12345

        # T14: Switch explicitly to Mode B (timeline_audit) shows all 20 paginated rows, return to Mode A restores 3
        idx_b = page.combo_mode.findData("timeline_audit")
        idx_a = page.combo_mode.findData("selected_block")
        page.combo_mode.setCurrentIndex(idx_b)
        assert page.table.rowCount() == 20
        page.combo_mode.setCurrentIndex(idx_a)
        assert page.table.rowCount() == 3
        assert [page.table.item(r, 0).text() for r in range(3)] == ["10", "11", "12"]

        # T15: Export Center keeps full denominator (30), never scoped group count (3)
        win.switch_page(5, animate=False)
        assert "/30" in win.page_export.lbl_qc_warning.text()
    finally:
        win.close()


def test_t17_t18_20_switches_single_player_and_over_20_sent_items_paginate_in_scope(
    qtbot, tmp_path, monkeypatch
):
    win, segs = _create_window(qtbot, tmp_path, monkeypatch, seg_count=60, create_video=True)
    try:
        vp = win.video_player
        main_player = vp.player
        sink = vp.video_item.videoSink()

        # T18: Send 25 items -> Mode A paginates inside scope (20 on page 0, 5 on page 1)
        sent_ids = [s["id"] for s in segs[10:35]]
        win._on_send_to_review_requested(sent_ids)
        page = win.page_subtitle_review
        assert page.table.rowCount() == 20
        assert [page.table.item(r, 0).text() for r in range(3)] == ["11", "12", "13"]
        page.next_page()
        assert page.table.rowCount() == 5
        assert [page.table.item(r, 0).text() for r in range(5)] == ["31", "32", "33", "34", "35"]

        # T17: 20 switches across Workspace / release+empty Review / send Review / Export preserve single player identity
        for i in range(20):
            mod = i % 4
            if mod == 0:
                win.switch_page(1, animate=False)
            elif mod == 1:
                win._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
                win.switch_page(10, animate=False)
                assert page.has_active_session() is False
            elif mod == 2:
                win._on_send_to_review_requested(["seg_00001"])
                assert page.has_active_session() is True
            else:
                win.switch_page(5, animate=False)
            assert win.video_player is vp
            assert win.video_player.player is main_player
            assert win.video_player.video_item.videoSink() is sink
    finally:
        win.close()
