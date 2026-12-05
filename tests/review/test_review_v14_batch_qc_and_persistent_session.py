"""Subtitle Final Review V1.4 Acceptance Tests: Batch QC (Q01-Q12), Persistent Session (S01-S16), Regression (R01-R04) & Export Visibility."""

from __future__ import annotations

import copy
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QMenu, QMessageBox
import pytest

from core.media.playback_coordinator import PlaybackMode
from core.project.project_state import WorkspaceState
from core.project.workspace_service import WorkspaceService
from core.review import (
    ISSUE_TAG_EXTRA_SUB,
    ISSUE_TAG_MISSING_SPEECH,
    ISSUE_TAG_STYLE_ERROR,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    PersistedReviewSession,
    ReviewSessionState,
    ReviewStateStore,
    ReviewStatus,
    plan_review_export,
)
from ui.Gui import MainWindow
from ui.player.video_player import VideoPlayerWidget
from ui.toast import Toast


def _make_segments(count: int, step_ms: int = 3000, dur_ms: int = 1800) -> list[dict]:
    segs = []
    for i in range(count):
        s = i * step_ms + 500
        e = s + dur_ms
        h1, rem1 = divmod(s, 3_600_000)
        m1, rem1 = divmod(rem1, 60_000)
        s1, ms1 = divmod(rem1, 1000)
        h2, rem2 = divmod(e, 3_600_000)
        m2, rem2 = divmod(rem2, 60_000)
        s2, ms2 = divmod(rem2, 1000)
        segs.append(
            {
                "id": f"seg_{i + 1:05d}",
                "stt": str(i + 1),
                "start": f"{h1:02d}:{m1:02d}:{s1:02d},{ms1:03d}",
                "end": f"{h2:02d}:{m2:02d}:{s2:02d},{ms2:03d}",
                "start_ms": s,
                "end_ms": e,
                "text": f"Phụ đề câu #{i + 1}",
                "original_text": f"Nguyên văn #{i + 1}",
                "style_preset": "normal",
            }
        )
    return segs


def _make_mock_project_service(
    proj_dir,
    *,
    project_id: str = "proj_v14",
    source_fp: str = "fp_v14",
    source_path: str = "",
    track_id: str = "default",
    is_video_missing: bool = False,
):
    proj = SimpleNamespace(
        project_id=project_id,
        name=f"Project {project_id}",
        source=SimpleNamespace(
            fingerprint=source_fp,
            path=source_path,
            video_path=source_path,
        ),
        state=SimpleNamespace(
            active_subtitle_source_id=track_id,
            is_video_missing=is_video_missing,
            subtitle_style={},
            style_presets={},
            segment_styles={},
            subtitle_source_segments={},
            subtitle_sources=[],
            active_artifact_id=None,
            subtitle_artifact_id=None,
            workspace=WorkspaceState(),
            dirty=False,
        ),
    )
    svc = MagicMock()
    svc.project_dir = str(proj_dir)
    svc.current_project = proj
    svc.save_project.return_value = True
    return svc


def _create_win(
    qtbot,
    tmp_path,
    monkeypatch,
    *,
    proj_subdir: str = "proj_a",
    project_id: str = "proj_a",
    source_fp: str = "fp_a",
    track_id: str = "default",
    seg_count: int = 10,
    step_ms: int = 3000,
    create_video: bool = True,
    duration_override: int | None = None,
    load_review_state: bool = True,
):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    monkeypatch.setattr(Toast, "show_warning", lambda *_a, **_kw: None)
    monkeypatch.setattr(Toast, "show_error", lambda *_a, **_kw: None)
    monkeypatch.setattr(Toast, "show_success", lambda *_a, **_kw: None)
    monkeypatch.setattr(Toast, "show_info", lambda *_a, **_kw: None)

    proj_dir = tmp_path / proj_subdir
    proj_dir.mkdir(parents=True, exist_ok=True)
    mp4 = proj_dir / f"{project_id}.mp4"
    if create_video:
        mp4.write_bytes(b"mp4")

    svc = _make_mock_project_service(
        proj_dir,
        project_id=project_id,
        source_fp=source_fp,
        source_path=str(mp4) if create_video else "",
        track_id=track_id,
        is_video_missing=not create_video,
    )
    win = MainWindow(project_service=svc, media_import_service=MagicMock())
    qtbot.addWidget(win)
    segs = _make_segments(seg_count, step_ms=step_ms)
    srt = proj_dir / "subs.srt"
    srt.write_text("", encoding="utf-8")
    win.sub_editor.load_canonical_segments(segs, str(srt))
    if create_video:
        win.video_player._original_video_path = str(mp4)
        win.video_player._playback_video_path = str(mp4)
    if duration_override is not None:
        monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: duration_override)
    else:
        monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: max(120_000, seg_count * step_ms + 5000))
    if load_review_state:
        win._load_or_reset_review_state_for_project(force_reload=True)
    return win, segs, proj_dir, mp4


# ----------------------------------------------------------------------
# Export Audio Button Visibility (Empty + Active States)
# ----------------------------------------------------------------------


