import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from core.subtitle.timing_sync import (
    extract_speech_intervals_from_peaks,
    ripple_shift_to_playhead,
    shift_segments,
    snap_segments_to_speech,
    two_point_sync,
)


def _seg(idx: int, start: str, end: str, text: str) -> dict:
    from core.subtitle.subtitle_validator import SubtitleValidator

    return {
        "id": f"s{idx}",
        "stt": str(idx),
        "start": start,
        "end": end,
        "start_ms": SubtitleValidator._to_ms(start),
        "end_ms": SubtitleValidator._to_ms(end),
        "text": text,
        "original_text": "",
    }


def test_shift_segments_and_ripple_to_playhead_are_immutable_and_clamped():
    segs = [
        _seg(1, "00:00:01,000", "00:00:03,000", "Câu 1"),
        _seg(2, "00:00:05,000", "00:00:07,000", "Câu 2"),
        _seg(3, "00:00:09,000", "00:00:11,000", "Câu 3"),
    ]
    # Shift all by -1500ms -> seg 1 clamps start at 00:00:00,000 preserving 2s duration
    shifted, count = shift_segments(segs, -1500)
    assert count == 3
    assert segs[0]["start"] == "00:00:01,000"  # original untouched
    assert shifted[0]["start"] == "00:00:00,000"
    assert shifted[0]["end"] == "00:00:02,000"
    assert shifted[1]["start"] == "00:00:03,500"

    # Ripple shift from seg 2 (index 1) to playhead 00:00:08,250 (+3250ms)
    rippled, delta, r_count = ripple_shift_to_playhead(segs, 1, 8250)
    assert delta == 3250
    assert r_count == 2
    assert rippled[0]["start"] == "00:00:01,000"  # before anchor stays fixed
    assert rippled[1]["start"] == "00:00:08,250"
    assert rippled[1]["end"] == "00:00:10,250"
    assert rippled[2]["start"] == "00:00:12,250"
    assert rippled[2]["end"] == "00:00:14,250"


def test_two_point_sync_interpolates_linear_fps_drift():
    segs = [
        _seg(1, "00:00:10,000", "00:00:12,000", "Đầu"),
        _seg(2, "00:00:30,000", "00:00:32,000", "Giữa"),
        _seg(3, "00:00:50,000", "00:00:52,000", "Cuối"),
    ]
    # Anchor 1: 10s -> 12s (+2s); Anchor 3: 50s -> 56s (+6s) => scale = 44/40 = 1.1x
    # Midpoint 30s -> 12 + 20 * 1.1 = 34s
    synced, scale, count = two_point_sync(segs, 0, 12000, 2, 56000)
    assert abs(scale - 1.1) < 1e-6
    assert count == 3
    assert synced[0]["start_ms"] == 12000
    assert synced[1]["start_ms"] == 34000
    assert synced[2]["start_ms"] == 56000

    with pytest.raises(ValueError):
        two_point_sync(segs, 0, 20000, 2, 10000)


def test_extract_speech_intervals_and_snap_segments_respects_bounds_and_no_overlap():
    # Build synthetic 10s waveform (1000 bins = 10ms/bin) with 2 clear speech bursts:
    # burst 1: 1200..3100ms, burst 2: 3250..5000ms
    peaks = np.zeros((1000, 2), dtype=np.float32)
    peaks[120:310, 0] = -0.7
    peaks[120:310, 1] = 0.7
    peaks[325:500, 0] = -0.8
    peaks[325:500, 1] = 0.8

    intervals = extract_speech_intervals_from_peaks(peaks, duration_ms=10000, merge_gap_ms=80)
    assert len(intervals) == 2
    assert abs(intervals[0][0] - 1200) <= 20
    assert abs(intervals[0][1] - 3100) <= 20
    assert abs(intervals[1][0] - 3250) <= 20

    # Rough external SRT cues slightly off by ~200-300ms
    segs = [
        _seg(1, "00:00:01,000", "00:00:03,200", "Câu 1"),
        _seg(2, "00:00:03,400", "00:00:05,250", "Câu 2"),
        _seg(3, "00:00:08,000", "00:00:09,000", "Câu xa sóng âm"),
    ]
    snapped, count = snap_segments_to_speech(segs, intervals, max_shift_ms=400, min_gap_ms=20)
    assert count == 2
    assert abs(snapped[0]["start_ms"] - 1200) <= 20
    assert abs(snapped[0]["end_ms"] - 3100) <= 20
    assert abs(snapped[1]["start_ms"] - 3250) <= 20
    assert abs(snapped[1]["end_ms"] - 5000) <= 20
    # Must never overlap
    assert snapped[0]["end_ms"] + 20 <= snapped[1]["start_ms"]
    # Cue 3 is >400ms away from any speech -> untouched
    assert snapped[2]["start_ms"] == 8000


