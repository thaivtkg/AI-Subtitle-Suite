"""Export timed subtitle audio segments to WAV or MP3 preserving source audio quality."""

from __future__ import annotations

import array
import math
import os
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from typing import Callable, Sequence

from PySide6.QtCore import QThread, Signal

from core.runtime.runtime_paths import RuntimePaths

SUPPORTED_AUDIO_FORMATS = ("wav", "mp3")
DEFAULT_MERGE_GAP_MS = 300
DEFAULT_EDGE_FADE_MS = 15
DEFAULT_TRANSITION_TICK_MS = 35
DEFAULT_TRANSITION_TICK_HZ = 1200.0
PREVIEW_MOAN_SUPPRESS_FILTER = (
    "highpass=f=180,"
    "acompressor=threshold=-24dB:ratio=6:attack=3:release=100:makeup=1,"
    "equalizer=f=3000:t=q:w=1.2:g=4,"
    "alimiter=limit=0.90:attack=3:release=40"
)


def build_preview_moan_suppress_filter() -> str:
    """Chuỗi FFmpeg riêng cho Nghe thử & Xuất Audio: nén đỉnh hét/rên và đẩy rõ phụ âm, không kéo nền bằng dynaudnorm."""
    return PREVIEW_MOAN_SUPPRESS_FILTER


@dataclass(frozen=True)
class AudioExportItem:
    stt: int
    start_ms: int
    end_ms: int
    output_path: str
    audio_format: str = "wav"


def normalize_audio_format(audio_format: str, output_path: str = "") -> str:
    ext = os.path.splitext(output_path or "")[1].lstrip(".").lower()
    if ext in SUPPORTED_AUDIO_FORMATS:
        return ext
    fmt = (audio_format or "").strip().lower().lstrip(".")
    if fmt in SUPPORTED_AUDIO_FORMATS:
        return fmt
    raise ValueError(f"Định dạng âm thanh không được hỗ trợ: {audio_format!r} (chỉ hỗ trợ WAV/MP3).")


def format_ms_for_filename(ms: int) -> str:
    clamped = max(0, int(ms))
    seconds, millis = divmod(clamped, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}-{minutes:02d}-{seconds:02d}-{millis:03d}"


def format_segment_audio_filename(stt: int, start_ms: int, end_ms: int, audio_format: str = "wav") -> str:
    fmt = normalize_audio_format(audio_format)
    idx = max(1, int(stt))
    return f"{idx:04d}_{format_ms_for_filename(start_ms)}_{format_ms_for_filename(end_ms)}.{fmt}"


def format_selected_export_basename(stts: Sequence[int], prefix: str = "") -> str:
    """Short basename for selected-segments export: `7`, `1-10`, or with prefix `warning_7`, `warning_1-10`."""
    ordered = sorted(max(1, int(s)) for s in stts)
    if not ordered:
        raise ValueError("Không có đoạn phụ đề hợp lệ để đặt tên tệp xuất.")
    core = str(ordered[0]) if len(ordered) == 1 else f"{ordered[0]}-{ordered[-1]}"
    clean_prefix = (prefix or "").strip().strip("_-")
    return f"{clean_prefix}_{core}" if clean_prefix else core


def format_merged_audio_filename(
    stts: Sequence[int],
    audio_format: str = "wav",
    prefix: str = "",
) -> str:
    fmt = normalize_audio_format(audio_format)
    ordered = sorted(max(1, int(s)) for s in stts)
    clean_prefix = (prefix or "").strip().strip("_-")
    if not ordered:
        return f"{clean_prefix}_audio.{fmt}" if clean_prefix else f"audio.{fmt}"
    return f"{format_selected_export_basename(ordered, prefix=clean_prefix)}.{fmt}"


