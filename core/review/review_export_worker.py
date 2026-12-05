"""Review Export Worker & Runner (Audio + SRT + True-Neighbor Gap + V2.1 WAV<->VID Mapping)."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import subprocess
import tempfile
from typing import Callable, Optional, Sequence
import wave

from PySide6.QtCore import QThread, Signal

from core.media.gap_export_helper import (
    DEFAULT_GAP_CONTEXT_MS,
    DEFAULT_MAX_BLOCK_MS,
    DEFAULT_SPLIT_OVERLAP_MS,
    DEFAULT_SPLIT_TAIL_MERGE_MS,
    build_continuous_gap_blocks,
    format_gap_map_v2_text,
    format_signed_offset,
    split_window_ranges,
)
from core.media.segment_audio_exporter import (
    _apply_pcm_wav_edge_fade,
    _write_matching_silence_wav,
    export_segment_audio,
    normalize_audio_format,
)
from core.review.review_export_planner import (
    ReviewExportPlan,
    SmartExportMarkerItem,
    SmartReviewExportPlan,
)
from core.review.review_state import (
    ISSUE_TAG_EXTRA_SUB,
    ISSUE_TAG_MISSING_SPEECH,
    ISSUE_TAG_STYLE_ERROR,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    ReviewStatus,
)
from core.runtime.file_utils import atomic_save_text
from core.runtime.runtime_paths import RuntimePaths


def _ms_to_srt(ms: float) -> str:
    ms_int = max(0, int(round(ms)))
    h, rem = divmod(ms_int, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms_rem = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"


def _wav_duration_ms(wav_path: str) -> tuple[float, int, int]:
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
        nch = wf.getnchannels()
    if sr <= 0 or nframes <= 0:
        raise RuntimeError(f"Tệp âm thanh WAV rỗng hoặc không hợp lệ: {wav_path}")
    return (nframes * 1000.0 / float(sr)), sr, nch


def _concat_pcm_wavs(
    ffmpeg_exe: str,
    part_paths: Sequence[str],
    output_path: str,
    *,
    audio_format: str,
    separator_path: Optional[str] = None,
    tmp_dir: str,
    concat_name: str = "concat.txt",
) -> None:
    fmt = normalize_audio_format(audio_format, output_path)
    _ = concat_name
    merged_wav = (
        output_path
        if fmt == "wav"
        else os.path.join(tmp_dir, f"{os.path.splitext(os.path.basename(output_path))[0]}_merged.wav")
    )

    ref_params = None
    sep_frames = b""
    if separator_path and len(part_paths) > 1:
        with wave.open(separator_path, "rb") as swf:
            sep_frames = swf.readframes(swf.getnframes())

    with wave.open(merged_wav, "wb") as out_wf:
        for idx, part in enumerate(part_paths):
            with wave.open(part, "rb") as pwf:
                params = (pwf.getnchannels(), pwf.getsampwidth(), pwf.getframerate())
                frames = pwf.readframes(pwf.getnframes())
            if ref_params is None:
                ref_params = params
                out_wf.setnchannels(params[0])
                out_wf.setsampwidth(params[1])
                out_wf.setframerate(params[2])
            elif params != ref_params:
                raise RuntimeError(f"Thông số PCM WAV không đồng nhất khi ghép ({params} != {ref_params}).")
            out_wf.writeframes(frames)
            if sep_frames and idx < len(part_paths) - 1:
                out_wf.writeframes(sep_frames)

    if fmt == "mp3":
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            merged_wav,
            "-vn",
            "-sn",
            "-dn",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            output_path,
        ]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            timeout=240,
        )
        if proc.returncode != 0:
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass
            detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"FFmpeg chuyển MP3 Review thất bại: {detail}")

    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 44:
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        raise RuntimeError(f"Tệp âm thanh Review xuất ra rỗng: {output_path}")


@dataclass(frozen=True)
class ReviewExportResult:
    srt_path: Optional[str] = None
    sub_audio_path: Optional[str] = None
    sub_map_path: Optional[str] = None
    audio_relative_srt_path: Optional[str] = None
    gap_audio_path: Optional[str] = None
    gap_map_path: Optional[str] = None
    exported_files: tuple[str, ...] = field(default_factory=tuple)
    sub_mappings: tuple[dict, ...] = field(default_factory=tuple)
    gap_mappings: tuple[dict, ...] = field(default_factory=tuple)
    cancelled: bool = False


def list_planned_review_output_paths(
    plan: ReviewExportPlan,
    output_dir: str,
    *,
    audio_format: str = "wav",
    export_sub_audio: bool = True,
    include_srt: bool = True,
    export_gaps: bool = True,
    include_audio_relative_srt: bool = False,
) -> list[str]:
    """Predict target output file paths cleanly for overwrite collision checks."""
    fmt = normalize_audio_format(audio_format)
    base = f"review_{plan.range_tag}"
    out: list[str] = []
    if include_srt:
        out.append(os.path.join(output_dir, f"{base}.srt"))
    if export_sub_audio:
        out.append(os.path.join(output_dir, f"{base}.{fmt}"))
        out.append(os.path.join(output_dir, f"{base}_map.json"))
        if include_audio_relative_srt:
            out.append(os.path.join(output_dir, f"{base}_audio_relative.srt"))
    if export_gaps and plan.gap_items:
        out.append(os.path.join(output_dir, f"gap_{base}.{fmt}"))
        out.append(os.path.join(output_dir, f"gap_{base}_map.txt"))
    return out


def execute_review_export(
    video_path: str,
    plan: ReviewExportPlan,
    output_dir: str,
    *,
    audio_format: str = "wav",
    export_sub_audio: bool = True,
    include_srt: bool = True,
    export_gaps: bool = True,
    include_audio_relative_srt: bool = False,
    sub_separator_ms: int = 300,
    gap_separator_ms: int = 500,
    edge_fade_ms: int = 0,
    audio_filter: Optional[str] = None,
    source_identity: Optional[dict] = None,
    ffmpeg_exe: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    gap_context_ms: int = DEFAULT_GAP_CONTEXT_MS,
    max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
) -> ReviewExportResult:
    """Export selected Review subtitles' SRT, merged WAV/MP3, V2.1 continuous-context gap WAV/MP3, and maps."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Không tìm thấy tệp video nguồn: {video_path}")
    if not plan.selected_items:
        raise ValueError("Kế hoạch xuất Review không có câu phụ đề nào.")
    if not output_dir:
        raise ValueError("Thư mục đích xuất Review không hợp lệ.")

    fmt = normalize_audio_format(audio_format)
    os.makedirs(output_dir, exist_ok=True)
    exe = ffmpeg_exe or RuntimePaths.get_ffmpeg_exe()
    safe_sub_sep_ms = max(0, int(sub_separator_ms or 0))
    safe_gap_sep_ms = max(0, int(gap_separator_ms or 0))
    safe_fade_ms = max(0, int(edge_fade_ms or 0))
    effective_max_block = max(0, int(max_block_ms or 0))
    effective_overlap = max(0, int(split_overlap_ms or 0))
    effective_ctx = max(0, int(gap_context_ms or 0))

    gap_blocks = (
        build_continuous_gap_blocks(
            [(g.prev_stt, g.next_stt, g.start_ms, g.end_ms) for g in plan.gap_items],
            context_ms=effective_ctx,
            max_block_ms=effective_max_block,
            split_overlap_ms=effective_overlap,
            tail_merge_ms=DEFAULT_SPLIT_TAIL_MERGE_MS,
        )
        if (export_gaps and plan.gap_items)
        else []
    )
    do_gaps = bool(gap_blocks)

    base = f"review_{plan.range_tag}"
    written_targets: list[str] = []

    def _cleanup_written() -> None:
        for p in written_targets:
            if p and os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    total_steps = (
        (len(plan.selected_items) + 1 if export_sub_audio else 0)
        + (len(gap_blocks) + 1 if do_gaps else 0)
        + (1 if include_srt else 0)
    )
    done_steps = 0

    def _emit_prog(label: str) -> None:
        if progress_cb:
            progress_cb(done_steps, max(1, total_steps), label)

    try:
        srt_path: Optional[str] = None
        sub_audio_path: Optional[str] = None
        sub_map_path: Optional[str] = None
        rel_srt_path: Optional[str] = None
        gap_audio_path: Optional[str] = None
        gap_map_path: Optional[str] = None
        sub_mappings: list[dict] = []
        gap_mappings: list[dict] = []

        if include_srt:
            if is_cancelled and is_cancelled():
                return ReviewExportResult(cancelled=True)
            _emit_prog(f"{base}.srt")
            lines: list[str] = []
            for item in plan.selected_items:
                lines.append(
                    f"{item.stt}\n"
                    f"{_ms_to_srt(item.start_ms)} --> {_ms_to_srt(item.end_ms)}\n"
                    f"{item.text.strip()}\n"
                )
            srt_path = os.path.join(output_dir, f"{base}.srt")
            atomic_save_text(srt_path, "\n".join(lines))
            written_targets.append(srt_path)
            done_steps += 1
            _emit_prog(f"{base}.srt")

        with tempfile.TemporaryDirectory(prefix="review_export_") as tmp_dir:
            if export_sub_audio:
                sub_parts: list[str] = []
                sub_durs_ms: list[float] = []
                sub_sr = 0
                sub_ch = 0
                for idx, item in enumerate(plan.selected_items, start=1):
                    if is_cancelled and is_cancelled():
                        _cleanup_written()
                        return ReviewExportResult(cancelled=True)
                    _emit_prog(f"Sub #{item.stt}")
                    part_wav = os.path.join(tmp_dir, f"sub_{idx:04d}.wav")
                    export_segment_audio(
                        video_path,
                        item.start_ms,
                        item.end_ms,
                        part_wav,
                        audio_format="wav",
                        ffmpeg_exe=exe,
                        audio_filter=audio_filter,
                    )
                    if safe_fade_ms > 0:
                        _apply_pcm_wav_edge_fade(part_wav, safe_fade_ms)
                    dur_ms, sr, ch = _wav_duration_ms(part_wav)
                    sub_sr, sub_ch = sr, ch
                    sub_parts.append(part_wav)
                    sub_durs_ms.append(dur_ms)
                    done_steps += 1
                    _emit_prog(f"Sub #{item.stt}")

                if is_cancelled and is_cancelled():
                    _cleanup_written()
                    return ReviewExportResult(cancelled=True)

                sep_wav: Optional[str] = None
                actual_sub_sep_ms = 0.0
                if len(sub_parts) > 1 and safe_sub_sep_ms > 0:
                    sep_wav = _write_matching_silence_wav(
                        sub_parts[0], os.path.join(tmp_dir, "sub_sep.wav"), safe_sub_sep_ms
                    )
                    actual_sub_sep_ms, _, _ = _wav_duration_ms(sep_wav)

                sub_audio_path = os.path.join(output_dir, f"{base}.{fmt}")
                _emit_prog(os.path.basename(sub_audio_path))
                _concat_pcm_wavs(
                    exe,
                    sub_parts,
                    sub_audio_path,
                    audio_format=fmt,
                    separator_path=sep_wav,
                    tmp_dir=tmp_dir,
                    concat_name="sub_concat.txt",
                )
                written_targets.append(sub_audio_path)
                done_steps += 1

                cursor_ms = 0.0
                for i, (item, clip_ms) in enumerate(zip(plan.selected_items, sub_durs_ms)):
                    out_start = round(cursor_ms, 3)
                    out_end = round(cursor_ms + clip_ms, 3)
                    sub_mappings.append(
                        {
                            "segment_id": item.segment_id,
                            "stt": item.stt,
                            "source_start_ms": item.start_ms,
                            "source_end_ms": item.end_ms,
                            "output_start_ms": out_start,
                            "output_end_ms": out_end,
                            "offset_ms": round(float(item.start_ms) - out_start, 3),
                            "actual_duration_ms": round(clip_ms, 3),
                        }
                    )
                    cursor_ms += clip_ms
                    if sep_wav is not None and i < len(sub_parts) - 1:
                        cursor_ms += actual_sub_sep_ms

                sub_map_path = os.path.join(output_dir, f"{base}_map.json")
                map_payload = {
                    "version": 1,
                    "audio_file": os.path.basename(sub_audio_path),
                    "audio_format": fmt,
                    "audio_filter": audio_filter or "original",
                    "sample_rate": sub_sr,
                    "channels": sub_ch,
                    "requested_separator_ms": safe_sub_sep_ms if len(sub_parts) > 1 else 0,
                    "actual_separator_ms": round(actual_sub_sep_ms, 3),
                    "total_output_ms": round(cursor_ms, 3),
                    "source_identity": dict(source_identity or {}),
                    "clips": sub_mappings,
                    "skipped_gaps": [
                        {
                            "prev_stt": sg.prev_stt,
                            "next_stt": sg.next_stt,
                            "source_start_ms": sg.start_ms,
                            "source_end_ms": sg.end_ms,
                            "reason": sg.reason,
                        }
                        for sg in plan.skipped_gaps
                    ],
                }
                atomic_save_text(sub_map_path, json.dumps(map_payload, ensure_ascii=False, indent=2))
                written_targets.append(sub_map_path)

                if include_audio_relative_srt:
                    rel_lines: list[str] = []
                    for item, entry in zip(plan.selected_items, sub_mappings):
                        rel_lines.append(
                            f"{item.stt}\n"
                            f"{_ms_to_srt(entry['output_start_ms'])} --> {_ms_to_srt(entry['output_end_ms'])}\n"
                            f"{item.text.strip()}\n"
                        )
                    rel_srt_path = os.path.join(output_dir, f"{base}_audio_relative.srt")
                    atomic_save_text(rel_srt_path, "\n".join(rel_lines))
                    written_targets.append(rel_srt_path)

            if do_gaps:
                gap_parts: list[str] = []
                gap_durs_ms: list[float] = []
                for idx, blk in enumerate(gap_blocks, start=1):
                    if is_cancelled and is_cancelled():
                        _cleanup_written()
                        return ReviewExportResult(cancelled=True)
                    _emit_prog(f"Gap {blk.code} ({_ms_to_srt(blk.video_start_ms)})")
                    gap_wav = os.path.join(tmp_dir, f"gap_{idx:04d}.wav")
                    export_segment_audio(
                        video_path,
                        blk.video_start_ms,
                        blk.video_end_ms,
                        gap_wav,
                        audio_format="wav",
                        ffmpeg_exe=exe,
                        audio_filter=audio_filter,
                    )
                    dur_ms, _sr, _ch = _wav_duration_ms(gap_wav)
                    gap_parts.append(gap_wav)
                    gap_durs_ms.append(dur_ms)
                    done_steps += 1
                    _emit_prog(f"Gap {blk.code} ({_ms_to_srt(blk.video_start_ms)})")

                if is_cancelled and is_cancelled():
                    _cleanup_written()
                    return ReviewExportResult(cancelled=True)

                gap_sep_wav: Optional[str] = None
                actual_gap_sep_ms = 0.0
                if len(gap_parts) > 1 and safe_gap_sep_ms > 0:
                    gap_sep_wav = _write_matching_silence_wav(
                        gap_parts[0], os.path.join(tmp_dir, "gap_sep.wav"), safe_gap_sep_ms
                    )
                    actual_gap_sep_ms, _, _ = _wav_duration_ms(gap_sep_wav)

                gap_audio_path = os.path.join(output_dir, f"gap_{base}.{fmt}")
                _emit_prog(os.path.basename(gap_audio_path))
                _concat_pcm_wavs(
                    exe,
                    gap_parts,
                    gap_audio_path,
                    audio_format=fmt,
                    separator_path=gap_sep_wav,
                    tmp_dir=tmp_dir,
                    concat_name="gap_concat.txt",
                )
                written_targets.append(gap_audio_path)
                done_steps += 1

                g_cursor = 0.0
                for i, (blk, g_dur) in enumerate(zip(gap_blocks, gap_durs_ms)):
                    blk.file_start_ms = g_cursor
                    blk.file_end_ms = g_cursor + g_dur
                    out_s = round(g_cursor, 3)
                    out_e = round(g_cursor + g_dur, 3)
                    first_prev = blk.core_gaps[0][0] if blk.core_gaps else 0
                    last_next = blk.core_gaps[-1][1] if blk.core_gaps else 0
                    gap_mappings.append(
                        {
                            "block_code": blk.code,
                            "prev_stt": first_prev,
                            "next_stt": last_next,
                            "source_start_ms": blk.video_start_ms,
                            "source_end_ms": blk.video_end_ms,
                            "output_start_ms": out_s,
                            "output_end_ms": out_e,
                            "offset_ms": round(float(blk.video_start_ms) - out_s, 3),
                            "actual_duration_ms": round(g_dur, 3),
                        }
                    )
                    g_cursor += g_dur
                    if gap_sep_wav is not None and i < len(gap_parts) - 1:
                        g_cursor += actual_gap_sep_ms

                gap_map_text = format_gap_map_v2_text(
                    os.path.basename(gap_audio_path),
                    gap_blocks,
                    actual_gap_sep_ms,
                    context_ms=effective_ctx,
                    max_block_ms=effective_max_block,
                    split_overlap_ms=effective_overlap,
                )
                gap_map_path = os.path.join(output_dir, f"gap_{base}_map.txt")
                atomic_save_text(gap_map_path, gap_map_text)
                written_targets.append(gap_map_path)

        return ReviewExportResult(
            srt_path=srt_path,
            sub_audio_path=sub_audio_path,
            sub_map_path=sub_map_path,
            audio_relative_srt_path=rel_srt_path,
            gap_audio_path=gap_audio_path,
            gap_map_path=gap_map_path,
            exported_files=tuple(written_targets),
            sub_mappings=tuple(sub_mappings),
            gap_mappings=tuple(gap_mappings),
            cancelled=False,
        )
    except Exception:
        _cleanup_written()
        raise


