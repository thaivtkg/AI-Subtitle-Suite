"""Transient time range and uncovered-coverage validation for range generation."""

import re
from dataclasses import dataclass
from enum import Enum
from types import SimpleNamespace

from core.timeline.gaps import find_timeline_gaps


class GenerationRangeStatus(str, Enum):
    VALID = "VALID"
    NO_MEDIA = "NO_MEDIA"
    INVALID_FORMAT = "INVALID_FORMAT"
    OUT_OF_BOUNDS = "OUT_OF_BOUNDS"
    EMPTY_OR_REVERSED = "EMPTY_OR_REVERSED"
    OVERLAPS_SUBTITLE = "OVERLAPS_SUBTITLE"


@dataclass(frozen=True)
class GenerationRange:
    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True)
class GenerationRangeValidation:
    status: GenerationRangeStatus
    generation_range: GenerationRange | None = None


def _parse_fractional_ms(raw_frac: str | None) -> int:
    if not raw_frac:
        return 0
    return int(raw_frac.ljust(3, "0")[:3])


def parse_timecode_ms(value: str) -> int:
    """Parse SRT/short timecodes (HH:MM:SS,mmm | MM:SS.mmm | MM:SS | SS.mmm) into milliseconds."""
    if not isinstance(value, str):
        raise ValueError("Invalid timecode")
    text = value.strip()
    if not text:
        raise ValueError("Invalid timecode")

    # HH:MM:SS[,/.mmm]
    hms = re.fullmatch(r"(\d+):(\d{2}):(\d{2})(?:[,.](\d{1,3}))?", text)
    if hms:
        hours, minutes, seconds = int(hms.group(1)), int(hms.group(2)), int(hms.group(3))
        if minutes >= 60 or seconds >= 60:
            raise ValueError("Invalid timecode")
        return hours * 3600000 + minutes * 60000 + seconds * 1000 + _parse_fractional_ms(hms.group(4))

    # MM:SS[,/.mmm]
    ms = re.fullmatch(r"(\d{1,2}):(\d{2})(?:[,.](\d{1,3}))?", text)
    if ms:
        minutes, seconds = int(ms.group(1)), int(ms.group(2))
        if minutes >= 60 or seconds >= 60:
            raise ValueError("Invalid timecode")
        return minutes * 60000 + seconds * 1000 + _parse_fractional_ms(ms.group(3))

    # Plain seconds: SS or SS.mmm / SS,mmm
    sec = re.fullmatch(r"(\d+)(?:[,.](\d{1,3}))?", text)
    if sec:
        return int(sec.group(1)) * 1000 + _parse_fractional_ms(sec.group(2))

    raise ValueError("Invalid timecode")


def validate_generation_range(
    start_ms, end_ms, duration_ms: int, subtitle_segments=()
) -> GenerationRangeValidation:
    if duration_ms <= 0:
        return GenerationRangeValidation(GenerationRangeStatus.NO_MEDIA)
    try:
        start_ms, end_ms = int(start_ms), int(end_ms)
    except (TypeError, ValueError, OverflowError):
        return GenerationRangeValidation(GenerationRangeStatus.INVALID_FORMAT)
    if start_ms < 0 or end_ms > duration_ms:
        return GenerationRangeValidation(GenerationRangeStatus.OUT_OF_BOUNDS)
    if end_ms <= start_ms:
        return GenerationRangeValidation(GenerationRangeStatus.EMPTY_OR_REVERSED)

    generation_range = GenerationRange(start_ms, end_ms)
    coverage_segments = []
    for index, segment in enumerate(subtitle_segments or ()):
        if isinstance(segment, dict):
            start = segment.get("start_ms", segment.get("start"))
            end = segment.get("end_ms", segment.get("end"))
            segment_id = segment.get("id", index)
        else:
            start = getattr(segment, "start_ms", None)
            end = getattr(segment, "end_ms", None)
            segment_id = getattr(segment, "segment_id", index)
        coverage_segments.append(
            SimpleNamespace(start_ms=start, end_ms=end, segment_id=segment_id)
        )

    if not any(
        gap.start_ms <= start_ms and end_ms <= gap.end_ms
        for gap in find_timeline_gaps(duration_ms, coverage_segments)
    ):
        return GenerationRangeValidation(
            GenerationRangeStatus.OVERLAPS_SUBTITLE, generation_range
        )
    return GenerationRangeValidation(GenerationRangeStatus.VALID, generation_range)
