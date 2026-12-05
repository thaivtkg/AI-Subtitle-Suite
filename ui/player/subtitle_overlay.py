import re
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy

from ui.widgets.animation_types import SubtitleAnimationState, SubtitleRenderInput
from ui.widgets.subtitle_animation_controller import SubtitleAnimationController
from core.subtitle_placement import SubtitlePlacementState


@dataclass
class VisualLine:
    text: str
    start_char_idx: int
    end_char_idx: int


@dataclass
class SubtitleLayout:
    visual_lines: list[VisualLine]
    line_origins: list[QPointF]
    base_bounds: QRectF
    rendered_bounds: QRectF
    base_anchor: QPointF


class SubtitleOverlay(QLabel):
    def __init__(self, parent=None, controller: SubtitleAnimationController = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.anim_controller = controller
        self.render_input: SubtitleRenderInput | None = None
        self.current_time_ms = 0
        self._is_playing = False
        self._anchor_time_ms = 0
        self._anchor_mono = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self.font_family = "Arial"
        self.font_size = 20
        self.text_color = QColor("white")
        self.outline_color = QColor("black")
        self.outline_width = 2
        self.position_mode = "Bottom"
        self.placement_state = SubtitlePlacementState()
        self.custom_presets: dict = {}
        self.highlight_color = QColor("#00E5FF")

        self.update_style()

    def update_style(self, family=None, size=None, color=None, out_color=None, out_width=None, position=None):
        if family: self.font_family = family
        if size is not None: self.font_size = int(size)
        if color: self.text_color = QColor(color)
        if out_color: self.outline_color = QColor(out_color)
        if out_width is not None: self.outline_width = int(out_width)
        if position:
            self.position_mode = position
            mode = {"Top": "top", "Middle": "center", "Center": "center", "Bottom": "bottom", "Custom": "custom"}.get(position, "bottom")
            self.placement_state = SubtitlePlacementState(
                mode=mode,
                x=self.placement_state.x,
                y=self.placement_state.y,
            )

        self.custom_font = QFont(self.font_family)
        self.custom_font.setPixelSize(self.font_size)
        self.custom_font.setBold(True)
        self.update()

    def set_placement_state(self, mode, x=None, y=None):
        self.placement_state = SubtitlePlacementState(
            mode=mode,
            x=self.placement_state.x if x is None else x,
            y=self.placement_state.y if y is None else y,
        )
        self.position_mode = {
            "top": "Top",
            "center": "Middle",
            "bottom": "Bottom",
            "custom": "Custom",
        }[self.placement_state.mode]
        self.update()

    def update_subtitle(self, render_input: SubtitleRenderInput, current_time_ms: int, is_playing: bool = False):
        self.render_input = render_input
        self.current_time_ms = int(current_time_ms)
        self._anchor_time_ms = int(current_time_ms)
        self._anchor_mono = time.monotonic()
        self._is_playing = bool(is_playing)
        should_animate = (
            self._is_playing
            and self.anim_controller is not None
            and self.anim_controller.config.enabled
            and not self.anim_controller.config.reduced_motion
        )
        if should_animate:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        elif self._anim_timer.isActive():
            self._anim_timer.stop()
        self.update()

    def _on_anim_tick(self):
        if not self._is_playing or self.render_input is None or not self.isVisible():
            self._anim_timer.stop()
            return
        elapsed_wall = min(120, max(0, int((time.monotonic() - self._anchor_mono) * 1000)))
        end_bound = max(self.render_input.start_ms, self.render_input.end_ms - 1)
        self.current_time_ms = min(end_bound, self._anchor_time_ms + elapsed_wall)
        self.update()

    def hideEvent(self, event):
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        super().hideEvent(event)

    def clear_subtitle(self):
        self._is_playing = False
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        self.render_input = None
        if self.anim_controller:
            self.anim_controller.current_state.reset()
        self.update()

    def set_custom_presets(self, custom_presets: dict | None):
        self.custom_presets = dict(custom_presets or {})
        self.update()

    def get_active_resolved_style(self, custom_presets: dict | None = None) -> dict:
        preset = getattr(self.render_input, "style_preset", None) if self.render_input else None
        global_s = {
            "font_name": self.font_family,
            "font_size": self.font_size,
            "font_color": self.text_color.name(),
            "outline_color": self.outline_color.name(),
            "outline_width": self.outline_width,
        }
        from core.subtitle.style_preset_resolver import StylePresetResolver

        presets = custom_presets if custom_presets is not None else getattr(self, "custom_presets", None)
        return StylePresetResolver.resolve_style(preset, global_s, custom_presets=presets)

    def get_active_font(self) -> tuple[QFont, QColor, float, QColor]:
        resolved = self.get_active_resolved_style()
        font = QFont(resolved.get("font_name", self.font_family))
        font.setPixelSize(int(resolved.get("font_size", self.font_size)))
        font.setBold(bool(resolved.get("bold", False)))
        font.setItalic(bool(resolved.get("italic", False)))
        text_color = QColor(resolved.get("font_color", self.text_color.name()))
        outline_width = float(resolved.get("outline_width", self.outline_width))
        outline_color = QColor(resolved.get("outline_color", self.outline_color.name()))
        return font, text_color, outline_width, outline_color

    def _wrap_text_with_mapping(self, text: str, fm: QFontMetricsF, max_width: float) -> list[VisualLine]:
        """Chia dòng thông minh và bảo toàn 100% chỉ số ký tự gốc (Bao gồm Multi-spaces/Tabs)"""
        visual_lines: list[VisualLine] = []
        raw_lines = text.split('\n')
        global_char_offset = 0

        for r_idx, raw_line in enumerate(raw_lines):
            # Tách chuỗi theo cụm khoảng trắng, GIỮ LẠI các khoảng trắng trong mảng kết quả
            tokens = re.split(r'(\s+)', raw_line)
            cur_line = ""
            cur_line_start = global_char_offset
            
            for token in tokens:
                if not token:
                    continue
                    
                test_line = cur_line + token
                if fm.horizontalAdvance(test_line) <= max_width:
                    cur_line = test_line
                else:
                    # Nếu dòng đã có chữ, ngắt dòng
                    if cur_line.strip():
                        visual_lines.append(VisualLine(cur_line, cur_line_start, cur_line_start + len(cur_line)))
                        cur_line_start += len(cur_line)
                        cur_line = token
                    else:
                        # Fallback cho CJK hoặc 1 từ đơn dài hơn cả khung hình
                        temp = cur_line
                        for ch in token:
                            if fm.horizontalAdvance(temp + ch) > max_width and temp:
                                visual_lines.append(VisualLine(temp, cur_line_start, cur_line_start + len(temp)))
                                cur_line_start += len(temp)
                                temp = ""
                            temp += ch
                        cur_line = temp

            if cur_line:
                visual_lines.append(VisualLine(cur_line, cur_line_start, cur_line_start + len(cur_line)))

            # Cộng thêm 1 cho ký tự '\n' bị mất khi split ban đầu (trừ dòng cuối)
            global_char_offset += len(raw_line) + (1 if r_idx < len(raw_lines) - 1 else 0)

        return visual_lines

    def _snap_to_word_boundary(self, line: str, target_idx: int) -> int:
        if target_idx <= 0: return 0
        if target_idx >= len(line) or ' ' not in line: return target_idx
        idx = target_idx
        while idx < len(line) and line[idx] != ' ':
            idx += 1
        return idx

    def calculate_layout(self) -> SubtitleLayout | None:
        if not self.render_input or not self.render_input.text.strip():
            return None

        visual_state = (
            self.anim_controller.calculate_state(self.current_time_ms, self.render_input)
            if self.anim_controller
            else None
        )
        if visual_state and (visual_state.animation_state == SubtitleAnimationState.HIDDEN or visual_state.opacity <= 0):
            return None

        active_font, _, active_outline_width, _ = self.get_active_font()
        fm = QFontMetricsF(active_font)
        lines = self._wrap_text_with_mapping(self.render_input.text, fm, self.width() * 0.90)
        if not lines:
            return None

        outline = float(active_outline_width)
        line_height = fm.height()
        total_height = line_height * len(lines)
        max_line_width = max(fm.horizontalAdvance(line.text) for line in lines)
        half_width = (max_line_width + outline * 2) / 2
        half_height = (total_height + outline * 2) / 2

        mode = self.placement_state.mode
        if mode == "top":
            anchor_y = 40 + half_height
        elif mode == "center":
            anchor_y = self.height() / 2
        elif mode == "custom":
            anchor_y = self.placement_state.y * self.height()
        else:
            anchor_y = self.height() - 40 - half_height
        anchor_x = self.width() / 2 if mode != "custom" else self.placement_state.x * self.width()

        anchor_x = max(half_width, min(self.width() - half_width, anchor_x))
        anchor_y = max(half_height, min(self.height() - half_height, anchor_y))
        base_anchor = QPointF(anchor_x, anchor_y)
        top_left_x = anchor_x - max_line_width / 2
        top_left_y = anchor_y - total_height / 2

        line_origins = []
        current_y = top_left_y + fm.ascent()
        for line in lines:
            line_origins.append(QPointF(anchor_x - fm.horizontalAdvance(line.text) / 2, current_y))
            current_y += line_height

        base_bounds = QRectF(
            anchor_x - half_width,
            anchor_y - half_height,
            half_width * 2,
            half_height * 2,
        )
        x_offset = getattr(visual_state, "x_offset", 0.0) if visual_state else 0.0
        y_offset = visual_state.y_offset if visual_state else 0.0
        rendered_bounds = base_bounds.translated(x_offset, y_offset)
        rendered_origins = [origin + QPointF(x_offset, y_offset) for origin in line_origins]
        return SubtitleLayout(lines, rendered_origins, base_bounds, rendered_bounds, base_anchor)

    def is_inside_video(self, bounds: QRectF) -> bool:
        return bounds.left() >= 0 and bounds.top() >= 0 and bounds.right() <= self.width() and bounds.bottom() <= self.height()

    def hit_test(self, point) -> bool:
        if not isinstance(point, QPointF):
            point = QPointF(*point)
        layout = self.calculate_layout()
        return bool(layout and layout.rendered_bounds.contains(point))

    def paintEvent(self, event):
        if not self.render_input or not self.render_input.text.strip():
            return

        layout = self.calculate_layout()
        if not layout:
            return

        active_font, active_text_color, active_outline_width, active_outline_color = self.get_active_font()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(active_font)

        fm = QFontMetricsF(active_font)
        visual_state = self.anim_controller.calculate_state(self.current_time_ms, self.render_input) if self.anim_controller else None
        if visual_state:
            painter.save()
            painter.setOpacity(visual_state.opacity)
            rb = layout.rendered_bounds
            clip_x = getattr(visual_state, "clip_x_range", (0.0, 1.0))
            clip_y = getattr(visual_state, "clip_y_range", (0.0, 1.0))
            has_x_clip = isinstance(clip_x, tuple) and len(clip_x) == 2 and (clip_x[0] > 0.0 or clip_x[1] < 1.0)
            has_y_clip = isinstance(clip_y, tuple) and len(clip_y) == 2 and (clip_y[0] > 0.0 or clip_y[1] < 1.0)
            if has_x_clip or has_y_clip:
                if has_x_clip:
                    c_left = max(0.0, min(1.0, float(clip_x[0])))
                    c_right = max(c_left, min(1.0, float(clip_x[1])))
                    pad_x = 8.0
                    rx = rb.left() + rb.width() * c_left - pad_x * (1.0 - c_left)
                    rw = max(1.0, rb.width() * (c_right - c_left) + pad_x * 2.0 * (c_right - c_left))
                else:
                    rx = 0.0
                    rw = float(self.width())
                if has_y_clip:
                    c_top = max(0.0, min(1.0, float(clip_y[0])))
                    c_bot = max(c_top, min(1.0, float(clip_y[1])))
                    pad_y = 6.0
                    ry = rb.top() + rb.height() * c_top - pad_y * (1.0 - c_top)
                    rh = max(1.0, rb.height() * (c_bot - c_top) + pad_y * 2.0 * (c_bot - c_top))
                else:
                    ry = 0.0
                    rh = float(self.height())
                painter.setClipRect(QRectF(rx, ry, rw, rh))
            self._draw_animated(painter, fm, layout, visual_state, active_text_color, active_outline_width, active_outline_color)
            painter.restore()
        else:
            painter.setOpacity(1.0)
            self._draw_static(painter, fm, layout, active_text_color, active_outline_width, active_outline_color)

    def _draw_static(self, painter, fm, layout: SubtitleLayout, text_color: QColor | None = None, outline_width: float | None = None, outline_color: QColor | None = None):
        color = text_color if text_color is not None else self.text_color
        for v_line, origin in zip(layout.visual_lines, layout.line_origins):
            self._draw_text_path(painter, origin.x(), origin.y(), v_line.text, color, outline_width, outline_color)

    def _draw_animated(self, painter, fm, layout: SubtitleLayout, state, text_color: QColor | None = None, outline_width: float | None = None, outline_color: QColor | None = None):
        color = text_color if text_color is not None else self.text_color
        is_typewriter = state.visible_chars != -1
        show_cursor = bool(getattr(state, "show_cursor", False))
        shimmer_pos = float(getattr(state, "shimmer_pos", -1.0))
        word_fade_progress = float(getattr(state, "word_fade_progress", -1.0))
        lead_spark_strength = float(getattr(state, "lead_spark_strength", 0.0) or 0.0)
        ribbon_progress = float(getattr(state, "ribbon_progress", -1.0))

        shimmer_grad = None
        if shimmer_pos >= 0.0:
            rb = layout.rendered_bounds
            bw = max(40.0, rb.width())
            shimmer_grad = QLinearGradient(rb.left() - bw * 0.25, 0.0, rb.right() + bw * 0.25, 0.0)
            c_stop = max(0.08, min(0.92, 0.1 + 0.8 * shimmer_pos))
            left_stop = max(0.0, c_stop - 0.10)
            right_stop = min(1.0, c_stop + 0.10)
            shimmer_grad.setColorAt(0.0, color)
            shimmer_grad.setColorAt(left_stop, color)
            shimmer_grad.setColorAt(c_stop, QColor("#E0F7FF"))
            shimmer_grad.setColorAt(right_stop, color)
            shimmer_grad.setColorAt(1.0, color)

        total_words = 0
        if word_fade_progress >= 0.0:
            for v_line in layout.visual_lines:
                total_words += sum(1 for tok in re.split(r"(\s+)", v_line.text) if tok and not tok.isspace())
            total_words = max(1, total_words)
        running_word_idx = 0

        base_opacity = painter.opacity()

        for v_line, origin in zip(layout.visual_lines, layout.line_origins):
            start_x = origin.x()
            current_y = origin.y()

            if is_typewriter:
                if state.visible_chars <= v_line.start_char_idx:
                    if show_cursor and state.visible_chars == v_line.start_char_idx:
                        self._draw_text_path(painter, start_x, current_y, "▍", self.highlight_color, outline_width, outline_color)
                elif state.visible_chars >= v_line.end_char_idx:
                    self._draw_text_path(painter, start_x, current_y, v_line.text, color, outline_width, outline_color)
                else:
                    cut_idx = state.visible_chars - v_line.start_char_idx
                    chunk = v_line.text[:cut_idx]
                    self._draw_text_path(painter, start_x, current_y, chunk, color, outline_width, outline_color)
                    if show_cursor:
                        cx = start_x + fm.horizontalAdvance(chunk)
                        self._draw_text_path(painter, cx, current_y, "▍", self.highlight_color, outline_width, outline_color)

            elif word_fade_progress >= 0.0:
                cursor_x = start_x
                for token in re.split(r"(\s+)", v_line.text):
                    if not token:
                        continue
                    adv = fm.horizontalAdvance(token)
                    if token.isspace():
                        cursor_x += adv
                        continue
                    w_alpha = max(0.0, min(1.0, word_fade_progress * (total_words + 1.2) - running_word_idx))
                    running_word_idx += 1
                    if w_alpha > 0.01:
                        y_shift = 2.0 * (1.0 - w_alpha)
                        painter.setOpacity(base_opacity * w_alpha)
                        self._draw_text_path(painter, cursor_x, current_y + y_shift, token, color, outline_width, outline_color)
                    cursor_x += adv
                painter.setOpacity(base_opacity)

            elif lead_spark_strength > 0.0 and v_line.start_char_idx == 0:
                m = re.match(r"^(\s*\S+)(.*)$", v_line.text)
                if m:
                    lead_part, rest_part = m.group(1), m.group(2)
                    spark_c = QColor(
                        int(color.red() + (125 - color.red()) * min(1.0, lead_spark_strength * 0.75)),
                        int(color.green() + (211 - color.green()) * min(1.0, lead_spark_strength * 0.75)),
                        int(color.blue() + (252 - color.blue()) * min(1.0, lead_spark_strength * 0.75)),
                    )
                    self._draw_text_path(
                        painter,
                        start_x,
                        current_y,
                        lead_part,
                        spark_c,
                        outline_width,
                        outline_color,
                        glow_strength=lead_spark_strength * 0.85,
                    )
                    if rest_part:
                        offset_x = fm.horizontalAdvance(lead_part)
                        self._draw_text_path(painter, start_x + offset_x, current_y, rest_part, color, outline_width, outline_color)
                else:
                    self._draw_text_path(painter, start_x, current_y, v_line.text, color, outline_width, outline_color)

            elif shimmer_grad is not None:
                self._draw_text_path(painter, start_x, current_y, v_line.text, color, outline_width, outline_color, fill_brush=shimmer_grad)

            else:
                self._draw_text_path(painter, start_x, current_y, v_line.text, color, outline_width, outline_color)

        if ribbon_progress >= 0.0:
            rb = layout.rendered_bounds
            bar_w = max(12.0, rb.width() * (0.18 + 0.82 * ribbon_progress))
            bar_x = rb.left() + (rb.width() - bar_w) / 2.0
            bar_y = min(float(self.height()) - 4.0, rb.bottom() + 3.0)
            bar_rect = QRectF(bar_x, bar_y, bar_w, 2.5)
            bar_grad = QLinearGradient(bar_rect.left(), bar_y, bar_rect.right(), bar_y)
            bar_grad.setColorAt(0.0, QColor(56, 189, 248, 220))
            bar_grad.setColorAt(1.0, QColor(167, 139, 250, 220))
            painter.setPen(Qt.NoPen)
            painter.setBrush(bar_grad)
            painter.drawRoundedRect(bar_rect, 1.25, 1.25)

    def _draw_text_path(self, painter, x: float, y: float, text: str, fill_color: QColor, outline_width: float | None = None, outline_color: QColor | None = None, glow_strength: float = 0.0, fill_brush=None):
        if not text: return
        path = QPainterPath()
        path.addText(x, y, painter.font(), text)
        ow = self.outline_width if outline_width is None else outline_width
        if glow_strength > 0.0:
            glow_color = QColor(fill_color)
            glow_color.setAlpha(int(95 * min(1.0, glow_strength)))
            glow_pen = QPen(glow_color, max(4.0, float(ow) + 5.5), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(glow_pen)
            painter.drawPath(path)
        if ow > 0:
            out_c = outline_color if outline_color is not None else QColor(self.get_active_resolved_style().get("outline_color", self.outline_color.name()))
            pen = QPen(out_c, ow, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.fillPath(path, fill_brush if fill_brush is not None else fill_color)
