"""Phase 1 pure-Python unit tests for Preview Range Planner, Virtual Preview Playlist & Review State."""

from __future__ import annotations

import json
import os

import pytest

from core.review import (
    ISSUE_TAG_STYLE_ERROR,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    ReviewSessionState,
    ReviewStateStore,
    ReviewStatus,
    build_playlist_from_blocks,
    build_selected_mode_playlist,
    build_selected_mode_playlists,
    build_timeline_audit_turns,
    compute_segment_audio_hash,
    compute_segment_content_hash,
    compute_segment_visual_hash,
    distribute_adaptive_padding,
    find_uncovered_gaps,
    merge_intervals,
    total_interval_ms,
)


def _seg(sid: str, start_ms: int, end_ms: int, text: str = "Xin chào", *, stt: str = "1", preset: str = "normal"):
    return {
        "id": sid,
        "stt": stt,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "text": text,
        "original_text": "こんにちは",
        "style_preset": preset,
    }


# ---------------------------------------------------------------------------
# Adaptive Padding & Mode A (Selected Subtitles)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "left_gap,right_gap,budget,expected",
    [
        (6000, 1000, 4000, (3000, 1000)),
        (500, 8000, 4000, (500, 3500)),
        (100, 300, 4000, (100, 300)),
        (0, 9000, 5000, (0, 5000)),
        (9000, 0, 5000, (5000, 0)),
        (0, 0, 4000, (0, 0)),
        # Budget clamping to [1000, 5000]
        (5000, 5000, 200, (500, 500)),
        (5000, 5000, 9000, (2500, 2500)),
    ],
)
def test_adaptive_padding_distribution_table(left_gap, right_gap, budget, expected):
    assert distribute_adaptive_padding(left_gap, right_gap, budget) == expected


def test_mode_a_merges_close_selected_and_respects_unselected_and_nested_overlaps():
    segs = [
        _seg("s1", 1000, 2000, stt="1"),
        _seg("s2", 4000, 5000, stt="2"),   # gap 2s from s1 -> expanded s1/s2 merge
        _seg("s3", 5500, 6500, stt="3"),   # unselected neighbor, gap 500ms after s2
        _seg("s4", 20000, 25000, stt="4"), # outer overlapping sub
        _seg("s5", 21000, 23000, stt="5"), # nested strictly inside s4
    ]
    # Select non-consecutive IDs s1, s2, s5
    pl = build_selected_mode_playlist(segs, ["s1", "s2", "s5"], duration_ms=40000, budget_ms=4000)
    assert len(pl.blocks) == 2

    # Block 0: s1 [1000,2000] has L=1000, R=2000 -> pad (1000, 2000) -> [0, 4000]
    # s2 [4000,5000] has L=2000, R=500 -> pad (2000, 500) -> [2000, 5500]
    # Merged: [0, 5500] — does NOT bleed into unselected s3 [5500, 6500]!
    b0 = pl.blocks[0]
    assert (b0.source_start_ms, b0.source_end_ms) == (0, 5500)
    assert b0.selected_ids == ("s1", "s2")
    assert "s3" not in b0.context_ids

    # Block 1: s5 is nested inside s4 -> L=0, R=0 -> exact [21000, 23000], no timing mutation
    b1 = pl.blocks[1]
    assert (b1.source_start_ms, b1.source_end_ms) == (21000, 23000)
    assert b1.selected_ids == ("s5",)
    assert "s4" in b1.context_ids  # context subtitle still present for overlay


def test_mode_a_clamps_to_media_boundaries_and_chunks_long_playlists():
    segs = [_seg(f"id_{i}", i * 20_000 + 2_000, i * 20_000 + 4_000, stt=str(i + 1)) for i in range(6)]
    turns = build_selected_mode_playlists(
        segs,
        [s["id"] for s in segs],
        duration_ms=110_000,
        budget_ms=4000,
        max_turn_duration_ms=15_000,
    )
    assert len(turns) >= 2
    # Every selected ID appears in exactly one block across turns (no blocks dropped)
    seen_ids = [sid for t in turns for b in t.blocks for sid in b.selected_ids]
    assert seen_ids == [s["id"] for s in segs]
    for t in turns:
        for b in t.blocks:
            assert 0 <= b.source_start_ms < b.source_end_ms <= 110_000