class ReviewExportWorker(QThread):
    """Background worker executing a validated ReviewExportPlan without blocking Qt UI."""

    progress_signal = Signal(int, int, str)
    finished_signal = Signal(object)
    error_signal = Signal(str)

    def __init__(
        self,
        video_path: str,
        plan: ReviewExportPlan,
        output_dir: str,
        *,
        audio_format: str = "wav",
        export_sub_audio: bool = True,
        include_srt: bool = True,
        export_gaps: bool = True,
        include_audio_relative_srt: bool = False,
        sub_separator_ms: int = 300,
        gap_separator_ms: int = 500,
        edge_fade_ms: int = 0,
        audio_filter: Optional[str] = None,
        source_identity: Optional[dict] = None,
        gap_context_ms: int = DEFAULT_GAP_CONTEXT_MS,
        max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
        split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
        parent=None,
    ):
        super().__init__(parent)
        self.video_path = video_path
        self.plan = plan
        self.output_dir = output_dir
        self.audio_format = audio_format
        self.export_sub_audio = bool(export_sub_audio)
        self.include_srt = bool(include_srt)
        self.export_gaps = bool(export_gaps)
        self.include_audio_relative_srt = bool(include_audio_relative_srt)
        self.sub_separator_ms = int(sub_separator_ms)
        self.gap_separator_ms = int(gap_separator_ms)
        self.edge_fade_ms = int(edge_fade_ms)
        self.audio_filter = audio_filter
        self.source_identity = dict(source_identity or {})
        self.gap_context_ms = int(gap_context_ms)
        self.max_block_ms = int(max_block_ms)
        self.split_overlap_ms = int(split_overlap_ms)
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    def run(self) -> None:
        try:
            res = execute_review_export(
                self.video_path,
                self.plan,
                self.output_dir,
                audio_format=self.audio_format,
                export_sub_audio=self.export_sub_audio,
                include_srt=self.include_srt,
                export_gaps=self.export_gaps,
                include_audio_relative_srt=self.include_audio_relative_srt,
                sub_separator_ms=self.sub_separator_ms,
                gap_separator_ms=self.gap_separator_ms,
                edge_fade_ms=self.edge_fade_ms,
                audio_filter=self.audio_filter,
                source_identity=self.source_identity,
                gap_context_ms=self.gap_context_ms,
                max_block_ms=self.max_block_ms,
                split_overlap_ms=self.split_overlap_ms,
                progress_cb=lambda done, total, label: self.progress_signal.emit(done, total, label),
                is_cancelled=lambda: self._is_cancelled,
            )
            self.finished_signal.emit(res)
        except Exception as exc:
            self.error_signal.emit(str(exc))


