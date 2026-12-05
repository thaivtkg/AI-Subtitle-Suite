import math
from PySide6.QtCore import Qt, QTimer, QRect, QRectF, Signal
from PySide6.QtGui import QPainter, QColor, QLinearGradient, QMouseEvent, QPen, QPainterPath, QPixmap, QImage
from PySide6.QtWidgets import QWidget

from ui.widgets.design_tokens import ColorToken
from ui.widgets.icons import get_icon

LIQUID_GLASS = {
    "nav_width": 64,
    "nav_radius": 10,
    "active_width": 44,
    "active_height": 44,
    "active_radius": 10,
    "item_gap": 8,
    
    "diffusion_alpha": 0.13,
    "tint_idle": 0.13,
    "tint_active": 0.19,
    "saturation": 1.05,
    
    "refraction_y": 1.0,
    
    "dark_edge_width": 1.0,
    "dark_edge_alpha": 45,
    
    "specular_width": 1.0,
    "specular_alpha": 90,
    "inner_glow_alpha": 24,
    
    "shadow_y": 3,
    "shadow_blur": 14,
    "shadow_alpha": 35,
    
    "hover_scale": 1.015,
    "press_scale": 0.98,
}

class LiquidNavWidget(QWidget):
    tab_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        # 6 Tab chính hiển thị trên Sidebar (Draft Center ẩn vào menu Dự án; Help Center và Kiểm âm đã gỡ; ID 10 = Rà soát phụ đề V1.1)
        self.tabs = [
            {"icon": "📊", "icon_name": "dashboard", "id": 0, "tooltip": "Dashboard"},
            {"icon": "🎬", "icon_name": "video", "id": 1, "tooltip": "Studio Workspace"},
            {"icon": "✅", "icon_name": "check-circle", "id": 10, "tooltip": "Rà soát phụ đề"},
            {"icon": "📋", "icon_name": "list", "id": 3, "tooltip": "Queue & Output"},
            {"icon": "🚀", "icon_name": "export", "id": 5, "tooltip": "Export Center"},
            {"icon": "⚙️", "icon_name": "settings", "id": 6, "tooltip": "Settings"},
        ]
        
        self.tab_height = LIQUID_GLASS["active_height"] + LIQUID_GLASS["item_gap"]
        
        self.setFixedWidth(LIQUID_GLASS["nav_width"])
        self.setFixedHeight(len(self.tabs) * self.tab_height + 20)
        self.setMouseTracking(True)
        
        self.current_index = 0
        self._target_y = self._get_tab_y(0)
        
        # Spring Variables
        self._blob_y = self._target_y
        self._blob_vel = 0.0
        
        self._highlight_y = self._target_y
        self._highlight_vel = 0.0
        
        self._scale = 1.0
        self._scale_vel = 0.0
        self._target_scale = 1.0
        
        self._specular_alpha = LIQUID_GLASS["tint_idle"]
        self._specular_vel = 0.0
        self._target_specular = LIQUID_GLASS["tint_idle"]
        
        self._is_dragging = False
        
        # Background Cache
        self._blurred_bg = None
        self._tint_color = QColor(ColorToken.ACCENT)
        
        self.physics_timer = QTimer(self)
        self.physics_timer.timeout.connect(self._update_physics)
        self.physics_timer.start(16)

        # API Contract: Proxy widgets cho Tour Anchors & Gui.py
        self.btn_map = {}
        for i, tab in enumerate(self.tabs):
            proxy = QWidget(self)
            proxy.setGeometry(0, self._get_tab_y(i), LIQUID_GLASS["nav_width"], LIQUID_GLASS["active_height"])
            proxy.setToolTip(tab["tooltip"])
            self.btn_map[tab["id"]] = proxy
        self.btn_map[2] = self.btn_map.get(3, self.btn_map.get(2))

    @property
    def active_index(self) -> int:
        return self.current_index

    def _get_tab_index_by_id(self, tab_id: int) -> int:
        for idx, tab in enumerate(self.tabs):
            if tab["id"] == tab_id or (tab_id in (2, 3) and tab["id"] in (2, 3)):
                return idx
        return 0

    def set_active_tab(self, page_id: int):
        """API Hotfix: Chuyển tab từ xa cho Gui.py"""
        for idx, tab in enumerate(self.tabs):
            if tab["id"] == page_id or (page_id in (2, 3) and tab["id"] in (2, 3)):
                self.current_index = idx
                self._target_y = self._get_tab_y(idx)
                break

    def _get_tab_y(self, index):
        return 10 + index * self.tab_height

    def _update_background_cache(self):
        if not self.parentWidget(): return
        
        self.hide()
        raw_bg = self.parentWidget().grab(self.geometry())
        self.show()
        
        img = raw_bg.toImage()
        if img.isNull(): return
        
        small = img.scaled(img.width() // 8, img.height() // 8, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._blurred_bg = QPixmap.fromImage(small.scaled(img.width(), img.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        
        center_color = small.pixelColor(small.width() // 2, small.height() // 2)
        self._tint_color = QColor(
            min(255, int(center_color.red() * 0.8 + 50)),
            min(255, int(center_color.green() * 0.8 + 50)),
            min(255, int(center_color.blue() * 0.8 + 60))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(100, self._update_background_cache)

    def _update_physics(self):
        if not self.isVisible():
            return
        stiffness = 0.15
        damping = 0.65

        f_y = (self._target_y - self._blob_y) * stiffness
        self._blob_vel = (self._blob_vel + f_y) * damping
        self._blob_y += self._blob_vel

        f_hy = (self._target_y - self._highlight_y) * (stiffness * 0.6)
        self._highlight_vel = (self._highlight_vel + f_hy) * (damping * 0.9)
        self._highlight_y += self._highlight_vel

        f_s = (self._target_scale - self._scale) * 0.2
        self._scale_vel = (self._scale_vel + f_s) * 0.7
        self._scale += self._scale_vel

        f_a = (self._target_specular - self._specular_alpha) * 0.2
        self._specular_vel = (self._specular_vel + f_a) * 0.7
        self._specular_alpha += self._specular_vel

        moving = (
            abs(self._target_y - self._blob_y) > 0.25
            or abs(self._blob_vel) > 0.05
            or abs(self._target_y - self._highlight_y) > 0.25
            or abs(self._highlight_vel) > 0.05
            or abs(self._target_scale - self._scale) > 0.002
            or abs(self._scale_vel) > 0.002
            or abs(self._target_specular - self._specular_alpha) > 0.2
            or abs(self._specular_vel) > 0.05
        )
        if moving:
            self.update()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._is_dragging = True
            self._target_scale = LIQUID_GLASS["press_scale"]
            self._target_specular = LIQUID_GLASS["tint_active"]
            self._target_y = max(10, min(self.height() - LIQUID_GLASS["active_height"], event.position().y() - LIQUID_GLASS["active_height"]/2))

    def mouseMoveEvent(self, event: QMouseEvent):
        if getattr(self, "_is_dragging", False):
            self._target_y = max(10, min(self.height() - LIQUID_GLASS["active_height"], event.position().y() - LIQUID_GLASS["active_height"]/2))

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._is_dragging = False
            self._target_scale = LIQUID_GLASS["hover_scale"] if self.underMouse() else 1.0
            
            idx = round((self._target_y - 10) / self.tab_height)
            idx = max(0, min(len(self.tabs) - 1, idx))
            self.current_index = idx
            self._target_y = self._get_tab_y(idx)
            self.tab_changed.emit(self.tabs[idx]["id"])

    def enterEvent(self, event):
        self._target_scale = LIQUID_GLASS["hover_scale"]
        self._target_specular = LIQUID_GLASS["tint_active"]
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self._is_dragging:
            self._target_scale = 1.0
            self._target_specular = LIQUID_GLASS["tint_idle"]
            self._target_y = self._get_tab_y(self.current_index)
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        pad_x = (self.width() - LIQUID_GLASS["active_width"]) / 2
        center_y = self._blob_y + (LIQUID_GLASS["active_height"] / 2)
        center_x = self.width() / 2
        
        painter.translate(center_x, center_y)
        painter.scale(self._scale, self._scale)
        painter.translate(-center_x, -center_y)

        blob_rect = QRectF(pad_x, self._blob_y, LIQUID_GLASS["active_width"], LIQUID_GLASS["active_height"])
        
        path = QPainterPath()
        path.addRoundedRect(blob_rect, LIQUID_GLASS["active_radius"], LIQUID_GLASS["active_radius"])

        # 1. Background Blur & Refraction
        if self._blurred_bg:
            painter.save()
            painter.setClipPath(path)
            source_rect = QRectF(blob_rect.x(), blob_rect.y() - LIQUID_GLASS["refraction_y"], blob_rect.width(), blob_rect.height())
            painter.drawPixmap(blob_rect, self._blurred_bg, source_rect)
            painter.restore()

        # 2. Obsidian Pro DAW Sky Cyan Active Tint
        painter.save()
        painter.setClipPath(path)
        tint_alpha = int(self._specular_alpha * 255)
        accent_color = QColor(ColorToken.ACCENT)
        painter.fillPath(path, QColor(accent_color.red(), accent_color.green(), accent_color.blue(), tint_alpha))
        painter.restore()

        # 3. Crisp 1px Accent Border
        painter.save()
        border_pen = QPen(QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 110))
        border_pen.setWidthF(1.0)
        painter.setPen(border_pen)
        painter.drawPath(path)
        painter.restore()

        # 4. Left Active Accent Bar (3px indicator matching Obsidian DAW NavRail)
        painter.save()
        painter.resetTransform()
        indicator_h = 20.0
        indicator_y = self._blob_y + (LIQUID_GLASS["active_height"] - indicator_h) / 2.0
        indicator_path = QPainterPath()
        indicator_path.addRoundedRect(QRectF(0.0, indicator_y, 3.0, indicator_h), 1.5, 1.5)
        painter.fillPath(indicator_path, accent_color)
        painter.restore()

        # 5. Monochrome SVG Icons
        painter.resetTransform()
        icon_px = 18
        for i, tab in enumerate(self.tabs):
            item_y = self._get_tab_y(i)
            dist = abs(self._blob_y - item_y)
            is_active = dist < (LIQUID_GLASS["active_height"] / 2)
            icon_color = ColorToken.ACCENT if is_active else ColorToken.TEXT_SECONDARY
            icon_name = tab.get("icon_name", "dashboard")
            icon = get_icon(icon_name, icon_color, icon_px)
            px = int((self.width() - icon_px) / 2)
            py = int(item_y + (LIQUID_GLASS["active_height"] - icon_px) / 2)
            icon.paint(painter, QRect(px, py, icon_px, icon_px))