def test_timing_sync_dialog_and_srt_drop_mode_dialog_and_mainwindow_modes(qapp, tmp_path):
    from ui.dialogs.timing_sync_dialog import SrtDropModeDialog, TimingSyncDialog
    from ui.Gui import MainWindow

    segs = [
        _seg(1, "00:00:01,000", "00:00:03,000", "Gốc 1"),
        _seg(2, "00:00:05,000", "00:00:07,000", "Gốc 2"),
        _seg(3, "00:00:09,000", "00:00:11,000", "Gốc 3"),
    ]

    # 1. TimingSyncDialog: fill playhead delta -> selects from_selected & delta=+1500
    dlg = TimingSyncDialog(segments=segs, selected_indices=[1], playhead_ms=6500, has_waveform=True)
    dlg.btn_fill_playhead_delta.click()
    assert dlg.spin_shift_ms.value() == 1500
    assert dlg.cmb_shift_scope.currentData() == "from_selected"
    dlg._on_apply()
    assert dlg.result_payload["mode"] == "shift"
    assert dlg.result_payload["delta_ms"] == 1500
    dlg.close()

    # 2. SrtDropModeDialog choices (including missing_in_range prune checkbox pre-checked with #STT labels)
    drop_dlg = SrtDropModeDialog(
        total_cues=3,
        matched_count=1,
        unmatched_count=2,
        existing_count=5,
        missing_in_range_count=2,
        missing_labels=["#64", "#65"],
        range_start_ms=441_000,
        range_end_ms=572_000,
        default_start_row=2,
    )
    assert drop_dlg.chk_prune_missing.isHidden() is False
    assert "#64, #65" in drop_dlg.chk_prune_missing.text()
    assert drop_dlg.get_choice() == ("merge", 0, True)
    drop_dlg.chk_prune_missing.setChecked(False)
    assert drop_dlg.get_choice() == ("merge", 0, False)
    drop_dlg.rb_replace.setChecked(True)
    assert drop_dlg.get_choice() == ("replace", 0, False)
    drop_dlg.rb_text_only.setChecked(True)
    assert drop_dlg.spin_text_only_start.isEnabled() is True
    assert drop_dlg.get_choice() == ("text_only", 1, False)
    drop_dlg.close()

    # 3. MainWindow Ripple Shift via action (click/shortcut, no drag) + Replace & Text-only SRT drop modes
    win = MainWindow()
    try:
        win.project_service = MagicMock()
        win.project_service.current_project = MagicMock()
        win.sub_editor.all_segments = [dict(s) for s in segs]
        win.sub_editor.current_index = 1

        with patch.object(win, "_resolve_active_playhead_ms", return_value=6500), patch("ui.toast.Toast.show_success"):
            win._action_ripple_shift_to_playhead()
        assert win.sub_editor.all_segments[0]["start"] == "00:00:01,000"
        assert win.sub_editor.all_segments[1]["start"] == "00:00:06,500"
        assert win.sub_editor.all_segments[2]["start"] == "00:00:10,500"

        ext_srt = tmp_path / "external.srt"
        ext_srt.write_text(
            "1\n00:00:20,000 --> 00:00:22,000\nLời mới A\n\n"
            "2\n00:00:25,000 --> 00:00:27,000\nLời mới B\n",
            encoding="utf-8",
        )
        # text_only mode starting from row #2 (index 1): keeps existing timings, replaces text only!
        with patch("ui.toast.Toast.show_success"):
            count = win._import_batch_translation_from_paths(
                [str(ext_srt)],
                create_missing_timings=True,
                drop_mode="text_only",
                text_only_start_idx=1,
            )
        assert count == 2
        assert len(win.sub_editor.all_segments) == 3
        assert win.sub_editor.all_segments[1]["start"] == "00:00:06,500"
        assert win.sub_editor.all_segments[1]["text"] == "Lời mới A"
        assert win.sub_editor.all_segments[2]["text"] == "Lời mới B"

        # replace mode: replaces entire subtitle list with external SRT timings + text
        with patch("ui.toast.Toast.show_success"):
            count_r = win._import_batch_translation_from_paths(
                [str(ext_srt)],
                create_missing_timings=True,
                drop_mode="replace",
            )
        assert count_r == 2
        assert len(win.sub_editor.all_segments) == 2
        assert [s["start"] for s in win.sub_editor.all_segments] == ["00:00:20,000", "00:00:25,000"]
        assert [s["text"] for s in win.sub_editor.all_segments] == ["Lời mới A", "Lời mới B"]

        # 4. Prune missing cues strictly inside SRT range while keeping segments before & after untouched
        win.sub_editor.all_segments = [
            _seg(1, "00:00:01,000", "00:00:03,000", "Trước vùng"),
            _seg(2, "00:00:10,000", "00:00:12,000", "Đầu vùng"),
            _seg(3, "00:00:14,000", "00:00:16,000", "Câu rác 1"),
            _seg(4, "00:00:18,000", "00:00:20,000", "Giữa vùng"),
            _seg(5, "00:00:22,000", "00:00:24,000", "Câu rác 2"),
            _seg(6, "00:00:26,000", "00:00:28,000", "Cuối vùng"),
            _seg(7, "00:00:40,000", "00:00:42,000", "Sau vùng"),
        ]
        pruned_srt = tmp_path / "batch_pruned.srt"
        pruned_srt.write_text(
            "1\n00:00:10,000 --> 00:00:12,000\nĐầu vùng dịch\n\n"
            "2\n00:00:18,000 --> 00:00:20,000\nGiữa vùng dịch\n\n"
            "3\n00:00:26,000 --> 00:00:28,000\nCuối vùng dịch\n",
            encoding="utf-8",
        )
        # Verify _choose_srt_drop_mode IS invoked even when unmatched_count == 0 because missing_in_range_count == 2!
        with patch.object(win, "_choose_srt_drop_mode", return_value=("merge", 0, True)) as mock_choose, patch("ui.toast.Toast.show_success"):
            applied = win._import_batch_translation_from_paths([str(pruned_srt)], create_missing_timings=True)
        assert mock_choose.called
        assert mock_choose.call_args.kwargs["unmatched_count"] == 0
        assert mock_choose.call_args.kwargs["missing_in_range_count"] == 2
        assert applied == 5  # 3 updated + 2 deleted
        assert [s["stt"] for s in win.sub_editor.all_segments] == ["1", "2", "3", "4", "5"]
        assert [s["text"] for s in win.sub_editor.all_segments] == [
            "Trước vùng",
            "Đầu vùng dịch",
            "Giữa vùng dịch",
            "Cuối vùng dịch",
            "Sau vùng",
        ]

        # 5. Boundary safety: 0ms-adjacent neighbor (#100) before batch (#101-#102) must NOT be deleted;
        #    while explicit contiguous filename batch (merged_0002-0004_3segs_2.srt) still catches deleted edge #4.
        win.sub_editor.all_segments = [
            _seg(1, "00:13:12,034", "00:13:13,494", "Chị ơi!"),
            _seg(2, "00:13:13,494", "00:13:15,000", "Câu 2 gốc"),
            _seg(3, "00:13:15,500", "00:13:17,240", "Câu 3 gốc"),
            _seg(4, "00:13:17,290", "00:13:18,000", "Câu 4 cần xóa"),
            _seg(5, "00:13:18,000", "00:13:20,000", "Câu 5 sát mép sau"),
        ]
        # 5a. Plain SRT covering #2-#3 only: 0ms-adjacent #1 ("Chị ơi!") and #4/#5 must NOT be flagged as missing
        adjacent_srt = tmp_path / "batch_translated.srt"
        adjacent_srt.write_text(
            "1\n00:13:13,494 --> 00:13:15,000\nCâu 2 dịch\n\n"
            "2\n00:13:15,500 --> 00:13:17,240\nCâu 3 dịch\n",
            encoding="utf-8",
        )
        with patch.object(win, "_choose_srt_drop_mode", return_value=("merge", 0, True)) as mock_adj, patch("ui.toast.Toast.show_success"):
            applied_adj = win._import_batch_translation_from_paths([str(adjacent_srt)], create_missing_timings=True)
        assert not mock_adj.called
        assert applied_adj == 2
        assert [s["text"] for s in win.sub_editor.all_segments] == [
            "Chị ơi!", "Câu 2 dịch", "Câu 3 dịch", "Câu 4 cần xóa", "Câu 5 sát mép sau",
        ]

        # 5b. Explicit contiguous filename (merged_0002-0004_3segs_2.srt) catches deleted edge #4 while preserving 0ms #1 & #5
        edge_srt = tmp_path / "merged_0002-0004_3segs_2.srt"
        edge_srt.write_text(
            "2\n00:13:13,494 --> 00:13:15,000\nCâu 2 dịch v2\n\n"
            "3\n00:13:15,500 --> 00:13:17,240\nCâu 3 dịch v2\n",
            encoding="utf-8",
        )
        with patch.object(win, "_choose_srt_drop_mode", return_value=("merge", 0, True)) as mock_edge, patch("ui.toast.Toast.show_success"):
            applied_edge = win._import_batch_translation_from_paths([str(edge_srt)], create_missing_timings=True)
        assert mock_edge.called
        assert mock_edge.call_args.kwargs["missing_in_range_count"] == 1
        assert mock_edge.call_args.kwargs["missing_labels"] == ["#4"]
        assert applied_edge == 3  # 2 updated + 1 deleted (#4)
        assert [s["stt"] for s in win.sub_editor.all_segments] == ["1", "2", "3", "4"]
        assert [s["text"] for s in win.sub_editor.all_segments] == [
            "Chị ơi!", "Câu 2 dịch v2", "Câu 3 dịch v2", "Câu 5 sát mép sau",
        ]
    finally:
        win.close()


