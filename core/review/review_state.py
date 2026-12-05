"""QC Review State, deterministic SHA-256 invalidation, interval union coverage & atomic sidecar store.

Pure Python (no Qt dependency).
Sidecar lives directly at `<project_dir>/review_state.json`.
"""

from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
import shutil
from typing import Any, Callable, Iterable, Optional, Sequence
import uuid

from core.review.preview_range_planner import parse_time_to_ms, segment_stable_id
from core.runtime.file_utils import atomic_save_json

REVIEW_STATE_SCHEMA_VERSION = 1
REVIEW_SIDECAR_FILENAME = "review_state.json"


class ReviewStatus:
    PENDING = "PENDING"
    PREVIEWED = "PREVIEWED"
    APPROVED = "APPROVED"
    MISSING_SPEECH = "MISSING_SPEECH"
    NEEDS_FIX = "NEEDS_FIX"
    RECHECK = "RECHECK"

    ALL = (PENDING, PREVIEWED, APPROVED, MISSING_SPEECH, NEEDS_FIX, RECHECK)


ISSUE_TAG_MISSING_SPEECH = "missing_speech"
ISSUE_TAG_WRONG_TEXT = "wrong_text"
ISSUE_TAG_WRONG_TIMING = "wrong_timing"
ISSUE_TAG_EXTRA_SUB = "extra_sub_no_speech"
ISSUE_TAG_STYLE_ERROR = "style_error"