# ---------------------------------------------------------------------------
# Subtitle Final Review V1.5: Smart Export (V2.1 Overlap Window + WAV<->VID Map)
# ---------------------------------------------------------------------------

_QC_SRT_TAG_LABELS: dict[str, str] = {
    ISSUE_TAG_EXTRA_SUB: "THỪA SUB / KHÔNG CÓ THOẠI",
    ISSUE_TAG_MISSING_SPEECH: "THIẾU THOẠI",
    ISSUE_TAG_WRONG_TEXT: "SAI CHỮ",
    ISSUE_TAG_WRONG_TIMING: "SAI TIMING",
    ISSUE_TAG_STYLE_ERROR: "LỖI STYLE",
}

_MARKER_QC_MAP_LABELS: dict[str, str] = {
    "missing_speech": "THIẾU THOẠI",
    "needs_check": "CẦN KIỂM TRA",
}


def format_qc_srt_label(status: str, issue_tags: Sequence[str] = ()) -> str:
    """Format `[QC: ...]` prefix for exported Review SRT copies (never modifies live Workspace text)."""
    if status == ReviewStatus.PENDING:
        return "[QC: CHƯA DUYỆT]"
    if status == ReviewStatus.PREVIEWED:
        return "[QC: ĐÃ XEM THỬ]"
    labels: list[str] = []
    for tag in issue_tags or ():
        lbl = _QC_SRT_TAG_LABELS.get(str(tag))
        if lbl and lbl not in labels:
            labels.append(lbl)
    if not labels:
        if status == ReviewStatus.MISSING_SPEECH:
            labels.append("THIẾU THOẠI")
        elif status == ReviewStatus.RECHECK:
            labels.append("CẦN DUYỆT LẠI")
        else:
            labels.append("CẦN SỬA")
    return f"[QC: {' | '.join(labels)}]"