def test_export_audio_button_visible_and_high_contrast(qtbot, tmp_path, monkeypatch):
    win, segs, _proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=6)
    try:
        win.resize(1366, 820)
        win.show()
        win.switch_page(10, animate=False)
        page = win.page_subtitle_review

        # Visible & legible even in empty state
        assert page.btn_export_review.isVisible() is True
        assert page.btn_export_review.text() == "Xuất Review (0 sub + 0 gap)"
        assert page.btn_export_review.isEnabled() is False
        assert not page.btn_export_review.icon().isNull()
        css = page.btn_export_review.styleSheet()
        assert "#CBD5E1" in css and "#0284C7" in css
        assert "Không có lỗi cần xuất" in page.btn_export_review.toolTip()

        # Activate 4 rows, select 2, and flag them -> Smart Export enabled with exact error count
        win._on_send_to_review_requested([s["id"] for s in segs[:4]])
        sm = page.table.selectionModel()
        for r in (0, 1):
            sm.select(page.table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        page.btn_flag_text.click()
        assert page.btn_export_review.isEnabled() is True
        assert page.btn_export_review.text() == "Xuất Review (2 sub + 0 gap)"
    finally:
        win.close()


# ----------------------------------------------------------------------
# P0 Batch QC (Q01 - Q12)
# ----------------------------------------------------------------------


def test_q01_to_q04_batch_qc_approve_tags_per_segment_hash_and_note_rules(
    qtbot, tmp_path, monkeypatch
):
    win, segs, _proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=10)
    try:
        win._on_send_to_review_requested([s["id"] for s in segs])
        page = win.page_subtitle_review
        page.review_state.get_record("seg_00004").note = "Ghi chú sẵn câu 4"
        page.review_state.get_record("seg_00003").note = "Ghi chú cũ câu 3"

        # Initially mark #10 as APPROVED -> progress 1/10
        page.table.selectRow(9)
        page.btn_approve.click()
        assert "1/10 (10%)" in page.lbl_approved_progress.text()

        # Q01: Select #3-#6 (rows 2..5). Focus #3 has old note, don't touch edit_note -> existing note #4 preserved!
        sm = page.table.selectionModel()
        page.table.clearSelection()
        for r in range(2, 6):
            sm.select(page.table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        assert page.batch_selected_ids == ["seg_00003", "seg_00004", "seg_00005", "seg_00006"]
        assert page.btn_approve.text() == "✓ Đạt (4)"
        page.btn_approve.click()

        for sid in ("seg_00003", "seg_00004", "seg_00005", "seg_00006", "seg_00010"):
            assert page.review_state.get_record(sid).status == ReviewStatus.APPROVED
        for sid in ("seg_00001", "seg_00002", "seg_00007", "seg_00008", "seg_00009"):
            assert page.review_state.get_record(sid).status == ReviewStatus.PENDING
        assert page.review_state.get_record("seg_00004").note == "Ghi chú sẵn câu 4"
        assert "5/10 (50%)" in page.lbl_approved_progress.text()
        assert page.batch_selected_ids == []
        assert "Đã trả về Workspace (5)" in page.btn_queue_approved.text()
        assert len(win.sub_editor.all_segments) == 10

        # Q04: Editing ONLY #4 -> ONLY #4 transitions to RECHECK using its own approved_hash & returns to pending queue!
        win.sub_editor.all_segments[3]["text"] = "Đã chỉnh sửa câu 4"
        win._on_review_live_segments_changed()
        assert page.review_state.get_record("seg_00004").status == ReviewStatus.RECHECK
        for sid in ("seg_00003", "seg_00005", "seg_00006"):
            assert page.review_state.get_record(sid).status == ReviewStatus.APPROVED

        # Q02: Non-contiguous pending rows 0 (#1) and 2 (#4 RECHECK) -> Wrong timing only updates those 2 IDs
        page.table.clearSelection()
        sm.select(page.table.model().index(0, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        sm.select(page.table.model().index(2, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        page.btn_flag_timing.click()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.NEEDS_FIX
        assert page.review_state.get_record("seg_00001").issue_tags == [ISSUE_TAG_WRONG_TIMING]
        assert page.review_state.get_record("seg_00004").issue_tags == [ISSUE_TAG_WRONG_TIMING]
        assert page.review_state.get_record("seg_00006").status == ReviewStatus.APPROVED

        # Q03: All remaining QC buttons & context menu submenu work without modifying text
        orig_text_1 = win.sub_editor.all_segments[0]["text"]
        orig_text_4 = win.sub_editor.all_segments[3]["text"]
        page.btn_flag_text.click()
        assert page.review_state.get_record("seg_00001").issue_tags == [ISSUE_TAG_WRONG_TEXT]
        assert page.review_state.get_record("seg_00004").issue_tags == [ISSUE_TAG_WRONG_TEXT]

        page.btn_flag_extra_sub.click()
        assert page.review_state.get_record("seg_00001").issue_tags == [ISSUE_TAG_EXTRA_SUB]

        page.act_qc_style_legacy.trigger()
        assert page.review_state.get_record("seg_00001").issue_tags == [ISSUE_TAG_STYLE_ERROR]

        page.btn_flag_missing.click()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.MISSING_SPEECH
        assert page.review_state.get_record("seg_00004").status == ReviewStatus.MISSING_SPEECH

        page.act_qc_recheck.trigger()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.RECHECK
        assert page.review_state.get_record("seg_00004").status == ReviewStatus.RECHECK

        # Right-click submenu -> Chưa duyệt
        _RealQMenu = QMenu
        captured_menus = []

        class _TriggerPendingMenu(_RealQMenu):
            def exec(self, *_a, **_kw):
                for act in self.actions():
                    if "Đánh dấu QC hàng loạt (2 câu)" in act.text() and act.menu() is not None:
                        captured_menus.extend(sub.text() for sub in act.menu().actions())
                        return next(sub for sub in act.menu().actions() if "Chưa duyệt" in sub.text())
                return None

        r2_pos = page.table.visualRect(page.table.model().index(2, 0)).center()
        with patch("ui.pages.subtitle_review_page.QMenu", _TriggerPendingMenu):
            page._show_table_context_menu(r2_pos)
        assert any("↺ Cần duyệt lại" in t for t in captured_menus)
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.PENDING
        assert page.review_state.get_record("seg_00004").status == ReviewStatus.PENDING
        assert win.sub_editor.all_segments[0]["text"] == orig_text_1
        assert win.sub_editor.all_segments[3]["text"] == orig_text_4
    finally:
        win.close()


def test_q05_to_q12_cross_page_filter_confirm_rollback_dup_gap_quick_edit_and_empty_disable(
    qtbot, tmp_path, monkeypatch
):
    win, segs, _proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=30)
    try:
        win._on_send_to_review_requested([s["id"] for s in segs])
        page = win.page_subtitle_review

        # Q05 + Q06: Cross-page selection (row 0 on page 0 + row 21 on page 1), filter hides approved items after confirm
        page._batch_selected_ids = ["seg_00001", "seg_00022"]
        page._sync_table_selection_to_batch()
        page._update_batch_selection_ui()
        assert page.btn_approve.text() == "✓ Đạt (2)"

        # Canceling confirmation leaves states unchanged
        prompts = []
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda _p, _t, msg, *_a: (prompts.append(str(msg)), QMessageBox.StandardButton.No)[1],
        )
        page.btn_approve.click()
        assert prompts and "1 câu ở trang khác" in prompts[0]
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.PENDING

        # Confirm Yes under UNREVIEWED filter -> updates both, keeps selection, warns hidden count
        page.set_filter("UNREVIEWED")
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda _p, _t, msg, *_a: QMessageBox.StandardButton.Yes,
        )
        page.btn_approve.click()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.APPROVED
        assert page.review_state.get_record("seg_00022").status == ReviewStatus.APPROVED
        # V1.5 Pending Queue: approved rows dequeue cleanly
        assert page.batch_selected_ids == []

        # Q07: Live deletion removes deleted ID safely without updating wrong STT
        page.set_filter("ALL")
        page._batch_selected_ids = ["seg_00002", "seg_00003"]
        win.sub_editor.all_segments = [s for s in segs if s["id"] != "seg_00002"]
        win._on_review_live_segments_changed()
        assert page.batch_selected_ids == ["seg_00003"]
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page.review_state.get_record("seg_00003").status == ReviewStatus.APPROVED
        assert "seg_00002" not in page.review_state.records

        # Q08: Mid-batch exception rolls back completely without partial commit or save emit
        page._batch_selected_ids = ["seg_00004", "seg_00005"]
        page._update_batch_selection_ui()
        orig_set_status = page.review_state.set_segment_status
        calls = []

        def _boom_on_second(sid, st, **kw):
            calls.append(sid)
            if len(calls) == 2:
                raise RuntimeError("Simulated mid-batch failure")
            return orig_set_status(sid, st, **kw)

        save_emits = []
        page.review_state_changed.connect(lambda: save_emits.append("emit"))
        monkeypatch.setattr(page.review_state, "set_segment_status", _boom_on_second)
        ok = page._apply_batch_qc_action(
            ReviewStatus.NEEDS_FIX, ISSUE_TAG_WRONG_TEXT, "Sai chữ", confirm_hidden=False
        )
        assert ok is False
        assert save_emits == []
        assert page.review_state.get_record("seg_00004").status == ReviewStatus.PENDING
        assert page.review_state.get_record("seg_00005").status == ReviewStatus.PENDING
        monkeypatch.setattr(page.review_state, "set_segment_status", orig_set_status)

        # Q09: Duplicate Missing Speech on same range does not create duplicate open issues
        page._batch_selected_ids = ["seg_00006"]
        page.edit_note.setText("Thiếu đoạn thoại B")
        page._apply_batch_qc_action(
            ReviewStatus.MISSING_SPEECH, ISSUE_TAG_MISSING_SPEECH, "Thiếu thoại", confirm_hidden=False
        )
        count_after_first = len(page.review_state.missing_speech_issues)
        page._apply_batch_qc_action(
            ReviewStatus.MISSING_SPEECH, ISSUE_TAG_MISSING_SPEECH, "Thiếu thoại", confirm_hidden=False
        )
        assert len(page.review_state.missing_speech_issues) == count_after_first

        # Q10 + Q12: Clear selection and invalid focus -> QC buttons disabled except Thiếu thoại, gap branch works
        page._batch_selected_ids = []
        page._active_segment_id = None
        page._update_batch_selection_ui()
        assert page.btn_approve.isEnabled() is False
        assert page.btn_flag_text.isEnabled() is False
        assert page.btn_flag_timing.isEnabled() is False
        assert page.btn_flag_extra_sub.isEnabled() is False
        assert page.btn_qc_more.isEnabled() is False
        assert page.btn_flag_missing.isEnabled() is True

        page.edit_start.setText("00:00:40,000")
        page.edit_end.setText("00:00:42,500")
        page.btn_flag_missing.click()
        assert any(
            i.source_start_ms == 40_000 and i.source_end_ms == 42_500
            for i in page.review_state.missing_speech_issues
        )

        # Q11: Quick Edit with 4 rows selected only mutates focused row
        page._batch_selected_ids = ["seg_00007", "seg_00008", "seg_00009", "seg_00010"]
        page._active_segment_id = "seg_00008"
        page._load_active_segment_into_quick_editor()
        page.edit_text.setPlainText("Sửa nhanh focus câu 8")
        page.btn_apply_edit.click()
        matched_edited = [s["id"] for s in win.sub_editor.all_segments if s["text"] == "Sửa nhanh focus câu 8"]
        assert matched_edited == ["seg_00008"]
    finally:
        win.close()


# ----------------------------------------------------------------------
# P0 Persistent Review Session (S01 - S16)
# ----------------------------------------------------------------------


def test_s01_s03_s04_s14_persistent_mode_a_reopen_paused_single_player_and_explicit_end(
    qtbot, tmp_path, monkeypatch
):
    # S03: Fresh project without persisted active session opens Review EMPTY
    win1, segs1, proj_dir, mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=25)
    try:
        win1.switch_page(10, animate=False)
        assert win1.page_subtitle_review.has_active_session() is False
        assert win1.playback_coordinator.is_review_owner() is False

        # Send 10 rows (seg_00003..seg_00012), approve #1, navigate, select batch, capture paused pos
        scope_10 = [s["id"] for s in segs1[2:12]]
        win1.switch_page(1, animate=False)
        monkeypatch.setattr(win1.video_player.player, "position", lambda: 5555)
        win1._on_send_to_review_requested(scope_10)
        page1 = win1.page_subtitle_review
        page1._batch_selected_ids = ["seg_00004", "seg_00006"]
        page1._active_segment_id = "seg_00006"
        page1._refresh_table_and_metrics()
        page1._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page1.batch_selected_ids == []
        # Select two pending rows to verify batch selection & focus cursor persist across restart
        page1._batch_selected_ids = ["seg_00005", "seg_00007"]
        page1._active_segment_id = "seg_00007"
        page1._sync_table_selection_to_batch()
        page1._update_batch_selection_ui()
        # Move controller position cleanly before close
        assert page1.current_playlist is not None
        mid_src = page1.current_playlist.blocks[0].source_start_ms + 700
        page1._on_controller_preview_position_changed(700, mid_src, 0)
        assert win1.confirm_close_preflight() is True
    finally:
        win1.close()

    # S01 + S14: Reopen same project in fresh MainWindow -> restores Mode A paused, holding lease, single player
    win2, _segs2, _pd2, _mp4_2 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=25)
    try:
        play_calls = []
        monkeypatch.setattr(win2.video_player.player, "play", lambda: play_calls.append("play"))
        page2 = win2.page_subtitle_review
        assert page2.has_active_session() is True
        assert page2._mode == "selected"
        assert page2.selected_scope_ids == [f"seg_{i:05d}" for i in range(3, 13)]
        assert page2.batch_selected_ids == ["seg_00005", "seg_00007"]
        assert page2._active_segment_id == "seg_00007"
        assert page2.review_state.get_record("seg_00004").status == ReviewStatus.APPROVED
        assert page2.review_state.get_record("seg_00006").status == ReviewStatus.APPROVED
        assert win2.playback_coordinator.is_review_owner() is True
        assert win2.workspace_review_lock_placeholder.isHidden() is False
        assert win2.playback_coordinator.workspace_ctx.position_ms == 5555

        # S14: Switching back and forth across tabs preserves single player + zero autoplay
        vp = win2.video_player
        main_player = vp.player
        sink = vp.video_item.videoSink()
        for _ in range(4):
            win2.switch_page(10, animate=False)
            assert win2.playback_coordinator.mode == PlaybackMode.REVIEW
            win2.switch_page(1, animate=False)
            assert win2.playback_coordinator.mode == PlaybackMode.NONE
            win2.switch_page(5, animate=False)
            assert len(win2.findChildren(VideoPlayerWidget)) == 1
            assert win2.video_player is vp
            assert win2.video_player.player is main_player
            assert win2.video_player.video_item.videoSink() is sink
        assert play_calls == []

        # S04: Explicit End Review clears persisted session -> reopen stays EMPTY with QC intact!
        win2._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
        assert page2.has_active_session() is False
        assert win2.playback_coordinator.is_review_owner() is False
    finally:
        win2.close()

    win3, _segs3, _pd3, _mp4_3 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=25)
    try:
        assert win3.page_subtitle_review.has_active_session() is False
        assert win3.playback_coordinator.is_review_owner() is False
        assert win3.page_subtitle_review.review_state.get_record("seg_00004").status == ReviewStatus.APPROVED
    finally:
        win3.close()


