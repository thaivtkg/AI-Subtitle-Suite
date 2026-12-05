"""Subtitle Final Review V1.3 Mode B Navigation, QC Multi-Selection & Exclusive Lease Tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QMessageBox
import pytest

from core.media.playback_coordinator import PlaybackMode
from core.project.workspace_service import WorkspaceService
from core.review import ReviewStatus
from core.review.playlist_controller import PlaylistState
from core.review.preview_range_planner import find_turn_index_by_core_time
from ui.Gui import MainWindow
from ui.player.video_player import VideoPlayerWidget


def _mock_project_service(tmp_path):
    svc = MagicMock()
    svc.project_dir = str(tmp_path)
    svc.current_project = None
    return svc


def _make_timed_segments(count: int, step_ms: int = 19_000, dur_ms: int = 2000) -> list[dict]:
    segs = []
    for i in range(count):
        s = i * step_ms + 1000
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
            }
        )
    return segs


def _create_win(qtbot, tmp_path, monkeypatch, *, segs: list[dict], duration_ms: int = 600_000):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    srt = tmp_path / "demo.srt"
    srt.write_text("", encoding="utf-8")
    mp4 = tmp_path / "video.mp4"
    mp4.write_bytes(b"mp4")
    win.sub_editor.load_canonical_segments(segs, str(srt))
    win.video_player._original_video_path = str(mp4)
    win.video_player._playback_video_path = str(mp4)
    monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: duration_ms)
    return win


def test_n01_to_n07_mode_b_navigation_core_turn_resolution_boundary_and_gap(
    qtbot, tmp_path, monkeypatch
):
    # Sentence 12 starts at 12*19000 - 19000 + 1000 = 210_000ms (00:03:30) or step_ms=20_500 -> #12 at 03:45.900!
    segs = _make_timed_segments(30, step_ms=20_500, dur_ms=2000)
    # Force #12 exact Start = 225_900 ms (00:03:45,900) as seen in V1.3 bug report
    segs[11]["start_ms"] = 225_900
    segs[11]["end_ms"] = 227_900
    segs[11]["start"] = "00:03:45,900"
    segs[11]["end"] = "00:03:47,900"

    win = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=700_000)
    try:
        page = win.page_subtitle_review
        seek_spy = []
        play_spy = []
        monkeypatch.setattr(win.video_player, "seek_for_review", lambda ms: seek_spy.append(int(ms)))
        monkeypatch.setattr(win.video_player, "play_for_review", lambda: play_spy.append("play"))
        monkeypatch.setattr(win.video_player.player, "play", lambda: play_spy.append("raw_play"))

        win._on_start_review_mode_b_requested()
        assert page.has_active_session() is True
        assert page._mode == "timeline_audit"
        assert len(page._turns) > 4
        assert page._turn_index == 0
        seek_spy.clear()

        # N01: Double-click row 11 (#12 at 00:03:45,900) while in Turn 0 -> auto-jumps to owning core turn, seeks ONCE, stays Mode B, paused!
        page.table.cellDoubleClicked.emit(11, 0)
        assert page._mode == "timeline_audit"
        assert page._turn_index > 0
        owning = page._turns[page._turn_index]
        assert owning.core_start_ms <= 225_900 < owning.core_end_ms
        assert seek_spy == [225_900]
        assert play_spy == []
        assert "Chế độ B" not in page.lbl_review_notice.text()

        # N02: Exact boundary timestamp resolves deterministically to the LATER core turn
        boundary_ms = page._turns[0].core_end_ms
        assert find_turn_index_by_core_time(page._turns, boundary_ms, duration_ms=700_000) == 1
        assert find_turn_index_by_core_time(page._turns, 700_000, duration_ms=700_000) == len(page._turns) - 1
        assert find_turn_index_by_core_time(page._turns, 999_999, duration_ms=700_000) is None

        # N03: Navigating within CURRENT turn does NOT reload playlist redundantly
        load_calls = []
        orig_load = win.review_playlist_controller.load_playlist
        monkeypatch.setattr(
            win.review_playlist_controller,
            "load_playlist",
            lambda pl, **kw: (load_calls.append(pl), orig_load(pl, **kw)),
        )
        same_turn_seg = segs[12] if find_turn_index_by_core_time(page._turns, segs[12]["start_ms"], duration_ms=700_000) == page._turn_index else segs[11]
        assert page.navigate_to_segment(same_turn_seg["id"], auto_play=False) is True
        assert load_calls == []

        # N04: Selecting Gap in Mode B keeps Mode B (NEVER flips combo back to Mode A!) & jumps to gap turn
        page.combo_gaps.addItem("Late Gap", (500_000, 505_000))
        page._on_gap_selected(page.combo_gaps.count() - 1)
        assert page._mode == "timeline_audit"
        assert page.combo_mode.currentData() == "timeline_audit"
        expected_gap_turn = find_turn_index_by_core_time(page._turns, 500_000, duration_ms=700_000)
        assert page._turn_index == expected_gap_turn

        # N05: Out-of-duration timestamp reports range error without proposing Mode B
        segs[0]["start_ms"] = 900_000
        segs[0]["start"] = "00:15:00,000"
        page._hydrate_source_segments(segs, 700_000)
        assert page.navigate_to_segment(segs[0]["id"], auto_play=False) is False
        assert "ngoài thời lượng" in page.lbl_review_notice.text()
        assert "chọn Chế độ B" not in page.lbl_review_notice.text()

        # N06: Seek timeout / stale async transition never auto-plays
        win.review_playlist_controller._on_seek_timeout()
        assert win.review_playlist_controller.state == PlaylistState.ERROR
        assert play_spy == []

        # N07: Mode A out-of-scope notice is specific to Mode A and does not pull extra segments
        win._on_send_to_review_requested([segs[1]["id"]])
        assert page._mode == "selected"
        assert page.navigate_to_segment(segs[25]["id"], auto_play=False) is False
        assert "Chế độ A" in page.lbl_review_notice.text()
        assert len(page.selected_scope_ids) == 1
    finally:
        win.close()


def test_s01_to_s07_qc_table_multi_select_cross_page_filter_right_click_and_focus_quick_edit(
    qtbot, qapp, tmp_path, monkeypatch
):
    segs = _make_timed_segments(30, step_ms=3000, dur_ms=1500)
    win = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=120_000)
    try:
        win.resize(1366, 820)
        win.show()
        win._on_send_to_review_requested([s["id"] for s in segs])
        qapp.processEvents()
        page = win.page_subtitle_review
        table = page.table

        # S01 & S02: Ctrl+click rows 0, 2 and Shift+click range 3..4 -> unique canonical IDs
        r0 = table.visualRect(table.model().index(0, 0)).center()
        r1 = table.visualRect(table.model().index(1, 0)).center()
        r2 = table.visualRect(table.model().index(2, 0)).center()
        r4 = table.visualRect(table.model().index(4, 0)).center()

        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, r0)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, r1)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, r2)
        assert page.batch_selected_ids == ["seg_00001", "seg_00002", "seg_00003"]
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, r4)
        assert page.batch_selected_ids == ["seg_00001", "seg_00002", "seg_00003", "seg_00005"]

        # S03: Switch to page 1 and filter without losing off-page selections; banner counts off-page!
        page.next_page()
        assert "4 câu (4 ngoài trang/bộ lọc)" in page.lbl_batch_selection.text()
        # Ctrl+click row 0 on page 2 (#21 = seg_00021) adds to selection!
        p2_r0 = table.visualRect(table.model().index(0, 0)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, p2_r0)
        assert page.batch_selected_ids == ["seg_00001", "seg_00002", "seg_00003", "seg_00005", "seg_00021"]
        assert "5 câu (4 ngoài trang/bộ lọc)" in page.lbl_batch_selection.text()

        # Filter to APPROVED (empty page) -> all 5 remain preserved off-view
        page.set_filter(ReviewStatus.APPROVED)
        assert "5 câu (5 ngoài trang/bộ lọc)" in page.lbl_batch_selection.text()
        page.set_filter("ALL")
        page.prev_page()

        # V1.4 Batch QC + Focus Quick Edit:
        # Multi-selection applies QC (with confirmation for off-page rows) to ALL 5 selected rows,
        # while Quick Edit (`Lưu sửa`) STILL modifies ONLY the focused row!
        assert page.table.currentRow() == 0 or page._active_segment_id is not None
        focused_before = page._active_segment_id
        confirm_msgs = []
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda _parent, _title, text, *_a: (confirm_msgs.append(str(text)), QMessageBox.StandardButton.Yes)[1],
        )
        assert page.btn_approve.text() == "✓ Đạt (5)"
        page.btn_approve.click()
        assert confirm_msgs and "1 câu ở trang khác" in confirm_msgs[0]
        approved_ids = sorted(sid for sid, rec in page.review_state.records.items() if rec.status == ReviewStatus.APPROVED)
        assert approved_ids == ["seg_00001", "seg_00002", "seg_00003", "seg_00005", "seg_00021"]
        # V1.5 Pending Queue: approved rows dequeue cleanly while all_segments & scope remain untouched
        assert page.batch_selected_ids == []
        assert len(win.sub_editor.all_segments) == 30
        assert "Đã trả về Workspace (5)" in page.btn_queue_approved.text()

        # Re-select 5 remaining pending rows (e.g. seg_00004, seg_00006, seg_00007, seg_00008, and seg_00026 on page 2)
        p1_rows = [table.visualRect(table.model().index(i, 0)).center() for i in range(4)]
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.NoModifier, p1_rows[0])
        for pt in p1_rows[1:]:
            QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, pt)
        page.next_page()
        p2_r0_next = table.visualRect(table.model().index(0, 0)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, p2_r0_next)
        page.prev_page()
        assert len(page.batch_selected_ids) == 5

        # Quick edit modifies ONLY focused row (page._active_segment_id), never overwriting the other 4 selected rows
        focused_before = page._active_segment_id
        page.edit_text.setPlainText("Chỉ sửa focus V1.4")
        page.btn_apply_edit.click()
        edited_texts = [s["id"] for s in win.sub_editor.all_segments if s["text"] == "Chỉ sửa focus V1.4"]
        assert edited_texts == [focused_before]

        # Flag batch as Sai chữ so Smart Export appears in context menu as Xuất Review (5 sub + 0 gap)
        page._apply_batch_qc_action(ReviewStatus.NEEDS_FIX, "wrong_text", "Sai chữ", confirm_hidden=False)

        # S06: Right-click inside selected row 2 preserves multi-selection; right-click unselected row 6 replaces it
        _RealQMenu = QMenu
        captured = []

        class _InspectMenu(_RealQMenu):
            def exec(self, *_a, **_kw):
                captured.extend(a.text() for a in self.actions() if a.text())
                return None

        r2_after = table.visualRect(table.model().index(2, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, r2_after)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, r2_after)
        with patch("ui.pages.subtitle_review_page.QMenu", _InspectMenu):
            page._show_table_context_menu(r2_after)
        assert page.batch_selected_ids == ["seg_00004", "seg_00006", "seg_00007", "seg_00008", "seg_00026"]
        assert any("Xuất Review (5 sub + 0 gap)" in t for t in captured)

        r6 = table.visualRect(table.model().index(6, 0)).center()
        QTest.mousePress(table.viewport(), Qt.RightButton, Qt.NoModifier, r6)
        QTest.mouseRelease(table.viewport(), Qt.RightButton, Qt.NoModifier, r6)
        assert page.batch_selected_ids == ["seg_00011"]

        # Re-select two rows including seg_00007 (at row 2 of pending), then S05 delete seg_00007 live -> removed cleanly + notice
        table.scrollTo(table.model().index(2, 0))
        r2_live = table.visualRect(table.model().index(2, 0)).center()
        QTest.mouseClick(table.viewport(), Qt.LeftButton, Qt.ControlModifier, r2_live)
        assert set(page.batch_selected_ids) == {"seg_00007", "seg_00011"}
        remaining = [s for s in segs if s["id"] != "seg_00007"]
        win.sub_editor.all_segments = remaining
        win._on_review_live_segments_changed()
        assert page.batch_selected_ids == ["seg_00011"]
        assert "Đã loại 1 câu" in page.lbl_review_notice.text()
    finally:
        win.close()


def test_p01_to_p09_and_r01_r02_exclusive_lease_handoff_workspace_lock_and_release(
    qtbot, tmp_path, monkeypatch
):
    segs = _make_timed_segments(10, step_ms=5000, dur_ms=2000)
    win = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=100_000)
    try:
        mock_proj = MagicMock()
        mock_proj.project_id = "proj_1"
        mock_proj.source = None
        mock_proj.state = MagicMock()
        mock_proj.state.active_subtitle_source_id = "default"
        mock_proj.state.is_video_missing = False
        mock_proj.state.workspace = MagicMock()
        win.project_service.current_project = mock_proj

        coord = win.playback_coordinator
        vp = win.video_player
        main_player = vp.player
        sink = vp.video_item.videoSink()
        page = win.page_subtitle_review

        # P01: Direct open Review from sidebar / Export Center keeps Workspace owner and Review empty
        win.switch_page(10, animate=False)
        assert page.has_active_session() is False
        assert coord.is_review_owner() is False
        assert coord.mode == PlaybackMode.NONE

        # Set Workspace playhead before sending
        win.switch_page(1, animate=False)
        assert coord.mode == PlaybackMode.WORKSPACE
        monkeypatch.setattr(vp.player, "position", lambda: 23456)
        play_calls = []
        monkeypatch.setattr(vp.player, "play", lambda: play_calls.append("play"))
        vp.audio_output.setMuted(True)

        # P02: Send group from Workspace acquires exclusive REVIEW lease & shows Workspace placeholder
        win._on_send_to_review_requested(["seg_00001", "seg_00002", "seg_00003", "seg_00005"])
        assert coord.is_review_owner() is True
        assert coord.mode == PlaybackMode.REVIEW
        assert win.video_stack.parentWidget() is page.review_player_host
        assert win.workspace_review_lock_placeholder.isHidden() is False
        assert play_calls == []

        # P03 & P04: Returning to Workspace keeps REVIEW lease, preserves turn/selection, locks ALL Workspace transport!
        monkeypatch.setattr(vp.player, "position", lambda: 88888)
        win.switch_page(1, animate=False)
        assert win._active_nav_index == 1
        assert coord.is_review_owner() is True
        assert coord.mode == PlaybackMode.NONE
        assert win.video_stack.parentWidget() is page.review_player_host
        assert win.workspace_review_lock_placeholder.isHidden() is False
        assert page.has_active_session() is True
        assert page.selected_scope_ids == ["seg_00001", "seg_00002", "seg_00003", "seg_00005"]

        # P04: Space, toggle_playback, timeline seek, PiP, Jog in Workspace are ALL blocked while Review holds lease
        seek_ws_spy = []
        monkeypatch.setattr(vp, "set_position", lambda ms: seek_ws_spy.append(ms))
        win._toggle_playback_shortcut()
        vp.toggle_playback()
        win.toggle_pip_video()
        win.timeline_widget.seek_requested.emit(12345)
        assert play_calls == []
        assert seek_ws_spy == []
        assert not win.pip_window.isVisible()

        # P08: capture_workspace saves Workspace position 23456 (NOT Review's 88888!)
        WorkspaceService(win, win.project_service).capture_workspace()
        assert mock_proj.state.workspace.playback_position_ms == 23456

        # Returning to Review restores REVIEW transport paused, keeping state
        win.btn_ws_return_review.click()
        assert win._active_nav_index == 10
        assert coord.mode == PlaybackMode.REVIEW
        assert play_calls == []

        # P05 & P09: Explicit reclaim / end review releases player back to Workspace cleanly over 20 handoffs
        win.switch_page(1, animate=False)
        win.btn_ws_reclaim_player.click()
        assert win._active_nav_index == 1
        assert coord.is_review_owner() is False
        assert coord.mode == PlaybackMode.WORKSPACE
        assert win.video_stack.parentWidget() is win.workspace_player_host
        assert win.workspace_review_lock_placeholder.isHidden() is True
        assert page.has_active_session() is False
        assert play_calls == []

        for step in range(20):
            if step % 2 == 0:
                win._on_send_to_review_requested(["seg_00001"])
            else:
                win._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
            assert len(win.findChildren(VideoPlayerWidget)) == 1
            assert win.video_player is vp
            assert win.video_player.player is main_player
            assert win.video_player.video_item.videoSink() is sink

        # P07: Project switch to a distinct project B resets Review session & lease cleanly
        win._on_send_to_review_requested(["seg_00001"])
        assert coord.is_review_owner() is True
        proj_b_dir = tmp_path / "proj_b"
        proj_b_dir.mkdir()
        win.project_service.project_dir = str(proj_b_dir)
        mock_proj.project_id = "proj_2"
        win._load_or_reset_review_state_for_project()
        assert coord.is_review_owner() is False
        assert page.has_active_session() is False

        # R01: Export Center keeps full 10-sub denominator
        win.switch_page(5, animate=False)
        assert "/10" in win.page_export.lbl_qc_warning.text()
    finally:
        win.close()
