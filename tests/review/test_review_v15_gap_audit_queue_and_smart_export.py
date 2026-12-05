"""Subtitle Final Review V1.5 Acceptance Tests (T01 - T46):
- Pending Queue & `Thừa sub / Không có thoại` (T01-T06)
- Mode C True-Neighbor Gap Audit & Overlap Subtraction (T07-T14)
- Mark & Lock State Machine & Backend Source-Time Grounding (T15-T26)
- Smart Export (Real FFmpeg `.mkv`) & Clean <=3+1 Output Contract (T27-T36, T46)
- Persistence, Draft Safety, Stale Invalidation & Legacy Migration (T37-T43)
"""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock
import wave

from PySide6.QtCore import QEvent, QItemSelectionModel, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QMessageBox
import pytest

from core.project.project_state import WorkspaceState
from core.review import (
    ISSUE_TAG_EXTRA_SUB,
    ISSUE_TAG_MISSING_SPEECH,
    ISSUE_TAG_STYLE_ERROR,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    GapMarker,
    GapScopeItem,
    PersistedReviewSession,
    ReviewSessionState,
    ReviewStateStore,
    ReviewStatus,
    build_gap_audit_scope,
    compute_segment_audio_hash,
    compute_segment_content_hash,
    compute_segment_visual_hash,
    execute_smart_review_export,
    list_planned_smart_review_output_paths,
    plan_smart_review_export,
)
from core.review.playlist_controller import PlaylistState
from core.runtime.runtime_paths import RuntimePaths
from ui.Gui import MainWindow
from ui.dialogs.review_export_dialog import ReviewExportDialog
from ui.toast import Toast


def _make_segments(count: int, step_ms: int = 10_000, dur_ms: int = 2000) -> list[dict]:
    segs = []
    for i in range(count):
        s = i * step_ms + 1000
        e = s + dur_ms
        segs.append(
            {
                "id": f"seg_{i + 1:05d}",
                "stt": i + 1,
                "start_ms": s,
                "end_ms": e,
                "text": f"Câu phụ đề số {i + 1}",
                "style_preset": "normal",
            }
        )
    return segs


def _make_mock_project_service(
    proj_dir,
    *,
    project_id: str = "proj_v15",
    source_fp: str = "fp_v15",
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


def _create_win(qtbot, tmp_path, monkeypatch, *, segs=None, duration_ms=120_000):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    monkeypatch.setattr(Toast, "show_info", staticmethod(lambda *_a, **_kw: None))
    monkeypatch.setattr(Toast, "show_warning", staticmethod(lambda *_a, **_kw: None))
    monkeypatch.setattr(Toast, "show_success", staticmethod(lambda *_a, **_kw: None))
    monkeypatch.setattr(Toast, "show_error", staticmethod(lambda *_a, **_kw: None))

    proj_dir = tmp_path / "proj_v15"
    proj_dir.mkdir(parents=True, exist_ok=True)
    mp4 = proj_dir / "sample.mp4"
    if not mp4.exists():
        mp4.write_bytes(b"fake_mp4")

    svc = _make_mock_project_service(
        proj_dir,
        project_id="proj_v15",
        source_fp="fp_v15",
        source_path=str(mp4),
    )
    win = MainWindow(project_service=svc, media_import_service=MagicMock())
    qtbot.addWidget(win)
    loaded_segs = list(segs if segs is not None else _make_segments(6))
    srt = proj_dir / "subs.srt"
    srt.write_text("", encoding="utf-8")
    win.sub_editor.load_canonical_segments(loaded_segs, str(srt))
    win.video_player._original_video_path = str(mp4)
    win.video_player._playback_video_path = str(mp4)
    monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: int(duration_ms))
    win._load_or_reset_review_state_for_project(force_reload=True)
    return win, proj_dir, mp4


def _make_real_test_mkv(path: str, duration_sec: int = 38) -> str:
    """Create a real multi-tone MKV via FFmpeg (never raw sine WAV due to FFmpeg 9 probe behavior)."""
    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
        "-c:a",
        "libvorbis",
        path,
    ]
    subprocess.run(cmd, check=True, timeout=30)
    return path


