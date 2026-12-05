import os
import re
import tempfile
from dataclasses import dataclass

from core.subtitle_placement import normalized_to_pixel_anchor

_MOVE_APPEAR_MODES = {"slide_left", "drop_in", "glitch_snap"}
_MOVE_DISAPPEAR_MODES = {"slide_right", "rise_out", "glitch_cut"}
_CLIP_APPEAR_MODES = {"wipe_right", "curtain_open", "shutter_in"}
_CLIP_DISAPPEAR_MODES = {"wipe_out", "curtain_close", "shutter_out"}
_SPARK_ASS_COLOR = "&H00FFF7E0&"


def _cfg_get(cfg, key: str, default=None):
    if cfg is None:
        return default
    if isinstance(cfg, dict):
        return cfg.get(key, default)
    return getattr(cfg, key, default)


def _mode_value(val, default: str) -> str:
    if val is None:
        return default
    raw = getattr(val, "value", val)
    text = str(raw).strip().lower()
    return text or default


def _normalize_ass_inline_color(color: str) -> str:
    c = str(color or "&H00FFFFFF").strip()
    if not c.startswith("&H"):
        c = "&H00FFFFFF"
    if not c.endswith("&"):
        c += "&"
    return c


def is_animation_active(animation_config) -> bool:
    """Return True when animation_config requests at least one active ASS motion or text effect."""
    if animation_config is None:
        return False
    if not bool(_cfg_get(animation_config, "enabled", True)):
        return False
    if bool(_cfg_get(animation_config, "reduced_motion", False)):
        return False
    appear = _mode_value(_cfg_get(animation_config, "appear_mode", "instant"), "instant")
    disappear = _mode_value(_cfg_get(animation_config, "disappear_mode", "instant"), "instant")
    effect = _mode_value(_cfg_get(animation_config, "text_effect", "normal"), "normal")
    fade_in = max(0, int(_cfg_get(animation_config, "fade_in_ms", 0) or 0))
    fade_out = max(0, int(_cfg_get(animation_config, "fade_out_ms", 0) or 0))
    return (
        (appear != "instant" and fade_in > 0)
        or (disappear != "instant" and fade_out > 0)
        or effect != "normal"
    )


