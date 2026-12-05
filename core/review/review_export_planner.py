"""Pure-Python Export Planner for Subtitle Final Review V1.3 (Audio + SRT + True-Neighbor Gap).

Never touches Workspace's selected-only `_collect_inter_segment_gap_spans`.
Resolves selected segment IDs on the full active subtitle track, splits into contiguous
position runs, pairs adjacent neighbors for gaps (single run -> [prev -> item] or [0 -> Start],
multi-item run -> adjacent pairs inside run only), rejects ambiguous/duplicate IDs, and
guards against overlapping subtitles.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional, Sequence

from core.review.preview_range_planner import segment_stable_id
from core.review.review_state import (
    GapMarker,
    GapScopeItem,
    ReviewSessionState,
    ReviewStatus,
    merge_intervals,
    uncovered_subranges,
)

_TC_PATTERN = re.compile(r"^\s*(\d{1,3}):([0-5]?\d):([0-5]?\d)(?:[,.](\d{1,3}))?\s*$")
_TC_SHORT_PATTERN = re.compile(r"^\s*(\d{1,3}):([0-5]?\d)(?:[,.](\d{1,3}))?\s*$")


@dataclass(frozen=True)
class PlannedSubItem:
    segment_id: str
    stt: int
    raw_stt: str
    canonical_index: int
    track_position: int
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class PlannedGapItem:
    prev_segment_id: Optional[str]
    prev_stt: int
    next_segment_id: str
    next_stt: int
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)


@dataclass(frozen=True)
class SkippedGapItem:
    prev_segment_id: Optional[str]
    prev_stt: int
    next_segment_id: str
    next_stt: int
    start_ms: int
    end_ms: int
    reason: str


@dataclass(frozen=True)
class ReviewExportPlan:
    selected_items: tuple[PlannedSubItem, ...]
    gap_items: tuple[PlannedGapItem, ...]
    skipped_gaps: tuple[SkippedGapItem, ...]
    runs: tuple[tuple[int, ...], ...]
    range_tag: str
    total_sub_duration_ms: int
    total_gap_duration_ms: int


def _strict_parse_ms(raw) -> int:
    """Strictly parse integer/float ms or SRT timecode without silently returning 0 on garbage."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"Mốc thời gian không hợp lệ: {raw!r}")
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        if val < 0:
            raise ValueError(f"Mốc thời gian âm không hợp lệ: {raw!r}")
        return val
    txt = str(raw).strip()
    if not txt:
        raise ValueError("Mốc thời gian rỗng.")
    if txt.isdigit():
        return int(txt)

    m = _TC_PATTERN.match(txt)
    if m:
        h, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3))
        ms = int((m.group(4) or "0").ljust(3, "0")[:3])
        return h * 3_600_000 + mm * 60_000 + ss * 1000 + ms

    m2 = _TC_SHORT_PATTERN.match(txt)
    if m2:
        mm, ss = int(m2.group(1)), int(m2.group(2))
        ms = int((m2.group(3) or "0").ljust(3, "0")[:3])
        return mm * 60_000 + ss * 1000 + ms

    raise ValueError(f"Định dạng mốc thời gian không hợp lệ: {raw!r}")


def format_review_range_tag(stts: Sequence[int]) -> str:
    """Format ascending integers into compact run notation, e.g. [1,2,3,5] -> '1-3_5'."""
    unique_sorted = sorted({max(1, int(s)) for s in stts})
    if not unique_sorted:
        raise ValueError("Không có STT hợp lệ để tạo tên file Review.")
    parts: list[str] = []
    run_start = unique_sorted[0]
    run_end = unique_sorted[0]
    for val in unique_sorted[1:]:
        if val == run_end + 1:
            run_end = val
        else:
            parts.append(str(run_start) if run_start == run_end else f"{run_start}-{run_end}")
            run_start = run_end = val
    parts.append(str(run_start) if run_start == run_end else f"{run_start}-{run_end}")
    return "_".join(parts)


def split_consecutive_positions(indices: Sequence[int]) -> list[tuple[int, ...]]:
    """Split sorted unique integer track positions into maximal contiguous runs."""
    ordered = sorted({int(i) for i in indices})
    if not ordered:
        return []
    runs: list[tuple[int, ...]] = []
    cur = [ordered[0]]
    for pos in ordered[1:]:
        if pos == cur[-1] + 1:
            cur.append(pos)
        else:
            runs.append(tuple(cur))
            cur = [pos]
    runs.append(tuple(cur))
    return runs


