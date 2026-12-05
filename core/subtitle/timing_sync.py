from __future__ import annotations

from typing import Iterable, Sequence

from core.subtitle.subtitle_validator import SubtitleValidator


def _ms_to_srt_str(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _read_ms(seg: dict, key: str) -> int | None:
    ms_key = f"{key}_ms"
    if ms_key in seg and seg[ms_key] is not None:
        try:
            return int(seg[ms_key])
        except (TypeError, ValueError):
            pass
    return SubtitleValidator._to_ms(seg.get(key))


def _write_ms(seg: dict, key: str, value_ms: int) -> None:
    val = max(0, int(value_ms))
    raw = seg.get(key)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        seg[key] = val
    else:
        seg[key] = _ms_to_srt_str(val)
    ms_key = f"{key}_ms"
    if ms_key in seg:
        seg[ms_key] = val


def shift_segments(
    segments: Sequence[dict],
    delta_ms: int,
    *,
    indices: Iterable[int] | None = None,
    from_index: int | None = None,
    max_duration_ms: int = 0,
) -> tuple[list[dict], int]:
    """Return a new list with targeted segments shifted by delta_ms (clamped safely)."""
    result = [dict(seg) for seg in (segments or [])]
    delta = int(delta_ms or 0)
    if not result or delta == 0:
        return result, 0

    if indices is not None:
        target_indices = {int(i) for i in indices if 0 <= int(i) < len(result)}
    elif from_index is not None:
        start_i = max(0, int(from_index))
        target_indices = set(range(start_i, len(result)))
    else:
        target_indices = set(range(len(result)))

    limit = max(0, int(max_duration_ms or 0))
    shifted_count = 0
    for idx in sorted(target_indices):
        seg = result[idx]
        s = _read_ms(seg, "start")
        e = _read_ms(seg, "end")
        if s is None or e is None or e <= s:
            continue
        dur = e - s
        new_s = max(0, s + delta)
        new_e = new_s + dur
        if limit > 0 and new_e > limit:
            new_e = limit
            new_s = max(0, min(new_s, new_e - min(dur, 100)))
        if new_s != s or new_e != e:
            _write_ms(seg, "start", new_s)
            _write_ms(seg, "end", max(new_s + 1, new_e))
            shifted_count += 1
    return result, shifted_count


def ripple_shift_to_playhead(
    segments: Sequence[dict],
    anchor_index: int,
    playhead_ms: int,
    *,
    max_duration_ms: int = 0,
) -> tuple[list[dict], int, int]:
    """Shift anchor_index and all subsequent segments so anchor_index starts at playhead_ms."""
    segs = list(segments or [])
    if not (0 <= anchor_index < len(segs)):
        return [dict(seg) for seg in segs], 0, 0
    anchor_start = _read_ms(segs[anchor_index], "start")
    if anchor_start is None:
        return [dict(seg) for seg in segs], 0, 0
    delta_ms = max(0, int(playhead_ms)) - anchor_start
    if delta_ms == 0:
        return [dict(seg) for seg in segs], 0, 0
    updated, count = shift_segments(
        segs,
        delta_ms,
        from_index=anchor_index,
        max_duration_ms=max_duration_ms,
    )
    return updated, delta_ms, count


def two_point_sync(
    segments: Sequence[dict],
    idx1: int,
    target_start1_ms: int,
    idx2: int,
    target_start2_ms: int,
    *,
    max_duration_ms: int = 0,
) -> tuple[list[dict], float, int]:
    """Linearly rescale and offset all segments from two anchor start timestamps."""
    result = [dict(seg) for seg in (segments or [])]
    n = len(result)
    if n < 2 or not (0 <= idx1 < n) or not (0 <= idx2 < n) or idx1 == idx2:
        raise ValueError("Cần chọn 2 câu mốc khác nhau hợp lệ.")

    if idx1 > idx2:
        idx1, idx2 = idx2, idx1
        target_start1_ms, target_start2_ms = target_start2_ms, target_start1_ms

    orig1 = _read_ms(result[idx1], "start")
    orig2 = _read_ms(result[idx2], "start")
    if orig1 is None or orig2 is None or orig2 <= orig1:
        raise ValueError("Mốc thời gian của 2 câu gốc không hợp lệ (câu 2 phải sau câu 1).")

    t1 = max(0, int(target_start1_ms))
    t2 = max(0, int(target_start2_ms))
    if t2 <= t1:
        raise ValueError("Mốc đích của câu 2 phải lớn hơn mốc đích của câu 1.")

    scale = (t2 - t1) / float(orig2 - orig1)
    limit = max(0, int(max_duration_ms or 0))
    updated_count = 0

    for seg in result:
        s = _read_ms(seg, "start")
        e = _read_ms(seg, "end")
        if s is None or e is None or e <= s:
            continue
        new_s = max(0, int(round(t1 + (s - orig1) * scale)))
        new_e = max(new_s + 100, int(round(t1 + (e - orig1) * scale)))
        if limit > 0 and new_e > limit:
            new_e = limit
            new_s = max(0, min(new_s, new_e - 100))
        if new_s != s or new_e != e:
            _write_ms(seg, "start", new_s)
            _write_ms(seg, "end", max(new_s + 1, new_e))
            updated_count += 1

    return result, scale, updated_count


def extract_speech_intervals_from_peaks(
    peaks,
    duration_ms: int,
    *,
    min_speech_ms: int = 120,
    merge_gap_ms: int = 160,
) -> list[tuple[int, int]]:
    """Derive acoustic speech/energy intervals (start_ms, end_ms) from normalized waveform peaks."""
    if peaks is None or duration_ms <= 0:
        return []
    import numpy as np

    arr = np.asarray(peaks, dtype=np.float32)
    if arr.size == 0:
        return []
    if arr.ndim == 2 and arr.shape[1] >= 2:
        amps = np.maximum(np.abs(arr[:, 0]), np.abs(arr[:, 1]))
    else:
        amps = np.abs(arr.reshape(-1))
    count = int(amps.shape[0])
    if count == 0:
        return []

    noise_floor = float(np.percentile(amps, 25))
    peak_level = float(np.percentile(amps, 90))
    if peak_level <= 1e-4:
        return []
    threshold = max(0.06, noise_floor + (peak_level - noise_floor) * 0.22)
    active = amps >= threshold
    ms_per_bin = float(duration_ms) / float(count)

    raw_intervals: list[tuple[int, int]] = []
    in_run = False
    run_start = 0
    for i, flag in enumerate(active):
        if flag and not in_run:
            run_start = i
            in_run = True
        elif not flag and in_run:
            s_ms = int(round(run_start * ms_per_bin))
            e_ms = int(round(i * ms_per_bin))
            raw_intervals.append((s_ms, e_ms))
            in_run = False
    if in_run:
        raw_intervals.append((int(round(run_start * ms_per_bin)), int(duration_ms)))

    if not raw_intervals:
        return []

    merged: list[tuple[int, int]] = [raw_intervals[0]]
    for s_ms, e_ms in raw_intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s_ms - prev_e <= merge_gap_ms:
            merged[-1] = (prev_s, max(prev_e, e_ms))
        else:
            merged.append((s_ms, e_ms))

    return [(s, e) for s, e in merged if (e - s) >= min_speech_ms]


def snap_segments_to_speech(
    segments: Sequence[dict],
    speech_intervals: Sequence[tuple[int, int]],
    *,
    indices: Iterable[int] | None = None,
    max_shift_ms: int = 400,
    min_gap_ms: int = 20,
    min_duration_ms: int = 250,
) -> tuple[list[dict], int]:
    """Snap segment Start/End edges to nearby speech boundaries within ±max_shift_ms without creating overlaps."""
    result = [dict(seg) for seg in (segments or [])]
    intervals = sorted((int(s), int(e)) for s, e in (speech_intervals or []) if int(e) > int(s))
    if not result or not intervals:
        return result, 0

    max_shift = max(1, int(max_shift_ms))
    min_gap = max(0, int(min_gap_ms))
    min_dur = max(100, int(min_duration_ms))

    if indices is None:
        target_indices = list(range(len(result)))
    else:
        target_indices = sorted({int(i) for i in indices if 0 <= int(i) < len(result)})

    starts = [iv[0] for iv in intervals]
    ends = [iv[1] for iv in intervals]

    snapped_count = 0
    for idx in target_indices:
        seg = result[idx]
        s = _read_ms(seg, "start")
        e = _read_ms(seg, "end")
        if s is None or e is None or e <= s:
            continue

        prev_end = _read_ms(result[idx - 1], "end") if idx > 0 else None
        next_start = _read_ms(result[idx + 1], "start") if idx + 1 < len(result) else None

        low_bound = max(0, (prev_end + min_gap) if (prev_end is not None and prev_end <= s) else 0)
        high_bound = (next_start - min_gap) if (next_start is not None and next_start >= e) else None

        best_s = s
        best_s_diff = max_shift + 1
        for cand_s in starts:
            diff = abs(cand_s - s)
            if diff <= max_shift and diff < best_s_diff and cand_s >= low_bound:
                best_s = cand_s
                best_s_diff = diff

        best_e = e
        best_e_diff = max_shift + 1
        for cand_e in ends:
            diff = abs(cand_e - e)
            if diff <= max_shift and diff < best_e_diff and (high_bound is None or cand_e <= high_bound):
                best_e = cand_e
                best_e_diff = diff

        if best_e - best_s < min_dur:
            # Keep original edge if snapping would collapse the segment
            if best_e - s >= min_dur:
                best_s = s
            elif e - best_s >= min_dur:
                best_e = e
            else:
                best_s, best_e = s, e

        if best_s != s or best_e != e:
            _write_ms(seg, "start", best_s)
            _write_ms(seg, "end", best_e)
            snapped_count += 1

    return result, snapped_count
