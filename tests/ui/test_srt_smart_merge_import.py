"""Tests for Smart Merge ('Gộp thông minh') SRT import, Pass 1A/1B matching, edge pruning, dialog controls, and Undo."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from ui.Gui import MainWindow
from ui.dialogs.timing_sync_dialog import SrtDropModeDialog


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_window(monkeypatch):
    monkeypatch.setattr("ui.Gui.load_settings", lambda: {})
    monkeypatch.setattr("ui.Gui.save_settings", lambda _data: None)
    win = MainWindow()
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock()
    return win


def test_srt_drop_mode_dialog_shows_time_range_and_apply_timing_checkbox(qapp):
    dlg = SrtDropModeDialog(
        total_cues=5,
        matched_count=4,
        unmatched_count=1,
        existing_count=10,
        missing_in_range_count=1,
        missing_labels=["#4 (00:01:12)"],
        range_start_ms=65_000,
        range_end_ms=92_000,
        apply_timing=True,
    )
    try:
        assert "00:01:05" in dlg.layout().itemAt(0).widget().text()
        assert "00:01:32" in dlg.layout().itemAt(0).widget().text()
        assert "#4 (00:01:12)" in dlg.chk_prune_missing.text()
        assert dlg.chk_apply_timing.isChecked() is True
        assert dlg.get_apply_timing() is True
        assert dlg.get_choice() == ("merge", 0, True)

        dlg.rb_replace.setChecked(True)
        assert dlg.chk_apply_timing.isEnabled() is False
        assert dlg.chk_prune_missing.isEnabled() is False
        assert dlg.get_choice() == ("replace", 0, False)

        dlg.rb_text_only.setChecked(True)
        assert dlg.spin_text_only_start.isEnabled() is True
        dlg.rb_merge.setChecked(True)
        assert dlg.chk_apply_timing.isEnabled() is True
        dlg.chk_apply_timing.setChecked(False)
        assert dlg.get_apply_timing() is False
    finally:
        dlg.close()
        dlg.deleteLater()


def test_smart_merge_pass1a_overlap_matches_shifted_start_without_overwriting_next_batch(qapp, tmp_path, monkeypatch):
    win = _make_window(monkeypatch)
    try:
        win.sub_editor.all_segments = [
            {"id": "s1", "stt": "1", "start": "00:00:01,000", "end": "00:00:04,000", "start_ms": 1000, "end_ms": 4000, "text": "元の1", "original_text": ""},
            {"id": "s2", "stt": "2", "start": "00:00:05,000", "end": "00:00:08,000", "start_ms": 5000, "end_ms": 8000, "text": "元の2", "original_text": ""},
            {"id": "s3", "stt": "3", "start": "00:00:20,000", "end": "00:00:23,000", "start_ms": 20000, "end_ms": 23000, "text": "Đợt sau 3", "original_text": ""},
        ]

        # Cue 1 trims Start by +800ms (>500ms) but overlaps s1 [1800..4000] strongly (Pass 1A)
        # Cue 2 is newly inserted inside gap [10000..12000] -> must become new STT #3, NOT overwrite s3!
        srt_path = tmp_path / "batch.srt"
        srt_path.write_text(
            "1\n00:00:01,800 --> 00:00:04,000\nCâu 1 cắt đầu\n\n"
            "2\n00:00:05,000 --> 00:00:08,000\nCâu 2 khớp chuẩn\n\n"
            "3\n00:00:10,000 --> 00:00:12,000\nCâu mới chèn giữa\n",
            encoding="utf-8",
        )

        # Case 1: apply_timing=False -> Pass 1A updates text only for s1, keeps old timing, inserts gap cue before s3
        win.page_export.chk_batch_import_apply_timing.setChecked(False)
        win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True, drop_mode="merge")
        segs = win.sub_editor.all_segments
        assert len(segs) == 4
        assert [s["text"] for s in segs] == ["Câu 1 cắt đầu", "Câu 2 khớp chuẩn", "Câu mới chèn giữa", "Đợt sau 3"]
        assert segs[0]["start"] == "00:00:01,000"
        assert segs[3]["id"] == "s3"
        assert segs[3]["start"] == "00:00:20,000"

        # Atomic Undo restores exact 3 original segments
        assert win.undo_manager.undo() is True
        assert len(win.sub_editor.all_segments) == 3
        assert [s["text"] for s in win.sub_editor.all_segments] == ["元の1", "元の2", "Đợt sau 3"]

        # Case 2: apply_timing=True -> Pass 1A updates both text and timing for s1 AND still does NOT overwrite s3!
        win.page_export.chk_batch_import_apply_timing.setChecked(True)
        win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True, drop_mode="merge")
        segs2 = win.sub_editor.all_segments
        assert len(segs2) == 4
        assert segs2[0]["start"] == "00:00:01,800"
        assert segs2[0]["text"] == "Câu 1 cắt đầu"
        assert segs2[3]["text"] == "Đợt sau 3"
        assert segs2[3]["start"] == "00:00:20,000"

        assert win.undo_manager.undo() is True
        assert [s["text"] for s in win.sub_editor.all_segments] == ["元の1", "元の2", "Đợt sau 3"]
        assert win.undo_manager.redo() is True
        assert len(win.sub_editor.all_segments) == 4
    finally:
        win.close()
        win.deleteLater()


def test_smart_merge_edge_pruning_intersects_boundary_and_blocks_expanded_filename_spillover(qapp, tmp_path, monkeypatch):
    win = _make_window(monkeypatch)
    try:
        win.sub_editor.all_segments = [
            # Leftover boundary cue starting slightly before SRT range_start (900..1500 intersects 1200..8000)
            {"id": "edge", "stt": "1", "start": "00:00:00,900", "end": "00:00:01,500", "text": "Câu ma mép", "original_text": ""},
            {"id": "s2", "stt": "2", "start": "00:00:02,000", "end": "00:00:04,000", "text": "元の2", "original_text": ""},
            {"id": "s3", "stt": "3", "start": "00:00:05,000", "end": "00:00:08,000", "text": "元の3", "original_text": ""},
            # Next batch cue far away (>5s after range_end_ms=8000ms), even though filename says 1-5.srt
            {"id": "next1", "stt": "4", "start": "00:00:25,000", "end": "00:00:28,000", "text": "Đợt kế tiếp 4", "original_text": ""},
        ]

        # Filename is expanded (1-5.srt) covering #4's STT index, but SRT time range is only 1200..8000ms
        srt_path = tmp_path / "1-5.srt"
        srt_path.write_text(
            "1\n00:00:01,200 --> 00:00:01,300\nCâu mới ngắn mép\n\n"
            "2\n00:00:02,000 --> 00:00:04,000\nBản dịch 2\n\n"
            "3\n00:00:05,000 --> 00:00:08,000\nBản dịch 3\n",
            encoding="utf-8",
        )

        # Wait: cue 1 (1200..1300) shouldn't overlap edge (900..1500) enough (100/600=0.16 < 0.35),
        # wait cover = 100/100 = 1.0! So make cue 1 start at 2000ms (range 2000..8000) while edge (1500..2500)
        # overlaps range_start=2000ms without matching cue 1 (2000..4000, inter=500/2500=0.20, cover=500/1000=0.50).
        # Better: make edge 1800..2200 and cue 1 = 2100..4500 so inter=100, cover=100/400=0.25 (<0.45), diff=300? Wait <=500ms matches Pass 1B!
        # So put edge at 1000..2200 and cue 1 = 2100..4500 -> diff=1100ms (>500ms), inter=100ms, cover=100/1200=0.08 -> unmatched, yet intersects range [2100..8000]!
        win.sub_editor.all_segments[0]["start"] = "00:00:01,000"
        win.sub_editor.all_segments[0]["end"] = "00:00:02,200"
        srt_path.write_text(
            "1\n00:00:02,100 --> 00:00:04,500\nBản dịch 2\n\n"
            "2\n00:00:05,000 --> 00:00:08,000\nBản dịch 3\n",
            encoding="utf-8",
        )
        # Also make s2 start 2100..4500 so s2 matches cue 1 cleanly, leaving 'edge' (1000..2200) intersecting range [2100..8000]!
        win.sub_editor.all_segments[1]["start"] = "00:00:02,100"
        win.sub_editor.all_segments[1]["end"] = "00:00:04,500"

        captured_dialog_args = {}

        def _spy_choose(*, missing_labels=None, missing_in_range_count=0, **kwargs):
            captured_dialog_args["missing_labels"] = list(missing_labels or [])
            captured_dialog_args["missing_in_range_count"] = missing_in_range_count
            return ("merge", 0, True, False)

        with patch.object(win, "_choose_srt_drop_mode", side_effect=_spy_choose):
            win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True)

        assert captured_dialog_args["missing_in_range_count"] == 1
        assert captured_dialog_args["missing_labels"] == ["#1 (00:00:01)"]

        # 'edge' was pruned, while 'next1' (00:00:25) was NOT pruned despite filename 1-5.srt
        assert [s["text"] for s in win.sub_editor.all_segments] == ["Bản dịch 2", "Bản dịch 3", "Đợt kế tiếp 4"]

        # Undo restores pruned boundary segment
        assert win.undo_manager.undo() is True
        assert len(win.sub_editor.all_segments) == 4
        assert win.sub_editor.all_segments[0]["text"] == "Câu ma mép"
    finally:
        win.close()
        win.deleteLater()


def test_smart_merge_dialog_apply_timing_syncs_back_to_export_center_and_replace_text_only_support_undo(qapp, tmp_path, monkeypatch):
    win = _make_window(monkeypatch)
    try:
        win.sub_editor.all_segments = [
            {"id": "s1", "stt": "1", "start": "00:00:01,000", "end": "00:00:03,000", "text": "元の1", "original_text": ""},
            {"id": "s2", "stt": "2", "start": "00:00:05,000", "end": "00:00:07,000", "text": "元の2", "original_text": ""},
        ]
        assert win.page_export.chk_batch_import_apply_timing.isChecked() is False

        srt_path = tmp_path / "sync.srt"
        srt_path.write_text(
            "1\n00:00:01,200 --> 00:00:03,400\nDịch 1\n\n"
            "2\n00:00:05,300 --> 00:00:07,600\nDịch 2\n\n"
            "3\n00:00:09,000 --> 00:00:11,000\nCâu mới 3\n",
            encoding="utf-8",
        )

        # User toggles chk_apply_timing ON inside SrtDropModeDialog during drop -> updates timing AND syncs checkbox back!
        def _fake_dialog_exec(self_dlg):
            self_dlg.chk_apply_timing.setChecked(True)
            return QDialog.Accepted

        with patch.object(win, "isVisible", return_value=True), \
             patch.object(SrtDropModeDialog, "exec", _fake_dialog_exec):
            win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True)

        assert win.page_export.chk_batch_import_apply_timing.isChecked() is True
        assert win.sub_editor.all_segments[0]["start"] == "00:00:01,200"
        assert len(win.sub_editor.all_segments) == 3

        # test text_only Undo
        win._import_batch_translation_from_paths(
            [str(srt_path)],
            create_missing_timings=True,
            drop_mode="text_only",
            text_only_start_idx=0,
        )
        assert win.undo_manager.undo() is True
        assert win.sub_editor.all_segments[2]["text"] == "Câu mới 3"

        # test replace Undo
        win._import_batch_translation_from_paths(
            [str(srt_path)],
            create_missing_timings=True,
            drop_mode="replace",
        )
        assert win.undo_manager.undo() is True
        assert win.undo_manager.undo() is True
        assert [s["text"] for s in win.sub_editor.all_segments] == ["元の1", "元の2"]
    finally:
        win.close()
        win.deleteLater()


def test_drag_drop_srt_works_when_existing_segments_have_integer_start_end_from_parse_srt_content(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    win = _make_window(monkeypatch)
    try:
        base_srt = tmp_path / "base.srt"
        base_srt.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\n元の1\n\n"
            "2\n00:00:05,000 --> 00:00:07,000\n元の2\n",
            encoding="utf-8",
        )
        win.sub_editor.load_srt_file(str(base_srt))
        assert win.sub_editor.all_segments[0]["start"] == "00:00:01,000"
        assert win.sub_editor.all_segments[0]["start_ms"] == 1000
        assert win.sub_editor.all_segments[0]["end_ms"] == 3000

        # Also simulate legacy un-normalized integer start/end without start_ms/end_ms
        win.sub_editor.all_segments = [
            {"id": "raw-1", "stt": "1", "start": 1000, "end": 3000, "text": "元の1"},
            {"id": "raw-2", "stt": "2", "start": 5000, "end": 7000, "text": "元の2"},
        ]

        drop_srt = tmp_path / "drop_translated.srt"
        drop_srt.write_text(
            "1\n00:00:01,100 --> 00:00:03,000\nBản dịch 1\n\n"
            "2\n00:00:05,000 --> 00:00:07,000\nBản dịch 2\n\n"
            "3\n00:00:09,000 --> 00:00:11,000\nCâu chèn mới\n",
            encoding="utf-8",
        )
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(drop_srt))])

        handled = win.eventFilter(
            win.sub_editor.table,
            QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
        )
        assert handled is True
        assert [s["text"] for s in win.sub_editor.all_segments] == [
            "Bản dịch 1",
            "Bản dịch 2",
            "Câu chèn mới",
        ]

        assert win.undo_manager.undo() is True
        assert [s["text"] for s in win.sub_editor.all_segments] == ["元の1", "元の2"]

        win.dropEvent(
            QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        )
        assert [s["text"] for s in win.sub_editor.all_segments] == [
            "Bản dịch 1",
            "Bản dịch 2",
            "Câu chèn mới",
        ]
    finally:
        win.close()
        win.deleteLater()


def test_srt_drop_dialog_truncates_long_prune_list_and_timing_sync_handles_int_start(qapp):
    from ui.dialogs.timing_sync_dialog import TimingSyncDialog

    many_labels = [f"#{i} (00:0{i // 60}:{(i * 7) % 60:02d})" for i in range(1, 9)]
    dlg = SrtDropModeDialog(
        total_cues=4,
        matched_count=4,
        unmatched_count=0,
        existing_count=12,
        missing_in_range_count=8,
        missing_labels=many_labels,
        range_start_ms=1000,
        range_end_ms=60000,
    )
    try:
        assert "… (+4 câu)" in dlg.chk_prune_missing.text()
        assert many_labels[-1] not in dlg.chk_prune_missing.text()
        for lbl in many_labels:
            assert lbl in dlg.chk_prune_missing.toolTip()
    finally:
        dlg.close()
        dlg.deleteLater()

    sync_dlg = TimingSyncDialog(
        segments=[
            {"start": 1500, "end": 3000, "text": "A"},
            {"start": "4500", "end": "6000", "text": "B"},
        ],
        selected_indices=[],
    )
    try:
        assert sync_dlg._seg_start_ms(0) == 1500
        assert sync_dlg._seg_start_ms(1) == 4500
    finally:
        sync_dlg.close()
        sync_dlg.deleteLater()


def test_subeditor_live_edit_split_stream_pagination_and_import_ai_guard_preview_refresh(qapp, tmp_path, monkeypatch):
    win = _make_window(monkeypatch)
    try:
        win.sub_editor.group_size = 2
        win.sub_editor.load_canonical_segments(
            [
                {"id": "s1", "start_ms": 1000, "end_ms": 4000, "text": "Câu 1"},
                {"id": "s2", "start_ms": 5000, "end_ms": 7000, "text": "Câu 2"},
            ],
            "test.srt",
        )
        # on_timeline_live_edit updates start_ms/end_ms and trigger_split reads updated bounds
        win.sub_editor.on_timeline_live_edit([("s1", 1000, 6000)], "edge")
        assert win.sub_editor.all_segments[0]["start_ms"] == 1000
        assert win.sub_editor.all_segments[0]["end_ms"] == 6000
        win.sub_editor.trigger_split(5000)
        assert len(win.sub_editor.all_segments) == 3

        # upsert_streamed_segment navigates using group_size (not page_size)
        idx = win.sub_editor.upsert_streamed_segment(8000, 9500, "Streaming row")
        assert idx == 3
        assert win.sub_editor.current_page == 3 // 2

        srt_path = tmp_path / "refresh.srt"
        srt_path.write_text("1\n00:00:01,000 --> 00:00:05,000\nĐã nạp mới\n", encoding="utf-8")

        # Block import while AI process is running
        with patch.object(win, "_is_any_ai_process_running", return_value=True), \
             patch("ui.toast.Toast.show_warning") as mock_warn:
            assert win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True) == 0
            mock_warn.assert_called_once()

        # Refresh video_player subtitle preview after import (both with undo_manager and without)
        win.video_player = MagicMock()
        with patch.object(win, "_is_any_ai_process_running", return_value=False):
            count = win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True)
        assert count >= 1
        assert win.video_player.refresh_current_subtitle.called
        win.video_player.refresh_current_subtitle.reset_mock()
        win.undo_manager = None
        with patch.object(win, "_is_any_ai_process_running", return_value=False):
            win._import_batch_translation_from_paths([str(srt_path)], create_missing_timings=True, drop_mode="merge")
        win.video_player.refresh_current_subtitle.assert_called_once()
    finally:
        win.close()
        win.deleteLater()
