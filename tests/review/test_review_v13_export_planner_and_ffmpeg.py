"""Subtitle Final Review V1.3 Export Planner & Real-FFmpeg Sample-Marker Verification Tests (E01-E10)."""

from __future__ import annotations

import array
import json
import math
import os
import wave

import numpy as np
import pytest

from core.review.review_export_planner import (
    format_review_range_tag,
    plan_review_export,
)
from core.review.review_export_worker import execute_review_export, list_planned_review_output_paths
from core.runtime.runtime_paths import RuntimePaths
from ui.Gui import MainWindow


def _seg(stt: int, start_ms: int, end_ms: int, text: str | None = None, seg_id: str | None = None) -> dict:
    return {
        "id": seg_id if seg_id is not None else f"seg_{stt:05d}",
        "stt": str(stt),
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text if text is not None else f"Phụ đề #{stt}",
    }


def _track_1_to_12() -> list[dict]:
    # 12 non-overlapping segments spaced every 2000ms:
    # sub i spans [i*2000 - 1000, i*2000] (sub1=[1000,2000], sub2=[3000,4000], ...)
    return [_seg(i, i * 2000 - 1000, i * 2000) for i in range(1, 13)]


def test_e01_to_e05_true_neighbor_gap_run_rules():
    track = _track_1_to_12()

    # E01: single [5] -> gap 4->5 ONLY ([8000, 9000))
    p1 = plan_review_export(track, ["seg_00005"], duration_ms=30_000)
    assert p1.range_tag == "5"
    assert [(g.prev_stt, g.next_stt, g.start_ms, g.end_ms) for g in p1.gap_items] == [
        (4, 5, 8000, 9000)
    ]

    # E02: [1, 2, 3, 5] -> gaps 1->2, 2->3, 4->5 (NO 3->5!)
    p2 = plan_review_export(
        track, ["seg_00001", "seg_00002", "seg_00003", "seg_00005"], duration_ms=30_000
    )
    assert p2.range_tag == "1-3_5"
    assert [(g.prev_stt, g.next_stt, g.start_ms, g.end_ms) for g in p2.gap_items] == [
        (1, 2, 2000, 3000),
        (2, 3, 4000, 5000),
        (4, 5, 8000, 9000),
    ]
    assert [s.stt for s in p2.selected_items] == [1, 2, 3, 5]

    # E03: [5, 6, 9, 10] -> two multi-item runs -> 5->6 and 9->10 ONLY
    p3 = plan_review_export(
        track, ["seg_00005", "seg_00006", "seg_00009", "seg_00010"], duration_ms=30_000
    )
    assert p3.range_tag == "5-6_9-10"
    assert [(g.prev_stt, g.next_stt) for g in p3.gap_items] == [(5, 6), (9, 10)]

    # E04: [5, 8, 12] -> three singletons -> 4->5, 7->8, 11->12
    p4 = plan_review_export(track, ["seg_00005", "seg_00008", "seg_00012"], duration_ms=30_000)
    assert p4.range_tag == "5_8_12"
    assert [(g.prev_stt, g.next_stt) for g in p4.gap_items] == [(4, 5), (7, 8), (11, 12)]

    # E05: first segment alone [1] -> [0, Start1) when positive (0 -> 1000ms)
    p5 = plan_review_export(track, ["seg_00001"], duration_ms=30_000)
    assert [(g.prev_stt, g.next_stt, g.start_ms, g.end_ms) for g in p5.gap_items] == [
        (0, 1, 0, 1000)
    ]

    # Exact numeric example from V1.3 spec Section 4: total gap = 3000ms, total sub = 4000ms
    spec_segs = [
        _seg(1, 1000, 2000),
        _seg(2, 3000, 4000),
        _seg(3, 5000, 6000),
        _seg(4, 8000, 9000),
        _seg(5, 10000, 11000),
    ]
    pspec = plan_review_export(spec_segs, ["seg_00001", "seg_00002", "seg_00003", "seg_00005"], duration_ms=15000)
    assert [(g.start_ms, g.end_ms) for g in pspec.gap_items] == [(2000, 3000), (4000, 5000), (9000, 10000)]
    assert pspec.total_gap_duration_ms == 3000
    assert pspec.total_sub_duration_ms == 4000