def test_default_asr_language_ja_and_persistence(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from core.asr.faster_whisper_service import FasterWhisperService
    from core.asr.generation_service import SubtitleGenerationService
    from core.project.project_state import TimingState
    from core.runtime.runtime_paths import RuntimePaths
    from ui.subtitle_generation_panel import SubtitleGenerationPanel

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(RuntimePaths, "get_settings_file", staticmethod(lambda: settings_file))

    mock_proj_service = MagicMock()
    mock_proj = MagicMock()
    mock_proj.state.timing = TimingState()  # language=None
    mock_proj.state.task_mode = "asr"
    mock_proj.state.dirty = False
    mock_proj_service.current_project = mock_proj

    gen_service = SubtitleGenerationService(FasterWhisperService(), mock_proj_service)
    panel = SubtitleGenerationPanel(gen_service)
    try:
        # Fresh launch defaults to "ja"
        assert panel.cmb_language.currentText() == "ja"

        # Project with language=None falls back to default "ja"
        panel.sync_timing_settings_from_project()
        assert panel.cmb_language.currentText() == "ja"

        # Project with explicit language ("ko") is honored without overwriting global default
        mock_proj.state.timing.language = "ko"
        panel.sync_timing_settings_from_project()
        assert panel.cmb_language.currentText() == "ko"

        # User changing language persists to settings.json and survives fresh panel creation
        panel.cmb_language.setCurrentText("vi")
        assert mock_proj.state.timing.language == "vi"

        panel2 = SubtitleGenerationPanel(gen_service)
        try:
            assert panel2.cmb_language.currentText() == "vi"
        finally:
            panel2.close()
    finally:
        panel.close()


def test_timeline_toolbar_contextual_visibility_and_width():
    from ui.Gui import MainWindow

    win = MainWindow()
    try:
        win.resize(1366, 768)
        tb = win.timeline_container.layout().itemAt(0).widget()

        # Idle (no selection, no overlap): selection & overlap controls hidden
        assert win._tl_nudge_group.isHidden()
        assert win.btn_timeline_batch_scan.isHidden()
        assert win.btn_timeline_batch_delete.isHidden()
        assert win.sub_editor.fix_overlap_btn.isHidden()
        assert win.btn_snap_overlap.isHidden()
        assert not win.btn_add_manual_timing.isHidden()
        assert not win.btn_timing_sync.isHidden()
        assert not win.sub_editor.save_draft_btn.isHidden()
        assert not win.sub_editor.save_btn.isHidden()

        # Select 1 segment: nudge + batch actions appear and fit comfortably within 1366px
        win.sub_editor.all_segments = [
            {"id": "s1", "start": "00:00:01,000", "end": "00:00:03,000", "text": "A"},
            {"id": "s2", "start": "00:00:04,000", "end": "00:00:06,000", "text": "B"},
        ]
        win.sub_editor.current_index = 0
        win.sub_editor.check_overlaps()
        win._update_timeline_batch_scan_button()
        assert not win._tl_nudge_group.isHidden()
        assert not win.btn_timeline_batch_scan.isHidden()
        assert not win.btn_timeline_batch_delete.isHidden()
        assert win.sub_editor.fix_overlap_btn.isHidden()
        assert tb.minimumSizeHint().width() <= 1300

        # Overlap detected: fix_overlap_btn shows; top btn_snap_overlap avoids duplication
        win.sub_editor.all_segments[0]["end"] = "00:00:05,000"
        win.sub_editor.check_overlaps()
        win._on_timeline_track_overlap_changed(1)
        assert not win.sub_editor.fix_overlap_btn.isHidden()
        assert win.btn_snap_overlap.isHidden()

        # Overlap resolved: fix_overlap_btn hides again
        win.sub_editor.all_segments[0]["end"] = "00:00:03,500"
        win.sub_editor.check_overlaps()
        win._on_timeline_track_overlap_changed(0)
        assert win.sub_editor.fix_overlap_btn.isHidden()
    finally:
        win.close()


def test_external_srt_drop_updates_batch_spinner_and_progress_recognition(tmp_path):
    """External SRT drop must update spin_batch_start and lbl_batch_progress accurately across:
    1) Re-merging Vietnamese SRT with multi-word proper nouns (no original_text self-poisoning),
    2) Merging an earlier fix batch when later rows are already translated (skips straight to untranslated),
    3) Dropping a raw untranslated Japanese SRT (starts at #1 instead of clamping to #N).
    """
    from unittest.mock import patch
    from ui.Gui import MainWindow

    def _seg(idx, start, end, text, orig=""):
        return {
            "id": f"seg_{idx}",
            "stt": str(idx),
            "start": start,
            "end": end,
            "text": text,
            "original_text": orig,
        }

    win = MainWindow()
    try:
        # Case 1: Re-dragging Vietnamese SRT containing 2..4-word proper nouns + stale self-identical original_text
        win.sub_editor.all_segments = [
            _seg(1, "00:00:01,000", "00:00:03,000", "Seikou Tenshi Wedding Rose…", orig=""),
            _seg(2, "00:00:04,000", "00:00:06,000", "Angel Blade!", orig="Angel Blade!"),
            _seg(3, "00:00:07,000", "00:00:09,000", "Wedding Rose Cutter!", orig=""),
            _seg(4, "00:00:10,000", "00:00:12,000", "Ngươi vẫn còn sức mạnh cỡ đó sao?!", orig=""),
        ]
        vi_full_srt = tmp_path / "vi_full.srt"
        vi_full_srt.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\nSeikou Tenshi Wedding Rose…\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nAngel Blade!\n\n"
            "3\n00:00:07,000 --> 00:00:09,000\nWedding Rose Cutter!\n\n"
            "4\n00:00:10,000 --> 00:00:12,000\nNgươi vẫn còn sức mạnh cỡ đó sao?!\n",
            encoding="utf-8",
        )
        with patch("ui.toast.Toast.show_success"):
            win._import_batch_translation_from_paths([str(vi_full_srt)], create_missing_timings=True)

        assert win.sub_editor.all_segments[1]["original_text"] == ""
        assert win.sub_editor.all_segments[2]["original_text"] == ""
        assert "Đã hoàn thành dịch toàn bộ (4/4 câu)" in win.page_export.lbl_batch_progress.text()
        assert win.page_export.spin_batch_start.value() == 4

        # Case 2: Earlier fix batch (#2-#3) when #1..#8 are already Vietnamese and #9..#10 are Japanese
        win.sub_editor.all_segments = [
            _seg(i, f"00:00:{i*3:02d},000", f"00:00:{i*3+2:02d},000", f"Câu đã dịch {i}" if i <= 8 else "どんな暗闇でも")
            for i in range(1, 11)
        ]
        fix_srt = tmp_path / "fix_2_3.srt"
        fix_srt.write_text(
            "1\n00:00:06,000 --> 00:00:08,000\nCâu đã sửa hai\n\n"
            "2\n00:00:09,000 --> 00:00:11,000\nCâu đã sửa ba\n",
            encoding="utf-8",
        )
        with patch("ui.toast.Toast.show_success"):
            win._import_batch_translation_from_paths([str(fix_srt)], create_missing_timings=True)

        assert win.page_export.spin_batch_start.value() == 9
        assert "Đã dịch 8/10 câu" in win.page_export.lbl_batch_progress.text()
        assert "Câu #9 đến #10" in win.page_export.lbl_batch_progress.text()

        # Case 3: Dropping a raw untranslated Japanese SRT (replace mode) -> starts at #1, not #N
        raw_jp_srt = tmp_path / "raw_jp.srt"
        raw_jp_srt.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\nこんにちは\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nありがとう\n\n"
            "3\n00:00:07,000 --> 00:00:09,000\nさようなら\n",
            encoding="utf-8",
        )
        with patch("ui.toast.Toast.show_success"):
            win._import_batch_translation_from_paths(
                [str(raw_jp_srt)],
                create_missing_timings=True,
                drop_mode="replace",
            )

        assert win.page_export.spin_batch_start.value() == 1
        assert "Đã dịch 0/3 câu" in win.page_export.lbl_batch_progress.text()
        assert "Câu #1 đến #3" in win.page_export.lbl_batch_progress.text()
    finally:
        win.close()


