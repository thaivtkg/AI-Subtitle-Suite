from dataclasses import dataclass
from ui.widgets.animation_types import (
    SubtitleAppearMode,
    SubtitleDisappearMode,
    SubtitleTextEffect,
)


@dataclass
class SubtitleAnimationConfig:
    enabled: bool = True

    appear_mode: SubtitleAppearMode = SubtitleAppearMode.WIPE_RIGHT
    disappear_mode: SubtitleDisappearMode = SubtitleDisappearMode.WIPE_OUT

    fade_in_ms: int = 160
    fade_out_ms: int = 140

    text_effect: SubtitleTextEffect = SubtitleTextEffect.NORMAL

    reduced_motion: bool = False