def test_mode_a_gap_only_extra_range_and_zero_selected():
    segs = [_seg("s1", 10_000, 12_000)]
    pl = build_selected_mode_playlist(segs, [], duration_ms=30_000, extra_ranges=[(0, 9000)])
    assert len(pl.blocks) == 1
    assert (pl.blocks[0].source_start_ms, pl.blocks[0].source_end_ms) == (0, 9000)
    assert pl.blocks[0].selected_ids == ()


# ---------------------------------------------------------------------------
# Mode B (Full Timeline Audit)
# ---------------------------------------------------------------------------

def test_mode_b_covers_full_zero_to_duration_including_leading_trailing_and_zero_sub_turns():
    # Video 180s with only 1 subtitle in the middle [70s, 75s]
    segs = [_seg("mid", 70_000, 75_000)]
    turns = build_timeline_audit_turns(segs, duration_ms=180_000, target_ms=50_000, max_ms=60_000, overlap_ms=2_000)
    assert len(turns) >= 3

    # Core ranges must partition [0, 180_000] with ZERO overlap and ZERO gaps
    cores = [(t.core_start_ms, t.core_end_ms) for t in turns]
    assert cores[0][0] == 0
    assert cores[-1][1] == 180_000
    for i in range(len(cores) - 1):
        assert cores[i][1] == cores[i + 1][0]
    assert sum(e - s for s, e in cores) == 180_000

    # First turn [0..50s] has 0 subtitles and still exists (no fake subs)
    assert turns[0].blocks[0].context_ids == ()
    assert turns[0].blocks[0].selected_ids == ()
    # Playback block of middle turn extends by 2s overlap on both sides
    assert turns[1].blocks[0].source_start_ms == turns[1].core_start_ms - 2_000
    assert turns[1].blocks[0].source_end_ms == turns[1].core_end_ms + 2_000


def test_mode_b_handles_subtitle_longer_than_max_ms_with_boundary_warning():
    segs = [_seg("giant", 10_000, 140_000)]  # 130s subtitle > 60s max
    turns = build_timeline_audit_turns(segs, duration_ms=150_000, target_ms=50_000, max_ms=60_000, overlap_ms=2_000)
    assert len(turns) >= 3
    for t in turns:
        assert (t.core_end_ms - t.core_start_ms) <= 60_000
    assert any("giant" in t.blocks[0].boundary_warning_ids for t in turns)


def test_find_uncovered_gaps():
    segs = [_seg("a", 5_000, 8_000), _seg("b", 12_000, 15_000)]
    gaps = find_uncovered_gaps(segs, duration_ms=20_000, min_gap_ms=1_000)
    assert gaps == [(0, 5_000), (8_000, 12_000), (15_000, 20_000)]


# ---------------------------------------------------------------------------
# Virtual Preview Playlist Time Mapping & Discontinuity
# ---------------------------------------------------------------------------

def test_playlist_bidirectional_mapping_boundaries_and_discontinuity():
    pl = build_playlist_from_blocks(
        [
            {"source_start_ms": 1000, "source_end_ms": 4000, "selected_ids": ("a",)},
            {"source_start_ms": 10000, "source_end_ms": 15000, "selected_ids": ("b",)},
        ],
        source_duration_ms=20000,
    )
    assert pl.total_preview_ms == 8000
    assert pl.discontinuity_points_ms() == [3000]

    # Shared boundary 3000 belongs to NEXT block (block 1 -> source 10000)
    src, blk = pl.preview_to_source(3000)
    assert blk.block_index == 1
    assert src == 10000

    # Last frame at total_preview_ms=8000 -> terminal end of block 1 without IndexError
    src_end, blk_end = pl.preview_to_source(8000)
    assert blk_end.block_index == 1
    assert src_end == 15000

    # Reverse mapping inside block works; outside all blocks returns None (no auto-jump)
    assert pl.source_to_preview(2500)[0] == 1500
    assert pl.source_to_preview(7000) is None

    # Discontinuity checks prevent creating a subtitle across a jump
    assert pl.has_discontinuity_between_preview(2000, 4000) is True
    assert pl.has_discontinuity_between_preview(500, 2500) is False
    assert pl.validate_source_range_single_block(1500, 3500) is True
    assert pl.validate_source_range_single_block(3000, 11000) is False