def _wav_duration_sec(wav_path: str) -> float:
    with wave.open(wav_path, "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


# ----------------------------------------------------------------------
# T01 - T06: Pending Queue + Thừa sub / Không có thoại + Legacy style_error
# ----------------------------------------------------------------------


def test_t01_to_t06_pending_queue_dequeue_requeue_extra_sub_and_legacy_style(
    qtbot, tmp_path, monkeypatch
):
    segs = _make_segments(5)
    win, proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs)
    try:
        # Seed legacy sidecar record with ISSUE_TAG_STYLE_ERROR to verify preservation (T06)
        sidecar_path = ReviewStateStore.sidecar_path(str(proj_dir))
        legacy_state = ReviewSessionState(
            project_id="proj_v15",
            source_fingerprint="fp_v15",
            source_path=str(proj_dir / "sample.mp4"),
            active_subtitle_source_id="default",
        )
        legacy_state.set_segment_status("seg_00005", ReviewStatus.NEEDS_FIX, issue_tags=[ISSUE_TAG_STYLE_ERROR])
        ReviewStateStore.save(str(proj_dir), legacy_state)
        win._load_or_reset_review_state_for_project(force_reload=True)

        win._on_send_to_review_requested([s["id"] for s in segs])
        page = win.page_subtitle_review

        # Initial pending queue shows all 5; legacy style_error preserved without migration
        assert "Đang rà soát (5)" in page.btn_queue_pending.text()
        assert "Đã trả về Workspace (0)" in page.btn_queue_approved.text()
        assert page.review_state.get_record("seg_00005").issue_tags == [ISSUE_TAG_STYLE_ERROR]

        # T05: Replace primary Lỗi style with Thừa sub / Không có thoại (does NOT delete sub)
        assert not hasattr(page, "btn_flag_style")
        page._batch_selected_ids = ["seg_00003"]
        page.btn_flag_extra_sub.click()
        rec3 = page.review_state.get_record("seg_00003")
        assert rec3.status == ReviewStatus.NEEDS_FIX
        assert rec3.issue_tags == [ISSUE_TAG_EXTRA_SUB]
        assert len(win.sub_editor.all_segments) == 5

        # T06: Legacy Lỗi style (cũ) filter & QC khác action both work without touching extra_sub
        page.set_filter(ISSUE_TAG_STYLE_ERROR)
        assert page._filtered_ids == ["seg_00005"]
        page.set_filter(ISSUE_TAG_EXTRA_SUB)
        assert page._filtered_ids == ["seg_00003"]
        page.set_filter("ALL")

        # T01 + T02: Approving #1 & #2 dequeues them from Đang rà soát without deleting from all_segments
        page._batch_selected_ids = ["seg_00001", "seg_00002"]
        page._sync_table_selection_to_batch()
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page.batch_selected_ids == []
        assert "Đang rà soát (3)" in page.btn_queue_pending.text()
        assert "Đã trả về Workspace (2)" in page.btn_queue_approved.text()
        assert page.table.rowCount() == 3
        assert len(win.sub_editor.all_segments) == 5
        assert page.selected_scope_ids == [s["id"] for s in segs]

        # T04: External edit on approved seg_00001 -> RECHECK and re-enters active queue!
        win.sub_editor.all_segments[0]["text"] = "Đã sửa ngoài Workspace"
        win._on_review_live_segments_changed()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.RECHECK
        assert "Đang rà soát (4)" in page.btn_queue_pending.text()
        assert "Đã trả về Workspace (1)" in page.btn_queue_approved.text()

        # T03: View Đã trả về Workspace (1) and click Đưa lại rà soát -> moves seg_00002 back to pending
        page.btn_queue_approved.click()
        assert page._filtered_ids == ["seg_00002"]
        page._batch_selected_ids = ["seg_00002"]
        page.btn_requeue_approved.click()
        assert page.review_state.get_record("seg_00002").status == ReviewStatus.RECHECK
        assert "Đang rà soát (5)" in page.btn_queue_pending.text()
        assert "Đã trả về Workspace (0)" in page.btn_queue_approved.text()

        # V1.5.5: Approving the last pending item with no blocking gaps/markers immediately
        # ends the review session, returns shared player to Video Workspace, and notifies completion.
        from PySide6.QtWidgets import QMessageBox
        from core.media.playback_coordinator import PlaybackMode
        info_calls = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            staticmethod(lambda _parent, title, text: info_calls.append((title, text)) or QMessageBox.Ok),
        )
        page._batch_selected_ids = [s["id"] for s in segs]
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page.has_active_session() is False
        assert win.stack.currentIndex() == 1
        assert win.playback_coordinator.is_review_owner() is False
        assert win.playback_coordinator.mode == PlaybackMode.WORKSPACE
        assert win.workspace_review_lock_placeholder.isHidden() is True
        assert win.playback_coordinator.workspace_host.isAncestorOf(win.video_player)
        assert len(info_calls) == 1 and info_calls[0][0] == "Hoàn tất rà soát"
    finally:
        win.close()


# ----------------------------------------------------------------------
# T07 - T14: True-Neighbor Gap Audit + Subtraction + Cursors + Guard
# ----------------------------------------------------------------------


def test_t07_to_t14_gap_audit_true_neighbor_subtraction_snapshot_and_cursors(
    qtbot, tmp_path, monkeypatch
):
    # Track: #1 [1000,2000], #2 [5000,6000], #3 [9000,10000], #4 [11000,12000], #5 [16000,17000]
    segs = [
        {"id": "s1", "stt": 1, "start_ms": 1000, "end_ms": 2000, "text": "1"},
        {"id": "s2", "stt": 2, "start_ms": 5000, "end_ms": 6000, "text": "2"},
        {"id": "s3", "stt": 3, "start_ms": 9000, "end_ms": 10000, "text": "3"},
        {"id": "s4", "stt": 4, "start_ms": 11000, "end_ms": 12000, "text": "4"},
        {"id": "s5", "stt": 5, "start_ms": 16000, "end_ms": 17000, "text": "5"},
    ]

    # T07 & T08: Discontinuous selection #1,#2,#3,#5 -> 1->2, 2->3, 4->5 (NEVER 3->5!)
    gaps = build_gap_audit_scope(segs, ["s1", "s2", "s3", "s5"], duration_ms=25_000)
    assert [(g.left_stt, g.right_stt, g.start_ms, g.end_ms) for g in gaps] == [
        (1, 2, 2000, 5000),
        (2, 3, 6000, 9000),
        (4, 5, 12000, 16000),
    ]

    # T09: Single #5 -> #4->#5; single #1 -> 0->start1; zero gap dropped
    assert [(g.left_stt, g.right_stt, g.start_ms, g.end_ms) for g in build_gap_audit_scope(segs, ["s5"], duration_ms=25_000)] == [
        (4, 5, 12000, 16000)
    ]
    assert [(g.left_stt, g.right_stt, g.start_ms, g.end_ms) for g in build_gap_audit_scope(segs, ["s1"], duration_ms=25_000)] == [
        (0, 1, 0, 1000)
    ]
    touching = [
        {"id": "a", "stt": 1, "start_ms": 0, "end_ms": 2000, "text": "a"},
        {"id": "b", "stt": 2, "start_ms": 2000, "end_ms": 4000, "text": "b"},
    ]
    assert build_gap_audit_scope(touching, ["a", "b"], duration_ms=10_000) == []

    # T11: Abnormal overlapping sub inside gap is subtracted via union of ALL subtitles
    segs_overlap = [
        {"id": "s_ov", "stt": 1, "start_ms": 0, "end_ms": 4500, "text": "overlap"},
        {"id": "s1", "stt": 2, "start_ms": 1000, "end_ms": 2000, "text": "2"},
        {"id": "s2", "stt": 3, "start_ms": 7000, "end_ms": 8000, "text": "3"},
    ]
    ov_gaps = build_gap_audit_scope(segs_overlap, ["s1", "s2"], duration_ms=10_000)
    assert [(g.start_ms, g.end_ms) for g in ov_gaps] == [(4500, 7000)]

    # T12 + T13 + T14 UI round-trip
    win, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=25_000)
    try:
        # T14: Mode B with 0 selection refuses silent project-wide scan
        win._on_start_review_mode_b_requested()
        page = win.page_subtitle_review
        assert page.enter_mode_c() is False
        assert "không tự quét toàn dự án" in page.lbl_review_notice.text()

        # Activate Mode A with #1,#2,#3,#5 -> 0 selection refuses Mode C (never dumps all gaps!)
        win._on_send_to_review_requested(["s1", "s2", "s3", "s5"])
        assert page.enter_mode_c() is False
        assert "Hãy chọn câu phụ đề" in page.lbl_review_notice.text()

        # Selecting a single sub #2 scopes Mode C strictly to #2's gap (#1->#2), NOT all gaps!
        page._batch_selected_ids = ["s2"]
        page._active_segment_id = "s2"
        page._sync_table_selection_to_batch()
        assert page.enter_mode_c() is True
        assert [(g.left_stt, g.right_stt) for g in page.review_state.review_session.gap_scope] == [(1, 2)]

        # Selecting #1,#2,#3,#5 explicitly builds full G01,G02,G03 snapshot
        page.return_to_mode_a()
        page._batch_selected_ids = ["s1", "s2", "s3", "s5"]
        page._active_segment_id = "s2"
        page._sync_table_selection_to_batch()
        assert page.enter_mode_c() is True
        assert [g.gap_id for g in page.review_state.review_session.gap_scope] == ["G01", "G02", "G03"]
        page._select_gap("G02", seek_now=False)

        # Return to Mode A -> restores A's cursor, approve #2 (clears selection) -> return A->C keeps G01,G02,G03 snapshot!
        page.return_to_mode_a()
        assert page._mode == "selected"
        assert page._active_segment_id == "s2"
        page._batch_selected_ids = ["s2"]
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page._batch_selected_ids == []
        assert page.enter_mode_c() is True
        assert [g.gap_id for g in page.review_state.review_session.gap_scope] == ["G01", "G02", "G03"]
        assert page._active_gap_id == "G02"

        # Return to Mode A and explicitly select subset [#3, #5] -> rebuilds Mode C strictly for [#3, #5]!
        page.return_to_mode_a()
        page._batch_selected_ids = ["s3", "s5"]
        page._sync_table_selection_to_batch()
        assert page.enter_mode_c() is True
        assert [(g.left_stt, g.right_stt) for g in page.review_state.review_session.gap_scope] == [
            (2, 3),
            (4, 5),
        ]
    finally:
        win.close()


