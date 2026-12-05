"""Mini Timeline widget for Subtitle Final Review V1.1 (Preview Time).

- Renders VirtualPreviewPlaylist blocks in Preview Time [0, total_preview_ms].
- Reuses cached waveform_data / chunk_ms / vad_data from Workspace's TimelineWidget
  without ever invoking FFmpeg.
- Draws clear jump/discontinuity markers between non-contiguous source blocks.
- Supports click/drag scrubbing (Preview Time) and Shift+drag range selection
  strictly within a single contiguous block (rejects crossing discontinuities).
"""

from __future__ import annotations

from typing import Optional, Sequence

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from core.review.preview_playlist import VirtualPreviewPlaylist
from core.review.preview_range_planner import parse_time_to_ms, segment_stable_id
from core.review.review_state import MissingSpeechIssue, ReviewStatus
from ui.theme import Theme


def _format_ms_short(ms: int) -> str:
    ms = max(0, int(ms))
    s, rem = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}.{rem // 100}"


class ReviewMiniTimeline(QWidget):
    """Compact Preview-Time mini timeline with cached waveform slices & discontinuity markers."""

    preview_seek_requested = Signal(int, bool)  # (preview_ms, is_final_release)
    source_range_selected = Signal(int, int)  # (source_start_ms, source_end_ms)
    discontinuity_selection_rejected = Signal()
    marker_clicked = Signal(str)  # marker_id (Mode C)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("review_mini_timeline")
        self.setMinimumHeight(94)
        self.setMaximumHeight(112)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        self._playlist: Optional[VirtualPreviewPlaylist] = None
        self._segments: list[dict] = []
        self._status_map: dict[str, str] = {}
        self._reviewed_ranges: list[tuple[int, int]] = []
        self._missing_issues: list[MissingSpeechIssue] = []
        self._gap_markers: list = []
        self._active_marker_id: Optional[str] = None
        self._live_mark_range: Optional[tuple[int, int]] = None
        self._gap_heard_ranges: list[tuple[int, int]] = []
        self._playing_segment_id: Optional[str] = None

        # Cached waveform source (read-only reference, never invokes FFmpeg)
        self._waveform_data: Optional[np.ndarray] = None
        self._chunk_ms: int = 10
        self._vad_data: Optional[np.ndarray] = None

        self._playhead_preview_ms: int = 0
        self._dragging_seek: bool = False
        self._dragging_range: bool = False
        self._drag_start_preview_ms: int = 0
        self._drag_end_preview_ms: int = 0
        self._selected_preview_range: Optional[tuple[int, int]] = None

    def set_waveform_cache(
        self,
        waveform_data: Optional[np.ndarray],
        chunk_ms: int = 10,
        vad_data: Optional[np.ndarray] = None,
    ) -> None:
        self._waveform_data = waveform_data
        self._chunk_ms = max(1, int(chunk_ms or 10))
        self._vad_data = vad_data
        self.update()

    def set_playlist_data(
        self,
        playlist: Optional[VirtualPreviewPlaylist],
        *,
        segments: Sequence[dict] = (),
        status_map: Optional[dict[str, str]] = None,
        reviewed_ranges: Sequence[tuple[int, int]] = (),
        missing_issues: Sequence[MissingSpeechIssue] = (),
    ) -> None:
        self._playlist = playlist
        self._segments = list(segments or ())
        self._status_map = dict(status_map or {})
        self._reviewed_ranges = list(reviewed_ranges or ())
        self._missing_issues = list(missing_issues or ())
        self._selected_preview_range = None
        self.update()

    def set_playhead_preview_ms(self, preview_ms: int) -> None:
        val = max(0, int(preview_ms))
        if val != self._playhead_preview_ms:
            self._playhead_preview_ms = val
            self.update()

    def set_playing_segment_id(self, seg_id: Optional[str]) -> None:
        norm = str(seg_id) if seg_id else None
        if norm != self._playing_segment_id:
            self._playing_segment_id = norm
            self.update()

    def clear_selection_range(self) -> None:
        self._selected_preview_range = None
        self.update()

    def set_gap_audit_overlays(
        self,
        gap_markers: Sequence = (),
        *,
        active_marker_id: Optional[str] = None,
        live_mark_range: Optional[tuple[int, int]] = None,
        heard_ranges: Sequence[tuple[int, int]] = (),
    ) -> None:
        """Render Mode C gap markers (golden brackets), live marking span, and heard ribbon."""
        self._gap_markers = list(gap_markers or ())
        self._active_marker_id = str(active_marker_id) if active_marker_id else None
        self._live_mark_range = (
            (int(live_mark_range[0]), int(live_mark_range[1]))
            if live_mark_range is not None and len(live_mark_range) == 2
            else None
        )
        self._gap_heard_ranges = list(heard_ranges or ())
        self.update()

    def reset_empty(self) -> None:
        """Reset all visual timeline state for V1.2 empty state without invoking FFmpeg."""
        self._playlist = None
        self._segments = []
        self._status_map = {}
        self._reviewed_ranges = []
        self._missing_issues = []
        self._gap_markers = []
        self._active_marker_id = None
        self._live_mark_range = None
        self._gap_heard_ranges = []
        self._playing_segment_id = None
        self._waveform_data = None
        self._vad_data = None
        self._playhead_preview_ms = 0
        self._dragging_seek = False
        self._dragging_range = False
        self._drag_start_preview_ms = 0
        self._drag_end_preview_ms = 0
        self._selected_preview_range = None
        self.update()

    def _x_to_preview_ms(self, x: float) -> int:
        if self._playlist is None or self._playlist.total_preview_ms <= 0:
            return 0
        w = max(1.0, float(self.width()))
        ratio = max(0.0, min(1.0, float(x) / w))
        return int(round(ratio * self._playlist.total_preview_ms))

    def _preview_ms_to_x(self, preview_ms: int) -> float:
        if self._playlist is None or self._playlist.total_preview_ms <= 0:
            return 0.0
        return (max(0, int(preview_ms)) / float(self._playlist.total_preview_ms)) * float(self.width())

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton or self._playlist is None or self._playlist.is_empty:
            super().mousePressEvent(event)
            return
        p_ms = self._x_to_preview_ms(event.position().x())
        if event.modifiers() & Qt.ShiftModifier:
            self._dragging_range = True
            self._drag_start_preview_ms = p_ms
            self._drag_end_preview_ms = p_ms
            self._selected_preview_range = (p_ms, p_ms)
            self.update()
        else:
            mapped_click = self._playlist.preview_to_source(p_ms)
            if mapped_click is not None and self._gap_markers:
                src_click = mapped_click[0]
                for gm in self._gap_markers:
                    if gm.start_ms <= src_click <= gm.end_ms:
                        self.marker_clicked.emit(str(gm.marker_id))
                        break
            self._dragging_seek = True
            self._playhead_preview_ms = p_ms
            self.preview_seek_requested.emit(p_ms, False)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._playlist is None or self._playlist.is_empty:
            return
        p_ms = self._x_to_preview_ms(event.position().x())
        if self._dragging_range:
            self._drag_end_preview_ms = p_ms
            lo, hi = sorted((self._drag_start_preview_ms, self._drag_end_preview_ms))
            self._selected_preview_range = (lo, hi)
            self.update()
        elif self._dragging_seek:
            self._playhead_preview_ms = p_ms
            self.preview_seek_requested.emit(p_ms, False)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._dragging_range and self._playlist is not None:
            self._dragging_range = False
            lo, hi = sorted((self._drag_start_preview_ms, self._drag_end_preview_ms))
            if hi - lo >= 100:
                if self._playlist.has_discontinuity_between_preview(lo, hi):
                    self._selected_preview_range = None
                    self.discontinuity_selection_rejected.emit()
                else:
                    m_start = self._playlist.preview_to_source(lo)
                    # Handle hi landing cleanly on the exact end boundary of a block (avoid next-block ownership false rejection)
                    end_src = None
                    if m_start is not None:
                        if hi == m_start[1].preview_end_ms:
                            end_src = m_start[1].source_end_ms
                        else:
                            m_end_prev = self._playlist.preview_to_source(max(lo, hi - 1))
                            if m_end_prev is not None:
                                end_src = m_end_prev[0] + 1
                    if (
                        m_start is not None
                        and end_src is not None
                        and end_src > m_start[0]
                        and self._playlist.validate_source_range_single_block(m_start[0], end_src)
                    ):
                        self.source_range_selected.emit(m_start[0], end_src)
                    else:
                        self._selected_preview_range = None
                        self.discontinuity_selection_rejected.emit()
            self.update()
        elif self._dragging_seek:
            self._dragging_seek = False
            p_ms = self._x_to_preview_ms(event.position().x())
            self._playhead_preview_ms = p_ms
            self.preview_seek_requested.emit(p_ms, True)
            self.update()

    @staticmethod
    def _status_color(status: str) -> QColor:
        if status == ReviewStatus.APPROVED:
            return QColor("#22C55E")
        if status in (ReviewStatus.NEEDS_FIX, ReviewStatus.MISSING_SPEECH):
            return QColor("#EF4444")
        if status == ReviewStatus.RECHECK:
            return QColor("#F59E0B")
        if status == ReviewStatus.PREVIEWED:
            return QColor("#38BDF8")
        return QColor("#64748B")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)

        w = self.width()
        h = self.height()
        painter.fillRect(0, 0, w, h, QColor(Theme.SURFACE))
        painter.setPen(QPen(QColor(Theme.BORDER), 1))
        painter.drawRect(0, 0, w - 1, h - 1)

        if self._playlist is None or self._playlist.is_empty:
            painter.setPen(QColor(Theme.TEXT_MUTED))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(
                QRectF(0, 0, w, h),
                Qt.AlignCenter,
                "Chưa có playlist rà soát — Chọn câu ở Studio hoặc bật Chế độ B (Nghiệm thu timeline)",
            )
            return

        total_ms = self._playlist.total_preview_ms
        top_bar_h = 18
        wave_top = top_bar_h + 2
        wave_h = max(24, h - wave_top - 22)
        sub_top = wave_top + wave_h + 2
        sub_h = max(14, h - sub_top - 3)

        # 1. Draw block backgrounds & cached waveform slices
        wf = self._waveform_data
        chunk_ms = self._chunk_ms
        has_wf = wf is not None and len(wf) > 0

        for idx, blk in enumerate(self._playlist.blocks):
            x1 = self._preview_ms_to_x(blk.preview_start_ms)
            x2 = self._preview_ms_to_x(blk.preview_end_ms)
            bw = max(1.0, x2 - x1)
            bg = QColor("#181C24") if idx % 2 == 0 else QColor("#1F2430")
            painter.fillRect(QRectF(x1, 1, bw, h - 2), bg)

            # Block header source range label
            if bw >= 55:
                painter.setPen(QColor(Theme.TEXT_MUTED))
                painter.setFont(Theme.mono_font(7))
                lbl = f"B{idx + 1} {_format_ms_short(blk.source_start_ms)}–{_format_ms_short(blk.source_end_ms)}"
                painter.drawText(QRectF(x1 + 4, 2, bw - 6, top_bar_h - 2), Qt.AlignVCenter | Qt.AlignLeft, lbl)

            # Draw cached waveform slice for this block (viewport-culled pixel loop, NO FFmpeg!)
            if has_wf:
                px_start = max(0, int(x1))
                px_end = min(w, int(x2))
                mid_y = wave_top + wave_h / 2.0
                half_h = (wave_h / 2.0) - 2.0
                painter.setPen(QPen(QColor("#38BDF8"), 1))
                wf_len = len(wf)
                step = 2 if (px_end - px_start) > 600 else 1
                for px in range(px_start, px_end, step):
                    rel = (px - x1) / bw
                    src_ms = blk.source_start_ms + rel * blk.duration_ms
                    c_idx = int(src_ms // chunk_ms)
                    if 0 <= c_idx < wf_len:
                        sample = wf[c_idx]
                        if np.ndim(sample) == 1 and len(sample) >= 2:
                            amp = max(abs(float(sample[0])), abs(float(sample[1])))
                        else:
                            amp = abs(float(sample))
                        amp = min(1.0, amp)
                        dy = max(1.0, amp * half_h)
                        painter.drawLine(px, int(mid_y - dy), px, int(mid_y + dy))

        if not has_wf:
            painter.setPen(QColor(Theme.TEXT_MUTED))
            painter.setFont(QFont("Segoe UI", 8))
            painter.drawText(
                QRectF(0, wave_top, w, wave_h),
                Qt.AlignCenter,
                "Đang dùng playlist ảo (chưa có cache sóng âm — không chạy FFmpeg nền)",
            )

        # 2. Reviewed ranges green ribbon along top edge + Mode C gap heard ribbon
        painter.setPen(Qt.NoPen)
        for r_s, r_e in self._reviewed_ranges:
            for blk in self._playlist.blocks:
                ov_s = max(r_s, blk.source_start_ms)
                ov_e = min(r_e, blk.source_end_ms)
                if ov_e > ov_s:
                    px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                    px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                    painter.fillRect(QRectF(px1, 1, max(1.0, px2 - px1), 3.0), QColor("#22C55E"))

        for h_s, h_e in self._gap_heard_ranges:
            for blk in self._playlist.blocks:
                ov_s = max(h_s, blk.source_start_ms)
                ov_e = min(h_e, blk.source_end_ms)
                if ov_e > ov_s:
                    px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                    px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                    painter.fillRect(QRectF(px1, 4, max(1.0, px2 - px1), 3.0), QColor("#10B981"))

        # 3. Missing speech issues (crimson hatched/tinted strip)
        for issue in self._missing_issues:
            if not issue.is_open:
                continue
            for blk in self._playlist.blocks:
                ov_s = max(issue.source_start_ms, blk.source_start_ms)
                ov_e = min(issue.source_end_ms, blk.source_end_ms)
                if ov_e > ov_s:
                    px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                    px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                    painter.fillRect(
                        QRectF(px1, wave_top, max(2.0, px2 - px1), wave_h),
                        QColor(239, 68, 68, 55),
                    )

        # 3b. Mode C golden-yellow gap marker brackets + live marking span
        for gm in self._gap_markers:
            m_status = str(getattr(gm, "status", "LOCKED") or "LOCKED").upper()
            is_sel = bool(self._active_marker_id and gm.marker_id == self._active_marker_id)
            if m_status == "DISMISSED":
                edge_col = QColor("#64748B")
                fill_col = QColor(100, 116, 139, 35)
            elif m_status == "STALE":
                edge_col = QColor("#EF4444")
                fill_col = QColor(239, 68, 68, 45)
            elif is_sel:
                edge_col = QColor("#FEF08A")
                fill_col = QColor(250, 204, 21, 80)
            else:
                edge_col = QColor("#FACC15")
                fill_col = QColor(250, 204, 21, 52)
            for blk in self._playlist.blocks:
                ov_s = max(int(gm.start_ms), blk.source_start_ms)
                ov_e = min(int(gm.end_ms), blk.source_end_ms)
                if ov_e > ov_s:
                    px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                    px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                    bw = max(4.0, px2 - px1)
                    rect = QRectF(px1, wave_top, bw, wave_h)
                    painter.fillRect(rect, fill_col)
                    pen_w = 2 if is_sel else 1
                    pen_style = Qt.DashLine if m_status == "STALE" else Qt.SolidLine
                    painter.setPen(QPen(edge_col, pen_w, pen_style))
                    painter.drawRect(rect)
                    # Golden bracket ticks & compact badge
                    painter.fillRect(QRectF(px1, wave_top, min(32.0, max(20.0, bw)), 13), edge_col)
                    painter.setPen(QColor("#0F172A"))
                    painter.setFont(QFont("Segoe UI", 7, QFont.Bold))
                    painter.drawText(
                        QRectF(px1 + 2, wave_top, min(30.0, max(18.0, bw)), 13),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        str(gm.marker_id),
                    )

        if self._live_mark_range is not None:
            lm_s, lm_e = self._live_mark_range
            lo_m, hi_m = min(lm_s, lm_e), max(lm_s, lm_e)
            for blk in self._playlist.blocks:
                ov_s = max(lo_m, blk.source_start_ms)
                ov_e = min(hi_m, blk.source_end_ms)
                if ov_e >= ov_s:
                    px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                    px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                    if ov_e > ov_s:
                        painter.fillRect(QRectF(px1, wave_top, max(2.0, px2 - px1), wave_h), QColor(56, 189, 248, 60))
                    painter.setPen(QPen(QColor("#38BDF8"), 2))
                    painter.drawLine(int(round(px1)), wave_top, int(round(px1)), wave_top + wave_h)

        # 4. Subtitle boxes (mapped into blocks; fast O(visible) clipping)
        if self._segments:
            min_src = self._playlist.blocks[0].source_start_ms
            max_src = self._playlist.blocks[-1].source_end_ms
            playing_rects: list[tuple[QRectF, QRectF]] = []
            for idx, seg in enumerate(self._segments):
                raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
                raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
                s_ms = parse_time_to_ms(raw_s)
                e_ms = parse_time_to_ms(raw_e)
                if e_ms <= min_src or s_ms >= max_src or e_ms <= s_ms:
                    continue
                sid = segment_stable_id(seg, idx)
                is_playing = bool(self._playing_segment_id and sid == self._playing_segment_id)
                color = self._status_color(self._status_map.get(sid, ReviewStatus.PENDING))
                for blk in self._playlist.blocks:
                    ov_s = max(s_ms, blk.source_start_ms)
                    ov_e = min(e_ms, blk.source_end_ms)
                    if ov_e > ov_s:
                        px1 = self._preview_ms_to_x(blk.preview_start_ms + (ov_s - blk.source_start_ms))
                        px2 = self._preview_ms_to_x(blk.preview_start_ms + (ov_e - blk.source_start_ms))
                        bw_sub = max(2.0, px2 - px1)
                        rect = QRectF(px1, sub_top, bw_sub, sub_h)
                        if is_playing:
                            playing_rects.append((QRectF(px1, wave_top, bw_sub, wave_h), rect))
                        else:
                            fill = QColor(color)
                            fill.setAlpha(170)
                            painter.fillRect(rect, fill)
                            painter.setPen(QPen(color, 1))
                            painter.drawRect(rect)
            # Draw currently playing subtitle on top so its active highlight never gets occluded
            for wave_glow, sub_rect in playing_rects:
                painter.fillRect(wave_glow, QColor(56, 189, 248, 42))
                painter.fillRect(sub_rect, QColor(56, 189, 248, 235))
                painter.setPen(QPen(QColor("#E0F2FE"), 2))
                painter.drawRect(sub_rect)

        # 5. Shift+drag selection range
        if self._selected_preview_range is not None:
            lo, hi = self._selected_preview_range
            if hi > lo:
                sx1 = self._preview_ms_to_x(lo)
                sx2 = self._preview_ms_to_x(hi)
                painter.fillRect(QRectF(sx1, wave_top, sx2 - sx1, wave_h + sub_h), QColor(56, 189, 248, 65))
                painter.setPen(QPen(QColor("#38BDF8"), 1))
                painter.drawRect(QRectF(sx1, wave_top, sx2 - sx1, wave_h + sub_h))

        # 6. Clear Discontinuity / Jump Markers between non-contiguous blocks
        jump_pen = QPen(QColor("#F59E0B"), 2, Qt.DashLine)
        for jump_ms in self._playlist.discontinuity_points_ms():
            jx = int(round(self._preview_ms_to_x(jump_ms)))
            painter.setPen(jump_pen)
            painter.drawLine(jx, 1, jx, h - 1)
            painter.fillRect(QRectF(jx - 6, 2, 12, 13), QColor("#F59E0B"))
            painter.setPen(QColor("#0F172A"))
            painter.setFont(QFont("Segoe UI", 7, QFont.Bold))
            painter.drawText(QRectF(jx - 6, 2, 12, 13), Qt.AlignCenter, "⚡")

        # 7. Playhead needle (Preview Time)
        ph_x = int(round(self._preview_ms_to_x(min(self._playhead_preview_ms, total_ms))))
        painter.setPen(QPen(QColor("#F43F5E"), 2))
        painter.drawLine(ph_x, 1, ph_x, h - 1)