def normalize_and_sort_strict(
    all_segments: Sequence[dict],
    *,
    duration_ms: int = 0,
) -> list[PlannedSubItem]:
    """Validate IDs and timestamps across the active track and return timeline-sorted entries."""
    if not all_segments:
        raise ValueError("Danh sách phụ đề trống.")
    dur = max(0, int(duration_ms or 0))

    seen_ids: set[str] = set()
    parsed: list[tuple[int, int, int, str, int, str, str]] = []
    for c_idx, seg in enumerate(all_segments):
        if not isinstance(seg, dict):
            raise ValueError(f"Phần tử phụ đề #{c_idx + 1} không hợp lệ.")
        sid = segment_stable_id(seg, c_idx)
        if sid in seen_ids:
            raise ValueError(f"Phát hiện ID phụ đề trùng lặp ({sid!r}) — từ chối xuất để tránh xuất nhầm.")
        seen_ids.add(sid)

        raw_s = seg["start_ms"] if seg.get("start_ms") is not None else seg.get("start")
        raw_e = seg["end_ms"] if seg.get("end_ms") is not None else seg.get("end")
        s_ms = _strict_parse_ms(raw_s)
        e_ms = _strict_parse_ms(raw_e)
        if dur > 0:
            if s_ms >= dur:
                raise ValueError(f"Phụ đề {sid} có mốc bắt đầu ({s_ms}ms) vượt ngoài thời lượng ({dur}ms).")
            if e_ms > dur:
                e_ms = dur
        if e_ms <= s_ms:
            raise ValueError(f"Phụ đề {sid} có thời lượng không hợp lệ ({s_ms}ms -> {e_ms}ms).")

        raw_stt = str(seg.get("stt", c_idx + 1) or (c_idx + 1)).strip()
        try:
            stt_num = max(1, int(raw_stt))
        except (TypeError, ValueError):
            stt_num = c_idx + 1
        text = str(seg.get("text", "") or "")
        parsed.append((s_ms, e_ms, c_idx, sid, stt_num, raw_stt, text))

    parsed.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [
        PlannedSubItem(
            segment_id=sid,
            stt=stt_num,
            raw_stt=raw_stt,
            canonical_index=c_idx,
            track_position=pos,
            start_ms=s_ms,
            end_ms=e_ms,
            text=text,
        )
        for pos, (s_ms, e_ms, c_idx, sid, stt_num, raw_stt, text) in enumerate(parsed)
    ]


def plan_review_export(
    all_segments: Sequence[dict],
    selected_ids: Sequence[str],
    *,
    duration_ms: int = 0,
) -> ReviewExportPlan:
    """Compute a deterministic Review export plan (subs + true-neighbor gaps) on the full track."""
    req_ids = [str(sid).strip() for sid in (selected_ids or ()) if str(sid).strip()]
    if not req_ids:
        raise ValueError("Chưa chọn phụ đề nào để xuất.")

    ordered = normalize_and_sort_strict(all_segments, duration_ms=duration_ms)
    pos_by_id = {item.segment_id: item.track_position for item in ordered}

    unique_positions: list[int] = []
    seen_pos: set[int] = set()
    missing_ids: list[str] = []
    for sid in req_ids:
        pos = pos_by_id.get(sid)
        if pos is None:
            missing_ids.append(sid)
        elif pos not in seen_pos:
            seen_pos.add(pos)
            unique_positions.append(pos)
    if missing_ids:
        raise ValueError(
            f"Một số câu đã chọn không còn tồn tại trong track hiện tại: {', '.join(missing_ids[:5])}"
        )

    unique_positions.sort()
    selected_items = tuple(ordered[pos] for pos in unique_positions)
    runs = tuple(split_consecutive_positions(unique_positions))

    gap_items: list[PlannedGapItem] = []
    skipped_gaps: list[SkippedGapItem] = []
    seen_intervals: set[tuple[int, int]] = set()

    for run in runs:
        if len(run) == 1:
            pairs = [(run[0] - 1, run[0])]
        else:
            pairs = list(zip(run, run[1:]))

        for a, b in pairs:
            next_item = ordered[b]
            prev_item = ordered[a] if a >= 0 else None
            s_ms = prev_item.end_ms if prev_item is not None else 0
            e_ms = next_item.start_ms
            prev_id = prev_item.segment_id if prev_item is not None else None
            prev_stt = prev_item.stt if prev_item is not None else 0

            if e_ms <= s_ms:
                skipped_gaps.append(
                    SkippedGapItem(
                        prev_segment_id=prev_id,
                        prev_stt=prev_stt,
                        next_segment_id=next_item.segment_id,
                        next_stt=next_item.stt,
                        start_ms=s_ms,
                        end_ms=e_ms,
                        reason="Nối sát hoặc chồng lấn",
                    )
                )
                continue

            blocking = next(
                (
                    other
                    for other in ordered
                    if other.start_ms < e_ms and other.end_ms > s_ms
                ),
                None,
            )
            if blocking is not None:
                skipped_gaps.append(
                    SkippedGapItem(
                        prev_segment_id=prev_id,
                        prev_stt=prev_stt,
                        next_segment_id=next_item.segment_id,
                        next_stt=next_item.stt,
                        start_ms=s_ms,
                        end_ms=e_ms,
                        reason=f"Có phụ đề #{blocking.stt} phủ khoảng trống",
                    )
                )
                continue

            iv = (s_ms, e_ms)
            if iv in seen_intervals:
                continue
            seen_intervals.add(iv)
            gap_items.append(
                PlannedGapItem(
                    prev_segment_id=prev_id,
                    prev_stt=prev_stt,
                    next_segment_id=next_item.segment_id,
                    next_stt=next_item.stt,
                    start_ms=s_ms,
                    end_ms=e_ms,
                )
            )

    range_tag = format_review_range_tag([item.stt for item in selected_items])
    total_sub_ms = sum(max(0, item.end_ms - item.start_ms) for item in selected_items)
    total_gap_ms = sum(g.duration_ms for g in gap_items)
    return ReviewExportPlan(
        selected_items=selected_items,
        gap_items=tuple(gap_items),
        skipped_gaps=tuple(skipped_gaps),
        runs=runs,
        range_tag=range_tag,
        total_sub_duration_ms=total_sub_ms,
        total_gap_duration_ms=total_gap_ms,
    )