def test_s02_persistent_mode_b_late_turn_restore(qtbot, tmp_path, monkeypatch):
    # Enough duration for 45+ turns in Mode B (step ~25_000ms * 100 subs -> ~2,500,000ms)
    win1, segs1, _proj_dir, _mp4 = _create_win(
        qtbot, tmp_path, monkeypatch, seg_count=100, step_ms=25_000, duration_override=2_600_000
    )
    try:
        win1._on_start_review_mode_b_requested()
        page1 = win1.page_subtitle_review
        assert len(page1._turns) > 42
        target_turn = 41  # 42nd turn (1-based)
        page1._activate_turn(target_turn, seek_now=False)
        anchor_src = page1.current_playlist.core_start_ms + 1200
        win1.review_playlist_controller._current_source_ms = anchor_src
        page1.capture_session_snapshot()
        win1._flush_review_session_before_transition(reason="exit")
    finally:
        win1.close()

    win2, _segs2, _pd2, _mp4_2 = _create_win(
        qtbot, tmp_path, monkeypatch, seg_count=100, step_ms=25_000, duration_override=2_600_000
    )
    try:
        page2 = win2.page_subtitle_review
        assert page2.has_active_session() is True
        assert page2._mode == "timeline_audit"
        assert page2._turn_index == 41
        assert page2.current_playlist.core_start_ms <= anchor_src <= page2.current_playlist.core_end_ms
        assert win2.review_playlist_controller.current_source_ms == anchor_src
    finally:
        win2.close()