# ---------------------------------------------------------------------------
# ReviewState: Hashes, Invalidation, Coverage Union, Atomic Persistence
# ---------------------------------------------------------------------------

def test_review_state_user_only_approval_hash_recheck_and_undo_policy():
    segs = [_seg("seg_a", 1000, 3000, "Câu gốc", stt="1", preset="normal")]
    state = ReviewSessionState(project_id="p1", source_fingerprint="fp1")

    # Playback preview never approves
    state.mark_previewed("seg_a")
    assert state.get_record("seg_a").status == ReviewStatus.PREVIEWED
    with pytest.raises(ValueError):
        state.set_segment_status("seg_a", ReviewStatus.APPROVED)

    style_v1 = {"font_name": "Arial", "font_size": 24, "font_color": "#FFFFFF"}
    placement_v1 = {"x": 0.5, "y": 0.9}
    anim_v1 = {"type": "fade", "in_ms": 150}

    full_h = compute_segment_content_hash(
        segs[0],
        resolved_style=style_v1,
        placement=placement_v1,
        animation_config=anim_v1,
        source_fingerprint="fp1",
    )
    audio_h = compute_segment_audio_hash(segs[0], source_fingerprint="fp1")
    visual_h = compute_segment_visual_hash(
        segs[0], resolved_style=style_v1, placement=placement_v1, animation_config=anim_v1
    )

    state.approve_segment(
        "seg_a",
        content_hash=full_h,
        audio_hash=audio_h,
        visual_hash=visual_h,
        start_ms=1000,
        end_ms=3000,
    )
    state.confirm_reviewed_range(0, 5000)
    assert state.get_record("seg_a").status == ReviewStatus.APPROVED

    # Renumbering STT does NOT lose state (keyed by stable ID)
    segs[0]["stt"] = "99"
    assert state.reconcile_with_segments(
        segs, resolve_style_fn=lambda _: style_v1, placement=placement_v1, animation_config=anim_v1
    ) == []
    assert state.get_record("seg_a").status == ReviewStatus.APPROVED

    # Global style change (preset unchanged) -> RECHECK, audio coverage preserved!
    style_v2 = {"font_name": "Arial", "font_size": 32, "font_color": "#FFFF00"}
    rechecked = state.reconcile_with_segments(
        segs, resolve_style_fn=lambda _: style_v2, placement=placement_v1, animation_config=anim_v1
    )
    assert rechecked == ["seg_a"]
    assert state.get_record("seg_a").status == ReviewStatus.RECHECK
    assert total_interval_ms(state.audio_reviewed_ranges) == 5000
    assert total_interval_ms(state.reviewed_ranges) == 3000  # [1000, 3000] invalidated visually

    # Undo back to style_v1 does NOT auto-upgrade RECHECK back to APPROVED!
    state.reconcile_with_segments(
        segs, resolve_style_fn=lambda _: style_v1, placement=placement_v1, animation_config=anim_v1
    )
    assert state.get_record("seg_a").status == ReviewStatus.RECHECK

    # Re-approve then edit text/timing -> invalidates both visual and audio coverage
    state.approve_segment(
        "seg_a",
        content_hash=full_h,
        audio_hash=audio_h,
        visual_hash=visual_h,
        start_ms=1000,
        end_ms=3000,
    )
    state.confirm_reviewed_range(0, 5000)
    segs[0]["text"] = "Câu đã sửa"
    segs[0]["end_ms"] = 3500
    rechecked2 = state.reconcile_with_segments(
        segs, resolve_style_fn=lambda _: style_v1, placement=placement_v1, animation_config=anim_v1
    )
    assert rechecked2 == ["seg_a"]
    assert state.get_record("seg_a").status == ReviewStatus.RECHECK
    assert state.reviewed_ranges == [(0, 1000), (3500, 5000)]
    assert state.audio_reviewed_ranges == [(0, 1000), (3500, 5000)]