# ----------------------------------------------------------------------
# T15 - T26: Mark & Lock State Machine + Guards + Range Preview
# ----------------------------------------------------------------------


def test_t15_to_t26_mark_and_lock_state_machine_guards_and_range_preview(
    qtbot, tmp_path, monkeypatch
):
    segs = [
        {"id": "s1", "stt": 1, "start_ms": 0, "end_ms": 1000, "text": "1"},
        {"id": "s2", "stt": 2, "start_ms": 31_000, "end_ms": 33_000, "text": "2"},
        {"id": "s3", "stt": 3, "start_ms": 40_000, "end_ms": 42_000, "text": "3"},
    ]
    win, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=45_000)
    try:
        win._on_send_to_review_requested(["s1", "s2", "s3"])
        page = win.page_subtitle_review
        ctrl = win.review_playlist_controller
        page._batch_selected_ids = ["s1", "s2", "s3"]
        assert page.enter_mode_c() is True
        assert page._active_gap_id == "G01"  # [1000, 31000) = 30s

        # T26: Seek jumps NEVER increment gap_heard_ranges
        ctrl._current_source_ms = 5000
        ctrl._current_preview_ms = 4000
        assert page.review_state.get_gap_heard_ratio("G01") == 0.0

        # T20: Reject mark while controller is SEEKING
        ctrl._pending_seek = True
        ctrl._set_state(PlaylistState.SEEKING)
        assert page.trigger_mark_key() is False
        ctrl._pending_seek = False
        ctrl._set_state(PlaylistState.PAUSED)

        # T19: Ignore auto-repeat and text-input focus guard
        page.edit_marker_note.setFocus()
        ev_repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_M, Qt.KeyboardModifier.NoModifier, "m", True)
        assert page.eventFilter(page.marker_table, ev_repeat) is False
        assert page._mark_state == "IDLE"

        # T15: IDLE while PAUSED at 5000 -> starts MARKING & plays WITHOUT jumping back to gap start 1000ms
        page.gap_table.setFocus()
        seek_spy = []
        monkeypatch.setattr(win.video_player, "seek_for_review", lambda ms: seek_spy.append(int(ms)))
        assert page.trigger_mark_key() is True
        assert page._mark_state == "MARKING"
        assert page._marking_start_ms == 5000
        # Complete async seek confirmation to PLAYING cleanly
        ctrl._on_backend_position_changed(5000)
        assert ctrl.state == PlaylistState.PLAYING
        assert seek_spy == [5000]

        # Contiguous playback advances and records gap_heard_ranges (T26 positive)
        ctrl._on_backend_position_changed(6200)
        ctrl._on_backend_position_changed(8200)
        assert page.review_state.get_gap_heard_ratio("G01") > 0.0

        # T16: Second M during PLAYING captures end_ms=8200 BEFORE pausing -> creates M01 LOCKED (not exportable T17)
        assert page.trigger_mark_key() is True
        assert page._mark_state == "IDLE"
        assert ctrl.state == PlaylistState.PAUSED
        m01 = page.review_state.get_gap_marker("M01")
        assert m01 is not None and (m01.start_ms, m01.end_ms) == (5000, 8200)
        assert m01.status == "LOCKED" and m01.is_exportable is False

        # T23: Multiple non-overlapping markers allowed; overlap rejected!
        ctrl._current_source_ms = 7000
        ctrl._set_state(PlaylistState.PAUSED)
        page.trigger_mark_key()
        ctrl._on_backend_position_changed(7000)
        ctrl._on_backend_position_changed(7900)
        assert page.trigger_mark_key() is False  # Overlaps 5000..8200!

        ctrl._current_source_ms = 12_000
        ctrl._set_state(PlaylistState.PAUSED)
        page.trigger_mark_key()
        ctrl._on_backend_position_changed(12_000)
        ctrl._on_backend_position_changed(13_500)
        assert page.trigger_mark_key() is True
        assert page.review_state.get_gap_marker("M02") is not None

        # T22: Canceling draft on Esc & gap switch never creates marker
        ctrl._current_source_ms = 15_000
        ctrl.pause()
        page.trigger_mark_key()
        assert page._mark_state == "MARKING"
        assert page.cancel_active_marking("Esc") is True
        ctrl.pause()
        assert page._mark_state == "IDLE"
        assert len(page.review_state.get_gap_markers("G01")) == 2

        # T21: Reaching block end during MARKING auto-latches without bleeding into G02
        ctrl._current_source_ms = 28_000
        ctrl.pause()
        page.trigger_mark_key()
        ctrl._on_backend_position_changed(28_000)
        ctrl._on_backend_position_changed(29_500)
        ctrl._on_backend_position_changed(30_980)  # >= 31000 - 40
        assert page._mark_state == "IDLE"
        assert page._active_gap_id == "G01"
        m03 = page.review_state.get_gap_marker("M03")
        assert m03 is not None and (m03.start_ms, m03.end_ms) == (28_000, 31_000)

        # T24: Flag M01 -> FLAGGED, then edit timing (+50ms) -> resets back to LOCKED requiring re-QC
        page._active_marker_id = "M01"
        page._on_marker_set_qc_clicked("missing_speech")
        assert page.review_state.get_gap_marker("M01").is_exportable is True
        assert len(page.review_state.missing_speech_issues) == 1
        page.btn_marker_end_plus.click()
        m01_after = page.review_state.get_gap_marker("M01")
        assert m01_after.end_ms == 8250
        assert m01_after.status == "LOCKED" and m01_after.is_exportable is False
        assert len(page.review_state.missing_speech_issues) == 0  # Unlinked clean!

        # T25: Nghe đoạn plays exact [5000, 8250) and auto-pauses at end without switching gap
        page.btn_marker_preview.click()
        ctrl._on_backend_position_changed(5000)
        assert ctrl.state == PlaylistState.PLAYING
        ctrl._on_backend_position_changed(8230)
        assert ctrl.state == PlaylistState.PAUSED
        assert page._active_gap_id == "G01"
    finally:
        win.close()