def test_s05_project_a_to_b_to_a_isolated_sessions(qtbot, tmp_path, monkeypatch):
    win, segs_a, proj_a_dir, mp4_a = _create_win(
        qtbot, tmp_path, monkeypatch, proj_subdir="proj_a", project_id="proj_a", source_fp="fp_a", seg_count=8
    )
    try:
        win._on_send_to_review_requested(["seg_00001", "seg_00002", "seg_00003"])
        assert win.page_subtitle_review.selected_scope_ids == ["seg_00001", "seg_00002", "seg_00003"]

        # Prepare empty Project B
        proj_b_dir = tmp_path / "proj_b"
        proj_b_dir.mkdir()
        mp4_b = proj_b_dir / "proj_b.mp4"
        mp4_b.write_bytes(b"mp4b")
        svc_b = _make_mock_project_service(
            proj_b_dir, project_id="proj_b", source_fp="fp_b", source_path=str(mp4_b)
        )

        # Switch A -> B
        win.project_service.project_dir = str(proj_b_dir)
        win.project_service.current_project = svc_b.current_project
        win.video_player._original_video_path = str(mp4_b)
        win._load_or_reset_review_state_for_project()
        assert win.page_subtitle_review.has_active_session() is False
        assert win.playback_coordinator.is_review_owner() is False

        # Start Mode A on Project B with different selection
        win._on_send_to_review_requested(["seg_00007", "seg_00008"])
        assert win.page_subtitle_review.selected_scope_ids == ["seg_00007", "seg_00008"]

        # Switch B -> A -> restores A's 3 sentences!
        svc_a = _make_mock_project_service(
            proj_a_dir, project_id="proj_a", source_fp="fp_a", source_path=str(mp4_a)
        )
        win.project_service.project_dir = str(proj_a_dir)
        win.project_service.current_project = svc_a.current_project
        win.video_player._original_video_path = str(mp4_a)
        win._load_or_reset_review_state_for_project()
        assert win.page_subtitle_review.has_active_session() is True
        assert win.page_subtitle_review.selected_scope_ids == ["seg_00001", "seg_00002", "seg_00003"]
    finally:
        win.close()


