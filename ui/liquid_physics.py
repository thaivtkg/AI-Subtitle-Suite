import sys
from PySide6.QtCore import Qt, QTimer, QRectF, QObject, QEvent, QPoint
from PySide6.QtGui import QCursor, QPainter, QColor, QLinearGradient, QPen
from PySide6.QtWidgets import QWidget, QTabBar, QListWidget, QListView


class LiquidOverlayWidget(QWidget):
    """
    Overlay Kính lỏng (Liquid Glass Physics) cho các thành phần danh sách:
    - QListWidget / QListView
    - QTabBar
    Cung cấp hiệu ứng vệt kính lỏng đàn hồi theo mục đang chọn (Active)
    và hover pill nhẹ nhàng theo chuột.
    """

    def __init__(self, target):
        parent = target.viewport() if hasattr(target, "viewport") else target
        super().__init__(parent)
        self.target = target
        self._in_sync = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

        # Active blob physics - khởi tạo trước mọi kết nối
        init_w = float(max(20, (self.parent().width() if self.parent() else 100) - 8))
        self._blob_y = -100.0
        self._blob_x = 4.0
        self._blob_w = init_w
        self._blob_h = 32.0
        self._target_y = -100.0
        self._velocity_y = 0.0

        # Hover state
        self._hover_y = -100.0
        self._hover_x = 4.0
        self._hover_w = init_w
        self._hover_h = 32.0
        self._hover_target_y = -100.0
        self._hover_alpha = 0.0

        # Kích hoạt mouse tracking
        self.target.setMouseTracking(True)
        if hasattr(self.target, "viewport") and self.target.viewport():
            self.target.viewport().setMouseTracking(True)
            self.target.viewport().installEventFilter(self)
        self.target.installEventFilter(self)

        # Hook scroll để giữ vị trí chính xác
        if hasattr(self.target, "verticalScrollBar") and self.target.verticalScrollBar():
            self.target.verticalScrollBar().valueChanged.connect(self._sync_geometry)
        if hasattr(self.target, "horizontalScrollBar") and self.target.horizontalScrollBar():
            self.target.horizontalScrollBar().valueChanged.connect(self._sync_geometry)

        # Hook selection change để cập nhật tức thì khi chuyển mục hoặc bỏ chọn
        if hasattr(self.target, "currentItemChanged") and hasattr(self.target.currentItemChanged, "connect"):
            self.target.currentItemChanged.connect(lambda _c, _p: self._sync_active_target())
        sel_model = self.target.selectionModel() if hasattr(self.target, "selectionModel") else None
        if sel_model is not None:
            if hasattr(sel_model.currentChanged, "connect"):
                sel_model.currentChanged.connect(lambda _c, _p: self._sync_active_target())
            if hasattr(sel_model.selectionChanged, "connect"):
                sel_model.selectionChanged.connect(lambda _s, _d: self._sync_active_target())

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update_physics)
        self.timer.start(16)

        self._sync_geometry()
        self.raise_()

    def moveEvent(self, event):
        # QAbstractScrollArea.scrollContentsBy() shifts viewport children by (dx, dy); pin overlay to (0, 0).
        if self.x() != 0 or self.y() != 0:
            self.move(0, 0)
        super().moveEvent(event)

    def _sync_geometry(self):
        if getattr(self, "_in_sync", False) or not self.target or not self.parent():
            return
        self._in_sync = True
        try:
            pw, ph = self.parent().width(), self.parent().height()
            if self.x() != 0 or self.y() != 0 or self.width() != pw or self.height() != ph:
                self.setGeometry(0, 0, pw, ph)
            vp_w = float(pw)
            default_w = float(max(20, vp_w - 8))
            if not (hasattr(self.target, "currentItem") and self.target.currentItem()):
                self._blob_w = default_w
                self._blob_x = 4.0
            self._sync_active_target(snap=True)
            self._sync_hover_from_cursor(snap=True)
            self.raise_()
            self.update()
        finally:
            self._in_sync = False

    def _clear_hover(self):
        had_hover = self._hover_y >= 0 or self._hover_target_y >= 0 or self._hover_alpha > 0
        self._hover_target_y = -100.0
        self._hover_y = -100.0
        self._hover_alpha = 0.0
        if had_hover:
            self.update()

    def _sync_hover_at_pos(self, pos: QPoint, *, snap: bool = False):
        if not self.target:
            return
        if isinstance(self.target, QTabBar):
            idx = self.target.tabAt(pos)
            if idx >= 0:
                rect = self.target.tabRect(idx)
                self._hover_target_y = float(rect.center().x())
                self._hover_h = float(rect.width())
                if snap or self._hover_y < -50 or self._hover_alpha <= 2.0:
                    self._hover_y = self._hover_target_y
            else:
                self._clear_hover()
        else:
            # QListWidget/QListView hover is rendered natively by QSS :hover:!selected (no duplicate/lagging pill).
            self._clear_hover()

    def _sync_hover_from_cursor(self, *, snap: bool = False):
        if not self.target or not self.isVisible():
            return
        host = self.target.viewport() if hasattr(self.target, "viewport") and self.target.viewport() else self.target
        if not host.isVisible():
            self._clear_hover()
            return
        local_pos = host.mapFromGlobal(QCursor.pos())
        if host.rect().contains(local_pos):
            self._sync_hover_at_pos(local_pos, snap=snap)
        else:
            self._clear_hover()

    def _clear_active_blob(self, *, clear_hover: bool = False):
        had_visible = self._blob_y >= 0 or self._target_y >= 0 or (clear_hover and (self._hover_y >= 0 or self._hover_alpha > 0))
        self._target_y = -100.0
        self._blob_y = -100.0
        self._velocity_y = 0.0
        if clear_hover:
            self._hover_target_y = -100.0
            self._hover_y = -100.0
            self._hover_alpha = 0.0
        if had_visible:
            self.update()

    def _sync_active_target(self, *, snap: bool = False):
        if not self.target:
            return
        if isinstance(self.target, QTabBar):
            idx = self.target.currentIndex()
            if idx >= 0:
                rect = self.target.tabRect(idx)
                self._target_y = float(rect.center().x())
                self._blob_h = float(rect.width())
                if snap or self._blob_y < -50:
                    self._blob_y = self._target_y
                    self._velocity_y = 0.0
            else:
                self._clear_active_blob(clear_hover=self.target.count() == 0)
        elif hasattr(self.target, "currentItem"):
            is_empty = hasattr(self.target, "count") and self.target.count() == 0
            item = None
            if not is_empty:
                cand = self.target.currentItem()
                if cand is not None and cand.isSelected():
                    item = cand
                elif hasattr(self.target, "selectedItems"):
                    selected = self.target.selectedItems()
                    if selected:
                        item = selected[0]
            vp_w = float(self.parent().width()) if self.parent() else float(self.width())
            if item is not None:
                rect = self.target.visualItemRect(item)
                vp_h = self.parent().height() if self.parent() else self.height()
                if rect.isValid() and rect.height() > 0 and rect.bottom() >= 0 and rect.top() < vp_h:
                    self._target_y = float(rect.y()) + float(rect.height()) / 2.0
                    self._blob_h = float(rect.height())
                    rect_w = float(rect.width()) if rect.width() > 20 else vp_w
                    self._blob_w = float(max(20, rect_w - 8))
                    self._blob_x = float(rect.x() + 4) if rect.width() > 20 else 4.0
                    if snap or self._blob_y < -50:
                        self._blob_y = self._target_y
                        self._velocity_y = 0.0
                else:
                    self._clear_active_blob(clear_hover=is_empty)
            else:
                self._blob_w = float(max(20, vp_w - 8))
                self._blob_x = 4.0
                self._clear_active_blob(clear_hover=is_empty)

    def _update_physics(self):
        if not self.isVisible() or (self.target is not None and not self.target.isVisible()):
            return
        if self.parent() and (
            self.x() != 0
            or self.y() != 0
            or self.width() != self.parent().width()
            or self.height() != self.parent().height()
        ):
            self._sync_geometry()

        self._sync_active_target()

        # Spring physics cho active selection (snap chính xác khi đã hội tụ để không lệch subpixel)
        settled_snap = False
        if self._target_y >= 0:
            if abs(self._target_y - self._blob_y) <= 0.5 and abs(self._velocity_y) <= 0.1:
                if self._blob_y != self._target_y or self._velocity_y != 0.0:
                    self._blob_y = self._target_y
                    self._velocity_y = 0.0
                    settled_snap = True
            else:
                spring_k = 0.22
                damping = 0.70
                force_y = (self._target_y - self._blob_y) * spring_k
                self._velocity_y = (self._velocity_y + force_y) * damping
                self._blob_y += self._velocity_y

        # Hover physics
        if self._hover_target_y >= 0:
            self._hover_y += (self._hover_target_y - self._hover_y) * 0.28
            self._hover_alpha += (40.0 - self._hover_alpha) * 0.22
        else:
            self._hover_alpha += (0.0 - self._hover_alpha) * 0.22

        if settled_snap or abs(self._velocity_y) > 0.1 or self._hover_alpha > 1 or abs(self._target_y - self._blob_y) > 0.5:
            self.update()

    def eventFilter(self, obj, event):
        ev_type = event.type()
        if ev_type == QEvent.MouseMove:
            vp = self.target.viewport() if hasattr(self.target, "viewport") else None
            # For QAbstractScrollArea (QListWidget/QListView), only use viewport coordinates to avoid offset mismatch.
            if vp is not None and obj is not vp:
                return False
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            self._sync_hover_at_pos(pos)
        elif ev_type == QEvent.Leave:
            self._clear_hover()
        elif ev_type in (QEvent.Resize, QEvent.Show):
            if not getattr(self, "_in_sync", False):
                self._sync_geometry()
        return False

    def paintEvent(self, event):
        if self.target is not None and hasattr(self.target, "count") and self.target.count() == 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        if isinstance(self.target, QTabBar):
            # QTabBar horizontal
            if self._hover_alpha > 1 and self._hover_y >= 0:
                h_rect = QRectF(self._hover_y - self._hover_h / 2.0, 4, self._hover_h, self.height() - 8)
                painter.setBrush(QColor(255, 255, 255, int(self._hover_alpha)))
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(h_rect, 8, 8)

            if self._blob_y >= 0:
                blob_rect = QRectF(self._blob_y - self._blob_h / 2.0, 4, self._blob_h, self.height() - 8)
                grad = QLinearGradient(blob_rect.topLeft(), blob_rect.bottomRight())
                grad.setColorAt(0.0, QColor(56, 189, 248, 70))
                grad.setColorAt(1.0, QColor(56, 189, 248, 38))
                painter.setBrush(grad)
                painter.setPen(QPen(QColor(56, 189, 248, 125), 1.0))
                painter.drawRoundedRect(blob_rect, 8, 8)
        else:
            # QListWidget / QListView vertical: active selection blob only (hover handled natively by QSS)
            if self._blob_y >= 0:
                blob_rect = QRectF(
                    self._blob_x + 0.5,
                    self._blob_y - self._blob_h / 2.0 + 2.5,
                    max(3.0, self._blob_w - 1.0),
                    max(3.0, self._blob_h - 5.0),
                )
                grad = QLinearGradient(blob_rect.topLeft(), blob_rect.bottomRight())
                grad.setColorAt(0.0, QColor(56, 189, 248, 52))
                grad.setColorAt(1.0, QColor(56, 189, 248, 28))
                painter.setBrush(grad)
                painter.setPen(QPen(QColor(56, 189, 248, 110), 1.0))
                painter.drawRoundedRect(blob_rect, 8, 8)


def apply_liquid_overlay(target):
    """Gắn LiquidOverlayWidget cho một QListWidget hoặc QTabBar nếu chưa có."""
    if target is None:
        return None
    if not getattr(target, "_has_liquid_overlay", False):
        overlay = LiquidOverlayWidget(target)
        target._has_liquid_overlay = True
        target._liquid_overlay = overlay
        return overlay
    return getattr(target, "_liquid_overlay", None)