def test_e06_zero_gap_overlap_nested_overlap_and_positive_1ms_kept():
    # Sub 1..2 touching (zero gap), Sub 3..4 overlapping, Sub 5..7 where unselected Sub 6 bridges [7000, 9500],
    # plus 1ms positive gap between Sub 8 and Sub 9.
    segs = [
        _seg(1, 100, 1000),
        _seg(2, 1000, 2000),  # 1->2 = 0ms -> skipped
        _seg(3, 2500, 4000),
        _seg(4, 3800, 5000),  # overlaps 3->4 -> skipped
        _seg(5, 6000, 7000),
        _seg(6, 7200, 9500),  # unselected subtitle inside 5->7 interval [7000, 10000)
        _seg(7, 10000, 11000),
        _seg(8, 12000, 13000),
        _seg(9, 13001, 14000),  # 1ms positive gap must be kept!
    ]
    # Note: because Sub 6 is at track pos 5 between Sub 5 (pos 4) and Sub 7 (pos 6),
    # selecting [5, 7] gives singleton run [7] whose true neighbor is Sub 6 ([9500, 10000)).
    plan = plan_review_export(segs, ["seg_00001", "seg_00002", "seg_00003", "seg_00004", "seg_00008", "seg_00009"], duration_ms=20000)
    # 1->2 is 0ms (skipped), 3->4 overlaps (skipped), 2->3 is positive 500ms, 8->9 is positive 1ms!
    assert [(g.prev_stt, g.next_stt, g.duration_ms) for g in plan.gap_items] == [
        (2, 3, 500),
        (8, 9, 1),
    ]
    assert len(plan.skipped_gaps) == 2

    # Explicit nested overlap test: Sub 1 ends 1000, Sub 2 sits across [800, 2500], Sub 3 starts 2000
    # After sorting by (start, end): Sub 2 [800, 2500], Sub 1 [100, 1000], Sub 3 [2000, 3000]
    nested = [
        _seg(1, 100, 1000),
        _seg(2, 2000, 3000),
        _seg(3, 800, 2500),  # overlaps interval [1000, 2000) completely!
    ]
    # Ordered positions: pos 0 = seg_1 [100,1000], pos 1 = seg_3 [800,2500], pos 2 = seg_2 [2000,3000]
    # Pair (seg_1, seg_3): e=800 <= s=1000 -> skipped; Pair (seg_3, seg_2): e=2000 <= s=2500 -> skipped!
    p_nest = plan_review_export(nested, ["seg_00001", "seg_00002", "seg_00003"], duration_ms=5000)
    assert p_nest.gap_items == ()


def test_e07_e08_non_contiguous_stt_duplicate_ids_invalid_ts_and_stale_fail_closed():
    # Non-contiguous displayed STTs (10, 25, 40) resolve by full-track timeline position!
    non_contig = [
        _seg(10, 1000, 2000, seg_id="a"),
        _seg(25, 3500, 4500, seg_id="b"),
        _seg(40, 6000, 7000, seg_id="c"),
    ]
    p = plan_review_export(non_contig, ["c"], duration_ms=10_000)
    assert [(g.prev_segment_id, g.next_segment_id, g.start_ms, g.end_ms) for g in p.gap_items] == [
        ("b", "c", 4500, 6000)
    ]

    # Empty selection fails closed
    with pytest.raises(ValueError):
        plan_review_export(non_contig, [], duration_ms=10_000)

    # Stale / nonexistent ID fails closed
    with pytest.raises(ValueError):
        plan_review_export(non_contig, ["missing_id"], duration_ms=10_000)

    # Duplicate IDs fail closed
    dup = [_seg(1, 0, 1000, seg_id="dup"), _seg(2, 2000, 3000, seg_id="dup")]
    with pytest.raises(ValueError):
        plan_review_export(dup, ["dup"], duration_ms=5000)

    # Invalid timestamp fails strictly (never coerced to 0)
    bad_ts = [{"id": "x", "stt": "1", "start": "not_a_ts", "end": "00:00:02,000", "text": "x"}]
    with pytest.raises(ValueError):
        plan_review_export(bad_ts, ["x"], duration_ms=5000)

    assert format_review_range_tag([1, 2, 3, 5]) == "1-3_5"