@dataclass(frozen=True)
class SmartReviewExportResult:
    sub_audio_path: Optional[str] = None
    srt_path: Optional[str] = None
    gap_audio_path: Optional[str] = None
    map_path: Optional[str] = None
    exported_files: tuple[str, ...] = field(default_factory=tuple)
    sub_mappings: tuple[dict, ...] = field(default_factory=tuple)
    marker_mappings: tuple[dict, ...] = field(default_factory=tuple)
    cancelled: bool = False


def list_planned_smart_review_output_paths(
    plan: SmartReviewExportPlan,
    output_dir: str,
    *,
    audio_format: str = "wav",
    export_sub_audio: bool = True,
    include_srt: bool = True,
    export_gap_audio: bool = True,
    include_map: bool = False,
) -> list[str]:
    """Predict V1.5 Smart Export output paths (at most 3 primary files + 1 optional combined map)."""
    fmt = normalize_audio_format(audio_format)
    tag = str(plan.file_tag or "empty")
    out: list[str] = []
    has_sub_audio = bool(plan.sub_items and export_sub_audio)
    has_gap_audio = bool(plan.marker_items and export_gap_audio)
    if has_sub_audio:
        out.append(os.path.join(output_dir, f"review_{tag}.{fmt}"))
    if plan.sub_items and include_srt:
        out.append(os.path.join(output_dir, f"review_{tag}.srt"))
    if has_gap_audio:
        out.append(os.path.join(output_dir, f"gap_review_{tag}.{fmt}"))
    if has_gap_audio or (include_map and has_sub_audio):
        out.append(os.path.join(output_dir, f"review_{tag}_map.txt"))
    return out