# ----------------------------------------------------------------------
# T27 - T36, T46: Smart Export (Real FFmpeg .mkv) & Output Contract
# ----------------------------------------------------------------------


def test_t27_to_t36_t46_smart_export_real_ffmpeg_and_staging_cleanup(
    qtbot, tmp_path, monkeypatch
):
    mkv_path = _make_real_test_mkv(str(tmp_path / "source.mkv"), duration_sec=38)
    segs = [
        {"id": "s1", "stt": 1, "start_ms": 0, "end_ms": 1500, "text": "Câu đúng"},
        {"id": "s2", "stt": 2, "start_ms": 31_500, "end_ms": 33_500, "text": "Câu thừa sub"},
        {"id": "s3", "stt": 3, "start_ms": 35_000, "end_ms": 37_000, "text": "Câu 3"},
    ]
    win, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=38_000)
    try:
        win._on_send_to_review_requested(["s1", "s2", "s3"])
        page = win.page_subtitle_review

        # T46: Initially 0 errored subs & 0 flagged markers in whole session -> empty Smart Export disabled
        assert page.btn_export_review.isEnabled() is False
        empty_plan = plan_smart_review_export(segs, page.review_state, include_all_session=True, duration_ms=38_000)
        assert empty_plan.is_empty is True
        dlg_empty = ReviewExportDialog(empty_plan, default_dir=str(tmp_path))
        qtbot.addWidget(dlg_empty)
        assert dlg_empty.btn_ok.isEnabled() is False
        assert "Không có lỗi cần xuất" in dlg_empty.btn_ok.text()

        # T27: Mode C has NO Export button and NO Đạt button
        page._batch_selected_ids = ["s1", "s2", "s3"]
        assert page.enter_mode_c() is True
        assert page.panel_gap_audit.findChild(type(page.btn_export_review), "btn_review_export_selected") is None
        assert page.panel_gap_audit.findChild(type(page.btn_approve), "btn_review_approve") is None

        # T28 & T29: Add 3.2s marker in G01 (1500..31500 = 30s) and mark G02 as heard/skipped cleanly
        page.review_state.add_gap_marker("G01", 10_000, 13_200, note="Thiếu đoạn thoại nam")
        page.review_state.set_gap_marker_qc("M01", "missing_speech", note="Thiếu đoạn thoại nam")
        page.review_state.mark_gap_heard_or_skipped("G02", skipped=False)  # Clean gap!

        # Return to Mode A, approve s1 & s3 (leaving only s2 flagged extra_sub) -> verify T30/T35
        page.return_to_mode_a()
        page._batch_selected_ids = ["s1", "s3"]
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        page._batch_selected_ids = ["s2"]
        page._apply_batch_qc_action(ReviewStatus.NEEDS_FIX, ISSUE_TAG_EXTRA_SUB, "Thừa sub", confirm_hidden=False)

        # Button shows 1 sub + 1 gap
        assert page.btn_export_review.text() == "Xuất Review (1 sub + 1 gap)"
        assert page.btn_export_review.isEnabled() is True

        # T31: Sub-only when gap markers cleared
        # First test combined plan (T30 + T33 + T34 + T35): s1/s3 APPROVED excluded, M01 FLAGGED included!
        plan = plan_smart_review_export(
            segs, page.review_state, sub_scope_ids=["s1", "s2", "s3"], include_all_session=True, duration_ms=38_000
        )
        assert [s.segment_id for s in plan.sub_items] == ["s2"]
        assert [(m.marker_id, m.duration_ms) for m in plan.marker_items] == [("M01", 3200)]

        out_dir = tmp_path / "out_combined"
        res = execute_smart_review_export(
            mkv_path,
            plan,
            str(out_dir),
            audio_format="wav",
            export_sub_audio=True,
            include_srt=True,
            export_gap_audio=True,
            include_map=True,
        )
        names = sorted(os.path.basename(p) for p in res.exported_files)
        assert len(names) == 4  # Max 3 primary + 1 optional combined map
        assert f"review_{plan.file_tag}.wav" in names
        assert f"review_{plan.file_tag}.srt" in names
        assert f"gap_review_{plan.file_tag}.wav" in names
        assert f"review_{plan.file_tag}_map.txt" in names
        assert not any(n.endswith("_map.json") or n.startswith("gap_") and n.endswith("_map.txt") for n in names)

        # T29: Gap WAV duration is ~3.2s (marker only), NEVER 30s!
        assert 2.9 <= _wav_duration_sec(res.gap_audio_path) <= 3.5

        # T35: SRT copy prepends [QC: ...] without modifying live Workspace text!
        srt_text = open(res.srt_path, "r", encoding="utf-8").read()
        assert "[QC: THỪA SUB / KHÔNG CÓ THOẠI]" in srt_text
        assert "Câu thừa sub" in srt_text
        assert win.sub_editor.all_segments[1]["text"] == "Câu thừa sub"

        # T36: Cancellation mid-export cleans up ALL target files
        cancel_dir = tmp_path / "out_cancel"
        calls = {"n": 0}

        def _cancel_second():
            calls["n"] += 1
            return calls["n"] >= 3

        cancel_res = execute_smart_review_export(
            mkv_path,
            plan,
            str(cancel_dir),
            export_sub_audio=True,
            include_srt=True,
            export_gap_audio=True,
            include_map=True,
            is_cancelled=_cancel_second,
        )
        assert cancel_res.cancelled is True
        assert not cancel_dir.exists() or list(cancel_dir.iterdir()) == []

        # T31: Sub-only (0 markers) omits gap_review
        page.review_state.dismiss_gap_marker("M01")
        sub_only_plan = plan_smart_review_export(segs, page.review_state, include_all_session=True, duration_ms=38_000)
        assert sub_only_plan.sub_items and not sub_only_plan.marker_items
        sub_only_paths = list_planned_smart_review_output_paths(sub_only_plan, str(tmp_path))
        assert not any("gap_review_" in os.path.basename(p) for p in sub_only_paths)

        # T32: Gap-only (0 errored subs, M01 re-flagged) omits review_<tag>.wav and .srt
        page.review_state.set_gap_marker_qc("M01", "needs_check", note="Kiểm tra lại")
        page.review_state.approve_segment("s2", content_hash="h", start_ms=31_500, end_ms=33_500)
        gap_only_plan = plan_smart_review_export(segs, page.review_state, include_all_session=True, duration_ms=38_000)
        assert not gap_only_plan.sub_items and gap_only_plan.marker_items
        gap_only_paths = list_planned_smart_review_output_paths(gap_only_plan, str(tmp_path))
        assert [os.path.basename(p) for p in gap_only_paths] == [f"gap_review_{gap_only_plan.file_tag}.wav"]
    finally:
        win.close()