def test_s06_slow_media_load_waits_without_overwriting_disk_then_restores(qtbot, tmp_path, monkeypatch):
    # Save active session at 21,000ms first
    win1, segs1, proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=10, step_ms=5000)
    try:
        win1._on_send_to_review_requested(["seg_00004", "seg_00005", "seg_00006"])
        win1.review_playlist_controller._current_source_ms = 17_000
        win1._flush_review_session_before_transition(reason="exit")
    finally:
        win1.close()

    # Reopen with duration == 0 initially (slow media load)
    win2, _segs2, _pd2, _mp4_2 = _create_win(
        qtbot, tmp_path, monkeypatch, seg_count=10, step_ms=5000, duration_override=0
    )
    try:
        assert win2._pending_review_restore is not None
        assert win2.page_subtitle_review.has_active_session() is False
        # Disk sidecar MUST still retain saved 17_000ms cursor, NOT 0/0!
        disk_before = ReviewStateStore.load(
            str(proj_dir), expected_project_id="proj_a", expected_source_fingerprint="fp_a"
        )
        assert disk_before.state.review_session.review_position_ms == 17_000
        assert disk_before.state.review_session.status == "active"

        # Now media finishes loading -> durationChanged triggers restore cleanly!
        monkeypatch.setattr(win2, "_get_current_video_duration_ms", lambda: 100_000)
        win2._on_player_duration_changed(100_000)
        assert win2._pending_review_restore is None
        assert win2.page_subtitle_review.has_active_session() is True
        assert win2.page_subtitle_review.selected_scope_ids == ["seg_00004", "seg_00005", "seg_00006"]
        assert win2.review_playlist_controller.current_source_ms == 17_000
    finally:
        win2.close()


