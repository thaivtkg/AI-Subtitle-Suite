import numpy as np
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtCore import Qt, QRect

from ui.theme import Theme

class WaveformView(QWidget):
    """[S8-T09] Widget vẽ Sóng âm tối ưu hiệu năng với Viewport Culling"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(75)  # Chiều cao cố định cho track sóng âm
        self.waveform_data = None
        self.duration_ms = 0
        self.pixels_per_second = 100  # Hệ số Zoom mặc định (100px = 1 giây)
        self.chunk_ms = 10            # Độ phân giải (Đồng bộ với WaveformService)
        self._selected_range_ms = None
        self.heatmap_enabled = True
        self.visual_gain = 1.0
        self.vad_data = None

        # Cờ tối ưu hóa: Báo cho Qt biết ta sẽ tự vẽ toàn bộ nền để tránh vẽ 2 lần (Overdraw)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WA_NoSystemBackground)

    def _calculate_visual_gain(self, peaks: np.ndarray) -> float:
        """Khuếch đại hiển thị tự động (Auto-gain) cho audio giọng nói âm lượng nhỏ."""
        if peaks is None or len(peaks) == 0:
            return 1.0
        try:
            abs_peaks = np.abs(peaks)
            amp_95 = float(np.percentile(abs_peaks, 95))
            if amp_95 < 0.4:
                return float(min(4.0, 0.75 / max(amp_95, 0.03)))
            return 1.0
        except Exception:
            return 1.0

    def get_heatmap_color(self, min_peak: float, max_peak: float, speech_prob: float = None) -> QColor:
        if not getattr(self, "heatmap_enabled", True):
            return QColor(Theme.PRIMARY_PURPLE)
        if speech_prob is not None:
            # FR-04: 3-tier VAD Speech Density
            if speech_prob >= 0.65:
                return QColor("#2DD4BF")  # Sapphire Teal / Cyan (Giọng nói chuẩn rõ nét)
            elif speech_prob >= 0.35:
                return QColor("#F59E0B")  # Vàng cam hổ phách (Tạp âm, thì thầm, nói đè)
            else:
                return QColor("#334155")  # Xám sẫm Obsidian (Im lặng, nhạc nền)
        amp = (max_peak - min_peak) / 2.0
        # Peak amplitude: > 0.75 (> -14 dB) is loud (Cam Đỏ), < 0.15 (< -26 dB) is whisper (Xanh Ngọc)
        if amp >= 0.75:
            return QColor(239, 68, 68)  # Cam Đỏ
        elif amp <= 0.15:
            return QColor(6, 182, 212)  # Xanh Ngọc
        else:
            return QColor(16, 185, 129)  # Xanh Lục

    def set_vad_data(self, vad_probs):
        """FR-04: Nhận mảng xác suất giọng nói VAD tính trước (resolution 10ms)"""
        self.vad_data = np.asarray(vad_probs, dtype=np.float32) if vad_probs is not None else None
        self.update()

    def set_data(self, peaks_normalized: np.ndarray, duration_ms: int, vad_data=None):
        """Nhận dữ liệu từ WaveformService và render"""
        self.waveform_data = peaks_normalized
        self.duration_ms = duration_ms
        if vad_data is not None:
            self.vad_data = np.asarray(vad_data, dtype=np.float32)
        self.visual_gain = self._calculate_visual_gain(peaks_normalized)
        self.update_geometry_size()
        self.update()

    def set_zoom(self, pixels_per_second: int):
        """Cập nhật hệ số Zoom và yêu cầu vẽ lại"""
        self.pixels_per_second = max(10, min(pixels_per_second, 1000))
        self.update_geometry_size()
        self.update()

    def set_selected_range(self, start_ms: int, end_ms: int) -> None:
        try:
            start_ms = max(0, int(start_ms))
            end_ms = max(0, int(end_ms))
        except (TypeError, ValueError):
            self.clear_selected_range()
            return

        if self.duration_ms > 0:
            start_ms = min(start_ms, self.duration_ms)
            end_ms = min(end_ms, self.duration_ms)

        if end_ms <= start_ms:
            self.clear_selected_range()
            return

        self._selected_range_ms = (start_ms, end_ms)
        self.update()

    def clear_selected_range(self) -> None:
        self._selected_range_ms = None
        self.update()

    def _ms_to_x(self, ms: int) -> int:
        return int((ms / 1000.0) * self.pixels_per_second)

    def _selected_range_rect(self):
        if self._selected_range_ms is None:
            return None

        start_ms, end_ms = self._selected_range_ms
        x1 = self._ms_to_x(start_ms)
        x2 = self._ms_to_x(end_ms)
        return QRect(x1, 1, max(1, x2 - x1), max(1, self.height() - 2))

    def _compute_selection_badge_layout(self, selected_rect: QRect, font_metrics) -> tuple[QRect, str] | None:
        """Fit the selection time badge strictly inside selected_rect so it never overflows the highlight border."""
        if self._selected_range_ms is None or selected_rect is None:
            return None
        inner_left = max(0, selected_rect.left() + 4)
        inner_right = min(self.width(), selected_rect.right() - 3)
        avail_w = inner_right - inner_left
        if avail_w < 24:
            return None

        start_ms, end_ms = self._selected_range_ms
        dur = max(0, int(end_ms - start_ms))
        pad = 10
        candidates = (
            f"{start_ms / 1000:.3f}s - {end_ms / 1000:.3f}s ({dur}ms)",
            f"{start_ms / 1000:.2f}s - {end_ms / 1000:.2f}s ({dur / 1000:.2f}s)",
            f"{start_ms / 1000:.2f}s - {end_ms / 1000:.2f}s",
            f"{dur / 1000:.2f}s" if dur >= 1000 else f"{dur}ms",
        )
        chosen_text = None
        chosen_width = 0
        for candidate in candidates:
            w = font_metrics.horizontalAdvance(candidate) + pad
            if w <= avail_w:
                chosen_text = candidate
                chosen_width = w
                break

        if chosen_text is None:
            elided = font_metrics.elidedText(candidates[-1], Qt.ElideRight, max(1, avail_w - pad))
            if not elided or elided == "…":
                return None
            chosen_text = elided
            chosen_width = min(avail_w, font_metrics.horizontalAdvance(chosen_text) + pad)

        return QRect(inner_left, 5, chosen_width, 18), chosen_text

    def update_geometry_size(self):
        """Tính toán và thiết lập chiều dài thực tế của Widget dựa trên độ dài Audio và Zoom"""
        total_width = int((self.duration_ms / 1000.0) * self.pixels_per_second)
        self.setMinimumWidth(total_width)

    def paintEvent(self, event):
        painter = QPainter(self)
        
        # Bật Antialiasing để nét vẽ bo tròn mềm mại chuẩn Studio NLE
        painter.setRenderHint(QPainter.Antialiasing, True) 

        # 1. Vẽ phông nền
        rect = event.rect()
        painter.fillRect(rect, QColor(Theme.BG_APP))

        # 1. Nếu chưa có Video (duration = 0)
        if self.duration_ms <= 0:
            painter.setPen(QColor(Theme.TEXT_MUTED))
            painter.drawText(rect, Qt.AlignCenter, "Chưa nạp Video")
            return

        # 2. Nếu có Video nhưng mảng sóng âm chưa load xong
        if self.waveform_data is None or len(self.waveform_data) == 0:
            painter.setPen(QColor(Theme.TEXT_MUTED))
            painter.drawText(rect, Qt.AlignCenter, "Đang khởi tạo sóng âm...")
            return

        height = self.height()
        center_y = height / 2.0
        half_height = height / 2.0

        # --- KỸ THUẬT VIEWPORT CULLING ---
        # Chỉ quét và vẽ các Index nằm gọn trong event.rect() (Vùng người dùng đang nhìn)
        start_x = rect.left()
        end_x = rect.right()

        # Quy đổi Pixel -> Thời gian (ms)
        start_ms = (start_x / self.pixels_per_second) * 1000.0
        end_ms = (end_x / self.pixels_per_second) * 1000.0

        # Quy đổi Thời gian -> Index trong mảng Numpy
        start_idx = max(0, int(start_ms / self.chunk_ms))
        end_idx = min(len(self.waveform_data) - 1, int(end_ms / self.chunk_ms) + 1)

        if start_idx > end_idx:
            return

        # Slicing mảng numpy để lấy đúng khúc cần vẽ
        visible_chunks = self.waveform_data[start_idx:end_idx + 1]

        # --- BAR SPACING & AUTO-GAIN VISUAL SCALING ---
        # Nhóm mẫu âm thanh theo cột rời rạc (bar_width=2px, gap=1px -> bước 3px)
        bar_peaks = {}
        for i, (min_peak, max_peak) in enumerate(visible_chunks):
            chunk_idx = start_idx + i
            raw_x = self._ms_to_x(chunk_idx * self.chunk_ms)
            bar_x = (raw_x // 3) * 3
            
            if bar_x not in bar_peaks:
                bar_peaks[bar_x] = [min_peak, max_peak, chunk_idx]
            else:
                if min_peak < bar_peaks[bar_x][0]: bar_peaks[bar_x][0] = min_peak
                if max_peak > bar_peaks[bar_x][1]: bar_peaks[bar_x][1] = max_peak

        gain = getattr(self, "visual_gain", 1.0)
        has_vad = self.vad_data is not None and len(self.vad_data) > 0
        for bar_x, bar_data in bar_peaks.items():
            min_peak, max_peak = bar_data[0], bar_data[1]
            chunk_idx = bar_data[2]
            prob = float(self.vad_data[chunk_idx]) if has_vad and chunk_idx < len(self.vad_data) else None
            pen = QPen(self.get_heatmap_color(min_peak, max_peak, speech_prob=prob), 2)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)

            scaled_min = max(-1.0, min(1.0, min_peak * gain))
            scaled_max = max(-1.0, min(1.0, max_peak * gain))
            y_min = int(center_y - (scaled_min * half_height))
            y_max = int(center_y - (scaled_max * half_height))
            if abs(y_max - y_min) < 2:
                y_min = int(center_y - 1)
                y_max = int(center_y + 1)
            painter.drawLine(bar_x, y_min, bar_x, y_max)

        selected_rect = self._selected_range_rect()
        if selected_rect is not None:
            # Dim the outside region
            dim_color = QColor(Theme.BG_APP)
            dim_color.setAlpha(180)
            painter.setPen(Qt.NoPen)
            painter.setBrush(dim_color)
            
            # Left dim
            if selected_rect.left() > 0:
                painter.drawRect(0, 0, selected_rect.left(), self.height())
            # Right dim
            if selected_rect.right() < self.width():
                painter.drawRect(selected_rect.right(), 0, self.width() - selected_rect.right(), self.height())
            
            selection_fill = QColor(Theme.CYAN)
            selection_fill.setAlpha(30)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(selection_fill)
            painter.drawRoundedRect(selected_rect, 3, 3)

            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(Theme.CYAN), 2))
            painter.drawRoundedRect(selected_rect, 3, 3)
            
            # Draw Floating Tooltip for Waveform strictly inside selected_rect
            painter.setFont(Theme.mono_font(8, bold=True))
            badge = self._compute_selection_badge_layout(selected_rect, painter.fontMetrics())
            if badge is not None:
                tt_rect, tt_text = badge
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(12, 13, 16, 220))
                painter.drawRoundedRect(tt_rect, 4, 4)

                painter.setPen(QColor(Theme.CYAN))
                painter.drawText(tt_rect, Qt.AlignCenter, tt_text)