# ----------------------------------------------------------------------
# T37 - T43: Persistence, Draft Safety, Stale Invalidation & Migration
# ----------------------------------------------------------------------


def test_t37_to_t43_persistence_draft_safety_stale_and_legacy_migration(
    qtbot, tmp_path, monkeypatch
):
    segs = [
        {"id": "s1", "stt": 1, "start_ms": 0, "end_ms": 2000, "text": "1"},
        {"id": "s2", "stt": 2, "start_ms": 12_000, "end_ms": 14_000, "text": "2"},
    ]
    win1, proj_dir, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=20_000)
    try:
        win1._on_send_to_review_requested(["s1", "s2"])
        page1 = win1.page_subtitle_review
        page1._batch_selected_ids = ["s1", "s2"]
        assert page1.enter_mode_c() is True

        # Start MARKING (uncommitted draft) AND add one committed FLAGGED marker M01
        page1.review_state.add_gap_marker("G01", 3000, 4500)
        page1.review_state.set_gap_marker_qc("M01", "missing_speech", note="Đoạn 1")
        page1._mark_state = "MARKING"
        page1._marking_gap_id = "G01"
        page1._marking_start_ms = 7000
        # Add an explicit DRAFT object in memory to assert serializer NEVER saves it as FLAGGED (T38)
        page1.review_state.review_session.gap_markers.append(
            GapMarker(marker_id="DRAFT_X", gap_id="G01", start_ms=7000, end_ms=8000, status="DRAFT")
        )
        win1._flush_review_session_before_transition(reason="exit")
    finally:
        win1.close()

    # T37 + T38: Reopen restores Mode C paused with single player lease and ZERO draft leaked
    win2, _pd2, _mp4_2 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=20_000)
    try:
        page2 = win2.page_subtitle_review
        assert page2.has_active_session() is True
        assert page2._mode == "gap_audit"
        assert page2._mark_state == "IDLE"
        assert [m.marker_id for m in page2.review_state.review_session.gap_markers] == ["M01"]
        assert win2.playback_coordinator.is_review_owner() is True

        # T39: Move s2 timing -> reconcile marks G01 & M01 STALE so Smart Export excludes stale marker!
        win2.sub_editor.all_segments[1]["start_ms"] = 10_500
        win2._on_review_live_segments_changed()
        assert page2.review_state.get_gap_item("G01").status == "stale"
        assert page2.review_state.get_gap_marker("M01").status == "STALE"
        stale_plan = plan_smart_review_export(
            win2.sub_editor.all_segments, page2.review_state, include_all_session=True, duration_ms=20_000
        )
        assert stale_plan.is_empty is True

        # T43: V1.4 sidecar without Mode C fields migrates cleanly without losing QC records/notes/hashes
        sidecar = ReviewStateStore.sidecar_path(str(proj_dir))
        v14_payload = {
            "schema_version": 1,
            "project_id": "proj_v15",
            "source_fingerprint": "fp_v15",
            "source_path": str(proj_dir / "sample.mp4"),
            "active_subtitle_source_id": "default",
            "records": {
                "s1": {
                    "segment_id": "s1",
                    "status": "APPROVED",
                    "issue_tags": [],
                    "note": "Giữ ghi chú V1.4",
                    "approved_hash": compute_segment_content_hash(segs[0], source_fingerprint="fp_v15"),
                    "audio_approved_hash": compute_segment_audio_hash(segs[0], source_fingerprint="fp_v15"),
                    "visual_approved_hash": compute_segment_visual_hash(segs[0]),
                    "checked_at": "2026-12-01T00:00:00+00:00",
                    "last_start_ms": 0,
                    "last_end_ms": 2000,
                }
            },
            "missing_speech_issues": [],
            "reviewed_ranges": [[0, 2000]],
            "audio_reviewed_ranges": [[0, 2000]],
            "played_ranges": [[0, 2000]],
            "review_session": {
                "status": "active",
                "session_id": "v14_sess",
                "mode": "selected",
                "scope_ids": ["s1", "s2"],
                "batch_selected_ids": [],
                "active_segment_id": "s2",
                "filter": "ALL",
                "current_page": 0,
                "turn_index": 0,
                "review_position_ms": 500,
                "block_index": 0,
                "padding_budget_ms": 4000,
                "extra_ranges": [],
            },
        }
        with open(sidecar, "w", encoding="utf-8") as fh:
            json.dump(v14_payload, fh)
        loaded = ReviewStateStore.load(
            str(proj_dir), expected_project_id="proj_v15", expected_source_fingerprint="fp_v15"
        )
        assert loaded.corrupt_error is None
        assert loaded.state.get_record("s1").status == ReviewStatus.APPROVED
        assert loaded.state.get_record("s1").note == "Giữ ghi chú V1.4"
        assert loaded.state.review_session.gap_scope == []
    finally:
        win2.close()