VALID_ISSUE_TAGS = (
    ISSUE_TAG_MISSING_SPEECH,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    ISSUE_TAG_EXTRA_SUB,
    ISSUE_TAG_STYLE_ERROR,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonicalize_value(val: Any, _depth: int = 0) -> Any:
    if _depth > 16:
        return str(val)
    if isinstance(val, Enum):
        return _canonicalize_value(val.value, _depth + 1)
    if is_dataclass(val) and not isinstance(val, type):
        return _canonicalize_value(asdict(val), _depth + 1)
    if isinstance(val, dict):
        return {
            str(k): _canonicalize_value(v, _depth + 1)
            for k, v in sorted(val.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(val, (list, tuple)):
        return [_canonicalize_value(v, _depth + 1) for v in val]
    if isinstance(val, set):
        return sorted(_canonicalize_value(v, _depth + 1) for v in val)
    if isinstance(val, float):
        return round(val, 6)
    if isinstance(val, (int, str, bool)) or val is None:
        return val
    return str(val)


def _sha256_canonical(payload: dict) -> str:
    encoded = json.dumps(
        _canonicalize_value(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_segment_audio_hash(
    seg: dict,
    *,
    source_fingerprint: str = "",
    active_track_id: str = "default",
) -> str:
    """Deterministic SHA-256 hash covering spoken content & timing."""
    raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
    raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
    payload = {
        "start_ms": parse_time_to_ms(raw_s),
        "end_ms": parse_time_to_ms(raw_e),
        "text": str(seg.get("text", "") or ""),
        "original_text": str(seg.get("original_text", "") or ""),
        "translation": str(seg.get("translation", "") or ""),
        "source_fingerprint": str(source_fingerprint or ""),
        "active_track_id": str(active_track_id or "default"),
    }
    return _sha256_canonical(payload)


def compute_segment_visual_hash(
    seg: dict,
    *,
    resolved_style: Optional[dict] = None,
    placement: Any = None,
    animation_config: Any = None,
) -> str:
    """Deterministic SHA-256 hash covering style preset, resolved global/preset style, placement, animation."""
    payload = {
        "style_preset": str(seg.get("style_preset", "normal") or "normal").strip().lower(),
        "resolved_style": resolved_style or {},
        "placement": placement,
        "animation_config": animation_config,
    }
    return _sha256_canonical(payload)


def compute_segment_content_hash(
    seg: dict,
    *,
    resolved_style: Optional[dict] = None,
    placement: Any = None,
    animation_config: Any = None,
    source_fingerprint: str = "",
    active_track_id: str = "default",
) -> str:
    """Full deterministic SHA-256 hash combining audio/text/timing AND visual style/placement/animation."""
    audio_h = compute_segment_audio_hash(
        seg, source_fingerprint=source_fingerprint, active_track_id=active_track_id
    )
    visual_h = compute_segment_visual_hash(
        seg,
        resolved_style=resolved_style,
        placement=placement,
        animation_config=animation_config,
    )
    return _sha256_canonical({"audio": audio_h, "visual": visual_h})


def merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return sorted disjoint union of valid [start, end) intervals."""
    valid = []
    for item in intervals or ():
        if len(item) != 2:
            continue
        s, e = max(0, int(item[0])), max(0, int(item[1]))
        if e > s:
            valid.append((s, e))
    if not valid:
        return []
    valid.sort(key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[int, int]] = []
    cs, ce = valid[0]
    for s, e in valid[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            merged.append((cs, ce))
            cs, ce = s, e
    merged.append((cs, ce))
    return merged


def total_interval_ms(intervals: Iterable[tuple[int, int]]) -> int:
    """Total duration of the union of intervals (never double-counts overlap)."""
    return sum(e - s for s, e in merge_intervals(intervals))


def subtract_interval(
    intervals: Iterable[tuple[int, int]],
    cut_start_ms: int,
    cut_end_ms: int,
) -> list[tuple[int, int]]:
    """Remove [cut_start_ms, cut_end_ms) from a union of intervals."""
    cs, ce = max(0, int(cut_start_ms)), max(0, int(cut_end_ms))
    if ce <= cs:
        return merge_intervals(intervals)
    out: list[tuple[int, int]] = []
    for s, e in merge_intervals(intervals):
        if e <= cs or s >= ce:
            out.append((s, e))
        else:
            if s < cs:
                out.append((s, cs))
            if e > ce:
                out.append((ce, e))
    return out


def uncovered_subranges(
    range_start_ms: int,
    range_end_ms: int,
    covered_intervals: Iterable[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Return subranges within [range_start_ms, range_end_ms) NOT covered by covered_intervals."""
    rs, re_ = max(0, int(range_start_ms)), max(0, int(range_end_ms))
    if re_ <= rs:
        return []
    return subtract_interval([(rs, re_)], 0, 0) if not covered_intervals else _subtract_many((rs, re_), covered_intervals)


def _subtract_many(
    base: tuple[int, int], cuts: Iterable[tuple[int, int]]
) -> list[tuple[int, int]]:
    remaining = [base]
    for cs, ce in merge_intervals(cuts):
        next_rem: list[tuple[int, int]] = []
        for s, e in remaining:
            if e <= cs or s >= ce:
                next_rem.append((s, e))
            else:
                if s < cs:
                    next_rem.append((s, cs))
                if e > ce:
                    next_rem.append((ce, e))
        remaining = next_rem
        if not remaining:
            break
    return remaining


@dataclass
class SegmentReviewRecord:
    segment_id: str
    status: str = ReviewStatus.PENDING
    issue_tags: list[str] = field(default_factory=list)
    note: str = ""
    approved_hash: str = ""
    audio_approved_hash: str = ""
    visual_approved_hash: str = ""
    checked_at: str = ""
    last_start_ms: Optional[int] = None
    last_end_ms: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "segment_id": self.segment_id,
            "status": self.status,
            "issue_tags": list(self.issue_tags),
            "note": self.note,
            "approved_hash": self.approved_hash,
            "audio_approved_hash": self.audio_approved_hash,
            "visual_approved_hash": self.visual_approved_hash,
            "checked_at": self.checked_at,
            "last_start_ms": self.last_start_ms,
            "last_end_ms": self.last_end_ms,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SegmentReviewRecord":
        status = str(data.get("status", ReviewStatus.PENDING))
        if status not in ReviewStatus.ALL:
            status = ReviewStatus.PENDING
        tags = [str(t) for t in (data.get("issue_tags") or []) if str(t) in VALID_ISSUE_TAGS]
        return cls(
            segment_id=str(data.get("segment_id", "")),
            status=status,
            issue_tags=tags,
            note=str(data.get("note", "") or ""),
            approved_hash=str(data.get("approved_hash", "") or ""),
            audio_approved_hash=str(data.get("audio_approved_hash", "") or ""),
            visual_approved_hash=str(data.get("visual_approved_hash", "") or ""),
            checked_at=str(data.get("checked_at", "") or ""),
            last_start_ms=data.get("last_start_ms"),
            last_end_ms=data.get("last_end_ms"),
        )


@dataclass
class MissingSpeechIssue:
    issue_id: str
    source_start_ms: int
    source_end_ms: int
    note: str = ""
    created_at: str = field(default_factory=_utc_now_iso)
    resolved_segment_id: Optional[str] = None

    @property
    def is_open(self) -> bool:
        return not bool(self.resolved_segment_id)

    def to_dict(self) -> dict:
        return {
            "issue_id": self.issue_id,
            "source_start_ms": int(self.source_start_ms),
            "source_end_ms": int(self.source_end_ms),
            "note": self.note,
            "created_at": self.created_at,
            "resolved_segment_id": self.resolved_segment_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MissingSpeechIssue":
        return cls(
            issue_id=str(data.get("issue_id") or uuid.uuid4().hex[:12]),
            source_start_ms=max(0, int(data.get("source_start_ms", 0))),
            source_end_ms=max(0, int(data.get("source_end_ms", 0))),
            note=str(data.get("note", "") or ""),
            created_at=str(data.get("created_at") or _utc_now_iso()),
            resolved_segment_id=data.get("resolved_segment_id"),
        )


@dataclass(frozen=True)
class ReviewMetrics:
    total_subtitles: int
    approved_count: int
    pending_count: int
    previewed_count: int
    recheck_count: int
    needs_fix_count: int
    missing_speech_count: int
    open_missing_issues: int
    approved_ratio: Optional[float]  # None when total_subtitles == 0 -> N/A
    reviewed_duration_ms: int
    scope_duration_ms: int
    coverage_ratio: Optional[float]  # None when scope_duration_ms <= 0 -> N/A

    @property
    def has_unreviewed_or_issues(self) -> bool:
        if self.open_missing_issues > 0:
            return True
        if self.needs_fix_count > 0 or self.recheck_count > 0 or self.missing_speech_count > 0:
            return True
        if self.total_subtitles > 0 and self.approved_count < self.total_subtitles:
            return True
        return False


def _dedupe_ordered_ids(items: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items or ():
        sid = str(raw or "").strip()
        if sid and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


VALID_REVIEW_SESSION_STATUSES = ("none", "active", "ended")
VALID_REVIEW_MODES = ("selected", "timeline_audit", "gap_audit")
VALID_GAP_STATUSES = ("unheard", "heard", "has_error", "skipped", "stale")
VALID_MARKER_STATUSES = ("DRAFT", "LOCKED", "FLAGGED", "DISMISSED", "STALE")
VALID_MARKER_QC_TAGS = ("", "missing_speech", "needs_check")


@dataclass
class GapScopeItem:
    gap_id: str
    left_segment_id: Optional[str] = None
    right_segment_id: Optional[str] = None
    left_stt: Optional[int] = None
    right_stt: Optional[int] = None
    start_ms: int = 0
    end_ms: int = 0
    status: str = "unheard"
    source_fingerprint: str = ""
    left_bound_ms: Optional[int] = None
    right_bound_ms: Optional[int] = None
    region_kind: str = "gap"  # gap | sub_audio (right_segment_id owns the audio)

    @property
    def is_auditable(self) -> bool:
        return self.duration_ms > 0 and (self.region_kind == "sub_audio" or self.duration_ms >= 500)

    @property
    def duration_ms(self) -> int:
        return max(0, int(self.end_ms) - int(self.start_ms))

    def to_dict(self) -> dict:
        st = str(self.status or "unheard")
        if st not in VALID_GAP_STATUSES:
            st = "unheard"
        return {
            "gap_id": str(self.gap_id),
            "left_segment_id": str(self.left_segment_id) if self.left_segment_id else None,
            "right_segment_id": str(self.right_segment_id) if self.right_segment_id else None,
            "left_stt": int(self.left_stt) if self.left_stt is not None else None,
            "right_stt": int(self.right_stt) if self.right_stt is not None else None,
            "start_ms": max(0, int(self.start_ms)),
            "end_ms": max(0, int(self.end_ms)),
            "status": st,
            "source_fingerprint": str(self.source_fingerprint or ""),
            "left_bound_ms": int(self.left_bound_ms) if self.left_bound_ms is not None else None,
            "right_bound_ms": int(self.right_bound_ms) if self.right_bound_ms is not None else None,
            "region_kind": self.region_kind,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GapScopeItem":
        st = str(data.get("status", "unheard") or "unheard").strip().lower()
        if st not in VALID_GAP_STATUSES:
            st = "unheard"
        left_raw = data.get("left_segment_id")
        right_raw = data.get("right_segment_id")
        return cls(
            gap_id=str(data.get("gap_id") or "").strip(),
            left_segment_id=str(left_raw).strip() if left_raw not in (None, "") else None,
            right_segment_id=str(right_raw).strip() if right_raw not in (None, "") else None,
            left_stt=int(data["left_stt"]) if data.get("left_stt") is not None else None,
            right_stt=int(data["right_stt"]) if data.get("right_stt") is not None else None,
            start_ms=max(0, int(data.get("start_ms", 0) or 0)),
            end_ms=max(0, int(data.get("end_ms", 0) or 0)),
            status=st,
            source_fingerprint=str(data.get("source_fingerprint", "") or ""),
            left_bound_ms=int(data["left_bound_ms"]) if data.get("left_bound_ms") is not None else None,
            right_bound_ms=int(data["right_bound_ms"]) if data.get("right_bound_ms") is not None else None,
            region_kind="sub_audio" if data.get("region_kind") == "sub_audio" else "gap",
        )


@dataclass
class GapMarker:
    marker_id: str
    gap_id: str
    start_ms: int
    end_ms: int
    status: str = "LOCKED"
    qc_tag: str = ""
    note: str = ""
    source_fingerprint: str = ""
    linked_issue_id: Optional[str] = None
    exported_at: str = ""

    @property
    def duration_ms(self) -> int:
        return max(0, int(self.end_ms) - int(self.start_ms))

    @property
    def is_exportable(self) -> bool:
        return self.status == "FLAGGED" and self.qc_tag in ("missing_speech", "needs_check")

    def to_dict(self) -> dict:
        st = str(self.status or "LOCKED").upper()
        if st not in VALID_MARKER_STATUSES:
            st = "LOCKED"
        tag = str(self.qc_tag or "").strip()
        if tag not in VALID_MARKER_QC_TAGS:
            tag = ""
        return {
            "marker_id": str(self.marker_id),
            "gap_id": str(self.gap_id),
            "start_ms": max(0, int(self.start_ms)),
            "end_ms": max(0, int(self.end_ms)),
            "status": st,
            "qc_tag": tag,
            "note": str(self.note or ""),
            "source_fingerprint": str(self.source_fingerprint or ""),
            "linked_issue_id": str(self.linked_issue_id) if self.linked_issue_id else None,
            "exported_at": str(self.exported_at or ""),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GapMarker":
        st = str(data.get("status", "LOCKED") or "LOCKED").strip().upper()
        if st not in VALID_MARKER_STATUSES or st == "DRAFT":
            st = "LOCKED"
        tag = str(data.get("qc_tag", "") or "").strip()
        if tag not in VALID_MARKER_QC_TAGS:
            tag = ""
        linked_raw = data.get("linked_issue_id")
        return cls(
            marker_id=str(data.get("marker_id") or "").strip(),
            gap_id=str(data.get("gap_id") or "").strip(),
            start_ms=max(0, int(data.get("start_ms", 0) or 0)),
            end_ms=max(0, int(data.get("end_ms", 0) or 0)),
            status=st,
            qc_tag=tag,
            note=str(data.get("note", "") or ""),
            source_fingerprint=str(data.get("source_fingerprint", "") or ""),
            linked_issue_id=str(linked_raw).strip() if linked_raw not in (None, "") else None,
            exported_at=str(data.get("exported_at", "") or ""),
        )


@dataclass
class ModeACursor:
    page: int = 0
    selected_ids: list[str] = field(default_factory=list)
    focus_id: Optional[str] = None
    source_ms: int = 0
    filter_key: str = "ALL"
    queue_view: str = "pending"

    def to_dict(self) -> dict:
        qv = str(self.queue_view or "pending").strip().lower()
        if qv not in ("pending", "approved"):
            qv = "pending"
        return {
            "page": max(0, int(self.page or 0)),
            "selected_ids": _dedupe_ordered_ids(self.selected_ids),
            "focus_id": str(self.focus_id) if self.focus_id else None,
            "source_ms": max(0, int(self.source_ms or 0)),
            "filter_key": str(self.filter_key or "ALL"),
            "queue_view": qv,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ModeACursor":
        if not isinstance(data, dict):
            return cls()
        focus_raw = data.get("focus_id")
        qv = str(data.get("queue_view", "pending") or "pending").strip().lower()
        if qv not in ("pending", "approved"):
            qv = "pending"
        return cls(
            page=max(0, int(data.get("page", 0) or 0)),
            selected_ids=_dedupe_ordered_ids(data.get("selected_ids") or ()),
            focus_id=str(focus_raw).strip() if focus_raw not in (None, "") else None,
            source_ms=max(0, int(data.get("source_ms", 0) or 0)),
            filter_key=str(data.get("filter_key", "ALL") or "ALL"),
            queue_view=qv,
        )


@dataclass
class ModeCCursor:
    gap_id: Optional[str] = None
    source_ms: int = 0
    marker_id: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "gap_id": str(self.gap_id) if self.gap_id else None,
            "source_ms": max(0, int(self.source_ms or 0)),
            "marker_id": str(self.marker_id) if self.marker_id else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ModeCCursor":
        if not isinstance(data, dict):
            return cls()
        gid = data.get("gap_id")
        mid = data.get("marker_id")
        return cls(
            gap_id=str(gid).strip() if gid not in (None, "") else None,
            source_ms=max(0, int(data.get("source_ms", 0) or 0)),
            marker_id=str(mid).strip() if mid not in (None, "") else None,
        )


@dataclass
class PersistedReviewSession:
    """Single source of truth for the persisted Review session & UI cursor."""

    status: str = "none"
    session_id: str = ""
    mode: str = "selected"
    scope_ids: list[str] = field(default_factory=list)
    batch_selected_ids: list[str] = field(default_factory=list)
    active_segment_id: Optional[str] = None
    filter_key: str = "ALL"
    current_page: int = 0
    turn_index: int = 0
    turn_core_start_ms: Optional[int] = None
    turn_core_end_ms: Optional[int] = None
    review_position_ms: int = 0
    block_index: int = 0
    padding_budget_ms: int = 4000
    extra_ranges: list[tuple[int, int]] = field(default_factory=list)
    workspace_return_position_ms: Optional[int] = None
    a_cursor: ModeACursor = field(default_factory=ModeACursor)
    c_cursor: ModeCCursor = field(default_factory=ModeCCursor)
    gap_scope: list[GapScopeItem] = field(default_factory=list)
    gap_markers: list[GapMarker] = field(default_factory=list)
    gap_heard_ranges: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    gap_skipped_ids: list[str] = field(default_factory=list)
    player_owner: str = "review"
    c_active_region_ids: Optional[list[str]] = None  # None: legacy/all regions

    def to_dict(self) -> dict:
        heard_payload = {
            str(gid): [[int(s), int(e)] for s, e in merge_intervals(ranges)]
            for gid, ranges in (self.gap_heard_ranges or {}).items()
            if str(gid).strip() and merge_intervals(ranges)
        }
        # Never persist unconfirmed DRAFT markers as FLAGGED across app restarts (T38)
        persisted_markers = [
            m.to_dict() for m in (self.gap_markers or ()) if getattr(m, "status", "LOCKED") != "DRAFT"
        ]
        return {
            "status": str(self.status if self.status in VALID_REVIEW_SESSION_STATUSES else "none"),
            "session_id": str(self.session_id or ""),
            "mode": str(self.mode if self.mode in VALID_REVIEW_MODES else "selected"),
            "scope_ids": _dedupe_ordered_ids(self.scope_ids),
            "batch_selected_ids": _dedupe_ordered_ids(self.batch_selected_ids),
            "active_segment_id": str(self.active_segment_id) if self.active_segment_id else None,
            "filter": str(self.filter_key or "ALL"),
            "current_page": max(0, int(self.current_page or 0)),
            "turn_index": max(0, int(self.turn_index or 0)),
            "turn_core_start_ms": int(self.turn_core_start_ms) if self.turn_core_start_ms is not None else None,
            "turn_core_end_ms": int(self.turn_core_end_ms) if self.turn_core_end_ms is not None else None,
            "review_position_ms": max(0, int(self.review_position_ms or 0)),
            "block_index": max(0, int(self.block_index or 0)),
            "padding_budget_ms": int(self.padding_budget_ms if self.padding_budget_ms is not None else 4000),
            "extra_ranges": [[int(s), int(e)] for s, e in merge_intervals(self.extra_ranges)],
            "workspace_return_position_ms": (
                max(0, int(self.workspace_return_position_ms))
                if self.workspace_return_position_ms is not None
                else None
            ),
            "a_cursor": self.a_cursor.to_dict() if isinstance(self.a_cursor, ModeACursor) else ModeACursor().to_dict(),
            "c_cursor": self.c_cursor.to_dict() if isinstance(self.c_cursor, ModeCCursor) else ModeCCursor().to_dict(),
            "gap_scope": [g.to_dict() for g in (self.gap_scope or ())],
            "gap_markers": persisted_markers,
            "gap_heard_ranges": heard_payload,
            "gap_skipped_ids": _dedupe_ordered_ids(self.gap_skipped_ids),
            "player_owner": str(self.player_owner or "review"),
            "c_active_region_ids": None if self.c_active_region_ids is None else _dedupe_ordered_ids(self.c_active_region_ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PersistedReviewSession":
        if not isinstance(data, dict):
            raise ValueError("review_session must be a JSON object")
        raw_status = str(data.get("status", "none") or "none").strip().lower()
        if raw_status not in VALID_REVIEW_SESSION_STATUSES:
            raise ValueError(f"Unsupported review_session.status: {raw_status!r}")
        raw_mode = str(data.get("mode", "selected") or "selected").strip()
        if raw_mode == "selected_block":
            raw_mode = "selected"
        if raw_mode not in VALID_REVIEW_MODES:
            raise ValueError(f"Unsupported review_session.mode: {raw_mode!r}")

        raw_scope = data.get("scope_ids", [])
        if raw_scope is not None and not isinstance(raw_scope, list):
            raise ValueError("review_session.scope_ids must be a list")
        raw_batch = data.get("batch_selected_ids", [])
        if raw_batch is not None and not isinstance(raw_batch, list):
            raise ValueError("review_session.batch_selected_ids must be a list")

        raw_extra = data.get("extra_ranges", [])
        if raw_extra is not None and not isinstance(raw_extra, list):
            raise ValueError("review_session.extra_ranges must be a list")
        extra_pairs: list[tuple[int, int]] = []
        for item in raw_extra or ():
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("Invalid range entry in review_session.extra_ranges")
            s_i, e_i = max(0, int(item[0])), max(0, int(item[1]))
            if e_i > s_i:
                extra_pairs.append((s_i, e_i))

        raw_gap_scope = data.get("gap_scope", [])
        gap_scope_items: list[GapScopeItem] = []
        if isinstance(raw_gap_scope, list):
            for g_item in raw_gap_scope:
                if isinstance(g_item, dict):
                    parsed_g = GapScopeItem.from_dict(g_item)
                    if parsed_g.gap_id and parsed_g.end_ms > parsed_g.start_ms:
                        gap_scope_items.append(parsed_g)

        raw_gap_markers = data.get("gap_markers", [])
        gap_marker_items: list[GapMarker] = []
        if isinstance(raw_gap_markers, list):
            for m_item in raw_gap_markers:
                if isinstance(m_item, dict):
                    # Discard unconfirmed DRAFT records if any were written manually
                    if str(m_item.get("status", "")).strip().upper() == "DRAFT":
                        continue
                    parsed_m = GapMarker.from_dict(m_item)
                    if parsed_m.marker_id and parsed_m.gap_id and parsed_m.end_ms > parsed_m.start_ms:
                        gap_marker_items.append(parsed_m)

        raw_heard = data.get("gap_heard_ranges", {})
        heard_map: dict[str, list[tuple[int, int]]] = {}
        if isinstance(raw_heard, dict):
            for gid, pairs in raw_heard.items():
                if not str(gid).strip() or not isinstance(pairs, list):
                    continue
                valid_pairs = [
                    (max(0, int(p[0])), max(0, int(p[1])))
                    for p in pairs
                    if isinstance(p, (list, tuple)) and len(p) == 2 and int(p[1]) > int(p[0])
                ]
                merged = merge_intervals(valid_pairs)
                if merged:
                    heard_map[str(gid).strip()] = merged

        raw_active = data.get("active_segment_id")
        active_seg = str(raw_active).strip() if raw_active not in (None, "") else None
        raw_tcs = data.get("turn_core_start_ms")
        raw_tce = data.get("turn_core_end_ms")
        raw_ws_ret = data.get("workspace_return_position_ms")

        return cls(
            status=raw_status,
            session_id=str(data.get("session_id", "") or ""),
            mode=raw_mode,
            scope_ids=_dedupe_ordered_ids(raw_scope or ()),
            batch_selected_ids=_dedupe_ordered_ids(raw_batch or ()),
            active_segment_id=active_seg,
            filter_key=str(data.get("filter") or data.get("filter_key") or "ALL"),
            current_page=max(0, int(data.get("current_page", 0) or 0)),
            turn_index=max(0, int(data.get("turn_index", 0) or 0)),
            turn_core_start_ms=max(0, int(raw_tcs)) if raw_tcs is not None else None,
            turn_core_end_ms=max(0, int(raw_tce)) if raw_tce is not None else None,
            review_position_ms=max(0, int(data.get("review_position_ms", 0) or 0)),
            block_index=max(0, int(data.get("block_index", 0) or 0)),
            padding_budget_ms=int(data.get("padding_budget_ms", 4000) or 4000),
            extra_ranges=merge_intervals(extra_pairs),
            workspace_return_position_ms=max(0, int(raw_ws_ret)) if raw_ws_ret is not None else None,
            a_cursor=ModeACursor.from_dict(data.get("a_cursor") or {}),
            c_cursor=ModeCCursor.from_dict(data.get("c_cursor") or {}),
            gap_scope=gap_scope_items,
            gap_markers=gap_marker_items,
            gap_heard_ranges=heard_map,
            gap_skipped_ids=_dedupe_ordered_ids(data.get("gap_skipped_ids") or ()),
            player_owner=str(data.get("player_owner", "review") or "review"),
            c_active_region_ids=_dedupe_ordered_ids(data["c_active_region_ids"]) if isinstance(data.get("c_active_region_ids"), list) else None,
        )


class ReviewSessionState:
    """In-memory QC review session state bound to a specific project & source identity."""

    def __init__(
        self,
        *,
        project_id: str = "",
        source_fingerprint: str = "",
        source_path: str = "",
        active_subtitle_source_id: str = "default",
    ):
        self.schema_version: int = REVIEW_STATE_SCHEMA_VERSION
        self.project_id: str = str(project_id or "")
        self.source_fingerprint: str = str(source_fingerprint or "")
        self.source_path: str = str(source_path or "")
        self.active_subtitle_source_id: str = str(active_subtitle_source_id or "default")

        self.records: dict[str, SegmentReviewRecord] = {}
        self.missing_speech_issues: list[MissingSpeechIssue] = []
        # Confirmed QC timeline coverage (union, non-overlapping)
        self.reviewed_ranges: list[tuple[int, int]] = []
        # Audio-listen coverage kept separately so visual-only style edits don't destroy audio proof
        self.audio_reviewed_ranges: list[tuple[int, int]] = []
        # Actually played (non-seeked) ranges used as suggestion / warning basis
        self.played_ranges: list[tuple[int, int]] = []

        # Single source of truth for Review session & UI cursor metadata
        self.review_session: PersistedReviewSession = PersistedReviewSession()
        self._session_parse_warning: Optional[str] = None
        self.updated_at: str = _utc_now_iso()

    @property
    def mode(self) -> str:
        return self.review_session.mode

    @mode.setter
    def mode(self, value: str) -> None:
        raw = str(value or "selected").strip()
        self.review_session.mode = "selected" if raw == "selected_block" else raw

    @property
    def current_page(self) -> int:
        return int(self.review_session.current_page)

    @current_page.setter
    def current_page(self, value: int) -> None:
        self.review_session.current_page = max(0, int(value or 0))

    @property
    def turn_index(self) -> int:
        return int(self.review_session.turn_index)

    @turn_index.setter
    def turn_index(self, value: int) -> None:
        self.review_session.turn_index = max(0, int(value or 0))

    @property
    def padding_budget_ms(self) -> int:
        return int(self.review_session.padding_budget_ms)

    @padding_budget_ms.setter
    def padding_budget_ms(self, value: int) -> None:
        self.review_session.padding_budget_ms = int(value if value is not None else 4000)

    @property
    def selected_ids(self) -> list[str]:
        return self.review_session.scope_ids

    @selected_ids.setter
    def selected_ids(self, value: Iterable[str]) -> None:
        self.review_session.scope_ids = _dedupe_ordered_ids(value or ())

    @property
    def review_position_ms(self) -> int:
        return int(self.review_session.review_position_ms)

    @review_position_ms.setter
    def review_position_ms(self, value: int) -> None:
        self.review_session.review_position_ms = max(0, int(value or 0))

    @property
    def block_index(self) -> int:
        return int(self.review_session.block_index)

    @block_index.setter
    def block_index(self, value: int) -> None:
        self.review_session.block_index = max(0, int(value or 0))

    @property
    def has_persisted_active_session(self) -> bool:
        rs = self.review_session
        if rs.status != "active":
            return False
        if rs.mode == "timeline_audit":
            return True
        return bool(rs.scope_ids or rs.extra_ranges or rs.gap_scope)

    def get_record(self, segment_id: str) -> SegmentReviewRecord:
        sid = str(segment_id)
        rec = self.records.get(sid)
        if rec is None:
            rec = SegmentReviewRecord(segment_id=sid)
            self.records[sid] = rec
        return rec

    def partition_review_intake(self, segment_ids: Iterable[str]) -> tuple[list[str], list[str]]:
        """Partition validated live IDs without mutating QC or creating records.

        Caller must reconcile current subtitle hashes before filtering.
        Only currently APPROVED records are excluded; RECHECK remains eligible.
        """
        eligible, approved = [], []
        for sid in dict.fromkeys(str(sid) for sid in segment_ids):
            rec = self.records.get(sid)
            (approved if rec is not None and rec.status == ReviewStatus.APPROVED else eligible).append(sid)
        return eligible, approved

    def mark_previewed(self, segment_id: str) -> SegmentReviewRecord:
        """Mark segment as PREVIEWED (only from PENDING). NEVER auto-approves."""
        rec = self.get_record(segment_id)
        if rec.status == ReviewStatus.PENDING:
            rec.status = ReviewStatus.PREVIEWED
            rec.checked_at = _utc_now_iso()
            self.updated_at = rec.checked_at
        return rec

    def approve_segment(
        self,
        segment_id: str,
        *,
        content_hash: str,
        audio_hash: str = "",
        visual_hash: str = "",
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        note: Optional[str] = None,
    ) -> SegmentReviewRecord:
        """Explicit user approval. Records deterministic hashes for future invalidation."""
        rec = self.get_record(segment_id)
        rec.status = ReviewStatus.APPROVED
        rec.issue_tags = []
        if note is not None:
            rec.note = str(note)
        rec.approved_hash = str(content_hash or "")
        rec.audio_approved_hash = str(audio_hash or "")
        rec.visual_approved_hash = str(visual_hash or "")
        rec.checked_at = _utc_now_iso()
        if start_ms is not None:
            rec.last_start_ms = int(start_ms)
        if end_ms is not None:
            rec.last_end_ms = int(end_ms)
        self.updated_at = rec.checked_at
        return rec

    def set_segment_status(
        self,
        segment_id: str,
        status: str,
        *,
        issue_tags: Optional[Iterable[str]] = None,
        note: Optional[str] = None,
    ) -> SegmentReviewRecord:
        """Explicitly set non-APPROVED status (PENDING/PREVIEWED/MISSING_SPEECH/NEEDS_FIX/RECHECK)."""
        if status == ReviewStatus.APPROVED:
            raise ValueError("Use approve_segment() with deterministic hashes to set APPROVED.")
        if status not in ReviewStatus.ALL:
            raise ValueError(f"Unknown review status: {status}")
        rec = self.get_record(segment_id)
        rec.status = status
        if issue_tags is not None:
            rec.issue_tags = [str(t) for t in issue_tags if str(t) in VALID_ISSUE_TAGS]
        if note is not None:
            rec.note = str(note)
        rec.checked_at = _utc_now_iso()
        self.updated_at = rec.checked_at
        return rec

    def add_missing_speech_issue(
        self, source_start_ms: int, source_end_ms: int, note: str = ""
    ) -> MissingSpeechIssue:
        s = max(0, int(source_start_ms))
        e = max(s, int(source_end_ms))
        note_clean = str(note or "")
        for existing in self.missing_speech_issues:
            if existing.is_open and existing.source_start_ms == s and existing.source_end_ms == e:
                if note_clean:
                    existing.note = note_clean
                self.updated_at = _utc_now_iso()
                return existing
        issue = MissingSpeechIssue(
            issue_id=uuid.uuid4().hex[:12],
            source_start_ms=s,
            source_end_ms=e,
            note=note_clean,
        )
        self.missing_speech_issues.append(issue)
        self.updated_at = _utc_now_iso()
        return issue

    def resolve_missing_speech_issue(
        self, issue_id: str, resolved_segment_id: str
    ) -> bool:
        for issue in self.missing_speech_issues:
            if issue.issue_id == issue_id:
                issue.resolved_segment_id = str(resolved_segment_id)
                self.updated_at = _utc_now_iso()
                return True
        return False

    def record_played_span(self, start_ms: int, end_ms: int) -> None:
        """Record an actually-played contiguous source span (NEVER called for skipped seeks)."""
        s, e = max(0, int(start_ms)), max(0, int(end_ms))
        if e <= s:
            return
        self.played_ranges = merge_intervals([*self.played_ranges, (s, e)])

    def get_unplayed_subranges(self, core_start_ms: int, core_end_ms: int) -> list[tuple[int, int]]:
        """Return subranges inside [core_start_ms, core_end_ms) that were not yet played."""
        return uncovered_subranges(core_start_ms, core_end_ms, self.played_ranges)

    def confirm_reviewed_range(
        self,
        core_start_ms: int,
        core_end_ms: int,
        *,
        mark_audio_reviewed: bool = True,
    ) -> list[tuple[int, int]]:
        """User explicitly confirms reviewing [core_start_ms, core_end_ms).

        Unions into reviewed_ranges (never double-counting overlap).
        Returns any subranges that had NOT been played (for soft warning UI).
        """
        s, e = max(0, int(core_start_ms)), max(0, int(core_end_ms))
        if e <= s:
            return []
        skipped = self.get_unplayed_subranges(s, e)
        self.reviewed_ranges = merge_intervals([*self.reviewed_ranges, (s, e)])
        if mark_audio_reviewed:
            self.audio_reviewed_ranges = merge_intervals([*self.audio_reviewed_ranges, (s, e)])
        self.updated_at = _utc_now_iso()
        return skipped

    def invalidate_timeline_range(
        self,
        start_ms: int,
        end_ms: int,
        *,
        context_margin_ms: int = 0,
        invalidate_audio: bool = True,
    ) -> None:
        """Invalidate confirmed reviewed_ranges intersecting [start_ms - margin, end_ms + margin)."""
        s = max(0, int(start_ms) - max(0, int(context_margin_ms)))
        e = max(s, int(end_ms) + max(0, int(context_margin_ms)))
        if e <= s:
            return
        self.reviewed_ranges = subtract_interval(self.reviewed_ranges, s, e)
        if invalidate_audio:
            self.audio_reviewed_ranges = subtract_interval(self.audio_reviewed_ranges, s, e)
            self.played_ranges = subtract_interval(self.played_ranges, s, e)
        self.updated_at = _utc_now_iso()

    def reconcile_with_segments(
        self,
        segments: Sequence[dict],
        *,
        resolve_style_fn: Optional[Callable[[dict], dict]] = None,
        placement: Any = None,
        animation_config: Any = None,
        invalidate_margin_ms: int = 0,
    ) -> list[str]:
        """Compare live segments against stored QC hashes & intervals.

        Rules (Section 9):
        - Keyed by stable segment_id (never by STT).
        - If APPROVED and content_hash changed -> transition to RECHECK.
        - Policy: undo back to old content does NOT auto-upgrade RECHECK -> APPROVED.
        - Audio/timing change invalidates overlapping reviewed_ranges (old & new interval)
          and audio_reviewed_ranges.
        - Visual-only (style/placement/animation) change transitions APPROVED -> RECHECK
          and invalidates visual reviewed_ranges, while preserving audio_reviewed_ranges.
        - Returns list of segment_ids transitioned to RECHECK.
        """
        rechecked_ids: list[str] = []
        live_ids = {
            segment_stable_id(seg, idx)
            for idx, seg in enumerate(segments or ())
            if isinstance(seg, dict)
        }
        # Rebind legacy orphaned QC records (e.g. random SRT UUIDs from older reloads) strictly by SHA-256 hash
        orphan_by_full: dict[str, list[str]] = {}
        orphan_by_audio: dict[str, list[str]] = {}
        orphan_sids = sorted(
            (sid for sid in self.records if sid not in live_ids),
            key=lambda sid: (str(self.records[sid].checked_at or ""), sid),
            reverse=True,
        )
        for old_sid in orphan_sids:
            old_rec = self.records[old_sid]
            if old_rec.approved_hash:
                orphan_by_full.setdefault(old_rec.approved_hash, []).append(old_sid)
            if old_rec.audio_approved_hash:
                orphan_by_audio.setdefault(old_rec.audio_approved_hash, []).append(old_sid)
        consumed_orphans: set[str] = set()
        rebound_map: dict[str, str] = {}

        for idx, seg in enumerate(segments or ()):
            if not isinstance(seg, dict):
                continue
            sid = segment_stable_id(seg, idx)
            resolved_style = resolve_style_fn(seg) if callable(resolve_style_fn) else {}
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            cur_s = parse_time_to_ms(raw_s)
            cur_e = parse_time_to_ms(raw_e)

            audio_h = compute_segment_audio_hash(
                seg,
                source_fingerprint=self.source_fingerprint,
                active_track_id=self.active_subtitle_source_id,
            )
            visual_h = compute_segment_visual_hash(
                seg,
                resolved_style=resolved_style,
                placement=placement,
                animation_config=animation_config,
            )
            full_h = _sha256_canonical({"audio": audio_h, "visual": visual_h})

            rec = self.records.get(sid)
            if rec is None and (orphan_by_full or orphan_by_audio):
                matched_old = next(
                    (oid for oid in orphan_by_full.get(full_h, ()) if oid not in consumed_orphans),
                    None,
                )
                if matched_old is None:
                    matched_old = next(
                        (oid for oid in orphan_by_audio.get(audio_h, ()) if oid not in consumed_orphans),
                        None,
                    )
                if matched_old is not None and matched_old in self.records:
                    consumed_orphans.add(matched_old)
                    rec = self.records.pop(matched_old)
                    rec.segment_id = sid
                    self.records[sid] = rec
                    rebound_map[matched_old] = sid
            if rec is None:
                continue

            audio_changed = bool(rec.audio_approved_hash) and rec.audio_approved_hash != audio_h
            visual_changed = bool(rec.visual_approved_hash) and rec.visual_approved_hash != visual_h
            full_changed = bool(rec.approved_hash) and rec.approved_hash != full_h
            timing_changed = (
                rec.last_start_ms is not None
                and rec.last_end_ms is not None
                and (rec.last_start_ms != cur_s or rec.last_end_ms != cur_e)
            )

            if rec.status == ReviewStatus.APPROVED and (full_changed or audio_changed or visual_changed):
                rec.status = ReviewStatus.RECHECK
                rec.checked_at = _utc_now_iso()
                rechecked_ids.append(sid)
                if audio_changed or timing_changed:
                    if rec.last_start_ms is not None and rec.last_end_ms is not None:
                        self.invalidate_timeline_range(
                            rec.last_start_ms,
                            rec.last_end_ms,
                            context_margin_ms=invalidate_margin_ms,
                            invalidate_audio=True,
                        )
                    self.invalidate_timeline_range(
                        cur_s,
                        cur_e,
                        context_margin_ms=invalidate_margin_ms,
                        invalidate_audio=True,
                    )
                elif visual_changed:
                    # Style change invalidates visual QC without destroying audio-listen coverage
                    self.invalidate_timeline_range(
                        cur_s,
                        cur_e,
                        context_margin_ms=0,
                        invalidate_audio=False,
                    )
            elif timing_changed:
                if rec.last_start_ms is not None and rec.last_end_ms is not None:
                    self.invalidate_timeline_range(
                        rec.last_start_ms,
                        rec.last_end_ms,
                        context_margin_ms=invalidate_margin_ms,
                        invalidate_audio=True,
                    )
                self.invalidate_timeline_range(
                    cur_s,
                    cur_e,
                    context_margin_ms=invalidate_margin_ms,
                    invalidate_audio=True,
                )

            rec.last_start_ms = cur_s
            rec.last_end_ms = cur_e

        if rebound_map:
            rs = self.review_session
            rs.scope_ids = list(dict.fromkeys(rebound_map.get(x, x) for x in rs.scope_ids))
            rs.batch_selected_ids = list(dict.fromkeys(rebound_map.get(x, x) for x in rs.batch_selected_ids))
            if rs.active_segment_id in rebound_map:
                rs.active_segment_id = rebound_map[rs.active_segment_id]
            rs.a_cursor.selected_ids = list(dict.fromkeys(rebound_map.get(x, x) for x in rs.a_cursor.selected_ids))
            if rs.a_cursor.focus_id in rebound_map:
                rs.a_cursor.focus_id = rebound_map[rs.a_cursor.focus_id]
            for g in rs.gap_scope or ():
                if g.left_segment_id in rebound_map:
                    g.left_segment_id = rebound_map[g.left_segment_id]
                if g.right_segment_id in rebound_map:
                    g.right_segment_id = rebound_map[g.right_segment_id]

        if rechecked_ids or rebound_map:
            self.updated_at = _utc_now_iso()
        return rechecked_ids

    # ------------------------------------------------------------------
    # Mode C: Gap Audit & Mark-and-Lock Helpers (V1.5)
    # ------------------------------------------------------------------

    def get_gap_item(self, gap_id: str) -> Optional[GapScopeItem]:
        gid = str(gap_id or "").strip()
        if not gid:
            return None
        for item in self.review_session.gap_scope:
            if item.gap_id == gid:
                return item
        return None

    def get_gap_markers(self, gap_id: Optional[str] = None) -> list[GapMarker]:
        if gap_id is None:
            return list(self.review_session.gap_markers)
        gid = str(gap_id or "").strip()
        return [m for m in self.review_session.gap_markers if m.gap_id == gid]

    def get_gap_marker(self, marker_id: str) -> Optional[GapMarker]:
        mid = str(marker_id or "").strip()
        if not mid:
            return None
        for m in self.review_session.gap_markers:
            if m.marker_id == mid:
                return m
        return None

    def get_gap_heard_ratio(self, gap_id: str) -> float:
        gap = self.get_gap_item(gap_id)
        if gap is None or gap.duration_ms <= 0:
            return 0.0
        raw_ranges = self.review_session.gap_heard_ranges.get(gap.gap_id, ())
        clipped: list[tuple[int, int]] = []
        for s, e in merge_intervals(raw_ranges):
            cs = max(gap.start_ms, int(s))
            ce = min(gap.end_ms, int(e))
            if ce > cs:
                clipped.append((cs, ce))
        if not clipped:
            return 0.0
        return min(1.0, total_interval_ms(clipped) / float(gap.duration_ms))

    def _unlink_marker_issue(self, marker: GapMarker) -> None:
        issue_id = str(marker.linked_issue_id or "").strip()
        if not issue_id:
            return
        self.missing_speech_issues = [
            iss
            for iss in self.missing_speech_issues
            if not (iss.issue_id == issue_id and iss.is_open)
        ]
        marker.linked_issue_id = None

    def _recompute_gap_status(self, gap_id: str) -> None:
        gap = self.get_gap_item(gap_id)
        if gap is None or gap.status == "stale":
            return
        markers = [m for m in self.review_session.gap_markers if m.gap_id == gap.gap_id]
        if any(m.is_exportable for m in markers):
            gap.status = "has_error"
            return
        # A stale historical marker is not evidence that the current gap is invalid.
        # Only reconciliation of source/neighbor bounds may stale the gap itself.
        if gap.gap_id in self.review_session.gap_skipped_ids:
            gap.status = "skipped"
            return
        if self.get_gap_heard_ratio(gap.gap_id) >= 0.85 or gap.status == "heard":
            gap.status = "heard"
            return
        gap.status = "unheard"

    def set_gap_scope(self, items: Sequence[GapScopeItem]) -> None:
        """Install/refresh Mode C gap scope snapshot, staling any orphaned markers cleanly."""
        new_scope = [copy.deepcopy(item) for item in (items or ()) if item.gap_id and item.end_ms > item.start_ms]
        old_heard = dict(self.review_session.gap_heard_ranges or {})
        new_by_id = {g.gap_id: g for g in new_scope}

        # Preserve prior status/heard data where exact gap bounds & neighbors match
        old_by_id = {g.gap_id: g for g in (self.review_session.gap_scope or ())}
        same_ids = set()
        for g in new_scope:
            prev = old_by_id.get(g.gap_id)
            if (
                prev is not None
                and prev.start_ms == g.start_ms
                and prev.end_ms == g.end_ms
                and prev.left_segment_id == g.left_segment_id
                and prev.right_segment_id == g.right_segment_id
                and prev.source_fingerprint == g.source_fingerprint
                and prev.status != "stale"
            ):
                same_ids.add(g.gap_id)
                g.status = prev.status

        valid_markers: list[GapMarker] = []
        kept_heard: dict[str, list[tuple[int, int]]] = {}
        for gid, ranges in old_heard.items():
            g = new_by_id.get(gid)
            if g is None or gid not in same_ids:
                continue
            clipped = [
                (max(g.start_ms, s), min(g.end_ms, e))
                for s, e in merge_intervals(ranges)
                if min(g.end_ms, e) > max(g.start_ms, s)
            ]
            if clipped:
                kept_heard[gid] = merge_intervals(clipped)

        for m in self.review_session.gap_markers:
            g = new_by_id.get(m.gap_id)
            if g is not None and m.gap_id in same_ids and m.start_ms >= g.start_ms and m.end_ms <= g.end_ms and m.status != "STALE":
                valid_markers.append(m)
            elif m.status != "DISMISSED":
                m.status = "STALE"
                self._unlink_marker_issue(m)
                valid_markers.append(m)

        self.review_session.gap_scope = new_scope
        self.review_session.gap_markers = valid_markers
        self.review_session.gap_heard_ranges = kept_heard
        self.review_session.gap_skipped_ids = [
            gid for gid in self.review_session.gap_skipped_ids if gid in same_ids
        ]
        for g in self.review_session.gap_scope:
            self._recompute_gap_status(g.gap_id)
        self.updated_at = _utc_now_iso()

    def activate_audio_audit_scope(self, items: Sequence[GapScopeItem]) -> list[str]:
        """Select new C regions without destroying previously reviewed regions or markers."""
        rs = self.review_session
        def identity(g):
            return (g.region_kind, g.source_fingerprint, g.left_segment_id,
                    g.right_segment_id, g.start_ms, g.end_ms, g.left_bound_ms, g.right_bound_ms)
        by_identity = {identity(g): g for g in rs.gap_scope}
        used = {g.gap_id for g in rs.gap_scope} | {m.gap_id for m in rs.gap_markers}
        ids = []
        for item in items:
            if not item.is_auditable:
                continue
            key = identity(item)
            old = by_identity.get(key)
            if old is None:
                old = copy.deepcopy(item)
                prefix = "S" if old.region_kind == "sub_audio" else "G"
                i = 1
                while f"{prefix}{i:02d}" in used:
                    i += 1
                old.gap_id = f"{prefix}{i:02d}"
                used.add(old.gap_id)
                rs.gap_scope.append(old)
                by_identity[key] = old
            else:
                old.left_stt, old.right_stt = item.left_stt, item.right_stt
            if old.gap_id not in ids:
                ids.append(old.gap_id)
        rs.c_active_region_ids = ids
        self.updated_at = _utc_now_iso()
        return ids

    def recover_unreviewed_markers(
        self, all_segments: Sequence[dict], *, duration_ms: int = 0,
        source_fingerprint: str = "",
    ) -> list[str]:
        """Recover only un-QCed legacy stale markers against exact live regions.

        Never recover QC, exported markers, changed media or ambiguous ranges.
        A legacy Gxx may have been reused; bind only to a unique valid gap.
        This is a migration/recovery path, not a general override of STALE.
        """
        from core.review.review_export_planner import build_audio_audit_scope

        fp = str(source_fingerprint or "")
        if not fp or fp != self.source_fingerprint:
            return []
        rs = self.review_session
        active = rs.c_active_region_ids
        if active == []:
            return []
        pending = [m for m in rs.gap_markers if m.status == "STALE" and not m.qc_tag
                   and not m.exported_at and not m.linked_issue_id and m.source_fingerprint == fp]
        candidates = []
        changed = False
        for g in rs.gap_scope:
            if g.status != "stale" and not any(g.start_ms <= m.start_ms < m.end_ms <= g.end_ms for m in pending):
                continue
            if not g.is_auditable or g.source_fingerprint != fp or not g.right_segment_id:
                continue
            if active is not None and g.gap_id not in active:
                continue
            try:
                live = build_audio_audit_scope(all_segments, [g.right_segment_id],
                    duration_ms=duration_ms, source_fingerprint=fp,
                    scope_kind=g.region_kind)
            except ValueError:
                continue
            exact = [x for x in live if x.region_kind == g.region_kind
                     and x.left_segment_id == g.left_segment_id
                     and x.right_segment_id == g.right_segment_id
                     and (x.start_ms, x.end_ms) == (g.start_ms, g.end_ms)
                     and (x.left_bound_ms, x.right_bound_ms) == (g.left_bound_ms, g.right_bound_ms)]
            if len(exact) != 1:
                continue
            # Exact unchanged live region: a historical stale flag alone is not a reason to lock it.
            if g.status == "stale":
                g.status = "unheard"
                self._recompute_gap_status(g.gap_id)
                changed = True
            candidates.append(g)
        recovered = []
        for marker in pending:
            parent = self.get_gap_item(marker.gap_id)
            matches = [g for g in candidates if g.start_ms <= marker.start_ms < marker.end_ms <= g.end_ms]
            if parent is not None and parent in matches:
                matches = [parent]
            else:
                # Only the old gap-only implementation reused Gxx identifiers.
                # Do not silently move an excerpt to a different subtitle region.
                if not marker.gap_id.startswith("G") or (parent and parent.region_kind != "gap"):
                    continue
                matches = [g for g in matches if g.region_kind == "gap"]
            if len(matches) != 1:
                continue
            g = matches[0]
            try:
                self._validate_marker_bounds(g.gap_id, marker.start_ms, marker.end_ms,
                                             exclude_marker_id=marker.marker_id)
            except ValueError:
                continue
            marker.gap_id = g.gap_id
            marker.status = "LOCKED"
            recovered.append(marker.marker_id)
            self._recompute_gap_status(g.gap_id)
        if recovered or changed:
            self.updated_at = _utc_now_iso()
        return recovered

    def discard_stale_audio_region(self, gap_id: str) -> None:
        """Explicit UI-confirmed discard; never deletes source subtitles."""
        rs = self.review_session
        gap = self.get_gap_item(gap_id)
        if gap is None or gap.status != "stale":
            raise ValueError("Chỉ được bỏ vùng lỗi thời.")
        for m in list(self.get_gap_markers(gap_id)):
            self.delete_gap_marker(m.marker_id)
        rs.gap_scope = [g for g in rs.gap_scope if g.gap_id != gap_id]
        rs.gap_heard_ranges.pop(gap_id, None)
        rs.gap_skipped_ids = [g for g in rs.gap_skipped_ids if g != gap_id]
        if rs.c_active_region_ids is not None:
            rs.c_active_region_ids = [g for g in rs.c_active_region_ids if g != gap_id]
        if rs.c_cursor.gap_id == gap_id:
            rs.c_cursor = ModeCCursor()
        self.updated_at = _utc_now_iso()

    def revalidate_gap(
        self, gap_id: str, all_segments: Sequence[dict], *, duration_ms: int = 0,
        source_fingerprint: str = "",
    ) -> GapScopeItem:
        """Rebuild one stale gap from the live full track, not from its saved timestamps.

        Keep historical markers stale; never auto-approve or export them again.
        A changed/ambiguous neighbor pair must be selected again in Mode A.
        """
        from core.review.review_export_planner import build_gap_audit_scope, build_audio_audit_scope

        old = self.get_gap_item(gap_id)
        if old is None or not old.right_segment_id:
            raise ValueError("Không tìm thấy hàng xóm của gap; hãy chọn lại câu ở chế độ A.")
        if old.status != "stale":
            raise ValueError("Gap hiện tại đã hợp lệ; không cần làm mới.")
        fp = str(source_fingerprint or self.source_fingerprint or "")
        if self.source_fingerprint and self.source_fingerprint != fp:
            raise ValueError("Phiên rà soát không khớp video nguồn hiện tại.")
        if old.source_fingerprint and old.source_fingerprint != fp:
            raise ValueError("Video nguồn đã thay đổi hoặc chưa xác minh; hãy mở lại phiên rà soát.")
        candidates = [g for g in build_audio_audit_scope(
            all_segments, [old.right_segment_id], duration_ms=duration_ms,
            source_fingerprint=fp, scope_kind="sub_audio" if old.region_kind == "sub_audio" else "gap",
        ) if g.region_kind == old.region_kind and g.left_segment_id == old.left_segment_id
            and g.right_segment_id == old.right_segment_id
            and g.start_ms < old.end_ms and g.end_ms > old.start_ms]
        exact = [g for g in candidates if (g.start_ms, g.end_ms) == (old.start_ms, old.end_ms)]
        if len(exact) == 1:
            fresh = exact[0]
        elif len(candidates) == 1:
            fresh = candidates[0]
        else:
            raise ValueError("Gap không còn hợp lệ (dưới 500ms, đổi hàng xóm hoặc tách nhiều vùng); hãy chọn lại câu ở A.")
        # Do not collide with another current gap fragment.
        if any(g.gap_id != gap_id and g.region_kind == "gap" and fresh.region_kind == "gap" and g.start_ms < fresh.end_ms and g.end_ms > fresh.start_ms
               for g in self.review_session.gap_scope):
            raise ValueError("Gap mới trùng vùng khác; hãy tạo lại phạm vi ở chế độ A.")
        fresh.gap_id = old.gap_id
        fresh.status = "unheard"
        for marker in self.get_gap_markers(gap_id):
            if marker.status != "DISMISSED":
                marker.status = "STALE"
                self._unlink_marker_issue(marker)
        self.review_session.gap_scope = [fresh if g.gap_id == gap_id else g
                                         for g in self.review_session.gap_scope]
        self.review_session.gap_heard_ranges.pop(gap_id, None)
        self.review_session.gap_skipped_ids = [gid for gid in self.review_session.gap_skipped_ids if gid != gap_id]
        self.updated_at = _utc_now_iso()
        return fresh

    def reuse_stale_marker(self, marker_id: str) -> GapMarker:
        """Explicitly reuse timestamps only, after a current gap was revalidated.

        The caller must request manual confirmation; old QC is never reused.
        """
        marker = self.get_gap_marker(marker_id)
        if marker is None or marker.status != "STALE":
            raise ValueError("Chỉ có thể dùng lại mốc của marker Stale.")
        gap = self._validate_marker_bounds(marker.gap_id, marker.start_ms, marker.end_ms,
                                           exclude_marker_id=marker.marker_id)
        if not (marker.source_fingerprint and gap.source_fingerprint
                and marker.source_fingerprint == gap.source_fingerprint == self.source_fingerprint):
            raise ValueError("Không xác minh được cùng video nguồn; hãy đánh dấu mới.")
        self._unlink_marker_issue(marker)
        marker.status = "LOCKED"
        marker.qc_tag = ""
        marker.exported_at = ""
        self._recompute_gap_status(gap.gap_id)
        self.updated_at = _utc_now_iso()
        return marker

    def _next_marker_id(self) -> str:
        used = {m.marker_id for m in self.review_session.gap_markers}
        idx = 1
        while f"M{idx:02d}" in used:
            idx += 1
        return f"M{idx:02d}"

    def _validate_marker_bounds(
        self,
        gap_id: str,
        start_ms: int,
        end_ms: int,
        *,
        exclude_marker_id: Optional[str] = None,
    ) -> GapScopeItem:
        gap = self.get_gap_item(gap_id)
        if gap is None:
            raise ValueError(f"Không tìm thấy Gap {gap_id!r} trong phiên rà soát.")
        if gap.status == "stale":
            raise ValueError(f"Gap {gap_id} đã lỗi thời (Stale) do timing phụ đề thay đổi.")
        s = int(start_ms)
        e = int(end_ms)
        if e <= s:
            raise ValueError("Thời gian kết thúc marker phải lớn hơn thời gian bắt đầu.")
        if s < gap.start_ms or e > gap.end_ms:
            raise ValueError(
                f"Mốc marker ({s}–{e}ms) nằm ngoài phạm vi Gap {gap_id} ({gap.start_ms}–{gap.end_ms}ms)."
            )
        for other in self.review_session.gap_markers:
            if other.gap_id != gap_id:
                continue
            if exclude_marker_id and other.marker_id == exclude_marker_id:
                continue
            if other.status not in ("LOCKED", "FLAGGED"):
                continue
            if s < other.end_ms and e > other.start_ms:
                raise ValueError(
                    f"Đoạn đánh dấu ({s}–{e}ms) chồng lấn với {other.marker_id} ({other.start_ms}–{other.end_ms}ms)."
                )
        return gap

    def add_gap_marker(
        self,
        gap_id: str,
        start_ms: int,
        end_ms: int,
        *,
        source_fingerprint: str = "",
        note: str = "",
    ) -> GapMarker:
        gap = self._validate_marker_bounds(gap_id, start_ms, end_ms)
        marker = GapMarker(
            marker_id=self._next_marker_id(),
            gap_id=gap.gap_id,
            start_ms=int(start_ms),
            end_ms=int(end_ms),
            status="LOCKED",
            qc_tag="",
            note=str(note or ""),
            source_fingerprint=str(source_fingerprint or gap.source_fingerprint or self.source_fingerprint or ""),
        )
        self.review_session.gap_markers.append(marker)
        self.review_session.gap_markers.sort(key=lambda m: (m.start_ms, m.end_ms, m.marker_id))
        self.updated_at = _utc_now_iso()
        return marker

    def update_gap_marker_timing(self, marker_id: str, start_ms: int, end_ms: int) -> GapMarker:
        marker = self.get_gap_marker(marker_id)
        if marker is None:
            raise ValueError(f"Không tìm thấy marker {marker_id!r}.")
        self._validate_marker_bounds(marker.gap_id, start_ms, end_ms, exclude_marker_id=marker.marker_id)
        marker.start_ms = int(start_ms)
        marker.end_ms = int(end_ms)
        marker.exported_at = ""
        # Rule T24: Editing timing of a FLAGGED marker requires re-QC before export
        if marker.status == "FLAGGED":
            marker.status = "LOCKED"
            marker.qc_tag = ""
        self._unlink_marker_issue(marker)
        self._recompute_gap_status(marker.gap_id)
        self.updated_at = _utc_now_iso()
        return marker

    def set_gap_marker_qc(
        self,
        marker_id: str,
        qc_tag: str,
        *,
        note: Optional[str] = None,
    ) -> GapMarker:
        marker = self.get_gap_marker(marker_id)
        if marker is None:
            raise ValueError(f"Không tìm thấy marker {marker_id!r}.")
        if marker.status == "STALE":
            raise ValueError(f"Marker {marker_id} đã ở trạng thái Stale và không thể xuất.")
        self._validate_marker_bounds(marker.gap_id, marker.start_ms, marker.end_ms,
                                     exclude_marker_id=marker.marker_id)
        tag = str(qc_tag or "").strip()
        if tag not in ("missing_speech", "needs_check"):
            raise ValueError(f"QC tag không hợp lệ cho gap marker: {qc_tag!r}")

        # An explicit re-QC is a new review decision, even after an earlier export.
        marker.exported_at = ""
        marker.status = "FLAGGED"
        marker.qc_tag = tag
        if note is not None:
            marker.note = str(note)

        # A marker within existing subtitle audio is a review excerpt, not proof of a new missing subtitle.
        if tag == "missing_speech" and self.get_gap_item(marker.gap_id).region_kind == "gap":
            linked = None
            if marker.linked_issue_id:
                linked = next(
                    (iss for iss in self.missing_speech_issues if iss.issue_id == marker.linked_issue_id),
                    None,
                )
            if linked is not None:
                linked.source_start_ms = int(marker.start_ms)
                linked.source_end_ms = int(marker.end_ms)
                linked.note = marker.note
            else:
                issue = self.add_missing_speech_issue(marker.start_ms, marker.end_ms, note=marker.note)
                marker.linked_issue_id = issue.issue_id
        else:
            self._unlink_marker_issue(marker)

        if marker.gap_id in self.review_session.gap_skipped_ids:
            self.review_session.gap_skipped_ids = [
                gid for gid in self.review_session.gap_skipped_ids if gid != marker.gap_id
            ]
        self._recompute_gap_status(marker.gap_id)
        self.updated_at = _utc_now_iso()
        return marker

    def dismiss_gap_marker(self, marker_id: str) -> Optional[GapMarker]:
        marker = self.get_gap_marker(marker_id)
        if marker is None:
            return None
        marker.status = "DISMISSED"
        marker.qc_tag = ""
        self._unlink_marker_issue(marker)
        self._recompute_gap_status(marker.gap_id)
        self.updated_at = _utc_now_iso()
        return marker

    def delete_gap_marker(self, marker_id: str) -> bool:
        marker = self.get_gap_marker(marker_id)
        if marker is None:
            return False
        gid = marker.gap_id
        self._unlink_marker_issue(marker)
        self.review_session.gap_markers = [
            m for m in self.review_session.gap_markers if m.marker_id != marker.marker_id
        ]
        self._recompute_gap_status(gid)
        self.updated_at = _utc_now_iso()
        return True

    def record_gap_heard_span(self, gap_id: str, start_ms: int, end_ms: int) -> None:
        """Record actual played audio span inside a gap (NEVER call on seek!)."""
        gap = self.get_gap_item(gap_id)
        if gap is None or gap.status == "stale":
            return
        cs = max(gap.start_ms, int(start_ms))
        ce = min(gap.end_ms, int(end_ms))
        if ce <= cs:
            return
        existing = self.review_session.gap_heard_ranges.get(gap.gap_id, [])
        self.review_session.gap_heard_ranges[gap.gap_id] = merge_intervals([*existing, (cs, ce)])
        if gap.status == "unheard" and self.get_gap_heard_ratio(gap.gap_id) >= 0.85:
            gap.status = "heard"

    def mark_gap_heard_or_skipped(self, gap_id: str, *, skipped: bool = False) -> None:
        gap = self.get_gap_item(gap_id)
        if gap is None or gap.status == "stale":
            return
        has_error = any(m.gap_id == gap.gap_id and m.is_exportable for m in self.review_session.gap_markers)
        if has_error:
            gap.status = "has_error"
            return
        if skipped:
            if gap.gap_id not in self.review_session.gap_skipped_ids:
                self.review_session.gap_skipped_ids.append(gap.gap_id)
            gap.status = "skipped"
        else:
            self.review_session.gap_skipped_ids = [
                gid for gid in self.review_session.gap_skipped_ids if gid != gap.gap_id
            ]
            gap.status = "heard"
        self.updated_at = _utc_now_iso()

    def reconcile_gap_scope_with_segments(
        self,
        all_segments: Sequence[dict],
        *,
        duration_ms: int = 0,
        source_fingerprint: str = "",
    ) -> list[str]:
        """Mark affected gaps & markers STALE if media or underlying subtitle timing changed (T39)."""
        if not self.review_session.gap_scope and not self.review_session.gap_markers:
            return []

        seg_bounds: dict[str, tuple[int, int]] = {}
        sub_intervals: list[tuple[int, int]] = []
        for idx, seg in enumerate(all_segments or ()):
            if not isinstance(seg, dict):
                continue
            sid = segment_stable_id(seg, idx)
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            s_ms = parse_time_to_ms(raw_s)
            e_ms = parse_time_to_ms(raw_e)
            if e_ms > s_ms:
                seg_bounds[sid] = (s_ms, e_ms)
                sub_intervals.append((s_ms, e_ms))
        sub_union = merge_intervals(sub_intervals)
        fp = str(source_fingerprint or self.source_fingerprint or "")
        dur = max(0, int(duration_ms or 0))

        staled_marker_ids: list[str] = []
        staled_gap_ids: set[str] = set()

        for gap in self.review_session.gap_scope:
            is_stale = False
            if fp and gap.source_fingerprint and fp != gap.source_fingerprint:
                is_stale = True
            if dur > 0 and gap.end_ms > dur:
                is_stale = True
            if gap.region_kind == "sub_audio":
                if seg_bounds.get(gap.right_segment_id) != (gap.start_ms, gap.end_ms):
                    is_stale = True
            if gap.region_kind == "gap" and gap.left_segment_id:
                lb = seg_bounds.get(gap.left_segment_id)
                expected_left = gap.left_bound_ms if gap.left_bound_ms is not None else gap.start_ms
                if lb is None or lb[1] != expected_left:
                    is_stale = True
            if gap.region_kind == "gap" and gap.right_segment_id:
                rb = seg_bounds.get(gap.right_segment_id)
                expected_right = gap.right_bound_ms if gap.right_bound_ms is not None else gap.end_ms
                if rb is None or rb[0] != expected_right:
                    is_stale = True
            if gap.region_kind == "gap" and any(us < gap.end_ms and ue > gap.start_ms for us, ue in sub_union):
                is_stale = True

            if is_stale:
                gap.status = "stale"
                staled_gap_ids.add(gap.gap_id)

        for marker in self.review_session.gap_markers:
            if marker.status == "DISMISSED":
                continue
            parent = self.get_gap_item(marker.gap_id)
            marker_stale = (parent is None or parent.status == "stale" or marker.gap_id in staled_gap_ids
                            or not (parent.start_ms <= marker.start_ms < marker.end_ms <= parent.end_ms))
            if fp and marker.source_fingerprint and fp != marker.source_fingerprint:
                marker_stale = True
            if parent is not None and parent.region_kind == "gap" and any(us < marker.end_ms and ue > marker.start_ms for us, ue in sub_union):
                marker_stale = True
            if marker_stale and marker.status != "STALE":
                marker.status = "STALE"
                self._unlink_marker_issue(marker)
                staled_marker_ids.append(marker.marker_id)

        if staled_marker_ids or staled_gap_ids:
            self.updated_at = _utc_now_iso()
        return staled_marker_ids

    def compute_metrics(
        self,
        current_segments: Sequence[dict],
        scope_duration_ms: int,
        *,
        scope_start_ms: int = 0,
        scope_end_ms: Optional[int] = None,
    ) -> ReviewMetrics:
        """Compute the two independent QC progress ratios (deleted IDs ignored)."""
        total = len(current_segments or ())
        counts = {st: 0 for st in ReviewStatus.ALL}
        for idx, seg in enumerate(current_segments or ()):
            sid = segment_stable_id(seg, idx)
            rec = self.records.get(sid)
            st = rec.status if rec is not None else ReviewStatus.PENDING
            counts[st] = counts.get(st, 0) + 1

        open_missing = sum(1 for issue in self.missing_speech_issues if issue.is_open)
        approved_ratio = (counts[ReviewStatus.APPROVED] / total) if total > 0 else None

        dur = max(0, int(scope_duration_ms or 0))
        if scope_end_ms is not None:
            s0 = max(0, int(scope_start_ms))
            s1 = max(s0, int(scope_end_ms))
            dur = s1 - s0
            clipped = []
            for a, b in merge_intervals(self.reviewed_ranges):
                ca, cb = max(a, s0), min(b, s1)
                if cb > ca:
                    clipped.append((ca, cb))
            reviewed_ms = total_interval_ms(clipped)
        else:
            reviewed_ms = min(dur, total_interval_ms(self.reviewed_ranges)) if dur > 0 else 0

        coverage_ratio = (reviewed_ms / dur) if dur > 0 else None

        return ReviewMetrics(
            total_subtitles=total,
            approved_count=counts[ReviewStatus.APPROVED],
            pending_count=counts[ReviewStatus.PENDING],
            previewed_count=counts[ReviewStatus.PREVIEWED],
            recheck_count=counts[ReviewStatus.RECHECK],
            needs_fix_count=counts[ReviewStatus.NEEDS_FIX],
            missing_speech_count=counts[ReviewStatus.MISSING_SPEECH],
            open_missing_issues=open_missing,
            approved_ratio=approved_ratio,
            reviewed_duration_ms=reviewed_ms,
            scope_duration_ms=dur,
            coverage_ratio=coverage_ratio,
        )

    def to_dict(self) -> dict:
        session_dict = self.review_session.to_dict()
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "source_fingerprint": self.source_fingerprint,
            "source_path": self.source_path,
            "active_subtitle_source_id": self.active_subtitle_source_id,
            "records": {sid: rec.to_dict() for sid, rec in self.records.items()},
            "missing_speech_issues": [i.to_dict() for i in self.missing_speech_issues],
            "reviewed_ranges": [[s, e] for s, e in merge_intervals(self.reviewed_ranges)],
            "audio_reviewed_ranges": [[s, e] for s, e in merge_intervals(self.audio_reviewed_ranges)],
            "played_ranges": [[s, e] for s, e in merge_intervals(self.played_ranges)],
            "review_session": session_dict,
            "cursor": {
                "mode": session_dict["mode"],
                "current_page": session_dict["current_page"],
                "turn_index": session_dict["turn_index"],
                "padding_budget_ms": session_dict["padding_budget_ms"],
                "selected_ids": list(session_dict["scope_ids"]),
                "review_position_ms": session_dict["review_position_ms"],
                "block_index": session_dict["block_index"],
            },
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ReviewSessionState":
        if not isinstance(data, dict):
            raise ValueError("Review state root must be a JSON object.")
        version = data.get("schema_version")
        if version != REVIEW_STATE_SCHEMA_VERSION:
            raise ValueError(f"Unsupported review_state schema_version: {version!r}")
        state = cls(
            project_id=str(data.get("project_id", "") or ""),
            source_fingerprint=str(data.get("source_fingerprint", "") or ""),
            source_path=str(data.get("source_path", "") or ""),
            active_subtitle_source_id=str(data.get("active_subtitle_source_id", "default") or "default"),
        )
        raw_records = data.get("records")
        if not isinstance(raw_records, dict):
            raise ValueError("Invalid 'records' field in review_state.json")
        for sid, rec_dict in raw_records.items():
            if not isinstance(rec_dict, dict):
                raise ValueError(f"Invalid record entry for {sid!r}")
            rec = SegmentReviewRecord.from_dict(rec_dict)
            rec.segment_id = str(sid)
            state.records[str(sid)] = rec

        raw_issues = data.get("missing_speech_issues", [])
        if not isinstance(raw_issues, list):
            raise ValueError("Invalid 'missing_speech_issues' field")
        state.missing_speech_issues = [
            MissingSpeechIssue.from_dict(item) for item in raw_issues if isinstance(item, dict)
        ]
        state.reviewed_ranges = merge_intervals(
            (int(p[0]), int(p[1])) for p in (data.get("reviewed_ranges") or []) if isinstance(p, (list, tuple)) and len(p) == 2
        )
        state.audio_reviewed_ranges = merge_intervals(
            (int(p[0]), int(p[1])) for p in (data.get("audio_reviewed_ranges") or []) if isinstance(p, (list, tuple)) and len(p) == 2
        )
        state.played_ranges = merge_intervals(
            (int(p[0]), int(p[1])) for p in (data.get("played_ranges") or []) if isinstance(p, (list, tuple)) and len(p) == 2
        )
        raw_session = data.get("review_session")
        if raw_session is not None:
            try:
                state.review_session = PersistedReviewSession.from_dict(raw_session)
            except (TypeError, ValueError) as exc:
                state.review_session = PersistedReviewSession()
                state._session_parse_warning = (
                    f"Dữ liệu phiên rà soát trong review_state.json bị lỗi ({exc}). "
                    "Đã giữ nguyên toàn bộ lịch sử QC hợp lệ và đặt phiên về trạng thái trống."
                )
        else:
            # Legacy sidecar (V1.1-V1.3 without review_session): map cursor cleanly, keep status='none'
            cursor = data.get("cursor") or {}
            if isinstance(cursor, dict):
                raw_mode = str(cursor.get("mode", "selected") or "selected").strip()
                if raw_mode == "selected_block":
                    raw_mode = "selected"
                if raw_mode not in VALID_REVIEW_MODES:
                    raw_mode = "selected"
                state.review_session = PersistedReviewSession(
                    status="none",
                    mode=raw_mode,
                    current_page=max(0, int(cursor.get("current_page", 0) or 0)),
                    turn_index=max(0, int(cursor.get("turn_index", 0) or 0)),
                    padding_budget_ms=int(cursor.get("padding_budget_ms", 4000) or 4000),
                    scope_ids=_dedupe_ordered_ids(cursor.get("selected_ids") or ()),
                    review_position_ms=max(0, int(cursor.get("review_position_ms", 0) or 0)),
                    block_index=max(0, int(cursor.get("block_index", 0) or 0)),
                )
        state.updated_at = str(data.get("updated_at") or _utc_now_iso())
        return state


@dataclass(frozen=True)
class ReviewStateLoadResult:
    state: ReviewSessionState
    loaded_from_disk: bool = False
    corrupt_error: Optional[str] = None
    corrupt_backup_path: Optional[str] = None
    identity_mismatch_reason: Optional[str] = None


@dataclass
class ReviewActivation:
    """In-memory runtime gate for an active Subtitle Final Review V1.2 session (never persisted)."""

    session_id: str
    epoch: int
    identity: tuple[str, str, str, str]
    selected_ids: list[str] = field(default_factory=list)
    active: bool = True


class ReviewStateStore:
    """Atomic persistence for `<project_dir>/review_state.json`."""

    @staticmethod
    def sidecar_path(project_dir: str) -> str:
        """Directly under project_dir (never appends an extra .ai-subtitle folder)."""
        return os.path.join(os.path.normpath(str(project_dir)), REVIEW_SIDECAR_FILENAME)

    @classmethod
    def save(cls, project_dir: str, state: ReviewSessionState) -> str:
        if not project_dir:
            raise ValueError("project_dir is required to save review_state.json")
        path = cls.sidecar_path(project_dir)
        state.updated_at = _utc_now_iso()
        atomic_save_json(path, state.to_dict())
        return path

    @classmethod
    def load(
        cls,
        project_dir: Optional[str],
        *,
        expected_project_id: str = "",
        expected_source_fingerprint: str = "",
        expected_source_path: str = "",
        expected_subtitle_source_id: str = "default",
    ) -> ReviewStateLoadResult:
        """Load sidecar safely:
        - Missing file -> fresh PENDING state, no error.
        - Corrupt JSON / invalid schema -> preserves corrupt file, returns fresh PENDING state + error.
        - Identity mismatch (project/source/subtitle-track) -> returns fresh PENDING state to prevent progress leak.
        """
        fresh = ReviewSessionState(
            project_id=expected_project_id,
            source_fingerprint=expected_source_fingerprint,
            source_path=expected_source_path,
            active_subtitle_source_id=expected_subtitle_source_id,
        )
        if not project_dir:
            return ReviewStateLoadResult(state=fresh, loaded_from_disk=False)

        path = cls.sidecar_path(project_dir)
        if not os.path.exists(path):
            return ReviewStateLoadResult(state=fresh, loaded_from_disk=False)

        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            loaded = ReviewSessionState.from_dict(raw)
        except Exception as exc:
            # Preserve the corrupt file intact (create a unique .corrupt backup if needed) — NEVER mark items approved!
            backup_path = None
            try:
                candidate = f"{path}.corrupt"
                if os.path.exists(candidate):
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
                    candidate = f"{path}.corrupt.{stamp}"
                shutil.copy2(path, candidate)
                backup_path = candidate
            except OSError:
                backup_path = path
            return ReviewStateLoadResult(
                state=fresh,
                loaded_from_disk=False,
                corrupt_error=f"File review_state.json bị hỏng ({exc}). Đã giữ nguyên file gốc để đối chiếu và đặt lại trạng thái về Chưa duyệt.",
                corrupt_backup_path=backup_path,
            )

        # Identity verification to avoid leaking progress across projects/sources/tracks
        if expected_project_id and loaded.project_id and loaded.project_id != expected_project_id:
            return ReviewStateLoadResult(
                state=fresh,
                loaded_from_disk=False,
                identity_mismatch_reason="project_id_mismatch",
            )
        if (
            expected_source_fingerprint
            and loaded.source_fingerprint
            and loaded.source_fingerprint != expected_source_fingerprint
        ):
            return ReviewStateLoadResult(
                state=fresh,
                loaded_from_disk=False,
                identity_mismatch_reason="source_fingerprint_mismatch",
            )
        if (
            expected_subtitle_source_id
            and loaded.active_subtitle_source_id
            and loaded.active_subtitle_source_id != expected_subtitle_source_id
        ):
            return ReviewStateLoadResult(
                state=fresh,
                loaded_from_disk=False,
                identity_mismatch_reason="subtitle_source_mismatch",
            )

        # Hydrate missing identity fields cleanly
        if expected_project_id and not loaded.project_id:
            loaded.project_id = expected_project_id
        if expected_source_fingerprint and not loaded.source_fingerprint:
            loaded.source_fingerprint = expected_source_fingerprint
        if expected_source_path and not loaded.source_path:
            loaded.source_path = expected_source_path
        if expected_subtitle_source_id and not loaded.active_subtitle_source_id:
            loaded.active_subtitle_source_id = expected_subtitle_source_id

        session_warn = getattr(loaded, "_session_parse_warning", None)
        if session_warn:
            backup_path = None
            try:
                candidate = f"{path}.corrupt"
                if os.path.exists(candidate):
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%f")
                    candidate = f"{path}.corrupt.{stamp}"
                shutil.copy2(path, candidate)
                backup_path = candidate
            except OSError:
                backup_path = path
            return ReviewStateLoadResult(
                state=loaded,
                loaded_from_disk=True,
                corrupt_error=session_warn,
                corrupt_backup_path=backup_path,
            )

        return ReviewStateLoadResult(state=loaded, loaded_from_disk=True)

    @classmethod
    def copy_for_save_as(
        cls,
        source_project_dir: Optional[str],
        dest_project_dir: str,
        *,
        new_project_id: Optional[str] = None,
        new_source_fingerprint: Optional[str] = None,
        new_source_path: Optional[str] = None,
        new_subtitle_source_id: Optional[str] = None,
        state_override: Optional[ReviewSessionState] = None,
    ) -> Optional[str]:
        """Clone review_state.json into a Save As target project directory with remapped identity."""
        if not dest_project_dir:
            return None
        try:
            if state_override is not None:
                state = copy.deepcopy(state_override)
            else:
                if not source_project_dir:
                    return None
                src_path = cls.sidecar_path(source_project_dir)
                if not os.path.exists(src_path):
                    return None
                with open(src_path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                state = ReviewSessionState.from_dict(data)

            if new_project_id:
                state.project_id = str(new_project_id)
            if new_source_fingerprint is not None:
                state.source_fingerprint = str(new_source_fingerprint)
            if new_source_path is not None:
                state.source_path = str(new_source_path)
            if new_subtitle_source_id is not None:
                state.active_subtitle_source_id = str(new_subtitle_source_id or "default")
            if state.review_session.status == "active":
                state.review_session.session_id = uuid.uuid4().hex
            return cls.save(dest_project_dir, state)
        except Exception:
            return None
