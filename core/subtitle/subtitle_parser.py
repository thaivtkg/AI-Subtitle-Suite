import hashlib
import re


def _stable_srt_segment_id(
    start_ms: int,
    end_ms: int,
    text: str,
    seen_counts: dict[tuple[int, int, str], int],
) -> str:
    """Deterministic 32-hex ID so reloading the same SRT preserves Review QC bindings."""
    norm_text = " ".join(str(text or "").strip().split())
    key = (int(start_ms), int(end_ms), norm_text)
    occ = seen_counts.get(key, 0)
    seen_counts[key] = occ + 1
    payload = f"srt|{key[0]}|{key[1]}|{key[2]}|{occ}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:32]


def _to_ms(value):
    match = re.fullmatch(r"^(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})$", value.strip())
    if not match:
        raise ValueError(f"Invalid SRT timestamp: {value}")
    h_str, m_str, s_str, ms_str = match.groups()
    h = int(h_str) if h_str is not None else 0
    m, s, ms = int(m_str), int(s_str), int(ms_str.ljust(3, '0'))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def parse_srt_content(content: str) -> list[dict]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    pattern = re.compile(
        r"(?:^|\n+)(?:[ \t]*(\d+)[ \t]*\n)?"
        r"[ \t]*((?:(?:\d+:)?\d{1,2}:\d{2}[,.]\d{1,3})[ \t]*-->[ \t]*(?:(?:\d+:)?\d{1,2}:\d{2}[,.]\d{1,3}))[ \t]*(?:\n|\Z)"
        r"([\s\S]*?)(?=(?:\n+[ \t]*(?:\d+[ \t]*\n)?[ \t]*(?:(?:\d+:)?\d{1,2}:\d{2}[,.]\d{1,3})[ \t]*-->)|\Z)"
    )
    matches = list(pattern.finditer(normalized))
    seen_counts: dict[tuple[int, int, str], int] = {}
    if matches:
        segments = []
        for match in matches:
            _, ts, txt = match.groups()
            start, end = (part.strip() for part in ts.split("-->", 1))
            start_ms = _to_ms(start)
            end_ms = _to_ms(end)
            clean_text = txt.strip()
            segments.append({
                "id": _stable_srt_segment_id(start_ms, end_ms, clean_text, seen_counts),
                "stt": str(len(segments) + 1),
                "start": start_ms,
                "end": end_ms,
                "text": clean_text,
                "status": "draft",
                "metadata": {"type": "normal"},
            })
        return segments

    segments = []
    for block in re.split(r"\n{2,}", normalized):
        lines = block.splitlines()
        if not lines:
            continue
        if "-->" in lines[0]:
            ts_line = lines[0]
            text_lines = lines[1:]
        elif len(lines) >= 2 and "-->" in lines[1]:
            ts_line = lines[1]
            text_lines = lines[2:]
        else:
            continue
        start, end = (part.strip() for part in ts_line.split("-->", 1))
        start_ms = _to_ms(start)
        end_ms = _to_ms(end)
        clean_text = "\n".join(text_lines).strip()
        segments.append({
            "id": _stable_srt_segment_id(start_ms, end_ms, clean_text, seen_counts),
            "stt": str(len(segments) + 1),
            "start": start_ms,
            "end": end_ms,
            "text": clean_text,
            "status": "draft",
            "metadata": {"type": "normal"},
        })
    return segments