def test_review_export_dialog_v151_smart_and_legacy_modes(qtbot, tmp_path):
    from core.review.review_export_planner import (
        SmartExportMarkerItem,
        SmartExportSubItem,
        SmartReviewExportPlan,
        plan_review_export,
    )

    sub_item = SmartExportSubItem(
        segment_id="s1",
        stt=1,
        start_ms=0,
        end_ms=1500,
        text="Câu lỗi",
        status=ReviewStatus.NEEDS_FIX,
        issue_tags=("wrong_text",),
        note="",
    )
    marker_item = SmartExportMarkerItem(
        marker_id="M01",
        gap_id="G01",
        left_stt=1,
        right_stt=2,
        start_ms=2000,
        end_ms=4200,
        qc_tag="missing_speech",
        note="Thiếu thoại",
    )

    sub_only = SmartReviewExportPlan(
        sub_items=(sub_item,),
        marker_items=(),
        file_tag="1",
        total_sub_duration_ms=1500,
        total_gap_duration_ms=0,
        recommend_map=False,
    )
    dlg_sub = ReviewExportDialog(sub_only, default_dir=str(tmp_path))
    qtbot.addWidget(dlg_sub)
    dlg_sub.show()
    assert dlg_sub.chk_export_sub_audio.isVisibleTo(dlg_sub) is True
    assert dlg_sub.chk_export_sub_audio.isChecked() is True
    assert dlg_sub.chk_export_sub_audio.isEnabled() is False
    assert dlg_sub.chk_export_gaps.isVisibleTo(dlg_sub) is False
    assert dlg_sub.chk_include_srt.isVisibleTo(dlg_sub) is False
    assert dlg_sub.btn_ok.isEnabled() is True
    opts_sub = dlg_sub.get_options()
    assert opts_sub["export_sub_audio"] is True
    assert opts_sub["include_srt"] is True
    assert opts_sub["export_gap_audio"] is False

    gap_only = SmartReviewExportPlan(
        sub_items=(),
        marker_items=(marker_item,),
        file_tag="gap_G01",
        total_sub_duration_ms=0,
        total_gap_duration_ms=2200,
        recommend_map=False,
    )
    dlg_gap = ReviewExportDialog(gap_only, default_dir=str(tmp_path))
    qtbot.addWidget(dlg_gap)
    dlg_gap.show()
    assert dlg_gap.chk_export_sub_audio.isVisibleTo(dlg_gap) is False
    assert dlg_gap.chk_export_gaps.isVisibleTo(dlg_gap) is True
    assert dlg_gap.chk_export_gaps.isChecked() is True
    assert dlg_gap.chk_export_gaps.isEnabled() is False
    assert dlg_gap.chk_include_map.isChecked() is True
    assert dlg_gap.btn_ok.isEnabled() is True
    opts_gap = dlg_gap.get_options()
    assert opts_gap["export_sub_audio"] is False
    assert opts_gap["export_gap_audio"] is True
    assert opts_gap["include_map"] is True

    combined = SmartReviewExportPlan(
        sub_items=(sub_item,),
        marker_items=(marker_item,),
        file_tag="1_G01",
        total_sub_duration_ms=1500,
        total_gap_duration_ms=2200,
        recommend_map=True,
    )
    dlg_both = ReviewExportDialog(
        sub_only,
        default_dir=str(tmp_path),
        plan_factory=lambda use_all: combined if use_all else sub_only,
        initial_include_all_session=False,
    )
    qtbot.addWidget(dlg_both)
    dlg_both.show()
    assert dlg_both.advanced_panel.isVisibleTo(dlg_both) is False
    dlg_both.rb_scope_session.setChecked(True)
    assert dlg_both.plan is combined
    assert dlg_both.chk_export_sub_audio.isEnabled() is True
    assert dlg_both.chk_export_gaps.isEnabled() is True

    # Unchecking both primary options hides map (never standalone map) and disables OK
    dlg_both.chk_export_sub_audio.setChecked(False)
    dlg_both.chk_export_gaps.setChecked(False)
    assert dlg_both.chk_include_map.isVisibleTo(dlg_both) is False
    assert dlg_both.btn_ok.isEnabled() is False

    # Re-check sub, expand advanced options, test audio processing dropdown & empty dir guard
    dlg_both.chk_export_sub_audio.setChecked(True)
    assert dlg_both.btn_ok.isEnabled() is True
    dlg_both.btn_advanced.click()
    assert dlg_both.advanced_panel.isVisibleTo(dlg_both) is True
    dlg_both.combo_audio_processing.setCurrentIndex(1)
    assert dlg_both.get_options()["use_moan_filter"] is True
    dlg_both.edit_output_dir.setText("")
    assert dlg_both.btn_ok.isEnabled() is False

    # Legacy ReviewExportPlan compatibility
    legacy_plan = plan_review_export(
        [
            {"id": "s1", "stt": 1, "start_ms": 0, "end_ms": 1500, "text": "Câu 1"},
            {"id": "s2", "stt": 2, "start_ms": 3000, "end_ms": 4500, "text": "Câu 2"},
        ],
        ["s1", "s2"],
        duration_ms=5000,
    )
    dlg_legacy = ReviewExportDialog(legacy_plan, default_dir=str(tmp_path))
    qtbot.addWidget(dlg_legacy)
    dlg_legacy.show()
    assert dlg_legacy.chk_include_srt.isVisibleTo(dlg_legacy) is True
    assert dlg_legacy.chk_audio_relative_srt.isVisibleTo(dlg_legacy) is True
    assert dlg_legacy.chk_use_moan_filter.isVisibleTo(dlg_legacy) is True
    assert dlg_legacy.spin_sub_sep.isVisibleTo(dlg_legacy) is True
    assert dlg_legacy.get_options()["export_sub_audio"] is True


