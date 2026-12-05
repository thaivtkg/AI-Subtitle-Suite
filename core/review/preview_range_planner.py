"""Smart Context & Adaptive Padding range planner for Subtitle Final Review V1.1.

Pure Python (no Qt dependency).
Implements:
- Adaptive padding (1,000–5,000 ms total budget per selected subtitle before merge, default 4,000 ms)
- Mode A (Selected Subtitles) with overlap/touch merging & optional turn chunking
- Mode B (Full Timeline Audit) covering [0, duration] (or explicit scope) with 50s target / 60s max / 2s overlap
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from core.review.preview_playlist import VirtualPreviewPlaylist, build_playlist_from_blocks

MIN_PADDING_BUDGET_MS = 1000
MAX_PADDING_BUDGET_MS = 5000
DEFAULT_PADDING_BUDGET_MS = 4000

DEFAULT_AUDIT_TARGET_MS = 50_000
DEFAULT_AUDIT_MAX_MS = 60_000
DEFAULT_AUDIT_OVERLAP_MS = 2_000


@dataclass(frozen=True)
class NormalizedSubtitle:
    segment_id: str
    stt: str
    start_ms: int
    end_ms: int
    text: str = ""
    original_text: str = ""
    style_preset: str = "normal"


def parse_time_to_ms(value) -> int:
    """Parse integer ms or SRT timecode 'HH:MM:SS,mmm' / 'HH:MM:SS.mmm' to int ms."""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(round(value)))
    txt = str(value).strip()
    if not txt:
        return 0
    if txt.isdigit():
        return max(0, int(txt))
    try:
        normalized = txt.replace(".", ",")
        if "," in normalized:
            hms, ms_part = normalized.split(",", 1)
            ms_val = int(ms_part[:3].ljust(3, "0"))
        else:
            hms = normalized
            ms_val = 0
        parts = hms.split(":")
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), int(parts[2])
            return max(0, h * 3600000 + m * 60000 + s * 1000 + ms_val)
        if len(parts) == 2:
            m, s = int(parts[0]), int(parts[1])
            return max(0, m * 60000 + s * 1000 + ms_val)
    except Exception:
        return 0
    return 0


def segment_stable_id(seg: dict, fallback_index: int = 0) -> str:
    """Extract stable segment identifier (dict['id'] preferred over stt)."""
    raw = seg.get("id")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    stt = seg.get("stt")
    if stt is not None and str(stt).strip():
        return f"stt:{str(stt).strip()}"
    return f"idx:{fallback_index}"


def normalize_segments(
    segments: Sequence[dict],
    *,
    duration_ms: Optional[int] = None,
) -> list[NormalizedSubtitle]:
    """Convert raw editor segment dicts into clamped valid NormalizedSubtitle entries."""
    dur = int(duration_ms) if duration_ms and duration_ms > 0 else None
    out: list[NormalizedSubtitle] = []
    for idx, seg in enumerate(segments or ()):
        if not isinstance(seg, dict):
            continue
        raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
        raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
        s = parse_time_to_ms(raw_s)
        e = parse_time_to_ms(raw_e)
        if dur is not None:
            s = max(0, min(s, dur))
            e = max(0, min(e, dur))
        else:
            s = max(0, s)
            e = max(0, e)
        if e <= s:
            continue
        out.append(
            NormalizedSubtitle(
                segment_id=segment_stable_id(seg, idx),
                stt=str(seg.get("stt", idx + 1)),
                start_ms=s,
                end_ms=e,
                text=str(seg.get("text", "") or ""),
                original_text=str(seg.get("original_text", "") or ""),
                style_preset=str(seg.get("style_preset", "normal") or "normal"),
            )
        )
    return out


def clamp_padding_budget(budget_ms: int) -> int:
    return max(MIN_PADDING_BUDGET_MS, min(MAX_PADDING_BUDGET_MS, int(budget_ms)))


def distribute_adaptive_padding(
    left_gap_ms: int,
    right_gap_ms: int,
    budget_ms: int = DEFAULT_PADDING_BUDGET_MS,
) -> tuple[int, int]:
    """Distribute total per-subtitle padding budget across available left/right gaps.

    Exact algorithm from Subtitle Final Review V1.1 Section 5:
    - Split budget evenly first (left gets budget // 2, right gets budget - budget // 2).
    - Redistribute leftover to whichever side still has spare gap capacity (left first, then right).
    - Never exceeds available gap on either side.
    """
    budget = clamp_padding_budget(budget_ms)
    left_gap = max(0, int(left_gap_ms))
    right_gap = max(0, int(right_gap_ms))

    left = min(left_gap, budget // 2)
    right = min(right_gap, budget - budget // 2)
    remaining = budget - left - right
    extra = min(max(0, left_gap - left), remaining)
    left += extra
    remaining -= extra
    right += min(max(0, right_gap - right), remaining)
    return int(left), int(right)


def compute_available_gaps(
    target_idx: int,
    all_subs: Sequence[NormalizedSubtitle],
    *,
    duration_ms: int = 0,
    fallback_right_ms: int = MAX_PADDING_BUDGET_MS,
) -> tuple[int, int]:
    """Compute true empty left/right gap capacities around all_subs[target_idx]
    using the coverage of ALL other valid subtitles on the source timeline.

    - If another subtitle overlaps/covers target.start_ms -> left_gap = 0.
    - If another subtitle overlaps/covers target.end_ms -> right_gap = 0.
    - Never expands into another subtitle to satisfy budget; never mutates subtitle timing.
    """
    target = all_subs[target_idx]
    s, e = target.start_ms, target.end_ms
    dur = int(duration_ms) if duration_ms and duration_ms > 0 else 0

    nearest_left_end = 0
    left_covered = False
    nearest_right_start = dur if dur > 0 else (e + max(fallback_right_ms, MAX_PADDING_BUDGET_MS))
    right_covered = False

    for idx, other in enumerate(all_subs):
        if idx == target_idx:
            continue
        os_, oe = other.start_ms, other.end_ms
        # Check if 'other' covers or touches target's left boundary s
        if os_ <= s < oe:
            left_covered = True
        elif oe <= s and oe > nearest_left_end:
            nearest_left_end = oe

        # Check if 'other' covers target's right boundary e
        if os_ < e <= oe:
            right_covered = True
        elif os_ >= e and os_ < nearest_right_start:
            nearest_right_start = os_

    left_gap = 0 if left_covered else max(0, s - nearest_left_end)
    right_gap = 0 if right_covered else max(0, nearest_right_start - e)
    return int(left_gap), int(right_gap)


def _merge_expanded_ranges(
    expanded: list[tuple[int, int, set[str]]],
) -> list[tuple[int, int, set[str]]]:
    """Sort and merge touching or overlapping [start, end) intervals."""
    if not expanded:
        return []
    expanded.sort(key=lambda item: (item[0], item[1]))
    merged: list[tuple[int, int, set[str]]] = []
    cur_s, cur_e, cur_ids = expanded[0][0], expanded[0][1], set(expanded[0][2])
    for s, e, ids in expanded[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
            cur_ids.update(ids)
        else:
            merged.append((cur_s, cur_e, cur_ids))
            cur_s, cur_e, cur_ids = s, e, set(ids)
    merged.append((cur_s, cur_e, cur_ids))
    return merged


def _context_ids_for_interval(
    start_ms: int, end_ms: int, all_subs: Sequence[NormalizedSubtitle]
) -> tuple[str, ...]:
    """Return IDs of all subtitles overlapping [start_ms, end_ms) in chronological order."""
    hits = [
        (sub.start_ms, sub.end_ms, sub.segment_id)
        for sub in all_subs
        if sub.start_ms < end_ms and sub.end_ms > start_ms
    ]
    hits.sort(key=lambda t: (t[0], t[1]))
    return tuple(item[2] for item in hits)


def build_selected_mode_playlists(
    segments: Sequence[dict],
    selected_ids: Iterable[str],
    *,
    duration_ms: int = 0,
    budget_ms: int = DEFAULT_PADDING_BUDGET_MS,
    extra_ranges: Sequence[tuple[int, int]] = (),
    max_turn_duration_ms: Optional[int] = None,
) -> list[VirtualPreviewPlaylist]:
    """Mode A: Build VirtualPreviewPlaylist(s) for selected subtitle IDs + optional extra gaps/ranges.

    - Preserves real subtitle timestamps; never creates fake subtitles.
    - Expands each selected subtitle using adaptive padding against ALL valid subtitles,
      then sorts & merges touching/overlapping blocks.
    - Optionally chunks long playlists into turns by max_turn_duration_ms without deleting any block.
    """
    dur = max(0, int(duration_ms or 0))
    all_subs = normalize_segments(segments, duration_ms=dur if dur > 0 else None)
    selected_set = {str(sid).strip() for sid in (selected_ids or ()) if str(sid).strip()}
    budget = clamp_padding_budget(budget_ms)

    expanded: list[tuple[int, int, set[str]]] = []
    for idx, sub in enumerate(all_subs):
        if sub.segment_id not in selected_set:
            continue
        l_gap, r_gap = compute_available_gaps(idx, all_subs, duration_ms=dur, fallback_right_ms=budget)
        pad_l, pad_r = distribute_adaptive_padding(l_gap, r_gap, budget)
        blk_s = max(0, sub.start_ms - pad_l)
        blk_e = sub.end_ms + pad_r
        if dur > 0:
            blk_s = min(blk_s, dur)
            blk_e = min(blk_e, dur)
        if blk_e > blk_s:
            expanded.append((blk_s, blk_e, {sub.segment_id}))

    for raw_s, raw_e in extra_ranges or ():
        s = max(0, int(raw_s))
        e = max(0, int(raw_e))
        if dur > 0:
            s = min(s, dur)
            e = min(e, dur)
        if e > s:
            expanded.append((s, e, set()))

    merged = _merge_expanded_ranges(expanded)
    if not merged:
        return [
            VirtualPreviewPlaylist(
                blocks=(),
                mode="selected",
                source_duration_ms=dur,
                turn_index=0,
                total_turns=1,
            )
        ]

    # Build raw block dicts in source chronological order
    id_order = {sub.segment_id: i for i, sub in enumerate(all_subs)}
    raw_blocks: list[dict] = []
    for s, e, sel_ids in merged:
        ordered_sel = tuple(sorted(sel_ids, key=lambda sid: id_order.get(sid, 10**9)))
        ctx_ids = _context_ids_for_interval(s, e, all_subs)
        raw_blocks.append(
            {
                "source_start_ms": s,
                "source_end_ms": e,
                "selected_ids": ordered_sel,
                "context_ids": ctx_ids,
                "core_start_ms": s,
                "core_end_ms": e,
                "boundary_warning_ids": (),
            }
        )

    if max_turn_duration_ms is None or max_turn_duration_ms <= 0:
        return [
            build_playlist_from_blocks(
                raw_blocks,
                mode="selected",
                source_duration_ms=dur,
                turn_index=0,
                total_turns=1,
            )
        ]

    # Partition blocks into turns without dropping any block
    turn_groups: list[list[dict]] = []
    cur_group: list[dict] = []
    cur_dur = 0
    for blk in raw_blocks:
        blk_dur = blk["source_end_ms"] - blk["source_start_ms"]
        if cur_group and cur_dur + blk_dur > max_turn_duration_ms:
            turn_groups.append(cur_group)
            cur_group = [blk]
            cur_dur = blk_dur
        else:
            cur_group.append(blk)
            cur_dur += blk_dur
    if cur_group:
        turn_groups.append(cur_group)

    total_turns = len(turn_groups)
    return [
        build_playlist_from_blocks(
            grp,
            mode="selected",
            source_duration_ms=dur,
            turn_index=t_idx,
            total_turns=total_turns,
        )
        for t_idx, grp in enumerate(turn_groups)
    ]


def build_selected_mode_playlist(
    segments: Sequence[dict],
    selected_ids: Iterable[str],
    *,
    duration_ms: int = 0,
    budget_ms: int = DEFAULT_PADDING_BUDGET_MS,
    extra_ranges: Sequence[tuple[int, int]] = (),
) -> VirtualPreviewPlaylist:
    """Convenience single-playlist builder for Mode A."""
    return build_selected_mode_playlists(
        segments,
        selected_ids,
        duration_ms=duration_ms,
        budget_ms=budget_ms,
        extra_ranges=extra_ranges,
        max_turn_duration_ms=None,
    )[0]


def _subs_crossing_cut(cut_ms: int, all_subs: Sequence[NormalizedSubtitle]) -> list[str]:
    """Return segment IDs strictly bisected by cut_ms (start_ms < cut_ms < end_ms)."""
    return [sub.segment_id for sub in all_subs if sub.start_ms < cut_ms < sub.end_ms]


def _choose_audit_cut_point(
    cursor_ms: int,
    scope_end_ms: int,
    all_subs: Sequence[NormalizedSubtitle],
    *,
    target_ms: int,
    max_ms: int,
) -> tuple[int, tuple[str, ...]]:
    """Choose next non-overlapping core cut point in (cursor_ms, min(scope_end_ms, cursor_ms + max_ms)].

    Prefers a clean boundary (no subtitle bisected) closest to cursor_ms + target_ms.
    Falls back to hard cut at cursor_ms + max_ms with boundary_warning_ids if no clean cut exists
    (e.g., a subtitle > 60s or tightly packed).
    """
    hard_end = min(scope_end_ms, cursor_ms + max_ms)
    if hard_end >= scope_end_ms:
        return scope_end_ms, tuple(_subs_crossing_cut(scope_end_ms, all_subs))

    ideal = min(scope_end_ms, cursor_ms + target_ms)
    if not _subs_crossing_cut(ideal, all_subs):
        return ideal, ()

    # Build candidate clean cut points in [min_cut, hard_end]:
    # subtitle endpoints + subtitle starts + ideal + hard_end
    min_cut = min(hard_end, cursor_ms + max(1000, target_ms // 2))
    candidates: set[int] = {hard_end}
    for sub in all_subs:
        if min_cut <= sub.end_ms <= hard_end:
            candidates.add(sub.end_ms)
        if min_cut <= sub.start_ms <= hard_end:
            candidates.add(sub.start_ms)

    clean = [c for c in candidates if c > cursor_ms and not _subs_crossing_cut(c, all_subs)]
    if clean:
        best = min(clean, key=lambda c: (abs(c - ideal), -c))
        return best, ()

    # No clean cut possible (e.g. single sub spans > max_ms) -> force split at hard_end with warning
    return hard_end, tuple(_subs_crossing_cut(hard_end, all_subs))


def build_timeline_audit_turns(
    segments: Sequence[dict],
    *,
    duration_ms: int,
    scope_start_ms: int = 0,
    scope_end_ms: Optional[int] = None,
    target_ms: int = DEFAULT_AUDIT_TARGET_MS,
    max_ms: int = DEFAULT_AUDIT_MAX_MS,
    overlap_ms: int = DEFAULT_AUDIT_OVERLAP_MS,
) -> list[VirtualPreviewPlaylist]:
    """Mode B: Full Timeline Audit turns covering [scope_start_ms, scope_end_ms].

    - Covers leading/trailing silence and zero-subtitle regions (never creates fake subs).
    - Core review ranges partition [scope_start_ms, scope_end_ms) with ZERO overlap so QC
      coverage never double-counts overlap.
    - Playback range includes overlap_ms context at boundaries (clamped to scope).
    """
    dur = max(0, int(duration_ms or 0))
    s_start = max(0, int(scope_start_ms or 0))
    s_end = dur if scope_end_ms is None else max(s_start, min(dur, int(scope_end_ms)) if dur > 0 else int(scope_end_ms))
    if s_end <= s_start:
        return [
            VirtualPreviewPlaylist(
                blocks=(),
                mode="timeline_audit",
                source_duration_ms=dur,
                turn_index=0,
                total_turns=1,
                core_start_ms=s_start,
                core_end_ms=s_end,
            )
        ]

    eff_max = max(5_000, int(max_ms))
    eff_target = max(1_000, min(eff_max, int(target_ms)))
    eff_overlap = max(0, min(eff_target // 2, int(overlap_ms)))
    all_subs = normalize_segments(segments, duration_ms=dur if dur > 0 else None)

    core_slices: list[tuple[int, int, tuple[str, ...]]] = []
    cursor = s_start
    prev_warnings: tuple[str, ...] = ()
    while cursor < s_end:
        next_cut, cut_warnings = _choose_audit_cut_point(
            cursor, s_end, all_subs, target_ms=eff_target, max_ms=eff_max
        )
        if next_cut <= cursor:
            next_cut = min(s_end, cursor + eff_max)
            cut_warnings = tuple(_subs_crossing_cut(next_cut, all_subs))
        combined_warnings = tuple(dict.fromkeys((*prev_warnings, *cut_warnings)))
        core_slices.append((cursor, next_cut, combined_warnings))
        prev_warnings = cut_warnings
        cursor = next_cut

    total_turns = len(core_slices)
    turns: list[VirtualPreviewPlaylist] = []
    for idx, (core_s, core_e, warn_ids) in enumerate(core_slices):
        play_s = max(s_start, core_s - eff_overlap) if idx > 0 else core_s
        play_e = min(s_end, core_e + eff_overlap) if idx < total_turns - 1 else core_e
        ctx_ids = _context_ids_for_interval(play_s, play_e, all_subs)
        core_ids = _context_ids_for_interval(core_s, core_e, all_subs)
        turns.append(
            build_playlist_from_blocks(
                [
                    {
                        "source_start_ms": play_s,
                        "source_end_ms": play_e,
                        "selected_ids": core_ids,
                        "context_ids": ctx_ids,
                        "core_start_ms": core_s,
                        "core_end_ms": core_e,
                        "boundary_warning_ids": warn_ids,
                    }
                ],
                mode="timeline_audit",
                source_duration_ms=dur,
                turn_index=idx,
                total_turns=total_turns,
                core_start_ms=core_s,
                core_end_ms=core_e,
            )
        )
    return turns


def find_uncovered_gaps(
    segments: Sequence[dict],
    *,
    duration_ms: int,
    min_gap_ms: int = 1000,
) -> list[tuple[int, int]]:
    """Find subtitle-free gaps >= min_gap_ms across [0, duration_ms] for user gap inspection."""
    dur = max(0, int(duration_ms or 0))
    if dur <= 0:
        return []
    all_subs = normalize_segments(segments, duration_ms=dur)
    if not all_subs:
        return [(0, dur)] if dur >= min_gap_ms else []

    intervals = sorted((sub.start_ms, sub.end_ms) for sub in all_subs)
    merged: list[tuple[int, int]] = []
    cs, ce = intervals[0]
    for s, e in intervals[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            merged.append((cs, ce))
            cs, ce = s, e
    merged.append((cs, ce))

    gaps: list[tuple[int, int]] = []
    cursor = 0
    for s, e in merged:
        if s - cursor >= min_gap_ms:
            gaps.append((cursor, s))
        cursor = max(cursor, e)
    if dur - cursor >= min_gap_ms:
        gaps.append((cursor, dur))
    return gaps


def find_turn_index_by_core_time(
    turns: Sequence[VirtualPreviewPlaylist],
    source_ms: int,
    *,
    duration_ms: int = 0,
) -> Optional[int]:
    """Resolve Mode B core turn index whose [core_start_ms, core_end_ms) owns source_ms.

    - Exact boundary source_ms == core_end_ms resolves to the LATER turn (because core intervals are
      half-open [start, end)), never randomly by playback overlap.
    - Terminal media-end seeks (source_ms == last.core_end_ms) resolve to the last turn only when
      valid within duration_ms.
    """
    if not turns:
        return None
    ts = int(source_ms)
    dur = max(0, int(duration_ms or 0))
    if ts < 0 or (dur > 0 and ts > dur):
        return None

    for idx, pl in enumerate(turns):
        c_s = getattr(pl, "core_start_ms", None)
        c_e = getattr(pl, "core_end_ms", None)
        if c_s is None or c_e is None:
            continue
        if int(c_s) <= ts < int(c_e):
            return idx

    last_idx = len(turns) - 1
    last_pl = turns[last_idx]
    last_s = getattr(last_pl, "core_start_ms", None)
    last_e = getattr(last_pl, "core_end_ms", None)
    if (
        last_s is not None
        and last_e is not None
        and int(last_e) > int(last_s)
        and ts == int(last_e)
        and (dur <= 0 or ts <= dur)
    ):
        return last_idx
    return None