def test_e08_e09_real_ffmpeg_marker_audio_sub4_absent_and_exact_mapping(tmp_path):
    ffmpeg = RuntimePaths.get_ffmpeg_exe()
    if not ffmpeg or not os.path.exists(ffmpeg):
        pytest.skip("FFmpeg unavailable")

    # Synthesize 12-second 16kHz mono PCM WAV where every interval has a unique sine frequency:
    # Gap0 (0..1s): 200Hz | Sub1 (1..2s): 350Hz | Gap1->2 (2..3s): 500Hz | Sub2 (3..4s): 700Hz
    # Gap2->3 (4..5s): 900Hz | Sub3 (5..6s): 1100Hz | Gap3->4 (6..8s): 1300Hz
    # Sub4 (8..9s): 2400Hz [MUST NOT APPEAR IN ANY EXPORT!]
    # Gap4->5 (9..10s): 1550Hz | Sub5 (10..11s): 1850Hz | Tail (11..12s): 200Hz
    sr = 16_000
    total_samples = 12 * sr
    tones_hz = [
        (0, 1000, 200.0),
        (1000, 2000, 350.0),
        (2000, 3000, 500.0),
        (3000, 4000, 700.0),
        (4000, 5000, 900.0),
        (5000, 6000, 1100.0),
        (6000, 8000, 1300.0),
        (8000, 9000, 2400.0),   # UNSELECTED SUB 4
        (9000, 10000, 1550.0),
        (10000, 11000, 1850.0),
        (11000, 12000, 200.0),
    ]
    samples = array.array("h", [0] * total_samples)
    for s_ms, e_ms, hz in tones_hz:
        i0 = int(round(s_ms * sr / 1000.0))
        i1 = int(round(e_ms * sr / 1000.0))
        for i in range(i0, min(i1, total_samples)):
            samples[i] = int(round(16000.0 * math.sin(2.0 * math.pi * hz * (i / float(sr)))))

    src_wav = str(tmp_path / "fixture_markers.wav")
    with wave.open(src_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    import subprocess
    src_video = str(tmp_path / "fixture_markers.mkv")
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=12",
            "-f", "wav", "-i", src_wav,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", src_video,
        ],
        check=True,
    )

    segs = [
        _seg(1, 1000, 2000, text="Câu một"),
        _seg(2, 3000, 4000, text="Câu hai"),
        _seg(3, 5000, 6000, text="Câu ba"),
        _seg(4, 8000, 9000, text="CÂU BỐN BỊ LOẠI"),
        _seg(5, 10000, 11000, text="Câu năm"),
    ]
    plan = plan_review_export(segs, ["seg_00001", "seg_00002", "seg_00003", "seg_00005"], duration_ms=12_000)

    # Test E08 cancel cleanup leaves zero partial files in out_cancel
    cancel_dir = str(tmp_path / "out_cancel")
    res_cancel = execute_review_export(
        src_video,
        plan,
        cancel_dir,
        ffmpeg_exe=ffmpeg,
        is_cancelled=lambda: True,
    )
    assert res_cancel.cancelled is True
    assert not any(os.path.exists(p) for p in list_planned_review_output_paths(plan, cancel_dir))

    # Full real export of [1, 2, 3, 5]
    out_dir = str(tmp_path / "out_review")
    res = execute_review_export(
        src_video,
        plan,
        out_dir,
        audio_format="wav",
        export_sub_audio=True,
        include_srt=True,
        export_gaps=True,
        include_audio_relative_srt=True,
        sub_separator_ms=250,
        gap_separator_ms=400,
        source_identity={"project_id": "p1", "track_id": "t1"},
        ffmpeg_exe=ffmpeg,
    )
    assert res.cancelled is False
    assert os.path.basename(res.srt_path) == "review_1-3_5.srt"
    assert os.path.basename(res.sub_audio_path) == "review_1-3_5.wav"
    assert os.path.basename(res.sub_map_path) == "review_1-3_5_map.json"
    assert os.path.basename(res.gap_audio_path) == "gap_review_1-3_5.wav"
    assert os.path.basename(res.gap_map_path) == "gap_review_1-3_5_map.txt"

    srt_text = open(res.srt_path, encoding="utf-8").read()
    assert "Câu một" in srt_text and "Câu năm" in srt_text
    assert "CÂU BỐN BỊ LOẠI" not in srt_text

    sub_map = json.loads(open(res.sub_map_path, encoding="utf-8").read())
    assert [c["stt"] for c in sub_map["clips"]] == [1, 2, 3, 5]
    assert sub_map["requested_separator_ms"] == 250

    def _peak_hz_for_span(wav_file: str, start_ms: float, end_ms: float) -> float:
        with wave.open(wav_file, "rb") as wf:
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
        s0 = max(0, int(round((start_ms + 50.0) * rate / 1000.0)))
        s1 = min(len(arr), int(round((end_ms - 50.0) * rate / 1000.0)))
        chunk = arr[s0:s1]
        spec = np.abs(np.fft.rfft(chunk))
        freqs = np.fft.rfftfreq(len(chunk), d=1.0 / rate)
        return float(freqs[int(np.argmax(spec))])

    # Check every clip in review_1-3_5.wav matches expected marker frequency & NEVER 2400Hz (Sub 4)!
    expected_sub_hz = [350.0, 700.0, 1100.0, 1850.0]
    for clip, exp_hz in zip(sub_map["clips"], expected_sub_hz):
        peak = _peak_hz_for_span(res.sub_audio_path, clip["output_start_ms"], clip["output_end_ms"])
        assert abs(peak - exp_hz) <= 15.0, f"Clip {clip['stt']} expected {exp_hz}Hz, got {peak}Hz"
        assert abs(peak - 2400.0) > 200.0

    # Whole-file spectral energy check: Sub 4 (2400Hz) must be absent in BOTH review_1-3_5.wav and gap_review_1-3_5.wav
    for wav_out in (res.sub_audio_path, res.gap_audio_path):
        with wave.open(wav_out, "rb") as wf:
            rate = wf.getframerate()
            arr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float64)
        spec = np.abs(np.fft.rfft(arr))
        freqs = np.fft.rfftfreq(len(arr), d=1.0 / rate)
        sub4_mask = (freqs >= 2350.0) & (freqs <= 2450.0)
        assert float(np.max(spec[sub4_mask])) < 0.05 * float(np.max(spec))

    # Check gap audio matches 1->2 (500Hz), 2->3 (900Hz), 4->5 (1550Hz) and exact duration (3*1000 + 2*400 = 3800ms)
    expected_gap_hz = [500.0, 900.0, 1550.0]
    for g_entry, exp_hz in zip(res.gap_mappings, expected_gap_hz):
        peak = _peak_hz_for_span(res.gap_audio_path, g_entry["output_start_ms"], g_entry["output_end_ms"])
        assert abs(peak - exp_hz) <= 15.0
    with wave.open(res.gap_audio_path, "rb") as gwf:
        gap_total_ms = gwf.getnframes() * 1000.0 / float(gwf.getframerate())
    assert abs(gap_total_ms - 3800.0) <= 30.0


def test_e10_workspace_gap_collector_behavior_unchanged():
    # Old Workspace/Export Center handler semantics MUST remain untouched for existing callers
    records = [
        (1, 1000, 2000, "a", []),
        (2, 3000, 4000, "b", []),
        (3, 5000, 6000, "c", []),
        (5, 10000, 11000, "e", []),
    ]
    legacy_spans = MainWindow._collect_inter_segment_gap_spans(records)
    assert legacy_spans == [(1, 2, 2000, 3000), (2, 3, 4000, 5000), (3, 5, 6000, 10000)]