def build_export_ffmpeg_cmd(
    ffmpeg_exe: str,
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
    audio_format: str = "wav",
    audio_filter: str | None = None,
) -> list[str]:
    """Build an accurate FFmpeg slice command preserving source sample rate and channels."""
    start_ms = int(start_ms)
    end_ms = int(end_ms)
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError(f"Mốc thời gian không hợp lệ: {start_ms}ms -> {end_ms}ms")

    fmt = normalize_audio_format(audio_format, output_path)
    start_s = start_ms / 1000.0
    duration_s = (end_ms - start_ms) / 1000.0

    cmd: list[str] = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error"]
    # Hybrid fast+accurate seek: seek near target before -i, then exact decode after -i.
    if start_s > 2.0:
        fast_seek_s = start_s - 2.0
        cmd.extend(["-ss", f"{fast_seek_s:.3f}", "-i", video_path, "-ss", "2.000"])
    else:
        cmd.extend(["-i", video_path, "-ss", f"{start_s:.3f}"])

    cmd.extend(["-t", f"{duration_s:.3f}", "-vn", "-sn", "-dn", "-map", "0:a:0"])
    filter_expr = (audio_filter or "").strip()
    if filter_expr:
        cmd.extend(["-af", filter_expr])
    if fmt == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
    else:
        cmd.extend(["-c:a", "pcm_s16le"])
    cmd.append(output_path)
    return cmd


