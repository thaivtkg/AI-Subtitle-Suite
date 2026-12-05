from dataclasses import dataclass
from enum import Enum


class SubtitleAppearMode(Enum):
    INSTANT = "instant"
    WIPE_RIGHT = "wipe_right"
    CURTAIN_OPEN = "curtain_open"
    SHUTTER_IN = "shutter_in"
    GLITCH_SNAP = "glitch_snap"
    SLIDE_LEFT = "slide_left"
    DROP_IN = "drop_in"


class SubtitleDisappearMode(Enum):
    INSTANT = "instant"
    WIPE_OUT = "wipe_out"
    CURTAIN_CLOSE = "curtain_close"
    SHUTTER_OUT = "shutter_out"
    GLITCH_CUT = "glitch_cut"
    RISE_OUT = "rise_out"
    SLIDE_RIGHT = "slide_right"


class SubtitleTextEffect(Enum):
    NORMAL = "normal"
    SHIMMER = "shimmer"
    SMOOTH_WORD_FADE = "smooth_word_fade"
    LEAD_SPARK = "lead_spark"
    RIBBON_SWEEP = "ribbon_sweep"
    TYPEWRITER = "typewriter"


class SubtitleAnimationState(Enum):
    HIDDEN = "hidden"
    ENTERING = "entering"
    VISIBLE = "visible"
    EXITING = "exiting"


@dataclass(frozen=True)
class SubtitleRenderInput:
    """Hợp đồng dữ liệu hiển thị bất biến (Immutable Presentation Input)"""
    segment_id: int
    start_ms: int
    end_ms: int
    text: str
    style_preset: str | None = None