def _estimate_text_box(text: str, width: int, height: int, px: int, py: int, font_size: int) -> tuple[int, int, int, int]:
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n") or [""]
    fs = max(12, int(font_size or 24))
    max_units = 1.0
    for line in lines:
        units = sum(1.05 if ord(ch) > 0x2E80 else 0.62 for ch in line)
        if units > max_units:
            max_units = units
    half_w = min(width // 2, max(fs * 2, int(round(max_units * fs * 0.55)) + fs * 2))
    half_h = min(height // 2, max(int(fs * 0.9), int(round(len(lines) * fs * 0.72)) + int(fs * 0.6)))
    x1 = max(0, px - half_w)
    x2 = min(width, px + half_w)
    y1 = max(0, py - half_h)
    y2 = min(height, py + half_h)
    return x1, y1, x2, y2


def _apply_text_effect(
    text: str,
    effect: str,
    start_offset_ms: int,
    end_offset_ms: int,
    primary_ass_color: str,
) -> str:
    clean_text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    content_dur = max(1, end_offset_ms - start_offset_ms)
    c_primary = _normalize_ass_inline_color(primary_ass_color)

    if effect == "typewriter":
        chars = list(clean_text)
        visible_total = sum(1 for ch in chars if ch != "\n")
        if visible_total <= 0:
            return escape_ass_text(clean_text)
        parts = []
        idx = 0
        for ch in chars:
            if ch == "\n":
                parts.append(r"\N")
                continue
            t_show = start_offset_ms + int(content_dur * idx / visible_total)
            t_done = min(end_offset_ms, t_show + 15)
            parts.append(f"{{\\alpha&HFF&\\t({t_show},{t_done},\\alpha&H00&)}}{escape_ass_text(ch)}")
            idx += 1
        return "".join(parts)

    if effect in ("smooth_word_fade", "shimmer", "ribbon_sweep"):
        lines = clean_text.split("\n")
        tokenized = [re.split(r"(\s+)", ln) for ln in lines]
        total_words = sum(1 for toks in tokenized for tok in toks if tok and not tok.isspace())
        if total_words <= 0:
            return escape_ass_text(clean_text)
        span = max(1, int(content_dur * (0.65 if effect == "smooth_word_fade" else 1.0)))
        step = span / total_words
        out_lines = []
        w_idx = 0
        for toks in tokenized:
            line_parts = []
            for tok in toks:
                if not tok:
                    continue
                if tok.isspace():
                    line_parts.append(tok)
                    continue
                esc = escape_ass_text(tok)
                if effect == "smooth_word_fade":
                    t1 = start_offset_ms + int(step * w_idx)
                    t2 = min(end_offset_ms, t1 + max(45, int(step * 1.4)))
                    line_parts.append(f"{{\\alpha&HFF&\\t({t1},{t2},\\alpha&H00&)}}{esc}")
                else:
                    t_mid = start_offset_ms + int(content_dur * (w_idx + 0.5) / total_words)
                    band = max(45, int(content_dur / max(2, total_words)))
                    t1 = max(start_offset_ms, t_mid - band)
                    t2 = min(end_offset_ms, t_mid + band)
                    line_parts.append(
                        f"{{\\t({t1},{t_mid},\\1c{_SPARK_ASS_COLOR})\\t({t_mid},{t2},\\1c{c_primary})}}{esc}"
                    )
                w_idx += 1
            out_lines.append("".join(line_parts))
        return r"\N".join(out_lines)

    if effect == "lead_spark":
        match = re.match(r"^(\s*)(\S+)(.*)$", clean_text, flags=re.S)
        if not match:
            return escape_ass_text(clean_text)
        leading_ws, first_word, rest = match.groups()
        settle_end = min(end_offset_ms, start_offset_ms + max(80, int(content_dur * 0.55)))
        lead_tag = (
            f"{{\\1c{_SPARK_ASS_COLOR}\\blur1.2"
            f"\\t({start_offset_ms},{settle_end},\\1c{c_primary}\\blur0)}}"
        )
        return f"{leading_ws}{lead_tag}{escape_ass_text(first_word)}{{\\1c{c_primary}\\blur0}}{escape_ass_text(rest)}"

    return escape_ass_text(clean_text)


def _clip_tags(
    appear: str,
    disappear: str,
    fade_in: int,
    fade_out: int,
    duration_ms: int,
    width: int,
    height: int,
    px: int,
    py: int,
    box: tuple[int, int, int, int],
) -> list[str]:
    x1, y1, x2, y2 = box
    tags = []
    exit_start = max(0, duration_ms - fade_out)
    use_enter_clip = appear in _CLIP_APPEAR_MODES and fade_in > 0
    use_exit_clip = disappear in _CLIP_DISAPPEAR_MODES and fade_out > 0

    if use_enter_clip:
        if appear == "wipe_right":
            tags.append(f"\\clip({x1},0,{x1},{height})")
            target = f"{x1},0,{x2},{height}" if use_exit_clip else f"0,0,{width},{height}"
            tags.append(f"\\t(0,{fade_in},0.5,\\clip({target}))")
        elif appear == "curtain_open":
            tags.append(f"\\clip({px},0,{px},{height})")
            target = f"{x1},0,{x2},{height}" if use_exit_clip else f"0,0,{width},{height}"
            tags.append(f"\\t(0,{fade_in},0.5,\\clip({target}))")
        elif appear == "shutter_in":
            tags.append(f"\\clip(0,{py},{width},{py})")
            target = f"0,{y1},{width},{y2}" if use_exit_clip else f"0,0,{width},{height}"
            tags.append(f"\\t(0,{fade_in},0.5,\\clip({target}))")
    elif use_exit_clip:
        if disappear in ("wipe_out", "curtain_close"):
            tags.append(f"\\clip({x1},0,{x2},{height})")
        elif disappear == "shutter_out":
            tags.append(f"\\clip(0,{y1},{width},{y2})")

    if use_exit_clip:
        if disappear == "wipe_out":
            tags.append(f"\\t({exit_start},{duration_ms},\\clip({x2},0,{x2},{height}))")
        elif disappear == "curtain_close":
            tags.append(f"\\t({exit_start},{duration_ms},\\clip({px},0,{px},{height}))")
        elif disappear == "shutter_out":
            tags.append(f"\\t({exit_start},{duration_ms},\\clip(0,{py},{width},{py}))")
    return tags


def build_animated_ass_events(
    text: str,
    start_ms: int,
    end_ms: int,
    width: int,
    height: int,
    x: float,
    y: float,
    *,
    font_size: int = 24,
    primary_ass_color: str = "&H00FFFFFF",
    animation_config=None,
) -> list[tuple[int, int, str]]:
    """Build one or two ASS (start_ms, end_ms, dialogue_text) events matching SubtitleAnimationConfig."""
    start_ms = max(0, int(start_ms))
    end_ms = max(start_ms + 1, int(end_ms))
    if not str(text or "").strip() or not is_animation_active(animation_config):
        return [(start_ms, end_ms, build_ass_dialogue(text, width, height, x, y))]

    appear = _mode_value(_cfg_get(animation_config, "appear_mode", "instant"), "instant")
    disappear = _mode_value(_cfg_get(animation_config, "disappear_mode", "instant"), "instant")
    effect = _mode_value(_cfg_get(animation_config, "text_effect", "normal"), "normal")
    raw_in = max(0, int(_cfg_get(animation_config, "fade_in_ms", 160) or 0)) if appear != "instant" else 0
    raw_out = max(0, int(_cfg_get(animation_config, "fade_out_ms", 140) or 0)) if disappear != "instant" else 0

    duration_ms = max(1, end_ms - start_ms)
    if raw_in + raw_out > duration_ms and (raw_in + raw_out) > 0:
        ratio = duration_ms / float(raw_in + raw_out)
        fade_in = int(raw_in * ratio)
        fade_out = max(0, duration_ms - fade_in) if raw_out > 0 else 0
    else:
        fade_in = raw_in
        fade_out = raw_out

    px, py = normalized_to_pixel_anchor(width, height, x, y)
    scale_px = max(0.75, float(height) / 720.0)
    dx_slide = int(round(24 * scale_px))
    dy_drop = int(round(10 * scale_px))
    dy_rise = int(round(8 * scale_px))
    dx_glitch = int(round(6 * scale_px))
    box = _estimate_text_box(text, width, height, px, py, font_size)

    enter_moves = appear in _MOVE_APPEAR_MODES and fade_in > 0
    exit_moves = disappear in _MOVE_DISAPPEAR_MODES and fade_out > 0

    def _enter_offset() -> tuple[int, int]:
        if appear == "slide_left":
            return px + dx_slide, py
        if appear == "drop_in":
            return px, max(0, py - dy_drop)
        if appear == "glitch_snap":
            return px + dx_glitch, py
        return px, py

    def _exit_offset() -> tuple[int, int]:
        if disappear == "slide_right":
            return min(width, px + dx_slide), py
        if disappear == "rise_out":
            return px, max(0, py - dy_rise)
        if disappear == "glitch_cut":
            return min(width, px + dx_glitch), py
        return px, py

    # ASS supports only one \move per Dialogue line -> split seamlessly at exit_start when both enter & exit move.
    if enter_moves and exit_moves and (end_ms - fade_out) > start_ms:
        split_ms = end_ms - fade_out
        first_dur = max(1, split_ms - start_ms)
        ex, ey = _enter_offset()
        enter_tags = ["\\an5", f"\\move({ex},{ey},{px},{py},0,{min(fade_in, first_dur)})"]
        if appear == "glitch_snap":
            t_snap = max(1, min(fade_in, first_dur) // 3)
            enter_tags.append(f"\\alpha&H59&\\t(0,{t_snap},\\alpha&H00&)")
        else:
            enter_tags.append(f"\\fad({min(fade_in, first_dur)},0)")
        body_1 = _apply_text_effect(text, effect, min(fade_in, first_dur), first_dur, primary_ass_color)

        ox, oy = _exit_offset()
        exit_dur = max(1, end_ms - split_ms)
        exit_tags = ["\\an5", f"\\move({px},{py},{ox},{oy},0,{exit_dur})"]
        if disappear == "glitch_cut":
            exit_tags.append(f"\\t(0,{exit_dur},\\alpha&H99&)")
        else:
            exit_tags.append(f"\\fad(0,{exit_dur})")
        body_2 = escape_ass_text(text)

        return [
            (start_ms, split_ms, f"{{{''.join(enter_tags)}}}{body_1}"),
            (split_ms, end_ms, f"{{{''.join(exit_tags)}}}{body_2}"),
        ]

    tags = ["\\an5"]
    exit_start = max(0, duration_ms - fade_out)
    if enter_moves:
        ex, ey = _enter_offset()
        tags.append(f"\\move({ex},{ey},{px},{py},0,{fade_in})")
    elif exit_moves:
        ox, oy = _exit_offset()
        tags.append(f"\\move({px},{py},{ox},{oy},{exit_start},{duration_ms})")
    else:
        tags.append(f"\\pos({px},{py})")

    fad_in = fade_in if (appear in ("slide_left", "drop_in") and fade_in > 0) else 0
    fad_out = fade_out if (disappear in ("slide_right", "rise_out") and fade_out > 0) else 0
    if fad_in > 0 or fad_out > 0:
        tags.append(f"\\fad({fad_in},{fad_out})")

    if appear == "glitch_snap" and fade_in > 0:
        t_snap = max(1, fade_in // 3)
        tags.append(f"\\alpha&H59&\\t(0,{t_snap},\\alpha&H00&)")
    if disappear == "glitch_cut" and fade_out > 0:
        tags.append(f"\\t({exit_start},{duration_ms},\\alpha&H99&)")

    tags.extend(_clip_tags(appear, disappear, fade_in, fade_out, duration_ms, width, height, px, py, box))

    body = _apply_text_effect(text, effect, fade_in, max(fade_in + 1, exit_start), primary_ass_color)
    return [(start_ms, end_ms, f"{{{''.join(tags)}}}{body}")]


def escape_ass_text(text: str) -> str:
    """Escape subtitle text without re-processing escape sequences we create."""
    escaped = []
    for char in str(text).replace("\r\n", "\n").replace("\r", "\n"):
        if char == "\n":
            escaped.append(r"\N")
        elif char == "\\":
            escaped.append(r"\\")
        elif char == "{":
            escaped.append(r"\{")
        elif char == "}":
            escaped.append(r"\}")
        else:
            escaped.append(char)
    return "".join(escaped)


def build_ass_dialogue(text: str, width: int, height: int, x: float, y: float) -> str:
    pixel_x, pixel_y = normalized_to_pixel_anchor(width, height, x, y)
    return f"{{\\an5\\pos({pixel_x},{pixel_y})}}{escape_ass_text(text)}"


@dataclass
class TemporaryAssFile:
    path: str
    _cleaned: bool = False

    def finish(self, outcome: str) -> None:
        if self._cleaned:
            return
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        self._cleaned = True


def temporary_ass_file(text: str) -> TemporaryAssFile:
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".ass",
        prefix="subtitle_",
        delete=False,
    )
    try:
        handle.write(str(text))
    finally:
        handle.close()
    return TemporaryAssFile(handle.name)
