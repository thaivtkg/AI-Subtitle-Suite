from dataclasses import dataclass
from ui.widgets.animation_types import SubtitleAnimationState


@dataclass
class SubtitleVisualState:
    segment_id: str | int | None = None

    # Render Properties
    opacity: float = 1.0
    x_offset: float = 0.0
    y_offset: float = 0.0
    clip_x_range: tuple[float, float] = (0.0, 1.0)
    clip_y_range: tuple[float, float] = (0.0, 1.0)
    visible_chars: int = -1
    show_cursor: bool = False
    shimmer_pos: float = -1.0
    word_fade_progress: float = -1.0
    lead_spark_strength: float = 0.0
    ribbon_progress: float = -1.0

    # Lifecycle Tracking
    animation_state: SubtitleAnimationState = SubtitleAnimationState.HIDDEN

    def reset(self):
        """Khôi phục trạng thái về mặc định khi segment đổi hoặc kết thúc"""
        self.segment_id = None
        self.opacity = 1.0
        self.x_offset = 0.0
        self.y_offset = 0.0
        self.clip_x_range = (0.0, 1.0)
        self.clip_y_range = (0.0, 1.0)
        self.visible_chars = -1
        self.show_cursor = False
        self.shimmer_pos = -1.0
        self.word_fade_progress = -1.0
        self.lead_spark_strength = 0.0
        self.ribbon_progress = -1.0
        self.animation_state = SubtitleAnimationState.HIDDEN