def test_review_metrics_union_no_double_count_deleted_ids_and_zero_duration():
    state = ReviewSessionState(project_id="p1", source_fingerprint="fp1")
    segs = [_seg("s1", 0, 2000), _seg("s2", 3000, 5000)]
    state.approve_segment("s1", content_hash="h1")
    state.approve_segment("deleted_id", content_hash="h_old")
    # Confirm overlapping ranges -> must union without double counting
    skipped = state.confirm_reviewed_range(0, 5000)
    assert skipped == [(0, 5000)]  # nothing played yet -> warns about skipped range
    state.confirm_reviewed_range(3000, 8000)
    assert state.reviewed_ranges == [(0, 8000)]

    metrics = state.compute_metrics(segs, scope_duration_ms=10_000)
    assert metrics.total_subtitles == 2
    assert metrics.approved_count == 1  # deleted_id excluded
    assert metrics.approved_ratio == pytest.approx(0.5)
    assert metrics.reviewed_duration_ms == 8000
    assert metrics.coverage_ratio == pytest.approx(0.8)

    # Zero duration -> N/A (None)
    zero_metrics = state.compute_metrics([], scope_duration_ms=0)
    assert zero_metrics.approved_ratio is None
    assert zero_metrics.coverage_ratio is None


def test_review_state_store_atomic_missing_corrupt_identity_and_save_as(tmp_path):
    proj_dir = tmp_path / "demo.ai-subtitle"
    proj_dir.mkdir()

    # Sidecar path directly inside project_dir (no extra .ai-subtitle subfolder)
    expected_path = os.path.join(str(proj_dir), "review_state.json")
    assert ReviewStateStore.sidecar_path(str(proj_dir)) == expected_path

    # Missing file -> fresh PENDING state, no error
    res_missing = ReviewStateStore.load(str(proj_dir), expected_project_id="p1", expected_source_fingerprint="fp1")
    assert res_missing.loaded_from_disk is False
    assert res_missing.corrupt_error is None

    # Save & reload
    st = res_missing.state
    st.approve_segment("s1", content_hash="abc")
    st.add_missing_speech_issue(4000, 6000, note="Thiếu câu nhân vật B")
    st.confirm_reviewed_range(0, 10_000)
    ReviewStateStore.save(str(proj_dir), st)
    assert os.path.isfile(expected_path)

    res_ok = ReviewStateStore.load(str(proj_dir), expected_project_id="p1", expected_source_fingerprint="fp1")
    assert res_ok.loaded_from_disk is True
    assert res_ok.state.get_record("s1").status == ReviewStatus.APPROVED
    assert len(res_ok.state.missing_speech_issues) == 1
    assert res_ok.state.reviewed_ranges == [(0, 10_000)]

    # Source fingerprint mismatch -> does NOT leak progress
    res_mismatch = ReviewStateStore.load(str(proj_dir), expected_project_id="p1", expected_source_fingerprint="fp_OTHER")
    assert res_mismatch.loaded_from_disk is False
    assert res_mismatch.identity_mismatch_reason == "source_fingerprint_mismatch"
    assert res_mismatch.state.records == {}

    # Save As clone
    dest_dir = tmp_path / "demo_copy.ai-subtitle"
    dest_dir.mkdir()
    ReviewStateStore.copy_for_save_as(str(proj_dir), str(dest_dir), new_project_id="p2")
    res_copy = ReviewStateStore.load(str(dest_dir), expected_project_id="p2", expected_source_fingerprint="fp1")
    assert res_copy.loaded_from_disk is True
    assert res_copy.state.get_record("s1").status == ReviewStatus.APPROVED

    # Corrupt file -> preserved intact, error reported, NEVER marks approved
    with open(expected_path, "w", encoding="utf-8") as f:
        f.write("{corrupt json!!!")
    res_corrupt = ReviewStateStore.load(str(proj_dir), expected_project_id="p1", expected_source_fingerprint="fp1")
    assert res_corrupt.loaded_from_disk is False
    assert res_corrupt.corrupt_error is not None
    assert res_corrupt.state.records == {}
    assert os.path.exists(expected_path)
    assert open(expected_path, "r", encoding="utf-8").read() == "{corrupt json!!!"