# ---------------------------------------------------------------------------
# Subtitle Final Review V1.5: True-Neighbor Gap Audit & Smart Export Planner
# ---------------------------------------------------------------------------

MIN_GAP_AUDIT_MS = 500


ELIGIBLE_SMART_EXPORT_SUB_STATUSES = frozenset(
    {
        ReviewStatus.NEEDS_FIX,
        ReviewStatus.MISSING_SPEECH,
        ReviewStatus.RECHECK,
    }
)


@dataclass(frozen=True)
class SmartExportSubItem:
    segment_id: str
    stt: int
    start_ms: int
    end_ms: int
    text: str
    status: str
    issue_tags: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class SmartExportMarkerItem:
    marker_id: str
    gap_id: str
    left_stt: Optional[int]
    right_stt: Optional[int]
    start_ms: int
    end_ms: int
    qc_tag: str
    note: str
    region_kind: str = "gap"

    @property
    def duration_ms(self) -> int:
        return max(0, int(self.end_ms) - int(self.start_ms))


@dataclass(frozen=True)
class SmartReviewExportPlan:
    sub_items: tuple[SmartExportSubItem, ...]
    marker_items: tuple[SmartExportMarkerItem, ...]
    file_tag: str
    total_sub_duration_ms: int
    total_gap_duration_ms: int
    recommend_map: bool
    excluded_sub_count: int = 0
    excluded_marker_count: int = 0
    clean_gap_count: int = 0
    include_all_session: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.sub_items and not self.marker_items


