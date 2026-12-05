"""Continuous Context inter-segment gap audio export and conditional V2.1 map generation."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Callable, Sequence
import wave

from core.runtime.runtime_paths import RuntimePaths

DEFAULT_MIN_GAP_MS = 1
DEFAULT_GAP_CONTEXT_MS = 1000
DEFAULT_GAP_SEP_MS = 500
DEFAULT_GAP_TICK_SEP_MS = DEFAULT_GAP_SEP_MS
DEFAULT_MAP_MIN_DURATION_MS = 60_000
DEFAULT_MAX_BLOCK_MS = 15_000
DEFAULT_SPLIT_OVERLAP_MS = 1_000
DEFAULT_SPLIT_TAIL_MERGE_MS = 3_000


@dataclass
class GapBlock:
    code: str
    video_start_ms: int
    video_end_ms: int
    file_start_ms: float = 0.0
    file_end_ms: float = 0.0
    core_gaps: list[tuple[int, int, int, int]] = field(default_factory=list)


def ms_to_srt_ts(ms: float) -> str:
    ms_int = max(0, int(round(ms)))
    h, rem = divmod(ms_int, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, rem = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


def ms_to_mmss(ms: float) -> str:
    ms_int = max(0, int(round(ms)))
    m, rem = divmod(ms_int, 60_000)
    s, rem = divmod(rem, 1_000)
    return f"{m:02d}:{s:02d},{rem:03d}"


def ms_to_filename_ts(ms: float) -> str:
    ms_int = max(0, int(round(ms)))
    h, rem = divmod(ms_int, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, rem = divmod(rem, 1_000)
    return f"{h:02d}-{m:02d}-{s:02d}-{rem:03d}"


def format_signed_offset(offset_ms: float) -> str:
    sign = "+" if offset_ms >= 0 else "-"
    return f"{sign}{ms_to_srt_ts(abs(offset_ms))}"


_format_signed_offset = format_signed_offset


def _vid_to_file_ms(blk: GapBlock, vid_ms: int) -> float:
    rel_ms = float(vid_ms - blk.video_start_ms)
    return max(blk.file_start_ms, min(blk.file_end_ms, blk.file_start_ms + rel_ms))


def split_window_ranges(
    start_ms: int,
    end_ms: int,
    *,
    max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
    tail_merge_ms: int = DEFAULT_SPLIT_TAIL_MERGE_MS,
) -> list[tuple[int, int]]:
    """Split a long interval into <=max_block_ms windows with overlap and tail-merge (no audio dropped)."""
    s = max(0, int(start_ms))
    e = max(s, int(end_ms))
    if e <= s:
        return []
    safe_max = max(0, int(max_block_ms or 0))
    if safe_max <= 0:
        return [(s, e)]
    safe_overlap = max(0, min(int(split_overlap_ms or 0), safe_max // 3))
    safe_tail = max(0, min(int(tail_merge_ms or 0), safe_max // 3))
    if (e - s) <= (safe_max + safe_tail):
        return [(s, e)]
    step_ms = max(1_000, safe_max - safe_overlap)
    ranges: list[tuple[int, int]] = []
    cur = s
    while cur < e:
        if (e - cur) <= (safe_max + safe_tail):
            ranges.append((cur, e))
            break
        ranges.append((cur, cur + safe_max))
        cur += step_ms
    return ranges


def build_continuous_gap_blocks(
    gap_spans: Sequence[tuple[int, int, int, int]],
    *,
    context_ms: int = DEFAULT_GAP_CONTEXT_MS,
    video_duration_ms: int = 0,
    min_gap_ms: int = DEFAULT_MIN_GAP_MS,
    max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
    tail_merge_ms: int = DEFAULT_SPLIT_TAIL_MERGE_MS,
) -> list[GapBlock]:
    """Expand each valid gap by +-context_ms, merge overlaps, and window long blocks with overlap."""
    safe_min_gap = max(1, int(min_gap_ms))
    safe_ctx = max(0, int(context_ms))
    safe_dur = max(0, int(video_duration_ms))
    safe_max_blk = max(0, int(max_block_ms or 0))

    expanded: list[tuple[int, int, tuple[int, int, int, int]]] = []
    for p, n, s, e in gap_spans:
        g_start = int(s)
        g_end = int(e)
        if g_end - g_start < safe_min_gap:
            continue
        exp_s = max(0, g_start - safe_ctx)
        exp_e = g_end + safe_ctx
        if safe_dur > 0:
            exp_e = min(safe_dur, exp_e)
            exp_s = min(exp_s, exp_e)
        if exp_e <= exp_s:
            continue
        expanded.append((exp_s, exp_e, (int(p), int(n), g_start, g_end)))

    if not expanded:
        return []

    expanded.sort(key=lambda item: (item[0], item[1], item[2][2], item[2][3], item[2][0]))

    merged: list[tuple[int, int, list[tuple[int, int, int, int]]]] = []
    cur_s, cur_e, first_core = expanded[0]
    cur_cores = [first_core]
    for next_s, next_e, core in expanded[1:]:
        if next_s <= cur_e:
            cur_e = max(cur_e, next_e)
            cur_cores.append(core)
        else:
            merged.append((cur_s, cur_e, cur_cores))
            cur_s, cur_e = next_s, next_e
            cur_cores = [core]
    merged.append((cur_s, cur_e, cur_cores))

    blocks: list[GapBlock] = []
    for idx, (blk_s, blk_e, cores) in enumerate(merged, start=1):
        ordered_cores = sorted(cores, key=lambda c: (c[2], c[3], c[0]))
        sub_ranges = split_window_ranges(
            blk_s,
            blk_e,
            max_block_ms=safe_max_blk,
            split_overlap_ms=split_overlap_ms,
            tail_merge_ms=tail_merge_ms,
        )
        if len(sub_ranges) > 1:
            for sub_idx, (sub_s, sub_e) in enumerate(sub_ranges, start=1):
                sub_cores: list[tuple[int, int, int, int]] = []
                for prev_i, next_i, c_s, c_e in ordered_cores:
                    clip_s = max(c_s, sub_s)
                    clip_e = min(c_e, sub_e)
                    if clip_e > clip_s:
                        sub_cores.append((prev_i, next_i, clip_s, clip_e))
                blocks.append(
                    GapBlock(
                        code=f"B{idx:02d}_{sub_idx:02d}",
                        video_start_ms=sub_s,
                        video_end_ms=sub_e,
                        core_gaps=sub_cores,
                    )
                )
        else:
            blocks.append(
                GapBlock(
                    code=f"B{idx:02d}",
                    video_start_ms=blk_s,
                    video_end_ms=blk_e,
                    core_gaps=ordered_cores,
                )
            )
    return blocks


def _format_block_wav_entries(blk: GapBlock) -> list[str]:
    """Break a block into exact WAV <-> VIDEO spans (PAD_HEAD, GAP, bridged SUB, PAD_TAIL)."""
    entries: list[tuple[str, int, int]] = []
    cursor = blk.video_start_ms

    if not blk.core_gaps:
        entries.append(("CONTEXT", blk.video_start_ms, blk.video_end_ms))
    else:
        ordered = sorted(blk.core_gaps, key=lambda c: (c[2], c[3], c[0]))
        prev_next_stt: int | None = None
        for idx, (prev_i, next_i, core_s, core_e) in enumerate(ordered):
            seg_s = max(blk.video_start_ms, core_s)
            seg_e = min(blk.video_end_ms, core_e)
            if seg_s > cursor:
                if idx == 0:
                    entries.append((f"PAD_HEAD (#{prev_i})", cursor, seg_s))
                else:
                    if prev_next_stt is not None and prev_next_stt != prev_i:
                        sub_lbl = f"SUB #{prev_next_stt}-#{prev_i} (co san)"
                    else:
                        sub_lbl = f"SUB #{prev_i} (co san)"
                    entries.append((sub_lbl, cursor, seg_s))
            if seg_e > max(cursor, seg_s):
                entries.append((f"#{prev_i} -> #{next_i}", max(cursor, seg_s), seg_e))
                cursor = seg_e
            prev_next_stt = next_i

        if cursor < blk.video_end_ms:
            last_next = ordered[-1][1]
            entries.append((f"PAD_TAIL (#{last_next})", cursor, blk.video_end_ms))

    formatted: list[str] = []
    for label, vid_s, vid_e in entries:
        wav_s = _vid_to_file_ms(blk, vid_s)
        wav_e = _vid_to_file_ms(blk, vid_e)
        formatted.append(
            f"  - {label:<18} | WAV {ms_to_srt_ts(wav_s)} --> {ms_to_srt_ts(wav_e)} "
            f"| VID {ms_to_srt_ts(vid_s)} --> {ms_to_srt_ts(vid_e)}"
        )
    return formatted


def format_gap_map_v2_text(
    out_audio_name: str,
    blocks: Sequence[GapBlock],
    sep_ms: float,
    context_ms: int = DEFAULT_GAP_CONTEXT_MS,
    *,
    max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
) -> str:
    """Format the V2.1 continuous-context gap_xxx_map.txt with exact WAV <-> VIDEO mapping."""
    lines = [
        (
            f"# GAP MAP V2.1 | mode=continuous_context | context={int(context_ms)}ms "
            f"| max_block={int(max_block_ms)}ms | overlap={int(split_overlap_ms)}ms "
            f"| sep={int(round(sep_ms))}ms | tick=false | fade=0ms"
        ),
        f"# FILE: {out_audio_name} | blocks={len(blocks)} | formula: VIDEO = WAV + OFFSET",
    ]
    for blk in blocks:
        offset_ms = float(blk.video_start_ms) - float(blk.file_start_ms)
        lines.extend(
            [
                f"[{blk.code}]",
                f"FILE_START:  {ms_to_srt_ts(blk.file_start_ms)}",
                f"FILE_END:    {ms_to_srt_ts(blk.file_end_ms)}",
                f"VIDEO_START: {ms_to_srt_ts(blk.video_start_ms)}",
                f"VIDEO_END:   {ms_to_srt_ts(blk.video_end_ms)}",
                f"OFFSET:      {format_signed_offset(offset_ms)} (VIDEO = WAV + OFFSET)",
                "CORE_GAPS:",
            ]
        )
        lines.extend(_format_block_wav_entries(blk))
    return "\n".join(lines) + "\n"


def export_smart_gap_audio_and_map(
    video_path: str,
    gap_spans: Sequence[tuple[int, int, int, int]],
    output_path: str,
    *,
    audio_format: str = "wav",
    ffmpeg_exe: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    tick_sep_ms: int = DEFAULT_GAP_SEP_MS,
    edge_fade_ms: int = 0,
    audio_filter: str | None = None,
    min_gap_ms: int = DEFAULT_MIN_GAP_MS,
    context_ms: int = DEFAULT_GAP_CONTEXT_MS,
    map_min_duration_ms: int = DEFAULT_MAP_MIN_DURATION_MS,
    video_duration_ms: int = 0,
    transition_tick: bool = False,
    max_chunk_ms: int | None = None,
    tail_tolerance_ms: int | None = None,
    search_window_ms: int | None = None,
    max_block_ms: int | None = None,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
) -> tuple[str, str]:
    """Export continuous-context gap audio (overlap-windowed on long gaps) and gap_*_map.txt V2.1."""
    from core.media.segment_audio_exporter import (
        _write_matching_silence_wav,
        export_segment_audio,
        normalize_audio_format,
    )

    _ = (edge_fade_ms, transition_tick, search_window_ms)

    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Không tìm thấy tệp video nguồn: {video_path}")
    if not output_path:
        raise ValueError("Đường dẫn lưu tệp âm thanh không hợp lệ.")

    effective_max_block = (
        max(0, int(max_block_ms))
        if max_block_ms is not None
        else (max(0, int(max_chunk_ms)) if max_chunk_ms is not None else DEFAULT_MAX_BLOCK_MS)
    )
    effective_tail_merge = (
        max(0, int(tail_tolerance_ms))
        if tail_tolerance_ms is not None
        else DEFAULT_SPLIT_TAIL_MERGE_MS
    )

    blocks = build_continuous_gap_blocks(
        gap_spans,
        context_ms=context_ms,
        video_duration_ms=video_duration_ms,
        min_gap_ms=min_gap_ms,
        max_block_ms=effective_max_block,
        split_overlap_ms=split_overlap_ms,
        tail_merge_ms=effective_tail_merge,
    )
    if not blocks:
        return "", ""

    fmt = normalize_audio_format(audio_format, output_path)
    safe_sep_ms = max(0, int(tick_sep_ms if tick_sep_ms is not None else DEFAULT_GAP_SEP_MS))
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    exe = ffmpeg_exe or RuntimePaths.get_ffmpeg_exe()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    total_steps = len(blocks) + 1

    total_gap_duration_ms = sum(blk.video_end_ms - blk.video_start_ms for blk in blocks)
    need_map = (len(blocks) > 1) or (total_gap_duration_ms > int(map_min_duration_ms))

    out_p = Path(output_path)
    if need_map:
        final_audio_path = output_path
    else:
        ts_tag = ms_to_filename_ts(blocks[0].video_start_ms)
        final_audio_path = str(out_p.with_name(f"{out_p.stem}_@{ts_tag}{out_p.suffix}"))

    with tempfile.TemporaryDirectory(prefix="gap_audio_ctx_") as tmp_dir:
        block_entries: list[tuple[GapBlock, str, float]] = []

        for idx, blk in enumerate(blocks, start=1):
            if is_cancelled and is_cancelled():
                return "", ""
            if progress_cb:
                progress_cb(idx - 1, total_steps, f"{blk.code} ({ms_to_srt_ts(blk.video_start_ms)})")

            block_wav = os.path.join(tmp_dir, f"block_{idx:04d}.wav")
            export_segment_audio(
                video_path,
                blk.video_start_ms,
                blk.video_end_ms,
                block_wav,
                audio_format="wav",
                ffmpeg_exe=exe,
                audio_filter=audio_filter,
            )
            with wave.open(block_wav, "rb") as wf:
                sr = wf.getframerate()
                nframes = wf.getnframes()
            if sr <= 0 or nframes <= 0:
                raise RuntimeError(f"Đoạn gap {blk.code} không có dữ liệu âm thanh hợp lệ.")
            seg_ms = nframes * 1000.0 / float(sr)
            block_entries.append((blk, block_wav, seg_ms))

            if progress_cb:
                progress_cb(idx, total_steps, f"{blk.code} ({ms_to_srt_ts(blk.video_start_ms)})")

        if not block_entries:
            return "", ""
        if is_cancelled and is_cancelled():
            return "", ""
        if progress_cb:
            progress_cb(len(blocks), total_steps, os.path.basename(final_audio_path))

        separator_path: str | None = None
        actual_sep_ms = 0.0
        if len(block_entries) > 1 and safe_sep_ms > 0:
            ref_wav = block_entries[0][1]
            separator_path = _write_matching_silence_wav(
                ref_wav, os.path.join(tmp_dir, "silence.wav"), safe_sep_ms
            )
            with wave.open(separator_path, "rb") as swf:
                actual_sep_ms = swf.getnframes() * 1000.0 / float(swf.getframerate())

        file_cursor_ms = 0.0
        concat_list = os.path.join(tmp_dir, "concat.txt")
        with open(concat_list, "w", encoding="utf-8") as fh:
            for i, (blk, block_wav, seg_ms) in enumerate(block_entries):
                blk.file_start_ms = file_cursor_ms
                blk.file_end_ms = file_cursor_ms + seg_ms
                file_cursor_ms += seg_ms

                escaped = block_wav.replace("\\", "/").replace("'", "'\\''")
                fh.write(f"file '{escaped}'\n")
                if separator_path is not None and i < len(block_entries) - 1:
                    sep_escaped = separator_path.replace("\\", "/").replace("'", "'\\''")
                    fh.write(f"file '{sep_escaped}'\n")
                    file_cursor_ms += actual_sep_ms

        cmd = [
            exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_list,
            "-vn",
            "-sn",
            "-dn",
        ]
        if fmt == "mp3":
            cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
        else:
            cmd.extend(["-c:a", "pcm_s16le"])
        cmd.append(final_audio_path)

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=180,
        )
        if proc.returncode != 0:
            if os.path.exists(final_audio_path):
                try:
                    os.remove(final_audio_path)
                except OSError:
                    pass
            detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"FFmpeg gộp âm thanh khoảng trống thất bại: {detail}")

    if not os.path.isfile(final_audio_path) or os.path.getsize(final_audio_path) <= 44:
        if os.path.exists(final_audio_path):
            try:
                os.remove(final_audio_path)
            except OSError:
                pass
        raise RuntimeError("Tệp âm thanh khoảng trống sau khi gộp bị rỗng.")

    final_path_obj = Path(final_audio_path)
    out_map_str = ""
    if need_map:
        out_map_path = final_path_obj.with_name(f"{final_path_obj.stem}_map.txt")
        map_text = format_gap_map_v2_text(
            final_path_obj.name,
            blocks,
            actual_sep_ms,
            context_ms=context_ms,
            max_block_ms=effective_max_block,
            split_overlap_ms=split_overlap_ms,
        )
        out_map_path.write_text(map_text, encoding="utf-8")
        out_map_str = str(out_map_path)

    if progress_cb:
        progress_cb(total_steps, total_steps, final_path_obj.name)
    return final_audio_path, out_map_str