def test_srt_reload_deterministic_ids_legacy_orphan_recovery_and_queue_delete_reopen(
    qtbot, tmp_path, monkeypatch
):
    """Regression: deleting an SRT-backed project from queue & reopening must preserve APPROVED QC."""
    from core.subtitle.subtitle_parser import parse_srt_content

    srt_content = (
        "1\n00:00:01,000 --> 00:00:03,000\nCâu một\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\nCâu hai\n\n"
        "3\n00:00:07,000 --> 00:00:09,000\nCâu ba\n\n"
        "4\n00:00:10,000 --> 00:00:12,000\nCâu ba\n\n"
        "5\n00:00:10,000 --> 00:00:12,000\nCâu ba\n"
    )
    first_parse = parse_srt_content(srt_content)
    second_parse = parse_srt_content(srt_content)
    assert [s["id"] for s in first_parse] == [s["id"] for s in second_parse]
    assert len({s["id"] for s in first_parse}) == 5

    # Legacy orphaned-UUID recovery via SHA-256 hash match (existing projects like GIRO-11)
    legacy_state = ReviewSessionState(source_fingerprint="fp_legacy", active_subtitle_source_id="default")
    old_id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    seg0 = first_parse[0]
    ah = compute_segment_audio_hash(seg0, source_fingerprint="fp_legacy", active_track_id="default")
    vh = compute_segment_visual_hash(seg0)
    fh = compute_segment_content_hash(seg0, source_fingerprint="fp_legacy", active_track_id="default")
    legacy_state.approve_segment(old_id, content_hash=fh, audio_hash=ah, visual_hash=vh, start_ms=1000, end_ms=3000)
    legacy_state.review_session.scope_ids = [old_id]
    legacy_state.reconcile_with_segments(first_parse)
    assert seg0["id"] in legacy_state.records
    assert legacy_state.records[seg0["id"]].status == ReviewStatus.APPROVED
    assert old_id not in legacy_state.records
    assert legacy_state.review_session.scope_ids == [seg0["id"]]

    # Full MainWindow E2E: approve in SRT-backed project -> remove from queue -> reopen -> approvals stay!
    srt_file = tmp_path / "timing.srt"
    srt_file.write_text(srt_content, encoding="utf-8")
    win, proj_dir, mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=[], duration_ms=20_000)
    try:
        win.sub_editor.load_srt_file(str(srt_file))
        segs = list(win.sub_editor.all_segments)
        ids = [s["id"] for s in segs]
        win._load_or_reset_review_state_for_project(force_reload=True)
        win._on_send_to_review_requested(ids[:4])
        page = win.page_subtitle_review
        assert page.has_active_session() is True

        # Approve rows #1 and #2
        page._batch_selected_ids = [ids[0], ids[1]]
        page._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt", confirm_hidden=False)
        assert page.review_state.records[ids[0]].status == ReviewStatus.APPROVED
        assert page.review_state.records[ids[1]].status == ReviewStatus.APPROVED
        # Workspace SubEditor table & Timeline track immediately display ✓ approved badges
        assert win.sub_editor.table.item(0, 0).text() == "✓ 1"
        assert win.sub_editor.table.item(1, 0).text() == "✓ 2"
        assert win.sub_editor.table.item(2, 0).text() == "3"
        assert "Đã rà soát Đạt" in win.sub_editor.table.item(0, 0).toolTip()
        assert win.timeline_widget.container.track._review_approved_ids == {ids[0], ids[1]}

        # Simulate deleting the active video from Task Queue (empties queue & closes project)
        saved_proj = win.project_service.current_project
        saved_dir = win.project_service.project_dir

        def _close_proj():
            win.project_service.current_project = None
            win.project_service.project_dir = None

        win.project_service.close_project = _close_proj
        win.queue_mgr.add_video(str(mp4))
        win.queue_mgr.set_active(str(mp4))
        assert win._on_queue_remove_requested(str(mp4)) is True
        assert win._review_bound_project_dir is None
        assert page.has_active_session() is False
        assert win.sub_editor._review_approved_ids == set()
        assert win.timeline_widget.container.track._review_approved_ids == set()

        # Reopen the EXACT SAME project from Recent Projects & re-parse the SRT from disk
        win.project_service.current_project = saved_proj
        win.project_service.project_dir = saved_dir
        win.video_player._original_video_path = str(mp4)
        win.sub_editor.load_srt_file(str(srt_file))
        reloaded_ids = [s["id"] for s in win.sub_editor.all_segments]
        assert reloaded_ids == ids
        win._load_or_reset_review_state_for_project()

        # Previously approved rows #1 & #2 MUST remain APPROVED, display ✓ in Workspace, AND still be re-reviewable!
        assert page.review_state.records[reloaded_ids[0]].status == ReviewStatus.APPROVED
        assert page.review_state.records[reloaded_ids[1]].status == ReviewStatus.APPROVED
        assert win.sub_editor.table.item(0, 0).text() == "✓ 1"
        assert win.sub_editor.table.item(1, 0).text() == "✓ 2"
        assert win.sub_editor.table.item(2, 0).text() == "3"
        assert win.timeline_widget.container.track._review_approved_ids == {reloaded_ids[0], reloaded_ids[1]}
        win._on_send_to_review_requested(reloaded_ids[:4])
        assert page.selected_scope_ids == reloaded_ids[:4]
        assert page._queue_view == "pending"
        assert page.table.rowCount() == 2  # pending #3 & #4 visible in pending tab while #1 & #2 in approved tab

        # Entering Mode C with #3,#4 selected while #2 is APPROVED must still include gap end(#2)->start(#3)
        page._batch_selected_ids = [reloaded_ids[2], reloaded_ids[3]]
        assert page.enter_mode_c() is True
        assert [(g.left_stt, g.right_stt, g.start_ms, g.end_ms) for g in page.review_state.review_session.gap_scope] == [
            (2, 3, 6000, 7000),
            (3, 4, 9000, 10000),
        ]
        page.return_to_mode_a()

        # Sending ONLY already-approved rows (#1, #2) to Review must succeed and open the approved tab directly!
        win._on_send_to_review_requested(reloaded_ids[:2])
        assert page.selected_scope_ids == reloaded_ids[:2]
        assert page._queue_view == "approved"
        assert page.table.rowCount() == 2
        assert not page.btn_requeue_approved.isHidden()

        # Editing an approved row flips it to RECHECK and removes ✓ from row #1 only
        win.sub_editor.all_segments[0]["text"] = "Câu một đã sửa"
        win._reconcile_review_qc_state(save_sidecar=False)
        assert win.sub_editor.table.item(0, 0).text() == "1"
        assert win.sub_editor.table.item(1, 0).text() == "✓ 2"
        assert win.timeline_widget.container.track._review_approved_ids == {reloaded_ids[1]}
    finally:
        win.close()


