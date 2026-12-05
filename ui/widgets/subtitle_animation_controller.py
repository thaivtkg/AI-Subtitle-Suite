from ui.widgets.animation_config import SubtitleAnimationConfig
from ui.widgets.animation_types import (
    SubtitleAnimationState,
    SubtitleAppearMode,
    SubtitleDisappearMode,
    SubtitleRenderInput,
    SubtitleTextEffect,
)
from ui.widgets.subtitle_visual_state import SubtitleVisualState


class SubtitleAnimationController:
    def __init__(self, config: SubtitleAnimationConfig):
        self.config = config
        self.current_state = SubtitleVisualState()

    def update_config(self, new_config: SubtitleAnimationConfig):
        self.config = new_config

    def calculate_state(self, current_time_ms: int, render_input: SubtitleRenderInput | None) -> SubtitleVisualState:
        if not self.config.enabled or self.config.reduced_motion or not render_input or not render_input.text.strip():
            self.current_state.reset()
            if render_input:
                self.current_state.segment_id = render_input.segment_id
                self.current_state.animation_state = SubtitleAnimationState.VISIBLE
            return self.current_state

        start_ms = render_input.start_ms
        end_ms = render_input.end_ms
        text_len = len(render_input.text)
        seg_id = render_input.segment_id

        if self.current_state.segment_id != seg_id:
            self.current_state.reset()
            self.current_state.segment_id = seg_id

        # Reset các tham số khung hình tạm thời
        self.current_state.x_offset = 0.0
        self.current_state.y_offset = 0.0
        self.current_state.clip_x_range = (0.0, 1.0)
        self.current_state.clip_y_range = (0.0, 1.0)
        self.current_state.visible_chars = -1
        self.current_state.show_cursor = False
        self.current_state.shimmer_pos = -1.0
        self.current_state.word_fade_progress = -1.0
        self.current_state.lead_spark_strength = 0.0
        self.current_state.ribbon_progress = -1.0

        # Ranh giới thời gian: [start_ms, end_ms)
        if current_time_ms < start_ms or current_time_ms >= end_ms:
            self.current_state.animation_state = SubtitleAnimationState.HIDDEN
            self.current_state.opacity = 0.0
            return self.current_state

        elapsed = current_time_ms - start_ms
        remaining = end_ms - current_time_ms
        duration = max(1, end_ms - start_ms)

        fade_in = self.config.fade_in_ms if self.config.appear_mode != SubtitleAppearMode.INSTANT else 0
        fade_out = self.config.fade_out_ms if self.config.disappear_mode != SubtitleDisappearMode.INSTANT else 0

        # State: ENTERING
        if elapsed < fade_in and fade_in > 0:
            self.current_state.animation_state = SubtitleAnimationState.ENTERING
            progress = max(0.0, min(1.0, elapsed / fade_in))
            ease_out = 1.0 - (1.0 - progress) ** 3
            mode = self.config.appear_mode
            if mode == SubtitleAppearMode.WIPE_RIGHT:
                self.current_state.opacity = 1.0
                self.current_state.clip_x_range = (0.0, max(0.02, ease_out))
            elif mode == SubtitleAppearMode.CURTAIN_OPEN:
                self.current_state.opacity = 1.0
                half = 0.5 * max(0.02, ease_out)
                self.current_state.clip_x_range = (0.5 - half, 0.5 + half)
            elif mode == SubtitleAppearMode.SHUTTER_IN:
                self.current_state.opacity = 1.0
                half = 0.5 * max(0.04, ease_out)
                self.current_state.clip_y_range = (0.5 - half, 0.5 + half)
            elif mode == SubtitleAppearMode.GLITCH_SNAP:
                self.current_state.opacity = 1.0 if progress >= 0.2 else 0.65
                step = int(progress * 4)
                self.current_state.x_offset = (
                    6.0 if step == 0 else (-3.5 if step == 1 else (1.5 if step == 2 else 0.0))
                )
            elif mode == SubtitleAppearMode.SLIDE_LEFT:
                self.current_state.opacity = min(1.0, progress * 1.3)
                self.current_state.x_offset = 24.0 * (1.0 - ease_out)
            elif mode == SubtitleAppearMode.DROP_IN:
                self.current_state.opacity = min(1.0, progress * 1.3)
                self.current_state.y_offset = -10.0 * (1.0 - ease_out)
            else:
                self.current_state.opacity = 1.0

        # State: EXITING
        elif remaining < fade_out and fade_out > 0:
            self.current_state.animation_state = SubtitleAnimationState.EXITING
            progress = max(0.0, min(1.0, remaining / fade_out))
            t_out = 1.0 - progress
            mode = self.config.disappear_mode
            if mode == SubtitleDisappearMode.WIPE_OUT:
                self.current_state.opacity = 1.0
                self.current_state.clip_x_range = (min(0.98, t_out), 1.0)
            elif mode == SubtitleDisappearMode.CURTAIN_CLOSE:
                self.current_state.opacity = 1.0
                half = 0.5 * max(0.02, progress)
                self.current_state.clip_x_range = (0.5 - half, 0.5 + half)
            elif mode == SubtitleDisappearMode.SHUTTER_OUT:
                self.current_state.opacity = 1.0
                half = 0.5 * max(0.04, progress)
                self.current_state.clip_y_range = (0.5 - half, 0.5 + half)
            elif mode == SubtitleDisappearMode.GLITCH_CUT:
                self.current_state.opacity = 1.0 if progress > 0.25 else 0.4
                step = int(t_out * 4)
                self.current_state.x_offset = -4.0 if step == 1 else (5.0 if step == 2 else 0.0)
            elif mode == SubtitleDisappearMode.RISE_OUT:
                self.current_state.opacity = progress
                self.current_state.y_offset = -8.0 * t_out
            elif mode == SubtitleDisappearMode.SLIDE_RIGHT:
                self.current_state.opacity = progress
                self.current_state.x_offset = 24.0 * t_out
            else:
                self.current_state.opacity = progress

        # State: VISIBLE
        else:
            self.current_state.animation_state = SubtitleAnimationState.VISIBLE
            self.current_state.opacity = 1.0

        # Content / Text Effects
        content_duration = max(1, duration - fade_in - fade_out)
        content_elapsed = max(0, elapsed - fade_in)
        content_progress = min(1.0, content_elapsed / content_duration)

        effect = self.config.text_effect
        if effect == SubtitleTextEffect.TYPEWRITER:
            vis = int(text_len * content_progress)
            self.current_state.visible_chars = vis
            self.current_state.show_cursor = (vis < text_len) and ((current_time_ms // 260) % 2 == 0)
        elif effect == SubtitleTextEffect.SHIMMER:
            self.current_state.shimmer_pos = content_progress
        elif effect == SubtitleTextEffect.SMOOTH_WORD_FADE:
            self.current_state.word_fade_progress = min(1.0, content_progress / 0.65)
        elif effect == SubtitleTextEffect.LEAD_SPARK:
            self.current_state.lead_spark_strength = max(0.25, 1.0 - 0.75 * min(1.0, content_progress / 0.55))
        elif effect == SubtitleTextEffect.RIBBON_SWEEP:
            self.current_state.ribbon_progress = content_progress

        return self.current_state