def build_gap_audit_scope(
    all_segments: Sequence[dict],
    selected_ids: Sequence[str],
    *,
    duration_ms: int = 0,
    source_fingerprint: str = "",
    approved_segment_ids: Optional[Sequence[str]] = None,
) -> list[GapScopeItem]:
    """Compute true-neighbor Gap Audit windows on the full active track with overlap subtraction (T07-T12)."""
    req_ids = [str(sid).strip() for sid in (selected_ids or ()) if str(sid).strip()]
    if not req_ids or not all_segments:
        return []

    ordered = normalize_and_sort_strict(all_segments, duration_ms=duration_ms)
    pos_by_id = {item.segment_id: item.track_position for item in ordered}
    positions = sorted({pos_by_id[sid] for sid in req_ids if sid in pos_by_id})
    if not positions:
        return []

    dur = max(0, int(duration_ms or 0))
    all_sub_intervals = merge_intervals((item.start_ms, item.end_ms) for item in ordered if item.end_ms > item.start_ms)
    runs = split_consecutive_positions(positions)
    approved_set = {str(sid).strip() for sid in (approved_segment_ids or ()) if str(sid).strip()}

    raw_windows: list[tuple[int, int, Optional[PlannedSubItem], PlannedSubItem, int, int]] = []
    seen_fragments: set[tuple[int, int]] = set()

    for run in runs:
        if len(run) == 1:
            pairs = [(run[0] - 1, run[0])]
        else:
            pairs = list(zip(run, run[1:]))
            prev_pos = run[0] - 1
            if prev_pos >= 0 and ordered[prev_pos].segment_id in approved_set:
                pairs.insert(0, (prev_pos, run[0]))

        for a, b in pairs:
            right_item = ordered[b]
            left_item = ordered[a] if a >= 0 else None
            raw_s = left_item.end_ms if left_item is not None else 0
            raw_e = right_item.start_ms
            bound_left = raw_s
            bound_right = raw_e

            clamped_s = max(0, raw_s)
            clamped_e = min(dur, raw_e) if dur > 0 else raw_e
            if clamped_e <= clamped_s:
                continue

            # Subtract union of ALL subtitle intervals so overlapping abnormal subs never leak into gaps (T11)
            for frag_s, frag_e in uncovered_subranges(clamped_s, clamped_e, all_sub_intervals):
                if frag_e - frag_s < MIN_GAP_AUDIT_MS or (frag_s, frag_e) in seen_fragments:
                    continue
                seen_fragments.add((frag_s, frag_e))
                raw_windows.append((frag_s, frag_e, left_item, right_item, bound_left, bound_right))

    raw_windows.sort(key=lambda w: (w[0], w[1]))
    out: list[GapScopeItem] = []
    for idx, (frag_s, frag_e, left_item, right_item, bound_left, bound_right) in enumerate(raw_windows, start=1):
        out.append(
            GapScopeItem(
                gap_id=f"G{idx:02d}",
                left_segment_id=left_item.segment_id if left_item is not None else None,
                right_segment_id=right_item.segment_id,
                left_stt=left_item.stt if left_item is not None else 0,
                right_stt=right_item.stt,
                start_ms=frag_s,
                end_ms=frag_e,
                status="unheard",
                source_fingerprint=str(source_fingerprint or ""),
                left_bound_ms=bound_left,
                right_bound_ms=bound_right,
            )
        )
    return out


def build_audio_audit_scope(all_segments: Sequence[dict], selected_ids: Sequence[str], *,
                            duration_ms: int = 0, source_fingerprint: str = "",
                            approved_segment_ids: Optional[Sequence[str]] = None,
                            scope_kind: str = "gap") -> list[GapScopeItem]:
    """Exact source windows; only actual gaps are subject to the 500ms minimum."""
    if scope_kind not in ("gap", "sub_audio", "both"):
        raise ValueError("Invalid audio audit scope")
    result = build_gap_audit_scope(all_segments, selected_ids, duration_ms=duration_ms,
                                  source_fingerprint=source_fingerprint,
                                  approved_segment_ids=approved_segment_ids) if scope_kind != "sub_audio" else []
    if scope_kind != "gap":
        wanted = set(selected_ids or ())
        for item in normalize_and_sort_strict(all_segments, duration_ms=duration_ms):
            if item.segment_id not in wanted or item.end_ms <= item.start_ms:
                continue
            result.append(GapScopeItem(gap_id=f"S{item.stt}", right_segment_id=item.segment_id,
                                      right_stt=item.stt, start_ms=item.start_ms, end_ms=item.end_ms,
                                      source_fingerprint=source_fingerprint, region_kind="sub_audio"))
    return sorted(result, key=lambda g: (g.start_ms, g.end_ms, g.region_kind))