def test_timing_sync_multi_selection_editor_timeline_shift_undo_and_srt_drop_overflow(qapp, monkeypatch):
    from PySide6.QtCore import QItemSelectionModel, Qt
    from PySide6.QtWidgets import QDialog, QLabel
    from core.subtitle.timing_sync import _ms_to_srt_str
    from ui.dialogs.timing_sync_dialog import SrtDropModeDialog, TimingSyncDialog
    from ui.Gui import MainWindow

    segs_50 = [
        _seg(
            i,
            _ms_to_srt_str(i * 4000),
            _ms_to_srt_str(i * 4000 + 2000),
            f"Câu {i}",
        )
        for i in range(1, 51)
    ]

    # 0. Screenshot bug fix: SrtDropModeDialog with 185 missing labels truncates summary & stays compact
    labels_185 = [f"#{i} (00:{(i * 10) // 60:02d}:{(i * 10) % 60:02d})" for i in range(58, 243)]
    drop_dlg = SrtDropModeDialog(
        total_cues=10,
        matched_count=8,
        unmatched_count=2,
        existing_count=797,
        missing_in_range_count=len(labels_185),
        missing_labels=labels_185,
        range_start_ms=540_000,
        range_end_ms=1_782_000,
    )
    try:
        drop_dlg.adjustSize()
        summary_lbl = drop_dlg.layout().itemAt(0).widget()
        assert isinstance(summary_lbl, QLabel)
        assert "… (+181 câu)" in summary_lbl.text()
        assert labels_185[-1] not in summary_lbl.text()
        assert labels_185[-1] in summary_lbl.toolTip()
        assert drop_dlg.sizeHint().height() < 520
    finally:
        drop_dlg.close()

    win = MainWindow()
    try:
        win.project_service = MagicMock()
        win.project_service.current_project = MagicMock()
        win.sub_editor.load_canonical_segments([dict(s) for s in segs_50], "test_50.srt")
        win.sub_editor.group_size = 0
        win.sub_editor.render_page()

        # 1. Multi-select #1..#28 (indices 0..27) on SubEditor table -> _get_selected_editor_indices returns all 28
        table = win.sub_editor.table
        sel_model = table.selectionModel()
        sel_model.clearSelection()
        for r in range(28):
            sel_model.select(
                table.model().index(r, 0),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        qapp.processEvents()
        assert win.sub_editor.get_selected_source_indices() == list(range(28))
        assert win._get_selected_editor_indices() == list(range(28))

        # Also verify cross-page Shift+Click retains #1..#28 in selection_controller
        win.sub_editor.group_size = 20
        win.sub_editor.current_page = 0
        win.sub_editor.render_page()
        monkeypatch.setattr("ui.SubEditor.QApplication.keyboardModifiers", staticmethod(lambda: Qt.NoModifier))
        win.sub_editor._on_row_selected(0, 0)
        win.sub_editor.next_page()
        monkeypatch.setattr("ui.SubEditor.QApplication.keyboardModifiers", staticmethod(lambda: Qt.ShiftModifier))
        win.sub_editor._on_row_selected(7, 0)  # row 7 on page 2 == source index 27 (#28)
        assert win.selection_controller.selected_indices == list(range(28))
        assert win._get_selected_editor_indices() == list(range(28))

        # Verify TimingSyncDialog displays exact count & #STT range and preserves all indices in payload
        dlg = TimingSyncDialog(
            segments=win.sub_editor.all_segments,
            selected_indices=win._get_selected_editor_indices(),
            playhead_ms=0,
            has_waveform=False,
        )
        try:
            idx_sel = dlg.cmb_shift_scope.findData("selected")
            assert idx_sel >= 0
            assert "Chỉ các câu đang chọn (28 câu: #1–#28)" in dlg.cmb_shift_scope.itemText(idx_sel)
            dlg.cmb_shift_scope.setCurrentIndex(idx_sel)
            dlg.spin_shift_ms.setValue(-1132)
            dlg._on_apply()
            assert dlg.result_payload["selected_indices"] == list(range(28))
        finally:
            dlg.close()

        # 2. Non-contiguous multi-selection via Timeline (#1, #5, #12 -> [0, 4, 11])
        win.selection_controller.clear_selection()
        track = win.timeline_widget.container.track
        track.set_selection({"s1", "s5", "s12"})
        win.selection_controller.select_multiple([0, 4, 11], {"s1", "s5", "s12"})
        assert win._get_selected_editor_indices() == [0, 4, 11]
        dlg_sparse = TimingSyncDialog(
            segments=win.sub_editor.all_segments,
            selected_indices=win._get_selected_editor_indices(),
            playhead_ms=0,
            has_waveform=False,
        )
        try:
            idx_sel_s = dlg_sparse.cmb_shift_scope.findData("selected")
            assert "Chỉ các câu đang chọn (3 câu: #1, #5, #12)" in dlg_sparse.cmb_shift_scope.itemText(idx_sel_s)
            dlg_sparse.cmb_shift_scope.setCurrentIndex(idx_sel_s)
            dlg_sparse._on_apply()
            assert dlg_sparse.result_payload["selected_indices"] == [0, 4, 11]
        finally:
            dlg_sparse.close()

        # 3. Full _action_open_timing_sync_dialog shift -1132ms for #1..#28 out of 50 sentences
        win.sub_editor.group_size = 0
        win.sub_editor.render_page()
        sel_model.clearSelection()
        for r in range(28):
            sel_model.select(
                table.model().index(r, 0),
                QItemSelectionModel.Select | QItemSelectionModel.Rows,
            )
        qapp.processEvents()
        orig_bounds = [(s["start_ms"], s["end_ms"]) for s in win.sub_editor.all_segments]

        def _fake_timing_exec(dlg_self):
            idx_scope = dlg_self.cmb_shift_scope.findData("selected")
            assert idx_scope >= 0
            dlg_self.cmb_shift_scope.setCurrentIndex(idx_scope)
            dlg_self.spin_shift_ms.setValue(-1132)
            dlg_self._on_apply()
            return QDialog.Accepted

        with patch.object(TimingSyncDialog, "exec", _fake_timing_exec), patch("ui.toast.Toast.show_success"):
            win._action_open_timing_sync_dialog()

        # Sentences #1..#28 shifted by -1132ms; #29..#50 untouched
        for idx in range(28):
            assert win.sub_editor.all_segments[idx]["start_ms"] == orig_bounds[idx][0] - 1132
            assert win.sub_editor.all_segments[idx]["end_ms"] == orig_bounds[idx][1] - 1132
        for idx in range(28, 50):
            assert (win.sub_editor.all_segments[idx]["start_ms"], win.sub_editor.all_segments[idx]["end_ms"]) == orig_bounds[idx]

        # 4. Single Undo (Ctrl+Z) restores all 28 shifted segments cleanly
        assert win.undo_manager.undo() is True
        for idx in range(50):
            assert (win.sub_editor.all_segments[idx]["start_ms"], win.sub_editor.all_segments[idx]["end_ms"]) == orig_bounds[idx]
    finally:
        win.close()


def test_timing_sync_direction_toggle_negative_entry_playhead_and_live_preview(qapp):
    from PySide6.QtTest import QTest
    from core.subtitle.timing_sync import _ms_to_srt_str, shift_segments
    from ui.dialogs.timing_sync_dialog import TimingSyncDialog

    segs_36 = [
        _seg(
            i,
            _ms_to_srt_str(329_962 if i == 36 else i * 5000),
            _ms_to_srt_str((329_962 + 2000) if i == 36 else i * 5000 + 2000),
            f"Câu {i}",
        )
        for i in range(1, 37)
    ]

    # 1. Chọn "Kéo sớm (-)" + nhập 1132 -> delta_ms == -1132 & live preview giảm
    dlg1 = TimingSyncDialog(segments=segs_36, selected_indices=[35], playhead_ms=328_830)
    try:
        assert "Không đổi mốc thời gian (0 ms)" in dlg1.lbl_shift_preview.text()
        dlg1.btn_shift_early.click()
        dlg1.spin_shift_ms.setValue(1132)
        assert dlg1.btn_shift_early.isChecked() is True
        assert "00:05:29,962 → 00:05:28,830" in dlg1.lbl_shift_preview.text()
        assert "giảm 1.132 ms" in dlg1.lbl_shift_preview.text()
        dlg1._on_apply()
        assert dlg1.result_payload["delta_ms"] == -1132
    finally:
        dlg1.close()

    # 2. Chọn "Đẩy trễ (+)" + nhập 1132 -> delta_ms == +1132 & live preview tăng
    dlg2 = TimingSyncDialog(segments=segs_36, selected_indices=[35], playhead_ms=328_830)
    try:
        dlg2.btn_shift_late.click()
        dlg2.spin_shift_ms.setValue(1132)
        assert dlg2.btn_shift_late.isChecked() is True
        assert "00:05:29,962 → 00:05:31,094" in dlg2.lbl_shift_preview.text()
        assert "tăng 1.132 ms" in dlg2.lbl_shift_preview.text()
        dlg2._on_apply()
        assert dlg2.result_payload["delta_ms"] == 1132
    finally:
        dlg2.close()

    # 3. Gõ trực tiếp -1132 vào ô nhập (kể cả khi con trỏ nằm sau số 0 mặc định) -> tự chọn "Kéo sớm (-)" & delta_ms == -1132
    dlg3 = TimingSyncDialog(segments=segs_36, selected_indices=[35], playhead_ms=328_830)
    try:
        le = dlg3.spin_shift_ms.lineEdit()
        le.setCursorPosition(1)  # right after "0" in "0 ms"
        QTest.keyClicks(dlg3.spin_shift_ms, "-1132")
        qapp.processEvents()
        assert dlg3.spin_shift_ms.value() == -1132
        assert dlg3.btn_shift_early.isChecked() is True
        assert "00:05:29,962 → 00:05:28,830" in dlg3.lbl_shift_preview.text()
        dlg3._on_apply()
        assert dlg3.result_payload["delta_ms"] == -1132
    finally:
        dlg3.close()

    # 4. Bấm "Lấy độ lệch từ câu #36 → Kim Playhead" (329962 -> 328830) -> Kéo sớm (-), delta_ms == -1132, preview 00:05:29,962 → 00:05:28,830
    dlg4 = TimingSyncDialog(segments=segs_36, selected_indices=[35], playhead_ms=328_830)
    try:
        dlg4.btn_fill_playhead_delta.click()
        assert dlg4.btn_shift_early.isChecked() is True
        assert dlg4.spin_shift_ms.value() == -1132
        assert "00:05:29,962 → 00:05:28,830" in dlg4.lbl_shift_preview.text()
        dlg4._on_apply()
        assert dlg4.result_payload["delta_ms"] == -1132
    finally:
        dlg4.close()

    # 5. shift_segments với -1132 và +1132 giảm/tăng đúng 1132 ms
    early_segs, cnt_early = shift_segments(segs_36, -1132, indices=[35])
    assert cnt_early == 1
    assert early_segs[35]["start_ms"] == 329_962 - 1132
    assert early_segs[35]["end_ms"] == 331_962 - 1132

    late_segs, cnt_late = shift_segments(segs_36, 1132, indices=[35])
    assert cnt_late == 1
    assert late_segs[35]["start_ms"] == 329_962 + 1132
    assert late_segs[35]["end_ms"] == 331_962 + 1132