def _apply_pcm_wav_edge_fade(wav_path: str, edge_fade_ms: int) -> None:
    """Apply a short linear fade-in/out directly to 16-bit PCM WAV edges to prevent cut clicks."""
    fade_ms = max(0, int(edge_fade_ms or 0))
    if fade_ms <= 0:
        return
    with wave.open(wav_path, "rb") as wf:
        nchannels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sampwidth != 2 or nframes < 4 or nchannels <= 0:
        return
    fade_frames = min(int(round(framerate * fade_ms / 1000.0)), nframes // 4)
    if fade_frames <= 1:
        return

    samples = array.array("h")
    samples.frombytes(raw)
    denom = float(fade_frames)
    for f in range(fade_frames):
        gain = f / denom
        head_base = f * nchannels
        tail_base = (nframes - 1 - f) * nchannels
        for ch in range(nchannels):
            samples[head_base + ch] = int(round(samples[head_base + ch] * gain))
            samples[tail_base + ch] = int(round(samples[tail_base + ch] * gain))

    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(framerate)
        wf.writeframes(samples.tobytes())


def export_segment_audio(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
    audio_format: str = "wav",
    ffmpeg_exe: str | None = None,
    audio_filter: str | None = None,
) -> str:
    """Slice one timed segment from video_path to output_path (WAV/MP3, original sample rate & channels)."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Không tìm thấy tệp video nguồn: {video_path}")
    if not output_path:
        raise ValueError("Đường dẫn lưu tệp âm thanh không hợp lệ.")

    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    exe = ffmpeg_exe or RuntimePaths.get_ffmpeg_exe()
    cmd = build_export_ffmpeg_cmd(
        exe,
        video_path,
        start_ms,
        end_ms,
        output_path,
        audio_format,
        audio_filter=audio_filter,
    )
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        timeout=120,
    )
    if proc.returncode != 0:
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"FFmpeg xuất âm thanh thất bại: {detail}")

    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 44:
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        raise RuntimeError("Tệp âm thanh xuất ra rỗng (video có thể không có track audio tại mốc này).")
    return output_path


def _write_matching_silence_wav(reference_wav_path: str, silence_wav_path: str, duration_ms: int) -> str:
    """Create a silent PCM WAV matching the exact channels, sample width, and sample rate of reference_wav_path."""
    with wave.open(reference_wav_path, "rb") as ref:
        nchannels = ref.getnchannels()
        sampwidth = ref.getsampwidth()
        framerate = ref.getframerate()
    num_frames = max(1, int(round(framerate * duration_ms / 1000.0)))
    with wave.open(silence_wav_path, "wb") as out:
        out.setnchannels(nchannels)
        out.setsampwidth(sampwidth)
        out.setframerate(framerate)
        out.writeframes(b"\x00" * (num_frames * nchannels * sampwidth))
    return silence_wav_path


def _write_matching_tick_wav(
    reference_wav_path: str,
    tick_wav_path: str,
    duration_ms: int,
    tick_ms: int = DEFAULT_TRANSITION_TICK_MS,
    freq_hz: float = DEFAULT_TRANSITION_TICK_HZ,
    amplitude: float = 0.35,
) -> str:
    """Create a crisp transition tick centered inside duration_ms matching the reference WAV format."""
    with wave.open(reference_wav_path, "rb") as ref:
        nchannels = ref.getnchannels()
        sampwidth = ref.getsampwidth()
        framerate = ref.getframerate()

    total_ms = max(0, int(duration_ms or 0))
    safe_tick_ms = max(10, int(tick_ms or DEFAULT_TRANSITION_TICK_MS))
    effective_ms = max(total_ms, safe_tick_ms)
    num_frames = max(1, int(round(framerate * effective_ms / 1000.0)))

    if sampwidth != 2 or nchannels <= 0:
        with wave.open(tick_wav_path, "wb") as out:
            out.setnchannels(nchannels)
            out.setsampwidth(sampwidth)
            out.setframerate(framerate)
            out.writeframes(b"\x00" * (num_frames * nchannels * sampwidth))
        return tick_wav_path

    samples = array.array("h", [0] * (num_frames * nchannels))
    tick_frames = min(num_frames, max(1, int(round(framerate * safe_tick_ms / 1000.0))))
    start_frame = (num_frames - tick_frames) // 2
    attack_frames = max(1, int(round(framerate * 0.0015)))
    peak_level = max(0.0, min(0.95, float(amplitude))) * 32767.0
    two_pi_f = 2.0 * math.pi * float(freq_hz)
    two_pi_2f = 2.0 * math.pi * (2.0 * float(freq_hz))

    for i in range(tick_frames):
        t_s = i / float(framerate)
        attack = min(1.0, (i + 1) / float(attack_frames)) if i < attack_frames else 1.0
        env = attack * math.exp(-t_s / 0.008)
        wave_val = (math.sin(two_pi_f * t_s) + 0.3 * math.sin(two_pi_2f * t_s)) / 1.3
        sample_int = max(-32767, min(32767, int(round(peak_level * env * wave_val))))
        base = (start_frame + i) * nchannels
        for ch in range(nchannels):
            samples[base + ch] = sample_int

    with wave.open(tick_wav_path, "wb") as out:
        out.setnchannels(nchannels)
        out.setsampwidth(sampwidth)
        out.setframerate(framerate)
        out.writeframes(samples.tobytes())
    return tick_wav_path


def export_merged_segments_audio(
    video_path: str,
    segments: Sequence[tuple[int, int, int]],
    output_path: str,
    audio_format: str = "wav",
    ffmpeg_exe: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    gap_ms: int = DEFAULT_MERGE_GAP_MS,
    edge_fade_ms: int = DEFAULT_EDGE_FADE_MS,
    audio_filter: str | None = None,
    transition_tick: bool = False,
) -> str:
    """Slice segments ordered by ascending STT and concatenate into one WAV/MP3 preserving source audio."""
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Không tìm thấy tệp video nguồn: {video_path}")
    if not output_path:
        raise ValueError("Đường dẫn lưu tệp âm thanh không hợp lệ.")
    ordered = sorted(
        [(int(stt), int(s), int(e)) for stt, s, e in segments],
        key=lambda item: (item[0], item[1], item[2]),
    )
    if not ordered:
        raise ValueError("Không có đoạn âm thanh hợp lệ để gộp.")

    fmt = normalize_audio_format(audio_format, output_path)
    safe_gap_ms = max(0, int(gap_ms or 0))
    safe_fade_ms = max(0, int(edge_fade_ms or 0))
    out_dir = os.path.dirname(os.path.abspath(output_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    exe = ffmpeg_exe or RuntimePaths.get_ffmpeg_exe()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    total_steps = len(ordered) + 1

    with tempfile.TemporaryDirectory(prefix="seg_audio_merge_") as tmp_dir:
        part_paths: list[str] = []
        for idx, (stt, start_ms, end_ms) in enumerate(ordered, start=1):
            if is_cancelled and is_cancelled():
                return ""
            if progress_cb:
                progress_cb(idx - 1, total_steps, f"STT #{stt}")
            part_path = os.path.join(tmp_dir, f"part_{idx:04d}.wav")
            export_segment_audio(
                video_path,
                start_ms,
                end_ms,
                part_path,
                audio_format="wav",
                ffmpeg_exe=exe,
                audio_filter=audio_filter,
            )
            if safe_fade_ms > 0:
                _apply_pcm_wav_edge_fade(part_path, safe_fade_ms)
            part_paths.append(part_path)
            if progress_cb:
                progress_cb(idx, total_steps, f"STT #{stt}")

        if is_cancelled and is_cancelled():
            return ""
        if progress_cb:
            progress_cb(len(ordered), total_steps, os.path.basename(output_path))

        separator_path = None
        if len(part_paths) > 1:
            if transition_tick:
                separator_path = _write_matching_tick_wav(
                    part_paths[0], os.path.join(tmp_dir, "tick_sep.wav"), safe_gap_ms
                )
            elif safe_gap_ms > 0:
                separator_path = _write_matching_silence_wav(
                    part_paths[0], os.path.join(tmp_dir, "silence.wav"), safe_gap_ms
                )

        concat_list = os.path.join(tmp_dir, "concat.txt")
        with open(concat_list, "w", encoding="utf-8") as fh:
            for i, p in enumerate(part_paths):
                escaped = p.replace("\\", "/").replace("'", "'\\''")
                fh.write(f"file '{escaped}'\n")
                if separator_path is not None and i < len(part_paths) - 1:
                    sep_escaped = separator_path.replace("\\", "/").replace("'", "'\\''")
                    fh.write(f"file '{sep_escaped}'\n")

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
        cmd.append(output_path)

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
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass
            detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"FFmpeg gộp âm thanh thất bại: {detail}")

    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 44:
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass
        raise RuntimeError("Tệp âm thanh sau khi gộp bị rỗng.")
    if progress_cb:
        progress_cb(total_steps, total_steps, os.path.basename(output_path))
    return output_path


class SegmentAudioExportWorker(QThread):
    """Background worker exporting 1 or multiple timed audio segments (separate or merged by STT)."""

    progress_signal = Signal(int, int, str)
    finished_signal = Signal(list)
    error_signal = Signal(str)

    def __init__(
        self,
        video_path: str,
        items: Sequence[AudioExportItem],
        parent=None,
        *,
        merge_output_path: str | None = None,
        merge_format: str = "wav",
        merge_gap_ms: int = DEFAULT_MERGE_GAP_MS,
        merge_edge_fade_ms: int = DEFAULT_EDGE_FADE_MS,
        audio_filter: str | None = None,
        extra_gap_items: Sequence[tuple] | None = None,
        extra_gap_output_path: str | None = None,
        merge_transition_tick: bool = False,
        extra_gap_transition_tick: bool = False,
        merge_gap_spans: Sequence[tuple[int, int, int, int]] | None = None,
        extra_gap_tick_sep_ms: int = 500,
        video_duration_ms: int = 0,
    ):
        super().__init__(parent)
        self.video_path = video_path
        self.items = list(items)
        self.merge_output_path = merge_output_path
        self.merge_format = merge_format
        self.merge_gap_ms = merge_gap_ms
        self.merge_edge_fade_ms = merge_edge_fade_ms
        self.audio_filter = audio_filter
        self.extra_gap_items = list(extra_gap_items) if extra_gap_items else []
        self.extra_gap_output_path = extra_gap_output_path
        self.merge_transition_tick = bool(merge_transition_tick)
        self.extra_gap_transition_tick = bool(extra_gap_transition_tick)
        self.merge_gap_spans = list(merge_gap_spans) if merge_gap_spans else []
        self.extra_gap_tick_sep_ms = max(0, int(extra_gap_tick_sep_ms))
        self.video_duration_ms = max(0, int(video_duration_ms or 0))
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    @staticmethod
    def _normalize_gap_spans(raw_items: Sequence[tuple]) -> list[tuple[int, int, int, int]]:
        spans: list[tuple[int, int, int, int]] = []
        for entry in raw_items:
            if len(entry) >= 4:
                spans.append((int(entry[0]), int(entry[1]), int(entry[2]), int(entry[3])))
            elif len(entry) == 3:
                stt = int(entry[0])
                spans.append((stt, stt + 1, int(entry[1]), int(entry[2])))
        return spans

    def run(self) -> None:
        exported: list[str] = []
        try:
            if self.merge_output_path:
                if self.merge_gap_spans:
                    from core.media.gap_export_helper import export_smart_gap_audio_and_map

                    gap_out, map_out = export_smart_gap_audio_and_map(
                        self.video_path,
                        self.merge_gap_spans,
                        self.merge_output_path,
                        audio_format=self.merge_format,
                        progress_cb=lambda done, total, label: self.progress_signal.emit(done, total, label),
                        is_cancelled=lambda: self._is_cancelled,
                        tick_sep_ms=500,
                        edge_fade_ms=0,
                        audio_filter=self.audio_filter,
                        min_gap_ms=1,
                        context_ms=1000,
                        map_min_duration_ms=60_000,
                        video_duration_ms=self.video_duration_ms,
                        transition_tick=False,
                    )
                    if not self._is_cancelled:
                        if gap_out:
                            exported.append(gap_out)
                        if map_out:
                            exported.append(map_out)
                else:
                    segs = [(item.stt, item.start_ms, item.end_ms) for item in self.items]
                    merge_kwargs = {
                        "audio_format": self.merge_format,
                        "progress_cb": lambda done, total, label: self.progress_signal.emit(done, total, label),
                        "is_cancelled": lambda: self._is_cancelled,
                        "gap_ms": self.merge_gap_ms,
                        "edge_fade_ms": self.merge_edge_fade_ms,
                        "audio_filter": self.audio_filter,
                    }
                    if self.merge_transition_tick:
                        merge_kwargs["transition_tick"] = True
                    out_path = export_merged_segments_audio(
                        self.video_path,
                        segs,
                        self.merge_output_path,
                        **merge_kwargs,
                    )
                    if out_path and not self._is_cancelled:
                        exported.append(out_path)
            else:
                ordered_items = sorted(self.items, key=lambda it: (it.stt, it.start_ms, it.end_ms))
                total = len(ordered_items)
                for idx, item in enumerate(ordered_items, start=1):
                    if self._is_cancelled:
                        break
                    filename = os.path.basename(item.output_path)
                    self.progress_signal.emit(idx - 1, total, filename)
                    out_path = export_segment_audio(
                        self.video_path,
                        item.start_ms,
                        item.end_ms,
                        item.output_path,
                        audio_format=item.audio_format,
                        audio_filter=self.audio_filter,
                    )
                    exported.append(out_path)
                    self.progress_signal.emit(idx, total, filename)

            if not self._is_cancelled and self.extra_gap_items and self.extra_gap_output_path:
                from core.media.gap_export_helper import export_smart_gap_audio_and_map

                normalized_spans = self._normalize_gap_spans(self.extra_gap_items)
                if normalized_spans:
                    gap_out, map_out = export_smart_gap_audio_and_map(
                        self.video_path,
                        normalized_spans,
                        self.extra_gap_output_path,
                        audio_format=self.merge_format,
                        progress_cb=lambda done, total, label: self.progress_signal.emit(done, total, label),
                        is_cancelled=lambda: self._is_cancelled,
                        tick_sep_ms=self.extra_gap_tick_sep_ms,
                        edge_fade_ms=0,
                        audio_filter=self.audio_filter,
                        min_gap_ms=1,
                        context_ms=1000,
                        map_min_duration_ms=60_000,
                        video_duration_ms=self.video_duration_ms,
                        transition_tick=False,
                    )
                    if not self._is_cancelled:
                        if gap_out:
                            exported.append(gap_out)
                        if map_out:
                            exported.append(map_out)

            self.finished_signal.emit(exported)
        except Exception as exc:
            self.error_signal.emit(str(exc))