def _publish_smart_review_files(staged_files, output_dir):
    """Recover from an in-process publish failure without deleting previous exports."""
    import shutil

    work = tempfile.mkdtemp(prefix=".review_publish_", dir=output_dir)
    backed_up = []
    published = []
    try:
        prepared = []
        for i, (kind, src, dst) in enumerate(staged_files):
            staged = os.path.join(work, f"new_{i}")
            shutil.copy2(src, staged)
            prepared.append((kind, staged, dst, os.path.join(work, f"old_{i}")))
        for kind, staged, dst, backup in prepared:
            if os.path.isdir(dst):
                raise IsADirectoryError(dst)
            if os.path.lexists(dst):
                os.replace(dst, backup)
                backed_up.append((backup, dst))
            os.replace(staged, dst)
            published.append(dst)
    except Exception:
        try:
            for dst in reversed(published):
                os.unlink(dst)
            for backup, dst in reversed(backed_up):
                os.replace(backup, dst)
        except OSError as restore_error:
            raise RuntimeError(f"Khôi phục file xuất thất bại; bản sao lưu nằm tại {work}") from restore_error
        shutil.rmtree(work, ignore_errors=True)
        raise
    shutil.rmtree(work, ignore_errors=True)
    return [(kind, dst) for kind, _src, dst in staged_files]


