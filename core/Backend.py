import os
import re
import subprocess
import json
import torch
from datetime import timedelta
# from faster_whisper import WhisperModel

_cached_model = None
_cached_model_size = None

def format_time(seconds):
    """Chuyển đổi giây thành định dạng thời gian SRT (HH:MM:SS,mmm)"""
    td = timedelta(seconds=seconds)
    hours = int(td.total_seconds() // 3600)
    minutes = int((td.total_seconds() % 3600) // 60)
    secs = int(td.total_seconds() % 60)
    milliseconds = int((seconds - int(seconds)) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def is_garbage(text: str) -> bool:
    """Lọc rác nhưng vẫn giữ tiếng rên vừa phải"""
    text = text.strip()
    if not text:
        return True

    hard_garbage = {
        "次回予告", "ご視聴ありがとうございました", "よいしょ",
        "Teksting av Nicolai", "Winther", "me", "早送り"
    }
    if text in hard_garbage:
        return True

    # Cho phép tiếng rên, chỉ bỏ nếu quá dài
    if re.fullmatch(r"[あアあぁー～んっはぁふぅ…。.！!？?\s、]+", text):
        return len(text) > 28

    return False


def get_whisper_model(model_size, compute_type):
    global _cached_model, _cached_model_size
    import torch  
    from faster_whisper import WhisperModel  
    from core.runtime.runtime_paths import RuntimePaths
    from core.project.model_manager import ModelManager # <--- THÊM DÒNG NÀY

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu" and "float16" in compute_type:
        compute_type = "int8"

    if _cached_model is None or _cached_model_size != model_size:
        print(f"[AI] Đang nạp model {model_size} vào {device.upper()}...")
        
        # [S7.2-T14] Ép Model Manager quyết định đường dẫn tải
        safe_model_path = ModelManager.get_model_path_for_inference(model_size)
        models_dir = RuntimePaths.get_models_dir()
        if safe_model_path == model_size:
            models_dir = ModelManager.prepare_models_storage("load model")
        
        _cached_model = WhisperModel(
            safe_model_path, # <--- TRUYỀN ĐƯỜNG DẪN QUYẾT ĐỊNH VÀO ĐÂY
            device=device, 
            compute_type=compute_type,
            download_root=str(models_dir),
            local_files_only=os.path.isdir(safe_model_path),
        )
        _cached_model_size = model_size
    return _cached_model





def _probe_video_resolution(video_path):
    from core.runtime.runtime_paths import RuntimePaths

    result = subprocess.run(
        [
            RuntimePaths.get_ffprobe_exe(), "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "json", video_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(result.stdout).get("streams", [])
    if not streams or not streams[0].get("width") or not streams[0].get("height"):
        raise ValueError("Không đọc được độ phân giải video để render hardsub.")
    return int(streams[0]["width"]), int(streams[0]["height"])


def _parse_ass_time_to_ms(val) -> int:
    if isinstance(val, bool):
        return 0
    if isinstance(val, int):
        return max(0, val)
    if isinstance(val, float):
        return max(0, int(round(val * 1000)))
    raw = str(val or "").strip()
    if not raw:
        return 0
    from core.srt_parser import time_str_to_ms
    return max(0, int(time_str_to_ms(raw)))


def _format_ass_timestamp(val) -> str:
    ms = _parse_ass_time_to_ms(val)
    total_cs = max(0, ms) // 10
    hours, remainder = divmod(total_cs, 360000)
    minutes, centiseconds = divmod(remainder, 6000)
    seconds, centiseconds = divmod(centiseconds, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _resolve_placement_xy(placement_state) -> tuple[float, float]:
    if not placement_state:
        return 0.5, 0.85
    mode = str(getattr(placement_state, "mode", "bottom")).lower()
    if mode == "top":
        return 0.5, 0.12
    if mode == "center":
        return 0.5, 0.5
    if mode == "custom":
        return float(getattr(placement_state, "x", 0.5)), float(getattr(placement_state, "y", 0.85))
    return 0.5, 0.85


def _build_multistyle_ass(segments, width, height, placement_state, global_style, custom_presets=None, animation_config=None):
    from core import subtitle_ass
    from core.subtitle.style_preset_resolver import StylePresetResolver

    global_s = dict(global_style or {})
    font_name = str(global_s.get("font_name", "Segoe UI")).replace(",", " ")
    base_size = int(global_s.get("font_size", 20) or 20)
    outline_normal = float(global_s.get("outline_width", 2.0) or 2.0)

    loud_s = StylePresetResolver.resolve_style("loud", global_s, custom_presets=custom_presets)
    whisper_s = StylePresetResolver.resolve_style("whisper", global_s, custom_presets=custom_presets)
    custom_s = StylePresetResolver.resolve_style("custom", global_s, custom_presets=custom_presets)

    def hex_to_ass_color(hex_str: str) -> str:
        hex_clean = str(hex_str).lstrip("#")
        if len(hex_clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in hex_clean):
            r, g, b = hex_clean[0:2], hex_clean[2:4], hex_clean[4:6]
            return f"&H00{b}{g}{r}".upper()
        return "&H00FFFFFF"

    color_normal = hex_to_ass_color(global_s.get("font_color", "#FFFFFF"))
    color_outline = hex_to_ass_color(global_s.get("outline_color", "#000000"))

    def _style_line(name: str, resolved: dict) -> str:
        c_primary = hex_to_ass_color(resolved.get("font_color", "#FFFFFF"))
        c_outline = hex_to_ass_color(resolved.get("outline_color", "#000000"))
        size = int(resolved.get("font_size", base_size))
        bold = -1 if resolved.get("bold", False) else 0
        italic = -1 if resolved.get("italic", False) else 0
        outline = float(resolved.get("outline_width", outline_normal))
        return (
            f"Style: {name},{font_name},{size},{c_primary},{c_primary},{c_outline},&H00000000,"
            f"{bold},{italic},0,0,100,100,0,0,1,{outline},0,5,10,10,10,1"
        )

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Style_Normal,{font_name},{base_size},{color_normal},{color_normal},{color_outline},&H00000000,0,0,0,0,100,100,0,0,1,{outline_normal},0,5,10,10,10,1
{_style_line("Style_Loud", loud_s)}
{_style_line("Style_Whisper", whisper_s)}
{_style_line("Style_Custom", custom_s)}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    dialogues = []
    x, y = _resolve_placement_xy(placement_state)
    style_map = {
        "loud": "Style_Loud",
        "whisper": "Style_Whisper",
        "custom": "Style_Custom",
    }

    preset_metrics = {
        "normal": (base_size, color_normal),
        "loud": (int(loud_s.get("font_size", base_size)), hex_to_ass_color(loud_s.get("font_color", "#FFFFFF"))),
        "whisper": (int(whisper_s.get("font_size", base_size)), hex_to_ass_color(whisper_s.get("font_color", "#FFFFFF"))),
        "custom": (int(custom_s.get("font_size", base_size)), hex_to_ass_color(custom_s.get("font_color", "#FFFFFF"))),
    }

    for seg in segments:
        preset = str(seg.get("style_preset") or "normal").lower().strip()
        style_name = style_map.get(preset, "Style_Normal")
        seg_font_size, seg_ass_color = preset_metrics.get(preset, preset_metrics["normal"])
        start_val = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
        end_val = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
        start_ms = _parse_ass_time_to_ms(start_val)
        end_ms = _parse_ass_time_to_ms(end_val)

        events = subtitle_ass.build_animated_ass_events(
            seg.get("text", ""),
            start_ms,
            end_ms,
            width,
            height,
            x,
            y,
            font_size=seg_font_size,
            primary_ass_color=seg_ass_color,
            animation_config=animation_config,
        )
        for ev_start, ev_end, ev_text in events:
            dialogues.append(
                f"Dialogue: 0,{_format_ass_timestamp(ev_start)},{_format_ass_timestamp(ev_end)},{style_name},,0,0,0,,{ev_text}"
            )

    return header + "\n".join(dialogues) + "\n"


def _build_positioned_ass(srt_path, width, height, placement_state, font_size, font_name, animation_config=None):
    font_name = str(font_name).replace(',', ' ')
    from core import subtitle_ass
    from core.subtitle.subtitle_parser import parse_srt_content

    with open(srt_path, "r", encoding="utf-8", errors="ignore") as handle:
        segments = parse_srt_content(handle.read())

    def ass_time(milliseconds):
        total_cs = max(0, int(milliseconds)) // 10
        hours, remainder = divmod(total_cs, 360000)
        minutes, centiseconds = divmod(remainder, 6000)
        seconds, centiseconds = divmod(centiseconds, 100)
        return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""".format(width=width, height=height, font_name=font_name, font_size=font_size)

    px, py = _resolve_placement_xy(placement_state)
    dialogues = []
    for segment in segments:
        events = subtitle_ass.build_animated_ass_events(
            segment.get("text", ""),
            int(segment["start"]),
            int(segment["end"]),
            width,
            height,
            px,
            py,
            font_size=int(font_size or 24),
            primary_ass_color="&H00FFFFFF",
            animation_config=animation_config,
        )
        for ev_start, ev_end, ev_text in events:
            dialogues.append(
                f"Dialogue: 0,{ass_time(ev_start)},{ass_time(ev_end)},Default,,0,0,0,,{ev_text}"
            )
    return header + "\n".join(dialogues) + "\n"


_CACHED_VIDEO_ENCODER = None


def detect_video_encoder(ffmpeg_path: str = None) -> tuple[str, str]:
    """
    Tự động dò tìm bộ mã hóa video tăng tốc phần cứng tốt nhất (NVIDIA NVENC, Intel QSV, AMD AMF)
    với cơ chế dự phòng an toàn về CPU (libx264).
    Trả về: (codec_name, display_desc) ví dụ: ('h264_nvenc', 'NVIDIA NVENC (GPU)')
    """
    global _CACHED_VIDEO_ENCODER
    if _CACHED_VIDEO_ENCODER is not None:
        return _CACHED_VIDEO_ENCODER

    if not ffmpeg_path:
        from core.runtime.runtime_paths import RuntimePaths
        ffmpeg_path = RuntimePaths.get_ffmpeg_exe()

    candidates = [
        ("h264_nvenc", "NVIDIA NVENC (GPU)"),
        ("h264_qsv", "Intel QuickSync (GPU)"),
        ("h264_amf", "AMD AMF (GPU)"),
    ]
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

    for enc, desc in candidates:
        try:
            res = subprocess.run(
                [ffmpeg_path, "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.04", "-c:v", enc, "-f", "null", "-"],
                capture_output=True,
                creationflags=creation_flags,
                timeout=3
            )
            if res.returncode == 0:
                _CACHED_VIDEO_ENCODER = (enc, desc)
                return _CACHED_VIDEO_ENCODER
        except Exception:
            continue

    _CACHED_VIDEO_ENCODER = ("libx264", "CPU Software (libx264)")
    return _CACHED_VIDEO_ENCODER


def _run_ffmpeg_with_fallback(
    cmd_builder,
    encoder: str,
    log_callback=None,
    process_callback=None,
    cancel_check=None,
    error_context: str = "render video",
):
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

    def _execute_ffmpeg(codec):
        if cancel_check and cancel_check():
            return -15
        cmd = cmd_builder(codec)
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            encoding='utf-8',
            errors='ignore',
            creationflags=creation_flags
        )

        if process_callback:
            process_callback(process)

        try:
            for line in process.stdout:
                if cancel_check and cancel_check():
                    if process.poll() is None:
                        try:
                            process.terminate()
                            process.kill()
                        except Exception:
                            pass
                    break
                cleaned_line = line.strip()
                if cleaned_line:
                    if log_callback and any(k in cleaned_line for k in ["frame=", "time=", "size=", "bitrate=", "Stream #", "Error"]):
                        log_callback(f"[FFmpeg] {cleaned_line}")
        finally:
            if process.stdout:
                process.stdout.close()

            if process.poll() is None:
                try:
                    process.terminate()
                    process.kill()
                except Exception:
                    pass
            process.wait()

        return process.returncode

    if cancel_check and cancel_check():
        return -15, "cancel"

    ret = _execute_ffmpeg(encoder)
    if cancel_check and cancel_check():
        return -15, "cancel"

    if ret not in (0, -9, -15) and encoder != "libx264":
        if log_callback:
            log_callback(f"[FFmpeg] GPU encoder {encoder} thất bại (mã {ret}), tự động chuyển về CPU (libx264)...")
        ret = _execute_ffmpeg("libx264")

    if cancel_check and cancel_check():
        return -15, "cancel"

    if ret not in (0, -9, -15):
        raise Exception(f"FFmpeg gặp lỗi khi {error_context} (Mã lỗi: {ret})")

    outcome = "success" if ret == 0 else "cancel"
    return ret, outcome


def burn_hardsub(video_path, srt_path, output_path, font_size=42, font_color="white", font_name="Arial", progress_callback=None, log_callback=None, process_callback=None, placement_state=None, video_resolution=None, segments=None, outline_width=2.0, custom_presets=None, cancel_check=None, animation_config=None):
    base_name, _ = os.path.splitext(output_path)
    final_output_path = f"{base_name}.mp4"

    if log_callback:
        log_callback(f"[FFmpeg] Bắt đầu render hardsub cho: {os.path.basename(video_path)}")

    output_dir = os.path.dirname(final_output_path)
    if output_dir and not os.path.exists(output_dir):
        os.makedirs(output_dir, exist_ok=True)

    from core.runtime.runtime_paths import RuntimePaths
    ffmpeg_path = RuntimePaths.get_ffmpeg_exe()
    encoder, encoder_desc = detect_video_encoder(ffmpeg_path)
    if log_callback:
        log_callback(f"[FFmpeg] Bộ mã hóa video: {encoder_desc} ({encoder})")
    
    temp_ass = None
    subtitle_path = srt_path
    is_custom = getattr(placement_state, "mode", "bottom") == "custom"


    from core import subtitle_ass
    has_active_anim = subtitle_ass.is_animation_active(animation_config)

    if segments:
        width, height = video_resolution or _probe_video_resolution(video_path)
        global_style = {
            "font_name": font_name,
            "font_size": font_size,
            "font_color": font_color,
            "outline_width": outline_width,
        }
        ass_content = _build_multistyle_ass(
            segments, width, height, placement_state, global_style,
            custom_presets=custom_presets,
            animation_config=animation_config,
        )
        temp_ass = subtitle_ass.temporary_ass_file(ass_content)
        subtitle_path = temp_ass.path
    elif is_custom or has_active_anim:
        width, height = video_resolution or _probe_video_resolution(video_path)
        ass_content = _build_positioned_ass(
            srt_path, width, height, placement_state, font_size, font_name,
            animation_config=animation_config,
        )
        temp_ass = subtitle_ass.temporary_ass_file(ass_content)
        subtitle_path = temp_ass.path

    formatted_subtitle_path = subtitle_path.replace('\\', '/').replace(':', '\\:')
    formatted_subtitle_path = formatted_subtitle_path.replace("'", r"\'")
    safe_font_name = str(font_name).replace('\\', r'\\').replace(',', r'\,').replace("'", r"\'")

    use_temp_ass = (temp_ass is not None)
    sub_filter = (
        f"subtitles='{formatted_subtitle_path}'"
        if use_temp_ass
        else f"subtitles='{formatted_subtitle_path}':force_style='FontSize={font_size},FontName={safe_font_name},PrimaryColour=&H00FFFFFF&'"
    )

    def _build_cmd(codec):
        cmd = [
            ffmpeg_path, "-y",
            "-i", video_path,
            "-vf", sub_filter,
            "-c:v", codec,
            "-c:a", "aac",
            "-async", "1",
            "-ignore_unknown",
            final_output_path,
        ]
        return cmd

    outcome = "failure"
    try:
        ret, outcome = _run_ffmpeg_with_fallback(
            _build_cmd,
            encoder=encoder,
            log_callback=log_callback,
            process_callback=process_callback,
            cancel_check=cancel_check,
            error_context="render hardsub",
        )
        if outcome == "cancel":
            return

        if log_callback:
            log_callback(f"[FFmpeg] Hoàn tất: {os.path.basename(final_output_path)}")

        if progress_callback:
            progress_callback(100, f"Hoàn tất chèn hardsub: {os.path.basename(final_output_path)}")
    finally:
        if temp_ass:
            temp_ass.finish(outcome)
