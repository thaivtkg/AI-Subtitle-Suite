from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.theme import Theme
from ui.widgets.icons import get_icon

class Toast(QWidget):
    def __init__(self, parent, message, type="success", duration=3000):
        owner = parent.window() if isinstance(parent, QWidget) else parent
        try:
            super().__init__(owner)
        except RuntimeError:
            super().__init__()
            self._mock_parent = parent
        self._owner_window = owner if isinstance(owner, QWidget) else None
        self._app_state_connected = False

        # Chỉ nổi phía trên cửa sổ app hiện tại (không dùng WindowStaysOnTopHint để không đè lên app khác)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        # Layout chính của cửa sổ nổi
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        
        # [FIX] Bọc nội dung vào QFrame để giữ được màu nền khi bật WA_TranslucentBackground
        self.setObjectName("ToastCard")
        self.container = QFrame()
        self.container.setObjectName("ToastCard")
        content_layout = QHBoxLayout(self.container)
        content_layout.setContentsMargins(16, 12, 16, 12)
        content_layout.setSpacing(10)

        if type == "success":
            icon_name = "check-circle"
            accent_color = Theme.SUCCESS
        elif type == "error":
            icon_name = "x-circle"
            accent_color = Theme.DANGER
        elif type == "warning":
            icon_name = "alert-triangle"
            accent_color = Theme.WARNING
        else:
            icon_name = "info"
            accent_color = Theme.CYAN

        # Ép CSS trực tiếp cho Container
        self.container.setStyleSheet(f"""
            QFrame#ToastCard {{
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                border-left: 4px solid {accent_color};
                border-radius: 8px;
            }}
            QLabel {{
                color: {Theme.TEXT_PRIMARY};
                font-size: 13px;
                font-weight: 500;
                border: none;
                background: transparent;
            }}
        """)

        lbl_icon = QLabel()
        lbl_icon.setPixmap(get_icon(icon_name, accent_color, 16).pixmap(16, 16))
        lbl_icon.setStyleSheet("background: transparent; border: none;")
        
        lbl_msg = QLabel(message)
        lbl_msg.setStyleSheet(f"background: transparent; border: none; color: {Theme.TEXT_PRIMARY}; font-size: 13px; font-weight: 500;")
        
        content_layout.addWidget(lbl_icon)
        content_layout.addWidget(lbl_msg)
        
        main_layout.addWidget(self.container)
        
        self.duration = duration
        
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.fade_out)
        
        self.anim_in = QPropertyAnimation(self, b"windowOpacity")
        self.anim_in.setDuration(250)
        self.anim_in.setStartValue(0.0)
        self.anim_in.setEndValue(1.0)
        self.anim_in.setEasingCurve(QEasingCurve.OutQuad)

        self.anim_out = QPropertyAnimation(self, b"windowOpacity")
        self.anim_out.setDuration(350)
        self.anim_out.setStartValue(1.0)
        self.anim_out.setEndValue(0.0)
        self.anim_out.setEasingCurve(QEasingCurve.InQuad)
        
        self.anim_out.finished.connect(self.close)
        self.anim_out.finished.connect(self.deleteLater)

        app = QApplication.instance()
        if app is not None and hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(self._on_application_state_changed)
            self._app_state_connected = True
        if self._owner_window is not None:
            self._owner_window.installEventFilter(self)

    def _dismiss_immediately(self):
        self.timer.stop()
        self.anim_in.stop()
        self.anim_out.stop()
        self.hide()
        self.close()
        self.deleteLater()

    def _on_application_state_changed(self, state):
        if state != Qt.ApplicationActive:
            self._dismiss_immediately()

    def eventFilter(self, obj, event):
        if obj is self._owner_window and event.type() in (QEvent.Hide, QEvent.WindowDeactivate):
            app = QApplication.instance()
            if event.type() == QEvent.Hide or (app is not None and app.applicationState() != Qt.ApplicationActive):
                self._dismiss_immediately()
        elif obj is self._owner_window and event.type() == QEvent.WindowStateChange:
            if self._owner_window.isMinimized():
                self._dismiss_immediately()
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        if self._app_state_connected:
            app = QApplication.instance()
            if app is not None and hasattr(app, "applicationStateChanged"):
                try:
                    app.applicationStateChanged.disconnect(self._on_application_state_changed)
                except (RuntimeError, TypeError):
                    pass
            self._app_state_connected = False
        if self._owner_window is not None:
            try:
                self._owner_window.removeEventFilter(self)
            except RuntimeError:
                pass
        super().closeEvent(event)

    def _display(self):
        parent_widget = self._owner_window or self.parent() or getattr(self, "_mock_parent", None)
        app = QApplication.instance()
        if isinstance(parent_widget, QWidget):
            if parent_widget.isMinimized():
                self._dismiss_immediately()
                return
            if (
                parent_widget.isVisible()
                and app is not None
                and app.applicationState() != Qt.ApplicationActive
            ):
                self._dismiss_immediately()
                return
        if parent_widget:
            try:
                if isinstance(parent_widget, QWidget):
                    top_left = parent_widget.mapToGlobal(QPoint(0, 0))
                    pw, ph = parent_widget.width(), parent_widget.height()
                else:
                    parent_rect = parent_widget.geometry()
                    top_left = QPoint(parent_rect.x(), parent_rect.y())
                    pw, ph = parent_rect.width(), parent_rect.height()
                self.adjustSize() # Ép Qt tính toán kích thước thực trước khi lấy size
                toast_size = self.size()
                
                # [FIX] Dời vị trí sang Góc Dưới - Bên Phải (Cách lề phải 24px)
                x = top_left.x() + pw - toast_size.width() - 24
                # [FIX] Nâng lên 140px để nhảy vọt qua toàn bộ thanh Bottom Control Bar
                y = top_left.y() + ph - toast_size.height() - 140
                
                self.move(x, y)
            except Exception:
                pass
            
        self.show()
        self.anim_in.start()
        self.timer.start(self.duration)

    def show_toast(self_or_first, *args, **kwargs):
        """Hỗ trợ gọi cả dạng instance (toast.show_toast()) lẫn class/helper (Toast.show_toast(parent, msg))."""
        if isinstance(self_or_first, Toast):
            self_or_first._display()
            return self_or_first
        if self_or_first is Toast:
            parent = args[0] if len(args) > 0 else kwargs.get("parent")
            message = args[1] if len(args) > 1 else kwargs.get("message", "")
        else:
            parent = self_or_first
            message = args[0] if len(args) > 0 else kwargs.get("message", "")
        duration = kwargs.get("duration", 3000)
        duration_ms = kwargs.get("duration_ms")
        dur = duration_ms if duration_ms is not None else duration
        toast = Toast(parent, message, "info", dur)
        toast._display()
        return toast

    def fade_out(self):
        self.timer.stop()
        self.anim_out.start()
        
    @classmethod
    def show_success(cls, parent, message, duration=3000, duration_ms=None):
        dur = duration_ms if duration_ms is not None else duration
        toast = cls(parent, message, "success", dur)
        toast._display()
        return toast

    @classmethod
    def show_error(cls, parent, message, duration=4000, duration_ms=None):
        dur = duration_ms if duration_ms is not None else duration
        toast = cls(parent, message, "error", dur)
        toast._display()
        return toast

    @classmethod
    def show_warning(cls, parent, message, duration=3000, duration_ms=None):
        dur = duration_ms if duration_ms is not None else duration
        toast = cls(parent, message, "warning", dur)
        toast._display()
        return toast

    @classmethod
    def show_info(cls, parent, message, duration=3000, duration_ms=None):
        dur = duration_ms if duration_ms is not None else duration
        toast = cls(parent, message, "info", dur)
        toast._display()
        return toast