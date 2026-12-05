from enum import Enum
from typing import Optional
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QBrush
from PySide6.QtCore import Qt, QRect, Signal, QTimer

from ui.theme import Theme

class EditMode(Enum):
    NONE = 0
    MOVE = 1
    RESIZE_LEFT = 2
    RESIZE_RIGHT = 3

class SubtitleTrack(QWidget):
    segment_clicked = Signal(str, bool)
    selection_cleared = Signal()
    gap_clicked = Signal(object)
    edit_committed = Signal(str, EditMode, int)
    live_edit_updated = Signal(list, object)
    
    action_split_requested = Signal(str)
    action_merge_requested = Signal(set)
    action_delete_requested = Signal(set)
    action_undo_requested = Signal()
    action_redo_requested = Signal()
    overlap_status_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(50)
        self.setFocusPolicy(Qt.StrongFocus)
        self.segments = []
        self.gaps = []
        self.selected_gap = None
        self.pixels_per_second = 100
        self.is_snapped = False
        self.snap_line_x = None
        self.duration_ms = 0
        
        self.selected_ids = set()
        self._anchor_segment_id = ""
        self._pending_collapse_id = ""
        self._marquee_start_x = None
        self._marquee_current_x = None
        self._marquee_active = False
        self._marquee_gap = None
        self._marquee_base_ids = set()
        self.hovered_id = ""
        self.drag_segment_id = ""
        self.edit_mode = EditMode.NONE
        self.drag_start_x = 0
        self.current_delta_ms = 0
        
        self.playhead_ms = 0
        self.snap_enabled = True
        self.snap_threshold_px = 15

        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WA_NoSystemBackground)

        # FR-02: Overlap Snap Magnet & Eco-Timer 1Hz (500ms cycle)
        self._overlap_timer = QTimer(self)
        self._overlap_timer.setInterval(500)
        self._overlap_timer.timeout.connect(self._toggle_overlap_blink)
        self._overlap_blink_on = True
        self._review_approved_ids: set[str] = set()
        self._playing_segment_id: Optional[str] = None

    def set_review_approved_ids(self, approved_ids) -> None:
        new_set = {str(sid) for sid in (approved_ids or ()) if str(sid)}
        if new_set != self._review_approved_ids:
            self._review_approved_ids = new_set
            self.update()

    def set_playing_segment_id(self, seg_id: Optional[str]) -> None:
        norm = str(seg_id) if seg_id else None
        if norm != self._playing_segment_id:
            self._playing_segment_id = norm
            self.update()

    # ==========================================
    # CÁC HÀM CUNG CẤP DỮ LIỆU ĐÃ ĐƯỢC KHÔI PHỤC
    # ==========================================

    # ==========================================
    # FR-02: OVERLAP ECO-TIMER & DETECTION
    # ==========================================
    def count_overlaps(self) -> int:
        if not self.segments or len(self.segments) < 2:
            return 0
        count = 0
        for i in range(len(self.segments) - 1):
            if self.segments[i].end_ms > self.segments[i + 1].start_ms:
                count += 1
        return count

    def check_overlap_timer(self):
        count = self.count_overlaps()
        if count > 0 and not self.isHidden():
            if not self._overlap_timer.isActive():
                self._overlap_timer.start()
        else:
            if self._overlap_timer.isActive():
                self._overlap_timer.stop()
                self._overlap_blink_on = True
                self.update()
        self.overlap_status_changed.emit(count)

    def _toggle_overlap_blink(self):
        self._overlap_blink_on = not self._overlap_blink_on
        self.update()

    def hideEvent(self, event):
        if hasattr(self, "_overlap_timer") and self._overlap_timer.isActive():
            self._overlap_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.check_overlap_timer()

    def set_data(self, segments: list, duration_ms: int):
        self.segments = segments
        self.duration_ms = duration_ms
        self.update_geometry_size()
        self.check_overlap_timer()
        self.update()

    def set_gaps(self, gaps):
        self.gaps = gaps
        self.selected_gap = None
        self.update()

    def _gap_at(self, x, marker=False):
        for gap in self.gaps:
            left, right = self._ms_to_x(gap.start_ms), self._ms_to_x(gap.end_ms)
            if left <= x < max(left + 1, right):
                return gap
            if marker and left - 5 <= x <= right + 5:
                return gap
        return None

    def set_zoom(self, pixels_per_second: int):
        self.pixels_per_second = max(10, min(pixels_per_second, 1000))
        self.update_geometry_size()
        self.update()
        
    def set_selection(self, selected_ids: set):
        self.selected_ids = set(selected_ids)
        if len(self.selected_ids) == 1:
            self._anchor_segment_id = next(iter(self.selected_ids))
        elif not self.selected_ids:
            self._anchor_segment_id = ""
        self.update()

    def update_geometry_size(self):
        self.setMinimumWidth(int((self.duration_ms / 1000.0) * self.pixels_per_second))

    def _ms_to_x(self, ms: int) -> int:
        return int((ms / 1000.0) * self.pixels_per_second)

    def update_playhead(self, ms: int):
        self.playhead_ms = ms

    # ==========================================
    # LOGIC KÉO THẢ & VẼ GIAO DIỆN
    # ==========================================
    def get_hit_target(self, x: int):
        target_ms = (x / self.pixels_per_second) * 1000.0
        edge_tolerance_ms = (5.0 / self.pixels_per_second) * 1000.0

        for seg in self.segments:
            if seg.start_ms - edge_tolerance_ms <= target_ms <= seg.end_ms + edge_tolerance_ms:
                if abs(target_ms - seg.start_ms) <= edge_tolerance_ms:
                    return seg, EditMode.RESIZE_LEFT
                elif abs(target_ms - seg.end_ms) <= edge_tolerance_ms:
                    return seg, EditMode.RESIZE_RIGHT
                elif seg.start_ms <= target_ms <= seg.end_ms:
                    return seg, EditMode.MOVE
        return None, EditMode.NONE

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() == Qt.LeftButton:
            event.accept()
            # The narrow top marker keeps even a 1 ms gap clickable without
            # stealing the existing subtitle edge-drag interaction.
            point = event.position().toPoint()
            gap = self._gap_at(point.x(), marker=point.y() < 5)
            seg, mode = self.get_hit_target(point.x())
            if gap is not None and point.y() < 5:
                self.selected_ids.clear()
                self._anchor_segment_id = ""
                self.update()
                self.gap_clicked.emit(gap)
                return

            has_ctrl = bool(event.modifiers() & Qt.ControlModifier)
            has_shift = bool(event.modifiers() & Qt.ShiftModifier)
            is_multi = has_ctrl or has_shift

            if seg:
                self._marquee_start_x = None
                self._marquee_active = False
                self._pending_collapse_id = ""

                if has_shift:
                    anchor_id = self._anchor_segment_id or next(iter(self.selected_ids), "")
                    anchor_idx = next(
                        (i for i, s in enumerate(self.segments) if s.segment_id == anchor_id),
                        -1,
                    )
                    clicked_idx = next(
                        (i for i, s in enumerate(self.segments) if s.segment_id == seg.segment_id),
                        -1,
                    )
                    if anchor_idx >= 0 and clicked_idx >= 0:
                        lo, hi = min(anchor_idx, clicked_idx), max(anchor_idx, clicked_idx)
                        range_ids = {s.segment_id for s in self.segments[lo : hi + 1]}
                        if has_ctrl:
                            self.selected_ids = set(self.selected_ids) | range_ids
                        else:
                            self.selected_ids = range_ids
                    else:
                        if seg.segment_id in self.selected_ids:
                            self.selected_ids.remove(seg.segment_id)
                        else:
                            self.selected_ids.add(seg.segment_id)
                            self._anchor_segment_id = seg.segment_id
                    self.edit_mode = EditMode.NONE
                elif has_ctrl:
                    if seg.segment_id in self.selected_ids:
                        self.selected_ids.remove(seg.segment_id)
                    else:
                        self.selected_ids.add(seg.segment_id)
                        self._anchor_segment_id = seg.segment_id
                    self.edit_mode = EditMode.NONE
                else:
                    if seg.segment_id in self.selected_ids and len(self.selected_ids) > 1:
                        self._pending_collapse_id = seg.segment_id
                    else:
                        self.selected_ids = {seg.segment_id}
                        self._anchor_segment_id = seg.segment_id
                    self.edit_mode = mode
                    self.drag_segment_id = seg.segment_id
                    self.drag_start_x = point.x()
                    self.current_delta_ms = 0
                    if mode == EditMode.MOVE:
                        self.setCursor(Qt.ClosedHandCursor)

                self.update()
                self.segment_clicked.emit(seg.segment_id, is_multi)
            else:
                self._marquee_start_x = point.x()
                self._marquee_current_x = point.x()
                self._marquee_active = False
                self._marquee_gap = gap
                self._marquee_base_ids = set(self.selected_ids) if is_multi else set()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        x = event.pos().x()

        if self._marquee_start_x is not None:
            self._marquee_current_x = x
            if abs(x - self._marquee_start_x) >= 6:
                self._marquee_active = True
                ms_a = (min(self._marquee_start_x, x) / self.pixels_per_second) * 1000.0
                ms_b = (max(self._marquee_start_x, x) / self.pixels_per_second) * 1000.0
                hit_ids = {
                    s.segment_id
                    for s in self.segments
                    if s.end_ms >= ms_a and s.start_ms <= ms_b
                }
                self.selected_ids = set(self._marquee_base_ids) | hit_ids
                self.update()
            event.accept()
            return
        
        if self.edit_mode != EditMode.NONE:
            delta_x = x - self.drag_start_x
            raw_delta_ms = int((delta_x / self.pixels_per_second) * 1000.0)
            self.current_delta_ms = raw_delta_ms
            seg = next((s for s in self.segments if s.segment_id == self.drag_segment_id), None)
            
            self.is_snapped = False
            self.snap_line_x = None

            if seg:
                idx = self.segments.index(seg)
                prev_end = self.segments[idx-1].end_ms if idx > 0 else 0
                next_start = self.segments[idx+1].start_ms if idx < len(self.segments) - 1 else self.duration_ms
                
                # 1. Magnetic Snapping (O(1) logic with Snap Bypass)
                bypass_snap = (event.modifiers() & Qt.AltModifier) or (event.modifiers() & Qt.ShiftModifier)
                if self.snap_enabled and not bypass_snap:
                    SNAP_TOLERANCE_MS = 150
                    snap_threshold_ms = (self.snap_threshold_px / self.pixels_per_second) * 1000.0
                    
                    proposed_start = seg.start_ms + raw_delta_ms
                    proposed_end = seg.end_ms + raw_delta_ms
                    
                    if self.edit_mode in (EditMode.MOVE, EditMode.RESIZE_LEFT):
                        if abs(proposed_start - self.playhead_ms) <= snap_threshold_ms:
                            self.current_delta_ms = self.playhead_ms - seg.start_ms
                            self.is_snapped = True
                            self.snap_line_x = self._ms_to_x(self.playhead_ms)
                        elif abs(proposed_start - prev_end) <= SNAP_TOLERANCE_MS:
                            self.current_delta_ms = prev_end - seg.start_ms
                            self.is_snapped = True
                            self.snap_line_x = self._ms_to_x(prev_end)

                    if self.edit_mode in (EditMode.MOVE, EditMode.RESIZE_RIGHT):
                        if not self.is_snapped:
                            if abs(proposed_end - self.playhead_ms) <= snap_threshold_ms:
                                self.current_delta_ms = self.playhead_ms - seg.end_ms
                                self.is_snapped = True
                                self.snap_line_x = self._ms_to_x(self.playhead_ms)
                            elif abs(proposed_end - next_start) <= SNAP_TOLERANCE_MS:
                                self.current_delta_ms = next_start - seg.end_ms
                                self.is_snapped = True
                                self.snap_line_x = self._ms_to_x(next_start)

                # 2. Hard Clamp Constraints (Collision & Inversion Guard)
                min_duration = 100

                if self.edit_mode == EditMode.MOVE:
                    min_delta = prev_end - seg.start_ms
                    max_delta = next_start - seg.end_ms
                    self.current_delta_ms = max(min_delta, min(self.current_delta_ms, max_delta))
                elif self.edit_mode == EditMode.RESIZE_LEFT:
                    prev_start = self.segments[idx-1].start_ms if idx > 0 else 0
                    min_delta = (prev_start + min_duration) - seg.start_ms
                    max_delta = (seg.end_ms - min_duration) - seg.start_ms
                    self.current_delta_ms = max(min_delta, min(self.current_delta_ms, max_delta))
                elif self.edit_mode == EditMode.RESIZE_RIGHT:
                    next_end = self.segments[idx+1].end_ms if idx < len(self.segments) - 1 else self.duration_ms
                    min_delta = (seg.start_ms + min_duration) - seg.end_ms
                    max_delta = (next_end - min_duration) - seg.end_ms
                    self.current_delta_ms = max(min_delta, min(self.current_delta_ms, max_delta))

                c_start = seg.start_ms
                c_end = seg.end_ms
                changes = []
                
                if self.edit_mode == EditMode.MOVE:
                    c_start += self.current_delta_ms
                    c_end += self.current_delta_ms
                    changes.append((self.drag_segment_id, c_start, c_end))
                elif self.edit_mode == EditMode.RESIZE_LEFT:
                    c_start += self.current_delta_ms
                    if c_start > c_end - 100: c_start = c_end - 100
                    changes.append((self.drag_segment_id, c_start, c_end))
                    
                    if idx > 0:
                        prev_seg = self.segments[idx - 1]
                        if c_start < prev_seg.end_ms:
                            p_end = max(c_start, prev_seg.start_ms + 100)
                            changes.append((prev_seg.segment_id, prev_seg.start_ms, p_end))
                elif self.edit_mode == EditMode.RESIZE_RIGHT:
                    c_end += self.current_delta_ms
                    if c_end < c_start + 100: c_end = c_start + 100
                    changes.append((self.drag_segment_id, c_start, c_end))
                    
                    if idx < len(self.segments) - 1:
                        next_seg = self.segments[idx + 1]
                        if c_end > next_seg.start_ms:
                            n_start = min(c_end, next_seg.end_ms - 100)
                            changes.append((next_seg.segment_id, n_start, next_seg.end_ms))
                
                self.live_edit_updated.emit(changes, self.edit_mode)

            self.update() 
            return

        seg, mode = self.get_hit_target(x)
        if mode in (EditMode.RESIZE_LEFT, EditMode.RESIZE_RIGHT):
            self.setCursor(Qt.SizeHorCursor)
        elif mode == EditMode.MOVE:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

        new_hover_id = seg.segment_id if seg else ""
        if new_hover_id != self.hovered_id:
            self.hovered_id = new_hover_id
            self.update()

        super().mouseMoveEvent(event)
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._marquee_start_x is not None:
                was_marquee = self._marquee_active
                gap = self._marquee_gap
                self._marquee_start_x = None
                self._marquee_current_x = None
                self._marquee_active = False
                self._marquee_gap = None
                self._marquee_base_ids = set()
                if was_marquee:
                    if self.selected_ids:
                        first_id = next((s.segment_id for s in self.segments if s.segment_id in self.selected_ids), "")
                        if first_id:
                            self._anchor_segment_id = first_id
                        self.update()
                        self.segment_clicked.emit(first_id, len(self.selected_ids) > 1)
                    else:
                        self._anchor_segment_id = ""
                        self.update()
                        self.selection_cleared.emit()
                elif gap is not None:
                    self.selected_ids.clear()
                    self._anchor_segment_id = ""
                    self.update()
                    self.gap_clicked.emit(gap)
                else:
                    self.selected_ids.clear()
                    self._anchor_segment_id = ""
                    self.update()
                    self.selection_cleared.emit()
                event.accept()
                return

            if self.edit_mode != EditMode.NONE:
                if self.current_delta_ms != 0:
                    self.edit_committed.emit(self.drag_segment_id, self.edit_mode, self.current_delta_ms)
                elif self._pending_collapse_id:
                    self.selected_ids = {self._pending_collapse_id}
                    self._anchor_segment_id = self._pending_collapse_id
                    self.segment_clicked.emit(self._pending_collapse_id, False)

                self._pending_collapse_id = ""
                self.edit_mode = EditMode.NONE
                self.drag_segment_id = ""
                self.current_delta_ms = 0
                self.is_snapped = False
                self.snap_line_x = None
                self.update()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_T:
            target_id = self.hovered_id if self.hovered_id != "" else next(iter(self.selected_ids), "")
            if target_id != "":
                self.action_split_requested.emit(target_id)
        elif event.key() == Qt.Key_M:
            if len(self.selected_ids) >= 2:
                self.action_merge_requested.emit(self.selected_ids)
        elif event.key() == Qt.Key_Delete:
            if self.selected_ids:
                self.action_delete_requested.emit(self.selected_ids)
        elif event.key() == Qt.Key_Z and event.modifiers() == Qt.ControlModifier:
            self.action_undo_requested.emit()
        elif event.key() == Qt.Key_Z and event.modifiers() == (Qt.ControlModifier | Qt.ShiftModifier):
            self.action_redo_requested.emit()
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        
        rect = event.rect()
        painter.fillRect(rect, QColor(Theme.SURFACE))

        for gap in self.gaps:
            x1 = self._ms_to_x(gap.start_ms)
            x2 = self._ms_to_x(gap.end_ms)
            marker = QRect(x1, 0, max(8, x2 - x1), 4)
            painter.fillRect(marker, QColor(Theme.CYAN if gap == self.selected_gap else Theme.WARNING))

        if not self.segments: return

        start_ms = (rect.left() / self.pixels_per_second) * 1000.0
        end_ms = (rect.right() / self.pixels_per_second) * 1000.0

        font = QFont("Segoe UI", 9)
        painter.setFont(font)

        for seg_idx, seg in enumerate(self.segments):
            if seg.end_ms < start_ms: continue
            if seg.start_ms > end_ms: break

            render_start_ms = seg.start_ms
            render_end_ms = seg.end_ms

            is_dragging = False
            drag_seg = None
            drag_idx = -1
            
            if self.edit_mode != EditMode.NONE:
                for j, s in enumerate(self.segments):
                    if s.segment_id == self.drag_segment_id:
                        drag_seg = s
                        drag_idx = j
                        break
                        
            if drag_seg and seg.segment_id == self.drag_segment_id:
                is_dragging = True
                if self.edit_mode == EditMode.MOVE:
                    render_start_ms += self.current_delta_ms
                    render_end_ms += self.current_delta_ms
                elif self.edit_mode == EditMode.RESIZE_LEFT:
                    render_start_ms += self.current_delta_ms
                elif self.edit_mode == EditMode.RESIZE_RIGHT:
                    render_end_ms += self.current_delta_ms

                if render_start_ms >= render_end_ms - 100:
                    if self.edit_mode == EditMode.RESIZE_LEFT: render_start_ms = render_end_ms - 100
                    if self.edit_mode == EditMode.RESIZE_RIGHT: render_end_ms = render_start_ms + 100
            elif drag_seg:
                if self.edit_mode == EditMode.RESIZE_LEFT and seg == self.segments[drag_idx - 1] if drag_idx > 0 else False:
                    new_drag_start = drag_seg.start_ms + self.current_delta_ms
                    if render_end_ms > new_drag_start:
                        render_end_ms = new_drag_start
                        if render_end_ms < render_start_ms + 100:
                            render_end_ms = render_start_ms + 100
                elif self.edit_mode == EditMode.RESIZE_RIGHT and seg == self.segments[drag_idx + 1] if drag_idx < len(self.segments) - 1 else False:
                    new_drag_end = drag_seg.end_ms + self.current_delta_ms
                    if render_start_ms < new_drag_end:
                        render_start_ms = new_drag_end
                        if render_start_ms > render_end_ms - 100:
                            render_start_ms = render_end_ms - 100

            x1 = self._ms_to_x(render_start_ms)
            x2 = self._ms_to_x(render_end_ms)
            pad = 1 if (x2 - x1) > 4 else 0
            seg_rect = QRect(x1 + pad, 5, max(1, x2 - x1 - pad * 2), self.height() - 10)

            is_selected = seg.segment_id in self.selected_ids
            is_hovered = seg.segment_id == self.hovered_id
            is_approved = str(seg.segment_id) in self._review_approved_ids
            is_playing = bool(self._playing_segment_id and str(seg.segment_id) == self._playing_segment_id)

            raw_data = seg.get_raw_dict() if hasattr(seg, "get_raw_dict") else (seg if isinstance(seg, dict) else {})

            if is_playing:
                bg_color = QColor("#17364A")
                border_color = QColor("#38BDF8")
                pen_w = 2.0
            elif is_selected:
                bg_color = QColor("#182834")
                border_color = QColor(Theme.CYAN)
                pen_w = 1.5
            elif is_hovered:
                bg_color = QColor("#152f22") if is_approved else QColor(Theme.SURFACE_SOFT)
                border_color = QColor("#4ADE80") if is_approved else QColor(Theme.TEXT_SECONDARY)
                pen_w = 1
            elif is_approved:
                bg_color = QColor("#11261b")
                border_color = QColor("#22C55E")
                pen_w = 1
            else:
                bg_color = QColor(Theme.SURFACE_ELEVATED)
                border_color = QColor(Theme.BORDER_MUTED)
                pen_w = 1
            
            if is_dragging:
                bg_color.setAlpha(150)
                border_color = QColor(Theme.WARNING)

            painter.setBrush(QBrush(bg_color))
            painter.setPen(QPen(border_color, pen_w))
            painter.drawRoundedRect(seg_rect, 4, 4)

            if is_playing and seg_rect.width() >= 6:
                painter.fillRect(QRect(seg_rect.x() + 2, seg_rect.y() + 1, max(1, seg_rect.width() - 4), 2), QColor("#38BDF8"))
            elif is_approved and seg_rect.width() >= 6:
                painter.fillRect(QRect(seg_rect.x() + 2, seg_rect.y() + 1, max(1, seg_rect.width() - 4), 2), QColor("#4ADE80"))

            # STT Badge (#1, #2, ...) & text
            cur_x = seg_rect.x() + 5
            stt_str = str(raw_data.get("stt") or raw_data.get("index") or (seg_idx + 1))
            if is_playing:
                badge_text = f"▶ ✓ #{stt_str}" if is_approved else f"▶ #{stt_str}"
            else:
                badge_text = f"✓ #{stt_str}" if is_approved else f"#{stt_str}"

            if seg_rect.width() >= 36:
                badge_font = Theme.mono_font(8, bold=True)
                painter.setFont(badge_font)
                fm_b = painter.fontMetrics()
                badge_w = fm_b.horizontalAdvance(badge_text) + 8
                badge_h = min(18, seg_rect.height() - 8)
                badge_y = seg_rect.y() + (seg_rect.height() - badge_h) // 2

                if seg_rect.width() >= badge_w + 16:
                    badge_rect = QRect(cur_x, badge_y, badge_w, badge_h)
                    if is_playing:
                        badge_bg = QColor(14, 116, 144, 220)
                        badge_border = QColor(56, 189, 248, 220)
                        badge_fg = QColor("#E0F2FE")
                    elif is_approved and not is_selected:
                        badge_bg = QColor(17, 38, 27, 210)
                        badge_border = QColor(74, 222, 128, 130)
                        badge_fg = QColor("#4ADE80")
                    elif is_selected:
                        badge_bg = QColor(12, 13, 16, 170)
                        badge_border = QColor(74, 222, 128, 160) if is_approved else QColor(56, 189, 248, 120)
                        badge_fg = QColor("#4ADE80") if is_approved else QColor(Theme.CYAN)
                    else:
                        badge_bg = QColor(255, 255, 255, 16)
                        badge_border = QColor(255, 255, 255, 28)
                        badge_fg = QColor(Theme.TEXT_SECONDARY)

                    painter.setBrush(QBrush(badge_bg))
                    painter.setPen(QPen(badge_border, 1))
                    painter.drawRoundedRect(badge_rect, 3, 3)

                    painter.setPen(badge_fg)
                    painter.drawText(badge_rect, Qt.AlignCenter, badge_text)
                    cur_x += badge_w + 5

            painter.setFont(font)
            painter.setPen(QColor(Theme.TEXT_PRIMARY))
            avail_text_w = seg_rect.right() - cur_x - 5
            if avail_text_w > 8:
                text_rect = QRect(cur_x, seg_rect.y(), avail_text_w, seg_rect.height())
                painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, painter.fontMetrics().elidedText(seg.text, Qt.ElideRight, text_rect.width()))

            # Draw OVERLAP warning if overlapping with NEXT segment
            idx = seg_idx
            if idx < len(self.segments) - 1:
                next_seg = self.segments[idx + 1]
                if render_end_ms > next_seg.start_ms:
                    nx = self._ms_to_x(next_seg.start_ms)
                    overlap_width = max(2, x2 - nx)
                    overlap_rect = QRect(nx, 5, overlap_width, self.height() - 10)
                    # FR-02: Eco-Timer 1Hz dynamic blinking (500ms on / 500ms off)
                    alpha = 180 if getattr(self, "_overlap_blink_on", True) else 60
                    painter.setBrush(QBrush(QColor(239, 68, 68, alpha), Qt.DiagCrossPattern))
                    painter.setPen(QPen(QColor(239, 68, 68, 220), 1) if getattr(self, "_overlap_blink_on", True) else Qt.NoPen)
                    painter.drawRect(overlap_rect)
                    
                    # Draw small overlap text if wide enough
                    if overlap_width > 40:
                        painter.setPen(QColor(255, 50, 50))
                        painter.drawText(overlap_rect, Qt.AlignCenter, f"{render_end_ms - next_seg.start_ms:.0f}ms")

            # Real-time Tooltip for Dragging
            if is_dragging:
                dur = int(render_end_ms - render_start_ms)
                tt_text = f"{render_start_ms/1000:.3f}s - {render_end_ms/1000:.3f}s ({dur}ms)"
                painter.setFont(Theme.mono_font(8))
                tt_fm = painter.fontMetrics()
                tt_width = tt_fm.horizontalAdvance(tt_text) + 10
                tt_x = max(0, min(x1, self.width() - tt_width))
                tt_rect = QRect(tt_x, max(0, seg_rect.top() - 20), tt_width, 18)
                
                painter.setBrush(QColor(Theme.SURFACE_ELEVATED))
                painter.setPen(QPen(QColor(Theme.WARNING), 1))
                painter.drawRoundedRect(tt_rect, 3, 3)
                painter.setPen(QColor(Theme.TEXT_PRIMARY))
                painter.drawText(tt_rect, Qt.AlignCenter, tt_text)



        if getattr(self, "is_snapped", False) and getattr(self, "snap_line_x", None) is not None:
            painter.setPen(QPen(QColor(Theme.CYAN), 1))
            painter.drawLine(self.snap_line_x, 0, self.snap_line_x, self.height())

        if getattr(self, "_marquee_active", False) and self._marquee_start_x is not None and self._marquee_current_x is not None:
            mx1 = min(self._marquee_start_x, self._marquee_current_x)
            mx2 = max(self._marquee_start_x, self._marquee_current_x)
            marquee_rect = QRect(mx1, 2, max(1, mx2 - mx1), max(1, self.height() - 4))
            painter.setBrush(QBrush(QColor(56, 189, 248, 42)))
            painter.setPen(QPen(QColor(Theme.CYAN), 1, Qt.DashLine))
            painter.drawRect(marquee_rect)