def plan_smart_review_export(
    all_segments: Sequence[dict],
    review_state: ReviewSessionState,
    *,
    sub_scope_ids: Sequence[str] = (),
    include_all_session: bool = False,
    duration_ms: int = 0,
    map_duration_threshold_ms: int = 15_000,
) -> SmartReviewExportPlan:
    """Selected scope includes explicitly selected non-approved context; session scope stays error-only. Only valid flagged gap markers are exported."""
    ordered = normalize_and_sort_strict(all_segments, duration_ms=duration_ms) if all_segments else []
    item_by_id = {item.segment_id: item for item in ordered}

    rs = review_state.review_session
    if include_all_session:
        if rs.mode == "timeline_audit" and not rs.scope_ids:
            candidate_sub_ids = [item.segment_id for item in ordered]
        else:
            base_ids = rs.scope_ids or [item.segment_id for item in ordered]
            cand_set = set(base_ids)
            candidate_sub_ids = [item.segment_id for item in ordered if item.segment_id in cand_set]
    else:
        req_set = {str(s).strip() for s in (sub_scope_ids or ()) if str(s).strip()}
        candidate_sub_ids = [item.segment_id for item in ordered if item.segment_id in req_set]

    sub_items: list[SmartExportSubItem] = []
    excluded_sub_count = 0
    for sid in candidate_sub_ids:
        item = item_by_id.get(sid)
        if item is None:
            continue
        rec = review_state.records.get(sid)
        status = rec.status if rec is not None else ReviewStatus.PENDING
        if status not in ELIGIBLE_SMART_EXPORT_SUB_STATUSES and not (
            not include_all_session and status in (ReviewStatus.PENDING, ReviewStatus.PREVIEWED)
        ):
            excluded_sub_count += 1
            continue
        sub_items.append(
            SmartExportSubItem(
                segment_id=item.segment_id,
                stt=item.stt,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                text=item.text,
                status=status,
                issue_tags=tuple(rec.issue_tags) if rec is not None else (),
                note=rec.note if rec is not None else "",
            )
        )

    gap_by_id = {g.gap_id: g for g in (rs.gap_scope or ())}
    sub_scope_set = set(candidate_sub_ids)
    marker_items: list[SmartExportMarkerItem] = []
    excluded_marker_count = 0

    for marker in sorted(rs.gap_markers or (), key=lambda m: (m.start_ms, m.end_ms, m.marker_id)):
        gap = gap_by_id.get(marker.gap_id)
        if (
            gap is None
            or gap.status == "stale"
            or not (gap.start_ms <= marker.start_ms < marker.end_ms <= gap.end_ms)
        ):
            excluded_marker_count += 1
            continue
        if not marker.is_exportable:
            excluded_marker_count += 1
            continue
        if not include_all_session:
            touches_scope = (
                (gap.left_segment_id and gap.left_segment_id in sub_scope_set)
                or (gap.right_segment_id and gap.right_segment_id in sub_scope_set)
            )
            if not touches_scope:
                continue
        marker_items.append(
            SmartExportMarkerItem(
                marker_id=marker.marker_id,
                gap_id=marker.gap_id,
                left_stt=gap.left_stt if gap is not None else None,
                right_stt=gap.right_stt if gap is not None else None,
                start_ms=marker.start_ms,
                end_ms=marker.end_ms,
                qc_tag=marker.qc_tag,
                note=marker.note,
                region_kind=gap.region_kind,
            )
        )

    flagged_gap_ids = {m.gap_id for m in (rs.gap_markers or ()) if m.is_exportable}
    clean_gap_count = sum(
        1 for g in (rs.gap_scope or ())
        if g.status == "heard" and g.gap_id not in flagged_gap_ids
        and (include_all_session or g.left_segment_id in sub_scope_set or g.right_segment_id in sub_scope_set)
    )

    total_sub_ms = sum(max(0, s.end_ms - s.start_ms) for s in sub_items)
    total_gap_ms = sum(m.duration_ms for m in marker_items)
    recommend_map = (
        any(m.region_kind == "sub_audio" for m in marker_items)
        or len(sub_items) > 1
        or len(marker_items) > 1
        or (total_sub_ms + total_gap_ms) >= int(map_duration_threshold_ms)
    )

    if sub_items:
        file_tag = format_review_range_tag([s.stt for s in sub_items])
    elif marker_items:
        gids = []
        seen_g = set()
        for m in marker_items:
            if m.gap_id not in seen_g:
                seen_g.add(m.gap_id)
                gids.append(m.gap_id)
        file_tag = "_".join(gids[:4]) + (f"_plus{len(gids) - 4}" if len(gids) > 4 else "")
    else:
        file_tag = "empty"

    return SmartReviewExportPlan(
        sub_items=tuple(sub_items),
        marker_items=tuple(marker_items),
        file_tag=file_tag,
        total_sub_duration_ms=total_sub_ms,
        total_gap_duration_ms=total_gap_ms,
        recommend_map=recommend_map,
        excluded_sub_count=excluded_sub_count,
        excluded_marker_count=excluded_marker_count,
        clean_gap_count=clean_gap_count,
        include_all_session=bool(include_all_session),
    )
