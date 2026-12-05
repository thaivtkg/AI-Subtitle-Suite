"""Phase 3 & 4 E2E, Pagination Benchmark (801 & 5,000 subs), Undo/Redo, Export & Reload Tests."""

from __future__ import annotations

import os
import time
from unittest.mock import MagicMock

import numpy as np
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QMessageBox, QStyle, QStyleOptionComboBox
import pytest

from core.review import ReviewMetrics, ReviewStateStore, ReviewStatus
from core.project.project_state import WorkspaceState
from core.project.workspace_service import WorkspaceService
from main import _stop_window_media_resources
from ui.Gui import MainWindow
from ui.theme import Theme


def _mock_project_service(tmp_path):
    svc = MagicMock()
    svc.project_dir = str(tmp_path)
    svc.current_project = None
    return svc


def _make_segments(count: int, step_ms: int = 3000) -> list[dict]:
    segs = []
    for i in range(count):
        s = i * step_ms
        e = s + 2000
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
                "original_text": f"セリフ {i + 1}",
                "style_preset": "normal",
            }
        )
    return segs


def test_nav_id10_workspace_restore_and_legacy_789_redirect(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        # Tab 10 exists, stack index 6, title correct, legacy Audio Review still absent
        assert 10 in [t["id"] for t in win.liquid_nav.tabs]
        assert not hasattr(win, "page_audio_review")
        assert WorkspaceService.NAV_TO_PAGE_MAP[10] == "subtitle_review"
        assert WorkspaceService.PAGE_TO_NAV_MAP["subtitle_review"] == 10
        assert WorkspaceService.PAGE_TO_NAV_MAP["audio_review"] == 1

        win.switch_page(10, animate=False)
        assert win._active_nav_index == 10
        assert win.stack.current_index == 6
        assert win.lbl_page_title.text() == "Rà soát phụ đề"

        # Legacy 7/8/9 still redirect cleanly to Studio Workspace (1)
        for old_tab in (7, 8, 9):
            win.switch_page(old_tab, animate=False)
            assert win._active_nav_index == 1
            assert win.stack.current_index == 1
    finally:
        win.close()


def test_review_page_quick_edit_add_missing_speech_undo_redo_and_style_recheck(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        from PySide6.QtCore import QItemSelectionModel
        segs = _make_segments(5, step_ms=5000)
        shadow = tmp_path / "demo.srt"
        shadow.write_text("", encoding="utf-8")
        demo_mp4 = tmp_path / "demo.mp4"
        demo_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(demo_mp4)
        win.sub_editor.load_canonical_segments(segs, str(shadow))
        win.sub_editor.select_segment(1)
        # Multi-select rows 0 and 1 so seg_00001 is row 0 in Review scope
        sm = win.sub_editor.table.selectionModel()
        sm.select(
            win.sub_editor.table.model().index(0, 0),
            QItemSelectionModel.Select | QItemSelectionModel.Rows,
        )
        ws_index_before = win.sub_editor.current_index
        ws_selected_before = win.sub_editor._get_selected_source_indices()

        # Send selection snapshot to Review via SubEditor button — Workspace selection untouched!
        win.sub_editor.btn_send_to_review.click()
        assert win._active_nav_index == 10
        assert win.sub_editor.current_index == ws_index_before
        assert win.sub_editor._get_selected_source_indices() == ws_selected_before

        page = win.page_subtitle_review
        assert page.table.rowCount() == 2
        # Select first row in QC table & approve explicitly
        page.table.selectRow(0)
        assert page._active_segment_id == "seg_00001"
        page.btn_approve.click()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.APPROVED
        # Sidecar persisted atomically at <project_dir>/review_state.json
        assert os.path.isfile(ReviewStateStore.sidecar_path(str(tmp_path)))
        # V1.5 Pending Queue: approved seg_00001 dequeued to Đã trả về Workspace (1)
        assert page.table.rowCount() == 1
        page.btn_queue_approved.click()
        page.table.selectRow(0)
        assert page._active_segment_id == "seg_00001"

        # Quick edit text via Review -> committed via GlobalUndoManager, triggers RECHECK, stays on tab 10
        page.edit_text.setPlainText("Nội dung đã sửa trong Review")
        page.btn_apply_edit.click()
        assert win._active_nav_index == 10
        assert win.sub_editor.all_segments[0]["text"] == "Nội dung đã sửa trong Review"
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.RECHECK

        # Undo restores old text AND keeps status RECHECK (never auto-upgrades back to APPROVED!)
        page.btn_queue_pending.click()
        page.table.selectRow(0)
        assert page._active_segment_id == "seg_00001"
        assert win.undo_manager.undo() is True
        assert win.sub_editor.all_segments[0]["text"] == "Phụ đề câu số 1"
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.RECHECK

        # Re-approve, then change global style -> RECHECK
        page.btn_approve.click()
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.APPROVED
        win._on_subtitle_style_changed({"font_name": "Verdana", "font_size": 34, "font_color": "#FFEE00"})
        assert page.review_state.get_record("seg_00001").status == ReviewStatus.RECHECK

        # Add missing speech in Source Time inside current block via GlobalUndoManager
        # Switch to Mode B so full [0..25000] is one block
        idx_b = page.combo_mode.findData("timeline_audit")
        page.combo_mode.setCurrentIndex(idx_b)
        before_count = len(win.sub_editor.all_segments)
        page.edit_start.setText("00:00:02,500")
        page.edit_end.setText("00:00:04,200")
        page.edit_text.setPlainText("Lời thoại bổ sung")
        page.btn_add_missing.click()
        assert len(win.sub_editor.all_segments) == before_count + 1
        assert any(s["text"] == "Lời thoại bổ sung" for s in win.sub_editor.all_segments)
        assert win._active_nav_index == 10  # never auto-switches back to Studio!

        # Explicit "Mở ở Studio" jumps to Workspace only when clicked
        page.btn_open_studio.click()
        assert win._active_nav_index == 1
    finally:
        win.close()


def test_review_pagination_benchmark_801_and_5000_subtitles_and_waveform_cache_reuse(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        # Provide cached waveform directly on Workspace timeline (must NOT invoke FFmpeg)
        fake_peaks = np.zeros((5000, 2), dtype=np.float32)
        fake_peaks[:, 1] = 0.5
        win.timeline_widget.container.waveform.set_data(fake_peaks, 50_000)
        bench_mp4 = tmp_path / "bench.mp4"
        bench_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(bench_mp4)

        for count in (801, 5000):
            segs = _make_segments(count, step_ms=1000)
            win.sub_editor.all_segments = segs

            # Direct open stays TRUE EMPTY in V1.2
            win.switch_page(10, animate=False)
            page = win.page_subtitle_review
            assert page.has_active_session() is False
            assert page.table.rowCount() == 0

            t0 = time.perf_counter()
            win._on_send_to_review_requested([s["id"] for s in segs])
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            # Strictly paginated at 20 rows/page even for 5,000 subtitles
            assert page.has_active_session() is True
            assert page.table.rowCount() == 20
            assert page.mini_timeline._waveform_data is fake_peaks
            # Reasonable responsiveness gate (< 2.5s even on 5,000 subs in CI/headless)
            assert elapsed_ms < 2500.0, f"Switch to Review with {count} subs took {elapsed_ms:.1f}ms"

            # Pagination advances; switching to Workspace preserves lease/session until explicit end-session
            prev_page = page._current_page
            page.next_page()
            assert page._current_page == prev_page + 1
            expected_first_stt = str(page._current_page * 20 + 1)
            assert page.table.item(0, 0).text() == expected_first_stt
            win.switch_page(1, animate=False)
            assert page.has_active_session() is True
            win.switch_page(10, animate=False)
            assert page.has_active_session() is True
            assert page._current_page == prev_page + 1
            win._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
            assert page.has_active_session() is False
            assert page.table.rowCount() == 0
            win.switch_page(1, animate=False)
    finally:
        win.close()


def test_export_center_soft_qc_warning_never_locks_export_buttons(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        segs = _make_segments(3, step_ms=3000)
        shadow = tmp_path / "exp.srt"
        shadow.write_text("", encoding="utf-8")
        win.sub_editor.load_canonical_segments(segs, str(shadow))

        win.switch_page(5, animate=False)
        assert win.page_export.qc_warning_frame.isHidden() is False
        assert "Cảnh báo QC" in win.page_export.lbl_qc_warning.text()
        # Soft warning NEVER locks any export button
        assert win.page_export.btn_exp_sub.isEnabled() is True
        assert win.page_export.btn_exp_video.isEnabled() is True
        assert win.page_export.btn_export_batch.isEnabled() is True

        # Clicking "Mở Rà soát phụ đề" jumps straight to Tab 10
        win.page_export.btn_open_review_from_export.click()
        assert win._active_nav_index == 10
    finally:
        win.close()


def test_reload_cancel_preflight_keeps_shared_player_alive_and_teardown_cancels_review(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    proj_svc = _mock_project_service(tmp_path)
    proj = MagicMock()
    proj.name = "DirtyProject"
    proj_svc.current_project = proj

    win = MainWindow(
        project_service=proj_svc,
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.switch_page(10, animate=False)
        # Simulate dirty revision tracker + user clicking Cancel on preflight
        monkeypatch.setattr(type(win.revision_tracker), "is_dirty", property(lambda _self: True))
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: QMessageBox.Cancel)

        assert win.confirm_close_preflight() is False
        # Shared player was NOT shut down because Cancel happened before teardown!
        assert getattr(win.video_player, "_media_shutdown_done", False) is False

        # Now verify _stop_window_media_resources cleanly cancels review controller & coordinator before shutdown
        cancel_spy = MagicMock(wraps=win.review_playlist_controller.cancel)
        monkeypatch.setattr(win.review_playlist_controller, "cancel", cancel_spy)
        _stop_window_media_resources(win)
        assert cancel_spy.call_count >= 1
        assert getattr(win.video_player, "_media_shutdown_done", False) is True
    finally:
        # Avoid re-prompt on teardown
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: QMessageBox.Discard)
        win.close()


def test_workspace_shortcuts_and_pip_blocked_in_review_and_none_modes(qtbot, tmp_path, monkeypatch):
    """Regression: Workspace QShortcuts, PiP seek, and disabled-preview timeline signals stay gated outside WORKSPACE."""
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        mark_in_spy = MagicMock()
        insert_spy = MagicMock()
        monkeypatch.setattr(win, "_on_manual_mark_in", mark_in_spy)
        monkeypatch.setattr(win, "_on_add_manual_timing_triggered", insert_spy)

        # Seed loaded media + 1 segment and enter active REVIEW mode (Tab 10)
        sc_mp4 = tmp_path / "shortcut.mp4"
        sc_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(sc_mp4)
        win.sub_editor.all_segments = _make_segments(1)
        win._on_send_to_review_requested(["seg_00001"])
        assert win.playback_coordinator.mode.name == "REVIEW"
        win.shortcut_mark_in.activated.emit()
        win.shortcut_insert_timing.activated.emit()
        assert mark_in_spy.call_count == 0
        assert insert_spy.call_count == 0

        seek_spy = MagicMock()
        monkeypatch.setattr(win.video_player, "set_position", seek_spy)
        win._on_pip_seek_requested(12345)
        assert seek_spy.call_count == 0

        # position_changed with preview disabled must NOT emit timeline_position_changed in REVIEW/NONE
        tl_emitted = []
        win.video_player.timeline_position_changed.connect(tl_emitted.append)
        win.video_player.sub_controller.is_enabled = False
        win.video_player.position_changed(5000)
        win.switch_page(0, animate=False)
        win.video_player.position_changed(6000)
        assert tl_emitted == []
    finally:
        win.close()


def test_corrupt_sidecar_not_overwritten_by_background_reconcile_and_unique_backups(qtbot, tmp_path, monkeypatch):
    """Regression: Corrupt review_state.json is preserved on background reconcile and never clobbers prior .corrupt backup."""
    from core.review.review_state import ReviewStateStore

    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    sidecar = tmp_path / "review_state.json"
    first_backup = tmp_path / "review_state.json.corrupt"
    first_backup.write_text("OLD_BACKUP", encoding="utf-8")
    sidecar.write_text("{CORRUPT_JSON_NEW", encoding="utf-8")

    res = ReviewStateStore.load(str(tmp_path))
    assert res.corrupt_error is not None
    assert res.corrupt_backup_path is not None
    assert res.corrupt_backup_path != str(first_backup)
    assert first_backup.read_text(encoding="utf-8") == "OLD_BACKUP"

    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win._load_or_reset_review_state_for_project()
        assert win._review_state_corrupt_error is not None
        # Background persist must NOT overwrite the corrupt sidecar
        win._persist_review_sidecar_if_possible(user_initiated=False)
        assert sidecar.read_text(encoding="utf-8") == "{CORRUPT_JSON_NEW"
    finally:
        win.close()


def test_atomic_quick_edit_undo_add_missing_speech_invalidation_and_multi_turn_gap_select(
    qtbot, tmp_path, monkeypatch
):
    """Regression: Quick Edit (text+timing) undoes in ONE Ctrl+Z, Add Missing Speech invalidates
    reviewed_ranges & resolves open missing-speech issue, and Gap selection jumps to the matching turn."""
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        segs = _make_segments(6)
        atomic_mp4 = tmp_path / "atomic.mp4"
        atomic_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(atomic_mp4)
        win.sub_editor.all_segments = segs
        win.sub_editor.render_page()
        monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: 300_000)

        win._on_send_to_review_requested(["seg_00001"])
        page = win.page_subtitle_review

        # 1. Atomic Quick Edit (text + timing) -> single undo reverts BOTH!
        orig_text = win.sub_editor.all_segments[0]["text"]
        orig_start_ms = win.sub_editor.all_segments[0]["start_ms"]
        win._on_review_edit_segment_requested("seg_00001", "Sửa cả chữ và giờ", 1200, 2900)
        assert win.sub_editor.all_segments[0]["text"] == "Sửa cả chữ và giờ"
        assert win.sub_editor.all_segments[0]["start_ms"] == 1200

        assert win.undo_manager.undo() is True
        assert win.sub_editor.all_segments[0]["text"] == orig_text
        assert win.sub_editor.all_segments[0]["start_ms"] == orig_start_ms

        # 2. Add Missing Speech invalidates overlapping reviewed_ranges and resolves open missing-speech issue
        page.review_state.confirm_reviewed_range(0, 20_000)
        issue = page.review_state.add_missing_speech_issue(3500, 4800, note="Thiếu câu chen")
        assert issue.is_open is True
        win._on_review_add_missing_speech_requested(3600, 4700, "Câu mới chèn")
        assert issue.is_open is False
        # Reviewed range [0, 20000) now has a hole at [3600, 4700)
        assert (0, 3600) in page.review_state.reviewed_ranges
        assert (4700, 20000) in page.review_state.reviewed_ranges

        # 3. Multi-turn gap selection jumps to whichever turn contains the selected gap
        big_segs = _make_segments(30, step_ms=10_000)  # 30 disjoint 6s blocks -> 180s total -> >=2 Mode A turns (>120s)
        win.sub_editor.all_segments = big_segs
        monkeypatch.setattr(win, "_get_current_video_duration_ms", lambda: 320_000)
        win._on_send_to_review_requested([s["id"] for s in big_segs])
        assert len(page._turns) >= 2
        assert page._turn_index == 0
        # Select a trailing gap beyond Turn 0 -> must switch to the turn containing that gap!
        page.combo_gaps.addItem("Trailing Gap", (305_000, 315_000))
        gap_idx = page.combo_gaps.count() - 1
        page._on_gap_selected(gap_idx)
        assert page._turn_index > 0
        assert page.current_playlist is not None
        assert page.current_playlist.source_to_preview(305_000) is not None
    finally:
        win.close()


def _wcag_contrast_ratio(fg: QColor, bg: QColor) -> float:
    def _lum(c: QColor) -> float:
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in (c.redF(), c.greenF(), c.blueF())]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]

    l1, l2 = _lum(fg), _lum(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_review_and_export_geometry_and_contrast_under_global_theme(
    qtbot, qapp, tmp_path, monkeypatch
):
    """Rendered geometry & WCAG dark-surface checks under Theme.get_global_stylesheet() at 1366x820 with 801 subs."""
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    prev_qss = qapp.styleSheet()
    qapp.setStyleSheet(Theme.get_global_stylesheet())
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.resize(1366, 820)
        win.show()
        qapp.processEvents()

        segs = _make_segments(801, step_ms=3000)
        geom_mp4 = tmp_path / "geom.mp4"
        geom_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(geom_mp4)
        win.sub_editor.all_segments = segs
        win._on_send_to_review_requested([s["id"] for s in segs])
        qapp.processEvents()

        page = win.page_subtitle_review
        top_bar = page.findChild(QFrame, "review_top_bar")
        assert top_bar is not None
        assert top_bar.width() <= page.width()

        # 1. spin_review_padding_ms must not clip '4000 ms' or '5000 ms' under padding-right: 28px
        sp = page.spin_padding_ms
        le = sp.lineEdit()
        for val in (4000, 5000):
            sp.setValue(val)
            qapp.processEvents()
            text_w = le.fontMetrics().horizontalAdvance(sp.text())
            avail_w = le.contentsRect().width()
            assert avail_w >= text_w, (
                f"spin_review_padding_ms clipped {sp.text()!r}: contentsRect width {avail_w} < text width {text_w}"
            )

        # 2. combo_mode must not clip either Mode A or Mode B labels
        cm = page.combo_mode
        for idx in range(cm.count()):
            cm.setCurrentIndex(idx)
            qapp.processEvents()
            opt_m = QStyleOptionComboBox()
            cm.initStyleOption(opt_m)
            mode_rect = cm.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                opt_m,
                QStyle.SubControl.SC_ComboBoxEditField,
                cm,
            )
            mode_text_w = cm.fontMetrics().horizontalAdvance(cm.currentText())
            assert mode_rect.width() >= mode_text_w, (
                f"combo_mode clipped {cm.currentText()!r}: edit field width {mode_rect.width()} < text width {mode_text_w}"
            )
        cm.setCurrentIndex(0)
        qapp.processEvents()

        # 3. combo_gaps must not clip 'Khoảng trống (800/801)...' or a long HH:MM:SS gap item
        cg = page.combo_gaps
        assert "800" in cg.currentText() or "801" in cg.currentText()
        for check_label in (None, "Gap 01:02:03\u201301:05:10 (187.0s)"):
            if check_label is not None:
                cg.addItem(check_label, (3_723_000, 3_910_000))
                cg.setCurrentIndex(cg.count() - 1)
                page._sync_top_bar_control_widths()
                qapp.processEvents()
            opt = QStyleOptionComboBox()
            cg.initStyleOption(opt)
            edit_rect = cg.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                opt,
                QStyle.SubControl.SC_ComboBoxEditField,
                cg,
            )
            gap_text_w = cg.fontMetrics().horizontalAdvance(cg.currentText())
            assert edit_rect.width() >= gap_text_w, (
                f"combo_gaps clipped {cg.currentText()!r}: edit field width {edit_rect.width()} < text width {gap_text_w}"
            )
        cg.setCurrentIndex(0)
        page._sync_top_bar_control_widths()
        qapp.processEvents()

        # 4. Turn navigation buttons must be well-sized and not cramped, and every top_bar control stays inside top_bar
        for btn in (page.btn_prev_turn, page.btn_next_turn):
            assert btn.width() >= 36
            assert btn.height() >= 32
            assert top_bar.rect().contains(btn.geometry())
        for widget in (
            page.combo_mode,
            page.spin_padding_ms,
            page.btn_expand_context,
            page.combo_gaps,
            page.lbl_turn_info,
            page.btn_confirm_turn_range,
            page.lbl_approved_progress,
            page.lbl_coverage_progress,
        ):
            assert top_bar.rect().contains(widget.geometry()), (
                f"{widget.objectName()} geometry {widget.geometry()} overflows top_bar {top_bar.rect()}"
            )

        # 5. ExportCenterPage QC card uses opaque high-contrast dark surfaces & explicit button colors (verified via rendered pixels)
        win.switch_page(5, animate=False)
        qapp.processEvents()
        ep = win.page_export
        assert ep.qc_warning_frame.isHidden() is False
        assert "#export_center_scroll_content" in ep.scroll_content.styleSheet()
        warn_qss = ep.qc_warning_frame.styleSheet()
        assert "rgba(" not in warn_qss
        assert "background-color: #" in warn_qss
        btn_qss = ep.btn_open_review_from_export.styleSheet()
        assert "background-color: #" in btn_qss
        assert "color: #F8FAFC" in btn_qss

        # Verify button text does not clip and actual rendered pixels are opaque & WCAG AAA high-contrast
        btn_text_w = ep.btn_open_review_from_export.fontMetrics().horizontalAdvance(
            ep.btn_open_review_from_export.text()
        )
        assert ep.btn_open_review_from_export.contentsRect().width() >= btn_text_w

        warn_card_px = ep.qc_warning_frame.grab().toImage().pixelColor(6, 6)
        warn_btn_px = ep.btn_open_review_from_export.grab().toImage().pixelColor(6, 6)
        assert warn_card_px.name().lower() == "#2a2112"
        assert warn_btn_px.name().lower() == "#262a34"
        assert _wcag_contrast_ratio(QColor("#FEF3C7"), warn_card_px) >= 7.0
        assert _wcag_contrast_ratio(QColor("#F8FAFC"), warn_btn_px) >= 7.0

        # Also verify the all-approved state stays opaque & high-contrast in actual rendered pixels
        ep.update_qc_summary(
            ReviewMetrics(
                total_subtitles=10,
                approved_count=10,
                previewed_count=10,
                pending_count=0,
                recheck_count=0,
                needs_fix_count=0,
                missing_speech_count=0,
                open_missing_issues=0,
                approved_ratio=1.0,
                reviewed_duration_ms=30_000,
                scope_duration_ms=30_000,
                coverage_ratio=1.0,
            )
        )
        qapp.processEvents()
        ok_qss = ep.qc_warning_frame.styleSheet()
        assert "rgba(" not in ok_qss
        assert "background-color: #" in ok_qss
        assert "background-color: #" in ep.btn_open_review_from_export.styleSheet()
        ok_card_px = ep.qc_warning_frame.grab().toImage().pixelColor(6, 6)
        ok_btn_px = ep.btn_open_review_from_export.grab().toImage().pixelColor(6, 6)
        assert ok_card_px.name().lower() == "#11261b"
        assert ok_btn_px.name().lower() == "#262a34"
        assert _wcag_contrast_ratio(QColor("#DCFCE7"), ok_card_px) >= 7.0
        assert _wcag_contrast_ratio(QColor("#F8FAFC"), ok_btn_px) >= 7.0
    finally:
        win.close()
        qapp.setStyleSheet(prev_qss)