def execute_smart_review_export(
    video_path: str,
    plan: SmartReviewExportPlan,
    output_dir: str,
    *,
    audio_format: str = "wav",
    export_sub_audio: bool = True,
    include_srt: bool = True,
    export_gap_audio: bool = True,
    include_map: bool = False,
    sub_separator_ms: int = 300,
    gap_separator_ms: int = 500,
    edge_fade_ms: int = 0,
    audio_filter: Optional[str] = None,
    source_identity: Optional[dict] = None,
    ffmpeg_exe: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
    split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
) -> SmartReviewExportResult:
    """Execute V1.5 Smart Export with V2.1 15s/1s overlap windowing on long markers and WAV<->VID map."""
    if plan.is_empty:
        raise ValueError("Không có lỗi cần xuất.")
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Không tìm thấy tệp video nguồn: {video_path}")
    if not output_dir:
        raise ValueError("Thư mục đích xuất Review không hợp lệ.")

    do_sub_audio = bool(export_sub_audio and plan.sub_items)
    do_srt = bool(include_srt and plan.sub_items)
    do_gap_audio = bool(export_gap_audio and plan.marker_items)
    do_map = bool(do_gap_audio or (include_map and do_sub_audio))
    if not (do_sub_audio or do_srt or do_gap_audio):
        raise ValueError("Không có mục xuất nào được chọn.")

    fmt = normalize_audio_format(audio_format)
    os.makedirs(output_dir, exist_ok=True)
    exe = ffmpeg_exe or RuntimePaths.get_ffmpeg_exe()
    safe_sub_sep_ms = max(0, int(sub_separator_ms or 0))
    safe_gap_sep_ms = max(0, int(gap_separator_ms or 0))
    safe_fade_ms = max(0, int(edge_fade_ms or 0))
    effective_max_block = max(0, int(max_block_ms or 0))
    effective_overlap = max(0, int(split_overlap_ms or 0))
    tag = str(plan.file_tag or "review")

    expanded_markers: list[tuple[SmartExportMarkerItem, int, int, int, int, int]] = []
    if do_gap_audio:
        for m_idx, m_item in enumerate(plan.marker_items, start=1):
            win_ranges = split_window_ranges(
                m_item.start_ms,
                m_item.end_ms,
                max_block_ms=effective_max_block,
                split_overlap_ms=effective_overlap,
                tail_merge_ms=DEFAULT_SPLIT_TAIL_MERGE_MS,
            )
            total_sub = len(win_ranges)
            for sub_idx, (cs, ce) in enumerate(win_ranges, start=1):
                expanded_markers.append((m_item, cs, ce, m_idx, sub_idx, total_sub))

    total_steps = (
        (len(plan.sub_items) + 1 if do_sub_audio else 0)
        + (len(expanded_markers) + 1 if do_gap_audio else 0)
        + (1 if do_srt else 0)
        + (1 if do_map else 0)
    )
    done_steps = 0
    written_targets: list[str] = []

    def _emit_prog(label: str) -> None:
        if progress_cb:
            progress_cb(done_steps, max(1, total_steps), label)

    def _cleanup_written() -> None:
        for p in written_targets:
            if p and os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    try:
        sub_audio_path: Optional[str] = None
        srt_path: Optional[str] = None
        gap_audio_path: Optional[str] = None
        map_path: Optional[str] = None
        sub_mappings: list[dict] = []
        marker_mappings: list[dict] = []
        actual_sub_sep_ms = 0.0
        actual_gap_sep_ms = 0.0

        with tempfile.TemporaryDirectory(prefix="ai_sub_smart_export_") as tmp_dir:
            staged_files: list[tuple[str, str, str]] = []

            if do_srt:
                if is_cancelled and is_cancelled():
                    return SmartReviewExportResult(cancelled=True)
                _emit_prog(f"review_{tag}.srt")
                srt_lines: list[str] = []
                for item in plan.sub_items:
                    qc_prefix = format_qc_srt_label(item.status, item.issue_tags)
                    raw_text = str(item.text or "").strip()
                    tagged_text = f"{qc_prefix}\n{raw_text}" if raw_text else qc_prefix
                    srt_lines.append(
                        f"{item.stt}\n"
                        f"{_ms_to_srt(item.start_ms)} --> {_ms_to_srt(item.end_ms)}\n"
                        f"{tagged_text}\n"
                    )
                staged_srt = os.path.join(tmp_dir, f"review_{tag}.srt")
                atomic_save_text(staged_srt, "\n".join(srt_lines))
                staged_files.append(("srt", staged_srt, os.path.join(output_dir, f"review_{tag}.srt")))
                done_steps += 1
                _emit_prog(f"review_{tag}.srt")

            if do_sub_audio:
                sub_parts: list[str] = []
                sub_durs_ms: list[float] = []
                for idx, item in enumerate(plan.sub_items, start=1):
                    if is_cancelled and is_cancelled():
                        return SmartReviewExportResult(cancelled=True)
                    _emit_prog(f"Sub #{item.stt}")
                    part_wav = os.path.join(tmp_dir, f"sub_{idx:04d}.wav")
                    export_segment_audio(
                        video_path,
                        item.start_ms,
                        item.end_ms,
                        part_wav,
                        audio_format="wav",
                        ffmpeg_exe=exe,
                        audio_filter=audio_filter,
                    )
                    if safe_fade_ms > 0:
                        _apply_pcm_wav_edge_fade(part_wav, safe_fade_ms)
                    dur_ms, _sr, _ch = _wav_duration_ms(part_wav)
                    sub_parts.append(part_wav)
                    sub_durs_ms.append(dur_ms)
                    done_steps += 1
                    _emit_prog(f"Sub #{item.stt}")

                if is_cancelled and is_cancelled():
                    return SmartReviewExportResult(cancelled=True)

                sep_wav: Optional[str] = None
                if len(sub_parts) > 1 and safe_sub_sep_ms > 0:
                    sep_wav = _write_matching_silence_wav(
                        sub_parts[0], os.path.join(tmp_dir, "sub_sep.wav"), safe_sub_sep_ms
                    )
                    actual_sub_sep_ms, _, _ = _wav_duration_ms(sep_wav)

                staged_sub_audio = os.path.join(tmp_dir, f"review_{tag}.{fmt}")
                _emit_prog(f"review_{tag}.{fmt}")
                _concat_pcm_wavs(
                    exe,
                    sub_parts,
                    staged_sub_audio,
                    audio_format=fmt,
                    separator_path=sep_wav,
                    tmp_dir=tmp_dir,
                    concat_name="smart_sub_concat.txt",
                )
                staged_files.append(("sub_audio", staged_sub_audio, os.path.join(output_dir, f"review_{tag}.{fmt}")))
                done_steps += 1

                cursor_ms = 0.0
                for i, (item, clip_ms) in enumerate(zip(plan.sub_items, sub_durs_ms)):
                    out_s = round(cursor_ms, 3)
                    out_e = round(cursor_ms + clip_ms, 3)
                    sub_mappings.append(
                        {
                            "segment_id": item.segment_id,
                            "stt": item.stt,
                            "qc_label": format_qc_srt_label(item.status, item.issue_tags),
                            "note": item.note,
                            "source_start_ms": item.start_ms,
                            "source_end_ms": item.end_ms,
                            "output_start_ms": out_s,
                            "output_end_ms": out_e,
                            "offset_ms": round(float(item.start_ms) - out_s, 3),
                            "actual_duration_ms": round(clip_ms, 3),
                        }
                    )
                    cursor_ms += clip_ms
                    if sep_wav is not None and i < len(sub_parts) - 1:
                        cursor_ms += actual_sub_sep_ms

            if do_gap_audio:
                gap_parts: list[str] = []
                gap_durs_ms: list[float] = []
                for idx, (m_item, cs, ce, _m_idx, sub_idx, total_sub) in enumerate(expanded_markers, start=1):
                    if is_cancelled and is_cancelled():
                        return SmartReviewExportResult(cancelled=True)
                    chunk_suffix = f"_{sub_idx:02d}" if total_sub > 1 else ""
                    _emit_prog(f"Gap {m_item.gap_id}/{m_item.marker_id}{chunk_suffix}")
                    part_wav = os.path.join(tmp_dir, f"gap_marker_{idx:04d}.wav")
                    export_segment_audio(
                        video_path,
                        cs,
                        ce,
                        part_wav,
                        audio_format="wav",
                        ffmpeg_exe=exe,
                        audio_filter=audio_filter,
                    )
                    if safe_fade_ms > 0:
                        _apply_pcm_wav_edge_fade(part_wav, safe_fade_ms)
                    dur_ms, _sr, _ch = _wav_duration_ms(part_wav)
                    gap_parts.append(part_wav)
                    gap_durs_ms.append(dur_ms)
                    done_steps += 1
                    _emit_prog(f"Gap {m_item.gap_id}/{m_item.marker_id}{chunk_suffix}")

                if is_cancelled and is_cancelled():
                    return SmartReviewExportResult(cancelled=True)

                gap_sep_wav: Optional[str] = None
                if len(gap_parts) > 1 and safe_gap_sep_ms > 0:
                    gap_sep_wav = _write_matching_silence_wav(
                        gap_parts[0], os.path.join(tmp_dir, "gap_sep.wav"), safe_gap_sep_ms
                    )
                    actual_gap_sep_ms, _, _ = _wav_duration_ms(gap_sep_wav)

                staged_gap_audio = os.path.join(tmp_dir, f"gap_review_{tag}.{fmt}")
                _emit_prog(f"gap_review_{tag}.{fmt}")
                _concat_pcm_wavs(
                    exe,
                    gap_parts,
                    staged_gap_audio,
                    audio_format=fmt,
                    separator_path=gap_sep_wav,
                    tmp_dir=tmp_dir,
                    concat_name="smart_gap_concat.txt",
                )
                staged_files.append(
                    ("gap_audio", staged_gap_audio, os.path.join(output_dir, f"gap_review_{tag}.{fmt}"))
                )
                done_steps += 1

                g_cursor = 0.0
                for i, ((m_item, cs, ce, m_idx, sub_idx, total_sub), g_dur) in enumerate(
                    zip(expanded_markers, gap_durs_ms)
                ):
                    out_s = round(g_cursor, 3)
                    out_e = round(g_cursor + g_dur, 3)
                    chunk_code = f"{m_idx:02d}_{sub_idx:02d}" if total_sub > 1 else f"{m_idx:02d}"
                    marker_mappings.append(
                        {
                            "marker_id": m_item.marker_id,
                            "gap_id": m_item.gap_id,
                            "region_kind": m_item.region_kind,
                            "left_stt": m_item.left_stt,
                            "right_stt": m_item.right_stt,
                            "qc_tag": m_item.qc_tag,
                            "note": m_item.note,
                            "chunk_code": chunk_code,
                            "chunk_index": sub_idx,
                            "chunk_total": total_sub,
                            "source_start_ms": cs,
                            "source_end_ms": ce,
                            "output_start_ms": out_s,
                            "output_end_ms": out_e,
                            "offset_ms": round(float(cs) - out_s, 3),
                            "actual_duration_ms": round(g_dur, 3),
                        }
                    )
                    g_cursor += g_dur
                    if gap_sep_wav is not None and i < len(gap_parts) - 1:
                        g_cursor += actual_gap_sep_ms

            if do_map:
                if is_cancelled and is_cancelled():
                    return SmartReviewExportResult(cancelled=True)
                _emit_prog(f"review_{tag}_map.txt")
                map_lines = [
                    (
                        f"# REVIEW SMART EXPORT MAP V2.1 | tag={tag} | format={fmt} "
                        f"| filter={audio_filter or 'original'} "
                        f"| max_block={effective_max_block}ms | overlap={effective_overlap}ms"
                    ),
                    "# formula: VIDEO = WAV + OFFSET",
                ]
                if source_identity:
                    pid = str(source_identity.get("project_id", "") or "")
                    track = str(source_identity.get("track_id", "") or "")
                    if pid or track:
                        map_lines.append(f"# project_id={pid} | track_id={track}")
                if sub_mappings:
                    map_lines.append(
                        f"\n[SUBTITLE CLIPS — review_{tag}.{fmt} | clips={len(sub_mappings)} | sep={actual_sub_sep_ms:.3f}ms]"
                    )
                    for idx, entry in enumerate(sub_mappings, start=1):
                        note_part = f" | note={entry['note']}" if entry.get("note") else ""
                        offset_txt = format_signed_offset(entry["offset_ms"])
                        map_lines.append(
                            f"[SUB {idx:02d}] #{entry['stt']} | {entry['qc_label']} | "
                            f"WAV {_ms_to_srt(entry['output_start_ms'])} --> {_ms_to_srt(entry['output_end_ms'])} | "
                            f"VID {_ms_to_srt(entry['source_start_ms'])} --> {_ms_to_srt(entry['source_end_ms'])} | "
                            f"OFFSET {offset_txt} ({entry['actual_duration_ms']:.1f}ms){note_part}"
                        )
                if marker_mappings:
                    map_lines.append(
                        f"\n[GAP MARKERS — gap_review_{tag}.{fmt} | blocks={len(marker_mappings)} | sep={actual_gap_sep_ms:.3f}ms]"
                    )
                    for entry in marker_mappings:
                        pair_txt = (
                            f"#{entry['left_stt']}->#{entry['right_stt']}"
                            if entry.get("left_stt")
                            else f"0->#{entry['right_stt']}"
                        )
                        region_label = "SUB_AUDIO" if entry.get("region_kind") == "sub_audio" else "GAP"
                        if region_label == "SUB_AUDIO":
                            pair_txt = f"Sub #{entry['right_stt']}"
                        qc_lbl = _MARKER_QC_MAP_LABELS.get(str(entry.get("qc_tag", "")), "CẦN SỬA")
                        note_part = f" | note={entry['note']}" if entry.get("note") else ""
                        offset_txt = format_signed_offset(entry["offset_ms"])
                        map_lines.append(
                            f"[{region_label} {entry['chunk_code']}] {entry['gap_id']}/{entry['marker_id']} ({pair_txt}) | "
                            f"[QC: {qc_lbl}] | "
                            f"WAV {_ms_to_srt(entry['output_start_ms'])} --> {_ms_to_srt(entry['output_end_ms'])} | "
                            f"VID {_ms_to_srt(entry['source_start_ms'])} --> {_ms_to_srt(entry['source_end_ms'])} | "
                            f"OFFSET {offset_txt} ({entry['actual_duration_ms']:.1f}ms){note_part}"
                        )
                staged_map = os.path.join(tmp_dir, f"review_{tag}_map.txt")
                atomic_save_text(staged_map, "\n".join(map_lines) + "\n")
                staged_files.append(("map", staged_map, os.path.join(output_dir, f"review_{tag}_map.txt")))
                done_steps += 1
                _emit_prog(f"review_{tag}_map.txt")

            if is_cancelled and is_cancelled():
                return SmartReviewExportResult(cancelled=True)

            for kind, dst_file in _publish_smart_review_files(staged_files, output_dir):
                written_targets.append(dst_file)
                if kind == "sub_audio":
                    sub_audio_path = dst_file
                elif kind == "srt":
                    srt_path = dst_file
                elif kind == "gap_audio":
                    gap_audio_path = dst_file
                elif kind == "map":
                    map_path = dst_file

        return SmartReviewExportResult(
            sub_audio_path=sub_audio_path,
            srt_path=srt_path,
            gap_audio_path=gap_audio_path,
            map_path=map_path,
            exported_files=tuple(written_targets),
            sub_mappings=tuple(sub_mappings),
            marker_mappings=tuple(marker_mappings),
            cancelled=False,
        )
    except Exception:
        _cleanup_written()
        raise


