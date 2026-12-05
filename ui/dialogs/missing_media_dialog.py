# -*- coding: utf-8 -*-
import os
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFrame,
    QFileDialog,
)
from ui.widgets.icons import get_icon


class MissingMediaDialog(QDialog):
    """Hộp thoại Khôi phục Liên kết Video (Relink Missing Media)

    Cho phép người dùng:
    1. Chọn lại đường dẫn video mới (Relink / Browse)
    2. Dùng video đã tự động phát hiện ở thư mục lân cận (Use Suggested)
    3. Mở dự án ở chế độ không có video (Subtitle / CAT Studio Only)
    4. Hủy bỏ (Cancel)
    """

    def __init__(
        self,
        project_name: str = "",
        missing_path: str = "",
        suggested_path: str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.project_name = project_name
        self.missing_path = missing_path
        self.suggested_path = suggested_path
        self.result_action = "CANCEL"  # "RELINK", "OPEN_WITHOUT_VIDEO", "CANCEL"
        self.selected_video_path: str | None = None

        self.setWindowTitle("Khôi phục Liên kết Video - AI Subtitle Suite")
        self.setMinimumWidth(560)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self._setup_ui()

    def _setup_ui(self):
        from ui.theme import Theme
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {Theme.BG_APP};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 10px;
            }}
            QLabel {{
                color: {Theme.TEXT_PRIMARY};
                font-family: {Theme.FONT_FAMILY};
            }}
            QFrame.card {{
                background-color: {Theme.SURFACE};
                border: 1px solid {Theme.BORDER};
                border-radius: 8px;
                padding: 12px;
            }}
            QPushButton {{
                font-family: {Theme.FONT_FAMILY};
                font-size: 13px;
                font-weight: 500;
                padding: 8px 16px;
                border-radius: 8px;
            }}
            QPushButton#btn_primary {{
                background-color: {Theme.PRIMARY_PURPLE};
                color: #FFFFFF;
                border: none;
                font-weight: 600;
            }}
            QPushButton#btn_primary:hover {{
                background-color: {Theme.PRIMARY_HOVER};
            }}
            QPushButton#btn_suggested {{
                background-color: rgba(16, 185, 129, 0.16);
                color: {Theme.SUCCESS};
                border: 1px solid {Theme.SUCCESS};
                font-weight: 600;
            }}
            QPushButton#btn_suggested:hover {{
                background-color: {Theme.SUCCESS};
                color: {Theme.BG_APP};
            }}
            QPushButton#btn_secondary {{
                background-color: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
            }}
            QPushButton#btn_secondary:hover {{
                background-color: {Theme.SURFACE_SOFT};
                border-color: {Theme.CYAN};
            }}
            QPushButton#btn_ghost {{
                background-color: transparent;
                color: {Theme.TEXT_SECONDARY};
                border: 1px solid {Theme.BORDER};
            }}
            QPushButton#btn_ghost:hover {{
                background-color: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(16)

        # Header
        header_layout = QHBoxLayout()
        header_layout.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(get_icon("alert-triangle", Theme.WARNING, 30).pixmap(QSize(30, 30)))
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(Qt.AlignCenter)
        header_layout.addWidget(icon_lbl)

        title_layout = QVBoxLayout()
        title_layout.setSpacing(4)
        title_lbl = QLabel("Không tìm thấy Video gốc của Dự án")
        title_lbl.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {Theme.TEXT_PRIMARY};")
        title_layout.addWidget(title_lbl)

        proj_desc = f"Dự án: <b style='color: {Theme.CYAN};'>{self.project_name or 'Dự án'}</b>"
        proj_lbl = QLabel(proj_desc)
        proj_lbl.setStyleSheet(f"font-size: 13px; color: {Theme.TEXT_SECONDARY};")
        title_layout.addWidget(proj_lbl)
        header_layout.addLayout(title_layout, stretch=1)
        layout.addLayout(header_layout)

        # Missing path card (scoped to QFrame#missing_path_card so child labels do NOT inherit borders)
        missing_card = QFrame()
        missing_card.setObjectName("missing_path_card")
        missing_card.setStyleSheet(
            f"QFrame#missing_path_card {{ background-color: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.DANGER}; border-radius: 8px; }}"
        )
        missing_card_layout = QVBoxLayout(missing_card)
        missing_card_layout.setContentsMargins(14, 10, 14, 10)
        missing_card_layout.setSpacing(4)

        missing_title = QLabel("Đường dẫn ban đầu (Không tìm thấy):")
        missing_title.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {Theme.DANGER}; border: none; background: transparent;")
        missing_card_layout.addWidget(missing_title)

        path_lbl = QLabel(self.missing_path)
        path_lbl.setWordWrap(True)
        path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_lbl.setStyleSheet(f"font-size: 12px; color: {Theme.TEXT_PRIMARY}; font-family: {Theme.FONT_MONO}; border: none; background: transparent;")
        missing_card_layout.addWidget(path_lbl)
        layout.addWidget(missing_card)

        # Suggested Candidate Card (if available)
        if self.suggested_path:
            suggested_card = QFrame()
            suggested_card.setObjectName("suggested_path_card")
            suggested_card.setStyleSheet(
                f"QFrame#suggested_path_card {{ background-color: rgba(16, 185, 129, 0.10); "
                f"border: 1px solid {Theme.SUCCESS}; border-radius: 8px; }}"
            )
            sugg_layout = QVBoxLayout(suggested_card)
            sugg_layout.setContentsMargins(14, 10, 14, 10)
            sugg_layout.setSpacing(6)

            sugg_title = QLabel("Tự động tìm thấy tệp video cùng tên ở thư mục lân cận:")
            sugg_title.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {Theme.SUCCESS}; border: none; background: transparent;")
            sugg_layout.addWidget(sugg_title)

            sugg_path_lbl = QLabel(self.suggested_path)
            sugg_path_lbl.setWordWrap(True)
            sugg_path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            sugg_path_lbl.setStyleSheet(f"font-size: 12px; color: {Theme.TEXT_PRIMARY}; font-family: {Theme.FONT_MONO}; border: none; background: transparent;")
            sugg_layout.addWidget(sugg_path_lbl)

            self.btn_use_suggested = QPushButton(" Sử dụng Video này và Mở Dự Án")
            self.btn_use_suggested.setObjectName("btn_suggested")
            self.btn_use_suggested.setIcon(get_icon("zap", Theme.SUCCESS, 15))
            self.btn_use_suggested.setIconSize(QSize(15, 15))
            self.btn_use_suggested.setCursor(Qt.PointingHandCursor)
            self.btn_use_suggested.clicked.connect(self._on_use_suggested_clicked)
            sugg_layout.addWidget(self.btn_use_suggested)

            layout.addWidget(suggested_card)

        # Description / Options
        opt_lbl = QLabel(
            "Tệp video có thể đã bị di chuyển hoặc đổi tên. Hãy chọn cách xử lý bên dưới:"
        )
        opt_lbl.setStyleSheet(f"font-size: 12px; color: {Theme.TEXT_SECONDARY};")
        layout.addWidget(opt_lbl)

        # Action Buttons Layout
        btn_layout = QVBoxLayout()
        btn_layout.setSpacing(8)

        # Primary browse
        self.btn_browse = QPushButton(" Chọn Lại Đường Dẫn Video Mới (Relink Media)...")
        self.btn_browse.setObjectName("btn_primary")
        self.btn_browse.setIcon(get_icon("folder-open", "#FFFFFF", 15))
        self.btn_browse.setIconSize(QSize(15, 15))
        self.btn_browse.setFixedHeight(36)
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.clicked.connect(self._on_browse_clicked)
        btn_layout.addWidget(self.btn_browse)

        # Secondary open without video
        self.btn_open_no_video = QPushButton(" Mở Không Cần Video (Chỉ Sửa Phụ Đề && Dịch Thuật)")
        self.btn_open_no_video.setObjectName("btn_secondary")
        self.btn_open_no_video.setIcon(get_icon("file-text", Theme.TEXT_SECONDARY, 15))
        self.btn_open_no_video.setIconSize(QSize(15, 15))
        self.btn_open_no_video.setFixedHeight(34)
        self.btn_open_no_video.setCursor(Qt.PointingHandCursor)
        self.btn_open_no_video.clicked.connect(self._on_open_no_video_clicked)
        btn_layout.addWidget(self.btn_open_no_video)

        # Cancel
        self.btn_cancel = QPushButton(" Hủy Bỏ (Không Mở Dự Án)")
        self.btn_cancel.setObjectName("btn_ghost")
        self.btn_cancel.setIcon(get_icon("x-circle", Theme.TEXT_SECONDARY, 15))
        self.btn_cancel.setIconSize(QSize(15, 15))
        self.btn_cancel.setFixedHeight(32)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_layout.addWidget(self.btn_cancel)

        layout.addLayout(btn_layout)

    def _on_use_suggested_clicked(self):
        self.result_action = "RELINK"
        self.selected_video_path = self.suggested_path
        self.accept()

    def _on_browse_clicked(self):
        initial_dir = os.path.dirname(self.missing_path) if self.missing_path else ""
        if not os.path.exists(initial_dir):
            initial_dir = ""

        filter_str = "Video Files (*.mp4 *.mkv *.avi *.mov *.flv *.webm *.ts *.wmv);;All Files (*.*)"
        new_path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file Video mới cho dự án",
            initial_dir,
            filter_str,
        )
        if new_path:
            self.result_action = "RELINK"
            self.selected_video_path = os.path.normpath(new_path)
            self.accept()

    def _on_open_no_video_clicked(self):
        self.result_action = "OPEN_WITHOUT_VIDEO"
        self.selected_video_path = None
        self.accept()

    def _on_cancel_clicked(self):
        self.result_action = "CANCEL"
        self.selected_video_path = None
        self.reject()
