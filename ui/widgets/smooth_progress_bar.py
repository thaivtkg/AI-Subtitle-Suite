import re
from PySide6.QtCore import QEasingCurve, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QProgressBar

from ui.theme import Theme

_LEADING_PCT_RE = re.compile(r"^\s*\d+%")


class SmoothProgressBar(QProgressBar):
    """QProgressBar with fluid 60 FPS forward/return animation while keeping exact logical value()."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._display_value: float = 0.0
        self._target_value: float = 0.0
        self._pending_return_to_zero: bool = False
        self._shimmer_phase: float = 0.0

        self._value_anim = QVariantAnimation(self)
        self._value_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._value_anim.valueChanged.connect(self._on_anim_value_changed)
        self._value_anim.finished.connect(self._on_anim_finished)

        self._return_hold_timer = QTimer(self)
        self._return_hold_timer.setSingleShot(True)
        self._return_hold_timer.timeout.connect(self._start_return_to_zero)

        self._shimmer_timer = QTimer(self)
        self._shimmer_timer.setInterval(16)
        self._shimmer_timer.timeout.connect(self._tick_shimmer)

        # QProgressDialog::setValue calls non-virtual C++ QProgressBar::setValue, bypassing Python setValue().
        self.valueChanged.connect(self._on_qt_value_changed)

    @classmethod
    def attach_to_dialog(cls, dialog, *, height: int = 16, text_visible: bool = False) -> "SmoothProgressBar":
        """Install a SmoothProgressBar onto a QProgressDialog while preserving its range/value."""
        bar = cls(dialog)
        bar.setRange(dialog.minimum(), dialog.maximum())
        bar.setTextVisible(text_visible)
        bar.setFixedHeight(height)
        dialog.setBar(bar)
        cur = dialog.value()
        if cur >= dialog.minimum():
            bar._sync_target_value(cur)
        return bar

    @property
    def display_value(self) -> float:
        return self._display_value

    def setRange(self, minimum: int, maximum: int):
        super().setRange(minimum, maximum)
        if minimum == 0 and maximum == 0:
            self._return_hold_timer.stop()
            self._pending_return_to_zero = False
            self._value_anim.stop()
            self._sync_shimmer_timer()
            self.update()
        else:
            clamped = max(float(minimum), min(float(maximum), self._display_value))
            self._display_value = clamped
            self._target_value = clamped
            self._sync_shimmer_timer()
            self.update()

    def setValue(self, value: int):
        min_v = self.minimum()
        max_v = self.maximum()
        if min_v == 0 and max_v == 0:
            super().setValue(value)
            return

        clamped = max(min_v, min(max_v, int(value)))
        super().setValue(clamped)
        self._sync_target_value(clamped)

    def _on_qt_value_changed(self, value: int):
        self._sync_target_value(value)

    def _sync_target_value(self, value: int):
        min_v = self.minimum()
        max_v = self.maximum()
        if min_v == 0 and max_v == 0:
            self._sync_shimmer_timer()
            self.update()
            return

        clamped = max(min_v, min(max_v, int(value)))
        target = float(clamped)

        # Returning to minimum (0) after reaching/approaching completion:
        # if we are still climbing toward 100%, finish reaching 100% first, pause briefly, then glide back smoothly.
        if clamped <= min_v:
            if (
                self._value_anim.state() == QVariantAnimation.Running
                and self._target_value >= max_v
                and self._display_value < max_v - 0.5
            ):
                self._pending_return_to_zero = True
                return
            if self._display_value <= float(min_v) + 0.05:
                self._return_hold_timer.stop()
                self._pending_return_to_zero = False
                self._value_anim.stop()
                self._display_value = float(min_v)
                self._target_value = float(min_v)
                self._sync_shimmer_timer()
                self.update()
                return
            if (
                self._value_anim.state() == QVariantAnimation.Running
                and self._target_value <= float(min_v)
            ):
                return
            self._return_hold_timer.stop()
            self._pending_return_to_zero = False
            self._animate_to(
                float(min_v),
                duration_ms=self._calc_duration(abs(self._display_value - min_v), returning=True),
                easing=QEasingCurve.InOutCubic,
            )
            return

        # Advancing or adjusting to a positive target cancels any pending return-to-zero.
        self._return_hold_timer.stop()
        self._pending_return_to_zero = False
        if (
            self._value_anim.state() == QVariantAnimation.Running
            and abs(self._target_value - target) < 0.01
        ):
            return
        if abs(self._display_value - target) < 0.01:
            self._value_anim.stop()
            self._display_value = target
            self._target_value = target
            self._sync_shimmer_timer()
            self.update()
            return

        self._animate_to(
            target,
            duration_ms=self._calc_duration(abs(target - self._display_value), returning=False),
            easing=QEasingCurve.OutCubic,
        )

    def reset(self):
        self.setValue(self.minimum())

    def _calc_duration(self, delta: float, *, returning: bool) -> int:
        span = max(1.0, float(self.maximum() - self.minimum()))
        pct_delta = (delta / span) * 100.0
        if returning:
            return max(320, min(560, int(240 + pct_delta * 3.2)))
        return max(240, min(680, int(180 + pct_delta * 5.0)))

    def _animate_to(self, target: float, *, duration_ms: int, easing: QEasingCurve.Type):
        self._target_value = target
        self._value_anim.stop()
        self._value_anim.setStartValue(float(self._display_value))
        self._value_anim.setEndValue(float(target))
        self._value_anim.setDuration(duration_ms)
        self._value_anim.setEasingCurve(easing)
        self._value_anim.start()
        self._sync_shimmer_timer()

    def _on_anim_value_changed(self, val):
        self._display_value = float(val)
        self.update()

    def _on_anim_finished(self):
        self._display_value = float(self._target_value)
        if self._pending_return_to_zero:
            self._pending_return_to_zero = False
            self._return_hold_timer.start(260)
        self._sync_shimmer_timer()
        self.update()

    def _start_return_to_zero(self):
        min_v = float(self.minimum())
        if self.value() <= self.minimum() and self._display_value > min_v + 0.05:
            self._animate_to(
                min_v,
                duration_ms=self._calc_duration(abs(self._display_value - min_v), returning=True),
                easing=QEasingCurve.InOutCubic,
            )

    def _is_motion_active(self) -> bool:
        if not self.isVisible():
            return False
        min_v, max_v = self.minimum(), self.maximum()
        if min_v == 0 and max_v == 0:
            return True
        if self._value_anim.state() == QVariantAnimation.Running:
            return True
        return float(min_v) < self._display_value < float(max_v)

    def _sync_shimmer_timer(self):
        if self._is_motion_active():
            if not self._shimmer_timer.isActive():
                self._shimmer_timer.start()
        elif self._shimmer_timer.isActive():
            self._shimmer_timer.stop()

    def _tick_shimmer(self):
        self._shimmer_phase = (self._shimmer_phase + 0.018) % 1.0
        if not self._is_motion_active():
            self._shimmer_timer.stop()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_shimmer_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._shimmer_timer.isActive():
            self._shimmer_timer.stop()

    def _display_text(self) -> str:
        min_v = self.minimum()
        max_v = self.maximum()
        fmt = self.format() or "%p%"
        if min_v == 0 and max_v == 0:
            return "" if fmt == "%p%" else fmt
        span = max(1.0, float(max_v - min_v))
        pct = max(0, min(100, int(round(((self._display_value - min_v) / span) * 100.0))))
        if "%p" in fmt:
            return fmt.replace("%p", str(pct))
        if _LEADING_PCT_RE.match(fmt):
            return _LEADING_PCT_RE.sub(f"{pct}%", fmt, count=1)
        return fmt

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        if w <= 0 or h <= 0:
            return

        thin_bar = h <= 8.0
        inset = 0.0 if thin_bar else 0.5
        rect = QRectF(inset, inset, max(1.0, w - inset * 2.0), max(1.0, h - inset * 2.0))
        radius = min(6.0, rect.height() / 2.0)

        track_path = QPainterPath()
        track_path.addRoundedRect(rect, radius, radius)

        # Track background preserving Obsidian Pro DAW theme tokens
        painter.fillPath(track_path, QColor(Theme.SURFACE_SOFT))

        min_v = self.minimum()
        max_v = self.maximum()
        is_indeterminate = min_v == 0 and max_v == 0
        if not is_indeterminate:
            live_val = self.value()
            if (
                live_val >= min_v
                and abs(float(live_val) - self._target_value) >= 0.5
                and not self._pending_return_to_zero
            ):
                self._sync_target_value(live_val)
        span = max(1.0, float(max_v - min_v))
        ratio = 0.0 if is_indeterminate else max(0.0, min(1.0, (self._display_value - min_v) / span))

        painter.save()
        painter.setClipPath(track_path)

        fill_color = QColor(Theme.PRIMARY_GRADIENT)
        if is_indeterminate:
            seg_w = max(28.0, rect.width() * 0.30)
            travel = rect.width() + seg_w
            seg_x = rect.left() - seg_w + (self._shimmer_phase * travel)
            seg_rect = QRectF(seg_x, rect.top(), seg_w, rect.height())
            grad = QLinearGradient(seg_rect.left(), 0.0, seg_rect.right(), 0.0)
            grad.setColorAt(0.0, QColor(fill_color.red(), fill_color.green(), fill_color.blue(), 40))
            grad.setColorAt(0.5, fill_color)
            grad.setColorAt(1.0, QColor(fill_color.red(), fill_color.green(), fill_color.blue(), 40))
            painter.fillRect(seg_rect, grad)
        elif ratio > 0.0005:
            fill_w = rect.width() * ratio
            fill_rect = QRectF(rect.left(), rect.top(), fill_w, rect.height())
            painter.fillRect(fill_rect, fill_color)

            # Subtle animated sheen gliding along the filled bar while in motion
            if self._is_motion_active() and fill_w > 6.0:
                band_w = max(36.0, min(120.0, rect.width() * 0.28))
                sheen_x = rect.left() - band_w + self._shimmer_phase * (fill_w + band_w * 1.4)
                sheen_rect = QRectF(sheen_x, rect.top(), band_w, rect.height())
                sheen = QLinearGradient(sheen_rect.left(), 0.0, sheen_rect.right(), 0.0)
                sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
                sheen.setColorAt(0.5, QColor(255, 255, 255, 48))
                sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.save()
                painter.setClipRect(fill_rect)
                painter.fillRect(sheen_rect, sheen)
                painter.restore()

            # Crisp soft highlight edge at the moving tip
            if 0.005 < ratio < 0.995:
                tip_w = min(6.0, fill_w)
                tip_rect = QRectF(fill_rect.right() - tip_w, rect.top(), tip_w, rect.height())
                tip_grad = QLinearGradient(tip_rect.left(), 0.0, tip_rect.right(), 0.0)
                tip_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
                tip_grad.setColorAt(1.0, QColor(255, 255, 255, 95))
                painter.fillRect(tip_rect, tip_grad)

        painter.restore()

        if not thin_bar:
            painter.setPen(QPen(QColor(Theme.BORDER), 1.0))
            painter.drawPath(track_path)

        if self.isTextVisible() and not thin_bar:
            text = self._display_text()
            if text:
                font = QFont(self.font())
                font.setPixelSize(11)
                font.setBold(True)
                painter.setFont(font)
                painter.setPen(QColor("#FFFFFF"))
                painter.drawText(rect, Qt.AlignCenter, text)