def test_s07_s08_s09_mismatch_deleted_scope_and_corrupt_sidecar_preserve_qc(
    qtbot, tmp_path, monkeypatch
):
    win, segs, proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=6)
    try:
        win._on_send_to_review_requested(["seg_00001", "seg_00002", "seg_00003"])
        win.page_subtitle_review._batch_selected_ids = ["seg_00001"]
        win.page_subtitle_review._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        win._flush_review_session_before_transition(reason="exit")
        win._deactivate_review_session(clear_playlist=True, reset_coordinator_review_ctx=True)
        sidecar_path = ReviewStateStore.sidecar_path(str(proj_dir))
        raw_saved = open(sidecar_path, "r", encoding="utf-8").read()

        # S07: Fingerprint / Track mismatch does NOT restore and does NOT overwrite file!
        win.project_service.current_project.source.fingerprint = "fp_OTHER"
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is False
        assert open(sidecar_path, "r", encoding="utf-8").read() == raw_saved

        win.project_service.current_project.source.fingerprint = "fp_a"
        win.project_service.current_project.state.active_subtitle_source_id = "track_2"
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is False
        assert open(sidecar_path, "r", encoding="utf-8").read() == raw_saved
        win.project_service.current_project.state.active_subtitle_source_id = "default"

        # S08: Reopen when seg_00001..00003 were ALL deleted -> does NOT fallback to whole project!
        win.sub_editor.all_segments = segs[3:]
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is False
        assert win.playback_coordinator.is_review_owner() is False
        assert "không còn tồn tại" in win.page_subtitle_review.lbl_review_notice.text()

        # Reopen when seg_00002 & seg_00003 were renumbered/kept -> resolves stable IDs accurately
        win.sub_editor.all_segments = [dict(segs[1], stt="99"), dict(segs[2], stt="100"), segs[3]]
        with open(sidecar_path, "w", encoding="utf-8") as f:
            f.write(raw_saved)
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is True
        assert win.page_subtitle_review.selected_scope_ids == ["seg_00002", "seg_00003"]

        # S09a: Corrupt review_session sub-block -> preserves QC records + creates backup + shows banner
        parsed = json.loads(raw_saved)
        parsed["review_session"] = {"status": "CORRUPTED_STATUS"}
        with open(sidecar_path, "w", encoding="utf-8") as f:
            json.dump(parsed, f)
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is False
        assert win.page_subtitle_review.review_state.get_record("seg_00001").status == ReviewStatus.APPROVED
        assert win.page_subtitle_review.corrupt_banner.isHidden() is False
        assert os.path.exists(f"{sidecar_path}.corrupt")

        # S09b: Legacy V1.3 file without review_session -> keeps QC and does NOT auto-activate
        parsed.pop("review_session", None)
        with open(sidecar_path, "w", encoding="utf-8") as f:
            json.dump(parsed, f)
        win._load_or_reset_review_state_for_project(force_reload=True)
        assert win.page_subtitle_review.has_active_session() is False
        assert win.page_subtitle_review.review_state.get_record("seg_00001").status == ReviewStatus.APPROVED
    finally:
        win.close()