class SmartReviewExportWorker(QThread):
    """Background worker executing a V1.5 SmartReviewExportPlan without blocking Qt UI."""

    progress_signal = Signal(int, int, str)
    finished_signal = Signal(object)
    error_signal = Signal(str)

    def __init__(
        self,
        video_path: str,
        plan: SmartReviewExportPlan,
        output_dir: str,
        *,
        audio_format: str = "wav",
        export_sub_audio: bool = True,
        include_srt: bool = True,
        export_gap_audio: bool = True,
        include_map: bool = False,
        sub_separator_ms: int = 300,
        gap_separator_ms: int = 500,
        edge_fade_ms: int = 0,
        audio_filter: Optional[str] = None,
        source_identity: Optional[dict] = None,
        max_block_ms: int = DEFAULT_MAX_BLOCK_MS,
        split_overlap_ms: int = DEFAULT_SPLIT_OVERLAP_MS,
        parent=None,
    ):
        super().__init__(parent)
        self.video_path = video_path
        self.plan = plan
        self.output_dir = output_dir
        self.audio_format = audio_format
        self.export_sub_audio = bool(export_sub_audio)
        self.include_srt = bool(include_srt)
        self.export_gap_audio = bool(export_gap_audio)
        self.include_map = bool(include_map)
        self.sub_separator_ms = int(sub_separator_ms)
        self.gap_separator_ms = int(gap_separator_ms)
        self.edge_fade_ms = int(edge_fade_ms)
        self.audio_filter = audio_filter
        self.source_identity = dict(source_identity or {})
        self.max_block_ms = int(max_block_ms)
        self.split_overlap_ms = int(split_overlap_ms)
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    def run(self) -> None:
        try:
            res = execute_smart_review_export(
                self.video_path,
                self.plan,
                self.output_dir,
                audio_format=self.audio_format,
                export_sub_audio=self.export_sub_audio,
                include_srt=self.include_srt,
                export_gap_audio=self.export_gap_audio,
                include_map=self.include_map,
                sub_separator_ms=self.sub_separator_ms,
                gap_separator_ms=self.gap_separator_ms,
                edge_fade_ms=self.edge_fade_ms,
                audio_filter=self.audio_filter,
                source_identity=self.source_identity,
                max_block_ms=self.max_block_ms,
                split_overlap_ms=self.split_overlap_ms,
                progress_cb=lambda done, total, label: self.progress_signal.emit(done, total, label),
                is_cancelled=lambda: self._is_cancelled,
            )
            self.finished_signal.emit(res)
        except Exception as exc:
            self.error_signal.emit(str(exc))