def test_workspace_context_menu_mark_approved_and_re_review(qtbot, tmp_path, monkeypatch):
    """Workspace right-click replaces Merge with Mark Approved, persists without switching tab, and allows re-review."""
    segs = [
        {"id": "s1", "stt": 1, "start": "00:00:01,000", "end": "00:00:02,500", "start_ms": 1000, "end_ms": 2500, "text": "Câu một"},
        {"id": "s2", "stt": 2, "start": "00:00:05,000", "end": "00:00:06,500", "start_ms": 5000, "end_ms": 6500, "text": "Câu hai"},
        {"id": "s3", "stt": 3, "start": "00:00:09,500", "end": "00:00:11,000", "start_ms": 9500, "end_ms": 11000, "text": "Câu ba"},
    ]
    win, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=15_000)
    try:
        win.switch_page(1)
        assert win.stack.currentIndex() == 1

        # Trigger Workspace direct Mark Approved for #1 & #2 -> stays in Workspace, updates indicators & persists
        win._on_workspace_mark_approved_requested(["s1", "s2"])
        assert win.stack.currentIndex() == 1
        assert win.playback_coordinator.is_workspace_mode() is True
        assert win.page_subtitle_review.review_state.records["s1"].status == ReviewStatus.APPROVED
        assert win.page_subtitle_review.review_state.records["s2"].status == ReviewStatus.APPROVED
        assert win.sub_editor.table.item(0, 0).text() == "✓ 1"
        assert win.sub_editor.table.item(1, 0).text() == "✓ 2"
        assert win.sub_editor.table.item(2, 0).text() == "3"
        assert win.timeline_widget.container.track._review_approved_ids == {"s1", "s2"}

        # Approved rows can still be sent to Review again (not blocked!)
        win._on_send_to_review_requested(["s1", "s2"])
        page = win.page_subtitle_review
        assert win.stack.currentIndex() == 6
        assert page.selected_scope_ids == ["s1", "s2"]
        assert page._queue_view == "approved"
        assert page.table.rowCount() == 2
    finally:
        win.close()


def test_playback_highlight_and_whole_gap_direct_qc(qtbot, tmp_path, monkeypatch):
    """Verify live playback highlight in Review + Workspace AND 1-click whole-gap QC in Mode C."""
    segs = [
        {"id": "s1", "stt": 1, "start": "00:00:01,000", "end": "00:00:02,500", "start_ms": 1000, "end_ms": 2500, "text": "Câu một"},
        {"id": "s2", "stt": 2, "start": "00:00:05,000", "end": "00:00:06,500", "start_ms": 5000, "end_ms": 6500, "text": "Câu hai"},
        {"id": "s3", "stt": 3, "start": "00:00:09,500", "end": "00:00:11,000", "start_ms": 9500, "end_ms": 11000, "text": "Câu ba"},
    ]
    win, _pd, _mp4 = _create_win(qtbot, tmp_path, monkeypatch, segs=segs, duration_ms=15_000)
    try:
        # 1. Workspace playback highlight updates BOTH SubEditor and SubtitleTrack
        win.switch_page(1)
        monkeypatch.setattr(win.video_player, "isPlaying", lambda: True)
        win._on_playback_subtitle_changed(2, 5000, "Câu hai")
        assert win.sub_editor.current_index == 1
        assert win.timeline_widget.container.track._playing_segment_id == "s2"
        win._on_workspace_subtitle_cleared()
        assert win.timeline_widget.container.track._playing_segment_id is None

        # 2. Review Mode A playback highlight updates table + mini-timeline WITHOUT mutating selection
        win._on_send_to_review_requested(["s1", "s2", "s3"])
        page = win.page_subtitle_review
        page._batch_selected_ids = ["s1"]
        page._active_segment_id = "s1"
        page._sync_table_selection_to_batch()

        page._on_controller_preview_position_changed(2000, 5500, 0)
        assert page._playing_segment_id == "s2"
        assert page.mini_timeline._playing_segment_id == "s2"
        assert page.table.item(1, 0).text() == "▶ 2"
        assert page.table.item(0, 0).text() == "1"
        assert page._batch_selected_ids == ["s1"]
        assert page._active_segment_id == "s1"

        page._on_controller_preview_position_changed(4000, 10_200, 0)
        assert page._playing_segment_id == "s3"
        assert page.table.item(1, 0).text() == "2"
        assert page.table.item(2, 0).text() == "▶ 3"

        page._on_controller_state_changed(PlaylistState.FINISHED.value)
        assert page._playing_segment_id is None
        assert page.mini_timeline._playing_segment_id is None
        assert page.table.item(2, 0).text() == "3"

        # 3. Mode C whole-gap direct QC without pressing M first
        page._batch_selected_ids = ["s1", "s2", "s3"]
        assert page.enter_mode_c() is True
        assert page._active_gap_id == "G01"  # [2500, 5000)
        assert page._active_marker_id is None
        assert page.btn_marker_flag_missing.isEnabled() is True
        assert page.btn_marker_flag_check.isEnabled() is True
        assert page.btn_marker_preview.isEnabled() is True

        # Flag entire G01 directly as missing_speech without M marking
        page.edit_marker_note.setText("Cả gap thiếu thoại")
        page.btn_marker_flag_missing.click()
        g1_markers = page.review_state.get_gap_markers("G01")
        assert len(g1_markers) == 1
        assert (g1_markers[0].start_ms, g1_markers[0].end_ms) == (2500, 5000)
        assert g1_markers[0].status == "FLAGGED"
        assert g1_markers[0].qc_tag == "missing_speech"
        assert g1_markers[0].note == "Cả gap thiếu thoại"
        assert page.review_state.get_gap_item("G01").status == "has_error"

        # Flag entire G02 directly as needs_check without M marking
        page._select_gap("G02", seek_now=False)
        assert page._active_marker_id is None
        page.btn_marker_flag_check.click()
        g2_markers = page.review_state.get_gap_markers("G02")
        assert len(g2_markers) == 1
        assert (g2_markers[0].start_ms, g2_markers[0].end_ms) == (6500, 9500)
        assert g2_markers[0].status == "FLAGGED"
        assert g2_markers[0].qc_tag == "needs_check"

        plan = plan_smart_review_export(segs, page.review_state, include_all_session=True, duration_ms=15_000)
        assert [(m.gap_id, m.start_ms, m.end_ms, m.qc_tag) for m in plan.marker_items] == [
            ("G01", 2500, 5000, "missing_speech"),
            ("G02", 6500, 9500, "needs_check"),
        ]
    finally:
        win.close()