def test_s10_s11_s12_s13_save_error_retry_ctrl_s_idempotent_and_save_as(
    qtbot, tmp_path, monkeypatch
):
    win, segs, proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=8)
    try:
        win._on_send_to_review_requested(["seg_00001", "seg_00002"])
        page = win.page_subtitle_review

        # S10: Sidecar write failure raises -> marks dirty, shows Retry banner, returns False (no false Saved!)
        orig_save = ReviewStateStore.save
        monkeypatch.setattr(ReviewStateStore, "save", MagicMock(side_effect=PermissionError("Readonly sidecar")))
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert win._review_sidecar_dirty is True
        assert page.btn_retry_save_sidecar.isHidden() is False

        # End Review on failed write + Cancel keeps active session intact!
        monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_kw: QMessageBox.StandardButton.Cancel)
        ended = win._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=False)
        assert ended is False
        assert page.has_active_session() is True

        # S11: Manual save reports False when sidecar flush fails, then succeeds once writable
        assert win._save_current_project(reason="manual", notify_user=False) is False
        monkeypatch.setattr(ReviewStateStore, "save", orig_save)
        page.btn_retry_save_sidecar.click()
        assert win._review_sidecar_dirty is False
        assert page.btn_retry_save_sidecar.isHidden() is True
        assert win._save_current_project(reason="autosave", notify_user=False) is True

        # S12: Repeated restore callback for same bound project is idempotent (never resets session/lease)
        prev_epoch = page._active_session_epoch
        win._load_or_reset_review_state_for_project()
        assert page.has_active_session() is True
        assert page._active_session_epoch == prev_epoch

        # S13: Save As copies QC records + active session with remapped project_id & new session_id
        dest_dir = tmp_path / "proj_copy"
        dest_dir.mkdir()
        saved_copy = ReviewStateStore.copy_for_save_as(
            str(proj_dir),
            str(dest_dir),
            new_project_id="proj_copy_id",
        )
        assert saved_copy and os.path.isfile(saved_copy)
        reloaded_copy = ReviewStateStore.load(
            str(dest_dir), expected_project_id="proj_copy_id", expected_source_fingerprint="fp_a"
        )
        assert reloaded_copy.loaded_from_disk is True
        assert reloaded_copy.state.has_persisted_active_session is True
        assert reloaded_copy.state.get_record("seg_00001").status == ReviewStatus.APPROVED
        assert reloaded_copy.state.review_session.session_id != page._session_id
    finally:
        win.close()


def test_s15_delayed_workspace_seek_blocked_and_s16_missing_media_relink_restore(
    qtbot, tmp_path, monkeypatch
):
    # Seed active session on disk before opening with missing media (S16)
    win1, segs1, proj_dir, mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=8, step_ms=4000)
    try:
        win1._on_send_to_review_requested(["seg_00003", "seg_00004"])
        win1.review_playlist_controller._current_source_ms = 9000
        win1._flush_review_session_before_transition(reason="exit")
    finally:
        win1.close()

    # S16: Open project with missing video -> keeps pending restore, does NOT hold Review lease, does NOT reset disk!
    win2, _segs2, _pd2, _mp4_2 = _create_win(
        qtbot, tmp_path, monkeypatch, seg_count=8, step_ms=4000, create_video=False
    )
    try:
        assert win2._pending_review_restore is not None
        assert win2.page_subtitle_review.has_active_session() is False
        assert win2.playback_coordinator.is_review_owner() is False
        assert "chờ video nguồn" in win2.page_subtitle_review.lbl_empty_state_msg.text()

        # S15: Delayed Workspace seek MUST be ignored while pending review restore is waiting
        seek_spy = []
        monkeypatch.setattr(win2.video_player, "set_position", lambda ms: seek_spy.append(ms))
        ws_svc = WorkspaceService(win2, win2.project_service)
        ws_svc._apply_video_position(4444, expected_project_id="proj_a")
        assert seek_spy == []

        # Simulate user relinking video back to valid source -> pending restore finishes cleanly!
        mp4.write_bytes(b"mp4")
        win2.project_service.current_project.state.is_video_missing = False
        win2.project_service.current_project.source.path = str(mp4)
        win2.video_player._original_video_path = str(mp4)
        win2.video_player._playback_video_path = str(mp4)
        win2._load_or_reset_review_state_for_project(force_reload=True)
        assert win2._pending_review_restore is None
        assert win2.page_subtitle_review.has_active_session() is True
        assert win2.playback_coordinator.is_review_owner() is True
        assert win2.review_playlist_controller.current_source_ms == 9000

        # S15 again while Review owns lease: delayed Workspace seek still blocked!
        ws_svc._apply_video_position(
            7777,
            expected_project_id="proj_a",
            expected_source_path=str(mp4),
            expected_epoch=win2.playback_coordinator.mode_epoch,
        )
        assert seek_spy == []
    finally:
        win2.close()


# ----------------------------------------------------------------------
# V1.3 Regression Guards (R01 - R04)
# ----------------------------------------------------------------------


def test_r01_to_r04_preserve_gap_export_export_center_mode_b_jump_and_undo(
    qtbot, tmp_path, monkeypatch
):
    segs = _make_segments(6, step_ms=5000, dur_ms=2000)
    # R01: Selecting #1, #2, #3, #5 preserves exact V1.3 true-neighbor gaps: 1->2, 2->3, 4->5 (no 3->5!)
    plan = plan_review_export(segs, ["seg_00001", "seg_00002", "seg_00003", "seg_00005"], duration_ms=40_000)
    assert [(g.prev_stt, g.next_stt) for g in plan.gap_items] == [(1, 2), (2, 3), (4, 5)]

    win, _segs_w, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, seg_count=30, step_ms=20_000, duration_override=700_000)
    try:
        # R02: Mode A scope of 3 sentences still shows /30 full denominator in Export Center
        win._on_send_to_review_requested(["seg_00001", "seg_00002", "seg_00003"])
        win.switch_page(5, animate=False)
        assert "/30" in win.page_export.lbl_qc_warning.text()

        # R03: Mode B double-click outside turn 0 auto-jumps to owning turn
        win._on_start_review_mode_b_requested()
        page = win.page_subtitle_review
        assert page._turn_index == 0
        page.table.cellDoubleClicked.emit(12, 0)
        assert page._turn_index > 0

        # R04: Quick Edit Undo / Redo intact
        target_id = page._active_segment_id
        orig_text = next(s["text"] for s in win.sub_editor.all_segments if s["id"] == target_id)
        page.edit_text.setPlainText("V1.4 Undo Check")
        page.btn_apply_edit.click()
        assert next(s["text"] for s in win.sub_editor.all_segments if s["id"] == target_id) == "V1.4 Undo Check"
        assert win.undo_manager.undo() is True
        assert next(s["text"] for s in win.sub_editor.all_segments if s["id"] == target_id) == orig_text
        assert win.undo_manager.redo() is True
        assert next(s["text"] for s in win.sub_editor.all_segments if s["id"] == target_id) == "V1.4 Undo Check"
    finally:
        win.close()


