import re
from dataclasses import dataclass
from enum import Enum, auto

from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import Severity
from core.subtitle.validation_policy import ValidationProfile


_PLACEHOLDER_TEXT = "[ Chưa có nội dung ]"
_UNTRANSLATED_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]")


def _ms_to_srt_str(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


class QualitySeverity(Enum):
    INFO = auto()
    WARNING = auto()
    ERROR = auto()


@dataclass(frozen=True)
class QualityIssue:
    subtitle_index: int
    rule_id: str
    severity: QualitySeverity
    message: str
    actual_value: object = None
    expected_value: object = None


class SubtitleQualityAnalyzer:
    PROFILE = ValidationProfile(
        min_duration_ms=800,
        max_duration_ms=7000,
        max_cps=20.0,
        max_chars_per_line=42,
        max_lines=2,
        small_gap_ms=100,
        overlap_severity=Severity.ERROR,
        report_overlap_on_both_segments=False,
        count_newlines_in_cps=False,
    )

    _RULE_IDS = {
        "INVALID_TIMESTAMP_FORMAT": "invalid_timestamp_format",
        "INVALID_START": "invalid_start",
        "INVALID_RANGE": "invalid_range",
        "OUT_OF_VIDEO_RANGE": "out_of_video_range",
        "EMPTY_TEXT": "empty_text",
        "HIGH_CPS": "reading_speed",
        "TOO_SHORT": "duration_too_short",
        "TOO_LONG": "duration_too_long",
        "LINE_TOO_LONG": "line_too_long",
        "TOO_MANY_LINES": "too_many_lines",
        "OVERLAP": "subtitle_overlap",
        "SMALL_GAP": "gap_too_small",
    }

    _TEXT_DEPENDENT_CODES = frozenset({"HIGH_CPS", "LINE_TOO_LONG", "TOO_MANY_LINES"})

    @classmethod
    def _is_empty_or_placeholder(cls, raw_text: object) -> bool:
        stripped = str(raw_text or "").strip()
        return not stripped or stripped == _PLACEHOLDER_TEXT

    @classmethod
    def _extract_values(
        cls, code: str, index: int, segments: list[dict], video_duration_ms: int
    ) -> tuple[object, object]:
        seg = segments[index]
        raw_start, raw_end = seg.get("start"), seg.get("end")
        start = SubtitleValidator._to_ms(raw_start) if raw_start is not None else None
        end = SubtitleValidator._to_ms(raw_end) if raw_end is not None else None
        duration = (end - start) if (start is not None and end is not None) else None
        text = str(seg.get("text", "") or "").strip()

        if code == "INVALID_TIMESTAMP_FORMAT":
            return (raw_start, raw_end), "HH:MM:SS,mmm"
        if code == "INVALID_START":
            return start, 0
        if code == "INVALID_RANGE":
            return duration, "> 0"
        if code == "OUT_OF_VIDEO_RANGE":
            return end, video_duration_ms
        if code == "EMPTY_TEXT":
            return "", "non-empty"
        if code == "HIGH_CPS":
            visible = text if cls.PROFILE.count_newlines_in_cps else text.replace("\r", "").replace("\n", "")
            cps = round(len(visible) / (duration / 1000.0), 2) if duration and duration > 0 else None
            return cps, cls.PROFILE.max_cps
        if code == "TOO_SHORT":
            return duration, cls.PROFILE.min_duration_ms
        if code == "TOO_LONG":
            return duration, cls.PROFILE.max_duration_ms
        if code == "LINE_TOO_LONG":
            return max((len(ln) for ln in text.splitlines()), default=0), cls.PROFILE.max_chars_per_line
        if code == "TOO_MANY_LINES":
            return len(text.splitlines()), cls.PROFILE.max_lines
        if code == "OVERLAP" and index + 1 < len(segments):
            next_start = SubtitleValidator._to_ms(segments[index + 1].get("start"))
            overlap_ms = (end - next_start) if (end is not None and next_start is not None) else None
            return overlap_ms, 0
        if code == "SMALL_GAP" and index + 1 < len(segments):
            next_start = SubtitleValidator._to_ms(segments[index + 1].get("start"))
            gap_ms = (next_start - end) if (end is not None and next_start is not None) else None
            return gap_ms, cls.PROFILE.small_gap_ms
        return None, None

    @classmethod
    def _collect_info_issues(cls, index: int, raw_text: str) -> list[QualityIssue]:
        if cls._is_empty_or_placeholder(raw_text):
            return []
        info_issues: list[QualityIssue] = []

        # 1. trailing_period: dấu chấm đơn cuối câu (bỏ qua .., ..., …)
        rstrip_text = raw_text.rstrip()
        if rstrip_text.endswith(".") and not rstrip_text.endswith(".."):
            info_issues.append(
                QualityIssue(
                    subtitle_index=index,
                    rule_id="trailing_period",
                    severity=QualitySeverity.INFO,
                    message="Dấu chấm thừa ở cuối câu",
                    actual_value=".",
                    expected_value="",
                )
            )

        # 2. untranslated_text: còn ký tự Hiragana / Katakana / Kanji
        cjk_matches = _UNTRANSLATED_RE.findall(raw_text)
        if cjk_matches:
            info_issues.append(
                QualityIssue(
                    subtitle_index=index,
                    rule_id="untranslated_text",
                    severity=QualitySeverity.INFO,
                    message=f"Còn {len(cjk_matches)} ký tự tiếng Nhật/CJK chưa dịch",
                    actual_value=len(cjk_matches),
                    expected_value=0,
                )
            )

        # 3. whitespace_issue: khoảng trắng kép, tab, dòng trắng xen giữa, hoặc khoảng trắng thừa đầu/cuối dòng
        normalized_newlines = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized_newlines.split("\n")
        has_double_space = "  " in normalized_newlines or "\t" in normalized_newlines
        has_blank_line = any(ln.strip() == "" for ln in lines)
        has_edge_space = any(ln != ln.strip() for ln in lines)
        if has_double_space or has_blank_line or has_edge_space:
            cleaned = "\n".join(re.sub(r"[ \t]{2,}", " ", ln.strip()) for ln in lines if ln.strip())
            info_issues.append(
                QualityIssue(
                    subtitle_index=index,
                    rule_id="whitespace_issue",
                    severity=QualitySeverity.INFO,
                    message="Có khoảng trắng thừa hoặc dòng trắng xen giữa",
                    actual_value=raw_text,
                    expected_value=cleaned,
                )
            )

        return info_issues

    @classmethod
    def analyze(cls, subtitles, video_duration_ms: int = 0) -> list[QualityIssue]:
        segments = list(subtitles or [])
        duration_limit = max(0, int(video_duration_ms or 0))
        indexed = SubtitleValidator.validate_all(
            segments,
            video_duration_ms=duration_limit,
            profile=cls.PROFILE,
        )
        issues: list[QualityIssue] = []
        for index, seg in enumerate(segments):
            raw_text = str(seg.get("text", "") or "")
            is_placeholder = raw_text.strip() == _PLACEHOLDER_TEXT
            emitted_empty = False
            for issue in indexed.get(index, []):
                if is_placeholder and issue.code in cls._TEXT_DEPENDENT_CODES:
                    continue
                rule_id = cls._RULE_IDS.get(issue.code)
                if rule_id is None:
                    continue
                if issue.code == "EMPTY_TEXT":
                    emitted_empty = True
                actual, expected = cls._extract_values(issue.code, index, segments, duration_limit)
                issues.append(
                    QualityIssue(
                        subtitle_index=index,
                        rule_id=rule_id,
                        severity=cls._severity(issue.severity),
                        message=issue.message,
                        actual_value=actual,
                        expected_value=expected,
                    )
                )
            if is_placeholder and not emitted_empty:
                issues.append(
                    QualityIssue(
                        subtitle_index=index,
                        rule_id="empty_text",
                        severity=QualitySeverity.WARNING,
                        message="Phụ đề trống",
                        actual_value="",
                        expected_value="non-empty",
                    )
                )
            issues.extend(cls._collect_info_issues(index, raw_text))
        return issues

    @classmethod
    def fix_small_gaps(cls, subtitles) -> tuple[list[dict], int]:
        """Return a new segment list with small gaps (0 < gap < 100ms) closed to 0ms (or widened to 100ms if closing exceeds max duration)."""
        result = [dict(seg) for seg in (subtitles or [])]
        fixed_count = 0
        small_gap = cls.PROFILE.small_gap_ms or 100
        min_dur = cls.PROFILE.min_duration_ms
        max_dur = cls.PROFILE.max_duration_ms

        for index in range(len(result) - 1):
            cur = result[index]
            nxt = result[index + 1]
            cur_start = SubtitleValidator._to_ms(cur.get("start"))
            cur_end = SubtitleValidator._to_ms(cur.get("end"))
            next_start = SubtitleValidator._to_ms(nxt.get("start"))
            if cur_start is None or cur_end is None or next_start is None:
                continue
            gap = next_start - cur_end
            if not (0 < gap < small_gap):
                continue

            cur_dur = cur_end - cur_start
            if cur_dur + gap <= max_dur:
                new_end = next_start
            elif (next_start - small_gap) - cur_start >= min_dur:
                new_end = next_start - small_gap
            else:
                new_end = next_start

            raw_end = cur.get("end")
            if isinstance(raw_end, (int, float)) and not isinstance(raw_end, bool):
                cur["end"] = int(new_end)
            else:
                cur["end"] = _ms_to_srt_str(new_end)
            if "end_ms" in cur:
                cur["end_ms"] = int(new_end)
            fixed_count += 1

        return result, fixed_count

    @staticmethod
    def _severity(severity: Severity) -> QualitySeverity:
        return QualitySeverity[severity.name]