def test_mode_switch_resets_video_player_surface_readouts_and_position(
    qtbot, tmp_path, monkeypatch
):
    win, segs, _proj_dir, _mp4 = _create_win(
        qtbot, tmp_path, monkeypatch, seg_count=20, step_ms=10_000, duration_override=250_000
    )
    try:
        win.resize(1366, 820)
        win.show()
        page = win.page_subtitle_review
        seek_spy = []
        play_spy = []
        overlay_clears = []
        monkeypatch.setattr(win.video_player, "seek_for_review", lambda ms: seek_spy.append(int(ms)))
        monkeypatch.setattr(win.video_player, "play_for_review", lambda: play_spy.append("play"))
        monkeypatch.setattr(win.video_player.player, "play", lambda: play_spy.append("raw_play"))
        orig_clear = win.video_player.subtitle_overlay.clear_subtitle
        monkeypatch.setattr(
            win.video_player.subtitle_overlay,
            "clear_subtitle",
            lambda: (overlay_clears.append("clear"), orig_clear()),
        )

        # 1. Start Mode B directly and jump to non-zero position (135_420ms -> Seg 14 area)
        win._on_start_review_mode_b_requested()
        assert win.video_stack.parentWidget() is page.review_player_host
        assert win.video_stack.isHidden() is False
        assert page.empty_player_placeholder.isHidden() is True
        assert page.navigate_to_segment(segs[13]["id"], auto_play=False) is True
        win.review_playlist_controller._on_backend_position_changed(segs[13]["start_ms"])
        assert "00:02:10" in page.lbl_source_time.text()

        # 2. Switch Mode B -> Mode A with 0 selected scope IDs -> player surface & readouts MUST reset cleanly!
        overlay_clears.clear()
        seek_spy.clear()
        idx_a = page.combo_mode.findData("selected")
        idx_b = page.combo_mode.findData("timeline_audit")
        page.combo_mode.setCurrentIndex(idx_a)

        assert overlay_clears
        assert win.video_stack.isHidden() is True
        assert page.empty_player_placeholder.isHidden() is False
        assert page.lbl_source_time.text() == "Source: --"
        assert page.lbl_turn_info.text() == "Đợt 0 / 0"
        assert page.lbl_preview_time.text() == "Preview: 00:00 / 00:00"
        assert page.combo_gaps.count() == 1
        assert page.btn_play_pause.isEnabled() is False
        assert page.btn_replay_block.isEnabled() is False
        assert win.playback_coordinator.is_review_owner() is True
        assert win.playback_coordinator.review_ctx.position_ms == 0
        assert len(win.findChildren(VideoPlayerWidget)) == 1

        # Visiting Workspace Tab 1 and returning to Tab 10 while Mode A is still empty keeps video_stack hidden!
        win.switch_page(1, animate=False)
        win.switch_page(10, animate=False)
        assert win.video_stack.isHidden() is True
        assert page.empty_player_placeholder.isHidden() is False

        # 3. Switch back Mode A (empty) -> Mode B -> restores surface & seeks cleanly to Turn 1 Block 1 start (0ms), paused!
        seek_spy.clear()
        page.combo_mode.setCurrentIndex(idx_b)
        assert win.video_stack.isHidden() is False
        assert page.empty_player_placeholder.isHidden() is True
        assert page.btn_play_pause.isEnabled() is True
        assert seek_spy == [0]
        assert play_spy == []

        # 4. Non-empty Mode A (scope starting around segs[2] = 20_500ms) <-> Mode B resets review seek position cleanly
        win._on_send_to_review_requested([segs[2]["id"]])
        assert page.current_playlist is not None
        mode_a_start = page.current_playlist.blocks[0].source_start_ms
        assert mode_a_start >= segs[1]["end_ms"]

        seek_spy.clear()
        page.combo_mode.setCurrentIndex(idx_b)
        assert seek_spy == [0]
        assert win.playback_coordinator.review_ctx.position_ms == 0

        seek_spy.clear()
        page.combo_mode.setCurrentIndex(idx_a)
        assert seek_spy == [mode_a_start]
        assert win.playback_coordinator.review_ctx.position_ms == mode_a_start
        assert play_spy == []
    finally:
        win.close()
