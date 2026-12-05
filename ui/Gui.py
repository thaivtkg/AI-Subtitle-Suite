import copy
import os
import re
import sys
import subprocess
import threading
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.project.artifact_store import ArtifactStore
from core.app_context import StartupContext
from core.debug_logging import DebugConfig, debug_log
from core.media.media_import_service import MediaImportService
from core.media.batch_cleanup_helper import (
    collect_batch_companion_files,
    move_files_to_recycle_bin,
)
from core.project.source_fingerprint import generate_source_info
from core.queue_manager import QueueManager
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.autosave_coordinator import AutosaveCoordinator
from core.project.canonical_save_coordinator import CanonicalSaveCoordinator
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryContext, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker
from core.runtime.runtime_paths import RuntimePaths
from core.runtime.single_instance_guard import IpcAction, IpcRequest
from core.project.project_service import ProjectService
from core.project.workspace_service import WorkspaceService
from core.subtitle.global_undo_manager import GlobalUndoManager
from ui.widgets.icons import get_icon
from core.subtitle.selection_controller import SubtitleSelectionController
from core.subtitle_placement import SubtitlePlacementState
from core.asr.subtitle_generation_request import (
    SubtitleGenerationRequest,
)
from core.asr.timing_batch_service import TimingBatchService
from core.guidance.catalog import TourCatalog
from core.guidance.environment import TourEnvironment
from core.guidance.progress_store import TourProgressStore
from core.guidance.tour_engine import TourEngine
from core.video_metadata import MetadataWorker
from ui.player.video_player import VideoPlayerWidget
from ui.player.pip_player import PiPPlayerWindow, PiPWorkspacePlaceholderWidget
from ui.widgets.animation_types import SubtitleAppearMode, SubtitleDisappearMode
from ui.widgets.subtitle_animation_controller import SubtitleTextEffect
from ui.widgets.animated_stack import AnimatedStack
from ui.dialogs.media_import_dialog import MediaImportDialog
from ui.dialogs.new_project_dialog import NewProjectDialog
from ui.dialogs.recovery_center_dialog import RecoveryCenterDialog
from ui.pages.dashboard_page import DashboardPage
from ui.activity_log import ActivityLogView
from ui.pages.draft_center_page import DraftCenterPage
from ui.pages.export_center_page import ExportCenterPage
from ui.pages.subtitle_review_page import SubtitleReviewPage
from core.media.playback_coordinator import PlaybackMode, SharedPlaybackCoordinator
from core.review.playlist_controller import ReviewPlaylistController
from core.review.review_state import (
    ReviewActivation,
    ReviewSessionState,
    ReviewStateStore,
    compute_segment_audio_hash,
    compute_segment_content_hash,
    compute_segment_visual_hash,
)
from ui.guidance.first_run_banner import FirstRunBanner
from ui.guidance.first_run_controller import FirstRunController
from ui.guidance.shortcut_provider import RuntimeShortcutProvider
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.dialog_observer import DialogLifecycleObserver
from ui.guidance.interaction_observer import InteractionObserverAdapter
from ui.guidance.navigation_adapter import MainWindowRouter, NavigationAdapter
from ui.guidance.spotlight_layer import SpotlightLayerAdapter
from ui.pages.settings_page import SettingsCenterPage
from ui.project_status import format_project_status
from ui.queue_widget import QueueWidget
from ui.SubEditor import SubtitleEditorWidget
from ui.subtitle_generation_panel import SubtitleGenerationPanel
from ui.subtitle_inspector_panel import SubtitleInspectorPanel
from core.subtitle.hydration import hydrate_original_text

from ui.theme import Theme
from ui.toast import Toast
from core.runtime.settings_utils import load_settings, save_settings
from core.media.TaskQueue import HardsubWorker


class StreamRedirector(QObject):
    text_written = Signal(str)
    
    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def write(self, text):
        if text.strip():
            self.text_written.emit(text.strip())

    def flush(self):
        pass


class _QtScheduler:
    def __init__(self, parent):
        self.parent = parent

    def call_later(self, delay_ms, callback):
        timer = QTimer(self.parent)
        timer.setSingleShot(True)

        def fire():
            try:
                callback()
            finally:
                timer.deleteLater()

        timer.timeout.connect(fire)
        timer.start(delay_ms)
        return timer

    @staticmethod
    def cancel(timer):
        try:
            timer.stop()
            timer.deleteLater()
        except (RuntimeError, AttributeError):
            pass


from PySide6.QtGui import QPainter, QColor
from PySide6.QtCore import Qt

class DrawerSurface(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        # We need a layout
        self.main_layout = QHBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        
        # Add a soft neutral shadow effect so it docks and floats nicely
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setColor(QColor(0, 0, 0, 100))
        shadow.setOffset(0, 4)
        self.setGraphicsEffect(shadow)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        rect = self.rect()
        
        # Create rounded path for all corners
        from PySide6.QtGui import QPainterPath, QPen
        path = QPainterPath()
        radius = 12
        path.addRoundedRect(rect, radius, radius)
        
        painter.setClipPath(path)
        
        # Draw background using Liquid physics SharedBackdropCache if possible
        try:
            from ui.widgets.liquid_materials import SharedBackdropCache
            cache = SharedBackdropCache.get_instance()
            if cache and cache.is_ready():
                bg_img = cache.crop_for(self, rect)
                if bg_img and not bg_img.isNull():
                    painter.drawPixmap(rect, bg_img)
        except Exception:
            pass
            
        # Draw tint: Obsidian Pro DAW neutral charcoal
        painter.fillPath(path, QColor(20, 22, 27, 245))
        
        # Draw 1px hairline border (#343A49)
        painter.setClipping(False)
        pen = QPen(QColor(52, 58, 73, 220))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawPath(path)

class OverlayHost(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NoSystemBackground, False)
        
        self.drawer_surface = DrawerSurface(self)
        self.drawer_surface.raise_()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        # Dimming scrim
        painter.fillRect(self.rect(), QColor(0, 0, 0, 100))

    def mousePressEvent(self, event):
        # Only close if clicked outside the drawer surface
        if not self.drawer_surface.geometry().contains(event.position().toPoint()):
            if hasattr(self.parent(), '_toggle_ai_drawer'):
                self.parent()._toggle_ai_drawer()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep surface size exactly constant
        margin = 16
        w = 620
        h = self.height() - margin * 2
        self.drawer_surface.resize(w, h)

class MainWindow(QMainWindow):
    # [FIX MẠNG] Khai báo Signal giao tiếp xuyên luồng (Cross-thread) an toàn
    waveform_ready_signal = Signal(str, int, object)
    waveform_debug_signal = Signal(str)
    _DEBUG_CATEGORY_CONTROLS = (
        ("recovery", "chk_debug_recovery"),
        ("canonical_save", "chk_debug_canonical_save"),
        ("project_switch", "chk_debug_project_switch"),
        ("project_status", "chk_debug_project_status"),
        ("waveform", "chk_debug_waveform"),
        ("artifact_sync", "chk_debug_artifact_sync"),
    )

    def __init__(self, revision_tracker=None, recovery_manager=None, undo_manager=None,
                 parent=None, project_service=None, media_import_service=None,
                 startup_context=None):
        super().__init__(parent)
        self.startup_context = startup_context
        self._debug_config = DebugConfig()
        self._last_debug_project_status_state = False
        self._manual_mark_in_ms: int | None = None
        self.scan_worker = None
        self._batch_scan_worker = None
        self._audio_export_worker = None
        self._last_audio_export_dir = ""
        self._pending_batch_cleanup_jobs: list[dict] = []
        self._batch_cleanup_timer = QTimer(self)
        self._batch_cleanup_timer.setInterval(1000)
        self._batch_cleanup_timer.timeout.connect(self._on_batch_cleanup_tick)

        # Lắng nghe Signal vẽ sóng âm từ luồng phụ gửi lên
        self.waveform_ready_signal.connect(self._on_waveform_ready_slot)
        self.waveform_debug_signal.connect(self._on_waveform_debug_message)

        # --- KHỞI TẠO HỆ THỐNG PROJECT (SPRINT 7) ---
        self.artifact_store = ArtifactStore()
        self.undo_manager = undo_manager or GlobalUndoManager(self)
        self.global_undo_manager = self.undo_manager
        if hasattr(self.undo_manager, "undo_stack") and hasattr(
            self.undo_manager.undo_stack, "indexChanged"
        ):
            self.undo_manager.undo_stack.indexChanged.connect(
                self._on_undo_index_changed_for_cleanup
            )
        self.revision_tracker = revision_tracker or RevisionTracker(self.undo_manager, self)
        self.project_service = project_service or ProjectService(self.artifact_store)
        if project_service is not None:
            self.artifact_store = getattr(project_service, "artifact_store", self.artifact_store)
        self.project_service.revision_tracker = self.revision_tracker
        self.media_import_service = media_import_service or MediaImportService()
        self.recovery_manager = recovery_manager or RecoveryManager(
            RuntimePaths.get_recovery_sessions_dir(),
            RuntimePaths.get_recovery_quarantine_dir(),
            self.revision_tracker,
            AtomicSnapshotStore(),
            RecoveryValidator(),
            self,
        )
        self.workspace_service = WorkspaceService(self, self.project_service)
        self.output_dir = ""
        self.revision_tracker.dirty_changed.connect(self._update_window_title_dirty_marker)
        self.revision_tracker.clean_point_reached.connect(
            self.recovery_manager.invalidate_snapshot_at_clean_point
        )
        self._autosave_generation = 0
        self._autosave_scheduler = _QtScheduler(self)
        self.autosave_coordinator = AutosaveCoordinator(
            revision_tracker=self.revision_tracker,
            session_provider=self._autosave_session_identity,
            snapshot_provider=self.capture_recovery_working_state,
            persist_snapshot=self.recovery_manager.write_snapshot,
            scheduler=self._autosave_scheduler,
            activity_logger=self._log_autosave_event,
        )
        self.autosave_coordinator.start()
        settings = load_settings()
        self.canonical_save_coordinator = CanonicalSaveCoordinator(
            revision_tracker=self.revision_tracker,
            save_current_project=self._save_current_project,
            scheduler=self._autosave_scheduler,
            active_project_provider=lambda: self.project_service.current_project,
            delay_ms=settings.get("canonical_auto_save_delay_ms", 1000),
            enabled=settings.get("canonical_auto_save_enabled", True),
        )
        self.canonical_save_coordinator.start()
        self.selection_controller = SubtitleSelectionController(self)
        self._pending_translation_indices: list[int] = []

        # --- [SPRINT 9] ROBUST SUBTITLE GENERATION ---
        from core.asr.faster_whisper_service import FasterWhisperService
        from core.asr.generation_service import (
            SubtitleGenerationService,
        )
        self.subtitle_whisper_service = FasterWhisperService()
        self.subtitle_generation_service = SubtitleGenerationService(
            self.subtitle_whisper_service, self.project_service
        )
        self.subtitle_generation_service.range_segments_provider = self._current_range_segments
        self.subtitle_generation_service.on_batch_complete = self._on_generation_batch_sync
        self.timing_service = TimingBatchService(
            self.project_service, history_service=self.subtitle_generation_service
        )

        # Phím tắt Dự án (Gắn cờ ApplicationShortcut để chống mất Focus)
        self.shortcut_new = QShortcut(QKeySequence("Ctrl+N"), self)
        self.shortcut_new.setContext(Qt.ApplicationShortcut)
        self.shortcut_new.activated.connect(self.action_new_project)

        self.action_new_from_url = QAction("New from URL...", self)
        self.action_new_from_url.triggered.connect(self._on_new_from_url)
        self.action_add_url_to_queue = QAction("Add URL to Queue...", self)
        self.action_add_url_to_queue.triggered.connect(self._on_add_url_to_queue)
        
        self.shortcut_open = QShortcut(QKeySequence("Ctrl+O"), self)
        self.shortcut_open.setContext(Qt.ApplicationShortcut)
        self.shortcut_open.activated.connect(self.action_open_project)

        self.shortcut_save = QShortcut(QKeySequence("Ctrl+S"), self)
        self.shortcut_save.setContext(Qt.ApplicationShortcut)
        self.shortcut_save.activated.connect(self.action_save_project)
        self.shortcut_export = QShortcut(QKeySequence("Ctrl+Shift+E"), self)
        self.shortcut_export.setContext(Qt.ApplicationShortcut)
        self.shortcut_export.activated.connect(self._trigger_export_softsub)

        self.setWindowTitle("AI Subtitle Suite")
        
        self.setMinimumSize(1280, 720)
        self.resize(1366, 768)
        self.setDockOptions(
            QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks
        )
        self.setCorner(Qt.BottomRightCorner, Qt.RightDockWidgetArea)
        self.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)
        self.center_on_screen()
        screen = QApplication.primaryScreen().availableGeometry() if QApplication.primaryScreen() else QRect(0, 0, 1920, 1080)
        norm_w, norm_h = 1366, 768
        norm_x = max(0, (screen.width() - norm_w) // 2)
        norm_y = max(0, (screen.height() - norm_h) // 2)
        self._normal_geometry = QRect(norm_x, norm_y, norm_w, norm_h)
        self.setStyleSheet(Theme.get_global_stylesheet())
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.old_pos = QPoint()
        self._is_dragging = False

        self.queue_mgr = QueueManager()
        self._queue_project_dirs = {}
        self.queue_mgr.queue_updated.connect(self.on_queue_updated)
        self.queue_mgr.active_changed.connect(
            lambda item_key: self.queue_ui.sync_with_manager(self.queue_mgr.get_items(), item_key) if hasattr(self, 'queue_ui') else None
        )
        self.queue_mgr.item_removed.connect(self.on_queue_item_removed_handler)
        self.setAcceptDrops(True)

        root_widget = QWidget()
        root_widget.setMinimumSize(800, 300)
        root_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCentralWidget(root_widget)
        root_layout = QHBoxLayout(root_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ========================================================
        # 1. SIDEBAR NAVIGATION (ACTIVITY BAR - 64px)
        # ========================================================
        self.sidebar_dock = QDockWidget("Sidebar", self)
        self.sidebar_dock.setObjectName("SidebarDock")
        self.sidebar_dock.setAllowedAreas(Qt.LeftDockWidgetArea)
        self.sidebar_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.sidebar_dock.setTitleBarWidget(QWidget())

        self.sidebar = QFrame()
        self.sidebar.setObjectName("SidebarFrame")
        self.sidebar.setFixedWidth(64)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(0, 12, 0, 12)
        sidebar_layout.setSpacing(6)
        sidebar_layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        # 1. Brand Logo (Clean Monochrome Studio Icon)
        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignCenter)
        logo_lbl.setFixedSize(48, 36)
        logo_lbl.setPixmap(get_icon("waveform", Theme.CYAN, 20).pixmap(20, 20))
        logo_lbl.setProperty("class", "Accent")
        sidebar_layout.addWidget(logo_lbl, alignment=Qt.AlignHCenter)
        sidebar_layout.addSpacing(6)

        # 2. Primary Project Action (New Project icon-only button)
        self.btn_new_project = QPushButton()
        self.btn_new_project.setObjectName("btn_new_project")
        self.btn_new_project.setFixedSize(48, 44)
        self.btn_new_project.setIcon(get_icon("plus", "#FFFFFF", 18))
        self.btn_new_project.setIconSize(QSize(18, 18))
        self.btn_new_project.setToolTip("Tạo Dự Án Mới")
        self.btn_new_project.setCursor(Qt.PointingHandCursor)
        self.btn_new_project.setProperty("variant", "primary")
        self.btn_new_project.clicked.connect(self.action_new_project)
        sidebar_layout.addWidget(self.btn_new_project, alignment=Qt.AlignHCenter)
        sidebar_layout.addSpacing(10)

        # 3. Liquid Navigation (Activity Bar - Liquid Glass Spring Physics)
        from ui.liquid_nav import LiquidNavWidget
        self.liquid_nav = LiquidNavWidget(self.sidebar)
        self.liquid_nav.tab_changed.connect(self.switch_page)
        sidebar_layout.addWidget(self.liquid_nav, stretch=1, alignment=Qt.AlignHCenter)
        self.nav_btns = self.liquid_nav.btn_map

        self.sidebar_scroll = self.sidebar  # Retain attribute for backward test compatibility
        self.sidebar_dock.setWidget(self.sidebar)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.sidebar_dock)

        # ========================================================
        # 2. RIGHT WORKSPACE AREA
        # ========================================================
        right_area = QWidget()
        right_area.setObjectName("RightArea")
        right_layout = QVBoxLayout(right_area)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.topbar = topbar = QFrame()
        topbar.setObjectName("TopbarFrame")
        topbar.setFixedHeight(42)
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(14, 0, 10, 0)
        topbar_layout.setSpacing(8)

        self.lbl_page_title = QLabel("Dashboard")
        self.lbl_page_title.setProperty("class", "SectionTitle")
        topbar_layout.addWidget(self.lbl_page_title)
        topbar_layout.addSpacing(8)

        # Project Menu Dropdown
        self.btn_project_menu = QPushButton("Dự án")
        self.btn_project_menu.setObjectName("btn_project_menu")
        self.btn_project_menu.setFixedHeight(28)
        self.btn_project_menu.setIcon(get_icon("folder", Theme.TEXT_SECONDARY, 16))
        self.btn_project_menu.setIconSize(QSize(16, 16))
        self.btn_project_menu.setProperty("variant", "secondary")
        self.btn_project_menu.setCursor(Qt.PointingHandCursor)
        project_menu = QMenu(self.btn_project_menu)
        project_menu.setObjectName("ProjectMenu")
        act_new_proj = project_menu.addAction("Tạo dự án mới", self.action_new_project)
        act_new_proj.setIcon(get_icon("file-plus", Theme.TEXT_SECONDARY, 16))
        self.action_quick_folder_project = project_menu.addAction("Tạo dự án từ thư mục...", self._action_quick_folder_project)
        self.action_quick_folder_project.setIcon(get_icon("folder-plus", Theme.TEXT_SECONDARY, 16))
        act_open_proj = project_menu.addAction("Mở dự án...", self.action_open_project)
        act_open_proj.setIcon(get_icon("folder-open", Theme.TEXT_SECONDARY, 16))
        self.menu_recent = project_menu.addMenu("Mở dự án gần đây")
        self.menu_recent.setIcon(get_icon("history", Theme.TEXT_SECONDARY, 16))
        act_save_proj = project_menu.addAction("Lưu dự án", self.action_save_project)
        act_save_proj.setIcon(get_icon("save", Theme.TEXT_SECONDARY, 16))
        self.action_relink_video = project_menu.addAction("Đổi / Định vị lại video dự án...", self._action_relink_video)
        self.action_relink_video.setIcon(get_icon("refresh", Theme.TEXT_SECONDARY, 16))
        self.action_relink_video.setToolTip(
            "Thay thế hoặc định vị lại file video cho dự án đang mở (dùng khi video bị hỏng/corrupted hoặc đổi sang bản khác)"
        )
        self.action_manage_drafts = project_menu.addAction(
            "Quản lý Draft...", lambda: self.switch_page(4)
        )
        self.action_manage_drafts.setIcon(get_icon("archive", Theme.TEXT_SECONDARY, 16))
        project_menu.addSeparator()
        act_url = project_menu.addAction("Nhập từ URL...", self._on_new_from_url)
        act_url.setIcon(get_icon("globe", Theme.TEXT_SECONDARY, 16))
        act_q_url = project_menu.addAction("Thêm URL vào hàng đợi...", self._on_add_url_to_queue)
        act_q_url.setIcon(get_icon("plus", Theme.TEXT_SECONDARY, 16))
        act_clr_q = project_menu.addAction("Xóa danh sách hàng đợi", self.clear_files)
        act_clr_q.setIcon(get_icon("trash", Theme.TEXT_SECONDARY, 16))
        project_menu.aboutToShow.connect(self._refresh_recent_projects_menu)
        self.btn_project_menu.setMenu(project_menu)
        topbar_layout.addWidget(self.btn_project_menu)

        # Tools Menu Dropdown
        self.btn_tools_menu = QPushButton("Công cụ")
        self.btn_tools_menu.setObjectName("btn_tools_menu")
        self.btn_tools_menu.setFixedHeight(28)
        self.btn_tools_menu.setIcon(get_icon("tools", Theme.TEXT_SECONDARY, 16))
        self.btn_tools_menu.setIconSize(QSize(16, 16))
        self.btn_tools_menu.setProperty("variant", "secondary")
        self.btn_tools_menu.setCursor(Qt.PointingHandCursor)
        tools_menu = QMenu(self.btn_tools_menu)
        tools_menu.setObjectName("ToolsMenu")
        act_mm = tools_menu.addAction("Model Manager", self.action_open_model_manager)
        act_mm.setIcon(get_icon("box", Theme.TEXT_SECONDARY, 16))
        tools_menu.addSeparator()
        act_ts = tools_menu.addAction("Đồng bộ Timing... (Ctrl+Shift+T)", self._action_open_timing_sync_dialog)
        act_ts.setIcon(get_icon("sliders", Theme.TEXT_SECONDARY, 16))
        act_rp = tools_menu.addAction("Dịch từ câu đang chọn → Kim (Ctrl+Shift+J)", self._action_ripple_shift_to_playhead)
        act_rp.setIcon(get_icon("play", Theme.TEXT_SECONDARY, 16))
        tools_menu.addSeparator()
        act_rc = tools_menu.addAction("Recovery Center", self.open_recovery_center)
        act_rc.setIcon(get_icon("shield", Theme.TEXT_SECONDARY, 16))
        act_hk = tools_menu.addAction("Bảng phím tắt (F1)", self.action_show_hotkeys)
        act_hk.setIcon(get_icon("keyboard", Theme.TEXT_SECONDARY, 16))
        self.btn_tools_menu.setMenu(tools_menu)
        topbar_layout.addWidget(self.btn_tools_menu)

        self.btn_hotkeys = QPushButton("Phím tắt")
        self.btn_hotkeys.setObjectName("btn_hotkeys")
        self.btn_hotkeys.setFixedHeight(28)
        self.btn_hotkeys.setIcon(get_icon("keyboard", Theme.TEXT_SECONDARY, 16))
        self.btn_hotkeys.setIconSize(QSize(16, 16))
        self.btn_hotkeys.setProperty("variant", "secondary")
        self.btn_hotkeys.setCursor(Qt.PointingHandCursor)
        self.btn_hotkeys.setToolTip("Bảng tra cứu phím tắt nhanh (F1)")
        self.btn_hotkeys.clicked.connect(self.action_show_hotkeys)
        topbar_layout.addWidget(self.btn_hotkeys)

        self.btn_ai_drawer = QPushButton("Bảng Tạo Sub", self)
        self.btn_ai_drawer.setObjectName("btn_ai_drawer")
        self.btn_ai_drawer.setFixedHeight(28)
        self.btn_ai_drawer.setIcon(get_icon("sparkles", "#FFFFFF", 15))
        self.btn_ai_drawer.setIconSize(QSize(15, 15))
        self.btn_ai_drawer.setCursor(Qt.PointingHandCursor)
        self.btn_ai_drawer.setToolTip("Mở/Đóng Bảng Tạo Phụ Đề & Cấu Hình ASR/VAD")
        self.btn_ai_drawer.setStyleSheet(f"""
            QPushButton#btn_ai_drawer {{
                background: {Theme.PRIMARY_PURPLE};
                color: #FFFFFF;
                font-weight: 600;
                font-size: 11px;
                border-radius: 8px;
                padding: 0 10px;
                border: none;
            }}
            QPushButton#btn_ai_drawer:hover {{
                background: {Theme.PRIMARY_HOVER};
            }}
            QPushButton#btn_ai_drawer:pressed {{
                background: {Theme.PRIMARY_PRESSED};
            }}
        """)
        self.btn_ai_drawer.clicked.connect(self._toggle_ai_drawer)
        topbar_layout.addWidget(self.btn_ai_drawer)

        # Direct Recovery Center Button (Preserves test_UI10 contract)
        self.btn_recovery_center = QPushButton("Recovery Center", self)
        self.btn_recovery_center.setObjectName("btn_recovery_center")
        self.btn_recovery_center.setIcon(get_icon("shield", Theme.TEXT_SECONDARY, 16))
        self.btn_recovery_center.clicked.connect(self.open_recovery_center)
        self.btn_recovery_center.hide()

        # Auto-Save status indicator (ẩn dấu tick khỏi top bar theo yêu cầu, trạng thái lưu đã hiển thị ở lbl_project_status)
        self.canonical_save_status_label = QLabel(self)
        self.canonical_save_status_label.setObjectName("canonical_save_status_label")
        self.canonical_save_status_label.hide()

        # Banners hiển thị Model & Cấu hình ASR/VAD đang dùng (chỉ hiện trong tab Studio Workspace)
        self.btn_workspace_model_banner = QPushButton("Model: —", self)
        self.btn_workspace_model_banner.setObjectName("btn_workspace_model_banner")
        self.btn_workspace_model_banner.setFixedHeight(26)
        self.btn_workspace_model_banner.setCursor(Qt.PointingHandCursor)
        self.btn_workspace_model_banner.setStyleSheet(f"""
            QPushButton#btn_workspace_model_banner {{
                background: {Theme.SURFACE_ELEVATED};
                color: {Theme.CYAN};
                border: 1px solid rgba(56, 189, 248, 0.35);
                border-radius: 6px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#btn_workspace_model_banner:hover {{
                background: rgba(56, 189, 248, 0.14);
                border-color: {Theme.CYAN};
                color: {Theme.TEXT_PRIMARY};
            }}
        """)
        self.btn_workspace_model_banner.clicked.connect(self._open_model_config_dialog)
        self.btn_workspace_model_banner.hide()
        topbar_layout.addWidget(self.btn_workspace_model_banner)

        self.btn_workspace_vad_banner = QPushButton("VAD: Standard", self)
        self.btn_workspace_vad_banner.setObjectName("btn_workspace_vad_banner")
        self.btn_workspace_vad_banner.setFixedHeight(26)
        self.btn_workspace_vad_banner.setCursor(Qt.PointingHandCursor)
        self.btn_workspace_vad_banner.setStyleSheet(f"""
            QPushButton#btn_workspace_vad_banner {{
                background: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton#btn_workspace_vad_banner:hover {{
                background: {Theme.SURFACE_SOFT};
                border-color: {Theme.CYAN};
            }}
        """)
        self.btn_workspace_vad_banner.clicked.connect(self._open_asr_vad_config_dialog)
        self.btn_workspace_vad_banner.hide()
        topbar_layout.addWidget(self.btn_workspace_vad_banner)

        topbar_layout.addStretch()

        self.lbl_project_status = QLabel("No Project")
        self.lbl_project_status.setObjectName("lbl_project_status")
        self.lbl_project_status.setMinimumWidth(80)
        self.lbl_project_status.setMaximumWidth(180)
        self.lbl_project_status.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.lbl_project_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_project_status.setProperty("class", "Caption")
        topbar_layout.addWidget(self.lbl_project_status)

        # Dedicated Window Controls container with FIXED width to prevent squishing
        window_controls = QWidget()
        window_controls.setObjectName("WindowControls")
        window_controls_layout = QHBoxLayout(window_controls)
        window_controls_layout.setContentsMargins(0, 0, 0, 0)
        window_controls_layout.setSpacing(4)

        self.btn_minimize = QPushButton("—")
        self.btn_minimize.setToolTip("Thu nhỏ cửa sổ")
        self.btn_minimize.setFixedSize(32, 28)
        self.btn_minimize.setProperty("variant", "window")
        self.btn_minimize.clicked.connect(self.showMinimized)
        window_controls_layout.addWidget(self.btn_minimize)

        self.btn_maximize = QPushButton("🗖")
        self.btn_maximize.setToolTip("Phóng to / Thu nhỏ cửa sổ")
        self.btn_maximize.setFixedSize(32, 28)
        self.btn_maximize.setProperty("variant", "window")
        self.btn_maximize.clicked.connect(self._toggle_maximize)
        window_controls_layout.addWidget(self.btn_maximize)

        self.btn_close = QPushButton("✕")
        self.btn_close.setToolTip("Đóng ứng dụng")
        self.btn_close.setFixedSize(32, 28)
        self.btn_close.setProperty("variant", "window-close")
        self.btn_close.clicked.connect(self.close)
        window_controls_layout.addWidget(self.btn_close)

        window_controls.setFixedWidth(108)
        topbar_layout.addWidget(window_controls)
        right_layout.addWidget(topbar)

        # ========================================================
        # 3. STACKED WIDGET (Sửa lỗi chia sẻ Widget)
        # ========================================================
        self.stack = AnimatedStack()

        # Page 0: Dashboard
        self.page_dashboard = DashboardPage()
        self.page_dashboard.navigate_requested.connect(self.switch_page)
        self.page_dashboard.apply_recommended_config.connect(self._on_apply_recommended_hardware_config)
        self.page_dashboard.open_project_requested.connect(self._open_project_by_path, Qt.QueuedConnection)
        self.page_dashboard.remove_recent_requested.connect(self._on_remove_recent_project)
        self.stack.addWidget(self.page_dashboard)

        # ========================================================
        # PAGE 1: VIDEO WORKSPACE (DAW-STANDARD 3-TIER LAYOUT)
        # ========================================================
        self.page_workspace = QWidget()
        ws_layout = QVBoxLayout(self.page_workspace)
        ws_layout.setContentsMargins(0, 0, 0, 0) # Gỡ viền thừa để tối đa hóa không gian
        ws_layout.setSpacing(0)

        # Splitter dọc: top workspace (Editor + Video) trên Timeline
        self.workspace_vertical_splitter = QSplitter(Qt.Vertical)
        self.work_splitter = self.workspace_vertical_splitter

        # --- TOP WORKSPACE: EDITOR 68% / VIDEO 32% ---
        self.top_horizontal_splitter = QSplitter(Qt.Horizontal)
        self.top_splitter = self.top_horizontal_splitter
        self.sub_editor = SubtitleEditorWidget()
        self.sub_editor.project_service = self.project_service
        self.sub_editor.undo_manager = self.undo_manager
        self.sub_editor.selection_controller = self.selection_controller
        self.selection_controller.selection_changed.connect(self.sub_editor.sync_selection)
        self.selection_controller.selection_changed.connect(self._on_global_selection_changed)
        if hasattr(self.selection_controller, "multi_selection_changed"):
            self.selection_controller.multi_selection_changed.connect(self.sub_editor.sync_multi_selection)
            self.selection_controller.multi_selection_changed.connect(self._on_global_multi_selection_changed)
        self.undo_manager.state_changed.connect(self.sub_editor.render_page)
        self.undo_manager.state_changed.connect(self.sub_editor.update_draft_progress)
        if hasattr(self.sub_editor, "manual_add_requested"):
            self.sub_editor.manual_add_requested.connect(self._on_add_manual_timing_triggered)
        if hasattr(self.sub_editor, "delete_requested"):
            self.sub_editor.delete_requested.connect(self._on_delete_selected_subtitles)
        self.video_player = VideoPlayerWidget()
        self.video_player.setMinimumHeight(200)
        if hasattr(self.video_player, "replace_video_requested"):
            self.video_player.replace_video_requested.connect(self._action_relink_video)
        self.undo_manager.state_changed.connect(self._sync_live_subtitle_on_undo_redo)

        # Khởi tạo PiP Window độc lập & kết nối 2 chiều (FR-07)
        self.pip_window = PiPPlayerWindow()
        self.pip_placeholder = PiPWorkspacePlaceholderWidget()
        self.video_stack = QStackedWidget()
        self.video_stack.addWidget(self.video_player)
        self.video_stack.addWidget(self.pip_placeholder)
        self.pip_placeholder.dock_requested.connect(self.dock_pip_video)
        self._saved_splitter_sizes = None
        self.video_player.pip_requested.connect(self.toggle_pip_video)
        self.pip_window.dock_requested.connect(self.dock_pip_video)
        self.pip_window.play_pause_requested.connect(self._on_pip_play_pause_requested)
        self.pip_window.seek_requested.connect(self._on_pip_seek_requested)

        if hasattr(self.video_player, "video_item") and hasattr(self.video_player.video_item, "videoSink"):
            sink = self.video_player.video_item.videoSink()
            if sink:
                sink.videoFrameChanged.connect(self._on_pip_video_frame_changed)

        if hasattr(self.video_player, "player"):
            self.video_player.player.positionChanged.connect(
                lambda pos: self.pip_window.set_position(pos) if self._is_pip_sync_active() else None
            )
            self.video_player.player.durationChanged.connect(
                lambda dur: self.pip_window.set_duration(dur) if self._is_pip_sync_active() else None
            )
            self.video_player.player.playingChanged.connect(
                lambda playing: self.pip_window.set_playing(playing) if self._is_pip_sync_active() else None
            )
        
        self.workspace_player_host = QWidget()
        self.workspace_player_host.setObjectName("workspace_player_host")
        ws_host_layout = QVBoxLayout(self.workspace_player_host)
        ws_host_layout.setContentsMargins(0, 0, 0, 0)
        ws_host_layout.setSpacing(0)
        ws_host_layout.addWidget(self.video_stack)

        self.workspace_review_lock_placeholder = QFrame()
        self.workspace_review_lock_placeholder.setObjectName("workspace_review_lock_placeholder")
        self.workspace_review_lock_placeholder.setStyleSheet(
            f"QFrame#workspace_review_lock_placeholder {{ background-color: #0B0D12; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        lock_layout = QVBoxLayout(self.workspace_review_lock_placeholder)
        lock_layout.setContentsMargins(20, 20, 20, 20)
        lock_layout.setSpacing(12)
        lock_layout.addStretch()
        self.lbl_ws_review_lock_msg = QLabel("Video đang được sử dụng tại Rà soát phụ đề")
        self.lbl_ws_review_lock_msg.setObjectName("lbl_workspace_review_lock")
        self.lbl_ws_review_lock_msg.setWordWrap(True)
        self.lbl_ws_review_lock_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_ws_review_lock_msg.setStyleSheet(
            "color: #F8FAFC; font-size: 13px; font-weight: 600; background: transparent; border: none;"
        )
        lock_layout.addWidget(self.lbl_ws_review_lock_msg)

        lock_btn_row = QHBoxLayout()
        lock_btn_row.setSpacing(8)
        lock_btn_row.addStretch()
        self.btn_ws_return_review = QPushButton("Quay lại rà soát")
        self.btn_ws_return_review.setObjectName("btn_ws_return_review")
        self.btn_ws_return_review.setProperty("variant", "primary")
        self.btn_ws_return_review.clicked.connect(lambda: self.switch_page(10, animate=False))
        lock_btn_row.addWidget(self.btn_ws_return_review)

        self.btn_ws_reclaim_player = QPushButton("Kết thúc rà soát && nhận lại player")
        self.btn_ws_reclaim_player.setObjectName("btn_ws_reclaim_player")
        self.btn_ws_reclaim_player.setProperty("variant", "secondary")
        self.btn_ws_reclaim_player.clicked.connect(
            lambda: self._end_review_session_and_release_player(return_to_workspace=True)
        )
        lock_btn_row.addWidget(self.btn_ws_reclaim_player)
        lock_btn_row.addStretch()
        lock_layout.addLayout(lock_btn_row)
        lock_layout.addStretch()
        self.workspace_review_lock_placeholder.hide()
        ws_host_layout.addWidget(self.workspace_review_lock_placeholder)

        self.top_horizontal_splitter.addWidget(self.sub_editor)
        self.top_horizontal_splitter.addWidget(self.workspace_player_host)
        self.top_horizontal_splitter.setStretchFactor(0, 6) # Subtitle Editor (60%)
        self.top_horizontal_splitter.setStretchFactor(1, 4) # Video Player (40%)
        
        self.workspace_vertical_splitter.setCollapsible(0, False)
        self.workspace_vertical_splitter.setCollapsible(1, False)
        self.top_horizontal_splitter.setCollapsible(0, False)
        self.top_horizontal_splitter.setCollapsible(1, False)

        self.sub_editor.seek_requested.connect(self._on_workspace_editor_seek_requested)
        if hasattr(self.sub_editor, "send_to_review_requested"):
            self.sub_editor.send_to_review_requested.connect(self._on_send_to_review_requested)
        if hasattr(self.sub_editor, "mark_review_approved_requested"):
            self.sub_editor.mark_review_approved_requested.connect(self._on_workspace_mark_approved_requested)
        self.video_player.sub_controller.subtitle_cleared.connect(self._on_workspace_subtitle_cleared)
        self.video_player.sub_controller.subtitle_changed.connect(
            self._on_playback_subtitle_changed
        )
        self.sub_editor.live_edit_applied.connect(self.video_player.sub_controller.update_live_data)
        self.sub_editor.live_edit_applied.connect(self._on_review_live_segments_changed)
        
        self.sub_editor.segment_scan_requested.connect(self._on_segment_scan_requested)
        if hasattr(self.sub_editor, "force_asr_scan_requested"):
            self.sub_editor.force_asr_scan_requested.connect(self._on_force_asr_scan_requested)
        self.sub_editor.batch_scan_requested.connect(self._on_batch_segment_scan_requested)
        self.sub_editor.segment_focused.connect(lambda s, e: self._on_segment_focused(s, e, auto_play=True))
        self.sub_editor.live_edit_applied.connect(
            lambda *args: self.project_service.mark_dirty()
            if getattr(self, 'project_service', None) and not self.sub_editor.is_rendering
            else None
        )
        self._setup_global_shortcuts()

        self.workspace_vertical_splitter.addWidget(self.top_horizontal_splitter)

        # Live log is hosted in the generation dock tab.
        self.log_box = ActivityLogView(self.page_dashboard.activity_log_model, self)
        self.log_box.setPlaceholderText("Nhật ký trạng thái...")

        # --- [SPRINT 9] RIGHT DOCK: SUBTITLE GENERATION + LIVE LOG ---
        self.generation_panel = SubtitleGenerationPanel(
            self.subtitle_generation_service, self
        )
        self.generation_panel.timing_start_requested.connect(
            self._start_timing_draft
        )
        self.generation_panel.timing_resume_requested.connect(
            self._resume_timing_draft
        )
        self.generation_panel.timing_cancel_requested.connect(
            self.timing_service.cancel_timing
        )
        self.timing_service.progress_signal.connect(self._on_timing_progress)
        self.timing_service.log_signal.connect(self._on_timing_log)
        self.timing_service.segment_streamed_signal.connect(
            lambda seg: self._on_live_segment_streamed(seg, is_timing=True)
        )
        self.timing_service.batch_completed_signal.connect(
            self._on_timing_batch_completed
        )
        self.timing_service.state_changed_signal.connect(
            self._on_timing_state_changed
        )
        self.timing_service.error_signal.connect(self._on_timing_error)
        self.timing_service.effective_compute_signal.connect(
            self.generation_panel.set_effective_compute_type
        )
        from ui.dialogs.asr_config_dialogs import AsrVadConfigDialog, ModelConfigDialog
        self.model_config_dialog = ModelConfigDialog(
            self.generation_panel.take_model_config_widget(), self
        )
        self.asr_vad_config_dialog = AsrVadConfigDialog(
            self.generation_panel.take_asr_vad_config_widget(), self
        )
        self.generation_panel.request_model_config_dialog.connect(self._open_model_config_dialog)
        self.generation_panel.request_asr_vad_dialog.connect(self._open_asr_vad_config_dialog)

        self.generation_panel.sync_timing_settings_from_project()
        if hasattr(self.generation_panel, 'sync_subtitle_sources_from_project'):
            self.generation_panel.sync_subtitle_sources_from_project()
        for _sig in (
            getattr(self.generation_panel.cmb_model, "currentIndexChanged", None),
            getattr(getattr(self.generation_panel, "cmb_specialized_model", None), "currentIndexChanged", None),
            getattr(self.generation_panel.cmb_compute, "currentIndexChanged", None),
            getattr(self.generation_panel.cmb_language, "currentIndexChanged", None),
            getattr(getattr(self.generation_panel, "cmb_vad_preset", None), "currentIndexChanged", None),
            getattr(getattr(self.generation_panel, "spin_min_silence", None), "valueChanged", None),
            getattr(getattr(self.generation_panel, "spin_vad_threshold", None), "valueChanged", None),
            getattr(getattr(self.generation_panel, "spin_speech_pad", None), "valueChanged", None),
            getattr(getattr(self.generation_panel, "spin_max_speech", None), "valueChanged", None),
            getattr(getattr(self.generation_panel, "chk_condition_on_previous_text", None), "toggled", None),
            getattr(getattr(self.generation_panel, "chk_apply_preset_rescan", None), "toggled", None),
            getattr(getattr(self.generation_panel, "chk_moan_filter", None), "toggled", None),
        ):
            if _sig is not None:
                _sig.connect(lambda *_: self._refresh_workspace_model_banner())
        self._refresh_workspace_model_banner()
        if hasattr(self.video_player, "player") and hasattr(self.video_player.player, "durationChanged"):
            self.video_player.player.durationChanged.connect(self._on_player_duration_changed)
        self.sub_editor.live_edit_applied.connect(
            lambda *_: self.generation_panel.refresh_batch_mode_availability()
        )
        self._restore_panel_callbacks()
        self.overlay_host = OverlayHost(self)
        self.generation_drawer = self.overlay_host.drawer_surface
        
        from PySide6.QtWidgets import QListWidget, QListWidgetItem
        nav_list = QListWidget(self.generation_drawer)
        nav_list.setFixedWidth(124)
        nav_list.setObjectName("NavRail")
        nav_list.setFocusPolicy(Qt.NoFocus)
        nav_list.setTextElideMode(Qt.ElideNone)
        nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_list.horizontalScrollBar().setDisabled(True)
        nav_list.verticalScrollBar().setDisabled(True)
        nav_list.setIconSize(QSize(16, 16))
        nav_list.setStyleSheet(f"""
            QListWidget#NavRail {{
                background: transparent;
                border: none;
                border-right: 1px solid {Theme.BORDER};
                outline: none;
                padding: 4px;
            }}
            QListWidget#NavRail:focus {{
                outline: none;
            }}
            QListWidget#NavRail::item {{
                height: 44px;
                color: {Theme.TEXT_SECONDARY};
                padding: 0px 8px;
                margin: 2px 0px;
                border: none;
                outline: none;
                border-radius: 6px;
                font-size: 12px;
            }}
            QListWidget#NavRail::item:selected {{
                color: {Theme.TEXT_PRIMARY};
                background: rgba(56, 189, 248, 0.14);
                border-left: 3px solid {Theme.CYAN};
                outline: none;
            }}
            QListWidget#NavRail::item:hover {{
                color: {Theme.TEXT_PRIMARY};
                background: {Theme.SURFACE_ELEVATED};
                border: none;
            }}
        """)

        # Keep navigation tabs and the action footer in separate layout regions.
        # The footer is a sibling of the stacked pages, so it remains visible
        # while the user switches between Generate, Context, Style, Quality and Log.
        drawer_content = QWidget(self.generation_drawer)
        drawer_content.setObjectName("GenerationDrawerContent")
        drawer_content_layout = QVBoxLayout(drawer_content)
        drawer_content_layout.setContentsMargins(0, 0, 0, 0)
        drawer_content_layout.setSpacing(8)

        dock_tabs = QStackedWidget(drawer_content)
        dock_tabs.setObjectName("DockTabs")

        # Left navigation rail + right content (tabs above, action footer below).
        self.generation_drawer.main_layout.addWidget(nav_list)
        self.generation_drawer.main_layout.addWidget(drawer_content, 1)
        drawer_content_layout.addWidget(dock_tabs, 1)

        self.generation_action_footer = self.generation_panel.take_action_footer()
        if self.generation_action_footer is not None:
            self.generation_action_footer.setObjectName("GenerationActionFooter")
            drawer_content_layout.addWidget(self.generation_action_footer, 0)

        def add_nav_tab(widget, title, icon_name=None):
            dock_tabs.addWidget(widget)
            item = QListWidgetItem(title)
            if icon_name:
                item.setIcon(get_icon(icon_name, Theme.TEXT_SECONDARY, 16))
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            nav_list.addItem(item)
            widget._nav_item = item

        add_nav_tab(self.generation_panel, "Tạo Sub", "waveform")
        
        self.inspector_panel = SubtitleInspectorPanel()
        self.subtitle_inspector = self.inspector_panel
        add_nav_tab(self.inspector_panel, "Style", "sliders")
        
        from ui.quality_inspector_panel import QualityInspectorPanel
        self.quality_inspector_panel = QualityInspectorPanel(self)
        self.quality_inspector_panel.jump_requested.connect(self.sub_editor.select_segment)
        self.quality_inspector_panel.export_warnings_requested.connect(
            self._on_export_quality_warnings_requested
        )
        self.quality_inspector_panel.fix_small_gaps_requested.connect(
            self._on_fix_quality_small_gaps_requested
        )
        self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        self.sub_editor.live_edit_applied.connect(
            lambda _segments: self.quality_inspector_panel.mark_segments_stale(self.sub_editor.all_segments)
        )
        add_nav_tab(self.quality_inspector_panel, "Chất Lượng", "search")
        add_nav_tab(self.log_box, "Log", "list")
        
        nav_list.setCurrentRow(0)
        nav_list.currentRowChanged.connect(dock_tabs.setCurrentIndex)
        
        original_set_current = dock_tabs.setCurrentWidget
        def set_current_and_nav(widget):
            original_set_current(widget)
            if hasattr(widget, '_nav_item'):
                nav_list.setCurrentItem(widget._nav_item)
        dock_tabs.setCurrentWidget = set_current_and_nav
        
        self.dock_tabs = dock_tabs
        self.nav_list = nav_list

        self._dock_tab_liquid = None
        self.inspector_panel.preview_toggled.connect(self._on_preview_toggled)
        self.inspector_panel.style_changed.connect(self._on_subtitle_style_changed)
        self.inspector_panel.preset_changed.connect(self._on_inspector_preset_changed)
        self.inspector_panel.presets_configured.connect(self._on_style_presets_configured)
        self.video_player.subtitle_placement_committed.connect(
            self._on_subtitle_placement_committed
        )
        self.video_player.subtitle_placement_preview_changed.connect(
            lambda placement: self.inspector_panel.set_placement_state(
                placement.mode, placement.x, placement.y, emit=False
            )
        )
        # self.generation_drawer.main_layout.addWidget(dock_tabs)
        # self.addDockWidget is removed

        self.btn_drawer_toggle = QPushButton(self)
        self.btn_drawer_toggle.setFixedSize(32, 64)
        self.btn_drawer_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_drawer_toggle.setProperty("variant", "handle")
        self.btn_drawer_toggle.clicked.connect(self._toggle_ai_drawer)
        self._drawer_target_width = 460
        
        from PySide6.QtCore import QPropertyAnimation
        self.drawer_anim = QPropertyAnimation(self.generation_drawer, b"pos", self)
        self.drawer_anim.valueChanged.connect(self._on_drawer_anim_step)
        self.drawer_anim.finished.connect(self._on_drawer_anim_finished)
        self.centralWidget().installEventFilter(self)
        self._set_drawer_toggle_icon(False)
        self._update_drawer_handle_position()
        self._set_drawer_toggle_icon(True)

        # --- TẦNG 3: TIMELINE & WAVEFORM ---
        from core.timeline.timeline_controller import TimelineController
        from core.timeline.timeline_data_provider import TimelineDataProvider
        from core.timeline.timeline_integration import TimelineVideoSync
        from ui.player.timeline_widget import TimelineWidget

        self.timeline_widget = TimelineWidget()
        self.timeline_widget.container.track.live_edit_updated.connect(self._on_timeline_live_edit_video_scrub)
        self.timeline_widget.container.track.live_edit_updated.connect(self.sub_editor.on_timeline_live_edit)
        self.timeline_widget.container.track.overlap_status_changed.connect(self._on_timeline_track_overlap_changed)
        self.timeline_widget.range_generation_requested.connect(
            self._start_range_generation
        )
        self.timeline_widget.manual_timing_requested.connect(
            self._on_manual_range_timing_requested
        )
        self.timeline_widget.export_audio_requested.connect(
            self._on_export_segment_audio_requested
        )
        self.timeline_widget.export_gap_audio_requested.connect(
            self._on_export_inter_segment_gap_audio_requested
        )
        self.timeline_widget.moan_filter_toggled.connect(
            self._on_timeline_moan_filter_toggled
        )
        self.timeline_widget.playhead_ms_provider = self._get_current_playhead_ms
        self.timeline_widget.pause_playback_requested.connect(
            self._on_timeline_pause_playback_requested
        )
        init_moan = (
            bool(self.generation_panel.chk_moan_filter.isChecked())
            if hasattr(self, "generation_panel") and hasattr(self.generation_panel, "chk_moan_filter")
            else False
        )
        self.timeline_widget.set_moan_filter_checked(init_moan)
        self.timeline_widget.setMinimumHeight(190)

        # Timeline Toolbar & Container
        self.timeline_container = QWidget()
        timeline_container_layout = QVBoxLayout(self.timeline_container)
        timeline_container_layout.setContentsMargins(0, 0, 0, 0)
        timeline_container_layout.setSpacing(0)

        timeline_toolbar = QFrame()
        timeline_toolbar.setObjectName("TimelineToolbar")
        timeline_toolbar.setFixedHeight(38)
        timeline_toolbar.setStyleSheet(f"""
            QFrame#TimelineToolbar {{
                background-color: {Theme.SURFACE_MAIN};
                border-bottom: 1px solid {Theme.BORDER};
            }}
        """)
        tl_tb_layout = QHBoxLayout(timeline_toolbar)
        tl_tb_layout.setContentsMargins(8, 0, 8, 0)
        tl_tb_layout.setSpacing(4)
        tl_tb_layout.setAlignment(Qt.AlignVCenter)

        def _make_toolbar_vsep():
            sep = QFrame()
            sep.setFrameShape(QFrame.VLine)
            sep.setFrameShadow(QFrame.Plain)
            sep.setFixedHeight(18)
            sep.setStyleSheet(f"color: {Theme.BORDER}; background-color: {Theme.BORDER};")
            return sep

        lbl_tl = QLabel("Timeline")
        lbl_tl.setProperty("class", "SectionTitle")
        tl_tb_layout.addWidget(lbl_tl, alignment=Qt.AlignVCenter)

        # Timeline Zoom Controls
        zoom_group = QWidget()
        zoom_group.setFixedHeight(28)
        zoom_layout = QHBoxLayout(zoom_group)
        zoom_layout.setContentsMargins(0, 0, 0, 0)
        zoom_layout.setSpacing(2)

        zoom_btn_style = """
            QPushButton {
                font-size: 14px;
                font-weight: bold;
                padding: 0px;
            }
        """
        self.btn_zoom_out = QPushButton("−")
        self.btn_zoom_out.setToolTip("Thu nhỏ Timeline (Ctrl + Cuộn chuột xuống)")
        self.btn_zoom_out.setFixedSize(30, 26)
        self.btn_zoom_out.setStyleSheet(zoom_btn_style)
        self.btn_zoom_out.setProperty("class", "nudge_btn")
        self.btn_zoom_out.clicked.connect(lambda: self.timeline_widget.set_zoom(max(10, self.timeline_widget.pixels_per_second - 20)))

        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.setToolTip("Phóng to Timeline (Ctrl + Cuộn chuột lên)")
        self.btn_zoom_in.setFixedSize(30, 26)
        self.btn_zoom_in.setStyleSheet(zoom_btn_style)
        self.btn_zoom_in.setProperty("class", "nudge_btn")
        self.btn_zoom_in.clicked.connect(lambda: self.timeline_widget.set_zoom(min(1000, self.timeline_widget.pixels_per_second + 20)))

        zoom_layout.addWidget(self.btn_zoom_out)
        zoom_layout.addWidget(self.btn_zoom_in)
        tl_tb_layout.addWidget(zoom_group, alignment=Qt.AlignVCenter)

        self._tl_sep_nudge = _make_toolbar_vsep()
        self._tl_sep_nudge.hide()
        tl_tb_layout.addWidget(self._tl_sep_nudge, alignment=Qt.AlignVCenter)

        # Timing Nudge Controls (chỉ hiện khi đang chọn ít nhất 1 câu phụ đề)
        nudge_group = QWidget()
        nudge_group.setObjectName("timeline_nudge_group")
        nudge_group.setFixedHeight(28)
        nudge_layout = QHBoxLayout(nudge_group)
        nudge_layout.setContentsMargins(0, 0, 0, 0)
        nudge_layout.setAlignment(Qt.AlignVCenter)
        nudge_layout.setSpacing(3)

        self.nudge_target_combo = QComboBox()
        self.nudge_target_combo.setObjectName("NudgeTargetCombo")
        self.nudge_target_combo.setFixedHeight(28)
        self.nudge_target_combo.setMinimumWidth(90)
        self.nudge_target_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.nudge_target_combo.setStyleSheet(f"""
            QComboBox#NudgeTargetCombo {{
                height: 26px;
                min-height: 26px;
                max-height: 26px;
                padding: 0px 4px 0px 7px;
                font-size: 11px;
                font-weight: 600;
                border-radius: 8px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                color: {Theme.TEXT_PRIMARY};
            }}
            QComboBox#NudgeTargetCombo:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
            }}
            QComboBox#NudgeTargetCombo::drop-down {{
                subcontrol-origin: border;
                subcontrol-position: center right;
                width: 18px;
                border: none;
            }}
        """)
        self.nudge_target_combo.addItem("Cả đoạn", "both")
        self.nudge_target_combo.addItem("Mốc đầu", "start")
        self.nudge_target_combo.addItem("Mốc cuối", "end")
        self.nudge_target_combo.setToolTip("Chọn mốc thời gian muốn điều chỉnh")
        nudge_layout.addWidget(self.nudge_target_combo, alignment=Qt.AlignVCenter)

        nudge_btn_style = f"""
            QPushButton.nudge_btn {{
                height: 26px;
                min-height: 26px;
                max-height: 26px;
                padding: 0px 4px;
                font-family: {Theme.FONT_MONO};
                font-size: 11px;
                font-weight: 600;
                border-radius: 6px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                color: {Theme.TEXT_PRIMARY};
            }}
            QPushButton.nudge_btn:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
            }}
        """

        for text, delta, tip in (
            ("-1s", -1000, "Lùi 1 giây (-1000ms)"),
            ("-100ms", -100, "Lùi 100 mili giây"),
            ("+100ms", 100, "Tiến 100 mili giây"),
            ("+1s", 1000, "Tiến 1 giây (+1000ms)"),
        ):
            btn = QPushButton(text)
            btn.setProperty("class", "nudge_btn")
            btn.setStyleSheet(nudge_btn_style)
            btn.setFixedHeight(28)
            btn.setFixedWidth(56 if "ms" in text else 38)
            btn.setToolTip(tip)
            btn.clicked.connect(
                lambda checked=False, d=delta: self.sub_editor.nudge_selected_segment(
                    d, target=self.nudge_target_combo.currentData() or "both"
                )
            )
            nudge_layout.addWidget(btn, alignment=Qt.AlignVCenter)

        self.chk_ripple = QCheckBox("Ripple")
        self.chk_ripple.setObjectName("chk_ripple")
        self.chk_ripple.setChecked(True)
        self.chk_ripple.setStyleSheet(f"""
            QCheckBox#chk_ripple {{
                color: {Theme.TEXT_MUTED};
                font-size: 11px;
                font-weight: 500;
                spacing: 4px;
            }}
            QCheckBox#chk_ripple:hover {{
                color: {Theme.TEXT_PRIMARY};
            }}
        """)
        self.chk_ripple.setToolTip("Ripple Shift: Khi bật, việc tăng/giảm thời gian của phụ đề sẽ tự động cuốn (dịch chuyển) toàn bộ các phụ đề phía sau để giữ nguyên khoảng cách.")
        self.chk_ripple.toggled.connect(lambda checked: setattr(self.sub_editor, "ripple_shift_enabled", checked))
        nudge_layout.addWidget(self.chk_ripple, alignment=Qt.AlignVCenter)

        self.btn_ripple_to_playhead = QPushButton("Dịch → Kim")
        self.btn_ripple_to_playhead.setObjectName("btn_ripple_to_playhead")
        self.btn_ripple_to_playhead.setFixedHeight(28)
        self.btn_ripple_to_playhead.setCursor(Qt.PointingHandCursor)
        self.btn_ripple_to_playhead.setStyleSheet(f"""
            QPushButton {{
                min-height: 26px;
                max-height: 28px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 600;
                border-radius: 6px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                color: {Theme.TEXT_PRIMARY};
            }}
            QPushButton:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
                color: #FFFFFF;
            }}
        """)
        self.btn_ripple_to_playhead.setToolTip(
            "Dịch dây chuyền (Ripple) câu đang chọn và toàn bộ các câu phía sau tới đúng vị trí Kim Playhead (Ctrl+Shift+J)"
        )
        self.btn_ripple_to_playhead.clicked.connect(self._action_ripple_shift_to_playhead)
        nudge_layout.addWidget(self.btn_ripple_to_playhead, alignment=Qt.AlignVCenter)

        self._tl_nudge_group = nudge_group
        self._tl_nudge_group.hide()
        tl_tb_layout.addWidget(nudge_group, alignment=Qt.AlignVCenter)

        tl_tb_layout.addWidget(_make_toolbar_vsep(), alignment=Qt.AlignVCenter)

        self.btn_add_manual_timing = QPushButton("Thêm Timing")
        self.btn_add_manual_timing.setObjectName("btn_add_manual_timing")
        self.btn_add_manual_timing.setFixedHeight(28)
        self.btn_add_manual_timing.setIcon(get_icon("plus", Theme.CYAN, 14))
        self.btn_add_manual_timing.setIconSize(QSize(14, 14))
        self.btn_add_manual_timing.setToolTip(
            "Tạo câu phụ đề thủ công tại Kim thời gian (Phím Insert) hoặc từ khoảng trống đang chọn. Dùng phím [ và ] khi phát video để đánh dấu mốc đầu/cuối."
        )
        self.btn_add_manual_timing.setStyleSheet(f"""
            QPushButton {{
                min-height: 26px;
                max-height: 28px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 500;
                color: {Theme.TEXT_PRIMARY};
            }}
            QPushButton:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
                color: #FFFFFF;
            }}
            QPushButton:disabled {{
                color: {Theme.TEXT_DISABLED};
                border-color: {Theme.BORDER};
                background-color: transparent;
            }}
        """)
        self.btn_add_manual_timing.clicked.connect(self._on_add_manual_timing_triggered)
        tl_tb_layout.addWidget(self.btn_add_manual_timing, alignment=Qt.AlignVCenter)

        self.btn_timing_sync = QPushButton("Sync Timing")
        self.btn_timing_sync.setObjectName("btn_timing_sync")
        self.btn_timing_sync.setFixedHeight(28)
        self.btn_timing_sync.setIcon(get_icon("sliders", Theme.CYAN, 14))
        self.btn_timing_sync.setIconSize(QSize(14, 14))
        self.btn_timing_sync.setToolTip(
            "Đồng bộ Timing: Dịch mốc hàng loạt (±ms), 2-Point Sync (khớp lệch FPS), và Snap vào Sóng âm / VAD (Ctrl+Shift+T)"
        )
        self.btn_timing_sync.setStyleSheet(self.btn_add_manual_timing.styleSheet())
        self.btn_timing_sync.clicked.connect(self._action_open_timing_sync_dialog)
        tl_tb_layout.addWidget(self.btn_timing_sync, alignment=Qt.AlignVCenter)

        # Nút Snap viền overlap (ẩn khi không có lỗi hoặc khi đã có nút Chồng lấn)
        self.btn_snap_overlap = QPushButton("Snap viền")
        self.btn_snap_overlap.setObjectName("btn_snap_overlap")
        self.btn_snap_overlap.setFixedHeight(28)
        self.btn_snap_overlap.setIcon(get_icon("magnet", Theme.WARNING, 14))
        self.btn_snap_overlap.setIconSize(QSize(14, 14))
        self.btn_snap_overlap.setToolTip(
            "Tự động co mốc kết thúc của phụ đề trước lại (cách phụ đề sau 20ms) để triệt tiêu vùng chồng lấn"
        )
        self.btn_snap_overlap.setStyleSheet(f"""
            QPushButton {{
                min-height: 26px;
                max-height: 28px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.WARNING};
                border-radius: 6px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 600;
                color: {Theme.WARNING};
            }}
            QPushButton:hover {{
                background-color: {Theme.WARNING};
                color: {Theme.BG_APP};
            }}
            QPushButton:disabled {{
                color: {Theme.TEXT_DISABLED};
                border-color: {Theme.BORDER};
                background-color: transparent;
            }}
        """)
        self.btn_snap_overlap.clicked.connect(self._on_snap_overlap_triggered)
        self.btn_snap_overlap.setEnabled(False)
        self.btn_snap_overlap.hide()
        tl_tb_layout.addWidget(self.btn_snap_overlap, alignment=Qt.AlignVCenter)

        self.btn_timeline_batch_scan = QPushButton("Gen Sub đã chọn")
        self.btn_timeline_batch_scan.setIcon(get_icon("mic", Theme.CYAN, 14))
        self.btn_timeline_batch_scan.setIconSize(QSize(14, 14))
        self.btn_timeline_batch_scan.setFixedHeight(28)
        self.btn_timeline_batch_scan.setEnabled(False)
        self.btn_timeline_batch_scan.hide()
        self.btn_timeline_batch_scan.setToolTip(
            "Nhận diện Whisper cho các câu đang chọn (giữ Ctrl/Shift trên bảng hoặc Timeline để chọn nhiều câu)"
        )
        self.btn_timeline_batch_scan.setStyleSheet(f"""
            QPushButton {{
                min-height: 26px;
                max-height: 28px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 500;
                color: {Theme.TEXT_PRIMARY};
            }}
            QPushButton:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
                color: #FFFFFF;
            }}
            QPushButton:disabled {{
                color: {Theme.TEXT_DISABLED};
                border-color: {Theme.BORDER};
                background-color: transparent;
            }}
        """)
        self.btn_timeline_batch_scan.clicked.connect(self._on_timeline_batch_scan_clicked)
        tl_tb_layout.addWidget(self.btn_timeline_batch_scan, alignment=Qt.AlignVCenter)

        self.btn_timeline_batch_delete = QPushButton("Xóa đã chọn")
        self.btn_timeline_batch_delete.setObjectName("btn_timeline_batch_delete")
        self.btn_timeline_batch_delete.setIcon(get_icon("trash", Theme.DANGER, 14))
        self.btn_timeline_batch_delete.setIconSize(QSize(14, 14))
        self.btn_timeline_batch_delete.setFixedHeight(28)
        self.btn_timeline_batch_delete.setEnabled(False)
        self.btn_timeline_batch_delete.hide()
        self.btn_timeline_batch_delete.setToolTip(
            "Xóa các câu phụ đề đang chọn trên Bảng hoặc Timeline (Delete)"
        )
        self.btn_timeline_batch_delete.setStyleSheet(f"""
            QPushButton {{
                min-height: 26px;
                max-height: 28px;
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 0px 8px;
                font-size: 11px;
                font-weight: 500;
                color: {Theme.TEXT_PRIMARY};
            }}
            QPushButton:hover {{
                border-color: {Theme.DANGER};
                background-color: rgba(239, 68, 68, 0.14);
                color: {Theme.DANGER};
            }}
            QPushButton:disabled {{
                color: {Theme.TEXT_DISABLED};
                border-color: {Theme.BORDER};
                background-color: transparent;
            }}
        """)
        self.btn_timeline_batch_delete.clicked.connect(
            lambda: self._on_delete_selected_subtitles()
        )
        tl_tb_layout.addWidget(self.btn_timeline_batch_delete, alignment=Qt.AlignVCenter)

        # Chồng lấn (chỉ hiện khi phát hiện có đoạn chồng lấn)
        for action_btn in (
            self.sub_editor.fix_overlap_btn,
        ):
            action_btn.setFixedHeight(28)
            action_btn.setStyleSheet("padding: 0px 6px; font-size: 11px; font-weight: 500;")
            action_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            tl_tb_layout.addWidget(action_btn, alignment=Qt.AlignVCenter)

        tl_tb_layout.addStretch()

        # Chốt Timing, Lưu Draft & Lưu SRT
        for action_btn in (
            self.sub_editor.approve_btn,
            self.sub_editor.save_draft_btn,
            self.sub_editor.save_btn,
        ):
            action_btn.setFixedHeight(28)
            action_btn.setStyleSheet("padding: 0px 6px; font-size: 11px; font-weight: 500;")
            action_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            tl_tb_layout.addWidget(action_btn, alignment=Qt.AlignVCenter)

        timeline_container_layout.addWidget(timeline_toolbar)
        timeline_container_layout.addWidget(self.timeline_widget)

        # --- BOTTOM DOCK: TIMELINE (100% WIDTH EDGE-TO-EDGE) ---
        self.timeline_dock = QDockWidget("Timeline", self)
        self.timeline_dock.setObjectName("TimelineDock")
        self.timeline_dock.setTitleBarWidget(QWidget())
        self.timeline_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.timeline_dock.setWidget(self.timeline_container)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.timeline_dock)
        self.timeline_dock.hide()

        self.timeline_data_provider = TimelineDataProvider()
        self.timeline_controller = TimelineController(
            self.project_service, self.timeline_widget, self.timeline_data_provider,
            undo_manager=self.undo_manager, selection_controller=self.selection_controller,
        )
        if hasattr(self.timeline_controller, "delete_selected_requested"):
            self.timeline_controller.delete_selected_requested.connect(
                self._on_timeline_delete_selected_requested
            )
        self.sub_editor.live_edit_applied.connect(
            lambda *_: self.timeline_controller.sync_from_editor_segments(
                self.sub_editor.all_segments
            )
        )
        self.sub_editor.live_edit_applied.connect(lambda *_: self._sync_translation_batch_ui())
        self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)
        self.undo_manager.state_changed.connect(self.timeline_controller._refresh_ui)
        self.video_sync = TimelineVideoSync(self.video_player, self.timeline_widget, self.timeline_controller.state_manager)
        self.sub_editor.seek_requested.connect(self.timeline_controller.sync_from_editor)
        # Đồng bộ số lượng câu lên nút Gen Sub trên Timeline khi chọn trên Bảng hoặc Track
        self.sub_editor.table.itemSelectionChanged.connect(self._update_timeline_batch_scan_button)
        if hasattr(self.timeline_widget, "container") and hasattr(self.timeline_widget.container, "track"):
            track = self.timeline_widget.container.track
            if hasattr(track, "segment_clicked"):
                track.segment_clicked.connect(lambda *_: self._update_timeline_batch_scan_button())
            if hasattr(track, "selection_cleared"):
                track.selection_cleared.connect(lambda *_: self._update_timeline_batch_scan_button())

        ws_layout.addWidget(self.top_horizontal_splitter)
        
        self.stack.addWidget(self.page_workspace)

        # Page 3 (Index 2): Queue & Output
        self.page_queue = QWidget()
        queue_layout = QVBoxLayout(self.page_queue)
        queue_layout.setContentsMargins(8, 8, 8, 8)
        self.queue_ui = QueueWidget()
        self.queue_ui.item_clicked.connect(self.on_queue_item_clicked)
        self.queue_ui.item_removed.connect(self._on_queue_remove_requested)
        queue_layout.addWidget(self.queue_ui)
        self.stack.addWidget(self.page_queue)

        # Page 4 (Index 3): Draft Center
        self.page_drafts = DraftCenterPage()
        self.page_drafts.open_draft_requested.connect(self._load_draft_from_center)

        self.page_drafts.continue_draft_requested.connect(self._continue_draft_from_center)

        self.stack.addWidget(self.page_drafts)

        # Page 5 (Index 4): Export Center
        self.page_export = ExportCenterPage()
        self.page_export.export_srt_requested.connect(self._trigger_export_softsub)
        self.page_export.burn_hardsub_requested.connect(self._trigger_export_hardsub)
        self.page_export.export_batch_translation_requested.connect(self._on_export_batch_translation_requested)
        self.page_export.import_batch_translation_requested.connect(self._on_import_batch_translation_requested)
        if hasattr(self.page_export, "open_review_requested"):
            self.page_export.open_review_requested.connect(lambda: self.switch_page(10, animate=False))
        self.stack.addWidget(self.page_export)

        # Page 6 (Index 5): Settings Center
        self.page_settings = SettingsCenterPage()

        # CẤY KÍNH LỎNG CHO TOÀN BỘ DANH SÁCH (QListWidget) TRONG ỨNG DỤNG
        self._apply_liquid_to_all_listboxes()
        self.page_settings.motion_preset_combo.currentIndexChanged.connect(self.on_motion_preset_changed)
        self.page_settings.appear_combo.currentIndexChanged.connect(self.apply_motion_config_to_player)
        self.page_settings.disappear_combo.currentIndexChanged.connect(self.apply_motion_config_to_player)
        self.page_settings.text_effect_combo.currentIndexChanged.connect(self.apply_motion_config_to_player)
        if hasattr(self.page_settings, "chk_auto_audio_style"):
            self.page_settings.chk_auto_audio_style.toggled.connect(
                lambda checked: self._persist_canonical_setting("auto_audio_style", bool(checked))
            )
        self.page_settings.canonical_autosave_checkbox.stateChanged.connect(
            self._on_canonical_autosave_enabled_changed
        )
        self.page_settings.canonical_autosave_delay_combo.currentIndexChanged.connect(
            self._on_canonical_autosave_delay_changed
        )
        self.page_settings.chk_debug_logging_master.stateChanged.connect(
            self._on_debug_master_changed
        )
        for category, control_name in self._DEBUG_CATEGORY_CONTROLS:
            getattr(self.page_settings, control_name).stateChanged.connect(
                lambda state, category=category: self._on_debug_category_changed(
                    category, state
                )
            )
        self.stack.addWidget(self.page_settings)

        # Page 7 (Stack Index 6 / Nav ID 10): Subtitle Final Review V1.1 (Shared Player)
        self.parking_player_host = QWidget(self)
        self.parking_player_host.setObjectName("parking_player_host")
        park_layout = QVBoxLayout(self.parking_player_host)
        park_layout.setContentsMargins(0, 0, 0, 0)
        park_layout.setSpacing(0)
        self.parking_player_host.hide()

        self.page_subtitle_review = SubtitleReviewPage(
            hash_provider=self._compute_review_hashes_for_segment,
            parent=self,
        )
        self.stack.addWidget(self.page_subtitle_review)

        self.review_playlist_controller = ReviewPlaylistController(
            self.video_player,
            parent=self,
        )
        self.playback_coordinator = SharedPlaybackCoordinator(
            video_player=self.video_player,
            video_stack=self.video_stack,
            workspace_host=self.workspace_player_host,
            review_host=self.page_subtitle_review.review_player_host,
            parking_host=self.parking_player_host,
            dock_pip_callback=self.dock_pip_video,
            stop_jog_callback=(
                self.timeline_widget.stop_jog_audio
                if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "stop_jog_audio")
                else None
            ),
            lock_timeline_input_callback=(
                self.timeline_widget.set_input_locked
                if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_input_locked")
                else None
            ),
            cancel_review_playback_callback=lambda: self.review_playlist_controller.cancel(pause=True),
            parent=self,
        )
        self.review_playlist_controller.coordinator = self.playback_coordinator
        self.page_subtitle_review.bind_playlist_controller(self.review_playlist_controller)
        self.page_subtitle_review.open_in_studio_requested.connect(self._on_review_open_in_studio)
        self.page_subtitle_review.open_workspace_requested.connect(
            lambda: self.switch_page(1, animate=False)
        )
        self.page_subtitle_review.start_mode_b_requested.connect(
            self._on_start_review_mode_b_requested
        )
        self.page_subtitle_review.end_review_session_requested.connect(
            lambda: self._end_review_session_and_release_player(return_to_workspace=True)
        )
        self.page_subtitle_review.review_completion_requested.connect(
            self._on_review_completion_requested
        )
        self.page_subtitle_review.export_selected_requested.connect(
            self._on_review_export_selected_requested
        )
        self.page_subtitle_review.edit_segment_requested.connect(self._on_review_edit_segment_requested)
        self.page_subtitle_review.add_missing_speech_requested.connect(self._on_review_add_missing_speech_requested)
        self.page_subtitle_review.review_state_changed.connect(
            self._on_review_state_changed_from_page
        )
        self.page_subtitle_review.retry_save_requested.connect(
            lambda: self._persist_review_sidecar_if_possible(user_initiated=True, notify_on_error=True)
        )
        self._review_state_corrupt_error = None
        self._review_state_identity_mismatch = None
        self._review_bound_project_dir: Optional[str] = None
        self._review_bound_identity: Optional[tuple[str, str, str, str]] = None
        self._review_sidecar_dirty: bool = False
        self._review_last_save_error: Optional[str] = None
        self._pending_review_restore: Optional[dict] = None
        self._restoring_review_session: bool = False
        self._review_activation: Optional[ReviewActivation] = None
        self._review_activation_epoch: int = 0
        self._arming_review_activation: bool = False
        self._review_pending_added_seg_id: Optional[str] = None
        self._review_export_worker = None
        self._preflight_close_confirmed = False
        self._sync_debug_logging_controls()
        self._canonical_status_timer = QTimer(self)
        self._canonical_status_timer.timeout.connect(self._update_canonical_save_status)
        self._canonical_status_timer.start(100)

        # Guidance / Shortcuts / Tour Engine (HelpCenterPage & AudioReviewPage removed; F1 hotkeys & tour preserved)
        self.tour_catalog = TourCatalog(RuntimePaths.get_resources_dir() / "tutorials")
        self.tour_progress_store = TourProgressStore(RuntimePaths.get_tutorial_progress_file())
        self.tour_environment = TourEnvironment(self._check_tour_precondition)
        self.shortcut_provider = RuntimeShortcutProvider(self)
        self._register_help_shortcuts()
        self.tour_anchor_registry = AnchorRegistry()
        self._register_tour_anchors()
        self.tour_dialog_observer = DialogLifecycleObserver(self)
        self.tour_interaction_observer = InteractionObserverAdapter(
            self.tour_anchor_registry, self.tour_dialog_observer, self
        )
        self.tour_router = MainWindowRouter(self, self)
        self.tour_navigation = NavigationAdapter(self.tour_router, self)
        self.tour_spotlight = SpotlightLayerAdapter(self.tour_anchor_registry, self)
        self.tour_engine = TourEngine(
            self.tour_catalog,
            self.tour_anchor_registry,
            self.tour_navigation,
            self.tour_interaction_observer,
            self.tour_spotlight,
            self.tour_dialog_observer,
            self.tour_progress_store,
            self.tour_environment,
            self,
        )
        self.tour_catalog.load_all()
        getting_started_guide = self.tour_catalog.get_guide("getting_started")
        if getting_started_guide is None:
            raise RuntimeError("getting_started guide is unavailable")
        self.first_run_banner = FirstRunBanner(self.page_dashboard)
        self.page_dashboard.layout().insertWidget(0, self.first_run_banner)
        self.first_run_controller = FirstRunController(
            progress_store=self.tour_progress_store,
            engine=self.tour_engine,
            banner=self.first_run_banner,
            target_guide_id=getting_started_guide.guide_id,
            target_content_version=getting_started_guide.content_version,
        )
        context = self.startup_context or StartupContext()
        self.first_run_controller.evaluate_and_show(
            external_open=context.external_open,
            recovery=context.recovery,
            workflow_started=False,
        )

        right_layout.addWidget(self.stack, stretch=1)

        # ========================================================
        # 4. COMPACT GLOBAL BOTTOM BAR 
        # ========================================================
        self.bottom_frame = QFrame()
        self.bottom_frame.setObjectName("BottomFrame")
        self.bottom_frame.setMinimumHeight(96)
        bottom_layout = QVBoxLayout(self.bottom_frame)
        bottom_layout.setContentsMargins(14, 10, 14, 10)
        bottom_layout.setSpacing(10)

        out_row = QHBoxLayout()
        lbl_out = QLabel("Output:")
        lbl_out.setProperty("class", "Caption")
        
        self.out_input = QLineEdit()
        self.out_input.setMinimumHeight(30)
        self.out_input.setPlaceholderText("Thư mục lưu kết quả...")
        
        out_btn = QPushButton("Browse...")
        out_btn.setMinimumHeight(30)
        out_btn.setObjectName("btn_secondary")
        out_btn.clicked.connect(self.select_output_dir)

        out_row.addWidget(lbl_out)
        out_row.addWidget(self.out_input, stretch=1)
        out_row.addWidget(out_btn)
        bottom_layout.addLayout(out_row)

        self.page_export.out_edit.textChanged.connect(self._on_export_dir_changed)
        self.out_input.textChanged.connect(self._on_out_input_changed)

        from ui.widgets.smooth_progress_bar import SmoothProgressBar
        prog_action_row = QHBoxLayout()
        prog_action_row.setSpacing(12)
        self.progress_bar = SmoothProgressBar()
        self.progress_bar.setObjectName("pbar_main_bottom")
        self.progress_bar.setFixedHeight(20)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setAlignment(Qt.AlignCenter)
        self.progress_bar.setFormat("0%")

        self.progress_anim = QPropertyAnimation(self.progress_bar, b"value")
        self.progress_anim.setDuration(400)

        self.lbl_speed_eta = QLabel("Speed: 0.0x | ETA: --")
        self.lbl_speed_eta.setProperty("class", "Caption")

        self.start_btn = QPushButton("▶ Start Queue")
        self.start_btn.setMinimumHeight(32)
        self.start_btn.setObjectName("btn_primary")
        self.start_btn.clicked.connect(self.start_processing)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setMinimumHeight(32)
        self.cancel_btn.setObjectName("btn_danger")
        self.cancel_btn.clicked.connect(self.cancel_processing)
        self.cancel_btn.setEnabled(False)

        open_folder_btn = QPushButton("Open Folder")
        open_folder_btn.setMinimumHeight(32)
        open_folder_btn.setObjectName("btn_secondary")
        open_folder_btn.clicked.connect(self.open_output_folder)

        prog_action_row.addWidget(self.progress_bar, stretch=3)
        prog_action_row.addWidget(self.lbl_speed_eta, stretch=1)
        prog_action_row.addWidget(self.start_btn)
        prog_action_row.addWidget(self.cancel_btn)
        prog_action_row.addWidget(open_folder_btn)

        bottom_layout.addLayout(prog_action_row)

        self.batch_cleanup_bar = QFrame()
        self.batch_cleanup_bar.setObjectName("BatchCleanupBar")
        self.batch_cleanup_bar.setFixedHeight(42)
        self.batch_cleanup_bar.setStyleSheet(
            f"QFrame#BatchCleanupBar {{"
            f" background-color: {Theme.SURFACE_ELEVATED};"
            f" border-top: 1px solid {Theme.BORDER_MUTED};"
            f" border-left: 4px solid {Theme.WARNING};"
            f"}}"
        )
        cleanup_bar_layout = QHBoxLayout(self.batch_cleanup_bar)
        cleanup_bar_layout.setContentsMargins(12, 5, 12, 5)
        cleanup_bar_layout.setSpacing(10)
        self.lbl_batch_cleanup_status = QLabel("")
        self.lbl_batch_cleanup_status.setObjectName("lbl_batch_cleanup_status")
        self.lbl_batch_cleanup_status.setStyleSheet(
            f"color: #F8FAFC; font-size: 12px; font-weight: 500; background: transparent; border: none;"
        )
        self.btn_batch_cleanup_cancel = QPushButton("Hủy xóa")
        self.btn_batch_cleanup_cancel.setObjectName("btn_batch_cleanup_cancel")
        self.btn_batch_cleanup_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_batch_cleanup_cancel.setFixedHeight(30)
        self.btn_batch_cleanup_cancel.setProperty("variant", "secondary")
        self.btn_batch_cleanup_cancel.clicked.connect(
            lambda: self._cancel_pending_batch_drop_cleanups(user_cancelled=True)
        )
        cleanup_bar_layout.addWidget(self.lbl_batch_cleanup_status, stretch=1)
        cleanup_bar_layout.addWidget(self.btn_batch_cleanup_cancel)
        self.batch_cleanup_bar.hide()
        right_layout.addWidget(self.batch_cleanup_bar)

        right_layout.addWidget(self.bottom_frame)
        # Keep the central workspace expanding when the drawer is closed.
        root_layout.addWidget(right_area, stretch=1)

        self.stdout_redirector = StreamRedirector(sys.stdout)
        self.stdout_redirector.text_written.connect(self.append_log)
        sys.stdout = self.stdout_redirector

        self.stderr_redirector = StreamRedirector(sys.stderr)
        self.stderr_redirector.text_written.connect(self.append_log)
        sys.stderr = self.stderr_redirector

        # 5. Initialization
        self.switch_page(0)
        self.on_queue_updated()
        active_recovery_session = getattr(
            self.recovery_manager, "_active_session", None
        )
        if active_recovery_session is not None:
            self.autosave_coordinator.bind_session(
                active_recovery_session.session_id
            )
        self.update_hardware_info()
        self.update_cpu_usage()
        self.apply_saved_settings()

        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self.update_hardware_info)
        self.stats_timer.timeout.connect(self.update_cpu_usage)
        self.stats_timer.start(1000)
        self.inspector_panel.emit_current_style()

        # FR-03: Khởi tạo Global Spotlight Overlay toàn cục 60 FPS
        from ui.widgets.liquid_theme_engine import GlobalSpotlightOverlay
        self.spotlight_overlay = GlobalSpotlightOverlay(self)
        self.spotlight_overlay.setGeometry(self.rect())
        self.spotlight_overlay.show()
        self.spotlight_overlay.raise_()

    # --- HÀM THỰC THI SIGNAL AN TOÀN TRÊN MAIN THREAD ---
    def _apply_subtitle_placement(self, placement, *, mark_dirty=False):
        """Apply one semantic placement value across project state and UI."""
        placement = SubtitlePlacementState(
            mode=getattr(placement, "mode", "bottom"),
            x=getattr(placement, "x", 0.5),
            y=getattr(placement, "y", 0.85),
        )

        project = getattr(getattr(self, "project_service", None), "current_project", None)
        state = getattr(project, "state", None)
        previous = getattr(state, "subtitle_placement", None)
        changed = state is not None and previous != placement
        if state is not None:
            state.subtitle_placement = SubtitlePlacementState(
                mode=placement.mode,
                x=placement.x,
                y=placement.y,
            )

        overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
        if overlay is not None:
            overlay.set_placement_state(placement.mode, placement.x, placement.y)

        inspector = getattr(self, "inspector_panel", None)
        if inspector is not None:
            inspector.set_placement_state(
                placement.mode, placement.x, placement.y, emit=False
            )

        if mark_dirty and changed:
            project_service = getattr(self, "project_service", None)
            if project_service is not None and project is not None:
                project_service.mark_dirty()
            if hasattr(self, "_reconcile_review_qc_state"):
                self._reconcile_review_qc_state(save_sidecar=True)

    def _on_style_presets_configured(self, new_presets: dict):
        """Áp dụng thông số tùy biến của Loud/Whisper/Custom lên Overlay, lưu vào ProjectState và làm mới Preview."""
        import copy

        project = getattr(getattr(self, "project_service", None), "current_project", None)
        if project and hasattr(project, "state"):
            project.state.style_presets = copy.deepcopy(new_presets)
            self.project_service.mark_dirty()
        if hasattr(self, "inspector_panel") and hasattr(self.inspector_panel, "update_preset_hints"):
            self.inspector_panel.update_preset_hints(new_presets)
        if hasattr(self, "video_player") and self.video_player:
            if hasattr(self.video_player, "subtitle_overlay"):
                self.video_player.subtitle_overlay.set_custom_presets(new_presets)
            if hasattr(self.video_player, "refresh_current_subtitle"):
                self.video_player.refresh_current_subtitle()
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)

    def _on_inspector_preset_changed(self, preset: str):
        """Thay đổi preset cho các câu đang chọn khi người dùng đổi trên tab Style."""
        if not hasattr(self, "sub_editor") or not self.sub_editor.all_segments:
            return
        selected = self.sub_editor.get_selected_or_current_indices()
        if selected:
            self.sub_editor._set_style_preset_for_indices(selected, preset)
            if hasattr(self, "project_service") and self.project_service:
                self.project_service.mark_dirty()

    def _sync_subtitle_placement_from_project(self):
        project = getattr(getattr(self, "project_service", None), "current_project", None)
        saved_style = getattr(getattr(project, "state", None), "subtitle_style", None)
        if saved_style and hasattr(self, "inspector_panel"):
            self.inspector_panel.set_style(saved_style)
            if hasattr(self, "video_player") and self.video_player:
                was_dirty = getattr(getattr(project, "state", None), "dirty", False)
                self._on_subtitle_style_changed(saved_style)
                if project and hasattr(project, "state"):
                    project.state.dirty = was_dirty
        saved_presets = getattr(getattr(project, "state", None), "segment_styles", None)
        saved_style_presets = getattr(getattr(project, "state", None), "style_presets", None) or {}
        if hasattr(self, "inspector_panel") and hasattr(self.inspector_panel, "update_preset_hints"):
            self.inspector_panel.update_preset_hints(saved_style_presets)
        if hasattr(self, "video_player") and self.video_player and hasattr(self.video_player, "subtitle_overlay"):
            self.video_player.subtitle_overlay.set_custom_presets(saved_style_presets)
        if saved_presets and hasattr(self, "sub_editor") and self.sub_editor.all_segments:
            for i, s in enumerate(self.sub_editor.all_segments):
                stt_key = str(s.get("stt", i + 1))
                sid = str(s.get("id", ""))
                preset = saved_presets.get(stt_key) or saved_presets.get(sid)
                if preset:
                    s["style_preset"] = preset
            self.sub_editor.render_page()
            curr_idx = getattr(self.sub_editor, "current_index", 0)
            if curr_idx < 0:
                curr_idx = 0
            if 0 <= curr_idx < len(self.sub_editor.all_segments) and hasattr(self, "inspector_panel"):
                active_preset = self.sub_editor.all_segments[curr_idx].get("style_preset", "normal")
                self.inspector_panel.set_current_preset(active_preset)
        if hasattr(self, "video_player") and self.video_player and hasattr(self.video_player, "refresh_current_subtitle"):
            self.video_player.refresh_current_subtitle()
        placement = getattr(getattr(project, "state", None), "subtitle_placement", None)
        if placement is not None:
            self._apply_subtitle_placement(placement, mark_dirty=False)

    @Slot(object)
    def _on_subtitle_placement_committed(self, placement):
        self._apply_subtitle_placement(placement, mark_dirty=True)

    @Slot(dict)
    def _on_subtitle_style_changed(self, style: dict):
        """Adapt inspector's public style schema to the overlay renderer."""
        project = getattr(getattr(self, "project_service", None), "current_project", None)
        if project and hasattr(project, "state"):
            project.state.subtitle_style = dict(style)
        position = {"top": "Top", "center": "Middle", "bottom": "Bottom", "custom": "Custom"}.get(
            str(style.get("position", "bottom")).lower(), "Bottom"
        )
        self.video_player.subtitle_overlay.update_style(
            family=style.get("font_name", style.get("family")),
            size=style.get("font_size", style.get("size")),
            color=style.get("font_color", style.get("color")),
            out_color=style.get("outline_color", style.get("out_color")),
            out_width=style.get("outline_width", style.get("out_width")),
            position=position,
        )
        current_placement = self.video_player.subtitle_overlay.placement_state
        self._apply_subtitle_placement(
            SubtitlePlacementState(
                mode=style.get("position", "bottom"),
                x=style.get("x", current_placement.x),
                y=style.get("y", current_placement.y),
            ),
            mark_dirty=True,
        )
        self.video_player.set_position_edit_mode(style.get("position_edit_mode", False))
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)

    # Backwards-compatible name for callers from the first refactor pass.
    _apply_subtitle_style = _on_subtitle_style_changed

    def set_subtitle_preview_enabled(self, enabled: bool):
        enabled = bool(enabled)
        video_player = self.video_player
        controller = getattr(video_player, "sub_controller", None)
        overlay = getattr(video_player, "subtitle_overlay", None)

        if controller is not None:
            controller.is_enabled = enabled
        if overlay is not None:
            overlay.setVisible(enabled)

        checkbox = getattr(getattr(self, "inspector_panel", None), "chk_preview", None)
        if checkbox is not None:
            previous_blocked = checkbox.blockSignals(True)
            try:
                checkbox.setChecked(enabled)
            finally:
                checkbox.blockSignals(previous_blocked)

        if enabled:
            video_player.position_changed(video_player.player.position())
        elif overlay is not None:
            overlay.clear_subtitle()

    @Slot(bool)
    def _on_preview_toggled(self, is_visible: bool):
        self.set_subtitle_preview_enabled(is_visible)

    def _on_player_duration_changed(self, duration_ms: int):
        if duration_ms > 0:
            if getattr(self, "generation_panel", None) and self.generation_panel.video_duration_ms <= 0:
                self.generation_panel.set_video_duration(duration_ms)
            if getattr(self, "quality_inspector_panel", None):
                self.quality_inspector_panel.set_video_duration(duration_ms)
            if getattr(self, "timeline_widget", None) and getattr(self.timeline_widget, "duration_ms", 0) <= 0:
                if hasattr(self.timeline_widget, "set_duration"):
                    self.timeline_widget.set_duration(duration_ms)
                else:
                    self.timeline_widget.duration_ms = duration_ms
            if getattr(self, "_pending_review_restore", None) and hasattr(self, "_try_complete_pending_review_restore"):
                self._try_complete_pending_review_restore()

    def _on_waveform_ready_slot(self, req_vid_path, duration_ms, peaks):
        req_norm = os.path.normpath(req_vid_path).casefold()
        active_norm = os.path.normpath(self.queue_mgr.active_vid or "").casefold()
        if req_norm != active_norm:
            self._emit_debug_event(
                "waveform",
                f"stale waveform result ignored after video switch: {req_vid_path}",
            )
            return

        try:
            self.generation_panel.set_video_duration(duration_ms)
            if getattr(self, "quality_inspector_panel", None) and duration_ms > 0:
                self.quality_inspector_panel.set_video_duration(duration_ms)
            # 3. [FIX REVIEW 1] Nạp Data Provider SAU KHI cả SRT và Sóng âm đã sẵn sàng trên Main Thread
            self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, duration_ms)

            # FR-04: Tạo vad_data cho Heatmap 3 phân tầng
            from core.timeline.waveform_service import WaveformService
            import numpy as np
            segs = self.timeline_data_provider.get_all_segments()
            vad_data = None
            if duration_ms > 0:
                if segs:
                    vad_data = WaveformService.build_vad_density_from_intervals(duration_ms, segs)
                elif peaks is not None and len(peaks) > 0:
                    amps = (peaks[:, 1] - peaks[:, 0]) / 2.0
                    vad_data = np.where(amps >= 0.5, 0.85, np.where(amps >= 0.2, 0.50, 0.10)).astype(np.float32)

            self.timeline_widget.load_project_data(
                duration_ms,
                segs,
                peaks,
                vad_data=vad_data
            )
            if hasattr(self, "page_subtitle_review") and self.page_subtitle_review is not None:
                wf_widget = getattr(getattr(self.timeline_widget, "container", None), "waveform", None)
                chunk_ms = int(getattr(wf_widget, "chunk_ms", 10) or 10) if wf_widget is not None else 10
                self.page_subtitle_review.set_waveform_cache(peaks, chunk_ms=chunk_ms, vad_data=vad_data)
                if getattr(self, "_pending_review_restore", None) and hasattr(self, "_try_complete_pending_review_restore"):
                    self._try_complete_pending_review_restore()
            jog_pcm = getattr(self, "_pending_jog_pcm", {}).pop(req_norm, None)
            if jog_pcm is not None and hasattr(self.timeline_widget, "set_audio_pcm"):
                self.timeline_widget.set_audio_pcm(jog_pcm, WaveformService.SAMPLE_RATE)
            self._emit_debug_event("waveform", "waveform accepted")
        except RuntimeError as e:
            print(f"[ERROR-WAVEFORM] Timeline rendering failed: {e}", file=sys.stderr)

    @Slot(str)
    def _on_waveform_debug_message(self, message):
        self._emit_debug_event("waveform", message)

    def _emit_debug_event(self, category, message):
        def emit(record):
            level, event_category, diagnostic = record
            self.append_log(f"[{level}][{event_category}] {diagnostic}")

        return debug_log(category, message, self._debug_config, emit)

    def center_on_screen(self):
        screen_geo = QApplication.primaryScreen().availableGeometry()
        x = screen_geo.left() + (screen_geo.width() - self.width()) // 2
        y = screen_geo.top() + (screen_geo.height() - self.height()) // 2
        self.move(x, y)

    def _toggle_playback_shortcut(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None:
            if coord.is_none_mode():
                return
            if coord.is_review_mode():
                if hasattr(self, "review_playlist_controller") and self.review_playlist_controller:
                    self.review_playlist_controller.toggle_play_pause()
                return
        if hasattr(self.video_player, "toggle_playback"):
            self.video_player.toggle_playback()

    def _on_workspace_editor_seek_requested(self, target_ms: int):
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if hasattr(self, "video_player") and self.video_player:
            self.video_player.set_position(target_ms)

    def _on_workspace_subtitle_cleared(self):
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if hasattr(self, "sub_editor") and self.sub_editor:
            self.sub_editor.clear_highlight()
        track = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "track", None)
        if track is not None and hasattr(track, "set_playing_segment_id"):
            track.set_playing_segment_id(None)


    def _on_timeline_live_edit_video_scrub(self, changes, edit_mode):
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if not changes: return
        segment_id, start_ms, end_ms = changes[0]
        # Scrub video based on which edge is being dragged
        # EditMode Enum is not directly available, but it is passed as an object.
        # We can use its name.
        import time
        now = time.time()
        if hasattr(self, '_last_scrub_time') and now - self._last_scrub_time < 0.05:
            return  # Throttle to ~20fps to prevent QMediaPlayer freeze
        self._last_scrub_time = now

        if hasattr(edit_mode, 'name'):
            mode_name = edit_mode.name
        else:
            mode_name = str(edit_mode)
            
        if "RESIZE_LEFT" in mode_name:
            target_ms = start_ms
        elif "RESIZE_RIGHT" in mode_name:
            target_ms = end_ms
        else:
            target_ms = start_ms  # Default for MOVE
            
        if hasattr(self, 'video_player') and self.video_player:
            self.video_player._segment_bounds = (start_ms, end_ms)
            self.video_player.set_position(target_ms)
            
    def _on_global_multi_selection_changed(self, indices: list, segment_ids: set, source):
        if hasattr(self, "timeline_widget") and self.timeline_widget:
            track = getattr(getattr(self.timeline_widget, "container", None), "track", None)
            if track and track.selected_ids != segment_ids:
                track.set_selection(set(segment_ids))
                track.update()
            if hasattr(self.timeline_widget, "refresh_segment_focus"):
                self.timeline_widget.refresh_segment_focus()
        self._update_timeline_batch_scan_button()

    def _on_global_selection_changed(self, index, segment_id, source):
        if index < 0 or index >= len(self.sub_editor.all_segments):
            if hasattr(self, "selection_controller") and len(getattr(self.selection_controller, "selected_ids", set())) > 1:
                return
            if hasattr(self, 'video_player') and self.video_player:
                self.video_player.clear_segment_focus()
            if hasattr(self, 'timeline_widget') and self.timeline_widget:
                self.timeline_widget.container.waveform.clear_selected_range()
            self._update_timeline_batch_scan_button()
            return

        from core.subtitle.selection_controller import SelectionSource
        if source == SelectionSource.PLAYBACK:
            return
        if source == SelectionSource.TIMELINE:
            if 0 <= index < len(self.sub_editor.all_segments) and hasattr(self, "video_player") and self.video_player:
                seg = self.sub_editor.all_segments[index]
                from ui.SubEditor import time_str_to_ms
                start_ms = time_str_to_ms(seg['start']) if 'start' in seg else seg.get('start_ms', 0)
                end_ms = time_str_to_ms(seg['end']) if 'end' in seg else seg.get('end_ms', 0)
                if hasattr(self.video_player, "prepare_segment_bounds"):
                    self.video_player.prepare_segment_bounds(start_ms, end_ms)
            self._update_timeline_batch_scan_button()
            return

        if index >= 0 and index < len(self.sub_editor.all_segments):
            seg = self.sub_editor.all_segments[index]
            from ui.SubEditor import time_str_to_ms
            start_ms = time_str_to_ms(seg['start']) if 'start' in seg else seg.get('start_ms', 0)
            end_ms = time_str_to_ms(seg['end']) if 'end' in seg else seg.get('end_ms', 0)
            try:
                self._on_segment_focused(start_ms, end_ms, auto_play=False)
            except TypeError:
                self._on_segment_focused(start_ms, end_ms)
        self._update_timeline_batch_scan_button()

    def _on_playback_subtitle_changed(self, stt: int, start_ms: int, text: str):
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if not (hasattr(self, "video_player") and hasattr(self.video_player, "isPlaying") and self.video_player.isPlaying()):
            return
        if not hasattr(self, "sub_editor") or not self.sub_editor:
            return
        segs = getattr(self.sub_editor, "all_segments", None) or []
        target_idx = next(
            (i for i, s in enumerate(segs) if str(s.get("stt", i + 1)).strip() == str(stt).strip()),
            int(stt) - 1,
        )
        self.sub_editor.sync_playback_highlight(target_idx)
        track = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "track", None)
        if track is not None and hasattr(track, "set_playing_segment_id"):
            playing_id = None
            if 0 <= target_idx < len(segs):
                seg = segs[target_idx]
                playing_id = str(seg.get("id") or seg.get("stt") or (target_idx + 1))
            track.set_playing_segment_id(playing_id)

    def _on_segment_focused(self, start_ms, end_ms, auto_play: bool = False):
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if hasattr(self, "sub_editor") and hasattr(self, "inspector_panel") and hasattr(self.inspector_panel, "set_current_preset"):
            curr_idx = getattr(self.sub_editor, "current_index", -1)
            segs = getattr(self.sub_editor, "all_segments", None) or []
            if 0 <= curr_idx < len(segs):
                self.inspector_panel.set_current_preset(segs[curr_idx].get("style_preset", "normal"))
        if hasattr(self, 'video_player') and self.video_player:
            if auto_play:
                self.video_player.play_segment(start_ms, end_ms)
            else:
                self.video_player.focus_segment(start_ms, end_ms)
        if hasattr(self, 'timeline_widget') and self.timeline_widget:
            self.timeline_widget.container.waveform.set_selected_range(start_ms, end_ms)
            if hasattr(self.timeline_widget, "update_playhead"):
                self.timeline_widget.update_playhead(start_ms)
            track = getattr(getattr(self.timeline_widget, "container", None), "track", None)
            if track and hasattr(track, "segments"):
                tbl_selected = self.sub_editor._get_selected_source_indices() if hasattr(self, "sub_editor") else []
                if len(tbl_selected) > 1:
                    target_ids = {
                        str(self.sub_editor.all_segments[i].get("id") or self.sub_editor.all_segments[i].get("stt") or (i + 1))
                        for i in tbl_selected if 0 <= i < len(self.sub_editor.all_segments)
                    }
                    track.set_selection(target_ids)
                else:
                    seg = next((s for s in track.segments if abs(s.start_ms - start_ms) <= 200 and abs(s.end_ms - end_ms) <= 200), None)
                    if seg:
                        track.set_selection({seg.segment_id})
            
    def _resolve_rescan_model_and_compute(self, settings: dict) -> tuple[str, str]:
        spec_model = str((settings or {}).get("specialized_model", "") or "").strip()
        configured_model = (settings or {}).get("model_size", "large-v3") or "large-v3"
        rescan_model = "large-v3"
        try:
            from core.project.model_manager import ModelManager
            if spec_model and ModelManager.is_installed(spec_model):
                rescan_model = spec_model
            elif not ModelManager.is_installed("large-v3") and ModelManager.is_installed(configured_model):
                rescan_model = configured_model
        except Exception:
            rescan_model = "large-v3"
        device = getattr(getattr(self, "subtitle_whisper_service", None), "device", "cuda")
        if str(device).lower() == "cpu":
            rescan_compute = "int8"
        else:
            try:
                from core.asr.faster_whisper_service import should_downgrade_to_int8_float16
                downgrade, _ = should_downgrade_to_int8_float16(0.65)
                rescan_compute = "int8_float16" if downgrade else "float16"
            except Exception:
                rescan_compute = "float16"
        return rescan_model, rescan_compute

    def _is_any_ai_process_running(self) -> bool:
        def _check_running(obj):
            if obj is None:
                return False
            is_run = getattr(obj, "is_running", None)
            if is_run is not None:
                res = is_run() if callable(is_run) else is_run
                if res is True or (isinstance(res, bool) and res):
                    return True
            is_running_method = getattr(obj, "isRunning", None)
            if callable(is_running_method):
                res = is_running_method()
                if res is True or (isinstance(res, bool) and res):
                    return True
            return False

        if _check_running(getattr(self, "subtitle_whisper_service", None)):
            return True
        if _check_running(getattr(self, "subtitle_generation_service", None)):
            return True
        if _check_running(getattr(self, "timing_service", None)):
            return True

        s_worker = getattr(self, "scan_worker", None)
        if s_worker is not None:
            if getattr(s_worker, "_is_cancelled", False):
                s_worker.wait(500)
                if not _check_running(s_worker):
                    self.scan_worker = None
            elif _check_running(s_worker):
                return True

        b_worker = getattr(self, "_batch_scan_worker", None)
        if b_worker is not None:
            if getattr(b_worker, "_is_cancelled", False):
                b_worker.wait(500)
                if not _check_running(b_worker):
                    self._batch_scan_worker = None
            elif _check_running(b_worker):
                return True

        gen_panel = getattr(self, "generation_panel", None)
        if gen_panel is not None:
            if _check_running(getattr(gen_panel, "generation_service", None)):
                return True

        return False

    def _resolve_scan_language(self, settings: dict) -> tuple[str | None, str]:
        scan_lang = settings.get("language", None)
        if not scan_lang or scan_lang == "Auto Detect":
            scan_lang = None
        from core.asr.language_utils import normalize_to_iso_code
        iso_lang = normalize_to_iso_code(scan_lang)
        return iso_lang, ""

    def _build_segment_scan_request(
        self,
        request_id: str,
        settings: dict,
        vid_path: str,
        project,
        *,
        scan_mode: str = "asr",
        force_no_vad: bool = False,
    ):
        iso_lang, _ = self._resolve_scan_language(settings)
        apply_preset = bool((settings or {}).get("apply_preset_to_rescan", False))
        preset_key = str((settings or {}).get("vad_preset", "standard") or "standard")
        is_reverb_preset = apply_preset and preset_key == "cfg9"
        is_custom_or_cfg9 = apply_preset
        if force_no_vad or is_reverb_preset:
            rescan_use_vad = False
        elif scan_mode == "timing":
            rescan_use_vad = True
        else:
            rescan_use_vad = bool(settings.get("use_vad", True))

        rescan_min_silence = (
            int(settings.get("min_silence_ms", 300))
            if apply_preset
            else (2000 if (iso_lang == "ja" and settings.get("min_silence_ms", 500) == 500) else settings.get("min_silence_ms", 500))
        )
        rescan_word_ts = bool(settings.get("word_timestamps", True)) if apply_preset else False
        audio_boost = force_no_vad or bool(
            hasattr(self.sub_editor, "current_editor")
            and hasattr(self.sub_editor.current_editor, "chk_boost_audio")
            and self.sub_editor.current_editor.chk_boost_audio.isChecked()
        )
        model_size, compute_type = self._resolve_rescan_model_and_compute(settings)
        # Chuẩn hóa ASR sạch: không truyền initial_prompt / hotwords / reference_context
        prompt_ctx = ""
        hotwords = ""
        ref_story_summary = ""
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        return SubtitleGenerationRequest(
            request_id=request_id,
            audio_boost=audio_boost,
            project_id=project.project_id if project else "adhoc_project",
            source_fingerprint=getattr(getattr(project, "source", None), "fingerprint", vid_path) if project else vid_path,
            video_path=vid_path,
            model_size=model_size,
            compute_type=compute_type,
            language=iso_lang,
            use_vad=rescan_use_vad,
            min_silence_ms=rescan_min_silence,
            word_timestamps=rescan_word_ts,
            condition_on_previous_text=bool(settings.get("condition_on_previous_text", True)),
            prompt_context=prompt_ctx,
            vad_threshold=float(settings.get("vad_threshold", 0.35)) if is_custom_or_cfg9 else None,
            vad_speech_pad_ms=int(settings.get("vad_speech_pad_ms", 300)),
            vad_max_speech_duration_s=float(settings.get("vad_max_speech_duration_s", 6.0)) if is_custom_or_cfg9 else None,
            min_speech_duration_ms=100 if is_reverb_preset else 120,
            no_speech_threshold=0.85 if force_no_vad else (0.80 if is_reverb_preset else None),
            log_prob_threshold=-1.5 if force_no_vad else (-1.2 if is_reverb_preset else None),
            speech_filter=not is_reverb_preset,
            moan_filter=False if (force_no_vad or is_reverb_preset) else bool(settings.get("moan_filter", False)),
            hotwords=hotwords,
            reference_context=ref_story_summary,
            patience=1.5,
            hallucination_silence_threshold=2.5,
        )

    def _start_single_segment_scan(self, segment_id, start_ms, end_ms, *, scan_mode: str, force_no_vad: bool = False):
        project = self.project_service.current_project
        if not project:
            return
        vid_path = (
            getattr(self, "current_vid", None)
            or (self.get_current_video_path() if hasattr(self, "get_current_video_path") else "")
            or getattr(getattr(project, "source", None), "path", "")
        )
        if not vid_path:
            return

        if hasattr(self.sub_editor, "hide_scan_recovery_banner"):
            self.sub_editor.hide_scan_recovery_banner()

        settings = self.generation_panel._timing_settings()
        request = self._build_segment_scan_request(
            "scan_" + str(segment_id),
            settings,
            vid_path,
            project,
            scan_mode=scan_mode,
            force_no_vad=force_no_vad,
        )

        from core.asr.SegmentScanWorker import SegmentScanWorker, resolve_tier3_context
        ctx_window, ctx_prompt = resolve_tier3_context(
            getattr(self.sub_editor, "all_segments", None),
            str(segment_id),
            start_ms,
            end_ms,
        )
        self.scan_worker = SegmentScanWorker(
            str(segment_id),
            start_ms,
            end_ms,
            request,
            self.subtitle_whisper_service,
            scan_mode=scan_mode,
            force_no_vad=force_no_vad,
            context_window=ctx_window,
            context_prompt=ctx_prompt,
        )
        def on_single_scan_progress(percent, tier_name):
            if hasattr(self.sub_editor, "current_editor"):
                self.sub_editor.current_editor.text_edit.setPlaceholderText(
                    f"[{percent}%] {tier_name}..."
                )
        if hasattr(self.scan_worker, "progress_signal"):
            self.scan_worker.progress_signal.connect(on_single_scan_progress)

        if scan_mode == "timing":
            self.scan_worker.timing_finished_signal.connect(self._on_segment_timing_scan_finished)
        else:
            self.scan_worker.finished_signal.connect(self._on_segment_scan_finished)
        self.scan_worker.error_signal.connect(self._on_segment_scan_error)

        def _on_scan_thread_finished(w=self.scan_worker):
            if hasattr(self, "sub_editor") and hasattr(self.sub_editor, "current_editor"):
                self.sub_editor.current_editor.text_edit.setPlaceholderText("Nội dung phụ đề...")
                self.sub_editor.current_editor.text_edit.setDisabled(False)
                self.sub_editor.current_editor.btn_scan.setDisabled(False)
            if getattr(self, "scan_worker", None) is w:
                self.scan_worker = None

        self.scan_worker.finished.connect(_on_scan_thread_finished)
        self.scan_worker.start()

        placeholder = "Đang quét lại mốc thời gian (Timing)..." if scan_mode == "timing" else "Đang nhận diện âm thanh..."
        self.sub_editor.current_editor.text_edit.setPlaceholderText(placeholder)
        self.sub_editor.current_editor.text_edit.setDisabled(True)
        self.sub_editor.current_editor.btn_scan.setDisabled(True)

    def _on_segment_scan_requested(self, segment_id, start_ms, end_ms):
        s_worker = getattr(self, "scan_worker", None)
        if s_worker is not None:
            if getattr(s_worker, "_is_cancelled", False) or not s_worker.isRunning():
                s_worker.wait(1500)
                if not s_worker.isRunning():
                    self.scan_worker = None

        if self._is_any_ai_process_running():
            QMessageBox.warning(
                self,
                "Thông báo",
                "Quá trình AI đang chạy, vui lòng chờ hoàn thành trước khi quét lại.",
            )
            return

        project = self.project_service.current_project
        if not project:
            return

        # Xác định trạng thái dòng: chưa có sub nếu text rỗng hoặc placeholder
        current_text = ""
        if self.sub_editor.all_segments:
            for idx, s in enumerate(self.sub_editor.all_segments):
                sid = str(s.get("id") or s.get("stt") or (idx + 1))
                if sid == str(segment_id):
                    s["id"] = sid
                    current_text = str(s.get("text", "")).strip()
                    break
        has_sub = bool(current_text and current_text != "[ Chưa có nội dung ]")
        scan_mode = "asr" if has_sub else "timing"
        self._start_single_segment_scan(segment_id, start_ms, end_ms, scan_mode=scan_mode)

    def _on_force_asr_scan_requested(self, segment_id, start_ms, end_ms):
        s_worker = getattr(self, "scan_worker", None)
        if s_worker is not None:
            if getattr(s_worker, "_is_cancelled", False) or not s_worker.isRunning():
                s_worker.wait(1500)
                if not s_worker.isRunning():
                    self.scan_worker = None

        if self._is_any_ai_process_running():
            QMessageBox.warning(
                self,
                "Thông báo",
                "Quá trình AI đang chạy, vui lòng chờ hoàn thành trước khi quét lại.",
            )
            return
        self._start_single_segment_scan(segment_id, start_ms, end_ms, scan_mode="asr", force_no_vad=True)

    def _on_segment_timing_scan_finished(self, segment_id, speech_start_ms, speech_end_ms):
        self.sub_editor.current_editor.text_edit.setPlaceholderText("Nội dung phụ đề...")
        self.sub_editor.current_editor.text_edit.setDisabled(False)
        self.sub_editor.current_editor.btn_scan.setDisabled(False)

        if not self.sub_editor.all_segments:
            return

        abs_idx = -1
        target_seg = None
        for i, s in enumerate(self.sub_editor.all_segments):
            sid = str(s.get("id") or s.get("stt") or (i + 1))
            if sid == str(segment_id):
                s["id"] = sid
                abs_idx = i
                target_seg = s
                break

        if abs_idx < 0 or target_seg is None:
            return

        from ui.SubEditor import ms_to_time_str
        from core.subtitle.edit_timing_command import EditTimingCommand

        old_start = target_seg["start"]
        old_end = target_seg["end"]
        new_start = ms_to_time_str(speech_start_ms)
        new_end = ms_to_time_str(speech_end_ms)

        if new_start != old_start or new_end != old_end:
            changes = self.sub_editor._build_timing_changes(
                abs_idx, old_start, old_end, new_start, new_end
            )
            if self.undo_manager:
                self.undo_manager.push(
                    EditTimingCommand(changes, data_provider=self.sub_editor.all_segments)
                )
            else:
                target_seg["start"] = new_start
                target_seg["end"] = new_end
                target_seg["start_ms"] = speech_start_ms
                target_seg["end_ms"] = speech_end_ms

            if self.sub_editor.current_index == abs_idx:
                self.sub_editor.current_editor.set_time(speech_start_ms, speech_end_ms)

            self.sub_editor.render_page()
            self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
            Toast.show_success(self, f"Đã căn chỉnh lại mốc timing: {new_start} ➔ {new_end}")
        self.scan_worker = None

    def _on_segment_scan_finished(self, segment_id, text):
        self.sub_editor.current_editor.text_edit.setPlaceholderText("Nội dung phụ đề...")
        self.sub_editor.current_editor.text_edit.setDisabled(False)
        self.sub_editor.current_editor.btn_scan.setDisabled(False)
        if not str(text or "").strip():
            self.scan_worker = None
            return
        if hasattr(self.sub_editor, "hide_scan_recovery_banner"):
            self.sub_editor.hide_scan_recovery_banner()
        
        # Cập nhật text vào editor và table
        if self.sub_editor.all_segments:
            abs_idx = -1
            for i, s in enumerate(self.sub_editor.all_segments):
                sid = str(s.get("id") or s.get("stt") or (i + 1))
                if sid == str(segment_id):
                    s["id"] = sid
                    abs_idx = i
                    break
            if abs_idx >= 0:
                from core.subtitle.edit_text_command import EditTextCommand
                old_text = self.sub_editor.all_segments[abs_idx].get("text", "")
                if self.undo_manager:
                    self.undo_manager.push(
                        EditTextCommand(abs_idx, old_text, text, self.sub_editor.all_segments)
                    )
                else:
                    self.sub_editor.all_segments[abs_idx]["text"] = text
                self.sub_editor.all_segments[abs_idx]["original_text"] = text
                if self.sub_editor.current_index == abs_idx:
                    self.sub_editor.current_editor.text_edit.setText(text)
                self.sub_editor.render_page()
                self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
                if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
                    self.video_player.refresh_current_subtitle()
        self.scan_worker = None

    def _on_segment_scan_error(self, segment_id, error_msg):
        self.sub_editor.current_editor.text_edit.setPlaceholderText("Nội dung phụ đề...")
        self.sub_editor.current_editor.text_edit.setDisabled(False)
        self.sub_editor.current_editor.btn_scan.setDisabled(False)
        self.scan_worker = None
        if error_msg == "NO_SPEECH_DETECTED":
            info_msg = "Không phát hiện giọng nói khi căn mốc Timing. Thử 'Tăng âm + Tắt VAD' để ép nhận diện chữ, nhập tay, hoặc xóa đoạn này."
            Toast.show_info(self, info_msg)
            if hasattr(self.sub_editor, "show_scan_recovery_banner"):
                self.sub_editor.show_scan_recovery_banner(segment_id, info_msg)
        elif "tiếng rên/thở" in str(error_msg or ""):
            Toast.show_info(self, error_msg)
            if hasattr(self.sub_editor, "show_scan_recovery_banner"):
                self.sub_editor.show_scan_recovery_banner(segment_id, error_msg)
        else:
            Toast.show_warning(self, error_msg)
            self.append_log(f"❌ [LỖI Scan Đoạn] {error_msg}")
            if hasattr(self.sub_editor, "show_scan_recovery_banner"):
                self.sub_editor.show_scan_recovery_banner(segment_id, error_msg)

    def _get_selected_sub_indices(self) -> list[int]:
        """Lấy danh sách các index câu phụ đề đang được chọn (ưu tiên selection_controller)."""
        if not hasattr(self, "sub_editor") or not self.sub_editor or not self.sub_editor.all_segments:
            return []
        total = len(self.sub_editor.all_segments)

        # Thu thập dự phòng từ Track (cho trường hợp thao tác trực tiếp trên track.selected_ids)
        track_indices: list[int] = []
        if hasattr(self, "timeline_widget") and self.timeline_widget:
            track = getattr(getattr(self.timeline_widget, "container", None), "track", None)
            if track and hasattr(track, "selected_ids") and track.selected_ids:
                track_ids = set(track.selected_ids)
                track_indices = sorted(
                    i
                    for i, seg in enumerate(self.sub_editor.all_segments)
                    if seg.get("id") in track_ids
                    or str(seg.get("id") or seg.get("stt") or (i + 1)) in track_ids
                )

        # 1. Ưu tiên nguồn chân lý SubtitleSelectionController (chuẩn cả đa chọn xuyên trang từ Timeline lẫn Bảng)
        sel_ctrl = getattr(self, "selection_controller", None)
        if sel_ctrl is not None:
            ctrl_indices = sorted(
                {
                    int(i)
                    for i in (getattr(sel_ctrl, "selected_indices", []) or [])
                    if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < total
                }
            )
            if len(ctrl_indices) > 1:
                return ctrl_indices
            if len(track_indices) > 1:
                return track_indices
            tbl_selected = self.sub_editor._get_selected_source_indices()
            if len(tbl_selected) > 1:
                return tbl_selected
            if ctrl_indices:
                return ctrl_indices

        # 2. Fallback: Track hoặc Bảng SubEditor
        if track_indices:
            return track_indices
        tbl_selected = self.sub_editor._get_selected_source_indices()
        if tbl_selected:
            return tbl_selected

        # 3. Fallback câu đang focus (1 câu)
        indices = self.sub_editor.get_selected_or_current_indices()
        return indices if indices else []

    def _update_timeline_batch_scan_button(self):
        """Cập nhật trạng thái, ẩn/hiện hợp lý các nút ngữ cảnh theo số câu đang chọn trên Timeline."""
        has_scan = hasattr(self, "btn_timeline_batch_scan")
        has_del = hasattr(self, "btn_timeline_batch_delete")
        if not has_scan and not has_del:
            return
        selected = self._get_selected_sub_indices()
        count = len(selected)
        has_selection = count > 0
        if has_scan:
            prefix = "🎙️ " if "🎙️" in self.btn_timeline_batch_scan.text() else ""
            if count > 1:
                self.btn_timeline_batch_scan.setText(f"{prefix}Gen Sub ({count} câu)")
                self.btn_timeline_batch_scan.setEnabled(True)
            elif count == 1:
                self.btn_timeline_batch_scan.setText(f"{prefix}Gen Sub (1 câu)")
                self.btn_timeline_batch_scan.setEnabled(True)
            else:
                self.btn_timeline_batch_scan.setText(f"{prefix}Gen Sub đã chọn")
                self.btn_timeline_batch_scan.setEnabled(False)
            self.btn_timeline_batch_scan.setVisible(has_selection)
        if has_del:
            if count > 1:
                self.btn_timeline_batch_delete.setText(f"Xóa ({count} câu)")
                self.btn_timeline_batch_delete.setEnabled(True)
            elif count == 1:
                self.btn_timeline_batch_delete.setText("Xóa (1 câu)")
                self.btn_timeline_batch_delete.setEnabled(True)
            else:
                self.btn_timeline_batch_delete.setText("Xóa đã chọn")
                self.btn_timeline_batch_delete.setEnabled(False)
            self.btn_timeline_batch_delete.setVisible(has_selection)
        nudge_group = getattr(self, "_tl_nudge_group", None)
        if nudge_group is not None:
            nudge_group.setVisible(has_selection)
        sep_nudge = getattr(self, "_tl_sep_nudge", None)
        if sep_nudge is not None:
            sep_nudge.setVisible(has_selection)

    def _on_timeline_delete_selected_requested(self, segment_ids: set):
        """Chuyển yêu cầu xóa từ TimelineController về luồng xóa thống nhất."""
        if not hasattr(self, "sub_editor") or not self.sub_editor or not self.sub_editor.all_segments:
            return
        ids = set(segment_ids or ())
        indices = sorted(
            i for i, seg in enumerate(self.sub_editor.all_segments)
            if seg.get("id") in ids
        )
        self._on_delete_selected_subtitles(explicit_indices=indices if indices else None)

    def _on_delete_selected_subtitles(self, explicit_indices=None) -> bool:
        """Luồng xóa đơn / hàng loạt thống nhất cho Bảng SubEditor, Timeline Toolbar & phím Delete."""
        if not hasattr(self, "sub_editor") or not self.sub_editor:
            return False
        if self._is_any_ai_process_running():
            Toast.show_warning(
                self,
                "Không thể xóa phụ đề khi tiến trình AI đang chạy. Vui lòng đợi hoặc hủy tiến trình trước.",
            )
            return False

        total = len(self.sub_editor.all_segments or [])
        if explicit_indices is not None:
            indices = sorted(
                {
                    int(i)
                    for i in explicit_indices
                    if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < total
                }
            )
        else:
            indices = self._get_selected_sub_indices()

        if not indices:
            Toast.show_info(self, "Chưa chọn câu phụ đề nào để xóa.")
            return False

        count = len(indices)
        if count >= 2:
            reply = QMessageBox.question(
                self,
                "Xác nhận xóa hàng loạt",
                f"Bạn có chắc muốn xóa {count} câu phụ đề đã chọn? (Có thể hoàn tác bằng Ctrl+Z)",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return False

        deleted = self.sub_editor.trigger_delete(explicit_indices=indices)
        if deleted > 0:
            self._update_timeline_batch_scan_button()
            Toast.show_info(self, f"Đã xóa {deleted} câu phụ đề (Ctrl+Z để hoàn tác).")
            return True
        return False


    def _on_timeline_track_overlap_changed(self, count: int):
        if hasattr(self, "btn_snap_overlap"):
            self.btn_snap_overlap.setEnabled(count > 0)
            # Nút Chồng lấn (dropdown) đã hiển thị trên top toolbar và Snap viền có sẵn ở hàng dưới Timeline
            fix_btn = getattr(getattr(self, "sub_editor", None), "fix_overlap_btn", None)
            show_top_snap = count > 0 and not (fix_btn is not None and not fix_btn.isHidden())
            self.btn_snap_overlap.setVisible(show_top_snap)

    def _on_snap_overlap_triggered(self):
        if hasattr(self, "timeline_controller") and self.timeline_controller:
            self.timeline_controller.snap_overlap()
        elif hasattr(self, "timeline_widget") and self.timeline_widget:
            self.timeline_widget.snap_overlap()

    def _on_timeline_batch_scan_clicked(self):
        """Xử lý sự kiện bấm nút Gen Sub trên thanh Timeline."""
        selected = self._get_selected_sub_indices()
        if not selected:
            from ui.toast import Toast
            Toast.show_info(self, "Vui lòng chọn ít nhất một câu phụ đề để nhận diện.")
            return
        self._on_batch_segment_scan_requested(selected)

    def _create_batch_scan_progress_dialog(self, total_count: int):
        """Tạo và định kiểu hộp thoại tiến trình nhận diện âm thanh chuẩn Dark Theme, hiển thị % và tầng xử lý."""
        from PySide6.QtWidgets import QProgressDialog, QProgressBar
        
        try:
            progress = QProgressDialog("Đang chuẩn bị nhận diện âm thanh...", "Hủy", 0, 100, self)
        except RuntimeError:
            progress = QProgressDialog("Đang chuẩn bị nhận diện âm thanh...", "Hủy", 0, 100)

        progress.setWindowTitle("Nhận diện âm thanh Whisper")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        progress.setRange(0, 100)
        progress.setFixedWidth(440)
        progress.setAutoClose(False)
        progress.setAutoReset(False)

        from ui.widgets.smooth_progress_bar import SmoothProgressBar
        SmoothProgressBar.attach_to_dialog(progress, height=16, text_visible=False)

        # Style hộp thoại Dark Theme cao cấp đồng bộ với ứng dụng
        progress.setStyleSheet(f"""
            QProgressDialog {{
                background-color: {Theme.SURFACE_MAIN};
                border: 1px solid {Theme.BORDER};
                border-radius: 12px;
            }}
            QLabel {{
                color: {Theme.TEXT_PRIMARY};
                font-size: 13px;
                font-weight: 500;
                padding: 8px 4px 6px 4px;
                min-height: 44px;
            }}
            QProgressBar {{
                background-color: {Theme.SURFACE_SOFT};
                border: 1px solid {Theme.BORDER};
                border-radius: 6px;
                min-height: 18px;
                max-height: 18px;
                text-align: center;
                color: #FFFFFF;
                font-size: 11px;
                font-weight: bold;
            }}
            QProgressBar::chunk {{
                background: {Theme.PRIMARY_GRADIENT};
                border-radius: 5px;
            }}
            QPushButton {{
                background-color: {Theme.SURFACE_ELEVATED};
                border: 1px solid {Theme.BORDER};
                border-radius: 8px;
                color: {Theme.TEXT_PRIMARY};
                padding: 6px 20px;
                font-weight: 600;
                font-size: 12px;
                min-width: 60px;
            }}
            QPushButton:hover {{
                border-color: {Theme.CYAN};
                background-color: {Theme.SURFACE_SOFT};
                color: {Theme.CYAN};
            }}
            QPushButton:disabled {{
                color: {Theme.TEXT_MUTED};
                border-color: {Theme.BORDER};
                background-color: transparent;
            }}
        """)
        return progress

    def _on_batch_segment_scan_requested(self, selected_indices):
        b_worker = getattr(self, "_batch_scan_worker", None)
        if b_worker is not None:
            if getattr(b_worker, "_is_cancelled", False) or not b_worker.isRunning():
                b_worker.wait(1500)
                self._batch_scan_worker = None

        if self._is_any_ai_process_running():
            QMessageBox.warning(
                self,
                "Thông báo",
                "Quá trình AI đang chạy, vui lòng chờ hoàn thành trước khi quét lại.",
            )
            return

        from PySide6.QtWidgets import QProgressDialog
        from ui.toast import Toast
        import os
        from ui.SubEditor import time_str_to_ms
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.SegmentScanWorker import BatchSegmentScanWorker, resolve_tier3_context

        if not selected_indices:
            return

        project = self.project_service.current_project
        vid_path = self.get_current_video_path()
        if not vid_path or not os.path.exists(vid_path):
            Toast.show_warning(self, "Chưa có video nguồn để nhận diện âm thanh.")
            return

        all_segs = self.sub_editor.all_segments
        segments_data = []
        for idx in selected_indices:
            if 0 <= idx < len(all_segs):
                s = all_segs[idx]
                start_ms = s.get("start_ms")
                if start_ms is None:
                    start_ms = time_str_to_ms(s.get("start", "00:00:00,000"))
                end_ms = s.get("end_ms")
                if end_ms is None:
                    end_ms = time_str_to_ms(s.get("end", "00:00:00,000"))
                seg_id = str(s.get("id") or s.get("stt") or (idx + 1))
                s["id"] = seg_id
                ctx_window, ctx_prompt = resolve_tier3_context(
                    all_segs, seg_id, int(start_ms), int(end_ms)
                )
                segments_data.append({
                    "id": seg_id,
                    "start_ms": int(start_ms),
                    "end_ms": int(end_ms),
                    "index": idx,
                    "context_window": ctx_window,
                    "context_prompt": ctx_prompt,
                })

        if not segments_data:
            return

        settings = self.generation_panel._timing_settings() if hasattr(self, "generation_panel") else {}
        request = self._build_segment_scan_request(
            f"batch_scan_{len(segments_data)}",
            settings,
            vid_path,
            project,
            scan_mode="asr",
        )

        progress = self._create_batch_scan_progress_dialog(len(segments_data))

        self._batch_scan_worker = BatchSegmentScanWorker(segments_data, request, self.subtitle_whisper_service)
        scan_errors = []
        failed_seg_ids = []
        saved_any = False

        def on_cancel():
            if self._batch_scan_worker and self._batch_scan_worker.isRunning():
                self._batch_scan_worker.cancel()
                progress.setLabelText("Đang dừng nhận diện âm thanh, vui lòng chờ...")
                cancel_btn = progress.findChild(QPushButton)
                if cancel_btn:
                    cancel_btn.setEnabled(False)
                    cancel_btn.setText("Đang hủy...")

        cancel_btn = progress.findChild(QPushButton)
        if cancel_btn:
            try:
                cancel_btn.clicked.disconnect()
            except RuntimeError:
                pass
            cancel_btn.clicked.connect(on_cancel)
        progress.canceled.connect(on_cancel)

        def on_detailed_progress(percent, msg):
            if not progress.wasCanceled():
                progress.setValue(percent)
                progress.setLabelText(msg)

        def on_segment_completed(seg_id, text):
            nonlocal saved_any
            saved_any = True
            updated_idx = -1
            for i, seg in enumerate(self.sub_editor.all_segments):
                sid = str(seg.get("id") or seg.get("stt") or (i + 1))
                if sid == str(seg_id):
                    seg["id"] = sid
                    seg["text"] = text
                    seg["original_text"] = text
                    updated_idx = i
                    break
            if updated_idx >= 0:
                if hasattr(self.sub_editor, "update_row_text_in_place"):
                    self.sub_editor.update_row_text_in_place(updated_idx, text)
                elif (
                    0 <= self.sub_editor.current_index < len(self.sub_editor.all_segments)
                    and str(self.sub_editor.all_segments[self.sub_editor.current_index].get("id")) == str(seg_id)
                ):
                    te = self.sub_editor.current_editor.text_edit
                    te.blockSignals(True)
                    try:
                        te.setPlainText(text)
                    finally:
                        te.blockSignals(False)
                self.sub_editor.sync_to_controller()
                if getattr(self, "timeline_controller", None) is not None:
                    self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)
                if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
                    self.video_player.refresh_current_subtitle()
                if getattr(self, "project_service", None):
                    self.project_service.mark_dirty()

        _worker_cleaned_up = False
        def on_worker_finished():
            nonlocal _worker_cleaned_up
            if _worker_cleaned_up:
                return
            _worker_cleaned_up = True
            was_cancelled = getattr(self._batch_scan_worker, "_is_cancelled", False) if self._batch_scan_worker else False
            self._batch_scan_worker = None
            progress.close()
            self.sub_editor.render_page()
            if saved_any:
                self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
                if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
                    self.video_player.refresh_current_subtitle()
            self._update_timeline_batch_scan_button()
            self._sync_translation_batch_ui()
            if saved_any and hasattr(self, "_save_current_project") and hasattr(self, "revision_tracker"):
                self._save_current_project(reason="batch_scan", notify_user=False)
            if was_cancelled:
                Toast.show_info(self, "Đã hủy nhận diện âm thanh.")
            else:
                if scan_errors:
                    Toast.show_error(self, f"Nhận diện được {len(segments_data) - len(scan_errors)}/{len(segments_data)} câu. {scan_errors[0]}")
                    if len(segments_data) == 1 and failed_seg_ids and hasattr(self.sub_editor, "show_scan_recovery_banner"):
                        self.sub_editor.show_scan_recovery_banner(failed_seg_ids[0], scan_errors[0])
                else:
                    if hasattr(self.sub_editor, "hide_scan_recovery_banner"):
                        self.sub_editor.hide_scan_recovery_banner()
                    Toast.show_success(self, f"Đã nhận diện xong {len(segments_data)} câu!")

        def on_error(err):
            nonlocal _worker_cleaned_up
            if _worker_cleaned_up:
                return
            _worker_cleaned_up = True
            self._batch_scan_worker = None
            progress.close()
            self.sub_editor.render_page()
            self._update_timeline_batch_scan_button()
            Toast.show_error(self, f"Lỗi quét âm thanh: {err}")

        def on_segment_error(sid, error):
            failed_seg_ids.append(sid)
            scan_errors.append(error)

        self._batch_scan_worker.detailed_progress_signal.connect(on_detailed_progress)
        self._batch_scan_worker.segment_completed_signal.connect(on_segment_completed)
        self._batch_scan_worker.segment_error_signal.connect(on_segment_error)
        self._batch_scan_worker.finished_signal.connect(on_worker_finished)
        self._batch_scan_worker.finished.connect(on_worker_finished)
        self._batch_scan_worker.error_signal.connect(on_error)
        self._batch_scan_worker.start()

    def _sync_live_subtitle_on_undo_redo(self):
        segs = getattr(self.sub_editor, "all_segments", []) or []
        if not segs:
            self.sub_editor.current_index = -1
            if getattr(self, "selection_controller", None) is not None:
                from core.subtitle.selection_controller import SelectionSource
                self.selection_controller.clear_selection(SelectionSource.PROGRAMMATIC)
            if hasattr(self.sub_editor, "update_empty_state"):
                self.sub_editor.update_empty_state()
        elif self.sub_editor.current_index >= len(segs):
            valid_idx = len(segs) - 1
            if getattr(self, "selection_controller", None) is not None:
                from core.subtitle.selection_controller import SelectionSource
                self.selection_controller.select(
                    valid_idx, segs[valid_idx].get("id"), SelectionSource.PROGRAMMATIC
                )
            else:
                self.sub_editor.current_index = valid_idx
                self.sub_editor._load_current_editor()

        controller = getattr(self, "timeline_controller", None)
        if controller is not None:
            controller.sync_from_editor_segments(segs)
        if hasattr(self, "video_player") and hasattr(self.video_player, "sub_controller"):
            self.video_player.sub_controller.update_live_data(segs)
        if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
            self.video_player.refresh_current_subtitle()
        self._update_timeline_batch_scan_button()
        if getattr(self, "quality_inspector_panel", None) is not None:
            self.quality_inspector_panel.set_segments(segs)
            self.quality_inspector_panel.refresh()
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)
        if hasattr(self, "page_subtitle_review") and self.page_subtitle_review is not None:
            self._sync_review_page_from_live_data(preserve_position=True)
        if (
            getattr(self, "project_service", None) is not None
            and getattr(self.project_service, "current_project", None) is not None
            and not getattr(getattr(self.project_service.current_project, "state", None), "dirty", False)
            and callable(getattr(self.project_service, "mark_dirty", None))
        ):
            self.project_service.mark_dirty()

    def _is_workspace_mode_active(self) -> bool:
        coord = getattr(self, "playback_coordinator", None)
        return coord is None or coord.is_workspace_mode()

    def _is_pip_sync_active(self) -> bool:
        pip = getattr(self, "pip_window", None)
        return pip is not None and pip.isVisible() and self._is_workspace_mode_active()

    def _on_pip_video_frame_changed(self, frame):
        if self._is_pip_sync_active():
            self.pip_window.set_video_frame(frame)

    def _on_pip_play_pause_requested(self):
        if self._is_workspace_mode_active() and hasattr(self, "video_player") and self.video_player:
            self.video_player.toggle_playback()

    def _on_pip_seek_requested(self, pos_ms: int):
        if self._is_workspace_mode_active() and hasattr(self, "video_player") and self.video_player:
            self.video_player.set_position(pos_ms)

    def _run_in_workspace_only(self, fn):
        if not self._is_workspace_mode_active():
            return
        fn()

    def _setup_global_shortcuts(self):
        self.shortcut_undo = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.shortcut_undo.activated.connect(self.undo_manager.undo)
        self.shortcut_redo = QShortcut(QKeySequence("Ctrl+Y"), self)
        self.shortcut_redo.activated.connect(self.undo_manager.redo)
        self.shortcut_merge = QShortcut(QKeySequence("Ctrl+M"), self)
        self.shortcut_merge.activated.connect(
            lambda: self._run_in_workspace_only(self.sub_editor.trigger_merge)
        )
        self.shortcut_split = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        self.shortcut_split.activated.connect(
            lambda: self._run_in_workspace_only(
                lambda: self.sub_editor.trigger_split(self.video_player.get_current_time_ms())
            )
        )
        self.shortcut_split_k = QShortcut(QKeySequence("Ctrl+K"), self)
        self.shortcut_split_k.activated.connect(
            lambda: self._run_in_workspace_only(self.trigger_split_at_playhead)
        )
        self.shortcut_insert_timing = QShortcut(QKeySequence("Insert"), self)
        self.shortcut_insert_timing.activated.connect(
            lambda: self._run_in_workspace_only(self._on_add_manual_timing_triggered)
        )
        self.shortcut_mark_in = QShortcut(QKeySequence("["), self)
        self.shortcut_mark_in.activated.connect(
            lambda: self._run_in_workspace_only(self._on_manual_mark_in)
        )
        self.shortcut_mark_out = QShortcut(QKeySequence("]"), self)
        self.shortcut_mark_out.activated.connect(
            lambda: self._run_in_workspace_only(self._on_manual_mark_out)
        )
        self.shortcut_timing_sync = QShortcut(QKeySequence("Ctrl+Shift+T"), self)
        self.shortcut_timing_sync.activated.connect(
            lambda: self._run_in_workspace_only(self._action_open_timing_sync_dialog)
        )
        self.shortcut_ripple_playhead = QShortcut(QKeySequence("Ctrl+Shift+J"), self)
        self.shortcut_ripple_playhead.activated.connect(
            lambda: self._run_in_workspace_only(self._action_ripple_shift_to_playhead)
        )
        self.shortcut_help = QShortcut(QKeySequence("F1"), self)
        self.shortcut_help.setContext(Qt.ApplicationShortcut)
        self.shortcut_help.activated.connect(self.action_show_hotkeys)
        self.shortcut_reload = QShortcut(QKeySequence("Ctrl+Shift+R"), self)
        self.shortcut_reload.setContext(Qt.ApplicationShortcut)
        self.shortcut_reload.activated.connect(self.action_reload_app)
        self.shortcut_hard_reload = QShortcut(QKeySequence("Ctrl+Shift+Alt+R"), self)
        self.shortcut_hard_reload.setContext(Qt.ApplicationShortcut)
        self.shortcut_hard_reload.activated.connect(lambda: self.action_reload_app(hard_restart=True))
        QApplication.instance().installEventFilter(self)

    def _register_help_shortcuts(self):
        for shortcut, action_id, label in (
            (self.shortcut_new, "new_project", "New Project"),
            (self.shortcut_open, "open_project", "Open Project"),
            (self.shortcut_save, "save_project", "Save Project"),
            (self.shortcut_export, "export_subtitles", "Export Subtitles"),
            (self.shortcut_undo, "undo", "Undo"),
            (self.shortcut_redo, "redo", "Redo"),
            (self.shortcut_merge, "merge", "Merge"),
            (self.shortcut_split, "split", "Split"),
            (self.shortcut_split_k, "split_at_playhead", "Split at Playhead"),
            (self.shortcut_insert_timing, "add_manual_timing", "Add Manual Timing"),
            (self.shortcut_mark_in, "manual_mark_in", "Mark In (Start Timing)"),
            (self.shortcut_mark_out, "manual_mark_out", "Mark Out (Create Timing)"),
            (self.shortcut_timing_sync, "timing_sync", "Timing Sync Dialog"),
            (self.shortcut_ripple_playhead, "ripple_shift_playhead", "Ripple Shift to Playhead"),
            (self.shortcut_reload, "reload_app", "Reload App"),
            (self.shortcut_help, "help.hotkeys", "Open Hotkeys Cheatsheet"),
            (self.sub_editor.shortcut_prev, "previous_subtitle", "Previous Subtitle"),
            (self.sub_editor.shortcut_next, "next_subtitle", "Next Subtitle"),
        ):
            self.shortcut_provider.register_shortcut(shortcut, action_id, label)

    def _is_any_background_task_running_for_reload(self) -> bool:
        if hasattr(self, "_is_any_ai_process_running") and self._is_any_ai_process_running():
            return True
        for attr in ("_audio_export_worker", "worker", "hardsub_worker"):
            worker = getattr(self, attr, None)
            if worker is not None and callable(getattr(worker, "isRunning", None)) and worker.isRunning():
                return True
        return False

    def action_reload_app(self, *, hard_restart: bool = False) -> bool:
        """Lưu trạng thái hiện tại và tải lại cửa sổ tại chỗ (Ctrl+Shift+R) hoặc khởi động lại tiến trình (Ctrl+Shift+Alt+R)."""
        from ui.toast import Toast

        if self._is_any_background_task_running_for_reload():
            Toast.show_warning(
                self,
                "Không thể tải lại ứng dụng khi tiến trình AI hoặc xuất tệp đang chạy.",
            )
            return False

        # Đóng các hộp thoại modal đang mở (nếu có) trước khi tải lại cửa sổ để tránh kẹt vòng lặp exec() lồng nhau
        try:
            app = QApplication.instance()
            if app is not None:
                for w in list(app.topLevelWidgets()):
                    if w is not self and isinstance(w, QDialog) and w.isVisible():
                        w.reject()
        except Exception:
            pass

        target_path = ""
        project_dir = getattr(getattr(self, "project_service", None), "project_dir", None)
        if project_dir and os.path.isdir(str(project_dir)):
            target_path = str(project_dir)
        elif hasattr(self, "_resolve_active_export_video_path"):
            video_path = self._resolve_active_export_video_path()
            if video_path and os.path.isfile(video_path):
                target_path = video_path

        flush_before_close = getattr(self, "_flush_canonical_save_before_close", None)
        if callable(flush_before_close):
            try:
                flush_before_close()
            except Exception:
                pass

        proj = getattr(getattr(self, "project_service", None), "current_project", None)
        is_project_dirty = bool(
            (getattr(self, "revision_tracker", None) and self.revision_tracker.is_dirty)
            or (getattr(getattr(proj, "state", None), "dirty", False) is True)
        )
        if proj is not None and is_project_dirty:
            if not self.action_save_project():
                return False

        self._reload_target_path = target_path
        self._reload_active_nav_index = getattr(self, "_active_nav_index", None)

        in_process_callback = getattr(self, "_in_process_reload_callback", None)
        if not hard_restart and callable(in_process_callback):
            self._reload_requested = False
            in_process_callback(self)
            return True

        self._reload_requested = True
        self.close()
        return True

    @property
    def generation_dock(self):
        return getattr(self, "overlay_host", None)

    @generation_dock.setter
    def generation_dock(self, val):
        self.overlay_host = val

    @Slot()
    def _toggle_ai_drawer(self):
        from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPoint
        if self.drawer_anim.state() == QAbstractAnimation.Running:
            return
            
        top_offset = self.topbar.height() if hasattr(self, 'topbar') and self.topbar.isVisible() else 42
        avail_h = self.height() - top_offset
        margin = 16
        w = 620
        drawer_height = avail_h - margin * 2
        open_x = self.width() - w - margin
        close_x = self.width()
        
        # Ensure exact geometry before animating
        self.overlay_host.move(0, top_offset)
        self.overlay_host.resize(self.width(), avail_h)
        self.generation_drawer.resize(w, drawer_height)
        
        if self.overlay_host.isVisible():
            self.drawer_anim.setDirection(QAbstractAnimation.Backward)
            self._set_drawer_toggle_icon(False)
        else:
            self.generation_drawer.move(close_x, margin)
            self.overlay_host.show()
            # Docks (e.g. timeline_dock) are created after overlay_host and would
            # otherwise stack above it; the overlay must be the top-most child.
            self.overlay_host.raise_()
            self.btn_drawer_toggle.raise_()
            self.drawer_anim.setDuration(250)
            self.drawer_anim.setEasingCurve(QEasingCurve.OutCubic)
            self.drawer_anim.setStartValue(QPoint(close_x, margin))
            self.drawer_anim.setEndValue(QPoint(open_x, margin))
            self.drawer_anim.setDirection(QAbstractAnimation.Forward)
            self._set_drawer_toggle_icon(True)
        self.drawer_anim.start()

    def _set_drawer_toggle_icon(self, drawer_visible: bool):
        icon_name = "chevron-right" if drawer_visible else "chevron-left"
        self.btn_drawer_toggle.setIcon(get_icon(icon_name, Theme.TEXT_PRIMARY, 14))
        self.btn_drawer_toggle.setIconSize(QSize(14, 14))

    @Slot(object)
    def _on_drawer_anim_step(self, pos):
        self._update_drawer_handle_position()

    @Slot()
    def _on_drawer_anim_finished(self):
        from PySide6.QtCore import QAbstractAnimation
        if self.drawer_anim.direction() == QAbstractAnimation.Backward:
            self.overlay_host.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "spotlight_overlay") and self.spotlight_overlay:
            self.spotlight_overlay.setGeometry(self.rect())
            self.spotlight_overlay.raise_()
        top_offset = self.topbar.height() if hasattr(self, 'topbar') and self.topbar.isVisible() else 42
        avail_h = self.height() - top_offset
        if hasattr(self, 'overlay_host'):
            self.overlay_host.move(0, top_offset)
            self.overlay_host.resize(self.width(), avail_h)
            
            # Reposition drawer surface if visible AND not animating
            from PySide6.QtCore import QAbstractAnimation
            if self.overlay_host.isVisible() and self.drawer_anim.state() != QAbstractAnimation.Running:
                margin = 16
                w = 580
                drawer_height = avail_h - margin * 2
                open_x = self.width() - w - margin
                self.generation_drawer.resize(w, drawer_height)
                self.generation_drawer.move(open_x, margin)
                
        self._update_drawer_handle_position()

    def _update_drawer_handle_position(self):
        if not hasattr(self, "btn_drawer_toggle"):
            return
        if hasattr(self, "generation_drawer") and self.generation_drawer.isVisible():
            drawer_x = (self.overlay_host.x() if hasattr(self, 'overlay_host') else 0) + self.generation_drawer.x()
            drawer_y = (self.overlay_host.y() if hasattr(self, 'overlay_host') else 0) + self.generation_drawer.y()
            x = max(0, drawer_x - self.btn_drawer_toggle.width())
            y = drawer_y + max(0, (self.generation_drawer.height() - self.btn_drawer_toggle.height()) // 2)
        else:
            x = self.width() - self.btn_drawer_toggle.width()
            y = max(0, (self.height() - self.btn_drawer_toggle.height()) // 2)
        self.btn_drawer_toggle.move(max(0, x), y)
        self.btn_drawer_toggle.raise_()

    def _apply_window_corner_preference(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import c_int, byref
            hwnd = int(self.winId())
            DWMWA_USE_IMMERSIVE_DARK_MODE = 20
            dark_mode = c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                byref(dark_mode),
                ctypes.sizeof(c_int),
            )
            # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2, DWMWCP_DONOTROUND = 1
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            DWMWCP_ROUND = 2
            DWMWCP_DONOTROUND = 1
            pref = DWMWCP_DONOTROUND if self.isMaximized() else DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                byref(c_int(pref)),
                ctypes.sizeof(c_int),
            )
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_window_corner_preference()

    def _toggle_maximize(self):
        screen_geo = QApplication.primaryScreen().availableGeometry()
        is_full_or_max = self.isMaximized() or (self.width() >= screen_geo.width() - 4 and self.height() >= screen_geo.height() - 4)
        if is_full_or_max:
            self.showNormal()
            if hasattr(self, "_normal_geometry") and self._normal_geometry.isValid() and self._normal_geometry.width() < screen_geo.width() - 50:
                self.setGeometry(self._normal_geometry)
            else:
                self.resize(1366, 768)
                self.center_on_screen()
            if hasattr(self, "btn_maximize"):
                self.btn_maximize.setText("🗖")
        else:
            self._normal_geometry = self.geometry()
            self.showMaximized()
            if hasattr(self, "btn_maximize"):
                self.btn_maximize.setText("🗗")
        self._apply_window_corner_preference()

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            if hasattr(self, "btn_maximize"):
                self.btn_maximize.setText("🗗" if self.isMaximized() else "🗖")
            self._apply_window_corner_preference()
        super().changeEvent(event)

    def trigger_split_at_playhead(self):
        if not self._is_workspace_mode_active():
            return
        focus_widget = QApplication.focusWidget()
        if isinstance(focus_widget, (QTextEdit, QLineEdit, QPlainTextEdit)):
            return
        if not hasattr(self, "video_player") or not hasattr(self, "sub_editor"):
            return
        playhead_ms = self.video_player.get_current_time_ms()
        self.sub_editor.trigger_split(playhead_ms)
        if hasattr(self, "timeline_widget") and hasattr(self, "timeline_data_provider"):
            dur_ms = self.video_player.get_video_duration_ms()
            self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, dur_ms)
            self.timeline_widget.load_project_data(
                dur_ms,
                self.timeline_data_provider.get_all_segments(),
                getattr(self.timeline_widget.container.waveform, "waveform_data", None)
            )

    def replay_focused_segment(self):
        if not self._is_workspace_mode_active():
            return
        focus_widget = QApplication.focusWidget()
        if isinstance(focus_widget, (QTextEdit, QLineEdit, QPlainTextEdit)):
            return
        idx = getattr(self.sub_editor, "current_index", -1) if hasattr(self, "sub_editor") else -1
        if 0 <= idx < len(getattr(self.sub_editor, "all_segments", [])):
            seg = self.sub_editor.all_segments[idx]
            from ui.SubEditor import time_str_to_ms
            start_ms = time_str_to_ms(seg.get("start", 0)) if "start" in seg else seg.get("start_ms", 0)
            end_ms = time_str_to_ms(seg.get("end", 0)) if "end" in seg else seg.get("end_ms", 0)
            if hasattr(self, "video_player") and self.video_player and end_ms > start_ms:
                self.video_player.play_segment(start_ms, end_ms)
                return
        if hasattr(self, "video_sync") and self.video_sync:
            self.video_sync.play_selected_segment()

    def _on_timeline_pause_playback_requested(self):
        vp = getattr(self, "video_player", None)
        if vp is None:
            return
        if hasattr(vp, "cancel_segment_playback"):
            vp.cancel_segment_playback(pause=True)
        if hasattr(vp, "player") and hasattr(vp.player, "pause"):
            vp.player.pause()
        aux = getattr(vp, "_aux_player", None)
        if aux is not None and hasattr(aux, "pause"):
            aux.pause()

    def _get_current_playhead_ms(self) -> int:
        try:
            if hasattr(self, "video_player") and self.video_player is not None:
                if hasattr(self.video_player, "get_current_time_ms"):
                    vp_pos = int(self.video_player.get_current_time_ms())
                    if vp_pos > 0:
                        return vp_pos
                if hasattr(self.video_player, "player") and hasattr(self.video_player.player, "position"):
                    vp_pos = int(self.video_player.player.position())
                    if vp_pos > 0:
                        return vp_pos
        except Exception:
            pass
        try:
            if hasattr(self, "timeline_controller") and getattr(self.timeline_controller, "state_manager", None):
                sm_pos = int(self.timeline_controller.state_manager.playhead_ms)
                if sm_pos > 0:
                    return sm_pos
        except Exception:
            pass
        try:
            if hasattr(self, "timeline_widget") and self.timeline_widget is not None:
                return max(0, int(getattr(self.timeline_widget, "_current_playhead_ms", 0) or 0))
        except Exception:
            pass
        return 0

    def _get_current_video_duration_ms(self) -> int:
        dur = 0
        try:
            dur = getattr(self.timeline_widget, "duration_ms", 0)
        except Exception:
            pass
        if not dur and hasattr(self, "generation_panel"):
            try:
                dur = getattr(self.generation_panel, "video_duration_ms", 0)
            except Exception:
                pass
        if not dur and hasattr(self, "video_player") and hasattr(self.video_player, "player"):
            try:
                dur = self.video_player.player.duration()
            except Exception:
                pass
        return int(dur or 3600000)

    def _on_manual_range_timing_requested(self, start_ms: int, end_ms: int):
        idx = self.sub_editor.trigger_add(start_ms, self._get_current_video_duration_ms(), end_ms=end_ms)
        if idx >= 0:
            self._record_latest_generated_indices([idx])
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "clear_gap_selection"):
                self.timeline_widget.clear_gap_selection()
            if getattr(self, "timeline_controller", None):
                self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)
            if getattr(self, "project_service", None):
                self.project_service.mark_dirty()
            if hasattr(self, "_update_timeline_batch_scan_button"):
                self._update_timeline_batch_scan_button()
            self._sync_translation_batch_ui()

    def _resolve_active_export_video_path(self) -> str:
        candidates = []
        project = getattr(getattr(self, "project_service", None), "current_project", None)
        if project is not None:
            candidates.append(getattr(getattr(project, "source", None), "video_path", None))
        if hasattr(self, "queue_mgr") and self.queue_mgr:
            candidates.append(getattr(self.queue_mgr, "active_vid", None))
        if hasattr(self, "video_player") and self.video_player:
            candidates.append(getattr(self.video_player, "_original_video_path", None))
        for path in candidates:
            if path and os.path.isfile(str(path)):
                return str(path)
        return ""

    def _collect_exportable_segments(self) -> list[tuple[int, int, int]]:
        from ui.SubEditor import time_str_to_ms

        indices = self._get_selected_sub_indices() if hasattr(self, "_get_selected_sub_indices") else []
        all_segs = getattr(getattr(self, "sub_editor", None), "all_segments", None) or []
        collected: list[tuple[int, int, int]] = []
        for idx in indices:
            if not (0 <= idx < len(all_segs)):
                continue
            seg = all_segs[idx]
            raw_s = seg.get("start_ms", seg.get("start", 0))
            raw_e = seg.get("end_ms", seg.get("end", 0))
            start_ms = int(raw_s) if isinstance(raw_s, (int, float)) and not isinstance(raw_s, bool) else int(time_str_to_ms(str(raw_s or "00:00:00,000")))
            end_ms = int(raw_e) if isinstance(raw_e, (int, float)) and not isinstance(raw_e, bool) else int(time_str_to_ms(str(raw_e or "00:00:00,000")))
            if 0 <= start_ms < end_ms:
                stt = int(seg.get("stt") or (idx + 1))
                collected.append((stt, start_ms, end_ms))
        collected.sort(key=lambda item: (item[0], item[1], item[2]))
        return collected

    def _resolve_export_audio_filter(self) -> tuple[str | None, str]:
        moan_filter_enabled = False
        vp = getattr(self, "video_player", None)
        if vp is not None and hasattr(vp, "is_moan_filter_enabled"):
            moan_filter_enabled = bool(vp.is_moan_filter_enabled())
        else:
            tl = getattr(self, "timeline_widget", None)
            tl_btn = getattr(tl, "moan_filter_button", None) if tl is not None else None
            if tl_btn is not None and hasattr(tl_btn, "isChecked"):
                moan_filter_enabled = bool(tl_btn.isChecked())
            else:
                gp = getattr(self, "generation_panel", None)
                gp_chk = getattr(gp, "chk_moan_filter", None) if gp is not None else None
                if gp_chk is not None and hasattr(gp_chk, "isChecked"):
                    moan_filter_enabled = bool(gp_chk.isChecked())

        audio_filter: str | None = None
        if moan_filter_enabled:
            from core.media.segment_audio_exporter import build_preview_moan_suppress_filter

            audio_filter = build_preview_moan_suppress_filter() or None
        filter_mode_label = "Giảm chói / Rõ thoại" if audio_filter else "âm thanh gốc"
        return audio_filter, filter_mode_label

    def _on_timeline_moan_filter_toggled(self, checked: bool):
        from PySide6.QtCore import QSignalBlocker

        enabled = bool(checked)
        gen_panel = getattr(self, "generation_panel", None)
        chk = getattr(gen_panel, "chk_moan_filter", None) if gen_panel is not None else None
        if chk is not None:
            with QSignalBlocker(chk):
                chk.setChecked(enabled)
        vp = getattr(self, "video_player", None)
        if vp is not None and hasattr(vp, "set_moan_filter_enabled"):
            vp.set_moan_filter_enabled(enabled)
        project_service = getattr(self, "project_service", None)
        if project_service is None and gen_panel is not None:
            project_service = getattr(getattr(gen_panel, "generation_service", None), "project_service", None)
        project = getattr(project_service, "current_project", None)
        timing = getattr(getattr(project, "state", None), "timing", None)
        if timing is not None and hasattr(timing, "moan_filter"):
            if bool(getattr(timing, "moan_filter", False)) != enabled:
                timing.moan_filter = enabled
                if hasattr(project_service, "mark_dirty"):
                    project_service.mark_dirty()
        if hasattr(self, "_refresh_workspace_model_banner"):
            self._refresh_workspace_model_banner()

    @staticmethod
    def _build_srt_payload_from_records(
        records: list[tuple[int, int, int, str, list[str]]],
    ) -> str:
        from ui.SubEditor import ms_to_time_str

        lines = []
        for idx, (stt, start_ms, end_ms, text, warning_notes) in enumerate(records, start=1):
            clean = "" if text == "[ Chưa có nội dung ]" else str(text or "")
            if warning_notes:
                header = f"[WARNING #{stt}: {' | '.join(warning_notes)}]"
                body = f"{header}\n{clean}" if clean else header
            else:
                body = clean
            lines.append(
                f"{idx}\n{ms_to_time_str(start_ms)} --> {ms_to_time_str(end_ms)}\n{body}\n"
            )
        return "\n".join(lines).strip() + "\n"

    def _collect_exportable_records_by_indices(
        self,
        indices,
        warning_notes_map: dict[int, list[str]] | None = None,
    ) -> list[tuple[int, int, int, str, list[str]]]:
        from ui.SubEditor import time_str_to_ms

        all_segs = getattr(getattr(self, "sub_editor", None), "all_segments", None) or []
        notes_lookup = warning_notes_map or {}
        collected: list[tuple[int, int, int, str, list[str]]] = []
        seen: set[int] = set()
        for raw_idx in indices or []:
            idx = int(raw_idx)
            if idx in seen or not (0 <= idx < len(all_segs)):
                continue
            seen.add(idx)
            seg = all_segs[idx]
            raw_s = seg.get("start_ms", seg.get("start", 0))
            raw_e = seg.get("end_ms", seg.get("end", 0))
            start_ms = (
                int(raw_s)
                if isinstance(raw_s, (int, float)) and not isinstance(raw_s, bool)
                else int(time_str_to_ms(str(raw_s or "00:00:00,000")))
            )
            end_ms = (
                int(raw_e)
                if isinstance(raw_e, (int, float)) and not isinstance(raw_e, bool)
                else int(time_str_to_ms(str(raw_e or "00:00:00,000")))
            )
            if 0 <= start_ms < end_ms:
                stt = int(seg.get("stt") or (idx + 1))
                # Always take the live text currently displayed in Editor.
                editor_text = str(seg.get("text", "") or "")
                if editor_text == "[ Chưa có nội dung ]":
                    editor_text = ""
                notes = list(notes_lookup.get(idx, []))
                collected.append((stt, start_ms, end_ms, editor_text, notes))
        collected.sort(key=lambda item: (item[0], item[1], item[2]))
        return collected

    def _on_export_quality_warnings_requested(self, warning_notes_map: dict):
        from ui.toast import Toast

        if not isinstance(warning_notes_map, dict) or not warning_notes_map:
            Toast.show_info(self, "Không có câu Warning nào để xuất.")
            return
        records = MainWindow._collect_exportable_records_by_indices(
            self, sorted(warning_notes_map.keys()), warning_notes_map=warning_notes_map
        )
        if not records:
            Toast.show_info(self, "Không có câu Warning hợp lệ để xuất âm thanh & phụ đề.")
            return
        MainWindow._run_segment_audio_and_srt_export(
            self,
            records,
            default_include_srt=True,
            default_merge=False,
            dialog_title="Xuất Audio & Subtitle (Warnings)",
            srt_checkbox_label="Xuất kèm 1 file Subtitle tổng hợp (.srt, kèm ghi chú Warning && mốc gốc)",
            context_label="Warning",
            file_prefix="warning",
        )

    def _on_fix_quality_small_gaps_requested(self):
        from core.subtitle import SubtitleQualityAnalyzer
        from ui.toast import Toast

        sub_editor = getattr(self, "sub_editor", None)
        if not sub_editor or not getattr(sub_editor, "all_segments", None):
            Toast.show_info(self, "Không có phụ đề để tự động sửa khoảng hở nhỏ.")
            return
        fixed_segments, fixed_count = SubtitleQualityAnalyzer.fix_small_gaps(sub_editor.all_segments)
        if fixed_count == 0:
            Toast.show_info(self, "Không có khoảng hở nhỏ (1–99ms) nào cần sửa.")
            return
        sub_editor.all_segments = fixed_segments
        sub_editor.render_page()
        sub_editor.live_edit_applied.emit(sub_editor.all_segments)
        if getattr(self, "project_service", None):
            self.project_service.mark_dirty()
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(sub_editor.all_segments)
            self.quality_inspector_panel.refresh()
        Toast.show_success(self, f"Đã tự động sửa {fixed_count} khoảng hở nhỏ (< 100ms)!")

    def _get_selected_editor_indices(self) -> list[int]:
        sub_editor = getattr(self, "sub_editor", None)
        segments = getattr(sub_editor, "all_segments", None) if sub_editor is not None else None
        if not sub_editor or not segments:
            return []
        total = len(segments)

        if hasattr(self, "_get_selected_sub_indices"):
            try:
                delegated = sorted(
                    {
                        int(i)
                        for i in (self._get_selected_sub_indices() or ())
                        if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < total
                    }
                )
                if delegated:
                    return delegated
            except Exception:
                pass

        # Safe fallback for lightweight test stubs without full _get_selected_sub_indices wiring
        indices: set[int] = set()
        sel_ctrl = getattr(self, "selection_controller", None)
        if sel_ctrl is not None:
            for i in getattr(sel_ctrl, "selected_indices", ()) or ():
                if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < total:
                    indices.add(int(i))
        if len(indices) <= 1:
            tl = getattr(self, "timeline_widget", None)
            track = getattr(getattr(tl, "container", None), "track", None)
            track_ids = set(getattr(track, "selected_ids", ()) or ())
            if track_ids:
                track_hits = {
                    i
                    for i, seg in enumerate(segments)
                    if seg.get("id") in track_ids
                    or str(seg.get("id") or seg.get("stt") or (i + 1)) in track_ids
                }
                if len(track_hits) > len(indices):
                    indices = track_hits
        if len(indices) <= 1:
            for attr in ("_get_selected_source_indices", "get_selected_source_indices", "get_selected_or_current_indices"):
                fn = getattr(sub_editor, attr, None)
                if callable(fn):
                    try:
                        tbl_hits = {
                            int(i)
                            for i in (fn() or ())
                            if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < total
                        }
                        if len(tbl_hits) > len(indices) or (not indices and tbl_hits):
                            indices = tbl_hits
                            break
                    except Exception:
                        pass
        if not indices:
            cur = getattr(sub_editor, "current_index", -1)
            if isinstance(cur, int) and not isinstance(cur, bool) and 0 <= cur < total:
                indices.add(cur)
        return sorted(i for i in indices if 0 <= i < total)

    def _resolve_active_playhead_ms(self) -> int:
        tl = getattr(self, "timeline_widget", None)
        if tl is not None and hasattr(tl, "_resolve_current_playhead_ms"):
            try:
                return int(tl._resolve_current_playhead_ms())
            except Exception:
                pass
        vp = getattr(self, "video_player", None)
        if vp is not None and hasattr(vp, "get_current_time_ms"):
            try:
                return max(0, int(vp.get_current_time_ms()))
            except Exception:
                pass
        return 0

    def _resolve_active_media_duration_ms(self) -> int:
        vp = getattr(self, "video_player", None)
        if vp is not None and hasattr(vp, "player") and vp.player is not None:
            try:
                dur = int(vp.player.duration() or 0)
                if dur > 0:
                    return dur
            except Exception:
                pass
        tl = getattr(self, "timeline_widget", None)
        if tl is not None:
            return max(0, int(getattr(tl, "duration_ms", 0) or 0))
        return 0

    def _apply_synced_segments(self, updated_segments: list[dict], toast_message: str):
        from core.subtitle.edit_timing_command import EditTimingCommand
        from ui.toast import Toast

        sub_editor = self.sub_editor
        old_segments = getattr(sub_editor, "all_segments", None)
        undo_mgr = getattr(self, "undo_manager", None)

        used_undo = False
        if (
            isinstance(old_segments, list)
            and len(old_segments) == len(updated_segments)
            and undo_mgr is not None
            and hasattr(undo_mgr, "undo_stack")
            and hasattr(undo_mgr, "push")
        ):
            changes = []
            for idx, (old_seg, new_seg) in enumerate(zip(old_segments, updated_segments)):
                if (
                    old_seg.get("start") != new_seg.get("start")
                    or old_seg.get("end") != new_seg.get("end")
                    or old_seg.get("start_ms") != new_seg.get("start_ms")
                    or old_seg.get("end_ms") != new_seg.get("end_ms")
                ):
                    changes.append(
                        {
                            "index": idx,
                            "old_start": old_seg.get("start"),
                            "old_end": old_seg.get("end"),
                            "new_start": new_seg.get("start"),
                            "new_end": new_seg.get("end"),
                        }
                    )
            if changes:
                undo_mgr.push(EditTimingCommand(changes, data_provider=old_segments))
                used_undo = True

        if not used_undo:
            sub_editor.all_segments = updated_segments
            sub_editor.render_page()
            sub_editor.live_edit_applied.emit(sub_editor.all_segments)

        if getattr(self, "project_service", None):
            self.project_service.mark_dirty()
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(sub_editor.all_segments)
            self.quality_inspector_panel.refresh()
        Toast.show_success(self, toast_message)

    def _action_ripple_shift_to_playhead(self):
        from core.subtitle.timing_sync import ripple_shift_to_playhead
        from ui.toast import Toast

        sub_editor = getattr(self, "sub_editor", None)
        if not sub_editor or not getattr(sub_editor, "all_segments", None):
            Toast.show_info(self, "Chưa có phụ đề để dịch mốc.")
            return
        selected = self._get_selected_editor_indices()
        if not selected:
            Toast.show_info(self, "Hãy chọn 1 câu làm mốc rồi bấm Dịch → Kim (Ctrl+Shift+J).")
            return
        anchor = selected[0]
        playhead_ms = self._resolve_active_playhead_ms()
        updated, delta_ms, count = ripple_shift_to_playhead(
            sub_editor.all_segments,
            anchor,
            playhead_ms,
            max_duration_ms=self._resolve_active_media_duration_ms(),
        )
        if count == 0 or delta_ms == 0:
            Toast.show_info(self, f"Câu #{anchor + 1} đã nằm đúng vị trí Kim Playhead.")
            return
        self._apply_synced_segments(
            updated,
            f"Đã dịch dây chuyền {count} câu (từ câu #{anchor + 1}) thêm {delta_ms:+d}ms theo Kim Playhead!",
        )

    def _action_open_timing_sync_dialog(self):
        from core.subtitle.timing_sync import (
            extract_speech_intervals_from_peaks,
            shift_segments,
            snap_segments_to_speech,
            two_point_sync,
        )
        from ui.dialogs.timing_sync_dialog import TimingSyncDialog
        from ui.toast import Toast

        sub_editor = getattr(self, "sub_editor", None)
        if not sub_editor or not getattr(sub_editor, "all_segments", None):
            Toast.show_info(self, "Chưa có phụ đề để đồng bộ Timing.")
            return
        tl = getattr(self, "timeline_widget", None)
        waveform = getattr(getattr(tl, "container", None), "waveform", None)
        peaks = getattr(waveform, "waveform_data", None)
        has_waveform = peaks is not None and len(peaks) > 0
        dialog = TimingSyncDialog(
            segments=sub_editor.all_segments,
            selected_indices=self._get_selected_editor_indices(),
            playhead_ms=self._resolve_active_playhead_ms(),
            has_waveform=has_waveform,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted or not dialog.result_payload:
            return

        payload = dialog.result_payload
        mode = payload.get("mode")
        max_dur = self._resolve_active_media_duration_ms()

        if mode == "shift":
            delta_ms = int(payload.get("delta_ms", 0))
            scope = payload.get("scope", "all")
            if scope == "selected":
                updated, count = shift_segments(
                    sub_editor.all_segments,
                    delta_ms,
                    indices=payload.get("selected_indices") or [],
                    max_duration_ms=max_dur,
                )
            elif scope == "from_selected":
                updated, count = shift_segments(
                    sub_editor.all_segments,
                    delta_ms,
                    from_index=int(payload.get("anchor_index", 0)),
                    max_duration_ms=max_dur,
                )
            else:
                updated, count = shift_segments(
                    sub_editor.all_segments, delta_ms, max_duration_ms=max_dur
                )
            if count == 0:
                Toast.show_info(self, "Không có câu nào thay đổi mốc thời gian.")
                return
            self._apply_synced_segments(updated, f"Đã dịch mốc {count} câu ({delta_ms:+d}ms)!")

        elif mode == "two_point":
            try:
                updated, scale, count = two_point_sync(
                    sub_editor.all_segments,
                    int(payload["idx1"]),
                    int(payload["target1_ms"]),
                    int(payload["idx2"]),
                    int(payload["target2_ms"]),
                    max_duration_ms=max_dur,
                )
            except ValueError as exc:
                Toast.show_error(self, str(exc))
                return
            if count == 0:
                Toast.show_info(self, "Mốc thời gian không thay đổi.")
                return
            self._apply_synced_segments(
                updated,
                f"Đã khớp 2-Point Sync cho {count} câu (tỷ lệ {scale * 100:.2f}%)!",
            )

        elif mode == "snap_vad":
            if not has_waveform or max_dur <= 0:
                Toast.show_warning(self, "Chưa có dữ liệu sóng âm để tự động khớp (Snap VAD).")
                return
            intervals = extract_speech_intervals_from_peaks(peaks, max_dur)
            if not intervals:
                Toast.show_warning(self, "Không nhận diện được cụm sóng âm rõ ràng trên thanh Waveform.")
                return
            target_idx = (
                payload.get("selected_indices")
                if payload.get("scope") == "selected"
                else None
            )
            updated, count = snap_segments_to_speech(
                sub_editor.all_segments,
                intervals,
                indices=target_idx,
                max_shift_ms=int(payload.get("max_shift_ms", 400)),
                min_gap_ms=int(payload.get("min_gap_ms", 20)),
            )
            if count == 0:
                Toast.show_info(self, "Các câu đã bám sát sóng âm hoặc ngoài biên dịch cho phép.")
                return
            self._apply_synced_segments(updated, f"Đã tự động Snap {count} câu bám sát sóng âm!")

    def _on_export_segment_audio_requested(self):
        from ui.toast import Toast

        indices = (
            self._get_selected_sub_indices()
            if hasattr(self, "_get_selected_sub_indices")
            else []
        )
        records = MainWindow._collect_exportable_records_by_indices(self, indices)
        if not records:
            legacy = (
                self._collect_exportable_segments()
                if hasattr(self, "_collect_exportable_segments")
                else []
            )
            records = [(stt, s_ms, e_ms, "", []) for stt, s_ms, e_ms in legacy]
        if not records:
            Toast.show_info(self, "Chưa chọn đoạn phụ đề hợp lệ để xuất âm thanh.")
            return
        MainWindow._run_segment_audio_and_srt_export(
            self,
            records,
            default_include_srt=True,
            default_merge=False,
            dialog_title="Xuất Audio & Subtitle",
            srt_checkbox_label="Xuất kèm 1 file Subtitle tổng hợp (.srt, giữ mốc gốc)",
        )

    @staticmethod
    def _collect_inter_segment_gap_spans(
        sub_records: list[tuple[int, int, int, str, list[str]]],
        *,
        min_gap_ms: int = 1,
    ) -> list[tuple[int, int, int, int]]:
        ordered = sorted(sub_records, key=lambda r: (int(r[1]), int(r[2]), int(r[0])))
        if len(ordered) < 2:
            return []
        threshold = max(1, int(min_gap_ms))
        spans: list[tuple[int, int, int, int]] = []
        cur_stt = max(1, int(ordered[0][0]))
        cur_start = int(ordered[0][1])
        cur_end = max(cur_start, int(ordered[0][2]))
        for stt_b, s_b, e_b, _t_b, _n_b in ordered[1:]:
            b_stt = max(1, int(stt_b))
            b_start = int(s_b)
            b_end = max(b_start, int(e_b))
            if b_start <= cur_end:
                if b_end >= cur_end:
                    cur_end = b_end
                    cur_stt = b_stt
            else:
                if b_start - cur_end >= threshold:
                    spans.append((cur_stt, b_stt, cur_end, b_start))
                cur_stt = b_stt
                cur_end = b_end
        return spans

    @staticmethod
    def _collect_inter_segment_gap_records(
        sub_records: list[tuple[int, int, int, str, list[str]]],
        *,
        min_gap_ms: int = 1,
    ) -> list[tuple[int, int, int, str, list[str]]]:
        spans = MainWindow._collect_inter_segment_gap_spans(sub_records, min_gap_ms=min_gap_ms)
        gaps: list[tuple[int, int, int, str, list[str]]] = []
        used_stts: set[int] = set()
        next_fallback = 1
        for stt_a, _stt_b, gap_start, gap_end in spans:
            gap_stt = max(1, int(stt_a))
            if gap_stt in used_stts:
                while next_fallback in used_stts:
                    next_fallback += 1
                gap_stt = next_fallback
            used_stts.add(gap_stt)
            next_fallback = max(next_fallback, gap_stt + 1)
            gaps.append((gap_stt, int(gap_start), int(gap_end), "", []))
        return gaps

    def _on_export_inter_segment_gap_audio_requested(self):
        from ui.toast import Toast

        indices = (
            self._get_selected_sub_indices()
            if hasattr(self, "_get_selected_sub_indices")
            else []
        )
        sub_records = MainWindow._collect_exportable_records_by_indices(self, indices)
        if not sub_records:
            legacy = (
                self._collect_exportable_segments()
                if hasattr(self, "_collect_exportable_segments")
                else []
            )
            sub_records = [(stt, s_ms, e_ms, "", []) for stt, s_ms, e_ms in legacy]
        if len(sub_records) < 2:
            Toast.show_info(
                self, "Hãy chọn ít nhất 2 đoạn phụ đề để xuất khoảng âm thanh ở giữa."
            )
            return

        ordered_subs = sorted(sub_records, key=lambda r: (r[1], r[2], r[0]))
        gap_spans = MainWindow._collect_inter_segment_gap_spans(ordered_subs)
        gap_records = MainWindow._collect_inter_segment_gap_records(ordered_subs)
        if not gap_records or not gap_spans:
            Toast.show_info(
                self,
                "Các đoạn phụ đề đã chọn nối sát hoặc chồng nhau, không có khoảng trống để xuất.",
            )
            return

        MainWindow._run_segment_audio_and_srt_export(
            self,
            gap_records,
            default_include_srt=False,
            show_srt_option=False,
            default_merge=False,
            dialog_title="Xuất Audio khoảng trống",
            summary_prefix=f"Xuất {len(gap_records)} khoảng trống giữa {len(ordered_subs)} đoạn sub đã chọn",
            merge_mode_label="Gộp thành 1 file theo thứ tự",
            context_label="khoảng trống",
            file_prefix="gap",
            merged_stts=[ordered_subs[0][0], ordered_subs[-1][0]],
            merge_transition_tick=False,
            merge_gap_spans=gap_spans,
        )

    def _run_segment_audio_and_srt_export(
        self,
        records: list[tuple[int, int, int, str, list[str]]],
        *,
        default_include_srt: bool = True,
        show_srt_option: bool = True,
        default_merge: bool = False,
        dialog_title: str = "Xuất Audio & Subtitle",
        srt_checkbox_label: str = "Xuất kèm 1 file Subtitle tổng hợp (.srt, giữ mốc gốc)",
        summary_prefix: str = "",
        merge_mode_label: str = "Gộp thành 1 file theo STT",
        context_label: str = "",
        file_prefix: str = "merged",
        merged_stts: list[int] | None = None,
        continuous_timeline: bool = False,
        merge_transition_tick: bool = False,
        merge_gap_spans: list[tuple[int, int, int, int]] | None = None,
    ):
        from PySide6.QtWidgets import QDialog, QFileDialog, QProgressDialog, QWidget
        from core.media.segment_audio_exporter import (
            AudioExportItem,
            DEFAULT_EDGE_FADE_MS,
            DEFAULT_MERGE_GAP_MS,
            SegmentAudioExportWorker,
            format_merged_audio_filename,
            format_segment_audio_filename,
        )
        from ui.dialogs.segment_audio_export_dialog import SegmentAudioExportDialog
        from ui.toast import Toast

        worker = getattr(self, "_audio_export_worker", None)
        if worker is not None and worker.isRunning():
            Toast.show_info(self, "Đang xuất âm thanh, vui lòng chờ hoàn tất.")
            return

        video_path = self._resolve_active_export_video_path()
        if not video_path:
            Toast.show_warning(self, "Không tìm thấy tệp video nguồn để xuất âm thanh.")
            return

        selected = [(stt, s_ms, e_ms) for stt, s_ms, e_ms, _txt, _notes in records]
        source_records = list(records)
        continuous_origin_ms = None
        if continuous_timeline and selected:
            continuous_origin_ms = min(s for _, s, _ in selected)
            continuous_end_ms = max(e for _, _, e in selected)
            merged_stts = [stt for stt, _, _ in selected]
            selected = [(selected[0][0], continuous_origin_ms, continuous_end_ms)]
            records = [(stt, s-continuous_origin_ms, e-continuous_origin_ms, txt, notes)
                       for stt, s, e, txt, notes in source_records]
        if not selected:
            Toast.show_info(self, "Chưa chọn đoạn phụ đề hợp lệ để xuất âm thanh.")
            return

        moan_filter_enabled = False
        vp = getattr(self, "video_player", None)
        if vp is not None and hasattr(vp, "is_moan_filter_enabled"):
            moan_filter_enabled = bool(vp.is_moan_filter_enabled())
        else:
            tl = getattr(self, "timeline_widget", None)
            tl_btn = getattr(tl, "moan_filter_button", None) if tl is not None else None
            if tl_btn is not None and hasattr(tl_btn, "isChecked"):
                moan_filter_enabled = bool(tl_btn.isChecked())
            else:
                gp = getattr(self, "generation_panel", None)
                gp_chk = getattr(gp, "chk_moan_filter", None) if gp is not None else None
                if gp_chk is not None and hasattr(gp_chk, "isChecked"):
                    moan_filter_enabled = bool(gp_chk.isChecked())

        audio_filter: str | None = None
        if moan_filter_enabled:
            from core.media.segment_audio_exporter import build_preview_moan_suppress_filter

            audio_filter = build_preview_moan_suppress_filter() or None
        filter_mode_label = "Giảm chói / Rõ thoại" if audio_filter else "âm thanh gốc"

        parent_widget = self if isinstance(self, QWidget) else None
        summary_text = (
            f"{summary_prefix} · Chế độ âm thanh: {filter_mode_label}"
            if summary_prefix
            else None
        )
        opts_dlg = SegmentAudioExportDialog(
            len(selected),
            filter_mode_label=filter_mode_label,
            default_include_srt=default_include_srt,
            default_merge=default_merge,
            title=dialog_title,
            srt_checkbox_label=srt_checkbox_label,
            show_srt_option=show_srt_option,
            show_gap_option=(not continuous_timeline and show_srt_option),
            summary_text=summary_text,
            merge_mode_label=merge_mode_label,
            parent=parent_widget,
        )
        if opts_dlg.exec() != QDialog.Accepted:
            return
        opts = opts_dlg.get_options()
        fmt = opts["audio_format"]
        is_merge = bool(opts["merge"]) and len(selected) > 1
        export_gaps = (
            bool(
                opts.get("export_gaps")
                or (hasattr(opts_dlg, "is_export_gaps_checked") and opts_dlg.is_export_gaps_checked())
            )
            and len(selected) > 1
            and not continuous_timeline
        )
        merge_gap_ms = int(opts.get("merge_gap_ms", DEFAULT_MERGE_GAP_MS))
        include_srt = bool(opts.get("include_srt", False)) and bool(show_srt_option)

        last_dir = getattr(self, "_last_audio_export_dir", "")
        default_dir = (
            last_dir
            if last_dir and os.path.isdir(last_dir)
            else os.path.dirname(video_path)
        )
        export_items: list[AudioExportItem] = []
        merge_output_path: str | None = None
        merge_format = fmt
        merge_edge_fade_ms = DEFAULT_EDGE_FADE_MS
        combined_srt_path: str | None = None
        extra_gap_items: list[tuple[int, int, int]] = []
        extra_gap_output_path: str | None = None
        tag = f" {context_label}" if context_label else ""
        srt_tag = " + SRT" if include_srt else ""
        filters = (
            "MP3 Audio (*.mp3);;WAV Audio (*.wav)"
            if fmt == "mp3"
            else "WAV Audio (*.wav);;MP3 Audio (*.mp3)"
        )

        export_prefix = "" if (not file_prefix or file_prefix == "merged") else str(file_prefix).strip()

        if len(selected) == 1:
            stt, start_ms, end_ms = selected[0]
            name_stts = merged_stts if merged_stts else [stt]
            default_name = format_merged_audio_filename(name_stts, fmt, prefix=export_prefix)
            save_path, selected_filter = QFileDialog.getSaveFileName(
                parent_widget,
                f"Xuất đoạn âm thanh{tag}{srt_tag} ({filter_mode_label})",
                os.path.join(default_dir, default_name),
                filters,
            )
            if not save_path:
                return
            ext = os.path.splitext(save_path)[1].lstrip(".").lower()
            if ext in ("wav", "mp3"):
                fmt = ext
            elif "mp3" in (selected_filter or "").lower():
                fmt = "mp3"
                save_path = f"{save_path}.mp3"
            else:
                fmt = "wav"
                save_path = f"{save_path}.wav"
            self._last_audio_export_dir = os.path.dirname(save_path)
            export_items.append(AudioExportItem(stt, start_ms, end_ms, save_path, fmt))
            if include_srt:
                combined_srt_path = f"{os.path.splitext(save_path)[0]}.srt"
        elif is_merge:
            name_stts = merged_stts if merged_stts else [s[0] for s in selected]
            default_name = format_merged_audio_filename(name_stts, fmt, prefix=export_prefix)
            save_path, selected_filter = QFileDialog.getSaveFileName(
                parent_widget,
                f"Gộp & xuất {len(selected)} đoạn{tag}{srt_tag} theo STT ({filter_mode_label})",
                os.path.join(default_dir, default_name),
                filters,
            )
            if not save_path:
                return
            ext = os.path.splitext(save_path)[1].lstrip(".").lower()
            if ext in ("wav", "mp3"):
                fmt = ext
            elif "mp3" in (selected_filter or "").lower():
                fmt = "mp3"
                save_path = f"{save_path}.mp3"
            else:
                fmt = "wav"
                save_path = f"{save_path}.wav"
            self._last_audio_export_dir = os.path.dirname(save_path)
            merge_output_path = save_path
            merge_format = fmt
            for stt, start_ms, end_ms in selected:
                export_items.append(AudioExportItem(stt, start_ms, end_ms, save_path, fmt))
            if include_srt:
                combined_srt_path = f"{os.path.splitext(save_path)[0]}.srt"
            if export_gaps:
                gap_spans = MainWindow._collect_inter_segment_gap_spans(source_records)
                if gap_spans:
                    extra_gap_items = gap_spans
                    extra_gap_output_path = os.path.join(
                        os.path.dirname(save_path),
                        f"gap_{os.path.basename(save_path)}",
                    )
        else:
            out_dir = QFileDialog.getExistingDirectory(
                parent_widget,
                f"Chọn thư mục lưu {len(selected)} đoạn{tag} (.{fmt}{srt_tag.lower()}, {filter_mode_label})",
                default_dir,
            )
            if not out_dir:
                return
            self._last_audio_export_dir = out_dir
            for stt, start_ms, end_ms in selected:
                fname = format_segment_audio_filename(stt, start_ms, end_ms, fmt)
                if export_prefix:
                    fname = f"{export_prefix}_{fname}"
                export_items.append(
                    AudioExportItem(stt, start_ms, end_ms, os.path.join(out_dir, fname), fmt)
                )
            if include_srt:
                srt_base = os.path.splitext(
                    format_merged_audio_filename([s[0] for s in selected], fmt, prefix=export_prefix)
                )[0]
                combined_srt_path = os.path.join(out_dir, f"{srt_base}.srt")
            if export_gaps:
                gap_spans = MainWindow._collect_inter_segment_gap_spans(source_records)
                if gap_spans:
                    extra_gap_items = gap_spans
                    extra_gap_output_path = os.path.join(
                        out_dir,
                        format_merged_audio_filename([s[0] for s in selected], fmt, prefix="gap"),
                    )

        progress = None
        if len(export_items) > 1:
            total_steps = len(export_items) + 1 if merge_output_path else len(export_items)
            init_label = (
                f"Đang cắt & gộp 0/{len(export_items)} đoạn{tag} theo STT ({filter_mode_label})..."
                if merge_output_path
                else f"Đang xuất 0/{len(export_items)} đoạn{tag} ({filter_mode_label})..."
            )
            progress = QProgressDialog(init_label, "Hủy", 0, total_steps, parent_widget)
            progress.setWindowTitle(f"Xuất đoạn âm thanh{tag}{srt_tag}")
            progress.setWindowModality(Qt.WindowModal)
            progress.setMinimumDuration(0)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            from ui.widgets.smooth_progress_bar import SmoothProgressBar
            SmoothProgressBar.attach_to_dialog(progress, height=16, text_visible=False)
            progress.show()

        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "export_audio_button"):
            self.timeline_widget.export_audio_button.setEnabled(False)

        worker_kwargs = {
            "parent": parent_widget,
            "merge_output_path": merge_output_path,
            "merge_format": merge_format,
            "merge_gap_ms": merge_gap_ms,
            "merge_edge_fade_ms": merge_edge_fade_ms,
            "audio_filter": audio_filter,
        }
        if extra_gap_items and extra_gap_output_path:
            worker_kwargs["extra_gap_items"] = extra_gap_items
            worker_kwargs["extra_gap_output_path"] = extra_gap_output_path
        if merge_transition_tick and merge_output_path:
            worker_kwargs["merge_transition_tick"] = True
        if merge_gap_spans and merge_output_path:
            worker_kwargs["merge_gap_spans"] = merge_gap_spans
        if hasattr(self, "_resolve_active_media_duration_ms"):
            try:
                dur_ms = int(self._resolve_active_media_duration_ms() or 0)
                if dur_ms > 0:
                    worker_kwargs["video_duration_ms"] = dur_ms
            except (TypeError, ValueError):
                pass

        worker = SegmentAudioExportWorker(
            video_path,
            export_items,
            **worker_kwargs,
        )
        self._audio_export_worker = worker

        def _cleanup_worker(w=worker, dlg=progress):
            if dlg is not None:
                dlg.close()
                dlg.deleteLater()
            if getattr(self, "_audio_export_worker", None) is w:
                self._audio_export_worker = None
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "refresh_segment_focus"):
                self.timeline_widget.refresh_segment_focus()

        if progress is not None:
            progress.canceled.connect(worker.cancel)
            worker.progress_signal.connect(
                lambda done, total, name, dlg=progress: (
                    dlg.setValue(done),
                    dlg.setLabelText(f"Đang xử lý {done}/{total}: {name}"),
                )
            )

        def _on_finished(paths: list):
            was_cancelled = getattr(worker, "_is_cancelled", False)
            if was_cancelled:
                Toast.show_info(self, f"Đã hủy xuất âm thanh (đã lưu {len(paths)} tệp).")
                return
            srt_name = ""
            if include_srt and combined_srt_path and paths:
                try:
                    from core.runtime.file_utils import atomic_save_text

                    atomic_save_text(
                        combined_srt_path,
                        MainWindow._build_srt_payload_from_records(records),
                    )
                    srt_name = os.path.basename(combined_srt_path)
                except OSError as exc:
                    Toast.show_error(self, f"Đã xuất audio nhưng lỗi khi lưu SRT: {exc}")
                    return

            map_paths = [p for p in paths if p and str(p).endswith("_map.txt")]
            gap_prefix = ""
            if extra_gap_output_path:
                gap_base_no_ext = os.path.splitext(extra_gap_output_path)[0]
                gap_prefix = f"{gap_base_no_ext}_@"
            gap_paths = [
                p for p in paths
                if p and extra_gap_output_path and (p == extra_gap_output_path or str(p).startswith(gap_prefix))
            ]
            audio_paths = [p for p in paths if p and p not in map_paths and p not in gap_paths]
            gap_name = os.path.basename(gap_paths[0]) if gap_paths else ""
            map_names = [os.path.basename(p) for p in map_paths]
            extras = [x for x in (gap_name, *map_names, srt_name) if x]
            extra = (" + " + " + ".join(extras)) if extras else ""
            if merge_output_path and audio_paths:
                Toast.show_success(
                    self,
                    f"Đã gộp và xuất {len(selected)} đoạn{tag} theo STT ({filter_mode_label}): {os.path.basename(audio_paths[0])}{extra}",
                )
            elif len(audio_paths) == 1:
                Toast.show_success(
                    self,
                    f"Đã xuất âm thanh{tag} ({filter_mode_label}): {os.path.basename(audio_paths[0])}{extra}",
                )
            elif audio_paths:
                Toast.show_success(
                    self,
                    f"Đã xuất {len(audio_paths)} đoạn âm thanh{tag}{extra} ({filter_mode_label}) vào thư mục đã chọn.",
                )

        def _on_error(err: str):
            Toast.show_warning(self, f"Lỗi xuất âm thanh: {err}")

        worker.finished_signal.connect(_on_finished)
        worker.error_signal.connect(_on_error)
        worker.finished.connect(_cleanup_worker)
        worker.start()

    def _on_add_manual_timing_triggered(self, *_args):
        if (
            hasattr(self, "timeline_widget")
            and getattr(self.timeline_widget, "generation_range", None) is not None
            and getattr(self.timeline_widget, "range_validation", None) is not None
            and getattr(self.timeline_widget.range_validation, "status", None) is not None
            and self.timeline_widget.range_validation.status.name == "VALID"
        ):
            self._on_manual_range_timing_requested(
                self.timeline_widget.generation_range.start_ms,
                self.timeline_widget.generation_range.end_ms
            )
            return

        idx = self.sub_editor.trigger_add(
            self._get_current_playhead_ms(),
            self._get_current_video_duration_ms()
        )
        if idx >= 0:
            self._record_latest_generated_indices([idx])
            if getattr(self, "timeline_controller", None):
                self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)
            if getattr(self, "project_service", None):
                self.project_service.mark_dirty()
            if hasattr(self, "_update_timeline_batch_scan_button"):
                self._update_timeline_batch_scan_button()
            self._sync_translation_batch_ui()

    def _on_manual_mark_in(self):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        self._manual_mark_in_ms = self._get_current_playhead_ms()
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "container") and hasattr(self.timeline_widget.container, "waveform"):
            self.timeline_widget.container.waveform.set_selected_range(
                self._manual_mark_in_ms, self._manual_mark_in_ms + 250
            )
        self.append_log(
            f"⏱️ [MARK IN] Đã ghim mốc bắt đầu tại {self.sub_editor.ms_to_time_str(self._manual_mark_in_ms)} — Nhấn ']' để chốt mốc kết thúc & tạo câu."
        )

    def _on_manual_mark_out(self):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        out_ms = self._get_current_playhead_ms()
        if self._manual_mark_in_ms is not None and out_ms > self._manual_mark_in_ms + 50:
            in_ms = self._manual_mark_in_ms
            self._manual_mark_in_ms = None
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "container") and hasattr(self.timeline_widget.container, "waveform"):
                self.timeline_widget.container.waveform.clear_selected_range()
            self._on_manual_range_timing_requested(in_ms, out_ms)
            self.append_log(
                f"✅ [MARK OUT] Đã tạo câu phụ đề thủ công: {self.sub_editor.ms_to_time_str(in_ms)} --> {self.sub_editor.ms_to_time_str(out_ms)}"
            )

    def toggle_pip_video(self):
        """Bật / Tắt cửa sổ xem trước video tách rời PiP (FR-07; chỉ cho phép trong WORKSPACE mode)."""
        if not hasattr(self, "pip_window") or self.pip_window is None:
            return
        if self.pip_window.isVisible():
            self.dock_pip_video()
        else:
            coord = getattr(self, "playback_coordinator", None)
            if coord is not None and not coord.is_workspace_mode():
                return
            self.detach_pip_video()

    def detach_pip_video(self):
        """Tách video ra cửa sổ PiP độc lập và thay thế vùng xem trước bằng Placeholder Widget (FR-07 FINDING-PHASE3-001)."""
        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and not coord.is_workspace_mode():
            return
        if not hasattr(self, "top_horizontal_splitter") or not hasattr(self, "video_player"):
            return
        if hasattr(self, "video_stack") and hasattr(self, "pip_placeholder"):
            self.video_stack.setCurrentIndex(1)
        else:
            self.video_player.hide()
        if hasattr(self, "pip_window") and self.pip_window:
            if hasattr(self.video_player, "player"):
                self.pip_window.set_position(self.video_player.player.position())
                self.pip_window.set_duration(self.video_player.player.duration())
                self.pip_window.set_playing(self.video_player.player.isPlaying())
            self.pip_window.show()
            self.pip_window.raise_()
            self.pip_window.activateWindow()

    def dock_pip_video(self):
        """Thu video trở lại giao diện chính và phục hồi Video Player (FR-07 FINDING-PHASE3-001)."""
        if hasattr(self, "pip_window") and self.pip_window:
            self.pip_window.hide()
        if hasattr(self, "video_stack"):
            self.video_stack.setCurrentIndex(0)
        elif hasattr(self, "video_player") and self.video_player:
            self.video_player.show()

    def eventFilter(self, obj, event):
        try:
            if (
                event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop)
                and obj is not self
                and hasattr(obj, "window")
                and obj.window() is self
            ):
                srt_paths = self._extract_dropped_srt_paths(event.mimeData())
                if srt_paths:
                    event.acceptProposedAction()
                    if event.type() == QEvent.Drop:
                        try:
                            self._handle_dropped_srt_paths(srt_paths)
                        except Exception as drop_exc:
                            if hasattr(self, "append_log"):
                                self.append_log(f"[SRT Drop] Lỗi khi nạp file SRT kéo thả: {drop_exc}")
                            Toast.show_error(self, f"Lỗi khi nạp file SRT kéo thả: {drop_exc}")
                    return True
            if event.type() == QEvent.MouseMove:
                if hasattr(self, "spotlight_overlay") and self.spotlight_overlay:
                    g_pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                    self.spotlight_overlay.update_cursor_pos(self.mapFromGlobal(g_pos))
            elif event.type() == QEvent.Leave and obj is self:
                if hasattr(self, "spotlight_overlay") and self.spotlight_overlay:
                    self.spotlight_overlay.clear_cursor_pos()
            if event.type() == QEvent.KeyPress and (not hasattr(self, "isActiveWindow") or self.isActiveWindow()):
                # Phím tắt toàn cục Ctrl + P bật/tắt PiP Video (chỉ cho phép ở Studio Workspace)
                if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_P:
                    coord = getattr(self, "playback_coordinator", None)
                    if coord is None or coord.is_workspace_mode():
                        self.toggle_pip_video()
                    return True
                cur_stack_idx = self.stack.currentIndex() if hasattr(self, "stack") else -1
                focus_widget = QApplication.focusWidget()
                is_typing = isinstance(focus_widget, (QTextEdit, QLineEdit, QPlainTextEdit)) or (
                    focus_widget is not None and "QuickWidget" in focus_widget.metaObject().className()
                )
                # Chế độ REVIEW (stack index 6): Space điều khiển ReviewPlaylistController khi phiên đang active
                if cur_stack_idx == 6:
                    if not is_typing and event.key() == Qt.Key_Space:
                        if (
                            hasattr(self, "_has_valid_review_activation")
                            and self._has_valid_review_activation()
                            and hasattr(self, "review_playlist_controller")
                            and self.review_playlist_controller
                        ):
                            self.review_playlist_controller.toggle_play_pause()
                        return True
                # AUD-UX-002: Chỉ bắt phím tắt điều khiển Playback/SubEditor khi người dùng ĐANG Ở TAB 1 (Video Workspace)
                elif cur_stack_idx == 1:
                    if not is_typing:
                        if event.key() == Qt.Key_Space:
                            if (
                                self._is_workspace_mode_active()
                                and hasattr(self, "video_player")
                                and self.video_player
                            ):
                                self.video_player.toggle_playback()
                            return True
                        if event.key() == Qt.Key_Delete:
                            self._on_delete_selected_subtitles()
                            return True
                        if event.key() == Qt.Key_Insert:
                            self._on_add_manual_timing_triggered()
                            return True
                        if event.key() == Qt.Key_BracketLeft:
                            self._on_manual_mark_in()
                            return True
                        if event.key() == Qt.Key_BracketRight:
                            self._on_manual_mark_out()
                            return True
                        if (event.key() == Qt.Key_X and event.modifiers() == Qt.NoModifier) or \
                           (event.key() == Qt.Key_K and event.modifiers() == Qt.ControlModifier):
                            self.trigger_split_at_playhead()
                            return True
                        if event.key() == Qt.Key_R and event.modifiers() == Qt.NoModifier:
                            self.replay_focused_segment()
                            return True
            if hasattr(self, "centralWidget") and obj == self.centralWidget() and event.type() == QEvent.Resize:
                self._update_drawer_handle_position()
            return super().eventFilter(obj, event)
        except Exception as e:
            # AC-06: Exception Shielding - tuyệt đối không để exception thoát ra Qt C++ event loop
            import logging
            logging.getLogger(__name__).debug("MainWindow.eventFilter suppressed exception: %s", e, exc_info=True)
            return False

    def create_nav_button(self, text_or_icon, tooltip_or_index, page_index=None):
        if page_index is None:
            parts = str(text_or_icon).split(maxsplit=1)
            icon = parts[0] if parts else str(text_or_icon)
            tooltip = parts[1] if len(parts) > 1 else icon
            idx = int(tooltip_or_index)
        else:
            icon = str(text_or_icon)
            tooltip = str(tooltip_or_index)
            idx = int(page_index)

        btn = QPushButton(icon)
        btn.setObjectName(f"nav_btn_{idx}")
        btn.setFixedSize(40, 40)
        btn.setToolTip(tooltip)
        btn.setProperty("variant", "nav-item")
        btn.setProperty("active", "false")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda checked=False, p=idx: self.switch_page(p))
        self.nav_btns[idx] = btn
        return btn

    def _check_tour_precondition(self, precondition):
        if precondition == "PROJECT_OPEN":
            return self.project_service.current_project is not None
        if precondition == "MEDIA_LOADED":
            return bool(self.queue_mgr.active_vid)
        if precondition == "NO_BACKGROUND_JOB":
            return not bool(getattr(self, "_queue_generation_active", False))
        return False

    def _register_tour_anchors(self):
        bindings = (
            ("dashboard.root", self.page_dashboard),
            ("dashboard.new_project", self.btn_new_project),
            ("navigation.video_workspace", self.nav_btns[1]),
            ("workspace.subtitle_editor", self.sub_editor),
            ("workspace.ai_generation", self.generation_panel),
            ("export_center.root", self.page_export),
        )
        for anchor_id, widget in bindings:
            self.tour_anchor_registry.register(anchor_id, widget)

    def _active_recovery_session_id(self):
        autosave = getattr(self, "autosave_coordinator", None)
        bound_session_id = getattr(autosave, "bound_session_id", None)
        active_session = getattr(self.recovery_manager, "_active_session", None)
        active_session_id = getattr(active_session, "session_id", None)
        if bound_session_id and bound_session_id == active_session_id:
            return bound_session_id
        return None

    def _recovery_source_info_by_project(self):
        source_info_by_project = {}
        for candidate in self.recovery_manager.scan_candidates():
            video_path = candidate.manifest.video_path
            if not video_path or not os.path.exists(video_path):
                continue
            try:
                source_info_by_project[candidate.manifest.project_id] = (
                    generate_source_info(video_path)
                )
            except (OSError, ValueError):
                continue
        return source_info_by_project

    def _list_recovery_entries_for_center(self):
        return self.recovery_manager.list_recovery_entries(
            active_session_id=self._active_recovery_session_id(),
            source_info_by_project=self._recovery_source_info_by_project(),
        )

    def _delete_recovery_entry_for_center(
        self, session_id, *, active_session_id=None
    ):
        return self.recovery_manager.delete_entry(
            session_id, active_session_id=active_session_id
        )

    def open_recovery_center(self):
        dialog = RecoveryCenterDialog(
            entries_provider=self._list_recovery_entries_for_center,
            live_session_id_provider=self._active_recovery_session_id,
            restore_callback=self._restore_recovery_entry,
            delete_callback=self._delete_recovery_entry_for_center,
            parent=self,
        )
        dialog.exec()

    def _on_nav_tab_changed(self, tab_id: int):
        """Alias to switch page by navigation tab ID."""
        self.switch_page(tab_id)

    def switch_page(self, original_index, animate: bool = True):
        # Tương thích ngược dự án cũ lưu tab đã gỡ (Kiểm âm=7, Dịch thuật=8, AI Agent=9) -> chuyển êm về Studio Workspace (1)
        if original_index in (7, 8, 9):
            original_index = 1
        self._active_nav_index = original_index
        if original_index == 0 and hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
            self.page_dashboard.refresh_recent_projects()
        if original_index == 5 and hasattr(self, "page_export") and hasattr(self, "queue_mgr") and self.queue_mgr.active_vid:
            if hasattr(self.page_export, "out_edit") and not self.page_export.out_edit.text().strip():
                self.page_export.out_edit.setText(os.path.dirname(self.queue_mgr.active_vid))

        NAV_TO_STACK = {
            0: 0,   # Dashboard
            1: 1,   # Workspace
            2: 2,   # Queue
            3: 2,   # Queue & Output
            4: 3,   # Draft Center (ẩn khỏi Sidebar)
            5: 4,   # Export Center
            6: 5,   # Settings Center
            10: 6,  # Subtitle Final Review V1.1
        }
        target_stack_index = NAV_TO_STACK.get(original_index, min(original_index, 6))
        prev_stack_index = self.stack.currentIndex() if hasattr(self, "stack") else -1

        # Exclusive Lease Ownership (V1.3): chuyển tab KHÔNG cướp hoặc hủy lease của Review;
        # chỉ điều chỉnh transport visibility (hiện -> active mode paused, ẩn -> NONE paused).
        coord = getattr(self, "playback_coordinator", None)
        involves_player_host = (
            prev_stack_index in (1, 6) or target_stack_index in (1, 6)
        )
        effective_duration = 0 if (not animate or involves_player_host) else 180

        has_valid_review = bool(
            getattr(self, "_arming_review_activation", False)
            or (
                hasattr(self, "_has_valid_review_activation")
                and self._has_valid_review_activation()
            )
        )
        if prev_stack_index == 6 and target_stack_index != 6 and has_valid_review:
            review_page = getattr(self, "page_subtitle_review", None)
            if review_page is not None and hasattr(review_page, "_cursor_save_timer") and review_page._cursor_save_timer.isActive():
                self._persist_review_sidecar_if_possible(user_initiated=True, notify_on_error=False)
        if coord is not None:
            if coord.is_review_owner() and has_valid_review:
                coord.set_owner_visible(target_stack_index == 6)
            elif coord.is_review_owner() and not has_valid_review:
                coord.release_review_lease(workspace_visible=(target_stack_index == 1))
            else:
                coord.set_owner_visible(target_stack_index == 1)

        self.stack.setCurrentIndex(target_stack_index, duration=effective_duration)
        if hasattr(self, "spotlight_overlay") and self.spotlight_overlay:
            self.spotlight_overlay.raise_()
        
        if original_index in (5, 6):
            self._sync_debug_logging_controls()

        if target_stack_index == 4:
            self._sync_translation_batch_ui()
            self._refresh_export_qc_warning()

        if target_stack_index == 6:
            if getattr(self, "_arming_review_activation", False):
                self._suppress_next_review_sync = False
            elif hasattr(self, "_has_valid_review_activation") and self._has_valid_review_activation():
                self._suppress_next_review_sync = False
                self._reconcile_review_qc_state(save_sidecar=False)
                if hasattr(self, "page_subtitle_review") and hasattr(self.page_subtitle_review, "sync_player_surface_state"):
                    self.page_subtitle_review.sync_player_surface_state()
            elif getattr(self, "_pending_review_restore", None) and hasattr(self, "_try_complete_pending_review_restore"):
                self._suppress_next_review_sync = False
                self._try_complete_pending_review_restore()
            else:
                self._deactivate_review_session(clear_playlist=True, reset_coordinator_review_ctx=True)
                self._reconcile_review_qc_state(save_sidecar=False)
        if hasattr(self, "_sync_workspace_player_lock_ui"):
            self._sync_workspace_player_lock_ui()

        # A saved, already-completed pending queue can be reopened from an old
        # build. Recheck only that specific session after navigation settles.
        if target_stack_index == 6 and not getattr(self, "_arming_review_activation", False):
            page = getattr(self, "page_subtitle_review", None)
            act = getattr(self, "_review_activation", None)
            if page is not None and act is not None and page.is_mode_a_queue_completed():
                QTimer.singleShot(0, lambda a=act: self._on_review_completion_requested()
                                  if getattr(self, "_review_activation", None) is a else None)

        # Quản lý Ẩn/Hiện Global Output Bar
        if hasattr(self, 'bottom_frame'):
            self.bottom_frame.setVisible(target_stack_index == 2)

        # Quản lý Ẩn/Hiện Timeline Dock (chỉ hiện ở Studio Workspace)
        if hasattr(self, 'timeline_dock'):
            self.timeline_dock.setVisible(target_stack_index == 1)

        # Banner hiển thị model & cấu hình ASR/VAD chỉ hiện ở Studio Workspace (tab video workspace)
        is_ws = (target_stack_index == 1)
        for banner_attr in ("btn_workspace_model_banner", "btn_workspace_vad_banner"):
            banner = getattr(self, banner_attr, None)
            if banner is not None:
                banner.setVisible(is_ws)
        if is_ws:
            self._refresh_workspace_model_banner()
        else:
            for dlg_attr in ("model_config_dialog", "asr_vad_config_dialog"):
                dlg = getattr(self, dlg_attr, None)
                if dlg is not None and dlg.isVisible():
                    dlg.hide()

        # Quản lý Ẩn/Hiện AI Overlay Drawer (chỉ hiện ở Studio Workspace)
        if hasattr(self, 'overlay_host'):
            if target_stack_index != 1:
                if self.overlay_host.isVisible():
                    self._drawer_was_open_in_workspace = True
                    self.overlay_host.hide()
                    self._set_drawer_toggle_icon(False)
                if hasattr(self, 'btn_drawer_toggle'):
                    self.btn_drawer_toggle.hide()
            else:
                if getattr(self, '_drawer_was_open_in_workspace', False):
                    self.overlay_host.show()
                    self.overlay_host.raise_()
                    self._set_drawer_toggle_icon(True)
                if hasattr(self, 'btn_drawer_toggle'):
                    self.btn_drawer_toggle.show()
                    self.btn_drawer_toggle.raise_()
                    self._update_drawer_handle_position()

        # Xử lý riêng cho Draft Center (chỉ chạy 1 lần)
        if target_stack_index == 3:
            default_dir = self.out_input.text().strip() or os.path.dirname(next(iter(self.queue_mgr.get_items()), ""))
            self.page_drafts.set_directory(default_dir)

        # Cập nhật trạng thái active cho Liquid Navigation (Spring Physics)
        if hasattr(self, 'liquid_nav'):
            self.liquid_nav.set_active_tab(original_index)

        # Cập nhật trạng thái active cho Sidebar Navigation
        if hasattr(self, 'nav_btns'):
            for idx, btn in self.nav_btns.items():
                is_active = (idx == original_index or (original_index == 2 and idx == 3))
                btn.setProperty("active", "true" if is_active else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
                if is_active and hasattr(self, 'lbl_page_title') and not getattr(self, '_custom_page_title_set', False):
                    self.lbl_page_title.setText(btn.toolTip().strip())

        PAGE_TITLES = {
            0: "Dashboard",
            1: "Studio Workspace",
            2: "Queue & Output",
            3: "Queue & Output",
            4: "Draft Center",
            5: "Export Center",
            6: "Settings",
            10: "Rà soát phụ đề",
        }
        if hasattr(self, 'lbl_page_title'):
            title = PAGE_TITLES.get(original_index)
            if not title and hasattr(self, 'nav_btns') and original_index in self.nav_btns:
                title = self.nav_btns[original_index].toolTip().strip()
            if title:
                self.lbl_page_title.setText(title)
                self.lbl_page_title.adjustSize()

        # Tự động cập nhật trạng thái tab hiện hành vào workspace và lưu tức thì
        if hasattr(self, 'workspace_service') and getattr(getattr(self, 'project_service', None), 'current_project', None):
            self.workspace_service.capture_workspace()
            try:
                from dataclasses import asdict
                from core.runtime.file_utils import atomic_save_json
                proj_dir = getattr(self.project_service, 'project_dir', None)
                if proj_dir and os.path.exists(proj_dir):
                    ws_file = os.path.join(proj_dir, "workspace.json")
                    ws_data = asdict(self.project_service.current_project.state.workspace)
                    atomic_save_json(ws_file, ws_data)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Subtitle Final Review V1.1 — Shared Player · QC · Undo/Redo Adapter
    # ------------------------------------------------------------------

    def _current_review_identity(self) -> tuple[str, str, str, str]:
        project = getattr(getattr(self, "project_service", None), "current_project", None)
        project_id = str(getattr(project, "project_id", "") or "")
        source = getattr(project, "source", None)
        source_fp = str(getattr(source, "fingerprint", "") or "")
        source_path = str(
            getattr(source, "path", "")
            or getattr(source, "video_path", "")
            or getattr(getattr(self, "video_player", None), "_original_video_path", "")
            or getattr(self, "current_vid", "")
            or ""
        )
        state = getattr(project, "state", None)
        track_id = str(getattr(state, "active_subtitle_source_id", "default") or "default")
        return project_id, source_fp, source_path, track_id

    def _has_valid_review_activation(self) -> bool:
        act = getattr(self, "_review_activation", None)
        page = getattr(self, "page_subtitle_review", None)
        if act is None or not act.active or page is None:
            return False
        if not hasattr(page, "has_active_session") or not page.has_active_session():
            return False
        return act.identity == self._current_review_identity()

    def _deactivate_review_session(
        self,
        *,
        clear_playlist: bool = True,
        reset_coordinator_review_ctx: bool = True,
    ) -> None:
        self._review_activation = None
        self._review_activation_epoch = int(getattr(self, "_review_activation_epoch", 0)) + 1
        self._review_pending_added_seg_id = None
        page = getattr(self, "page_subtitle_review", None)
        if page is not None and hasattr(page, "enter_empty_state"):
            page.enter_empty_state(clear_playlist=clear_playlist)
        coord = getattr(self, "playback_coordinator", None)
        if reset_coordinator_review_ctx and coord is not None and hasattr(coord, "reset_review_context"):
            coord.reset_review_context()

    def _resolve_review_media_path(self) -> str:
        project = getattr(getattr(self, "project_service", None), "current_project", None)
        if project is not None and bool(getattr(getattr(project, "state", None), "is_video_missing", False)):
            return ""
        vp = getattr(self, "video_player", None)
        player = getattr(vp, "player", None) if vp is not None else None
        if player is not None and hasattr(player, "error"):
            try:
                from PySide6.QtMultimedia import QMediaPlayer

                if player.error() != QMediaPlayer.NoError:
                    return ""
            except Exception:
                pass
        candidates = []
        if vp is not None:
            candidates.append(getattr(vp, "_original_video_path", None))
        if hasattr(self, "queue_mgr") and self.queue_mgr is not None:
            candidates.append(getattr(self.queue_mgr, "active_vid", None))
        if project is not None:
            src = getattr(project, "source", None)
            if src is not None:
                candidates.append(getattr(src, "video_path", None))
                candidates.append(getattr(src, "path", None))
        candidates.append(getattr(self, "current_vid", None))
        for raw in candidates:
            if isinstance(raw, (str, os.PathLike)):
                p = os.fspath(raw).strip()
                if p and os.path.isfile(p):
                    return p
        return ""

    def _resolve_style_for_review_hash(self, seg: dict) -> dict:
        base_style = {}
        proj = getattr(getattr(self, "project_service", None), "current_project", None)
        if proj is not None:
            base_style.update(dict(getattr(getattr(proj, "state", None), "subtitle_style", {}) or {}))
        if not base_style and hasattr(self, "inspector_panel") and self.inspector_panel is not None:
            try:
                base_style.update(dict(self.inspector_panel.get_current_style() or {}))
            except Exception:
                pass
        # Always include the live SubtitleOverlay renderer properties so ANY style update invalidates visual hash
        overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
        if overlay is not None:
            text_c = getattr(overlay, "text_color", None)
            out_c = getattr(overlay, "outline_color", None)
            base_style.update(
                {
                    "overlay_font_family": getattr(overlay, "font_family", ""),
                    "overlay_font_size": getattr(overlay, "font_size", 0),
                    "overlay_text_color": text_c.name() if hasattr(text_c, "name") else str(text_c or ""),
                    "overlay_outline_color": out_c.name() if hasattr(out_c, "name") else str(out_c or ""),
                    "overlay_outline_width": float(getattr(overlay, "outline_width", 0.0) or 0.0),
                    "overlay_position_mode": str(getattr(overlay, "position_mode", "")),
                }
            )
        custom_presets = {}
        if overlay is not None and getattr(overlay, "custom_presets", None):
            custom_presets = dict(overlay.custom_presets)
        elif hasattr(self, "inspector_panel") and self.inspector_panel is not None:
            custom_presets = dict(getattr(self.inspector_panel, "custom_presets", {}) or {})
        preset_key = str(seg.get("style_preset", "normal") or "normal").strip().lower()
        return {
            "global": base_style,
            "preset_key": preset_key,
            "preset_def": custom_presets.get(preset_key, {}),
        }

    def _current_review_placement_and_anim(self) -> tuple[object, object]:
        overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
        placement = getattr(overlay, "placement_state", None)
        anim_cfg = getattr(getattr(self, "video_player", None), "anim_config", None)
        return placement, anim_cfg

    def _compute_review_hashes_for_segment(self, seg: dict) -> tuple[str, str, str]:
        _pid, src_fp, _src_path, track_id = self._current_review_identity()
        resolved = self._resolve_style_for_review_hash(seg)
        placement, anim_cfg = self._current_review_placement_and_anim()
        full_h = compute_segment_content_hash(
            seg,
            resolved_style=resolved,
            placement=placement,
            animation_config=anim_cfg,
            source_fingerprint=src_fp,
            active_track_id=track_id,
        )
        audio_h = compute_segment_audio_hash(
            seg,
            source_fingerprint=src_fp,
            active_track_id=track_id,
        )
        visual_h = compute_segment_visual_hash(
            seg,
            resolved_style=resolved,
            placement=placement,
            animation_config=anim_cfg,
        )
        return full_h, audio_h, visual_h

    def _on_review_state_changed_from_page(self) -> None:
        self._sync_workspace_review_approved_indicators()
        self._persist_review_sidecar_if_possible(user_initiated=True)

    def _sync_workspace_review_approved_indicators(self) -> None:
        """Push currently APPROVED segment IDs to Workspace SubEditor table & Timeline blocks."""
        from core.review.review_state import ReviewStatus

        page = getattr(self, "page_subtitle_review", None)
        approved_ids: set[str] = set()
        if (
            page is not None
            and getattr(page, "review_state", None) is not None
            and not getattr(self, "_review_state_identity_mismatch", None)
        ):
            approved_ids = {
                str(sid)
                for sid, rec in page.review_state.records.items()
                if rec.status == ReviewStatus.APPROVED
            }
        sub_editor = getattr(self, "sub_editor", None)
        if sub_editor is not None and hasattr(sub_editor, "set_review_approved_ids"):
            sub_editor.set_review_approved_ids(approved_ids)
        track = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "track", None)
        if track is not None and hasattr(track, "set_review_approved_ids"):
            track.set_review_approved_ids(approved_ids)

    def _reconcile_review_qc_state(self, *, save_sidecar: bool = False, refresh_export: bool = True) -> list[str]:
        page = getattr(self, "page_subtitle_review", None)
        if page is None or not hasattr(self, "sub_editor"):
            return []
        segs = getattr(self.sub_editor, "all_segments", []) or []
        placement, anim_cfg = self._current_review_placement_and_anim()
        rechecked = page.review_state.reconcile_with_segments(
            segs,
            resolve_style_fn=self._resolve_style_for_review_hash,
            placement=placement,
            animation_config=anim_cfg,
        )
        dur_ms = self._resolve_reliable_review_duration_ms() if hasattr(self, "_resolve_reliable_review_duration_ms") else 0
        _pid, src_fp, _src_path, _track = self._current_review_identity()
        before_gap_status = {g.gap_id: g.status for g in page.review_state.review_session.gap_scope}
        staled_markers = page.review_state.reconcile_gap_scope_with_segments(
            segs,
            duration_ms=dur_ms,
            source_fingerprint=src_fp,
        )
        gap_status_changed = before_gap_status != {g.gap_id: g.status for g in page.review_state.review_session.gap_scope}
        if rechecked or staled_markers or gap_status_changed:
            if save_sidecar:
                self._persist_review_sidecar_if_possible(user_initiated=False)
            if hasattr(page, "_refresh_table_and_metrics"):
                page._refresh_table_and_metrics()
            if getattr(page, "_mode", "") == "gap_audit" and hasattr(page, "_refresh_mode_c_ui"):
                page._refresh_mode_c_ui()
        if refresh_export and hasattr(self, "stack") and self.stack.currentIndex() == 4:
            self._refresh_export_qc_warning()
        self._sync_workspace_review_approved_indicators()
        return rechecked

    def _resolve_reliable_review_duration_ms(self) -> int:
        """Resolve reliable media duration in ms for session restore (never returns fake 3600000 fallback)."""
        if "_get_current_video_duration_ms" in getattr(self, "__dict__", {}):
            try:
                return max(0, int(self._get_current_video_duration_ms() or 0))
            except Exception:
                return 0
        vp = getattr(self, "video_player", None)
        player = getattr(vp, "player", None) if vp is not None else None
        if player is not None and hasattr(player, "duration"):
            try:
                vp_dur = int(player.duration() or 0)
                if vp_dur > 0:
                    return vp_dur
            except Exception:
                pass
        if hasattr(self, "queue_mgr") and self.queue_mgr is not None:
            try:
                active = getattr(self.queue_mgr, "active_vid", None)
                if active and hasattr(self.queue_mgr, "get_item"):
                    item = self.queue_mgr.get_item(active) or {}
                    q_dur = int(float(item.get("duration", 0) or 0) * 1000)
                    if q_dur > 0:
                        return q_dur
            except Exception:
                pass
        if getattr(self, "generation_panel", None) is not None:
            try:
                gp_dur = int(getattr(self.generation_panel, "video_duration_ms", 0) or 0)
                if gp_dur > 0:
                    return gp_dur
            except Exception:
                pass
        if getattr(self, "timeline_widget", None) is not None:
            try:
                tl_dur = int(getattr(self.timeline_widget, "duration_ms", 0) or 0)
                if tl_dur > 0:
                    return tl_dur
            except Exception:
                pass
        return 0

    def _persist_review_sidecar_if_possible(
        self,
        *,
        user_initiated: bool = False,
        target_project_dir: Optional[str] = None,
        notify_on_error: bool = True,
        capture_active_snapshot: bool = True,
    ) -> bool:
        """Save review_state.json atomically as a sidecar; surface errors without false success."""
        if getattr(self, "_restoring_review_session", False):
            return True
        if getattr(self, "_pending_review_restore", None) and target_project_dir is None:
            return True
        page = getattr(self, "page_subtitle_review", None)
        if page is not None and hasattr(page, "_cursor_save_timer"):
            page._cursor_save_timer.stop()
        proj_dir = (
            target_project_dir
            or getattr(self, "_review_bound_project_dir", None)
            or getattr(getattr(self, "project_service", None), "project_dir", None)
        )
        if page is None or not proj_dir or not os.path.isdir(proj_dir):
            return False

        # Never overwrite a corrupt or identity-mismatched sidecar in background unless user actively modifies state
        if getattr(self, "_review_state_corrupt_error", None) or getattr(self, "_review_state_identity_mismatch", None):
            if not user_initiated:
                return False
            self._review_state_corrupt_error = None
            self._review_state_identity_mismatch = None

        if target_project_dir is None:
            pid, src_fp, src_path, track_id = self._current_review_identity()
            if pid and not page.review_state.project_id:
                page.review_state.project_id = pid
            if src_fp and not page.review_state.source_fingerprint:
                page.review_state.source_fingerprint = src_fp
            if src_path and not page.review_state.source_path:
                page.review_state.source_path = src_path
            if track_id and not page.review_state.active_subtitle_source_id:
                page.review_state.active_subtitle_source_id = track_id

        if capture_active_snapshot and page.has_active_session():
            coord = getattr(self, "playback_coordinator", None)
            ws_pos = None
            if coord is not None and hasattr(coord, "workspace_ctx"):
                ws_pos = int(coord.workspace_ctx.position_ms)
            page.capture_session_snapshot(workspace_return_position_ms=ws_pos)

        try:
            ReviewStateStore.save(proj_dir, page.review_state)
            self._review_sidecar_dirty = False
            self._review_last_save_error = None
            if hasattr(page, "show_save_error"):
                page.show_save_error(None)
            return True
        except Exception as exc:
            self._review_sidecar_dirty = True
            self._review_last_save_error = str(exc)
            if hasattr(page, "show_save_error"):
                page.show_save_error(
                    f"Không thể lưu review_state.json ({exc}). Dữ liệu thay đổi vẫn được giữ trong phiên — bấm 'Thử lưu lại'."
                )
            if notify_on_error:
                Toast.show_error(self, f"Không thể lưu trạng thái Rà soát (review_state.json):\n{exc}")
            return False

    def _flush_review_session_before_transition(self, *, reason: str = "transition") -> bool:
        """Flush active/dirty Review session to its bound project directory without ending it."""
        if getattr(self, "_restoring_review_session", False):
            return True
        if getattr(self, "_pending_review_restore", None):
            return True
        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return True
        has_active = page.has_active_session()
        is_dirty = bool(getattr(self, "_review_sidecar_dirty", False))
        if not has_active and not is_dirty:
            return True
        bound_dir = getattr(self, "_review_bound_project_dir", None) or getattr(
            getattr(self, "project_service", None), "project_dir", None
        )
        if not bound_dir or not os.path.isdir(bound_dir):
            return True
        return self._persist_review_sidecar_if_possible(
            user_initiated=True,
            target_project_dir=bound_dir,
            notify_on_error=(reason != "autosave"),
        )

    def _sync_workspace_player_lock_ui(self) -> None:
        coord = getattr(self, "playback_coordinator", None)
        locked = bool(coord is not None and hasattr(coord, "is_review_owner") and coord.is_review_owner())
        ph = getattr(self, "workspace_review_lock_placeholder", None)
        if ph is not None:
            ph.setVisible(locked)

    def _load_or_reset_review_state_for_project(
        self,
        *,
        force_reload: bool = False,
        reset_player_context: bool = True,
    ) -> None:
        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return
        proj_dir = getattr(getattr(self, "project_service", None), "project_dir", None)
        pid, src_fp, src_path, track_id = self._current_review_identity()
        identity = (pid, src_fp, src_path, track_id)

        prev_dir = getattr(self, "_review_bound_project_dir", None)
        prev_identity = getattr(self, "_review_bound_identity", None)

        # Idempotent callback guard when queue/workspace reloads for the ALREADY-bound project & identity
        if not force_reload and prev_dir == proj_dir and prev_identity == identity and proj_dir is not None:
            if self._has_valid_review_activation():
                self._reconcile_review_qc_state(save_sidecar=False)
                return
            if getattr(self, "_pending_review_restore", None):
                self._try_complete_pending_review_restore()
                return

        # Flush previous active session before loading the new project/track
        if prev_dir and (prev_dir != proj_dir or prev_identity != identity):
            if (page.has_active_session() or getattr(self, "_review_sidecar_dirty", False)) and not getattr(self, "_pending_review_restore", None):
                self._persist_review_sidecar_if_possible(
                    user_initiated=True,
                    target_project_dir=prev_dir,
                    notify_on_error=True,
                )

        w = getattr(self, "_review_export_worker", None)
        if w is not None and w.isRunning():
            w.cancel()
        self._pending_review_restore = None
        self._review_sidecar_dirty = False
        self._review_last_save_error = None
        self._deactivate_review_session(clear_playlist=True, reset_coordinator_review_ctx=reset_player_context)
        coord = getattr(self, "playback_coordinator", None)
        if reset_player_context and coord is not None:
            coord.reset_for_project_switch()
            if hasattr(self, "stack") and self.stack.currentIndex() == 1:
                coord.set_owner_visible(True)

        res = ReviewStateStore.load(
            proj_dir,
            expected_project_id=pid,
            expected_source_fingerprint=src_fp,
            expected_source_path=src_path,
            expected_subtitle_source_id=track_id,
        )
        self._review_bound_project_dir = proj_dir
        self._review_bound_identity = identity
        self._review_state_corrupt_error = res.corrupt_error
        self._review_state_identity_mismatch = res.identity_mismatch_reason
        page.set_review_state(res.state, corrupt_error=res.corrupt_error)

        if res.identity_mismatch_reason:
            if hasattr(page, "_show_notice"):
                page._show_notice(
                    f"⚠️ Không thể dùng phiên Rà soát cũ do lệch định danh nguồn/track ({res.identity_mismatch_reason}). Đã giữ nguyên file cũ trên đĩa."
                )
        else:
            # Rebind/reconcile loaded QC hashes against live segments (read-only, no disk write)
            # before restoring session or computing Export Center QC summary.
            if res.loaded_from_disk and res.corrupt_error is None and getattr(getattr(self, "sub_editor", None), "all_segments", None):
                self._reconcile_review_qc_state(save_sidecar=False, refresh_export=False)
            if reset_player_context and res.loaded_from_disk and res.state.has_persisted_active_session:
                self._pending_review_restore = {
                    "project_dir": proj_dir,
                    "identity": identity,
                    "state": res.state,
                }
                self._try_complete_pending_review_restore()

        self._sync_workspace_player_lock_ui()
        self._sync_workspace_review_approved_indicators()
        self._refresh_export_qc_warning()

    def _try_complete_pending_review_restore(self) -> bool:
        """Restore pending active Review session once live segments & media duration are ready."""
        pending = getattr(self, "_pending_review_restore", None)
        page = getattr(self, "page_subtitle_review", None)
        if not pending or page is None:
            return False

        proj_dir = getattr(getattr(self, "project_service", None), "project_dir", None)
        cur_identity = self._current_review_identity()
        if pending.get("project_dir") != proj_dir or pending.get("identity") != cur_identity:
            self._pending_review_restore = None
            return False

        media_path = self._resolve_review_media_path()
        if not media_path:
            page.show_pending_media_state(
                "Phiên Rà soát trước đó đang tạm dừng chờ video nguồn.\n"
                "Hãy chọn Dự Án → Đổi / Định vị lại video để tiếp tục đúng vị trí đã lưu."
            )
            return False

        dur_ms = self._resolve_reliable_review_duration_ms()
        if dur_ms <= 0:
            # Slow media load: wait for durationChanged / waveform_ready without writing 0/0 snapshot!
            page.show_pending_media_state(
                "Đang nạp thông số video nguồn để khôi phục phiên Rà soát..."
            )
            return False

        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        state: ReviewSessionState = pending["state"]
        persisted = state.review_session
        if persisted.mode == "timeline_audit" and not segs and dur_ms <= 0:
            return False

        self._pending_review_restore = None
        self._restoring_review_session = True
        try:
            self._reconcile_review_qc_state(save_sidecar=False, refresh_export=False)
            self._review_activation_epoch = int(getattr(self, "_review_activation_epoch", 0)) + 1
            epoch = self._review_activation_epoch
            self._review_activation = ReviewActivation(
                session_id=persisted.session_id or uuid.uuid4().hex,
                epoch=epoch,
                identity=cur_identity,
                selected_ids=list(persisted.scope_ids),
                active=True,
            )

            coord = getattr(self, "playback_coordinator", None)
            if coord is not None and persisted.workspace_return_position_ms is not None and hasattr(coord, "workspace_ctx"):
                coord.workspace_ctx.position_ms = max(0, int(persisted.workspace_return_position_ms))
            in_review_tab = bool(hasattr(self, "stack") and self.stack.currentIndex() == 6)
            if coord is not None and hasattr(coord, "acquire_review_lease"):
                coord.acquire_review_lease(visible=in_review_tab)

            wf_widget = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "waveform", None)
            if wf_widget is not None:
                page.set_waveform_cache(
                    getattr(wf_widget, "waveform_data", None),
                    chunk_ms=int(getattr(wf_widget, "chunk_ms", 10) or 10),
                    vad_data=getattr(wf_widget, "vad_data", None),
                )

            ok, notice = page.restore_persisted_session(
                persisted,
                segs,
                dur_ms,
                session_epoch=epoch,
                seek_now=in_review_tab,
            )
            if not ok:
                self._review_activation = None
                if coord is not None and hasattr(coord, "release_review_lease"):
                    coord.release_review_lease(
                        workspace_visible=bool(hasattr(self, "stack") and self.stack.currentIndex() == 1)
                    )
                if notice and hasattr(page, "_show_notice"):
                    page._show_notice(f"⚠️ {notice}")
                self._sync_workspace_player_lock_ui()
                return False

            if coord is not None and hasattr(coord, "review_ctx"):
                coord.review_ctx.position_ms = int(page.review_state.review_position_ms or 0)
                coord._review_context_initialized = True
        finally:
            self._restoring_review_session = False

        self._sync_workspace_player_lock_ui()
        self._sync_workspace_review_approved_indicators()
        self._refresh_export_qc_warning()
        if in_review_tab and page.is_mode_a_queue_completed():
            act = self._review_activation
            QTimer.singleShot(0, lambda a=act: self._on_review_completion_requested()
                              if getattr(self, "_review_activation", None) is a else None)
        return True

    def _sync_review_page_from_live_data(self, *, preserve_position: bool = True) -> None:
        page = getattr(self, "page_subtitle_review", None)
        if page is None or not self._has_valid_review_activation():
            return
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        dur_ms = self._get_current_video_duration_ms() if hasattr(self, "_get_current_video_duration_ms") else 0
        # Read cached waveform directly from Workspace TimelineWidget — NEVER run FFmpeg!
        wf_widget = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "waveform", None)
        if wf_widget is not None:
            page.set_waveform_cache(
                getattr(wf_widget, "waveform_data", None),
                chunk_ms=int(getattr(wf_widget, "chunk_ms", 10) or 10),
                vad_data=getattr(wf_widget, "vad_data", None),
            )
        added_id = getattr(self, "_review_pending_added_seg_id", None)
        self._review_pending_added_seg_id = None
        still_active = page.refresh_active_scope(
            segs,
            duration_ms=dur_ms,
            preserve_position=preserve_position,
            added_segment_id=added_id,
        )
        if not still_active:
            self._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)

    def _on_review_live_segments_changed(self, *_args) -> None:
        self._reconcile_review_qc_state(save_sidecar=False)
        if self._has_valid_review_activation():
            cur_is_review = hasattr(self, "stack") and self.stack.currentIndex() == 6
            self._sync_review_page_from_live_data(preserve_position=cur_is_review)

    def _on_workspace_mark_approved_requested(self, selected_ids: list) -> None:
        """Directly mark selected subtitles APPROVED from Video Workspace without switching to Review."""
        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return
        from core.review.preview_range_planner import parse_time_to_ms, segment_stable_id

        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        req_set = {str(sid).strip() for sid in (selected_ids or ()) if str(sid).strip()}
        valid_pairs = [
            (segment_stable_id(seg, i), seg)
            for i, seg in enumerate(segs)
            if segment_stable_id(seg, i) in req_set
        ]
        if not valid_pairs:
            return

        identity = self._current_review_identity()
        if getattr(self, "_review_bound_identity", None) != identity:
            self._load_or_reset_review_state_for_project(reset_player_context=False)
        self._reconcile_review_qc_state(save_sidecar=False, refresh_export=False)

        for sid, seg in valid_pairs:
            full_h, audio_h, visual_h = self._compute_review_hashes_for_segment(seg)
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            page.review_state.approve_segment(
                sid,
                content_hash=full_h,
                audio_hash=audio_h,
                visual_hash=visual_h,
                start_ms=parse_time_to_ms(raw_s),
                end_ms=parse_time_to_ms(raw_e),
            )

        self._sync_workspace_review_approved_indicators()
        if page.has_active_session() and hasattr(page, "_refresh_table_and_metrics"):
            page._refresh_table_and_metrics()
        self._persist_review_sidecar_if_possible(user_initiated=True)
        Toast.show_success(self, f"✓ Đã đánh dấu Đạt {len(valid_pairs)} câu phụ đề.")

    def _on_send_to_review_requested(self, selected_ids: list) -> None:
        """Explicitly activate Review Mode A for validated selected IDs and ready video source."""
        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return
        if self._has_valid_review_activation():
            Toast.show_warning(self, "Đang có phiên rà soát. Hãy tiếp tục hoặc kết thúc phiên hiện tại trước khi gửi nhóm mới.")
            return
        from core.review.preview_range_planner import segment_stable_id

        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        req_set = {str(sid).strip() for sid in (selected_ids or ()) if str(sid).strip()}
        valid_ids = [
            segment_stable_id(seg, i)
            for i, seg in enumerate(segs)
            if segment_stable_id(seg, i) in req_set
        ]
        if not valid_ids:
            Toast.show_warning(
                self,
                "Không có câu phụ đề hợp lệ để gửi sang Rà soát phụ đề.",
            )
            return

        media_path = self._resolve_review_media_path()
        if not media_path:
            Toast.show_warning(
                self,
                "Chưa nạp video nguồn hợp lệ — vui lòng nạp video trước khi gửi sang Rà soát phụ đề.",
            )
            return

        identity = self._current_review_identity()
        # Use QC from the current project/track, never an old project's records.
        if getattr(self, "_review_bound_identity", None) != identity:
            self._load_or_reset_review_state_for_project(reset_player_context=False)
        # Edits after approval can turn APPROVED into RECHECK. Reconcile first.
        self._reconcile_review_qc_state(save_sidecar=True, refresh_export=False)
        # Allow re-reviewing already APPROVED subtitles instead of blocking them.

        self._review_activation_epoch = int(getattr(self, "_review_activation_epoch", 0)) + 1
        epoch = self._review_activation_epoch
        self._review_activation = ReviewActivation(
            session_id=uuid.uuid4().hex,
            epoch=epoch,
            identity=identity,
            selected_ids=list(valid_ids),
            active=True,
        )

        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and hasattr(coord, "reset_review_context"):
            coord.reset_review_context()

        dur_ms = self._get_current_video_duration_ms() if hasattr(self, "_get_current_video_duration_ms") else 0
        self._arming_review_activation = True
        try:
            if coord is not None and hasattr(coord, "acquire_review_lease"):
                coord.acquire_review_lease(visible=True)
            self.switch_page(10, animate=False)
        finally:
            self._arming_review_activation = False

        # Guard against rapid tab/project change during host transition
        if (
            self._review_activation is None
            or self._review_activation.epoch != epoch
            or self._review_activation.identity != self._current_review_identity()
            or not (hasattr(self, "stack") and self.stack.currentIndex() == 6)
        ):
            return

        wf_widget = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "waveform", None)
        if wf_widget is not None:
            page.set_waveform_cache(
                getattr(wf_widget, "waveform_data", None),
                chunk_ms=int(getattr(wf_widget, "chunk_ms", 10) or 10),
                vad_data=getattr(wf_widget, "vad_data", None),
            )
        self._pending_review_restore = None
        if not page.activate_selection(
            valid_ids,
            segs,
            dur_ms,
            session_epoch=epoch,
            session_id=self._review_activation.session_id,
        ):
            self._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
            return
        self._review_bound_project_dir = getattr(getattr(self, "project_service", None), "project_dir", None)
        self._review_bound_identity = identity
        self._persist_review_sidecar_if_possible(user_initiated=True, notify_on_error=True)
        self._sync_workspace_player_lock_ui()

    def _on_start_review_mode_b_requested(self) -> None:
        """Explicit user action: acquire shared player lease and start Mode B timeline audit."""
        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return
        if self._has_valid_review_activation():
            Toast.show_warning(self, "Đang có phiên rà soát. Hãy tiếp tục hoặc kết thúc phiên hiện tại trước khi gửi nhóm mới.")
            return
        media_path = self._resolve_review_media_path()
        if not media_path:
            Toast.show_warning(
                self,
                "Chưa nạp video nguồn hợp lệ — vui lòng nạp video trước khi bắt đầu Chế độ B.",
            )
            return
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        dur_ms = self._get_current_video_duration_ms() if hasattr(self, "_get_current_video_duration_ms") else 0
        if not segs and int(dur_ms or 0) <= 0:
            Toast.show_warning(self, "Chưa có phụ đề hoặc thời lượng hợp lệ để mở Chế độ B.")
            return

        identity = self._current_review_identity()
        self._review_activation_epoch = int(getattr(self, "_review_activation_epoch", 0)) + 1
        epoch = self._review_activation_epoch
        self._review_activation = ReviewActivation(
            session_id=uuid.uuid4().hex,
            epoch=epoch,
            identity=identity,
            selected_ids=[],
            active=True,
        )

        coord = getattr(self, "playback_coordinator", None)
        if coord is not None and hasattr(coord, "reset_review_context"):
            coord.reset_review_context()

        self._arming_review_activation = True
        try:
            if coord is not None and hasattr(coord, "acquire_review_lease"):
                coord.acquire_review_lease(visible=True)
            self.switch_page(10, animate=False)
        finally:
            self._arming_review_activation = False

        if (
            self._review_activation is None
            or self._review_activation.epoch != epoch
            or self._review_activation.identity != self._current_review_identity()
            or not (hasattr(self, "stack") and self.stack.currentIndex() == 6)
        ):
            return

        self._reconcile_review_qc_state(save_sidecar=False)
        wf_widget = getattr(getattr(getattr(self, "timeline_widget", None), "container", None), "waveform", None)
        if wf_widget is not None:
            page.set_waveform_cache(
                getattr(wf_widget, "waveform_data", None),
                chunk_ms=int(getattr(wf_widget, "chunk_ms", 10) or 10),
                vad_data=getattr(wf_widget, "vad_data", None),
            )
        self._pending_review_restore = None
        if not page.activate_mode_b(
            segs,
            dur_ms,
            session_epoch=epoch,
            session_id=self._review_activation.session_id,
        ):
            self._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
            return
        self._review_bound_project_dir = getattr(getattr(self, "project_service", None), "project_dir", None)
        self._review_bound_identity = identity
        self._persist_review_sidecar_if_possible(user_initiated=True, notify_on_error=True)
        self._sync_workspace_player_lock_ui()

    def _on_review_completion_requested(self) -> None:
        """Close only after explicit QC completion, never on tab navigation."""
        if getattr(self, "_review_completion_in_progress", False):
            return
        page = getattr(self, "page_subtitle_review", None)
        if (
            page is None or not self._has_valid_review_activation()
            or getattr(self, "_arming_review_activation", False)
            or getattr(self, "_restoring_review_session", False)
            or not hasattr(self, "stack") or self.stack.currentIndex() != 6
            or not page.is_mode_a_queue_completed()
            or getattr(self, "_review_export_worker", None) is not None
        ):
            return
        # Use the existing transactional end/save/lease path. A failed save must
        # leave the current Review session and player ownership intact.
        self._review_completion_in_progress = True
        try:
            if self._end_review_session_and_release_player(return_to_workspace=True):
                QMessageBox.information(
                    self, "Hoàn tất rà soát",
                    "Không còn câu phụ đề cần rà soát trong nhóm này.\n"
                    "Đã kết thúc phiên và trả video player về Video Workspace.",
                )
        finally:
            self._review_completion_in_progress = False

    def _end_review_session_and_release_player(
        self,
        *,
        return_to_workspace: bool = False,
        skip_unsaved_prompt: bool = False,
        mark_ended: bool = True,
    ) -> bool:
        """Explicitly end Review session and return shared player lease back to Workspace."""
        page = getattr(self, "page_subtitle_review", None)
        if (
            not skip_unsaved_prompt
            and page is not None
            and hasattr(page, "has_unsaved_quick_edit")
            and page.has_unsaved_quick_edit()
        ):
            from PySide6.QtWidgets import QMessageBox

            choice = QMessageBox.question(
                self,
                "Sửa nhanh chưa lưu",
                "Đang có thay đổi chưa lưu ở khung Sửa nhanh tại Rà soát phụ đề.\n"
                "Bạn có muốn lưu trước khi kết thúc phiên và trả player về Workspace?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if choice == QMessageBox.StandardButton.Cancel:
                return False
            if choice == QMessageBox.StandardButton.Save:
                page._on_apply_quick_edit()

        self._pending_review_restore = None
        if mark_ended and page is not None:
            import copy
            from PySide6.QtWidgets import QMessageBox

            from core.review.review_state import ModeACursor, ModeCCursor

            backup_rs = copy.deepcopy(page.review_state.review_session)
            rs = page.review_state.review_session
            rs.status = "ended"
            rs.scope_ids = []
            rs.batch_selected_ids = []
            rs.active_segment_id = None
            rs.filter_key = "ALL"
            rs.current_page = 0
            rs.turn_index = 0
            rs.turn_core_start_ms = None
            rs.turn_core_end_ms = None
            rs.review_position_ms = 0
            rs.block_index = 0
            rs.extra_ranges = []
            rs.a_cursor = ModeACursor()
            rs.c_cursor = ModeCCursor()
            rs.gap_scope = []
            rs.c_active_region_ids = None
            rs.gap_markers = []
            rs.gap_heard_ranges = {}
            rs.gap_skipped_ids = []

            proj_dir = getattr(self, "_review_bound_project_dir", None) or getattr(
                getattr(self, "project_service", None), "project_dir", None
            )
            if proj_dir and os.path.isdir(proj_dir):
                saved_ok = self._persist_review_sidecar_if_possible(
                    user_initiated=True,
                    target_project_dir=proj_dir,
                    notify_on_error=False,
                    capture_active_snapshot=False,
                )
                if not saved_ok:
                    if not skip_unsaved_prompt:
                        ans = QMessageBox.warning(
                            self,
                            "Lỗi lưu trạng thái rà soát",
                            f"Không thể lưu trạng thái kết thúc vào review_state.json:\n{self._review_last_save_error}\n\n"
                            "Thử lưu lại hoặc Hủy để giữ nguyên phiên hiện tại?",
                            QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Cancel,
                            QMessageBox.StandardButton.Retry,
                        )
                        if ans == QMessageBox.StandardButton.Retry:
                            saved_ok = self._persist_review_sidecar_if_possible(
                                user_initiated=True,
                                target_project_dir=proj_dir,
                                notify_on_error=True,
                                capture_active_snapshot=False,
                            )
                        if not saved_ok:
                            page.review_state.review_session = backup_rs
                            return False
                    else:
                        Toast.show_error(
                            self,
                            f"Không thể lưu trạng thái kết thúc rà soát: {self._review_last_save_error}",
                        )

        self._deactivate_review_session(clear_playlist=True, reset_coordinator_review_ctx=True)
        coord = getattr(self, "playback_coordinator", None)
        ws_visible = bool(
            return_to_workspace or (hasattr(self, "stack") and self.stack.currentIndex() == 1)
        )
        if coord is not None:
            if hasattr(coord, "release_review_lease"):
                coord.release_review_lease(workspace_visible=ws_visible)
            else:
                coord.transition_to(PlaybackMode.WORKSPACE if ws_visible else PlaybackMode.NONE)
        if return_to_workspace and getattr(self, "_active_nav_index", None) != 1:
            self.switch_page(1, animate=False)
        else:
            self._sync_workspace_player_lock_ui()
        return True

    def _on_review_export_selected_requested(self, selected_ids: list) -> None:
        """Smart Review Export: explicit selection includes non-approved context; whole session stays error-only."""
        from datetime import datetime, timezone
        from PySide6.QtWidgets import QDialog, QMessageBox, QProgressDialog
        from core.media.segment_audio_exporter import build_preview_moan_suppress_filter
        from core.review.review_export_planner import plan_smart_review_export
        from core.review.review_export_worker import (
            SmartReviewExportWorker,
            list_planned_smart_review_output_paths,
        )
        from ui.dialogs.review_export_dialog import ReviewExportDialog

        if not self._has_valid_review_activation():
            Toast.show_warning(self, "Chưa có phiên Rà soát đang hoạt động.")
            return
        for attr in ("_review_export_worker", "_audio_export_worker"):
            w = getattr(self, attr, None)
            if w is not None and w.isRunning():
                Toast.show_info(self, "Đang xuất âm thanh, vui lòng chờ hoàn tất.")
                return

        video_path = self._resolve_review_media_path()
        if not video_path:
            Toast.show_warning(self, "Không tìm thấy video nguồn hợp lệ để xuất Review.")
            return

        page = getattr(self, "page_subtitle_review", None)
        if page is None:
            return
        segs = list(getattr(getattr(self, "sub_editor", None), "all_segments", []) or [])
        dur_ms = int(self._get_current_video_duration_ms() or 0) if hasattr(self, "_get_current_video_duration_ms") else 0

        def _make_plan(use_all: bool):
            return plan_smart_review_export(
                segs,
                page.review_state,
                sub_scope_ids=selected_ids,
                include_all_session=bool(use_all),
                duration_ms=dur_ms,
            )

        try:
            selected_plan = _make_plan(False)
            session_plan = _make_plan(True)
        except ValueError as exc:
            Toast.show_warning(self, str(exc))
            return

        if selected_plan.is_empty and session_plan.is_empty:
            Toast.show_info(self, "Không có lỗi cần xuất.")
            return

        initial_all = not bool(selected_ids)
        active_plan = session_plan if initial_all else selected_plan

        last_dir = getattr(self, "_last_review_export_dir", "") or getattr(self, "_last_audio_export_dir", "")
        default_dir = last_dir if last_dir and os.path.isdir(last_dir) else os.path.dirname(video_path)
        dlg = ReviewExportDialog(
            active_plan,
            default_dir=default_dir,
            plan_factory=_make_plan,
            initial_include_all_session=initial_all,
            parent=self,
        )
        if dlg.exec() != QDialog.Accepted:
            return
        opts = dlg.get_options()
        chosen_plan = opts.get("active_plan") or active_plan
        if chosen_plan.is_empty:
            Toast.show_info(self, "Không có lỗi cần xuất.")
            return
        out_dir = opts["output_dir"]
        if not out_dir:
            return

        planned_paths = list_planned_smart_review_output_paths(
            chosen_plan,
            out_dir,
            audio_format=opts["audio_format"],
            export_sub_audio=opts["export_sub_audio"],
            include_srt=opts["include_srt"],
            export_gap_audio=opts["export_gap_audio"],
            include_map=opts["include_map"],
        )
        existing = [os.path.basename(p) for p in planned_paths if os.path.exists(p)]
        if existing:
            ans = QMessageBox.question(
                self,
                "Xác nhận ghi đè tệp",
                "Các tệp sau đã tồn tại trong thư mục đích và sẽ bị ghi đè:\n- "
                + "\n- ".join(existing[:8]),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        snap_identity = self._current_review_identity()
        if not self._has_valid_review_activation():
            Toast.show_warning(self, "Phiên Rà soát hoặc nguồn video vừa thay đổi — đã hủy xuất.")
            return

        self._last_review_export_dir = out_dir
        audio_filter = (build_preview_moan_suppress_filter() or None) if opts["use_moan_filter"] else None
        source_meta = {
            "project_id": snap_identity[0],
            "source_fingerprint": snap_identity[1],
            "source_path": snap_identity[2],
            "track_id": snap_identity[3],
        }

        do_sub_audio = bool(opts["export_sub_audio"] and chosen_plan.sub_items)
        do_srt = bool(opts["include_srt"] and chosen_plan.sub_items)
        do_gap_audio = bool(opts["export_gap_audio"] and chosen_plan.marker_items)
        do_map = bool(opts["include_map"] and (do_sub_audio or do_gap_audio))
        total_steps = (
            (len(chosen_plan.sub_items) + 1 if do_sub_audio else 0)
            + (len(chosen_plan.marker_items) + 1 if do_gap_audio else 0)
            + (1 if do_srt else 0)
            + (1 if do_map else 0)
        )
        progress = QProgressDialog(
            f"Đang xuất Review ({len(chosen_plan.sub_items)} sub + {len(chosen_plan.marker_items)} gap)...",
            "Hủy",
            0,
            max(1, total_steps),
            self,
        )
        progress.setWindowTitle("Xuất Review thông minh")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()

        worker = SmartReviewExportWorker(
            video_path,
            chosen_plan,
            out_dir,
            audio_format=opts["audio_format"],
            export_sub_audio=do_sub_audio,
            include_srt=do_srt,
            export_gap_audio=do_gap_audio,
            include_map=do_map,
            sub_separator_ms=opts["sub_separator_ms"],
            gap_separator_ms=opts["gap_separator_ms"],
            audio_filter=audio_filter,
            source_identity=source_meta,
            parent=self,
        )
        self._review_export_worker = worker
        progress.canceled.connect(worker.cancel)
        worker.progress_signal.connect(
            lambda done, total, label, dlg_p=progress: (
                dlg_p.setMaximum(max(1, total)),
                dlg_p.setValue(done),
                dlg_p.setLabelText(f"Đang xuất {done}/{total}: {label}"),
            )
        )

        export_session_id = page.review_state.review_session.session_id
        export_completed = False

        def _cleanup(w=worker, dlg_p=progress):
            dlg_p.close()
            dlg_p.deleteLater()
            if getattr(self, "_review_export_worker", None) is w:
                self._review_export_worker = None
                if (export_completed and self._current_review_identity() == snap_identity
                    and page.review_state.review_session.session_id == export_session_id):
                    self._on_review_completion_requested()

        def _on_done(result):
            nonlocal export_completed
            if getattr(result, "cancelled", False) or getattr(worker, "_is_cancelled", False):
                Toast.show_info(self, "Đã hủy xuất Review và dọn các tệp tạm.")
                return
            if self._current_review_identity() != snap_identity:
                Toast.show_warning(self, "Nguồn dự án vừa đổi trong lúc xuất — hãy kiểm tra thư mục xuất.")
                return
            # Only the exact marker snapshots actually exported as gap audio may
            # be marked exported. Otherwise auto-completion could discard work.
            if page.review_state.review_session.session_id == export_session_id and do_gap_audio:
                exported_mids = {
                    (m.marker_id, m.gap_id, m.start_ms, m.end_ms, m.qc_tag, m.note)
                    for m in chosen_plan.marker_items
                }
                stamp = datetime.now(timezone.utc).isoformat()
                for gm in page.review_state.review_session.gap_markers:
                    key = (gm.marker_id, gm.gap_id, gm.start_ms, gm.end_ms, gm.qc_tag, gm.note)
                    if gm.is_exportable and key in exported_mids:
                        gm.exported_at = stamp
                self._persist_review_sidecar_if_possible(user_initiated=False)
            names = [os.path.basename(p) for p in getattr(result, "exported_files", ()) if p]
            export_completed = bool(names)
            Toast.show_success(
                self,
                f"Đã xuất Review ({len(chosen_plan.sub_items)} sub, {len(chosen_plan.marker_items)} gap):\n"
                + ", ".join(names),
            )

        def _on_err(err: str):
            Toast.show_warning(self, f"Lỗi xuất Review: {err}")

        worker.finished_signal.connect(_on_done)
        worker.error_signal.connect(_on_err)
        worker.finished.connect(_cleanup)
        worker.start()

    def _on_review_open_in_studio(self, segment_id: str) -> None:
        """Explicit user action: jump to Studio Workspace and select the requested segment."""
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        target_idx = -1
        for i, seg in enumerate(segs):
            sid = str(seg.get("id") or f"stt:{seg.get('stt', i + 1)}")
            if sid == str(segment_id):
                target_idx = i
                break
        self.switch_page(1, animate=False)
        if target_idx >= 0 and hasattr(self, "sub_editor"):
            if hasattr(self.sub_editor, "select_segment"):
                self.sub_editor.select_segment(target_idx)

    def _on_review_edit_segment_requested(
        self, segment_id: str, new_text: str, new_start_ms: int, new_end_ms: int
    ) -> None:
        """Commit quick text/timing edits from Review through GlobalUndoManager without switching tabs."""
        if not self._has_valid_review_activation():
            return
        page = getattr(self, "page_subtitle_review", None)
        if (
            page is not None
            and getattr(page, "_mode", "selected") == "selected"
            and str(segment_id) not in set(page.selected_scope_ids)
        ):
            return
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        target_idx = -1
        for i, seg in enumerate(segs):
            sid = str(seg.get("id") or f"stt:{seg.get('stt', i + 1)}")
            if sid == str(segment_id):
                target_idx = i
                break
        if target_idx < 0:
            return
        seg = segs[target_idx]
        if new_end_ms <= new_start_ms:
            Toast.show_warning(self, "Source End phải lớn hơn Source Start.")
            return

        # Collision check against neighbors (warn user instead of auto-deleting any subtitle)
        from ui.SubEditor import time_str_to_ms
        for i, other in enumerate(segs):
            if i == target_idx:
                continue
            os_ms = int(other.get("start_ms")) if other.get("start_ms") is not None else time_str_to_ms(str(other.get("start", "00:00:00,000")))
            oe_ms = int(other.get("end_ms")) if other.get("end_ms") is not None else time_str_to_ms(str(other.get("end", "00:00:00,000")))
            if new_start_ms < oe_ms and new_end_ms > os_ms:
                Toast.show_warning(
                    self,
                    f"Cảnh báo: Mốc thời gian giao với câu #{other.get('stt', i + 1)} (vẫn giữ nguyên các câu hiện có).",
                )
                break

        old_text = str(seg.get("text", "") or "")
        old_start = seg.get("start")
        old_end = seg.get("end")
        old_s_ms = int(seg.get("start_ms")) if seg.get("start_ms") is not None else time_str_to_ms(str(old_start or "00:00:00,000"))
        old_e_ms = int(seg.get("end_ms")) if seg.get("end_ms") is not None else time_str_to_ms(str(old_end or "00:00:00,000"))

        text_changed = (old_text != new_text)
        timing_changed = (old_s_ms != new_start_ms or old_e_ms != new_end_ms)
        if not text_changed and not timing_changed:
            return

        from core.subtitle.edit_text_command import EditTextCommand
        from core.subtitle.edit_timing_command import EditTimingCommand

        text_cmd = EditTextCommand(target_idx, old_text, new_text, segs) if text_changed else None
        timing_cmd = None
        if timing_changed:
            fmt_s = self.sub_editor.ms_to_time_str(new_start_ms) if isinstance(old_start, str) else new_start_ms
            fmt_e = self.sub_editor.ms_to_time_str(new_end_ms) if isinstance(old_end, str) else new_end_ms
            timing_cmd = EditTimingCommand(target_idx, old_start, old_end, fmt_s, fmt_e, data_provider=segs)

        if text_cmd is not None and timing_cmd is not None:
            from core.subtitle.base_command import SubtitleCommand

            class _CompositeQuickEditCommand(SubtitleCommand):
                def __init__(self, sub_cmds, data_provider):
                    super().__init__("Sửa nhanh phụ đề (Review)", data_provider)
                    self._sub_cmds = list(sub_cmds)

                def redo(self):
                    for sub_cmd in self._sub_cmds:
                        sub_cmd.redo()

                def undo(self):
                    for sub_cmd in reversed(self._sub_cmds):
                        sub_cmd.undo()

            self.undo_manager.push(_CompositeQuickEditCommand([text_cmd, timing_cmd], segs))
        elif text_cmd is not None:
            self.undo_manager.push(text_cmd)
        elif timing_cmd is not None:
            self.undo_manager.push(timing_cmd)

    def _on_review_add_missing_speech_requested(
        self, source_start_ms: int, source_end_ms: int, text: str
    ) -> None:
        """Create a new subtitle at explicit Source Time from Review via AddCommand / GlobalUndoManager.

        Never switches tabs, never auto-plays, never mutates Workspace playhead, never auto-deletes colliding subs.
        """
        if not self._has_valid_review_activation():
            return
        if source_end_ms <= source_start_ms:
            Toast.show_warning(self, "Khoảng Source Time không hợp lệ.")
            return
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        from core.subtitle.add_command import AddCommand
        from ui.SubEditor import time_str_to_ms

        # Collision check against existing subtitles (warn user instead of auto-deleting any subtitle)
        for i, other in enumerate(segs):
            os_ms = int(other.get("start_ms")) if other.get("start_ms") is not None else time_str_to_ms(str(other.get("start", "00:00:00,000")))
            oe_ms = int(other.get("end_ms")) if other.get("end_ms") is not None else time_str_to_ms(str(other.get("end", "00:00:00,000")))
            if source_start_ms < oe_ms and source_end_ms > os_ms:
                Toast.show_warning(
                    self,
                    f"Cảnh báo: Câu mới giao với câu #{other.get('stt', i + 1)} (vẫn giữ nguyên các câu hiện có).",
                )
                break

        insert_idx = len(segs)
        for i, seg in enumerate(segs):
            s_ms = int(seg.get("start_ms")) if seg.get("start_ms") is not None else time_str_to_ms(str(seg.get("start", "00:00:00,000")))
            if s_ms > source_start_ms:
                insert_idx = i
                break

        cmd = AddCommand(insert_idx, int(source_start_ms), int(source_end_ms), segs, text=text)
        # Ensure string SRT formatting consistency when project uses SRT string fields
        if isinstance(cmd.new_segment.get("start"), int):
            cmd.new_segment["start"] = self.sub_editor.ms_to_time_str(source_start_ms)
            cmd.new_segment["end"] = self.sub_editor.ms_to_time_str(source_end_ms)
            cmd.new_segment["start_ms"] = int(source_start_ms)
            cmd.new_segment["end_ms"] = int(source_end_ms)

        new_seg_id = str(cmd.new_segment.get("id") or "")
        page = getattr(self, "page_subtitle_review", None)
        if page is not None:
            # Invalidate timeline coverage overlapping newly added speech & resolve matching open missing-speech issues
            page.review_state.invalidate_timeline_range(
                int(source_start_ms), int(source_end_ms), invalidate_audio=True
            )
            if new_seg_id:
                for issue in page.review_state.missing_speech_issues:
                    if issue.is_open and issue.source_start_ms < source_end_ms and issue.source_end_ms > source_start_ms:
                        page.review_state.resolve_missing_speech_issue(issue.issue_id, new_seg_id)

        if new_seg_id:
            self._review_pending_added_seg_id = new_seg_id
        self.undo_manager.push(cmd)
        self._review_pending_added_seg_id = None
        self._persist_review_sidecar_if_possible(user_initiated=True)

    def _refresh_export_qc_warning(self):
        """Recompute latest QC metrics and update Export Center soft warning (never locks export)."""
        page_export = getattr(self, "page_export", None)
        page_review = getattr(self, "page_subtitle_review", None)
        if page_export is None or page_review is None or not hasattr(page_export, "update_qc_summary"):
            return None
        self._reconcile_review_qc_state(save_sidecar=False, refresh_export=False)
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", []) or []
        dur_ms = self._get_current_video_duration_ms() if hasattr(self, "_get_current_video_duration_ms") else 0
        metrics = page_review.review_state.compute_metrics(segs, dur_ms)
        page_export.update_qc_summary(metrics)
        return metrics

    def _close_other_floating_dialogs(self, except_dialog=None):
        """Đảm bảo chỉ có một bảng/hộp thoại nổi được mở tại một thời điểm."""
        candidates = [
            getattr(self, "model_config_dialog", None),
            getattr(self, "asr_vad_config_dialog", None),
            getattr(self, "_active_hotkeys_dialog", None),
        ]
        for dlg in candidates:
            if dlg is not None and dlg is not except_dialog and dlg.isVisible():
                dlg.hide()

    def _open_config_dialog(self, attr_name: str):
        dlg = getattr(self, attr_name, None)
        if dlg is None:
            return
        self._close_other_floating_dialogs(except_dialog=dlg)
        self._refresh_workspace_model_banner()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _open_model_config_dialog(self):
        self._open_config_dialog("model_config_dialog")

    def _open_asr_vad_config_dialog(self):
        self._open_config_dialog("asr_vad_config_dialog")

    def _refresh_workspace_model_banner(self):
        banner = getattr(self, "btn_workspace_model_banner", None)
        vad_banner = getattr(self, "btn_workspace_vad_banner", None)
        panel = getattr(self, "generation_panel", None)
        if panel is None:
            return
        try:
            model_name = (
                panel._get_effective_model_size()
                if hasattr(panel, "_get_effective_model_size")
                else panel._combo_value(panel.cmb_model)
            ) or "—"
            compute = panel._combo_value(panel.cmb_compute) if hasattr(panel, "cmb_compute") else ""
            lang = panel.cmb_language.currentText() if hasattr(panel, "cmb_language") else ""
            spec_combo = getattr(panel, "cmb_specialized_model", None)
            is_spec = bool(spec_combo is not None and panel._combo_value(spec_combo))
            preset = (
                panel.cmb_vad_preset.currentData()
                if hasattr(panel, "cmb_vad_preset")
                else "standard"
            )
            if banner is not None:
                tag = "Chuyên ngữ" if is_spec else "Model"
                parts = [f"{tag}: {model_name}"]
                if compute:
                    parts.append(compute)
                if lang and lang != "Auto Detect":
                    parts.append(lang)
                banner.setText(" · ".join(parts))
                banner.setToolTip(
                    f"Model ASR đang chọn: {model_name}\n"
                    f"Compute Type: {compute or '—'} · Language: {lang or 'Auto Detect'}\n"
                    "Nhấn để mở bảng Cấu hình Model ASR."
                )
            if vad_banner is not None:
                preset_map = {
                    "custom": "Custom",
                    "standard": "Standard",
                    **{
                        p["key"]: p["short_label"]
                        for p in getattr(panel, "_FIXED_VAD_PRESETS", ())
                    },
                }
                preset_short = preset_map.get(str(preset), str(preset or "Standard"))
                min_sil = panel.spin_min_silence.value() if hasattr(panel, "spin_min_silence") else 500
                thresh = panel.spin_vad_threshold.value() if hasattr(panel, "spin_vad_threshold") else 0.45
                pad = panel.spin_speech_pad.value() if hasattr(panel, "spin_speech_pad") else 350
                max_sp = panel.spin_max_speech.value() if hasattr(panel, "spin_max_speech") else 15.0
                apply_rescan = (
                    panel.chk_apply_preset_rescan.isChecked()
                    if hasattr(panel, "chk_apply_preset_rescan")
                    else False
                )
                cond_prev = (
                    panel.chk_condition_on_previous_text.isChecked()
                    if hasattr(panel, "chk_condition_on_previous_text")
                    else True
                )
                moan_filter = (
                    panel.chk_moan_filter.isChecked()
                    if hasattr(panel, "chk_moan_filter")
                    else False
                )
                moan_suffix = " · Lọc rên" if moan_filter else ""
                vad_banner.setText(f"VAD: {preset_short} · {min_sil}ms / {thresh:.2f}{moan_suffix}")
                vad_banner.setToolTip(
                    f"ASR / VAD Preset: {preset_short}\n"
                    f"• Min Silence: {min_sil} ms\n"
                    f"• VAD Threshold: {thresh:.2f}\n"
                    f"• Speech Pad: {pad} ms\n"
                    f"• Max Speech: {max_sp:.1f} s\n"
                    f"• Giữ ngữ cảnh câu trước (Large-v3): {'Bật' if cond_prev else 'Tắt'}\n"
                    f"• Áp dụng cho Quét lại & Gen câu chọn: {'Bật' if apply_rescan else 'Tắt'}\n"
                    f"• Lọc tiếng rên / thở: {'Bật' if moan_filter else 'Tắt'}\n"
                    "Nhấn để mở bảng Cấu hình ASR / VAD & Thông số."
                )
        except Exception:
            pass

    def _on_apply_recommended_hardware_config(self, model: str, compute: str):
        if hasattr(self, "generation_panel"):
            self.generation_panel.apply_recommended_settings(model, compute)
            self.append_log(f"[HARDWARE] Đã áp dụng cấu hình đề xuất: Model={model}, Compute={compute}")
            self.switch_page(1)

    def _apply_liquid_to_all_listboxes(self):
        """Tự động cấy hiệu ứng kính lỏng đàn hồi cho toàn bộ QListWidget trong ứng dụng."""
        try:
            from ui.liquid_physics import apply_liquid_overlay
            from PySide6.QtWidgets import QListWidget
            if not hasattr(self, "_active_list_liquids"):
                self._active_list_liquids = []
            for child in self.findChildren(QListWidget):
                overlay = apply_liquid_overlay(child)
                if overlay:
                    self._active_list_liquids.append(overlay)
        except Exception:
            pass

    @staticmethod
    def _extract_dropped_srt_paths(mime_data) -> list[str]:
        if mime_data is None or not mime_data.hasUrls():
            return []
        paths: list[str] = []
        for u in mime_data.urls():
            local_path = u.toLocalFile()
            if local_path and local_path.lower().endswith(".srt") and os.path.isfile(local_path):
                paths.append(local_path)
        return paths

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        event.accept()

    def dropEvent(self, event):
        event.accept()
        urls = event.mimeData().urls()

        # Kiểm tra nếu người dùng kéo thả file bản dịch .srt vào bất kỳ đâu trên cửa sổ app
        srt_paths = self._extract_dropped_srt_paths(event.mimeData())
        if srt_paths:
            try:
                self._handle_dropped_srt_paths(srt_paths)
            except Exception as drop_exc:
                if hasattr(self, "append_log"):
                    self.append_log(f"[SRT Drop] Lỗi khi nạp file SRT kéo thả: {drop_exc}")
                Toast.show_error(self, f"Lỗi khi nạp file SRT kéo thả: {drop_exc}")
            return

        # Kiểm tra nếu người dùng kéo thả thư mục chứa video
        for u in urls:
            local_path = u.toLocalFile()
            if local_path:
                norm_dir = os.path.normpath(local_path)
                if os.path.isdir(norm_dir):
                    self._action_quick_folder_project(folder_path=norm_dir)
                    return

        valid_exts = ('.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv')
        valid_files = [u.toLocalFile() for u in urls if u.toLocalFile().lower().endswith(valid_exts)]

        added = []
        for f in valid_files:
            if self.queue_mgr.add_video(f):
                added.append(f)
        if added:
            self._start_metadata_worker(added)
            self.on_queue_item_clicked(added[-1], fresh_project=True)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            # Only the 42px topbar is a drag handle. Child widgets such as
            # dock controls must keep their native mouse interaction.
            self._is_dragging = event.position().toPoint().y() <= 42
            if self._is_dragging:
                self.old_pos = event.globalPosition().toPoint()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if event.buttons() == Qt.LeftButton and self._is_dragging:
            delta = event.globalPosition().toPoint() - self.old_pos
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.old_pos = event.globalPosition().toPoint()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._is_dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        pos_y = event.position().toPoint().y() if hasattr(event, "position") else event.pos().y()
        if event.button() == Qt.LeftButton and pos_y <= 42:
            self._toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def apply_saved_settings(self):
        s = load_settings()
        if not s: return
        enabled = s.get("canonical_auto_save_enabled", True)
        delay = s.get("canonical_auto_save_delay_ms", 1000)
        if delay not in (500, 1000, 2000, 5000):
            delay = 1000
        self.page_settings.canonical_autosave_checkbox.blockSignals(True)
        self.page_settings.canonical_autosave_delay_combo.blockSignals(True)
        self.page_settings.canonical_autosave_checkbox.setChecked(bool(enabled))
        delay_index = self.page_settings.canonical_autosave_delay_combo.findData(delay)
        if delay_index >= 0:
            self.page_settings.canonical_autosave_delay_combo.setCurrentIndex(delay_index)
        self.page_settings.canonical_autosave_checkbox.blockSignals(False)
        self.page_settings.canonical_autosave_delay_combo.blockSignals(False)
        self.canonical_save_coordinator.set_enabled(bool(enabled))
        self.canonical_save_coordinator.set_delay_ms(delay)
        if "motion_preset" in s:
            saved_preset = "shutter_ribbon" if s["motion_preset"] == "flip_ribbon" else s["motion_preset"]
            idx = self.page_settings.motion_preset_combo.findData(saved_preset)
            if idx >= 0: self.page_settings.motion_preset_combo.setCurrentIndex(idx)
        if "sub_appear" in s:
            saved_appear = "shutter_in" if s["sub_appear"] == "flip_in" else s["sub_appear"]
            idx = self.page_settings.appear_combo.findData(saved_appear)
            if idx >= 0: self.page_settings.appear_combo.setCurrentIndex(idx)
        if "sub_disappear" in s:
            saved_disappear = "shutter_out" if s["sub_disappear"] == "flip_out" else s["sub_disappear"]
            idx = self.page_settings.disappear_combo.findData(saved_disappear)
            if idx >= 0: self.page_settings.disappear_combo.setCurrentIndex(idx)
        if "text_effect" in s:
            idx = self.page_settings.text_effect_combo.findData(s["text_effect"])
            if idx >= 0: self.page_settings.text_effect_combo.setCurrentIndex(idx)

        self.apply_motion_config_to_player()
        
        if "output_dir" in s:
            saved_dir = s["output_dir"]
            # Chống khôi phục thư mục tạm thời gian chạy đã bị xoá hoặc thư mục rác pytest
            import tempfile
            is_stale_temp = (
                "temp" in saved_dir.lower()
                or "pytest" in saved_dir.lower()
                or "tmp" in saved_dir.lower()
                or saved_dir.startswith(tempfile.gettempdir())
            )
            if is_stale_temp or not os.path.exists(saved_dir):
                saved_dir = ""
            self.out_input.blockSignals(True)
            self.page_export.out_edit.blockSignals(True)
            self.out_input.setText(saved_dir)
            self.page_export.out_edit.setText(saved_dir)
            self.out_input.blockSignals(False)
            self.page_export.out_edit.blockSignals(False)
            self.output_dir = saved_dir
        if "model_size" in s:
            idx = self.page_settings.model_combo.findData(s["model_size"])
            if idx >= 0: self.page_settings.model_combo.setCurrentIndex(idx)
        if "compute_type" in s:
            idx = self.page_settings.compute_combo.findData(s["compute_type"])
            if idx >= 0: self.page_settings.compute_combo.setCurrentIndex(idx)
        if "use_vad" in s:
            self.page_settings.chk_vad.setChecked(s["use_vad"])
        if "min_silence_ms" in s:
            self.page_settings.silence_spin.setValue(s.get("min_silence_ms", 500))
        if "do_hardsub" in s:
            self.page_settings.chk_hardsub_enable.setChecked(s["do_hardsub"])
        if "font_name" in s:
            self.page_settings.font_combo.setCurrentText(s["font_name"])
        if "font_size" in s:
            self.page_settings.size_spin.setValue(s["font_size"])
        if "auto_audio_style" in s and hasattr(self.page_settings, "chk_auto_audio_style"):
            self.page_settings.chk_auto_audio_style.blockSignals(True)
            self.page_settings.chk_auto_audio_style.setChecked(bool(s["auto_audio_style"]))
            self.page_settings.chk_auto_audio_style.blockSignals(False)
        chk_batch_timing = getattr(getattr(self, "page_export", None), "chk_batch_import_apply_timing", None)
        if "batch_import_apply_timing" in s and chk_batch_timing is not None:
            chk_batch_timing.blockSignals(True)
            chk_batch_timing.setChecked(bool(s["batch_import_apply_timing"]))
            chk_batch_timing.blockSignals(False)
        chk_batch_gaps = getattr(getattr(self, "page_export", None), "chk_batch_export_include_gaps", None)
        if "batch_export_include_gaps" in s and chk_batch_gaps is not None:
            chk_batch_gaps.blockSignals(True)
            chk_batch_gaps.setChecked(bool(s["batch_export_include_gaps"]))
            chk_batch_gaps.blockSignals(False)
        chk_drop_cleanup = getattr(getattr(self, "page_export", None), "chk_batch_drop_auto_cleanup", None)
        spin_drop_delay = getattr(getattr(self, "page_export", None), "spin_batch_drop_cleanup_delay_sec", None)
        if chk_drop_cleanup is not None and "batch_drop_auto_cleanup" in s:
            enabled = bool(s["batch_drop_auto_cleanup"])
            chk_drop_cleanup.blockSignals(True)
            chk_drop_cleanup.setChecked(enabled)
            chk_drop_cleanup.blockSignals(False)
            if spin_drop_delay is not None:
                spin_drop_delay.setEnabled(enabled)
        if spin_drop_delay is not None and "batch_drop_cleanup_delay_sec" in s:
            try:
                delay_val = max(5, min(60, int(s["batch_drop_cleanup_delay_sec"])))
            except (TypeError, ValueError):
                delay_val = 20
            spin_drop_delay.blockSignals(True)
            spin_drop_delay.setValue(delay_val)
            spin_drop_delay.blockSignals(False)
        gen_panel = getattr(self, "generation_panel", None)
        if gen_panel is not None and any(
            k in s for k in ("asr_model_size", "asr_specialized_model", "asr_compute_type")
        ):
            gen_panel._restoring_timing_settings = True
            try:
                if "asr_model_size" in s and hasattr(gen_panel, "cmb_model"):
                    idx = gen_panel.cmb_model.findData(s["asr_model_size"])
                    if idx >= 0:
                        gen_panel.cmb_model.setCurrentIndex(idx)
                if "asr_specialized_model" in s and hasattr(gen_panel, "cmb_specialized_model"):
                    idx = gen_panel.cmb_specialized_model.findData(s["asr_specialized_model"])
                    if idx >= 0:
                        gen_panel.cmb_specialized_model.setCurrentIndex(idx)
                if "asr_compute_type" in s and hasattr(gen_panel, "cmb_compute"):
                    idx = gen_panel.cmb_compute.findData(s["asr_compute_type"])
                    if idx >= 0:
                        gen_panel.cmb_compute.setCurrentIndex(idx)
                if hasattr(gen_panel, "_on_model_selection_changed"):
                    gen_panel._on_model_selection_changed(apply_vad_defaults=False)
                if hasattr(gen_panel, "_sync_model_box_exclusivity"):
                    gen_panel._sync_model_box_exclusivity()
            finally:
                gen_panel._restoring_timing_settings = False
            if hasattr(self, "_refresh_workspace_model_banner"):
                self._refresh_workspace_model_banner()

    def _persist_canonical_setting(self, key, value):
        if key == "output_dir" and isinstance(value, str):
            import tempfile
            lower_val = value.lower()
            if "temp" in lower_val or "pytest" in lower_val or "tmp" in lower_val or value.startswith(tempfile.gettempdir()):
                return
        settings = load_settings()
        settings[key] = value
        save_settings(settings)

    def _on_export_dir_changed(self, new_dir: str):
        cleaned = new_dir.strip()
        if self.out_input.text().strip() != cleaned:
            self.out_input.blockSignals(True)
            self.out_input.setText(cleaned)
            self.out_input.blockSignals(False)
        self.output_dir = cleaned
        self._persist_canonical_setting("output_dir", cleaned)

    def _on_out_input_changed(self, new_dir: str):
        cleaned = new_dir.strip()
        if self.page_export.out_edit.text().strip() != cleaned:
            self.page_export.out_edit.blockSignals(True)
            self.page_export.out_edit.setText(cleaned)
            self.page_export.out_edit.blockSignals(False)
        self.output_dir = cleaned
        self._persist_canonical_setting("output_dir", cleaned)

    def _on_canonical_autosave_enabled_changed(self, state):
        enabled = bool(state)
        self.canonical_save_coordinator.set_enabled(enabled)
        self._persist_canonical_setting("canonical_auto_save_enabled", enabled)

    def _on_canonical_autosave_delay_changed(self, index):
        delay = self.page_settings.canonical_autosave_delay_combo.itemData(index)
        if delay is None:
            return
        self.canonical_save_coordinator.set_delay_ms(int(delay))
        self._persist_canonical_setting("canonical_auto_save_delay_ms", int(delay))

    def _debug_category_controls(self):
        return {
            category: getattr(self.page_settings, control_name)
            for category, control_name in self._DEBUG_CATEGORY_CONTROLS
        }

    def _sync_debug_logging_controls(self):
        controls = self._debug_category_controls()
        all_controls = [self.page_settings.chk_debug_logging_master, *controls.values()]
        blockers = [QSignalBlocker(control) for control in all_controls]

        self.page_settings.chk_debug_logging_master.setChecked(
            self._debug_config.master_enabled
        )
        for category, control in controls.items():
            control.setChecked(category in self._debug_config.enabled_categories)
            control.setEnabled(self._debug_config.master_enabled)
        del blockers

    def _on_debug_master_changed(self, state):
        self._debug_config.master_enabled = bool(state)
        self._sync_debug_logging_controls()

    def _on_debug_category_changed(self, category, state):
        if state:
            self._debug_config.enabled_categories.add(category)
        else:
            self._debug_config.enabled_categories.discard(category)

    def _update_canonical_save_status(self):
        coordinator = getattr(self, "canonical_save_coordinator", None)
        label = getattr(self, "canonical_save_status_label", None)
        if coordinator is None:
            return
        countdown = coordinator.countdown_text()
        status = coordinator.status_text()
        text = f"Auto Save · {status}"
        if countdown:
            text += f" · {countdown}"
        if label is not None:
            label.setToolTip(text)
            label.setPixmap(get_icon("check", "#10B981", 14).pixmap(14, 14))

        project_service = getattr(self, "project_service", None)
        project = getattr(project_service, "current_project", None)
        project_root = getattr(project_service, "project_dir", None)
        project_status = format_project_status(
            project,
            countdown or status,
            project_root=project_root,
        )
        project_label = getattr(self, "lbl_project_status", None)
        if project_label is not None:
            project_label.setToolTip(project_status)
            available_width = max(80, project_label.contentsRect().width())
            project_label.setText(
                project_label.fontMetrics().elidedText(
                    project_status,
                    Qt.TextElideMode.ElideMiddle,
                    available_width,
                )
            )
    def on_motion_preset_changed(self):
        preset = self.page_settings.motion_preset_combo.currentData()
        
        self.page_settings.appear_combo.blockSignals(True)
        self.page_settings.disappear_combo.blockSignals(True)
        self.page_settings.text_effect_combo.blockSignals(True)

        preset_values = {
            "silk_shimmer": ("wipe_right", "wipe_out", "shimmer"),
            "smooth_reader": ("curtain_open", "curtain_close", "smooth_word_fade"),
            "lead_focus": ("drop_in", "rise_out", "lead_spark"),
            "shutter_ribbon": ("shutter_in", "shutter_out", "ribbon_sweep"),
            "glitch_snap_preset": ("glitch_snap", "glitch_cut", "normal"),
            "visual_novel": ("wipe_right", "wipe_out", "typewriter"),
            "slide_breeze": ("slide_left", "slide_right", "normal"),
            "off": ("instant", "instant", "normal"),
        }.get(preset)
        if preset_values:
            for combo, value in zip(
                (self.page_settings.appear_combo, self.page_settings.disappear_combo, self.page_settings.text_effect_combo),
                preset_values,
            ):
                idx = combo.findData(value)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

        self.page_settings.appear_combo.blockSignals(False)
        self.page_settings.disappear_combo.blockSignals(False)
        self.page_settings.text_effect_combo.blockSignals(False)

        self.apply_motion_config_to_player()

    def apply_motion_config_to_player(self):
        if not hasattr(self.video_player, 'anim_config') or not hasattr(self.video_player, 'anim_controller'):
            return

        preset = self.page_settings.motion_preset_combo.currentData()
        appear = self.page_settings.appear_combo.currentData()
        disappear = self.page_settings.disappear_combo.currentData()
        effect = self.page_settings.text_effect_combo.currentData()

        if preset == "off":
            self.video_player.anim_config.enabled = False
        else:
            self.video_player.anim_config.enabled = True
            fade_timings = {
                "silk_shimmer": (170, 150),
                "smooth_reader": (160, 140),
                "lead_focus": (160, 150),
                "shutter_ribbon": (160, 140),
                "glitch_snap_preset": (100, 90),
                "visual_novel": (100, 130),
                "slide_breeze": (180, 160),
            }
            fin, fout = fade_timings.get(preset, (160, 140))
            self.video_player.anim_config.fade_in_ms = fin
            self.video_player.anim_config.fade_out_ms = fout

        appear_map = {
            "wipe_right": SubtitleAppearMode.WIPE_RIGHT,
            "curtain_open": SubtitleAppearMode.CURTAIN_OPEN,
            "shutter_in": SubtitleAppearMode.SHUTTER_IN,
            "glitch_snap": SubtitleAppearMode.GLITCH_SNAP,
            "slide_left": SubtitleAppearMode.SLIDE_LEFT,
            "drop_in": SubtitleAppearMode.DROP_IN,
            "instant": SubtitleAppearMode.INSTANT,
        }
        self.video_player.anim_config.appear_mode = appear_map.get(appear, SubtitleAppearMode.WIPE_RIGHT)

        disappear_map = {
            "wipe_out": SubtitleDisappearMode.WIPE_OUT,
            "curtain_close": SubtitleDisappearMode.CURTAIN_CLOSE,
            "shutter_out": SubtitleDisappearMode.SHUTTER_OUT,
            "glitch_cut": SubtitleDisappearMode.GLITCH_CUT,
            "rise_out": SubtitleDisappearMode.RISE_OUT,
            "slide_right": SubtitleDisappearMode.SLIDE_RIGHT,
            "instant": SubtitleDisappearMode.INSTANT,
        }
        self.video_player.anim_config.disappear_mode = disappear_map.get(disappear, SubtitleDisappearMode.WIPE_OUT)

        effect_map = {
            "normal": SubtitleTextEffect.NORMAL,
            "shimmer": SubtitleTextEffect.SHIMMER,
            "smooth_word_fade": SubtitleTextEffect.SMOOTH_WORD_FADE,
            "lead_spark": SubtitleTextEffect.LEAD_SPARK,
            "ribbon_sweep": SubtitleTextEffect.RIBBON_SWEEP,
            "typewriter": SubtitleTextEffect.TYPEWRITER,
        }
        self.video_player.anim_config.text_effect = effect_map.get(effect, SubtitleTextEffect.NORMAL)

        self.video_player.anim_controller.update_config(self.video_player.anim_config)
        if hasattr(self.video_player, "subtitle_overlay") and self.video_player.subtitle_overlay:
            self.video_player.subtitle_overlay.update()
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)

    def update_hardware_info(self):
        try:
            import torch
            if torch.cuda.is_available():
                gpu_name = torch.cuda.get_device_name(0)
                total = torch.cuda.get_device_properties(0).total_memory / (1024**3)
                alloc = torch.cuda.memory_allocated(0) / (1024**3)
                vram_str = f"{alloc:.1f} / {total:.1f} GB"
            else:
                gpu_name, vram_str = "CPU Only", "N/A"
        except (ImportError, RuntimeError, AttributeError):
            gpu_name, vram_str = "RTX GPU", "--"

        self.page_dashboard.update_hardware(gpu_name, vram_str, self.page_dashboard.card_cpu_val.text(), self.page_dashboard.card_status_val.text())

    def update_cpu_usage(self):
        try:
            import psutil
            cpu_str = f"{psutil.cpu_percent(interval=None):.1f}%"
            self.page_dashboard.card_cpu_val.setText(cpu_str)
        except (ImportError, OSError, RuntimeError):
            return

    def _start_metadata_worker(self, video_paths):
        if not video_paths: return
        if not hasattr(self, 'meta_workers'): self.meta_workers = []
        w = MetadataWorker(video_paths)
        w.metadata_parsed.connect(self.queue_mgr.update_metadata)
        w.finished.connect(lambda worker=w: self.meta_workers.remove(worker) if worker in self.meta_workers else None)
        self.meta_workers.append(w)
        w.start()

    def select_videos(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn Video", "", "Media (*.mp4 *.mkv *.avi *.mov *.wmv)")
        if files:
            added = [f for f in files if self.queue_mgr.add_video(f)]
            self._start_metadata_worker(added)
            if added:
                self.on_queue_item_clicked(added[-1], fresh_project=True)

    def select_srt_for_video(self):
        vid, _ = QFileDialog.getOpenFileName(self, "Chọn Video", "", "Media (*.mp4 *.mkv *.avi *.mov *.wmv)")
        if vid:
            srt, _ = QFileDialog.getOpenFileName(self, "Chọn file Phụ đề / Draft", "", "Subtitle & Draft (*.srt *.ai-subtitle-draft)")
            if srt:
                if vid not in self.queue_mgr.get_items():
                    self.queue_mgr.add_video(vid)
                    self._start_metadata_worker([vid])
                self.queue_mgr.set_srt_for_video(vid, srt)
                self.on_queue_item_clicked(vid)

    def _queue_project_identity_matches(self, project_id=None, project_root=None):
        identity_method = getattr(type(self.project_service), "is_current_project_identity", None)
        if identity_method is not None:
            return bool(
                self.project_service.is_current_project_identity(
                    project_id, project_root
                )
            )

        current = getattr(self.project_service, "current_project", None)
        if current is None:
            return False
        if project_id is not None and getattr(current, "project_id", None) != project_id:
            return False
        if project_root is not None:
            current_root = getattr(self.project_service, "project_dir", None)
            if not current_root:
                return False
            return os.path.normcase(os.path.abspath(current_root)) == os.path.normcase(
                os.path.abspath(project_root)
            )
        return project_id is not None

    def clear_files(self):
        flush = getattr(self, "_flush_canonical_save_before_clear_queue", None)
        if flush:
            flush()
        if getattr(self, "revision_tracker", None) and self.revision_tracker.is_dirty:
            project = getattr(self.project_service, "current_project", None)
            project_name = getattr(project, "name", "hiện tại")
            reply = QMessageBox.question(
                self,
                "Lưu thay đổi?",
                f"Dự án '{project_name}' có thay đổi chưa được lưu. Bạn có muốn lưu lại trước khi xóa hàng đợi không?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if reply == QMessageBox.Cancel:
                return
            if reply == QMessageBox.Save and not self.action_save_project():
                return

        if callable(getattr(self, "cancel_processing", None)):
            self.cancel_processing()
        # Flush active/dirty Review sidecar before clear_queue wipes sub_editor.all_segments
        prev_rev_dir = getattr(self, "_review_bound_project_dir", None)
        page_rev = getattr(self, "page_subtitle_review", None)
        if (
            prev_rev_dir
            and page_rev is not None
            and (page_rev.has_active_session() or getattr(self, "_review_sidecar_dirty", False))
            and not getattr(self, "_pending_review_restore", None)
            and hasattr(self, "_persist_review_sidecar_if_possible")
        ):
            self._persist_review_sidecar_if_possible(
                user_initiated=True,
                target_project_dir=prev_rev_dir,
                notify_on_error=True,
            )
        self._queue_project_dirs.clear()
        self.queue_mgr.clear_queue()
        self.project_service.close_project()
        if hasattr(self, "_load_or_reset_review_state_for_project"):
            self._load_or_reset_review_state_for_project()
        self.revision_tracker.reset_for_new_document()
        coordinator = getattr(self, "autosave_coordinator", None)
        if coordinator:
            coordinator.clear_session()
        if getattr(self, "recovery_manager", None):
            self.recovery_manager.finalize_clean_shutdown()
        refresh_status = getattr(self, "_update_canonical_save_status", None)
        if callable(refresh_status):
            refresh_status()

    def select_output_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu kết quả")
        if d:
            self.out_input.setText(d)
            self.page_export.out_edit.setText(d)

    def on_queue_updated(self):
        items = self.queue_mgr.get_items()
        self.queue_ui.sync_with_manager(items, self.queue_mgr.active_item_key)
        count = len(items)
        self.page_dashboard.lbl_queue_overview.setText(f"Queue: {count} videos loaded | Output: {self.out_input.text() or 'Default'}")
        
        if count == 0:
            coordinator = getattr(self, "autosave_coordinator", None)
            if coordinator:
                coordinator.clear_session()
            self.video_player.cleanup()
            self.timeline_widget.clear()  
            self.sub_editor.all_segments.clear()
            self.sub_editor.render_page()
            self.video_player.sub_controller.load_srt(None)
            if getattr(self, "quality_inspector_panel", None):
                self.quality_inspector_panel.set_segments([])

    def on_queue_item_clicked(
        self, item_ref, fresh_project=False, project_id=None, project_root=None
    ):
        # Queue items can arrive through Drag & Drop without going through
        # the New Project dialog. SubtitleGenerationService requires a
        # project because its checkpoint and canonical artifact live there.
        queue_data = {}
        if hasattr(self.queue_mgr, "get_item"):
            candidate = self.queue_mgr.get_item(item_ref)
            if isinstance(candidate, dict):
                queue_data = candidate
        if not queue_data:
            items = self.queue_mgr.get_items()
            if isinstance(items, dict):
                queue_data = items.get(item_ref, {})
        vid_path = queue_data.get("video_path", item_ref)
        self.current_vid = vid_path

        bound_project_id = (
            project_id if project_id is not None else queue_data.get("project_id")
        )
        bound_project_root = (
            project_root if project_root is not None else queue_data.get("project_root")
        )

        if fresh_project:
            self._queue_project_dirs.pop(item_ref, None)
            self._queue_project_dirs.pop(vid_path, None)
            bound_project_id = None
            bound_project_root = None

        project_dir = self._queue_project_dirs.get(item_ref)
        if project_dir is None:
            project_dir = self._queue_project_dirs.get(vid_path)

        # If a legacy item was reconstructed while its explicit project is
        # already active, bind it now instead of rediscovering by video name.
        if (
            not fresh_project
            and bound_project_id is None
            and bound_project_root is None
            and project_dir is None
            and getattr(type(self.project_service), "is_current_project_for_video", None)
            is not None
            and self.project_service.is_current_project_for_video(vid_path)
        ):
            bound_project_id = self.project_service.current_project.project_id
            bound_project_root = self.project_service.project_dir

        if bound_project_root is not None:
            project_dir = bound_project_root
            requires_switch = not self._queue_project_identity_matches(
                bound_project_id, bound_project_root
            )
        elif bound_project_id is not None:
            requires_switch = not self._queue_project_identity_matches(
                bound_project_id, None
            )
        elif project_dir:
            requires_switch = not self._queue_project_identity_matches(
                None, project_dir
            )
        else:
            requires_switch = True

        if requires_switch:
            if not self._prepare_recovery_session_switch():
                return
            file_name = os.path.basename(vid_path)
            output_dir = self.out_input.text().strip() or os.path.dirname(vid_path)

            try:
                if fresh_project:
                    self.project_service.create_auto_project(
                        output_dir,
                        file_name,
                        vid_path,
                        uuid.uuid4().hex[:8],
                    )
                    project_dir = self.project_service.project_dir
                elif bound_project_id is not None and not project_dir:
                    raise FileNotFoundError(
                        "Queue item có project_id nhưng thiếu project_root để mở dự án chính xác."
                    )
                elif project_dir and os.path.exists(project_dir):
                    self.project_service.open_project(project_dir)
                else:
                    safe_name = "".join(
                        char if char.isalnum() else "_" for char in file_name
                    )
                    project_dir = os.path.join(
                        output_dir, f"{safe_name}.ai-subtitle"
                    )
                    if not os.path.exists(project_dir):
                        self.project_service.create_project(
                            project_dir, file_name, vid_path
                        )
                    else:
                        self.project_service.open_project(project_dir)
                self._complete_recovery_session_switch(reset_tracker=False)
                self._sync_subtitle_placement_from_project()
                if hasattr(self.queue_mgr, "bind_project"):
                    bound_key = self.queue_mgr.bind_project(
                        item_ref,
                        self.project_service.current_project.project_id,
                        self.project_service.project_dir,
                    )
                    if bound_key is not None:
                        item_ref = bound_key
                self._queue_project_dirs[item_ref] = self.project_service.project_dir
                self._queue_project_dirs[vid_path] = self.project_service.project_dir
                self.generation_panel.check_resumable_state()
                self._refresh_transcription_context_views()
                self.append_log(
                    f"📦 [HỆ THỐNG] Đã tự động tạo/nạp dự án cho video: {file_name}"
                )
                self._emit_debug_event(
                    "project_switch", "project transition completed"
                )
            except (OSError, RuntimeError, ValueError) as exc:
                # Never leave another video's project active after a failed
                # auto-project switch.
                self.project_service.close_project()
                self.append_log(
                    f"❌ [LỖI] Không thể tự động tạo/nạp dự án: {exc}"
                )

        self.queue_mgr.set_active(item_ref)

        _, srt_path = self.queue_mgr.get_active_data()
        self.video_player.load_video(vid_path)

        # 1. [FIX REVIEW 1] LUÔN LOAD SRT VÀO GIAO DIỆN TRƯỚC ĐỂ TRÁNH LỖI TRỐNG DỮ LIỆU
        self._load_context_subtitles(srt_path)

        # 2. KHỞI CHẠY LUỒNG SÓNG ÂM (Background Worker)
        self._start_waveform_load(vid_path, item_ref)
        # ---------------------------------------------------

        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        if hasattr(self, "_load_or_reset_review_state_for_project"):
            self._load_or_reset_review_state_for_project()

    def _start_waveform_load(self, vid_path: str, item_ref: str | None = None):
        """Extract audio waveform peaks in a daemon thread and dispatch to main thread."""
        if hasattr(self, "page_export") and hasattr(self.page_export, "load_preview_video") and os.path.isfile(vid_path):
            self.page_export.load_preview_video(vid_path)
        from core.timeline.waveform_service import WaveformService
        lookup_ref = item_ref or vid_path

        def _load_waveform():
            self.waveform_debug_signal.emit(f"waveform load started: {vid_path}")
            try:
                video_data = {}
                if hasattr(self.queue_mgr, "get_item"):
                    video_data = self.queue_mgr.get_item(lookup_ref) or {}
                if not video_data and hasattr(self.queue_mgr, "get_items"):
                    video_data = self.queue_mgr.get_items().get(lookup_ref, {})
                duration_sec = video_data.get("duration", 0)
                duration_ms = int(duration_sec * 1000)

                peaks = None
                try:
                    peaks = WaveformService.generate_waveform_peaks(vid_path)
                except (OSError, RuntimeError, ValueError) as e:
                    print(f"[ERROR-WAVEFORM] Waveform extraction failed: {e}", file=sys.stderr)

                try:
                    jog_pcm = WaveformService.load_or_extract_jog_pcm(vid_path)
                    if jog_pcm is not None:
                        if not hasattr(self, "_pending_jog_pcm"):
                            self._pending_jog_pcm = {}
                        self._pending_jog_pcm[os.path.normpath(vid_path).casefold()] = jog_pcm
                except Exception:
                    pass

                if duration_ms <= 0 and peaks is not None and len(peaks) > 0:
                    duration_ms = int((len(peaks) / 100.0) * 1000)

                if duration_ms <= 0:
                    duration_ms = 3600000

                self.waveform_ready_signal.emit(vid_path, duration_ms, peaks)
            except (OSError, RuntimeError, ValueError) as e:
                print(f"[ERROR-WAVEFORM] Waveform worker failed: {e}", file=sys.stderr)

        threading.Thread(target=_load_waveform, daemon=True).start()

    def _on_queue_remove_requested(self, item_ref):
        item_key = self.queue_mgr.get_item_key(item_ref)
        if item_key is None:
            return False
        was_active = item_key == getattr(self.queue_mgr, "active_item_key", None)
        if was_active:
            canonical = getattr(self, "canonical_save_coordinator", None)
            if canonical is not None and canonical.enabled:
                if not self._flush_canonical_save_before_transition():
                    return False
            else:
                sub_editor = getattr(self, "sub_editor", None)
                commit_pending_edit = getattr(sub_editor, "commit_pending_edit", None)
                if commit_pending_edit:
                    commit_pending_edit()
                tracker = getattr(self, "revision_tracker", None)
                if tracker is not None and tracker.is_dirty:
                    project = getattr(self.project_service, "current_project", None)
                    project_name = getattr(project, "name", "hiện tại")
                    reply = QMessageBox.question(
                        self,
                        "Lưu thay đổi?",
                        f"Dự án '{project_name}' có thay đổi chưa được lưu. Bạn có muốn lưu lại trước khi xóa khỏi hàng đợi không?",
                        QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                        QMessageBox.Save,
                    )
                    if reply == QMessageBox.Cancel:
                        return False
                    if reply == QMessageBox.Save and not self.action_save_project():
                        return False

        if was_active:
            prev_rev_dir = getattr(self, "_review_bound_project_dir", None)
            page_rev = getattr(self, "page_subtitle_review", None)
            if (
                prev_rev_dir
                and page_rev is not None
                and (page_rev.has_active_session() or getattr(self, "_review_sidecar_dirty", False))
                and not getattr(self, "_pending_review_restore", None)
                and hasattr(self, "_persist_review_sidecar_if_possible")
            ):
                self._persist_review_sidecar_if_possible(
                    user_initiated=True,
                    target_project_dir=prev_rev_dir,
                    notify_on_error=True,
                )

        self._queue_removal_was_active = was_active
        try:
            self.queue_mgr.remove_video(item_key)
        finally:
            self._queue_removal_was_active = False
        return True

    def on_queue_item_removed_handler(self, vid_path):
        self._queue_project_dirs.pop(vid_path, None)
        items = self.queue_mgr.get_items()
        if hasattr(self, 'worker') and self.worker and self.worker.isRunning():
            if getattr(self.worker, 'video_path', None) == vid_path or not items:
                self.is_cancelled_flag = True
                self.worker.cancel()
                self._cleanup_ui_after_task()
        if not items:
            if callable(getattr(self, "cancel_processing", None)):
                self.cancel_processing()
            coordinator = getattr(self, "autosave_coordinator", None)
            if coordinator:
                coordinator.clear_session()
            canonical = getattr(self, "canonical_save_coordinator", None)
            if canonical:
                canonical.cancel_pending()
            self.project_service.close_project()
            if hasattr(self, "_load_or_reset_review_state_for_project"):
                self._load_or_reset_review_state_for_project()
            self.revision_tracker.reset_for_new_document()
            recovery_manager = getattr(self, "recovery_manager", None)
            if recovery_manager:
                recovery_manager.finalize_clean_shutdown()
            self.video_player.cleanup()
            self.timeline_widget.clear()  
            self.sub_editor.all_segments.clear()
            self.sub_editor.render_page()
            self.video_player.sub_controller.load_srt(None)
            if getattr(self, "quality_inspector_panel", None):
                self.quality_inspector_panel.set_segments([])
        elif (
            getattr(self, "_queue_removal_was_active", False)
            and self.queue_mgr.active_vid
        ):
            active_ref = getattr(self.queue_mgr, "active_item_key", None)
            self.on_queue_item_clicked(active_ref or self.queue_mgr.active_vid)
        refresh_status = getattr(self, "_update_canonical_save_status", None)
        if callable(refresh_status):
            refresh_status()

    def _load_draft_from_center(self, draft_path, silent=False):
        if not draft_path or not os.path.exists(draft_path):
            Toast.show_error(self, "Tập tin Draft không tồn tại.")
            return False

        draft_filename = os.path.basename(draft_path)
        base_key = draft_filename.replace(".ai-subtitle-draft", "").replace("_timing", "")
        
        target_vid = None
        for item_key, data in self.queue_mgr.get_items().items():
            vid = data.get("video_path", item_key)
            vid_name = os.path.splitext(os.path.basename(vid))[0]
            if vid_name == base_key or vid_name.startswith(base_key) or base_key.startswith(vid_name):
                target_vid = item_key
                break

        if not target_vid:
            Toast.show_error(self, "Vui lòng nạp video gốc tương ứng vào Queue trước khi mở Draft.")
            return False

        self.queue_mgr.set_active(target_vid)
        self.queue_mgr.set_srt_for_video(target_vid, draft_path)

        self.video_player.load_video(self.queue_mgr.get_active_data()[0])
        self.sub_editor.load_draft_file(draft_path)
        self.video_player.sub_controller.load_srt(draft_path)
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        if hasattr(self, "_load_or_reset_review_state_for_project"):
            self._load_or_reset_review_state_for_project()
        if getattr(self, "timeline_controller", None):
            self.timeline_controller.sync_from_editor_segments(self.sub_editor.all_segments)

        self.switch_page(1, animate=False)

        if not silent:
            Toast.show_info(self, f"Đã nạp bản nháp: {draft_filename}")
        return True

    def _get_hardsub_animation_config(self):
        import copy
        cfg = getattr(getattr(self, "video_player", None), "anim_config", None)
        return copy.copy(cfg) if cfg is not None else None

    def _trigger_export_hardsub(self):
        if hasattr(self, "_refresh_export_qc_warning"):
            self._refresh_export_qc_warning()
        if not self.queue_mgr.active_vid:
            Toast.show_error(self, "Vui lòng chọn video từ Workspace để hardsub.")
            return
            
        _, srt_path = self.queue_mgr.get_active_data()
        all_segs = getattr(self.sub_editor, "all_segments", [])
        
        # Tác vụ 1 (PLAN-EXPORT-DELIVERY-REMEDIATION-001): Tự động sinh SRT từ in-memory all_segments nếu chưa có trên đĩa
        if (not srt_path or not os.path.exists(srt_path) or srt_path.lower().endswith('.ai-subtitle-draft')) and all_segs:
            from core.subtitle_exporter import SubtitleExportService
            effective_out_dir = self.page_export.out_edit.text().strip() or self.out_input.text().strip()
            target_dir = effective_out_dir or (os.path.dirname(self.queue_mgr.active_vid) if self.queue_mgr.active_vid else os.getcwd())
            os.makedirs(target_dir, exist_ok=True)
            base_name = os.path.splitext(os.path.basename(self.queue_mgr.active_vid))[0]
            auto_srt_path = os.path.join(target_dir, f"{base_name}.srt")
            sub_tuples = []
            for s in all_segs:
                start_ms = self.sub_editor.time_str_to_ms(s.get('start', 0)) if hasattr(self.sub_editor, 'time_str_to_ms') else s.get('start_ms', 0)
                end_ms = self.sub_editor.time_str_to_ms(s.get('end', 0)) if hasattr(self.sub_editor, 'time_str_to_ms') else s.get('end_ms', 0)
                sub_tuples.append((start_ms, end_ms, s.get('text', '')))
            SubtitleExportService.export_srt(sub_tuples, auto_srt_path)
            srt_path = auto_srt_path
            self.queue_mgr.set_srt_for_video(self.queue_mgr.active_vid, auto_srt_path)

        if not srt_path or not os.path.exists(srt_path):
            Toast.show_error(self, "Không tìm thấy file phụ đề SRT tương ứng.")
            return
            
        if srt_path.lower().endswith('.ai-subtitle-draft'):
            Toast.show_error(self, "Draft chưa phải SRT. Hãy mở Draft và chọn Lưu SRT (Softsub) trước khi Hardsub.")
            return
            
        if hasattr(self, 'worker') and self.worker and self.worker.isRunning():
            Toast.show_info(self, "Hệ thống đang bận xử lý, vui lòng chờ...")
            return
            
        out_dir = self.page_export.out_edit.text().strip() or self.out_input.text().strip()
        
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.page_dashboard.quick_progress.setValue(0)
        self.page_dashboard.card_status_val.setText("Processing")
        
        style = {}
        if hasattr(self, "inspector_panel") and self.inspector_panel:
            try:
                style = self.inspector_panel.get_current_style() or {}
            except Exception:
                pass
        if not style:
            proj = getattr(getattr(self, "project_service", None), "current_project", None)
            style = getattr(getattr(proj, "state", None), "subtitle_style", {}) or {}

        font_name = style.get("font_name") or (self.page_settings.font_combo.currentText() if hasattr(self, "page_settings") else "Arial")
        font_size = style.get("font_size") or (self.page_settings.size_spin.value() if hasattr(self, "page_settings") else 24)
        font_color = style.get("font_color")
        if not font_color:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            font_c = getattr(overlay, "text_color", None)
            font_color = font_c.name() if font_c else "white"

        outline_w = style.get("outline_width")
        if outline_w is None:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            outline_w = float(getattr(overlay, "outline_width", 2.0))
        else:
            outline_w = float(outline_w)

        self.worker = HardsubWorker(
            video_path=self.queue_mgr.active_vid,
            srt_path=srt_path,
            output_dir=out_dir,
            font_size=font_size,
            font_color=font_color,
            font_name=font_name,
            project_state=getattr(getattr(self.project_service, "current_project", None), "state", None),
            segments=getattr(self.sub_editor, "all_segments", None),
            outline_width=outline_w,
            animation_config=self._get_hardsub_animation_config(),
        )
        self.worker.progress_signal.connect(self.update_progress)
        self.worker.log_signal.connect(self.append_log)
        
        self.worker.finished_signal.connect(self._on_manual_hardsub_success)
        self.worker.error_signal.connect(self._on_manual_hardsub_error)
        self.worker.start()

    def _on_manual_hardsub_success(self, msg, path):
        from core.project.artifact_types import ArtifactType
        self._register_artifact(path, ArtifactType.HARDSUB, {"mode": "manual_hardsub"})
        if getattr(self, 'project_service', None) and self.project_service.current_project:
            self.project_service.current_project.state.export_status = "READY"

        Toast.show_success(self, f"Render Hardsub xong: {path}")
        self.progress_bar.setValue(100)
        self.page_dashboard.quick_progress.setValue(100)
        QTimer.singleShot(400, self._cleanup_ui_after_task)

    def _on_manual_hardsub_error(self, err):
        if getattr(self, "is_cancelled_flag", False) or getattr(self.sender(), "_is_cancelled", False):
            self._cleanup_ui_after_task()
            return
        Toast.show_error(self, f"Lỗi Hardsub: {err}")
        self._cleanup_ui_after_task()

    def _restore_panel_callbacks(self):
        """Return subtitle-generation callbacks to the interactive drawer."""
        if not hasattr(self, "generation_panel"):
            return
        self.subtitle_generation_service.on_progress = (
            self.generation_panel._update_progress
        )
        self.subtitle_generation_service.on_error = self._on_interactive_generation_error
        self.subtitle_generation_service.on_finish = (
            self._on_interactive_generation_finished
        )
        self.subtitle_generation_service.on_batch_complete = (
            self._on_generation_batch_sync
        )
        self.subtitle_generation_service.on_segment_streamed = (
            lambda seg: self._on_live_segment_streamed(seg, is_timing=False)
        )

    def _current_range_segments(self):
        """Return complete editor coverage only for the loaded Queue/project context."""
        project = self.project_service.current_project
        if not project or not self.project_service.is_current_project_for_video(self.queue_mgr.active_vid):
            return None
        item = self.queue_mgr.get_item(self.queue_mgr.active_item_key) or {}
        if not item.get("project_id") and not item.get("project_root"):
            return None
        if not self._queue_project_identity_matches(item.get("project_id"), item.get("project_root")):
            return None
        artifact_id = getattr(project.state, "subtitle_artifact_id", None)
        artifact = self.project_service.artifact_store.get(artifact_id) if artifact_id else None
        _, queue_path = self.queue_mgr.get_active_data()
        loaded_path = self.sub_editor.srt_path
        expected_paths = [queue_path]
        if artifact:
            expected_paths.extend([artifact.path, artifact.path.replace(".sub.json", "_shadow.srt")])
        if loaded_path:
            loaded = os.path.normcase(os.path.abspath(loaded_path))
            if not any(path and os.path.normcase(os.path.abspath(path)) == loaded for path in expected_paths):
                return None
        elif artifact or queue_path:
            return None
        return self.sub_editor.all_segments

    def _start_range_generation(self, start_ms, end_ms):
        self.timeline_widget.set_generation_busy(True)
        self.generation_panel.start_range_generation(
            start_ms, end_ms, self.sub_editor.all_segments
        )
        if not self.subtitle_generation_service.is_running:
            self.timeline_widget.set_generation_busy(False)

    def _on_interactive_generation_error(self, message):
        self.timeline_widget.set_generation_busy(False)
        request = self.subtitle_generation_service.current_request
        if request and request.range_start_ms is not None:
            message = self.generation_panel._range_error_message(message)
        self.generation_panel._on_error(message)

    def _queue_update_progress(self, percent, message):
        """Mirror Queue generation progress in the global bar and drawer."""
        self.update_progress(percent, message)
        if hasattr(self, "generation_panel"):
            self.generation_panel._update_progress(percent, message)

    @staticmethod
    def _parse_queue_duration_ms(value) -> int:
        """Parse Queue metadata duration, which is normally HH:MM:SS."""
        if isinstance(value, (int, float)):
            return max(0, int(float(value) * 1000))
        if not isinstance(value, str):
            return 0
        parts = value.strip().split(":")
        if len(parts) != 3:
            return 0
        try:
            hours, minutes, seconds = (int(part) for part in parts)
            return max(0, (hours * 3600 + minutes * 60 + seconds) * 1000)
        except ValueError:
            return 0

    def _queue_video_duration_ms(self, video_path: str) -> int:
        queue_data = self.queue_mgr.get_items().get(video_path, {})
        metadata = queue_data.get("metadata") or {}
        duration_ms = self._parse_queue_duration_ms(
            metadata.get("duration", queue_data.get("duration", 0))
        )
        if duration_ms > 0:
            return duration_ms

        player = getattr(getattr(self, "video_player", None), "player", None)
        orig_vid = getattr(getattr(self, "video_player", None), "_original_video_path", None)
        if player is not None and orig_vid == video_path:
            p_dur = player.duration()
            if p_dur and p_dur > 0:
                return int(p_dur)

        # Metadata is asynchronous; obtain a reliable fallback before the
        # planner creates time batches.
        try:
            from core.media.TaskQueue import get_video_duration

            duration_sec = get_video_duration(video_path)
            if duration_sec > 0:
                return int(duration_sec * 1000)
        except (
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            subprocess.SubprocessError,
        ) as exc:
            self.append_log(f"[QUEUE] Không đọc được thời lượng video: {exc}")
        return 3600000

    def start_processing(self):
        items = self.queue_mgr.get_items()
        if not items: return
        self.is_cancelled_flag = False
        self._queue_generation_active = False
        self.batch_queue = [(vid, data.get("srt_path")) for vid, data in items.items()]
        self.total_batch_items = len(self.batch_queue)
        self.current_batch_index = 0
        self.output_dir = (
            self.out_input.text().strip()
            or self.page_export.out_edit.text().strip()
            or os.path.dirname(next(iter(items)))
        )

        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.page_dashboard.card_status_val.setText("Processing")
        self.process_next_batch_item()

    def process_next_batch_item(self):
        if (
            getattr(self, "is_cancelled_flag", False)
            or not hasattr(self, "batch_queue")
            or not self.batch_queue
        ):
            if not getattr(self, "is_cancelled_flag", False):
                self.process_finished("Toàn bộ tiến trình Queue đã hoàn tất!")
            return

        self.current_batch_index += 1
        self.current_vid, current_srt = self.batch_queue.pop(0)
        file_name = os.path.basename(self.current_vid)
        self.append_log("\n==================================================")
        self.append_log(
            f"🎬 ĐANG XỬ LÝ [{self.current_batch_index}/{self.total_batch_items}]: "
            f"{file_name}"
        )
        self.append_log("==================================================")
        self.on_queue_item_clicked(self.current_vid)

        if not current_srt:
            if not self.project_service.is_current_project_for_video(
                self.current_vid
            ):
                self.process_error(
                    "Project tự động không khớp với video đang xử lý."
                )
                return

            duration_ms = self._queue_video_duration_ms(self.current_vid)
            self.generation_panel.set_video_duration(duration_ms)
            self.append_log(
                "[ASR] Đang nạp Audio và phân bổ Time-Batching "
                "(chống tràn VRAM)..."
            )

            self.subtitle_generation_service.on_progress = (
                self._queue_update_progress
            )
            self.subtitle_generation_service.on_error = self.process_error
            self.subtitle_generation_service.on_finish = (
                self.on_queue_generation_finished
            )
            self.subtitle_generation_service.on_batch_complete = (
                self._on_generation_batch_sync
            )
            self._queue_generation_active = True

            project = self.project_service.current_project
            settings = self.page_settings

            gen_panel = getattr(self, "generation_panel", None)
            queue_model = (
                gen_panel._get_effective_model_size()
                if gen_panel is not None and hasattr(gen_panel, "_get_effective_model_size")
                else settings.model_combo.currentData()
            )
            queue_lang, _ = self._resolve_scan_language(
                gen_panel._timing_settings() if gen_panel is not None and hasattr(gen_panel, "_timing_settings") else {}
            )
            ref_story_summary = ""
            prompt_text = ""
            hotwords = ""
            queue_cond_prev = (
                bool(gen_panel.chk_condition_on_previous_text.isChecked())
                if gen_panel is not None and hasattr(gen_panel, "chk_condition_on_previous_text")
                else True
            )
            queue_moan_filter = (
                bool(gen_panel.chk_moan_filter.isChecked())
                if gen_panel is not None and hasattr(gen_panel, "chk_moan_filter")
                else False
            )
            request = SubtitleGenerationRequest(
                request_id=str(uuid.uuid4()),
                project_id=project.project_id,
                source_fingerprint=project.source.fingerprint,
                video_path=self.current_vid,
                model_size=queue_model,
                compute_type=settings.compute_combo.currentData(),
                language=queue_lang,
                use_vad=settings.chk_vad.isChecked(),
                min_silence_ms=settings.silence_spin.value(),
                word_timestamps=False,
                batch_mode="time",
                batch_size_value=5,
                overlap_ms=2000,
                prompt_context=prompt_text,
                condition_on_previous_text=queue_cond_prev,
                vad_speech_pad_ms=300,
                min_speech_duration_ms=120,
                speech_filter=True,
                moan_filter=queue_moan_filter,
                reference_context=ref_story_summary,
                hotwords=hotwords,
                patience=1.5,
                hallucination_silence_threshold=2.5,
            )
            try:
                if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
                    self.timeline_widget.set_generation_busy(True)
                self.subtitle_generation_service.start_generation(
                    request, duration_ms
                )
            except (OSError, RuntimeError, ValueError) as exc:
                if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
                    self.timeline_widget.set_generation_busy(False)
                self.process_error(f"Lỗi khởi chạy Subtitle Generation: {exc}")
            return

        if current_srt.endswith(".ai-subtitle-draft"):
            self.append_log(
                "❌ File Draft cần được lưu thành SRT trước khi Hardsub."
            )
            self.process_next_batch_item()
            return

        if not self.page_settings.chk_hardsub_enable.isChecked():
            self.append_log(
                "[HỆ THỐNG] Hardsub tự động đang tắt. "
                "Bỏ qua Hardsub cho video hiện tại."
            )
            self.process_next_batch_item()
            return

        style = {}
        if hasattr(self, "inspector_panel") and self.inspector_panel:
            try:
                style = self.inspector_panel.get_current_style() or {}
            except Exception:
                pass
        if not style:
            proj = getattr(getattr(self, "project_service", None), "current_project", None)
            style = getattr(getattr(proj, "state", None), "subtitle_style", {}) or {}

        font_name = style.get("font_name") or (self.page_settings.font_combo.currentText() if hasattr(self, "page_settings") else "Arial")
        font_size = style.get("font_size") or (self.page_settings.size_spin.value() if hasattr(self, "page_settings") else 24)
        font_color = style.get("font_color")
        if not font_color:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            font_c = getattr(overlay, "text_color", None)
            font_color = font_c.name() if font_c else "white"

        outline_w = style.get("outline_width")
        if outline_w is None:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            outline_w = float(getattr(overlay, "outline_width", 2.0))
        else:
            outline_w = float(outline_w)
        self.worker = HardsubWorker(
            video_path=self.current_vid,
            srt_path=current_srt,
            output_dir=self.output_dir,
            font_size=font_size,
            font_color=font_color,
            font_name=font_name,
            project_state=getattr(getattr(self.project_service, "current_project", None), "state", None),
            segments=getattr(self.sub_editor, "all_segments", None),
            outline_width=outline_w,
            animation_config=self._get_hardsub_animation_config(),
        )
        self.worker.progress_signal.connect(self.update_progress)
        self.worker.log_signal.connect(self.append_log)
        self.worker.finished_signal.connect(self.on_hardsub_finished)
        self.worker.error_signal.connect(self.process_error)
        self.worker.start()

    def on_queue_generation_finished(self):
        """Continue Queue processing using the canonical artifact's shadow SRT."""
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
            self.timeline_widget.set_generation_busy(False)
        self._queue_generation_active = False
        self._restore_panel_callbacks()
        project = self.project_service.current_project
        artifact_id = (
            getattr(project.state, "subtitle_artifact_id", None)
            if project
            else None
        )
        artifact = self.artifact_store.get(artifact_id) if artifact_id else None
        if not artifact or not artifact.path:
            self.process_error("Không tìm thấy Subtitle Artifact sau khi tạo.")
            return

        shadow_srt = artifact.path.replace(".sub.json", "_shadow.srt")
        if not os.path.exists(shadow_srt):
            self.process_error("Không tìm thấy Shadow SRT sau khi tạo phụ đề.")
            return

        self.append_log(f"[AI] Đã hoàn tất tạo phụ đề. File: {shadow_srt}")
        self.queue_mgr.set_srt_for_video(self.current_vid, shadow_srt)

        if not self.page_settings.chk_hardsub_enable.isChecked():
            self.append_log(
                "[HỆ THỐNG] Hardsub tự động đang tắt. "
                "Chuyển sang video tiếp theo..."
            )
            self.process_next_batch_item()
            return

        out_dir = self.page_export.out_edit.text().strip() or self.output_dir
        style = {}
        if hasattr(self, "inspector_panel") and self.inspector_panel:
            try:
                style = self.inspector_panel.get_current_style() or {}
            except Exception:
                pass
        if not style:
            proj = getattr(getattr(self, "project_service", None), "current_project", None)
            style = getattr(getattr(proj, "state", None), "subtitle_style", {}) or {}

        font_name = style.get("font_name") or (self.page_settings.font_combo.currentText() if hasattr(self, "page_settings") else "Arial")
        font_size = style.get("font_size") or (self.page_settings.size_spin.value() if hasattr(self, "page_settings") else 24)
        font_color = style.get("font_color")
        if not font_color:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            font_c = getattr(overlay, "text_color", None)
            font_color = font_c.name() if font_c else "white"

        outline_w = style.get("outline_width")
        if outline_w is None:
            overlay = getattr(getattr(self, "video_player", None), "subtitle_overlay", None)
            outline_w = float(getattr(overlay, "outline_width", 2.0))
        else:
            outline_w = float(outline_w)
        self.worker = HardsubWorker(
            video_path=self.current_vid,
            srt_path=shadow_srt,
            output_dir=out_dir,
            font_size=font_size,
            font_color=font_color,
            font_name=font_name,
            project_state=getattr(getattr(self.project_service, "current_project", None), "state", None),
            segments=getattr(self.sub_editor, "all_segments", None),
            outline_width=outline_w,
            animation_config=self._get_hardsub_animation_config(),
        )
        self.worker.progress_signal.connect(self.update_progress)
        self.worker.log_signal.connect(self.append_log)
        self.worker.finished_signal.connect(self.on_hardsub_finished)
        self.worker.error_signal.connect(self.process_error)
        self.worker.start()

    # ==========================================================
    # [SPRINT 9] REAL-TIME SUBTITLE GENERATION SYNC
    # ==========================================================
    def _release_idle_whisper_vram(self) -> None:
        """Unload idle Faster-Whisper services before launching a new GPU ASR worker."""
        svc = getattr(self, "subtitle_whisper_service", None)
        if svc is not None and callable(getattr(svc, "unload_model", None)):
            svc.unload_model()
        gen_svc = getattr(self, "subtitle_generation_service", None)
        gen_whisper = getattr(gen_svc, "whisper_service", None) if gen_svc is not None else None
        if gen_whisper is not None and callable(getattr(gen_whisper, "unload_model", None)):
            gen_whisper.unload_model()

    def _start_timing_draft(self, batch_minutes: int, settings: dict):
        """Start the legacy VAD-only draft pipeline from the new panel."""
        self._release_idle_whisper_vram()
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
            self.timeline_widget.set_generation_busy(True)
        try:
            panel = getattr(self, "generation_panel", None)
            start_fresh = getattr(panel, "_timing_start_fresh", False) is True
            if panel is not None and isinstance(getattr(panel, "_timing_start_fresh", None), bool):
                panel._timing_start_fresh = False
            range_segments = None if start_fresh else self._current_range_segments()
            history = getattr(self, "subtitle_generation_service", None)
            if history is not None:
                history.create_history_checkpoint(range_segments or [], is_initial=True)
            if range_segments:
                self.timing_service.start_timing(
                    batch_minutes, settings, existing_segments=range_segments
                )
            else:
                self.timing_service.start_timing(batch_minutes, settings)
        except (OSError, RuntimeError, ValueError) as exc:
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
                self.timeline_widget.set_generation_busy(False)
            self._on_timing_error(str(exc))

    def _resume_timing_draft(self, batch_minutes: int, settings: dict):
        """Continue the Timing checkpoint without entering the ASR pipeline."""
        self._release_idle_whisper_vram()
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
            self.timeline_widget.set_generation_busy(True)
        try:
            checkpoint = self.project_service.load_timing_checkpoint()
            checkpoint_settings_present = checkpoint and all(
                getattr(checkpoint, field, None) is not None
                for field in (
                    "model_size", "compute_type", "use_vad", "min_silence_ms",
                    "fix_overlap", "overlap_gap_ms", "overlap_ms", "max_window_ms",
                )
            )
            if checkpoint and (checkpoint.timing_artifact_id or not checkpoint_settings_present):
                self.timing_service.continue_timing(
                    batch_minutes, settings,
                    existing_segments=self._current_range_segments(),
                )
            else:
                # No Timing Artifact exists when cancellation happens before
                # the first batch commits, so there is nothing to continue.
                self.timing_service.start_timing(batch_minutes, settings)
        except (OSError, RuntimeError, ValueError) as exc:
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
                self.timeline_widget.set_generation_busy(False)
            self._on_timing_error(str(exc))

    def _on_timing_progress(self, percent: int, message: str):
        percent = max(0, min(100, int(percent)))
        self.generation_panel._update_progress(percent, message)
        self.progress_bar.setValue(percent)
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        bar_text = SubtitleGenerationPanel._extract_progress_bar_format(percent, message)
        self.progress_bar.setFormat(bar_text)
        self.page_dashboard.quick_progress.setValue(percent)
        if message:
            self.lbl_speed_eta.setText(message)

    def _on_timing_log(self, message: str):
        clean = str(message or "").lstrip()
        self.append_log(clean if clean.startswith("[") else f"[TIMING] {message}")

    def _on_timing_error(self, message: str):
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
            self.timeline_widget.set_generation_busy(False)
        self.append_log(f"❌ [TIMING] {message}")
        self.generation_panel._on_error(message)
        self.page_dashboard.card_status_val.setText("FAILED")

    def _reset_generation_progress_bars(self):
        """Trả toàn bộ các thanh tiến trình về 0 khi hoàn tất hoặc trở về trạng thái rảnh."""
        if hasattr(self, "progress_bar") and self.progress_bar:
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("0%")
        if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "quick_progress"):
            self.page_dashboard.quick_progress.setValue(0)
        if hasattr(self, "generation_panel") and hasattr(self.generation_panel, "progress_bar"):
            self.generation_panel.progress_bar.setValue(0)
            self.generation_panel.progress_bar.setFormat("0%")

    def _on_timing_state_changed(self, status: str, message: str):
        self.generation_panel.lbl_status.setText(message)
        self.page_dashboard.card_status_val.setText(status)

        if status in {"READY", "IDLE", "COMPLETED", "FAILED"}:
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
                self.timeline_widget.set_generation_busy(False)
            self.generation_panel._reset_ui_state()
            from PySide6.QtCore import QTimer
            if status == "COMPLETED":
                self.generation_panel.progress_bar.setValue(100)
                if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "quick_progress"):
                    self.page_dashboard.quick_progress.setValue(100)
                if hasattr(self, "progress_bar") and self.progress_bar:
                    self.progress_bar.setValue(100)
                QTimer.singleShot(800, self._reset_generation_progress_bars)
                if hasattr(self.generation_panel, "_schedule_status_auto_clear"):
                    self.generation_panel._schedule_status_auto_clear(4000)
            elif status in {"READY", "IDLE"}:
                QTimer.singleShot(800, self._reset_generation_progress_bars)
                if hasattr(self.generation_panel, "_schedule_status_auto_clear"):
                    self.generation_panel._schedule_status_auto_clear(4000)
            else:
                if hasattr(self.generation_panel, "_cancel_status_auto_clear"):
                    self.generation_panel._cancel_status_auto_clear()
                self._reset_generation_progress_bars()
        else:
            self.generation_panel._set_ui_state_running()
            if status == "RUNNING":
                self._on_timing_progress(0, message)

    def _on_live_segment_streamed(self, seg_dict: dict, *, is_timing: bool = False):
        """Show each newly generated timing/subtitle segment in Editor & Timeline immediately."""
        if not isinstance(seg_dict, dict):
            return
        project = self.project_service.current_project
        active_video = getattr(self.queue_mgr, "active_vid", None)
        if project and active_video and not self.project_service.is_current_project_for_video(active_video):
            return
        start_ms = int(seg_dict.get("start_ms", 0) or 0)
        end_ms = int(seg_dict.get("end_ms", 0) or 0)
        if end_ms <= start_ms:
            return
        text = str(seg_dict.get("text", "") or "").strip()
        if hasattr(self.sub_editor, "upsert_streamed_segment"):
            self.sub_editor.upsert_streamed_segment(
                start_ms, end_ms, text, is_timing=is_timing
            )
        duration_ms = getattr(getattr(self, "generation_panel", None), "video_duration_ms", 0) or 0
        if duration_ms <= 0 and hasattr(self, "video_player") and hasattr(self.video_player, "player"):
            duration_ms = self.video_player.player.duration()
        if duration_ms <= 0:
            duration_ms = 3600000
        if hasattr(self, "timeline_data_provider") and hasattr(self, "timeline_widget"):
            self.timeline_data_provider.load_runtime_data(
                self.sub_editor.all_segments, duration_ms
            )
            self.timeline_widget.load_project_data(
                duration_ms, self.timeline_data_provider.get_all_segments()
            )
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)

    def _on_timing_batch_completed(self, _added_count: int, _batch_size: int):
        """Load the committed timing SRT immediately after a successful batch."""
        project = self.project_service.current_project
        if not project:
            return
        artifact_id = getattr(project.state.timing, "timing_artifact_id", None)
        artifact = self.artifact_store.get(artifact_id) if artifact_id else None
        if not artifact or not artifact.path or not os.path.exists(artifact.path):
            return

        source_path = getattr(getattr(project, "source", None), "path", "")
        if source_path:
            self.queue_mgr.set_srt_for_video(source_path, artifact.path)

        active_video = self.queue_mgr.active_vid
        if not active_video or not self.project_service.is_current_project_for_video(
            active_video
        ):
            self.append_log(
                "[TIMING] Đã lưu Draft cho video nền; UI hiện đang chọn video khác."
            )
            self.generation_panel.refresh_batch_mode_availability()
            return

        try:
            prev_count = len(self.sub_editor.all_segments)
            self.sub_editor.load_srt_file(artifact.path)
            new_count = len(self.sub_editor.all_segments)
            if new_count > prev_count:
                self._record_latest_generated_indices(list(range(prev_count, new_count)))
            if getattr(self, "quality_inspector_panel", None):
                self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
            self.video_player.sub_controller.load_srt(artifact.path)
            duration_ms = self.generation_panel.video_duration_ms
            if duration_ms <= 0 and hasattr(self.video_player, "player"):
                duration_ms = self.video_player.player.duration()
            if duration_ms <= 0:
                duration_ms = 3600000
            self.timeline_data_provider.load_runtime_data(
                self.sub_editor.all_segments, duration_ms
            )
            self.timeline_widget.load_project_data(
                duration_ms, self.timeline_data_provider.get_all_segments()
            )
            self.generation_panel.refresh_batch_mode_availability()
            self._sync_translation_batch_ui()
        except (OSError, RuntimeError, ValueError) as exc:
            self.append_log(f"[TIMING] Không đồng bộ được Draft lên UI: {exc}")

    def _on_generation_batch_sync(self, batch=None, segments=None, *, artifact=None):
        """Persist the generated Shadow SRT without disturbing the active editor."""
        for segment in segments or []:
            start_str = self.timing_service._ms_to_time_str(segment.start_ms)
            end_str = self.timing_service._ms_to_time_str(segment.end_ms)
            self.append_log(f"[{start_str} --> {end_str}] {segment.text}")

        project = self.project_service.current_project
        if not project:
            return None

        if artifact is None:
            artifact = self.project_service.artifact_store.get(project.state.subtitle_artifact_id)
        if not artifact or not os.path.exists(artifact.path):
            return None

        try:
            import json

            with open(artifact.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            subtitles = [
                (segment["start_ms"], segment["end_ms"], segment["text"])
                for segment in data.get("segments", [])
            ]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.append_log(f"[SYNC] Không đọc được Subtitle Artifact: {exc}")
            return None

        shadow_srt_path = artifact.path.replace(".sub.json", "_shadow.srt")
        temp_srt_path = f"{shadow_srt_path}.tmp"
        try:
            from core.subtitle_exporter import SubtitleExportService

            SubtitleExportService.export_srt(subtitles, temp_srt_path)
            os.replace(temp_srt_path, shadow_srt_path)
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            if os.path.exists(temp_srt_path):
                os.remove(temp_srt_path)
            self.append_log(f"[SYNC] Không tạo được Shadow SRT: {exc}")
            return None

        if batch is not None and shadow_srt_path:
            try:
                self._load_generated_subtitles_into_ui(shadow_srt_path)
            except Exception as exc:
                self.append_log(f"[SYNC] Không đồng bộ realtime lên Editor: {exc}")

        return shadow_srt_path

    def _on_interactive_generation_finished(self):
        """Publish the completed ASR result once, preserving editor pagination."""
        self.timeline_widget.set_generation_busy(False)
        current_request = self.subtitle_generation_service.current_request
        current_checkpoint = self.subtitle_generation_service.current_checkpoint
        if (
            current_request
            and current_request.range_start_ms is not None
            and current_checkpoint
            and current_checkpoint.status == "CANCELLED"
        ):
            self.generation_panel._on_finish()
            return
        shadow_srt_path = self._on_generation_batch_sync()
        if shadow_srt_path:
            self._load_generated_subtitles_into_ui(shadow_srt_path)
        self.generation_panel._on_finish()
        # Trả thanh tiến trình Pipeline Overview và Bottom Bar về 0 sau khi gen xong
        from PySide6.QtCore import QTimer
        QTimer.singleShot(800, self._reset_generation_progress_bars)

    def _load_context_subtitles(self, subtitle_path):
        """Hydrate known canonical artifacts; parse only genuine SRT inputs."""
        from core.project.artifact_types import ArtifactType

        project = self.project_service.current_project
        artifact = None
        if project and subtitle_path:
            for artifact_id in (project.state.subtitle_artifact_id, project.state.active_artifact_id):
                candidate = self.project_service.artifact_store.get(artifact_id)
                if candidate and candidate.artifact_type == ArtifactType.SUBTITLE:
                    shadow = candidate.path.replace(".sub.json", "_shadow.srt")
                    if any(os.path.normcase(os.path.abspath(subtitle_path)) == os.path.normcase(os.path.abspath(path))
                           for path in (candidate.path, shadow)):
                        artifact = candidate
                        break
        if artifact is not None:
            if artifact.source_project_id != project.project_id:
                raise ValueError("Subtitle artifact does not belong to the current project.")
            active_video = getattr(self.queue_mgr, "active_vid", None)
            if active_video:
                item = self.queue_mgr.get_item(self.queue_mgr.active_item_key) or {}
                if (not self.project_service.is_current_project_for_video(active_video)
                        or not self._queue_project_identity_matches(item.get("project_id"), item.get("project_root"))):
                    raise ValueError("Subtitle artifact does not belong to the active media context.")
            data = self.subtitle_generation_service.artifact_service.load_data(artifact.path)
            shadow = artifact.path.replace(".sub.json", "_shadow.srt")
            if os.path.normcase(os.path.abspath(subtitle_path)) == os.path.normcase(os.path.abspath(artifact.path)):
                shadow = self._on_generation_batch_sync(artifact=artifact)
            if shadow is None:
                raise RuntimeError("Cannot render the canonical subtitle artifact as Shadow SRT.")
            
            # [HYDRATION]
            if shadow and os.path.exists(shadow):
                try:
                    from core.runtime.translation_detector import VIETNAMESE_DIACRITICS_REGEX
                    from core.subtitle.subtitle_parser import parse_srt_content
                    from core.subtitle.hydration import hydrate_original_text
                    with open(shadow, "r", encoding="utf-8") as hf:
                        shadow_segs = parse_srt_content(hf.read())
                    # Tránh tự ghi đè original_text bằng bản dịch khi _shadow.srt đã là tiếng Việt
                    if not any(VIETNAMESE_DIACRITICS_REGEX.search(str(s.get("text", ""))) for s in shadow_segs):
                        hydrate_original_text(data["segments"], shadow_segs)
                except Exception as e:
                    print(f"Hydration failed: {e}")
            
            self.sub_editor.load_canonical_segments(data["segments"], shadow)

            self.video_player.sub_controller.load_srt(shadow)
        elif (
            subtitle_path
            and os.path.exists(subtitle_path)
            and not str(subtitle_path).lower().endswith((
                ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".ts",
                ".m2ts", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a",
            ))
        ):
            if subtitle_path.endswith(".ai-subtitle-draft"):
                self.sub_editor.load_draft_file(subtitle_path)
                
                # [HYDRATION FOR DRAFT]
                try:
                    if project and project.state.subtitle_artifact_id:
                        candidate = self.project_service.artifact_store.get(project.state.subtitle_artifact_id)
                        if candidate:
                            shadow = candidate.path.replace(".sub.json", "_shadow.srt")
                            if os.path.exists(shadow):
                                from core.runtime.translation_detector import VIETNAMESE_DIACRITICS_REGEX
                                from core.subtitle.subtitle_parser import parse_srt_content
                                from core.subtitle.hydration import hydrate_original_text
                                with open(shadow, "r", encoding="utf-8") as hf:
                                    shadow_segs = parse_srt_content(hf.read())
                                if not any(VIETNAMESE_DIACRITICS_REGEX.search(str(s.get("text", ""))) for s in shadow_segs):
                                    hydrate_original_text(self.sub_editor.all_segments, shadow_segs)
                except Exception:
                    pass
            else:
                self.sub_editor.load_srt_file(subtitle_path)
            self.video_player.sub_controller.load_srt(subtitle_path)
        else:
            self.sub_editor.all_segments.clear()
            self.sub_editor.render_page()
            self.video_player.sub_controller.load_srt(None)
        self._update_timeline_batch_scan_button()
        self._sync_translation_batch_ui()
        if hasattr(self, "generation_panel") and hasattr(self.generation_panel, "refresh_batch_mode_availability"):
            self.generation_panel.refresh_batch_mode_availability()

    def _load_generated_subtitles_into_ui(self, shadow_srt_path):
        """Reload editor, player and timeline only after a full ASR run completes."""
        prev_spans = {
            (str(s.get("start", "")), str(s.get("end", "")))
            for s in (getattr(self.sub_editor, "all_segments", None) or [])
        }
        self._load_context_subtitles(shadow_srt_path)
        new_indices = [
            i
            for i, s in enumerate(getattr(self.sub_editor, "all_segments", None) or [])
            if (str(s.get("start", "")), str(s.get("end", ""))) not in prev_spans
        ]
        if new_indices:
            self._record_latest_generated_indices(new_indices)
            self._sync_translation_batch_ui()
        self._apply_auto_audio_style_if_enabled()
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        if hasattr(self, "_reconcile_review_qc_state"):
            self._reconcile_review_qc_state(save_sidecar=True)

        duration_ms = self.generation_panel.video_duration_ms
        if duration_ms <= 0 and hasattr(self.video_player, "player"):
            duration_ms = self.video_player.player.duration()
        if duration_ms <= 0:
            duration_ms = 3600000

        self.timeline_data_provider.load_runtime_data(
            self.sub_editor.all_segments, duration_ms
        )
        self.timeline_widget.load_project_data(
            duration_ms, self.timeline_data_provider.get_all_segments()
        )

        last_index = self.sub_editor.table.rowCount() - 1
        if last_index >= 0:
            item = self.sub_editor.table.item(last_index, 0)
            if item:
                self.sub_editor.table.scrollToItem(item)

    def get_current_video_path(self) -> Optional[str]:
        """Lấy đường dẫn video nguồn hiện tại theo cơ chế fallback 4 tầng."""
        # Tầng 1: self.current_vid
        vid = getattr(self, "current_vid", None)
        if vid and isinstance(vid, str) and vid.strip():
            return vid

        # Tầng 2: self.project_service.current_project.video_path
        proj = getattr(getattr(self, "project_service", None), "current_project", None)
        proj_vid = getattr(proj, "video_path", None)
        if proj_vid and isinstance(proj_vid, str) and proj_vid.strip():
            return proj_vid

        # Tầng 3: self.queue_mgr.get_active_data()[0]
        try:
            if hasattr(self, "queue_mgr") and hasattr(self.queue_mgr, "get_active_data"):
                active_vid, _ = self.queue_mgr.get_active_data()
                if active_vid and isinstance(active_vid, str) and active_vid.strip():
                    return active_vid
        except Exception:
            pass

        # Tầng 4: self.video_player.player.source().toLocalFile()
        try:
            player = getattr(getattr(self, "video_player", None), "player", None)
            if player and hasattr(player, "source"):
                src = player.source()
                if hasattr(src, "toLocalFile"):
                    local_f = src.toLocalFile()
                    if local_f and isinstance(local_f, str) and local_f.strip():
                        return local_f
        except Exception:
            pass

        return None

    def _apply_auto_audio_style_if_enabled(self) -> bool:
        chk = getattr(getattr(self, "page_settings", None), "chk_auto_audio_style", None)
        if not chk or not chk.isChecked():
            return False
        video_path = self.get_current_video_path()
        if not video_path and hasattr(self, "generation_panel"):
            req = getattr(self.generation_panel.generation_service, "current_request", None)
            video_path = getattr(req, "video_path", None)
        if not video_path or not os.path.exists(video_path):
            return False
        if not getattr(self, "sub_editor", None) or not self.sub_editor.all_segments:
            return False
        try:
            from core.subtitle.audio_energy_analyzer import AudioEnergyAnalyzer

            peaks = AudioEnergyAnalyzer.get_peaks_data(video_path)
            AudioEnergyAnalyzer.analyze_segments(peaks, self.sub_editor.all_segments)
            self.sub_editor.render_page()
            self.sub_editor.save_draft(silent=True)
            if hasattr(self, "video_player") and self.video_player and hasattr(self.video_player, "refresh_current_subtitle"):
                self.video_player.refresh_current_subtitle()
            Toast.show_success(self, "⚡ Đã tự động tối ưu Style phụ đề theo năng lượng âm thanh.")
            return True
        except Exception as e:
            print(f"[AutoAudioStyle] Lỗi phân tích âm thanh: {e}")
            return False

    def on_hardsub_finished(self, msg, out_video_path):
        from core.project.artifact_types import ArtifactType
        self._register_artifact(out_video_path, ArtifactType.HARDSUB, {"mode": "auto_queue_hardsub"})
        if getattr(self, 'project_service', None) and self.project_service.current_project:
            self.project_service.current_project.state.export_status = "READY"

        self.append_log(f"[FFmpeg] Xuất file thành công: {out_video_path}")
        self.process_next_batch_item()

    def cancel_processing(self):
        self.is_cancelled_flag = True
        self.batch_queue = []
        if getattr(self, "_queue_generation_active", False):
            self._queue_generation_active = False
            # Prevent cancel_generation() from dispatching the Queue finish
            # callback while the user is explicitly aborting the Queue.
            self.subtitle_generation_service.on_finish = None
            self.subtitle_generation_service.cancel_generation()
            self._restore_panel_callbacks()

        if hasattr(self, "scan_worker") and self.scan_worker and self.scan_worker.isRunning():
            self.scan_worker.cancel()
        if hasattr(self, "_batch_scan_worker") and self._batch_scan_worker and self._batch_scan_worker.isRunning():
            self._batch_scan_worker.cancel()

        if hasattr(self, 'worker') and self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.append_log("[HỆ THỐNG] Đang dừng an toàn...")
            self.cancel_btn.setEnabled(False)
        self._cleanup_ui_after_task()

    def update_progress(self, val, msg):
        global_val = val
        if hasattr(self, 'total_batch_items') and self.total_batch_items > 0:
            base_p = ((self.current_batch_index - 1) / self.total_batch_items) * 100
            global_val = int(base_p + (val / self.total_batch_items))
        self.progress_bar.setValue(int(global_val))
        self.page_dashboard.quick_progress.setValue(int(global_val))
        if msg:
            self.lbl_speed_eta.setText(msg)

    def append_log(self, msg):
        text_str = str(msg or "").strip()
        if any(noise in text_str for noise in ("llama_kv_cache", "ggml_", "llama_model_loader", "[MODEL_COMMIT]", "[MODEL_AFTER]", "[TRANSLATION_CALLBACK]")):
            return
        self.page_dashboard.append_activity_log(msg)
        speed_match = re.search(r"speed=\s*([0-9\.]+x)", msg)
        if speed_match:
            self.lbl_speed_eta.setText(f"Speed: {speed_match.group(1)}")

    def process_finished(self, msg):
        self._queue_generation_active = False
        self._restore_panel_callbacks()
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        self.page_dashboard.card_status_val.setText("Idle")
        self.progress_bar.setValue(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("0%")

        self.page_dashboard.quick_progress.setValue(100)
        self.page_dashboard.quick_progress.setValue(0) 
        
        self.lbl_speed_eta.setText("Speed: 0.0x | ETA: --")
        Toast.show_success(self, msg)

        self._cleanup_ui_after_task()

    def process_error(self, err):
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "set_generation_busy"):
            self.timeline_widget.set_generation_busy(False)
        queue_generation_active = getattr(self, "_queue_generation_active", False)
        self._queue_generation_active = False
        self._restore_panel_callbacks()

        if queue_generation_active:
            # The service already reported the failure. Cancel only to make
            # sure its worker exits, without invoking the Queue finish hook.
            self.subtitle_generation_service.on_finish = None
            self.subtitle_generation_service.cancel_generation()
            self._restore_panel_callbacks()

        if getattr(self, "is_cancelled_flag", False) or getattr(self.sender(), "_is_cancelled", False):
            self._cleanup_ui_after_task()
            return

        self.append_log(f"❌ [LỖI] {err}")

        if hasattr(self, "batch_queue") and self.batch_queue:
            self.append_log("[HỆ THỐNG] Bỏ qua video lỗi, tiếp tục video tiếp theo trong Queue...")
            self.process_next_batch_item()
            return

        self._cleanup_ui_after_task()

    def _cleanup_ui_after_task(self):
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        
        if hasattr(self, 'progress_anim'):
            self.progress_anim.stop()
            
        self.progress_bar.setValue(0)
        self.page_dashboard.quick_progress.setValue(0)
        self.lbl_speed_eta.setText("Speed: 0.0x | ETA: --")
        self.page_dashboard.card_status_val.setText("Idle")

    def open_output_folder(self):
        out_d = self.out_input.text().strip() or os.path.dirname(next(iter(self.queue_mgr.get_items()), ""))
        if out_d and os.path.exists(out_d):
            os.startfile(out_d)

    def _refresh_transcription_context_views(self, *, sync_editor: bool = True) -> None:
        return None

    def _restore_recovery_entry(
        self,
        session_id: str,
        *,
        linked: bool,
        active_session_id: str | None = None,
    ) -> bool:
        """Restore one recovery candidate through the project lifecycle."""
        if active_session_id is not None and session_id == active_session_id:
            return False

        recovery_manager = getattr(self, "recovery_manager", None)
        resolve_candidate = getattr(
            recovery_manager, "resolve_recovery_candidate", None
        )
        if not callable(resolve_candidate):
            return False
        candidate = resolve_candidate(
            session_id, active_session_id=active_session_id
        )
        if candidate is None:
            return False

        manifest = candidate.manifest
        source_info = None
        if manifest.video_path and os.path.exists(manifest.video_path):
            try:
                source_info = generate_source_info(manifest.video_path)
            except (OSError, ValueError):
                source_info = None
        validation = recovery_manager.validate_candidate(candidate, source_info)
        if not validation.is_valid or (linked and not validation.source_matches):
            return False

        if not self._prepare_recovery_session_switch():
            return False

        target_open = False
        try:
            if linked:
                current = getattr(self.project_service, "current_project", None)
                current_id = getattr(current, "project_id", None)
                if current is None or (
                    manifest.project_id is not None
                    and current_id != manifest.project_id
                ):
                    self.project_service.open_project(manifest.project_file_path)
                    target_open = True
                current = getattr(self.project_service, "current_project", None)
                current_root = getattr(self.project_service, "project_dir", None)
                if current is None:
                    raise ValueError("target project did not become active")
                if (
                    manifest.project_id is not None
                    and getattr(current, "project_id", None) != manifest.project_id
                ):
                    raise ValueError("target project identity mismatch")
                if current_root and os.path.abspath(current_root) != os.path.abspath(
                    manifest.project_file_path
                ):
                    raise ValueError("target project root mismatch")
                target_open = True
            elif getattr(self.project_service, "current_project", None) is not None:
                self.project_service.close_project()
                if getattr(self.project_service, "current_project", None) is not None:
                    raise ValueError("current project did not close")

            recovery_manager.release_active_session_for_switch()
            self.apply_recovery_working_state(candidate.snapshot, linked=linked)
            self.revision_tracker.restore_from_snapshot(
                candidate.snapshot.edit_revision,
                manifest.last_saved_revision,
                manifest.last_clean_revision,
            )
            project = getattr(self.project_service, "current_project", None)
            if project is not None and hasattr(project, "state"):
                project.state.dirty = True

            new_session = recovery_manager.handoff_recovered_state(
                candidate,
                candidate.snapshot,
                RecoveryContext(
                    manifest.project_id,
                    manifest.project_file_path,
                    manifest.video_path,
                    manifest.source_fingerprint,
                    manifest.source_modified_at,
                    manifest.app_version,
                ),
            )
            autosave = getattr(self, "autosave_coordinator", None)
            if autosave is not None:
                autosave.bind_session(new_session.session_id)
            canonical = getattr(self, "canonical_save_coordinator", None)
            if canonical is not None:
                canonical.cancel_pending()
            return True
        except (OSError, RuntimeError, TypeError, ValueError):
            current = getattr(self.project_service, "current_project", None)
            if target_open and current is not None:
                try:
                    self.project_service.close_project()
                except (OSError, RuntimeError):
                    pass
            self._rollback_recovery_session_switch()
            return False

    def capture_recovery_working_state(self) -> RecoveryWorkingState:
        workspace = self.workspace_service.capture_workspace() or {}
        project = self.project_service.current_project
        source = getattr(project, "source", None)
        session = getattr(self.recovery_manager, "_active_session", None)
        return RecoveryWorkingState(
            schema_version=2.0,
            session_id=session.session_id if session else "",
            project_id=getattr(project, "project_id", None),
            project_file_path=self.project_service.project_dir or "",
            video_path=getattr(source, "path", "") if source else "",
            source_fingerprint=getattr(source, "fingerprint", "") if source else "",
            edit_revision=self.revision_tracker.edit_revision,
            segments=copy.deepcopy(getattr(self.sub_editor, "all_segments", [])),
            workspace_state=copy.deepcopy(workspace),
            transcription_context={},
        )

    def _autosave_session_identity(self):
        session = getattr(self.recovery_manager, "_active_session", None)
        if session is None:
            return None
        return {
            "session_id": session.session_id,
            "generation": self._autosave_generation,
        }

    def _log_autosave_event(self, event):
        if isinstance(event, dict):
            message = event.get("event", "autosave")
            error = event.get("error")
            if error:
                message = f"{message}: {error}"
            details = {
                key: value for key, value in event.items() if key != "event"
            }
            recovery_manager = getattr(self, "recovery_manager", None)
            trace_event = getattr(recovery_manager, "log_runtime_event", None)
            if callable(trace_event):
                trace_event(message, **details)
            if hasattr(self, "page_dashboard"):
                self.append_log(f"[RECOVERY-SNAPSHOT] {message}")
            return
        self.append_log(str(event))

    def apply_recovery_working_state(self, state: RecoveryWorkingState, *, linked: bool) -> None:
        if linked:
            if not state.project_file_path:
                raise ValueError("Linked recovery không có project_file_path.")
            if getattr(self.project_service, "current_project", None) is None:
                self.project_service.open_project(state.project_file_path)
            if state.workspace_state:
                self.workspace_service.apply_workspace(state.workspace_state)

        # Workspace restoration loads the canonical artifact first. The
        # recovered in-memory segments must be applied after it so unsaved
        # edits win without writing back to the project or artifact files.
        self.sub_editor.all_segments = copy.deepcopy(state.segments)
        if getattr(self, "quality_inspector_panel", None):
            self.quality_inspector_panel.set_segments(self.sub_editor.all_segments)
        if hasattr(self, "_load_or_reset_review_state_for_project"):
            self._load_or_reset_review_state_for_project()

        duration_ms = 0
        if linked and hasattr(self, "video_player"):
            duration_getter = getattr(self.video_player, "get_video_duration_ms", None)
            if callable(duration_getter):
                duration_ms = max(0, int(duration_getter() or 0))
            if duration_ms <= 0 and state.video_path:
                duration_getter = getattr(self, "_queue_video_duration_ms", None)
                if callable(duration_getter):
                    duration_ms = max(0, int(duration_getter(state.video_path) or 0))

        if hasattr(self.sub_editor, "render_page"):
            self.sub_editor.render_page()
        if hasattr(self, "timeline_data_provider"):
            self.timeline_data_provider.load_runtime_data(
                self.sub_editor.all_segments,
                duration_ms,
            )
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "load_project_data"):
            self.timeline_widget.load_project_data(
                duration_ms,
                self.timeline_data_provider.get_all_segments(),
                None,
            )
        self.global_undo_manager.clear()
        manifest = getattr(getattr(self.recovery_manager, "_active_session", None), "manifest", None)
        self.revision_tracker.restore_from_snapshot(
            state.edit_revision,
            getattr(manifest, "last_saved_revision", 0),
            getattr(manifest, "last_clean_revision", 0),
        )
        self._update_window_title_dirty_marker(True)
        self._refresh_transcription_context_views()

    def _on_autosave_timeout(self):
        self.autosave_coordinator.trigger_now()

    def _update_window_title_dirty_marker(self, is_dirty: bool):
        title = self.windowTitle().replace(" *", "")
        self.setWindowTitle(title + (" *" if is_dirty else ""))
        status_state = bool(is_dirty)
        if status_state != self._last_debug_project_status_state:
            self._last_debug_project_status_state = status_state
            self._emit_debug_event(
                "project_status", f"dirty state changed to {status_state}"
            )

    def confirm_close_preflight(self) -> bool:
        """Run unsaved-changes Save/Discard/Cancel check BEFORE irreversible media teardown."""
        if hasattr(self, "_flush_review_session_before_transition"):
            self._flush_review_session_before_transition(reason="close")
        self._flush_canonical_save_before_close()
        if (
            self.project_service
            and getattr(self.project_service, "current_project", None)
            and getattr(self, "revision_tracker", None)
            and self.revision_tracker.is_dirty
        ):
            from PySide6.QtWidgets import QMessageBox
            reply = QMessageBox.question(
                self,
                "Lưu thay đổi?",
                f"Dự án '{self.project_service.current_project.name}' có thay đổi chưa được lưu.\nBạn có muốn lưu lại trước khi thoát không?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if reply == QMessageBox.Save:
                if self.action_save_project():
                    self.recovery_manager.finalize_clean_shutdown()
                else:
                    self._reload_requested = False
                    self._reload_target_path = ""
                    return False
            elif reply == QMessageBox.Discard:
                session = getattr(self.recovery_manager, "_active_session", None)
                if session:
                    self.recovery_manager.discard_session(session.session_id)
            elif reply == QMessageBox.Cancel:
                self._reload_requested = False
                self._reload_target_path = ""
                return False
        elif getattr(self, "recovery_manager", None):
            self.recovery_manager.finalize_clean_shutdown()

        self._preflight_close_confirmed = True
        return True

    def closeEvent(self, event):
        if not getattr(self, "_preflight_close_confirmed", False):
            if not self.confirm_close_preflight():
                event.ignore()
                return
        self._preflight_close_confirmed = False
        rev_exp_w = getattr(self, "_review_export_worker", None)
        if rev_exp_w is not None and rev_exp_w.isRunning():
            try:
                rev_exp_w.cancel()
                rev_exp_w.wait(2000)
            except Exception:
                pass
        if hasattr(self, "review_playlist_controller") and self.review_playlist_controller:
            try:
                self.review_playlist_controller.cancel(pause=True)
            except Exception:
                pass
        if hasattr(self, "playback_coordinator") and self.playback_coordinator:
            try:
                self.playback_coordinator.shutdown()
            except Exception:
                pass
        if hasattr(self, "pip_window") and self.pip_window:
            try:
                self.pip_window.close()
            except Exception:
                pass

        if getattr(self, "autosave_coordinator", None):
            self.autosave_coordinator.dispose()

        if getattr(self, "_canonical_status_timer", None):
            self._canonical_status_timer.stop()

        if getattr(self, "stats_timer", None):
            try:
                self.stats_timer.stop()
            except Exception:
                pass

        if getattr(self, "canonical_save_coordinator", None):
            self.canonical_save_coordinator.dispose()

        if hasattr(self, "_cancel_pending_batch_drop_cleanups"):
            self._cancel_pending_batch_drop_cleanups(user_cancelled=False)

        chosen_out_dir = self.page_export.out_edit.text().strip() or self.out_input.text().strip()
        settings = load_settings()
        updates = {
            "output_dir": chosen_out_dir,
            "model_size": self.page_settings.model_combo.currentData(),
            "compute_type": self.page_settings.compute_combo.currentData(),
            "use_vad": self.page_settings.chk_vad.isChecked(),
            "min_silence_ms": self.page_settings.silence_spin.value(),
            "do_hardsub": self.page_settings.chk_hardsub_enable.isChecked(),
            "font_name": self.page_settings.font_combo.currentText(),
            "font_size": self.page_settings.size_spin.value(),
            "canonical_auto_save_enabled": self.canonical_save_coordinator.enabled,
            "canonical_auto_save_delay_ms": self.canonical_save_coordinator.delay_ms,
        }
        for key, attr in (
            ("motion_preset", "motion_preset_combo"),
            ("sub_appear", "appear_combo"),
            ("sub_disappear", "disappear_combo"),
            ("text_effect", "text_effect_combo"),
        ):
            combo = getattr(self.page_settings, attr, None)
            val = combo.currentData() if combo is not None and hasattr(combo, "currentData") else None
            if isinstance(val, str) and val:
                updates[key] = val
        chk_auto_style = getattr(self.page_settings, "chk_auto_audio_style", None)
        if chk_auto_style is not None and hasattr(chk_auto_style, "isChecked"):
            checked_val = chk_auto_style.isChecked()
            if isinstance(checked_val, bool):
                updates["auto_audio_style"] = checked_val
        chk_batch_timing = getattr(getattr(self, "page_export", None), "chk_batch_import_apply_timing", None)
        if chk_batch_timing is not None and hasattr(chk_batch_timing, "isChecked"):
            checked_val = chk_batch_timing.isChecked()
            if isinstance(checked_val, bool):
                updates["batch_import_apply_timing"] = checked_val
        chk_batch_gaps = getattr(getattr(self, "page_export", None), "chk_batch_export_include_gaps", None)
        if chk_batch_gaps is not None and hasattr(chk_batch_gaps, "isChecked"):
            checked_val = chk_batch_gaps.isChecked()
            if isinstance(checked_val, bool):
                updates["batch_export_include_gaps"] = checked_val
        chk_drop_cleanup = getattr(getattr(self, "page_export", None), "chk_batch_drop_auto_cleanup", None)
        if chk_drop_cleanup is not None and hasattr(chk_drop_cleanup, "isChecked"):
            checked_val = chk_drop_cleanup.isChecked()
            if isinstance(checked_val, bool):
                updates["batch_drop_auto_cleanup"] = checked_val
        spin_drop_delay = getattr(getattr(self, "page_export", None), "spin_batch_drop_cleanup_delay_sec", None)
        if spin_drop_delay is not None and hasattr(spin_drop_delay, "value"):
            try:
                updates["batch_drop_cleanup_delay_sec"] = max(5, min(60, int(spin_drop_delay.value())))
            except (TypeError, ValueError):
                pass
        gen_panel = getattr(self, "generation_panel", None)
        if gen_panel is not None and hasattr(gen_panel, "_combo_value"):
            asr_model = gen_panel._combo_value(getattr(gen_panel, "cmb_model", None))
            if isinstance(asr_model, str) and asr_model:
                updates["asr_model_size"] = asr_model
            if hasattr(gen_panel, "cmb_specialized_model"):
                asr_spec = gen_panel._combo_value(gen_panel.cmb_specialized_model)
                if isinstance(asr_spec, str):
                    updates["asr_specialized_model"] = asr_spec
            asr_compute = gen_panel._combo_value(getattr(gen_panel, "cmb_compute", None))
            if isinstance(asr_compute, str) and asr_compute:
                updates["asr_compute_type"] = asr_compute
        settings.update(updates)
        save_settings(settings)

        if hasattr(self, 'worker') and self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(1000)

        vp = getattr(self, "video_player", None)
        if vp is not None:
            if callable(getattr(vp, "shutdown", None)):
                try:
                    vp.shutdown()
                except Exception:
                    pass
            else:
                tw_worker = getattr(vp, "_transcode_worker", None)
                if tw_worker is not None:
                    try:
                        if callable(getattr(tw_worker, "cancel", None)):
                            tw_worker.cancel()
                        if callable(getattr(tw_worker, "isRunning", None)) and tw_worker.isRunning():
                            tw_worker.wait(1000)
                    except Exception:
                        pass
                if callable(getattr(vp, "cleanup", None)):
                    try:
                        vp.cleanup()
                    except Exception:
                        pass
                elif hasattr(vp, "cleanup_filtered_audio"):
                    try:
                        vp.cleanup_filtered_audio()
                    except Exception:
                        pass
            
        try:
            app = QApplication.instance()
            if app:
                app.removeEventFilter(self)
        except Exception:
            pass

        if hasattr(self, 'stdout_redirector') and self.stdout_redirector:
            try:
                sys.stdout = self.stdout_redirector.stream
            except Exception:
                pass
        if hasattr(self, 'stderr_redirector') and self.stderr_redirector:
            try:
                sys.stderr = self.stderr_redirector.stream
            except Exception:
                pass

        event.accept()
        
    def _trigger_export_softsub(self):
        if hasattr(self, "_refresh_export_qc_warning"):
            self._refresh_export_qc_warning()
        if not self.queue_mgr.active_vid:
            Toast.show_error(self, "Vui lòng chọn video để xuất phụ đề.")
            return

        if not self.sub_editor.all_segments:
            Toast.show_error(self, "Không có dữ liệu phụ đề để xuất.")
            return

        out_dir = self.page_export.out_edit.text().strip() or self.out_input.text().strip()
        if not out_dir:
            out_dir = os.path.dirname(self.queue_mgr.active_vid) if self.queue_mgr.active_vid else os.getcwd()
            
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            Toast.show_error(self, f"Lỗi hệ thống tập tin: {e!s}")
            return

        base_name = os.path.splitext(os.path.basename(self.queue_mgr.active_vid))[0]
        exported = []

        try:
            from core.project.artifact_types import ArtifactType
            from core.subtitle_exporter import SubtitleExportService
            exporter = SubtitleExportService()
        except ImportError:
            Toast.show_error(self, "Lỗi nạp SubtitleExportService từ core. Kiểm tra lại module.")
            return

        subtitles_for_export = []
        for seg in self.sub_editor.all_segments:
            start_ms = self.sub_editor.time_str_to_ms(seg["start"])
            end_ms = self.sub_editor.time_str_to_ms(seg["end"])
            text = seg["text"] if seg["text"] != "[ Chưa có nội dung ]" else ""
            subtitles_for_export.append((start_ms, end_ms, text))

        try:
            if self.page_export.chk_srt.isChecked():
                path = os.path.join(out_dir, f"{base_name}.srt")
                exporter.export_srt(subtitles_for_export, path)
                self._register_artifact(path, ArtifactType.EXPORT, {"format": "srt"})
                exported.append("SRT")
            
            if self.page_export.chk_vtt.isChecked():
                path = os.path.join(out_dir, f"{base_name}.vtt")
                exporter.export_vtt(subtitles_for_export, path)
                self._register_artifact(path, ArtifactType.EXPORT, {"format": "vtt"})
                exported.append("VTT")

            if self.page_export.chk_txt.isChecked():
                path = os.path.join(out_dir, f"{base_name}.txt")
                exporter.export_txt(subtitles_for_export, path)
                self._register_artifact(path, ArtifactType.EXPORT, {"format": "txt"})
                exported.append("TXT")

            if exported:
                if getattr(self, 'project_service', None) and self.project_service.current_project:
                    self.project_service.current_project.state.export_status = "READY"
                Toast.show_success(self, f"Đã xuất thành công: {', '.join(exported)}")
                # Tác vụ 3 (PLAN-EXPORT-DELIVERY-REMEDIATION-001): Liên hoàn Hardsub nếu checkbox được tích
                if hasattr(self.page_export, 'chk_hardsub') and self.page_export.chk_hardsub.isChecked():
                    QTimer.singleShot(150, self._trigger_export_hardsub)
            else:
                Toast.show_info(self, "Vui lòng chọn ít nhất một định dạng xuất.")
        except (OSError, ValueError, RuntimeError) as e:
            Toast.show_error(self, f"Lỗi trong quá trình ghi file: {e!s}")

    def _on_export_batch_translation_requested(self, start_num: int, count: int):
        if not getattr(self, "sub_editor", None) or not self.sub_editor.all_segments:
            Toast.show_error(self, "Không có dữ liệu phụ đề để xuất đợt dịch.")
            return
        total_segs = len(self.sub_editor.all_segments)
        start_idx = max(0, start_num - 1)
        if start_idx >= total_segs:
            Toast.show_error(self, f"Câu bắt đầu (#{start_num}) vượt quá tổng số câu ({total_segs}).")
            return
        target_segments = self.sub_editor.all_segments[start_idx : start_idx + count]
        if not target_segments:
            Toast.show_error(self, "Không tìm thấy câu nào trong dải đã chọn.")
            return
        end_num = start_idx + len(target_segments)
        from core.runtime.translation_detector import is_vietnamese_translated
        translated_indices = [
            start_num + i for i, s in enumerate(target_segments)
            if is_vietnamese_translated(s)
        ]
        if len(translated_indices) == len(target_segments):
            res = QMessageBox.warning(
                self,
                "Cảnh báo xuất đợt dịch",
                f"Toàn bộ các câu từ #{start_num} đến #{end_num} đều đã có bản dịch Tiếng Việt!\n\n"
                "Bạn có chắc chắn muốn xuất đè lại đợt này không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if res != QMessageBox.Yes:
                return
        from core.media.segment_audio_exporter import (
            AudioExportItem,
            DEFAULT_EDGE_FADE_MS,
            DEFAULT_MERGE_GAP_MS,
            SegmentAudioExportWorker,
            format_selected_export_basename,
            normalize_audio_format,
        )
        from ui.SubEditor import ms_to_time_str, time_str_to_ms

        page_export = getattr(self, "page_export", None)
        chk_audio = getattr(page_export, "chk_batch_export_audio", None)
        include_audio = bool(chk_audio and chk_audio.isChecked())
        combo_fmt = getattr(page_export, "combo_batch_audio_format", None)
        audio_format = str(combo_fmt.currentData() or "wav") if combo_fmt is not None else "wav"

        stts = [int(seg.get("stt") or (start_idx + i + 1)) for i, seg in enumerate(target_segments)]
        suggested_base = format_selected_export_basename(stts)
        out_dir = (
            (page_export.out_edit.text().strip() if page_export and hasattr(page_export, "out_edit") else "")
            or getattr(self, "output_dir", "")
            or os.getcwd()
        )
        suggested_filename = f"{suggested_base}.srt"
        default_path = os.path.join(out_dir, suggested_filename)
        dialog_title = (
            f"Xuất đợt dịch (SRT + Audio) từ câu #{start_num} đến #{end_num}"
            if include_audio
            else f"Xuất đợt dịch từ câu #{start_num} đến #{end_num}"
        )
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            dialog_title,
            default_path,
            "SRT Files (*.srt)",
        )
        if not save_path:
            return
        # Tạo nội dung SRT độc lập — giữ nguyên mốc thời gian gốc của từng câu, không cộng dồn duration của audio.
        srt_lines = []
        audio_records: list[tuple[int, int, int]] = []
        for i, seg in enumerate(target_segments, 1):
            raw_s = seg.get("start", seg.get("start_ms", "00:00:00,000"))
            raw_e = seg.get("end", seg.get("end_ms", "00:00:00,000"))
            s_ms = int(raw_s) if isinstance(raw_s, (int, float)) and not isinstance(raw_s, bool) else int(time_str_to_ms(str(raw_s or "00:00:00,000")))
            e_ms = int(raw_e) if isinstance(raw_e, (int, float)) and not isinstance(raw_e, bool) else int(time_str_to_ms(str(raw_e or "00:00:00,000")))
            s_time = ms_to_time_str(s_ms) if isinstance(raw_s, (int, float)) else str(raw_s)
            e_time = ms_to_time_str(e_ms) if isinstance(raw_e, (int, float)) else str(raw_e)
            text = seg.get("original_text") or seg.get("text", "")
            if text == "[ Chưa có nội dung ]":
                text = ""
            srt_lines.append(f"{i}\n{s_time} --> {e_time}\n{text}\n")
            if 0 <= s_ms < e_ms:
                audio_records.append((stts[i - 1], s_ms, e_ms))

        srt_payload = "\n".join(srt_lines).strip() + "\n"

        if not include_audio:
            try:
                from core.runtime.file_utils import atomic_save_text
                atomic_save_text(save_path, srt_payload)
                Toast.show_success(self, f"Đã xuất đợt dịch {len(target_segments)} câu (Câu #{start_num} ➔ #{end_num})!")
            except OSError as e:
                Toast.show_error(self, f"Không thể lưu file: {e}")
            return

        worker = getattr(self, "_audio_export_worker", None)
        if worker is not None and worker.isRunning():
            Toast.show_info(self, "Đang xuất âm thanh, vui lòng chờ hoàn tất.")
            return

        video_path = self._resolve_active_export_video_path()
        if not video_path:
            Toast.show_warning(
                self,
                "Không tìm thấy tệp video nguồn để xuất âm thanh. Bỏ chọn 'Xuất kèm Audio' nếu chỉ muốn xuất file .srt.",
            )
            return

        if not audio_records:
            Toast.show_warning(self, "Không có đoạn phụ đề nào có mốc thời gian hợp lệ để xuất âm thanh.")
            return

        audio_records.sort(key=lambda item: (item[0], item[1], item[2]))
        fmt = normalize_audio_format(audio_format)
        audio_path = f"{os.path.splitext(save_path)[0]}.{fmt}"
        audio_filter, filter_mode_label = self._resolve_export_audio_filter()
        chk_gaps = getattr(page_export, "chk_batch_export_include_gaps", None)
        include_gaps = bool(chk_gaps and chk_gaps.isChecked())
        export_items = [
            AudioExportItem(stt, s_ms, e_ms, audio_path, fmt)
            for stt, s_ms, e_ms in audio_records
        ]
        merge_output_path = audio_path if len(audio_records) > 1 else None
        extra_gap_items: list[tuple[int, int, int]] = []
        extra_gap_output_path: str | None = None
        if include_gaps and len(audio_records) > 1:
            gap_source = [(stt, s_ms, e_ms, "", []) for stt, s_ms, e_ms in audio_records]
            gap_spans = MainWindow._collect_inter_segment_gap_spans(gap_source)
            if gap_spans:
                extra_gap_items = gap_spans
                extra_gap_output_path = os.path.join(
                    os.path.dirname(audio_path),
                    f"gap_{os.path.basename(audio_path)}",
                )

        progress = None
        if len(export_items) > 1:
            from PySide6.QtWidgets import QProgressDialog

            total_steps = len(export_items) + 1
            progress = QProgressDialog(
                f"Đang cắt & gộp 0/{len(export_items)} đoạn theo STT ({filter_mode_label})...",
                "Hủy",
                0,
                total_steps,
                self,
            )
            progress.setWindowTitle("Xuất đợt dịch (SRT + Audio)")
            progress.setWindowModality(Qt.WindowModal)
            progress.setMinimumDuration(0)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            from ui.widgets.smooth_progress_bar import SmoothProgressBar
            SmoothProgressBar.attach_to_dialog(progress, height=16, text_visible=False)
            progress.show()

        if page_export is not None and hasattr(page_export, "btn_export_batch"):
            page_export.btn_export_batch.setEnabled(False)
        if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "export_audio_button"):
            self.timeline_widget.export_audio_button.setEnabled(False)

        worker_kwargs = {
            "parent": self,
            "merge_output_path": merge_output_path,
            "merge_format": fmt,
            "merge_gap_ms": DEFAULT_MERGE_GAP_MS,
            "merge_edge_fade_ms": DEFAULT_EDGE_FADE_MS,
            "audio_filter": audio_filter,
        }
        if extra_gap_items and extra_gap_output_path:
            worker_kwargs["extra_gap_items"] = extra_gap_items
            worker_kwargs["extra_gap_output_path"] = extra_gap_output_path
        if hasattr(self, "_resolve_active_media_duration_ms"):
            try:
                dur_ms = int(self._resolve_active_media_duration_ms() or 0)
                if dur_ms > 0:
                    worker_kwargs["video_duration_ms"] = dur_ms
            except (TypeError, ValueError):
                pass

        worker = SegmentAudioExportWorker(
            video_path,
            export_items,
            **worker_kwargs,
        )
        self._audio_export_worker = worker

        def _cleanup_worker(w=worker, dlg=progress):
            if dlg is not None:
                dlg.close()
                dlg.deleteLater()
            if getattr(self, "_audio_export_worker", None) is w:
                self._audio_export_worker = None
            if page_export is not None and hasattr(page_export, "btn_export_batch"):
                page_export.btn_export_batch.setEnabled(True)
            if hasattr(self, "timeline_widget") and hasattr(self.timeline_widget, "refresh_segment_focus"):
                self.timeline_widget.refresh_segment_focus()

        if progress is not None:
            progress.canceled.connect(worker.cancel)
            worker.progress_signal.connect(
                lambda done, total, name, dlg=progress: (
                    dlg.setValue(done),
                    dlg.setLabelText(f"Đang xử lý {done}/{total}: {name}"),
                )
            )

        def _on_finished(paths: list):
            if getattr(worker, "_is_cancelled", False):
                Toast.show_info(self, "Đã hủy xuất đợt dịch (SRT + Audio).")
                return
            if not paths:
                return
            try:
                from core.runtime.file_utils import atomic_save_text
                atomic_save_text(save_path, srt_payload)
                exported_names = [os.path.basename(save_path)] + [os.path.basename(p) for p in paths]
                Toast.show_success(
                    self,
                    f"Đã xuất {len(target_segments)} câu ({filter_mode_label}): "
                    f"{' + '.join(exported_names)}",
                )
            except OSError as exc:
                Toast.show_error(self, f"Đã xuất audio nhưng lỗi khi lưu SRT: {exc}")

        def _on_error(err: str):
            Toast.show_warning(self, f"Lỗi xuất âm thanh: {err}")

        worker.finished_signal.connect(_on_finished)
        worker.error_signal.connect(_on_error)
        worker.finished.connect(_cleanup_worker)
        worker.start()

    def _on_import_batch_translation_requested(self):
        if not getattr(self, "sub_editor", None) or not self.sub_editor.all_segments:
            Toast.show_error(self, "Chưa có dự án phụ đề để nạp bản dịch.")
            return
        out_dir = self.page_export.out_edit.text().strip() or self.output_dir or os.getcwd()
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn file SRT đã dịch từ app ngoài",
            out_dir,
            "SRT Files (*.srt)"
        )
        if not file_path:
            return
        self._import_batch_translation_from_paths([file_path], create_missing_timings=True)

    def _choose_srt_drop_mode(
        self,
        *,
        total_cues: int,
        matched_count: int,
        unmatched_count: int,
        existing_count: int,
        missing_in_range_count: int = 0,
        missing_labels: list[str] | None = None,
        range_start_ms: int = 0,
        range_end_ms: int = 0,
        apply_timing: bool = False,
        auto_cleanup: bool | None = None,
        cleanup_delay_sec: int = 20,
        cleanup_file_count: int = 0,
    ) -> tuple[str, int, bool, bool] | None:
        if not self.isVisible():
            return "merge", 0, False, bool(apply_timing)
        from ui.dialogs.timing_sync_dialog import SrtDropModeDialog

        selected = self._get_selected_editor_indices()
        default_row = (selected[0] + 1) if selected else 1
        dialog_kwargs = dict(
            total_cues=total_cues,
            matched_count=matched_count,
            unmatched_count=unmatched_count,
            existing_count=existing_count,
            missing_in_range_count=missing_in_range_count,
            missing_labels=missing_labels or [],
            range_start_ms=range_start_ms,
            range_end_ms=range_end_ms,
            default_start_row=default_row,
            apply_timing=apply_timing,
            parent=self,
        )
        if auto_cleanup is not None:
            dialog_kwargs["auto_cleanup"] = bool(auto_cleanup)
            dialog_kwargs["cleanup_delay_sec"] = int(cleanup_delay_sec or 20)
            dialog_kwargs["cleanup_file_count"] = int(cleanup_file_count or 0)
        dialog = SrtDropModeDialog(**dialog_kwargs)
        if dialog.exec() != QDialog.Accepted:
            return None
        if auto_cleanup is not None and hasattr(dialog, "get_auto_cleanup"):
            dlg_auto_cleanup = bool(dialog.get_auto_cleanup())
            dlg_delay = (
                max(5, min(60, int(dialog.get_cleanup_delay_sec())))
                if hasattr(dialog, "get_cleanup_delay_sec")
                else int(cleanup_delay_sec or 20)
            )
            page_export = getattr(self, "page_export", None)
            chk_cleanup = getattr(page_export, "chk_batch_drop_auto_cleanup", None)
            spin_delay = getattr(page_export, "spin_batch_drop_cleanup_delay_sec", None)
            if chk_cleanup is not None:
                chk_cleanup.blockSignals(True)
                chk_cleanup.setChecked(dlg_auto_cleanup)
                chk_cleanup.blockSignals(False)
            if spin_delay is not None:
                spin_delay.blockSignals(True)
                spin_delay.setValue(dlg_delay)
                spin_delay.setEnabled(dlg_auto_cleanup)
                spin_delay.blockSignals(False)
        choice = dialog.get_choice()
        dlg_apply_timing = (
            dialog.get_apply_timing()
            if hasattr(dialog, "get_apply_timing")
            else bool(apply_timing)
        )
        if len(choice) == 3:
            mode, start_row, prune = choice
            return mode, start_row, bool(prune), bool(dlg_apply_timing)
        mode, start_row = choice
        return mode, start_row, False, bool(dlg_apply_timing)

    def _is_batch_drop_auto_cleanup_enabled(self) -> bool:
        chk = getattr(getattr(self, "page_export", None), "chk_batch_drop_auto_cleanup", None)
        return bool(chk and hasattr(chk, "isChecked") and chk.isChecked())

    def _get_batch_drop_cleanup_delay_sec(self) -> int:
        spin = getattr(getattr(self, "page_export", None), "spin_batch_drop_cleanup_delay_sec", None)
        if spin is not None and hasattr(spin, "value"):
            try:
                return max(5, min(60, int(spin.value())))
            except (TypeError, ValueError):
                pass
        return 20

    def _collect_cleanup_protections(self) -> tuple[list[str], list[str]]:
        protected_dirs: list[str] = []
        protected_files: list[str] = []

        def _add_path(target: list[str], val) -> None:
            if isinstance(val, (str, os.PathLike)) and os.fspath(val):
                target.append(os.fspath(val))

        ps = getattr(self, "project_service", None)
        if ps is not None:
            _add_path(protected_dirs, getattr(ps, "project_dir", None))
            cur_proj = getattr(ps, "current_project", None)
            if cur_proj is not None:
                _add_path(protected_dirs, getattr(cur_proj, "project_dir", None))
                _add_path(protected_files, getattr(getattr(cur_proj, "source", None), "video_path", None))

        if hasattr(self, "_resolve_active_export_video_path"):
            _add_path(protected_files, self._resolve_active_export_video_path())

        qm = getattr(self, "queue_mgr", None)
        if qm is not None:
            _add_path(protected_files, getattr(qm, "active_vid", None))

        return protected_dirs, protected_files

    def _preview_batch_drop_cleanup_count(self, srt_paths: list[str]) -> int:
        protected_dirs, protected_files = self._collect_cleanup_protections()
        seen: set[str] = set()
        for raw_path in srt_paths or []:
            if not raw_path:
                continue
            for companion in collect_batch_companion_files(
                raw_path,
                include_map=True,
                protected_dirs=protected_dirs,
                protected_files=protected_files,
            ):
                seen.add(os.path.normcase(os.path.realpath(os.fspath(companion))))
        return len(seen)

    def _handle_dropped_srt_paths(self, srt_paths: list[str]) -> int:
        applied = self._import_batch_translation_from_paths(
            srt_paths, create_missing_timings=True, from_drop=True
        )
        if applied and applied > 0 and self._is_batch_drop_auto_cleanup_enabled():
            self._schedule_batch_drop_cleanup(srt_paths)
        return int(applied or 0)

    def _schedule_batch_drop_cleanup(self, srt_paths: list[str]) -> list[Path]:
        protected_dirs, protected_files = self._collect_cleanup_protections()
        pending_jobs = getattr(self, "_pending_batch_cleanup_jobs", None)
        if pending_jobs is None:
            pending_jobs = []
            self._pending_batch_cleanup_jobs = pending_jobs

        already_queued = {
            os.path.normcase(os.path.realpath(os.fspath(f)))
            for job in pending_jobs
            for f in job.get("files", [])
        }
        collected: list[Path] = []
        seen_batch: set[str] = set()
        stems: list[str] = []

        for raw_path in srt_paths:
            if not raw_path:
                continue
            stem = Path(raw_path).stem
            if stem and stem not in stems:
                stems.append(stem)
            for companion in collect_batch_companion_files(
                raw_path,
                include_map=True,
                protected_dirs=protected_dirs,
                protected_files=protected_files,
            ):
                key = os.path.normcase(os.path.realpath(os.fspath(companion)))
                if key in already_queued or key in seen_batch:
                    continue
                seen_batch.add(key)
                collected.append(companion)

        if not collected:
            return []

        undo_index = None
        undo_mgr = getattr(self, "undo_manager", None)
        undo_stack = getattr(undo_mgr, "undo_stack", None) if undo_mgr is not None else None
        if undo_stack is not None and hasattr(undo_stack, "index"):
            try:
                undo_index = int(undo_stack.index())
            except Exception:
                undo_index = None

        delay_sec = self._get_batch_drop_cleanup_delay_sec()
        label = ", ".join(stems) if stems else Path(collected[0]).stem
        pending_jobs.append(
            {
                "id": uuid.uuid4().hex,
                "label": label,
                "files": collected,
                "remaining_sec": delay_sec,
                "undo_index": undo_index,
            }
        )
        self._refresh_batch_cleanup_banner()
        timer = getattr(self, "_batch_cleanup_timer", None)
        if timer is not None and not timer.isActive():
            timer.start()
        return collected

    def _refresh_batch_cleanup_banner(self) -> None:
        bar = getattr(self, "batch_cleanup_bar", None)
        lbl = getattr(self, "lbl_batch_cleanup_status", None)
        jobs = getattr(self, "_pending_batch_cleanup_jobs", None) or []
        if not jobs:
            if bar is not None:
                bar.hide()
            return

        total_files = sum(len(job.get("files", [])) for job in jobs)
        min_sec = min(max(0, int(job.get("remaining_sec", 0))) for job in jobs)
        if len(jobs) == 1:
            msg = (
                f"Sẽ chuyển {total_files} file đợt \"{jobs[0]['label']}\" "
                f"vào Thùng rác sau {min_sec}s"
            )
        else:
            msg = (
                f"Sẽ chuyển {total_files} file ({len(jobs)} đợt) "
                f"vào Thùng rác (gần nhất sau {min_sec}s)"
            )
        if lbl is not None:
            lbl.setText(msg)
        if bar is not None:
            bar.show()

    def _execute_batch_cleanup_job(self, job: dict) -> None:
        files = job.get("files") or []
        label = job.get("label", "")
        if not files:
            return
        deleted, failed = move_files_to_recycle_bin(files)
        if hasattr(self, "append_log"):
            if deleted:
                names = ", ".join(p.name for p in deleted)
                self.append_log(
                    f"[Batch Drop Cleanup] Đã chuyển {len(deleted)} file đợt '{label}' vào Thùng rác: {names}"
                )
            for fpath, reason in failed:
                self.append_log(
                    f"[Batch Drop Cleanup] Không thể chuyển '{fpath.name}' vào Thùng rác: {reason}"
                )
        if failed and deleted:
            Toast.show_warning(
                self,
                f"Đã chuyển {len(deleted)} file vào Thùng rác; {len(failed)} file bị khóa/lỗi.",
            )
        elif failed and not deleted:
            Toast.show_warning(
                self,
                f"Không thể chuyển {len(failed)} file đợt \"{label}\" vào Thùng rác (đang được mở?).",
            )
        elif deleted:
            Toast.show_info(
                self,
                f"Đã chuyển {len(deleted)} file đợt \"{label}\" vào Thùng rác.",
            )

    def _on_batch_cleanup_tick(self) -> None:
        jobs = getattr(self, "_pending_batch_cleanup_jobs", None)
        if not jobs:
            timer = getattr(self, "_batch_cleanup_timer", None)
            if timer is not None:
                timer.stop()
            self._refresh_batch_cleanup_banner()
            return

        due_jobs: list[dict] = []
        remaining_jobs: list[dict] = []
        for job in jobs:
            job["remaining_sec"] = int(job.get("remaining_sec", 0)) - 1
            if job["remaining_sec"] <= 0:
                due_jobs.append(job)
            else:
                remaining_jobs.append(job)

        self._pending_batch_cleanup_jobs = remaining_jobs
        if not remaining_jobs:
            timer = getattr(self, "_batch_cleanup_timer", None)
            if timer is not None:
                timer.stop()
        self._refresh_batch_cleanup_banner()

        for job in due_jobs:
            self._execute_batch_cleanup_job(job)

    def _on_undo_index_changed_for_cleanup(self, new_index: int) -> None:
        jobs = getattr(self, "_pending_batch_cleanup_jobs", None)
        if not jobs:
            return
        kept: list[dict] = []
        cancelled: list[dict] = []
        for job in jobs:
            uidx = job.get("undo_index")
            if uidx is not None and int(new_index) < int(uidx):
                cancelled.append(job)
            else:
                kept.append(job)
        if not cancelled:
            return
        self._pending_batch_cleanup_jobs = kept
        if not kept:
            timer = getattr(self, "_batch_cleanup_timer", None)
            if timer is not None:
                timer.stop()
        self._refresh_batch_cleanup_banner()
        if hasattr(self, "append_log"):
            labels = ", ".join(j.get("label", "") for j in cancelled)
            self.append_log(f"[Batch Drop Cleanup] Tự hủy xóa đợt '{labels}' do hoàn tác (Ctrl+Z).")
        Toast.show_info(self, "Đã hủy tự dọn file do hoàn tác (Ctrl+Z).")

    def _cancel_pending_batch_drop_cleanups(self, *, user_cancelled: bool = False) -> None:
        jobs = getattr(self, "_pending_batch_cleanup_jobs", None) or []
        had_jobs = bool(jobs)
        self._pending_batch_cleanup_jobs = []
        timer = getattr(self, "_batch_cleanup_timer", None)
        if timer is not None:
            timer.stop()
        self._refresh_batch_cleanup_banner()
        if user_cancelled and had_jobs:
            if hasattr(self, "append_log"):
                self.append_log("[Batch Drop Cleanup] Người dùng đã hủy lịch dọn file.")
            Toast.show_info(self, "Đã hủy tự dọn file SRT & Audio.")

    def _import_batch_translation_from_paths(
        self,
        file_paths: list[str],
        *,
        create_missing_timings: bool = False,
        drop_mode: str | None = None,
        text_only_start_idx: int = 0,
        prune_missing_in_range: bool | None = None,
        from_drop: bool = False,
    ) -> int:
        has_project_or_video = bool(
            getattr(getattr(self, "project_service", None), "current_project", None)
            or getattr(getattr(self, "queue_mgr", None), "active_vid", None)
        )
        if not getattr(self, "sub_editor", None) or (
            not self.sub_editor.all_segments
            and not (create_missing_timings and has_project_or_video)
        ):
            Toast.show_error(self, "Chưa có dự án phụ đề để nạp bản dịch.")
            return 0
        if callable(getattr(self, "_is_any_ai_process_running", None)) and self._is_any_ai_process_running():
            Toast.show_warning(
                self,
                "Không thể nạp file SRT khi tiến trình AI đang chạy. Vui lòng đợi hoặc hủy trước.",
            )
            return 0

        from core.subtitle.subtitle_parser import parse_srt_content
        from core.runtime.translation_detector import (
            VIETNAMESE_DIACRITICS_REGEX,
            is_vietnamese_translated,
        )
        from ui.SubEditor import ms_to_time_str

        parsed_segments: list[dict] = []
        for file_path in file_paths:
            try:
                with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                    parsed_segments.extend(parse_srt_content(f.read()))
            except Exception as e:
                Toast.show_error(
                    self, f"Lỗi đọc file SRT ({os.path.basename(file_path)}): {e}"
                )
                return 0
        if not parsed_segments:
            Toast.show_error(self, "File SRT không chứa nội dung phụ đề hợp lệ.")
            return 0

        def _strip_warning_annotation(raw_text: str) -> str:
            lines = [
                ln for ln in str(raw_text or "").splitlines()
                if not ln.strip().startswith("[WARNING")
            ]
            return "\n".join(lines).strip()

        def _parse_bound(raw_val, fallback_ms) -> int:
            if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
                return int(raw_val)
            if isinstance(raw_val, str):
                txt = raw_val.strip()
                if txt:
                    if txt.isdigit():
                        return int(txt)
                    try:
                        return int(self.sub_editor.time_str_to_ms(txt))
                    except Exception:
                        pass
            if isinstance(fallback_ms, (int, float)) and not isinstance(fallback_ms, bool):
                return int(fallback_ms)
            return 0

        def _seg_bounds_ms(seg: dict) -> tuple[int, int]:
            return (
                _parse_bound(seg.get("start"), seg.get("start_ms")),
                _parse_bound(seg.get("end"), seg.get("end_ms")),
            )

        def _fmt_hms(ms: int) -> str:
            sec = max(0, int(ms) // 1000)
            return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"

        for item in parsed_segments:
            item["text"] = _strip_warning_annotation(item.get("text", ""))

        imported_has_vietnamese = any(
            VIETNAMESE_DIACRITICS_REGEX.search(str(item.get("text", "")))
            for item in parsed_segments
        )

        def _apply_imported_text_to_segment(seg: dict, new_text: str) -> None:
            prev_text = str(seg.get("text") or "").strip()
            existing_orig = str(seg.get("original_text") or "").strip()
            if (
                (not existing_orig or existing_orig == "[Unknown Source]")
                and prev_text
                and prev_text != "[ Chưa có nội dung ]"
                and prev_text.lower() != new_text.lower()
                and not is_vietnamese_translated(prev_text)
            ):
                seg["original_text"] = prev_text
            elif (
                imported_has_vietnamese
                and existing_orig
                and existing_orig.lower() == new_text.lower()
                and is_vietnamese_translated(new_text)
            ):
                seg["original_text"] = ""
            seg["text"] = new_text

        def _commit_with_undo(before_snapshot: list[dict], after_snapshot: list[dict]) -> None:
            if getattr(self, "undo_manager", None) is not None:
                from core.audio_review.apply_diff_command import ApplyAudioReviewDiffCommand

                self.undo_manager.push(
                    ApplyAudioReviewDiffCommand(
                        before_snapshot, after_snapshot, self.sub_editor.all_segments
                    )
                )
            else:
                self.sub_editor.all_segments.clear()
                self.sub_editor.all_segments.extend(after_snapshot)

        page_export = getattr(self, "page_export", None)
        chk_timing = getattr(page_export, "chk_batch_import_apply_timing", None)
        apply_timing = bool(chk_timing and chk_timing.isChecked())

        live_segs = self.sub_editor.all_segments
        before_segments = copy.deepcopy(live_segs)
        orig_bounds = [_seg_bounds_ms(seg) for seg in live_segs]

        valid_cues: list[int] = []
        for cue_pos, item in enumerate(parsed_segments):
            t_start = int(item["start"])
            t_end = int(item["end"])
            new_text = str(item.get("text") or "").strip()
            has_text = bool(new_text and new_text != "[ Chưa có nội dung ]")
            if has_text or (0 <= t_start < t_end):
                valid_cues.append(cue_pos)

        matches: dict[int, int] = {}
        used_indices: set[int] = set()

        # Pass 1A: Khớp 1-1 theo độ chồng phủ thời gian (IoU >= 0.35 hoặc phủ >= 0.45 đoạn ngắn hơn)
        overlap_candidates: list[tuple[float, float, int, int, int]] = []
        for cue_pos in valid_cues:
            t_start = int(parsed_segments[cue_pos]["start"])
            t_end = int(parsed_segments[cue_pos]["end"])
            if not (0 <= t_start < t_end):
                continue
            t_dur = t_end - t_start
            for idx, (o_start, o_end) in enumerate(orig_bounds):
                if o_end <= o_start:
                    continue
                inter = min(t_end, o_end) - max(t_start, o_start)
                if inter <= 0:
                    continue
                union = max(t_end, o_end) - min(t_start, o_start)
                iou = inter / float(union) if union > 0 else 0.0
                cover = inter / float(min(t_dur, o_end - o_start))
                if iou >= 0.35 or cover >= 0.45:
                    overlap_candidates.append(
                        (-iou, -cover, abs(o_start - t_start), cue_pos, idx)
                    )

        overlap_candidates.sort()
        for _neg_iou, _neg_cov, _start_diff, cue_pos, idx in overlap_candidates:
            if cue_pos in matches or idx in used_indices:
                continue
            matches[cue_pos] = idx
            used_indices.add(idx)

        # Pass 1B: Dự phòng khớp theo mốc Start trong dung sai <= 500ms cho các câu chưa chồng phủ
        prox_candidates: list[tuple[int, int, int]] = []
        for cue_pos in valid_cues:
            if cue_pos in matches:
                continue
            t_start = int(parsed_segments[cue_pos]["start"])
            for idx, (o_start, _o_end) in enumerate(orig_bounds):
                if idx in used_indices:
                    continue
                diff = abs(o_start - t_start)
                if diff <= 500:
                    prox_candidates.append((diff, cue_pos, idx))

        prox_candidates.sort()
        for _diff, cue_pos, idx in prox_candidates:
            if cue_pos in matches or idx in used_indices:
                continue
            matches[cue_pos] = idx
            used_indices.add(idx)

        # Quét các câu cũ chưa ghép nhưng GIAO với vùng bao phủ SRT (hoặc nằm sát biên <= 5s theo tên file đợt)
        timed_cues = [
            (int(item["start"]), int(item["end"]))
            for item in parsed_segments
            if 0 <= int(item["start"]) < int(item["end"])
        ]
        missing_set: set[int] = set()
        range_start_ms = 0
        range_end_ms = 0
        if timed_cues and live_segs:
            range_start_ms = min(s for s, _ in timed_cues)
            range_end_ms = max(e for _, e in timed_cues)
            for idx, (o_start, o_end) in enumerate(orig_bounds):
                if idx in used_indices:
                    continue
                if o_end > range_start_ms and o_start < range_end_ms:
                    missing_set.add(idx)

            filename_edge_margin_ms = 5000
            for fp in file_paths:
                base_name = os.path.basename(fp)
                if base_name.lower().startswith(("warning_", "warnings_")):
                    continue
                m_legacy = re.search(
                    r"(?<!\d)(\d{1,5})-(\d{1,5})_(\d{1,5})segs(?:[._-]|$)",
                    base_name,
                    re.IGNORECASE,
                )
                if m_legacy:
                    start_stt, end_stt, declared_cnt = (int(g) for g in m_legacy.groups())
                    if start_stt < 1 or end_stt < start_stt or (end_stt - start_stt + 1) != declared_cnt:
                        continue
                else:
                    m_short = re.match(
                        r"^(\d{1,5})-(\d{1,5})(?:[_-]\d+)?\.srt$",
                        base_name,
                        re.IGNORECASE,
                    )
                    if not m_short:
                        continue
                    start_stt, end_stt = (int(g) for g in m_short.groups())
                    if start_stt < 1 or end_stt < start_stt:
                        continue
                slice_indices = list(range(start_stt - 1, min(end_stt, len(live_segs))))
                if not slice_indices or not any(i in used_indices for i in slice_indices):
                    continue
                for idx in slice_indices:
                    if idx in used_indices:
                        continue
                    o_start, o_end = orig_bounds[idx]
                    # Chỉ gom câu rìa nếu thực sự nằm gần vùng thời gian SRT, tránh xóa lấn đợt sau
                    if (
                        o_end >= range_start_ms - filename_edge_margin_ms
                        and o_start <= range_end_ms + filename_edge_margin_ms
                    ):
                        missing_set.add(idx)

        missing_indices_in_range = sorted(missing_set)
        missing_labels = [
            f"#{str(live_segs[idx].get('stt') or (idx + 1)).strip()} ({_fmt_hms(orig_bounds[idx][0])})"
            for idx in missing_indices_in_range
        ]

        resolved_mode = drop_mode or "merge"
        resolved_text_start = max(0, int(text_only_start_idx or 0))
        resolved_prune_missing = bool(prune_missing_in_range)
        resolved_apply_timing = apply_timing

        if create_missing_timings and live_segs and drop_mode is None:
            unmatched_count = sum(1 for i in valid_cues if i not in matches)
            missing_count = len(missing_indices_in_range)
            if unmatched_count > 0 or missing_count > 0:
                choose_kwargs = dict(
                    total_cues=len(valid_cues),
                    matched_count=len(matches),
                    unmatched_count=unmatched_count,
                    existing_count=len(live_segs),
                    missing_in_range_count=missing_count,
                    missing_labels=missing_labels,
                    range_start_ms=range_start_ms,
                    range_end_ms=range_end_ms,
                    apply_timing=apply_timing,
                )
                if from_drop:
                    choose_kwargs["auto_cleanup"] = self._is_batch_drop_auto_cleanup_enabled()
                    choose_kwargs["cleanup_delay_sec"] = self._get_batch_drop_cleanup_delay_sec()
                    choose_kwargs["cleanup_file_count"] = self._preview_batch_drop_cleanup_count(
                        file_paths
                    )
                choice = self._choose_srt_drop_mode(**choose_kwargs)
                if choice is None:
                    return 0
                if len(choice) == 4:
                    resolved_mode, resolved_text_start, dialog_prune, dlg_apply_timing = choice
                    resolved_apply_timing = bool(dlg_apply_timing)
                elif len(choice) == 3:
                    resolved_mode, resolved_text_start, dialog_prune = choice
                else:
                    resolved_mode, resolved_text_start = choice
                    dialog_prune = False
                if prune_missing_in_range is None:
                    resolved_prune_missing = bool(dialog_prune)

                # Đồng bộ ngược trạng thái checkbox Cập nhật Timing về Export Center
                if chk_timing is not None and bool(chk_timing.isChecked()) != resolved_apply_timing:
                    chk_timing.blockSignals(True)
                    chk_timing.setChecked(resolved_apply_timing)
                    chk_timing.blockSignals(False)

        # --- CHẾ ĐỘ 1: THAY THẾ TOÀN BỘ ---
        if create_missing_timings and resolved_mode == "replace":
            new_list: list[dict] = []
            for trans_item in parsed_segments:
                t_start = int(trans_item["start"])
                t_end = int(trans_item["end"])
                if not (0 <= t_start < t_end):
                    continue
                new_text = trans_item.get("text", "").strip()
                has_text = bool(new_text and new_text != "[ Chưa có nội dung ]")
                new_list.append(
                    {
                        "id": uuid.uuid4().hex,
                        "stt": str(len(new_list) + 1),
                        "start": ms_to_time_str(t_start),
                        "end": ms_to_time_str(t_end),
                        "start_ms": t_start,
                        "end_ms": t_end,
                        "text": new_text if has_text else "[ Chưa có nội dung ]",
                        "original_text": "",
                        "status": "draft",
                        "metadata": {"type": "normal"},
                    }
                )
            if not new_list:
                Toast.show_warning(self, "File SRT không có mốc thời gian hợp lệ để thay thế.")
                return 0
            new_list.sort(key=lambda s: (s["start_ms"], s["end_ms"]))
            for idx, seg in enumerate(new_list):
                seg["stt"] = str(idx + 1)
            _commit_with_undo(before_segments, new_list)
            self.sub_editor.render_page()
            self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
            if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
                self.video_player.refresh_current_subtitle()
            if getattr(self, "project_service", None):
                self.project_service.mark_dirty()
            self._last_generated_segment_ids = []
            next_suggested_start = self._resolve_post_import_batch_start(
                self.sub_editor.all_segments,
                after_idx_0_based=len(self.sub_editor.all_segments) - 1,
                touched_indices_0_based=list(range(len(self.sub_editor.all_segments))),
                imported_has_vietnamese=imported_has_vietnamese,
                is_full_replace=True,
            )
            self._sync_translation_batch_ui(suggested_start=next_suggested_start)
            Toast.show_success(
                self,
                f"Đã thay thế toàn bộ phụ đề bằng {len(new_list)} câu từ file SRT (Ctrl+Z để hoàn tác)!",
            )
            return len(new_list)

        # --- CHẾ ĐỘ 2: CHỈ NẠP LỜI THEO THỨ TỰ STT ---
        if create_missing_timings and resolved_mode == "text_only":
            working_segs = copy.deepcopy(before_segments)
            replaced = 0
            max_idx = -1
            touched_indices: list[int] = []
            for offset, trans_item in enumerate(parsed_segments):
                target_idx = resolved_text_start + offset
                if target_idx >= len(working_segs):
                    break
                new_text = trans_item.get("text", "").strip()
                if not new_text or new_text == "[ Chưa có nội dung ]":
                    continue
                _apply_imported_text_to_segment(working_segs[target_idx], new_text)
                replaced += 1
                max_idx = target_idx
                touched_indices.append(target_idx)
            if replaced == 0:
                Toast.show_warning(self, "Không có câu lời hợp lệ nào để nạp.")
                return 0
            _commit_with_undo(before_segments, working_segs)
            self.sub_editor.render_page()
            self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
            if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
                self.video_player.refresh_current_subtitle()
            if getattr(self, "project_service", None):
                self.project_service.mark_dirty()
            self._last_generated_segment_ids = []
            next_suggested_start = self._resolve_post_import_batch_start(
                self.sub_editor.all_segments,
                after_idx_0_based=max_idx,
                touched_indices_0_based=touched_indices,
                imported_has_vietnamese=imported_has_vietnamese,
            )
            self._sync_translation_batch_ui(suggested_start=next_suggested_start)
            Toast.show_success(
                self,
                f"Đã nạp lời cho {replaced} câu (từ câu #{resolved_text_start + 1}, giữ nguyên timing cũ · Ctrl+Z để hoàn tác)!",
            )
            return replaced

        # --- CHẾ ĐỘ 3: GỘP THÔNG MINH ---
        working_segs = copy.deepcopy(before_segments)
        updated_count = 0
        created_count = 0
        deleted_count = 0
        timing_updated_count = 0
        touched_seg_ids: set[str] = set()
        max_updated_idx = -1

        for cue_pos in sorted(matches):
            best_idx = matches[cue_pos]
            trans_item = parsed_segments[cue_pos]
            t_start = int(trans_item["start"])
            t_end = int(trans_item["end"])
            new_text = trans_item.get("text", "").strip()
            has_text = bool(new_text and new_text != "[ Chưa có nội dung ]")
            seg_changed = False

            if has_text:
                _apply_imported_text_to_segment(working_segs[best_idx], new_text)
                seg_changed = True

            if resolved_apply_timing and 0 <= t_start < t_end:
                working_segs[best_idx]["start"] = ms_to_time_str(t_start)
                working_segs[best_idx]["end"] = ms_to_time_str(t_end)
                working_segs[best_idx]["start_ms"] = t_start
                working_segs[best_idx]["end_ms"] = t_end
                timing_updated_count += 1
                seg_changed = True

            if seg_changed:
                updated_count += 1
                if not working_segs[best_idx].get("id"):
                    working_segs[best_idx]["id"] = uuid.uuid4().hex
                touched_seg_ids.add(str(working_segs[best_idx]["id"]))
                if best_idx > max_updated_idx:
                    max_updated_idx = best_idx

        if create_missing_timings and resolved_prune_missing and missing_indices_in_range:
            for idx in sorted(missing_indices_in_range, reverse=True):
                if 0 <= idx < len(working_segs):
                    working_segs.pop(idx)
                    deleted_count += 1

        if create_missing_timings:
            for cue_pos, trans_item in enumerate(parsed_segments):
                if cue_pos in matches:
                    continue
                t_start = int(trans_item["start"])
                t_end = int(trans_item["end"])
                if not (0 <= t_start < t_end):
                    continue
                new_text = trans_item.get("text", "").strip()
                has_text = bool(new_text and new_text != "[ Chưa có nội dung ]")
                if not has_text and not resolved_apply_timing:
                    continue
                seg_id = uuid.uuid4().hex
                working_segs.append(
                    {
                        "id": seg_id,
                        "stt": str(len(working_segs) + 1),
                        "start": ms_to_time_str(t_start),
                        "end": ms_to_time_str(t_end),
                        "start_ms": t_start,
                        "end_ms": t_end,
                        "text": new_text if has_text else "[ Chưa có nội dung ]",
                        "original_text": "",
                        "status": "draft",
                        "metadata": {"type": "normal"},
                    }
                )
                touched_seg_ids.add(seg_id)
                created_count += 1

        if created_count > 0 or deleted_count > 0 or timing_updated_count > 0:
            working_segs.sort(key=_seg_bounds_ms)
            max_updated_idx = -1
            for idx, seg in enumerate(working_segs):
                seg["stt"] = str(idx + 1)
                if str(seg.get("id", "")) in touched_seg_ids and idx > max_updated_idx:
                    max_updated_idx = idx
            if max_updated_idx < 0 and working_segs:
                max_updated_idx = len(working_segs) - 1

        total_applied = updated_count + created_count + deleted_count
        if total_applied == 0:
            Toast.show_warning(
                self, "Không tìm thấy câu nào có mốc thời gian khớp với dự án hiện tại."
            )
            return 0

        _commit_with_undo(before_segments, working_segs)
        self.sub_editor.render_page()
        self.sub_editor.live_edit_applied.emit(self.sub_editor.all_segments)
        if hasattr(self, "video_player") and hasattr(self.video_player, "refresh_current_subtitle"):
            self.video_player.refresh_current_subtitle()
        if getattr(self, "project_service", None):
            self.project_service.mark_dirty()

        self._last_generated_segment_ids = []
        touched_indices_0_based = [
            idx for idx, seg in enumerate(self.sub_editor.all_segments)
            if str(seg.get("id", "")) in touched_seg_ids
        ]
        next_suggested_start = self._resolve_post_import_batch_start(
            self.sub_editor.all_segments,
            after_idx_0_based=max_updated_idx,
            touched_indices_0_based=touched_indices_0_based,
            imported_has_vietnamese=imported_has_vietnamese,
        )
        self._sync_translation_batch_ui(suggested_start=next_suggested_start)

        delete_suffix = (
            f" và xóa {deleted_count} câu thừa ({', '.join(missing_labels)})"
            if deleted_count > 0
            else ""
        )
        next_suffix = (
            f"Đã hoàn thành dịch toàn bộ {len(self.sub_editor.all_segments)}/{len(self.sub_editor.all_segments)} câu!"
            if next_suggested_start is None
            else f"Đợt tiếp theo sẵn sàng từ câu #{next_suggested_start}."
        )
        if created_count > 0 and updated_count > 0:
            toast_msg = (
                f"Đã nạp {updated_count} câu, tạo mới {created_count} timing{delete_suffix}! "
                f"{next_suffix}"
            )
        elif created_count > 0:
            toast_msg = (
                f"Đã tạo timing, nạp {created_count} câu mới{delete_suffix}! "
                f"{next_suffix}"
            )
        elif timing_updated_count > 0:
            toast_msg = (
                f"Đã nạp bản dịch + cập nhật Timing cho {updated_count} câu{delete_suffix}! "
                f"{next_suffix}"
            )
        else:
            toast_msg = (
                f"Đã nạp bản dịch cho {updated_count} câu{delete_suffix}! "
                f"{next_suffix}"
            )
        Toast.show_success(self, toast_msg)
        return total_applied

    def _resolve_post_import_batch_start(
        self,
        segs: list[dict],
        *,
        after_idx_0_based: int,
        touched_indices_0_based: list[int] | set[int],
        imported_has_vietnamese: bool,
        is_full_replace: bool = False,
    ) -> int | None:
        """Tính câu bắt đầu 1-based tiếp theo sau khi nạp SRT ngoài (None nếu đã dịch 100%)."""
        if not segs:
            return 1
        from core.runtime.translation_detector import is_vietnamese_translated

        untr_1based = [i for i, s in enumerate(segs, 1) if not is_vietnamese_translated(s)]
        if not untr_1based:
            return None

        if is_full_replace or not imported_has_vietnamese or len(touched_indices_0_based) >= len(segs):
            touched_untr = sorted(
                idx + 1
                for idx in touched_indices_0_based
                if 0 <= idx < len(segs) and not is_vietnamese_translated(segs[idx])
            )
            return touched_untr[0] if touched_untr else untr_1based[0]

        search_from_1based = max(1, after_idx_0_based + 2)
        for idx_1 in untr_1based:
            if idx_1 >= search_from_1based:
                return idx_1
        return untr_1based[0]

    def _record_latest_generated_indices(self, indices: list[int]):
        """Ghi nhận ID các câu vừa được gen/timing mới nhất để ô Bắt đầu luôn trỏ đúng vào đợt mới."""
        segs = getattr(getattr(self, "sub_editor", None), "all_segments", None) or []
        tracked_ids = []
        for idx in indices:
            if 0 <= idx < len(segs):
                seg = segs[idx]
                sid = seg.get("id")
                if sid:
                    tracked_ids.append(str(sid))
        self._last_generated_segment_ids = tracked_ids

    def _sync_translation_batch_ui(self, suggested_start: int = None):
        if not hasattr(self, "page_export") or not hasattr(self.page_export, "update_translation_progress"):
            return
        segs = getattr(self.sub_editor, "all_segments", [])
        total = len(segs)
        if total == 0:
            self._last_generated_segment_ids = []
            self.page_export.update_translation_progress(1, 0, 0)
            return
        from core.runtime.translation_detector import (
            is_vietnamese_translated,
            find_latest_untranslated_start_index,
        )
        translated_count = sum(1 for s in segs if is_vietnamese_translated(s))
        if suggested_start is None:
            tracked_ids = list(getattr(self, "_last_generated_segment_ids", None) or [])
            tracked_start = None
            if tracked_ids:
                tracked_set = set(tracked_ids)
                surviving_untranslated = []
                for idx_1, seg in enumerate(segs, 1):
                    sid = str(seg.get("id") or "")
                    if sid and sid in tracked_set and not is_vietnamese_translated(seg):
                        surviving_untranslated.append((idx_1, sid))
                if surviving_untranslated:
                    first_tracked_1 = surviving_untranslated[0][0]
                    tracked_start = first_tracked_1
                    # Không bỏ sót các câu chưa dịch nằm liền kề ngay trước đợt gen mới nhất
                    while tracked_start > 1 and not is_vietnamese_translated(segs[tracked_start - 2]):
                        tracked_start -= 1
                    prefix_ids = [
                        str(segs[i].get("id") or "")
                        for i in range(tracked_start - 1, first_tracked_1 - 1)
                        if segs[i].get("id")
                    ]
                    self._last_generated_segment_ids = prefix_ids + [sid for _, sid in surviving_untranslated]
                else:
                    # Toàn bộ câu trong đợt mới đã bị xóa hoặc đã dịch xong -> xóa dấu vết cũ
                    self._last_generated_segment_ids = []
            suggested_start = (
                tracked_start
                if tracked_start is not None
                else find_latest_untranslated_start_index(segs)
            )
        self.page_export.update_translation_progress(suggested_start, total, translated_count)

    def _continue_draft_from_center(self, draft_path):
        if not self._load_draft_from_center(draft_path, silent=True):
            return

        start_idx = None
        for i, seg in enumerate(self.sub_editor.all_segments):
            text = str(seg.get('text', '')).strip()
            if not text or text == "[ Chưa có nội dung ]":
                start_idx = i
                break
                
        if start_idx is None:
            Toast.show_success(self, "Bản nháp này đã hoàn tất 100% nội dung.")
            return

        if self.sub_editor.table.rowCount() > start_idx:
            item = self.sub_editor.table.item(start_idx, 0)
            if item:
                self.sub_editor.table.scrollToItem(item)
                self.sub_editor.table.selectRow(start_idx)

        Toast.show_info(self, f"Đã định vị đến câu {start_idx + 1}. Bạn có thể kiểm tra và bấm bắt đầu khi sẵn sàng.")

    def _switch_recovery_session(self):
        project = self.project_service.current_project
        proj_id = getattr(self.project_service, "current_project_id", None) or getattr(project, "project_id", None)
        proj_path = getattr(self.project_service, "current_project_path", None) or self.project_service.project_dir or ""
        active = getattr(self.recovery_manager, "_active_session", None)
        if active and active.manifest.project_id == proj_id and active.manifest.project_file_path == proj_path:
            self.autosave_coordinator.bind_session(active.session_id)
            return active
        if active:
            self.autosave_coordinator.clear_session()
            self.recovery_manager.release_active_session_for_switch()
        source = getattr(project, "source", None)
        self._autosave_generation += 1
        session = self.recovery_manager.create_session(RecoveryContext(
            proj_id,
            proj_path,
            getattr(source, "path", "") if source else "",
            getattr(source, "fingerprint", "") if source else "",
            getattr(source, "modified_at", 0.0) if source else 0.0,
        ))
        self.autosave_coordinator.bind_session(session.session_id)
        self._emit_debug_event("recovery", "session transition completed")
        return session

    def _prepare_recovery_session_switch(self):
        """Flush canonical and Review session states before replacing the current project context."""
        if hasattr(self, "_flush_review_session_before_transition"):
            self._flush_review_session_before_transition(reason="project_switch")
        if not self._flush_canonical_save_before_project_switch():
            return False
        coordinator = getattr(self, "autosave_coordinator", None)
        if coordinator:
            coordinator.clear_session()
        return True

    def _flush_canonical_save_before_close(self):
        return self._flush_canonical_save_before_transition()

    def _flush_canonical_save_before_clear_queue(self):
        return self._flush_canonical_save_before_transition()

    def _flush_canonical_save_before_project_switch(self):
        return self._flush_canonical_save_before_transition()

    def _flush_canonical_save_before_transition(self):
        sub_editor = getattr(self, "sub_editor", None)

        commit_pending_edit = getattr(sub_editor, "commit_pending_edit", None)
        if commit_pending_edit:
            commit_pending_edit()
        coordinator = getattr(self, "canonical_save_coordinator", None)
        if coordinator is None or not coordinator.enabled:
            return True
        return coordinator.flush_now()

    def _complete_recovery_session_switch(self, *, reset_tracker=True):
        """Retire old recovery state before resetting the tracker for the new project."""
        self.recovery_manager.release_active_session_for_switch()
        canonical = getattr(self, "canonical_save_coordinator", None)
        if canonical:
            canonical.cancel_pending()
        if reset_tracker:
            self.revision_tracker.reset_for_new_document()
        return self._switch_recovery_session()

    def _rollback_recovery_session_switch(self):
        """Restore autosave for the old project when a switch did not complete."""
        active = getattr(self.recovery_manager, "_active_session", None)
        project = getattr(self.project_service, "current_project", None)
        if active is None or project is None:
            return
        project_id = getattr(project, "project_id", None)
        if active.manifest.project_id != project_id:
            return
        coordinator = getattr(self, "autosave_coordinator", None)
        if coordinator:
            coordinator.bind_session(active.session_id)

    def action_new_project(self):
        dialog = NewProjectDialog(self)
        if dialog.exec():
            data = dialog.get_project_data()
            
            import os
            safe_name = "".join(c if c.isalnum() else "_" for c in data["name"])
            full_project_dir = os.path.join(data["project_dir"], f"{safe_name}.ai-subtitle")
            
            try:
                if not self._prepare_recovery_session_switch():
                    return
                self.project_service.create_project(full_project_dir, data["name"], data["video_path"])
                self._complete_recovery_session_switch()
                self._sync_subtitle_placement_from_project()
                self.generation_panel.sync_timing_settings_from_project()
                if hasattr(self.generation_panel, 'sync_subtitle_sources_from_project'):
                    self.generation_panel.sync_subtitle_sources_from_project()
                
                self.workspace_service.restore_workspace()
                self._sync_subtitle_placement_from_project()
                self.generation_panel.check_resumable_state()
                self._refresh_transcription_context_views()
                
                Toast.show_success(self, f"Đã khởi tạo dự án: {data['name']}\nĐừng quên nhấn Ctrl+S để lưu tiến độ nhé!")
                from core.runtime.recent_projects import add_recent_project
                add_recent_project(full_project_dir, data["name"], data.get("video_path", ""))
                self._refresh_recent_projects_menu()
                if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                    self.page_dashboard.refresh_recent_projects()
            except (OSError, ValueError, RuntimeError) as e:
                self._rollback_recovery_session_switch()
                QMessageBox.critical(self, "Lỗi khởi tạo", f"Không thể tạo dự án:\n{e!s}")

    def _on_new_from_url(self):
        if hasattr(self, "tour_spotlight") and self.tour_spotlight:
            self.tour_spotlight.hide_step()
        dialog = MediaImportDialog(self.media_import_service, self, mode="new_project")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = dialog.get_result()
        project_data = dialog.get_project_data()
        if not result or not result.local_path or not project_data:
            return
        self.first_run_controller.on_workflow_started()
        try:
            if not self._prepare_recovery_session_switch():
                return
            self.project_service.create_project(
                project_data["bundle_path"], project_data["name"], result.local_path
            )
            self._complete_recovery_session_switch()
            self._sync_subtitle_placement_from_project()
            self.generation_panel.sync_timing_settings_from_project()
            if hasattr(self.generation_panel, 'sync_subtitle_sources_from_project'):
                self.generation_panel.sync_subtitle_sources_from_project()
            self._queue_project_dirs[result.local_path] = project_data["bundle_path"]
            self.video_player.load_video(result.local_path)
            self.workspace_service.restore_workspace()
            self.generation_panel.check_resumable_state()
            self._refresh_transcription_context_views()
            self._last_generated_segment_ids = []
            self._sync_translation_batch_ui()
            if hasattr(self, "_load_or_reset_review_state_for_project"):
                self._load_or_reset_review_state_for_project()
            from core.runtime.recent_projects import add_recent_project
            add_recent_project(project_data["bundle_path"], project_data["name"], result.local_path)
            self._refresh_recent_projects_menu()
            if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                self.page_dashboard.refresh_recent_projects()
        except (OSError, ValueError, RuntimeError) as exc:
            self._rollback_recovery_session_switch()
            QMessageBox.critical(self, "Import Failed", f"Could not create project:\n{exc}")

    def _on_add_url_to_queue(self):
        if hasattr(self, "tour_spotlight") and self.tour_spotlight:
            self.tour_spotlight.hide_step()
        dialog = MediaImportDialog(self.media_import_service, self, mode="queue")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = dialog.get_result()
        if not result or not result.local_path:
            return
        if not self.queue_mgr.add_video(result.local_path):
            return
        self._queue_project_dirs[result.local_path] = None
        self.queue_mgr.set_active(result.local_path)
        self.video_player.load_video(result.local_path)

    def action_save_project(self):
        return self._save_current_project(reason="manual", notify_user=True)

    def _project_owned_artifact_path(self, path):
        project_dir = getattr(self.project_service, "project_dir", None)
        if not path or not project_dir:
            return path

        project_dir = os.path.abspath(project_dir)
        path = os.path.abspath(path)
        try:
            if os.path.commonpath((path, project_dir)) == project_dir:
                return path
        except ValueError:
            pass

        subdir = "draft" if path.lower().endswith(".ai-subtitle-draft") else "timing"
        return os.path.join(project_dir, "artifacts", subdir, os.path.basename(path))

    def _save_current_project(
        self, *, reason="manual", notify_user=True, target_revision=None
    ):
        if not getattr(self, 'project_service', None) or not self.project_service.current_project:
            if notify_user:
                Toast.show_info(self, "Chưa có dự án nào được mở để lưu.")
            return False

        sub_editor = getattr(self, "sub_editor", None)
        if reason == "autosave" and bool(getattr(getattr(self, "subtitle_generation_service", None), "is_running", False)):
            return True

        commit_pending_edit = getattr(sub_editor, "commit_pending_edit", None)
        if commit_pending_edit:
            commit_pending_edit()

        target_revision = (
            self.revision_tracker.edit_revision
            if target_revision is None
            else target_revision
        )

        def trace(stage, **fields):
            if reason != "autosave":
                return
            details = " ".join(
                f"{key}={str(value).replace(chr(10), ' ')}"
                for key, value in fields.items()
            )
            self.append_log(f"[E4-AUTOSAVE-TRACE] stage={stage} {details}".rstrip())

        project = self.project_service.current_project
        trace(
            "save-start",
            project_id=getattr(project, "project_id", ""),
            project_root=self.project_service.project_dir or "",
            edit_revision=self.revision_tracker.edit_revision,
            target_revision=target_revision,
        )
        try:
            # 1. Chụp lại trạng thái giao diện
            if hasattr(self, "inspector_panel"):
                import copy

                project.state.subtitle_style = self.inspector_panel.get_current_style()
                project.state.style_presets = copy.deepcopy(getattr(self.inspector_panel, "custom_presets", {}))
            if hasattr(self, "sub_editor") and getattr(self.sub_editor, "all_segments", None) is not None:
                project.state.segment_styles = {
                    str(s.get("stt", i + 1)): s.get("style_preset", "normal")
                    for i, s in enumerate(self.sub_editor.all_segments)
                    if s.get("style_preset") and s.get("style_preset") != "normal"
                }
            self.workspace_service.capture_workspace()

            # 2. ÉP GHI DỮ LIỆU TIMELINE XUỐNG ĐÚNG FILE ĐANG MỞ (PERSISTENCE)
            if hasattr(self, 'sub_editor') and getattr(self.sub_editor, 'all_segments', None) is not None:
                project = self.project_service.current_project
                
                # Tìm ID của file Artifact phụ đề hợp lệ đang được dùng (tránh ghi đè lên HARDSUB .mp4 / EXPORT)
                from core.project.artifact_types import ArtifactType
                from core.project.workspace_service import WorkspaceService

                artifact_store = getattr(self.project_service, "artifact_store", None)
                candidate_ids = [
                    project.state.active_artifact_id,
                    project.state.subtitle_artifact_id,
                    (
                        getattr(project.state.timing, "timing_artifact_id", None)
                        if hasattr(project.state, "timing")
                        else None
                    ),
                ]
                art_id = None
                for cid in candidate_ids:
                    if not cid or artifact_store is None:
                        continue
                    cand_art = artifact_store.get(cid)
                    if WorkspaceService._is_editable_subtitle_artifact(cand_art):
                        art_id = cid
                        break
                if not art_id and artifact_store is not None and hasattr(artifact_store, "get_all"):
                    editable_arts = [
                        a for a in (artifact_store.get_all() or [])
                        if getattr(a, "artifact_type", None) in (ArtifactType.SUBTITLE, ArtifactType.DRAFT, ArtifactType.TIMING)
                        and getattr(a, "source_project_id", project.project_id) == project.project_id
                        and WorkspaceService._is_editable_subtitle_artifact(a)
                    ]
                    if editable_arts:
                        editable_arts.sort(key=lambda a: str(getattr(a, "updated_at", "") or ""), reverse=True)
                        art_id = editable_arts[0].artifact_id

                if not art_id:
                    editor_path = getattr(self.sub_editor, "srt_path", None)
                    if not editor_path:
                        _, editor_path = self.queue_mgr.get_active_data()
                    if editor_path and os.path.exists(editor_path):
                        artifact_type = (
                            ArtifactType.DRAFT
                            if editor_path.lower().endswith(".ai-subtitle-draft")
                            else ArtifactType.TIMING
                        )
                        artifact = self._register_artifact(
                            editor_path,
                            artifact_type,
                            {"source": "active_editor"},
                            mark_dirty=False,
                        )
                        art_id = artifact.artifact_id if artifact else None
                        trace(
                            "artifact-registered",
                            artifact_id=art_id or "",
                            artifact_type=artifact_type.name,
                            source_path=editor_path,
                        )
                    
                canonical_segments = copy.deepcopy(self.sub_editor.all_segments)
                for seg in canonical_segments:
                    for key in ("start", "end"):
                        if key in seg:
                            seg[f"{key}_ms"] = self.sub_editor.time_str_to_ms(seg[key])

                # Giữ snapshot của nguồn phụ đề đang active đồng bộ với Editor khi lưu
                source_segments = getattr(project.state, "subtitle_source_segments", None)
                active_source_id = getattr(project.state, "active_subtitle_source_id", None)
                if isinstance(source_segments, dict) and active_source_id and active_source_id in source_segments:
                    source_segments[active_source_id] = copy.deepcopy(canonical_segments)

                if not art_id and canonical_segments:
                    artifact = self.subtitle_generation_service.artifact_service.create_artifact_with_data(
                        {"version": 1, "segments": canonical_segments}, mark_dirty=False
                    )
                    if artifact is None:
                        raise RuntimeError("Không thể tạo artifact phụ đề để lưu timeline")
                    art_id = artifact.artifact_id

                if art_id:
                    artifact = self.project_service.artifact_store.get(art_id)
                    if artifact and artifact.path:
                        if getattr(artifact, "artifact_type", None) == ArtifactType.HARDSUB:
                            # Tự phục hồi artifact legacy bị gắn nhầm type HARDSUB khi path là file phụ đề/draft
                            artifact.artifact_type = (
                                ArtifactType.TIMING
                                if artifact.path.lower().endswith(".srt")
                                else ArtifactType.DRAFT
                            )
                        project.state.active_artifact_id = artifact.artifact_id
                        artifact_path = self._project_owned_artifact_path(artifact.path)
                        trace(
                            "artifact-destination",
                            artifact_id=artifact.artifact_id,
                            source_path=artifact.path,
                            destination=artifact_path,
                            project_root=self.project_service.project_dir or "",
                        )
                        os.makedirs(os.path.dirname(artifact_path), exist_ok=True)
                        
                        # TRƯỜNG HỢP 1: File đang mở là SRT -> Phải xuất file SRT đè lên
                        if artifact.path.lower().endswith('.srt'):
                            try:
                                from core.subtitle_exporter import SubtitleExportService
                                exporter = SubtitleExportService()
                                subs_for_export = []
                                for seg in self.sub_editor.all_segments:
                                    # Lấy thời gian từ biến số nguyên (start_ms) để chính xác tuyệt đối
                                    start_ms = int(seg.get('start_ms', self.sub_editor.time_str_to_ms(seg.get('start', '00:00:00,000'))))
                                    end_ms = int(seg.get('end_ms', self.sub_editor.time_str_to_ms(seg.get('end', '00:00:00,000'))))
                                    text = seg.get('text', '')
                                    if text == "[ Chưa có nội dung ]": text = ""
                                    subs_for_export.append((start_ms, end_ms, text))
                                    
                                exporter.export_srt(subs_for_export, artifact_path)
                                artifact.path = artifact_path
                                artifact.updated_at = datetime.now(timezone.utc).isoformat()
                                self.queue_mgr.set_srt_for_video(self.queue_mgr.active_vid, artifact_path)
                                trace(
                                    "artifact-written",
                                    path=artifact_path,
                                    exists=os.path.exists(artifact_path),
                                    size=os.path.getsize(artifact_path),
                                )
                                print(f"[DEBUG-SAVE] Đã ghi đè thành công Timing mới vào file SRT: {artifact_path}")
                            except (OSError, ValueError, RuntimeError) as ex:
                                print(f"[LỖI XUẤT SRT] {ex}")
                                raise
                                
                        elif artifact.artifact_id == project.state.subtitle_artifact_id:
                            if not bool(getattr(getattr(self, "subtitle_generation_service", None), "is_running", False)):
                                subtitle_store = self.subtitle_generation_service.artifact_service
                                data = subtitle_store.load_data(artifact.path)
                                data["segments"] = canonical_segments
                                subtitle_store._save_atomic(artifact_path, data)
                                artifact.path = artifact_path
                                artifact.updated_at = datetime.now(timezone.utc).isoformat()
                        # Draft artifacts retain their existing save path.
                        else:
                            self.sub_editor.srt_path = artifact_path
                            draft_path = self.sub_editor.save_draft(silent=True)
                            if draft_path is None:
                                trace("draft-save-failed", path=artifact_path)
                                print(f"[LỖI LƯU DRAFT] Không thể lưu draft vào: {artifact_path}")
                                return False
                            if draft_path and draft_path != artifact.path:
                                artifact.path = draft_path
                                self.queue_mgr.set_srt_for_video(self.queue_mgr.active_vid, draft_path)
                                print(f"[DEBUG-SAVE] Đã cập nhật đường dẫn Artifact sang Draft mới: {draft_path}")
                            artifact.updated_at = datetime.now(timezone.utc).isoformat()
                            trace(
                                "artifact-written",
                                path=artifact.path,
                                exists=os.path.exists(artifact.path),
                                size=os.path.getsize(artifact.path) if os.path.exists(artifact.path) else 0,
                            )
            
            # 3. Lưu toàn bộ nhật ký Project xuống đĩa
            result = self.project_service.save_project()
            if result is False:
                trace("project-save-failed", project_root=self.project_service.project_dir or "")
                return False
            review_sidecar_ok = True
            if hasattr(self, "_flush_review_session_before_transition"):
                review_sidecar_ok = self._flush_review_session_before_transition(reason=reason)
            if not review_sidecar_ok:
                trace("review-sidecar-save-failed", project_root=self.project_service.project_dir or "")
                if reason == "manual":
                    return False
            manifest_path = os.path.join(
                self.project_service.project_dir or "",
                "artifacts",
                "manifest.json",
            )
            trace(
                "project-save-complete",
                manifest=manifest_path,
                manifest_exists=os.path.exists(manifest_path),
                active_artifact_id=self.project_service.current_project.state.active_artifact_id,
                timing_artifact_id=getattr(
                    getattr(self.project_service.current_project.state, "timing", None),
                    "timing_artifact_id",
                    "",
                ),
            )
            self.recovery_manager.record_explicit_save(target_revision)
            self.revision_tracker.record_explicit_save_success(target_revision)
            coordinator = getattr(self, "autosave_coordinator", None)
            if coordinator:
                coordinator.manual_save_succeeded()
            canonical_coordinator = getattr(self, "canonical_save_coordinator", None)
            if canonical_coordinator:
                canonical_coordinator.manual_save_succeeded()
            self._update_window_title_dirty_marker(self.revision_tracker.is_dirty)
            if notify_user:
                Toast.show_success(self, f"Đã lưu dự án '{self.project_service.current_project.name}' thành công!")
            self._emit_debug_event("canonical_save", "save completed")
            return True
            
        except (OSError, ValueError, RuntimeError) as e:
            trace("save-failed", error=e)
            Toast.show_error(self, f"Không thể lưu dự án:\n{e!s}")
            import traceback
            print(traceback.format_exc())
            return False

    def _refresh_recent_projects_menu(self):
        if not hasattr(self, "menu_recent") or not self.menu_recent:
            return
        self.menu_recent.clear()
        from core.runtime.recent_projects import get_recent_projects, clear_recent_projects
        items = get_recent_projects()
        if not items:
            empty_action = self.menu_recent.addAction("(Trống)")
            empty_action.setEnabled(False)
            return
        for idx, item in enumerate(items):
            action_text = f"{idx + 1}.  {item['name']}"
            action = self.menu_recent.addAction(action_text)
            action.setToolTip(item["path"])
            action.triggered.connect(lambda _=False, p=item["path"]: self._open_project_by_path(p))
        self.menu_recent.addSeparator()
        clear_action = self.menu_recent.addAction("Xóa lịch sử")
        clear_action.setIcon(get_icon("trash", Theme.TEXT_SECONDARY, 16))
        def _on_clear():
            clear_recent_projects()
            self._refresh_recent_projects_menu()
            if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                self.page_dashboard.refresh_recent_projects()
        clear_action.triggered.connect(_on_clear)

    def _on_remove_recent_project(self, project_dir: str):
        """Xóa một dự án khỏi danh sách gần đây và làm mới giao diện."""
        from core.runtime.recent_projects import remove_recent_project
        remove_recent_project(project_dir)
        self._refresh_recent_projects_menu()
        if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
            self.page_dashboard.refresh_recent_projects()

    def _action_quick_folder_project(self, folder_path: str = None):
        """Khởi tạo dự án nhanh từ một thư mục video và mở thẳng vào Workspace."""
        if not folder_path:
            folder_path = QFileDialog.getExistingDirectory(self, "Chọn Thư Mục Chứa Video", "")
            if not folder_path:
                return

        folder_path = os.path.normpath(folder_path)
        if not os.path.isdir(folder_path):
            return

        from ui.dialogs.quick_folder_project_dialog import QuickFolderProjectDialog
        dialog = QuickFolderProjectDialog(folder_path, project_service=self.project_service, parent=self)
        if not dialog.exec():
            return

        selected_paths = dialog.selected_video_paths
        if not selected_paths:
            return

        # Sửa Issue 2: Lưu/chốt trạng thái dự án hiện tại TRƯỚC KHI tạo/chuẩn bị bất kỳ dự án mới nào
        if not self._prepare_recovery_session_switch():
            return

        first_video = selected_paths[0]
        other_videos = selected_paths[1:]

        # Tạo / xác định dự án cho tất cả video được chọn và đăng ký vào queue
        # set_as_current=False đảm bảo không làm thay đổi ngữ cảnh đang làm việc
        bundle_first = self.project_service.get_canonical_bundle_dir(first_video)
        proj_first, _ = self.project_service.create_or_get_folder_project(first_video, set_as_current=False)

        self.queue_mgr.add_video(first_video)
        self._queue_project_dirs[first_video] = bundle_first
        if hasattr(self.queue_mgr, "bind_project"):
            self.queue_mgr.bind_project(first_video, proj_first.project_id, bundle_first)

        for vid in other_videos:
            bundle_other = self.project_service.get_canonical_bundle_dir(vid)
            proj_other, _ = self.project_service.create_or_get_folder_project(vid, set_as_current=False)
            self.queue_mgr.add_video(vid)
            self._queue_project_dirs[vid] = bundle_other
            if hasattr(self.queue_mgr, "bind_project"):
                self.queue_mgr.bind_project(vid, proj_other.project_id, bundle_other)

        if hasattr(self, "_start_metadata_worker"):
            self._start_metadata_worker(selected_paths)

        # Mở video đầu tiên vào Workspace
        self._open_project_by_path(bundle_first)
        self.queue_mgr.set_active(first_video)
        if hasattr(self, "video_player") and hasattr(self.video_player, "load_video") and os.path.exists(first_video):
            self.video_player.load_video(first_video)

    def action_open_project(self):
        """Mở một dự án đã có (Tối ưu UX chống giật/co giãn Layout)"""
        project_dir = QFileDialog.getExistingDirectory(self, "Chọn Thư mục Dự án (.ai-subtitle)")
        if not project_dir:
            return
        self._open_project_by_path(project_dir)

    def _action_relink_video(self):
        """Cho phép người dùng đổi hoặc định vị lại video nguồn cho dự án hiện tại."""
        cur = getattr(self.project_service, 'current_project', None)
        if not cur or not self.project_service.project_dir:
            Toast.show_warning(self, "Chưa có dự án nào đang mở để đổi hoặc định vị lại video.")
            return

        if (
            getattr(self, "subtitle_generation_service", None) and self.subtitle_generation_service.is_running
        ) or (
            getattr(self, "timing_service", None) and self.timing_service.is_running
        ):
            Toast.show_warning(
                self,
                "Đang có tiến trình AI/Timing chạy. Vui lòng dừng hoặc đợi hoàn tất trước khi đổi video dự án.",
            )
            return

        proj_dir = self.project_service.project_dir
        old_path = cur.source.path if hasattr(cur, 'source') and cur.source else ""
        initial_dir = os.path.dirname(old_path) if old_path and os.path.exists(os.path.dirname(old_path)) else ""

        filter_str = "Video Files (*.mp4 *.mkv *.avi *.mov *.flv *.webm *.ts *.wmv);;All Files (*.*)"
        new_path, _ = QFileDialog.getOpenFileName(
            self,
            "Đổi / Định vị lại Video nguồn cho Dự án",
            initial_dir,
            filter_str,
        )
        if not new_path or not os.path.exists(new_path):
            return

        new_path = os.path.normpath(new_path)
        from core.project.source_fingerprint import generate_source_info
        new_source = generate_source_info(new_path)
        is_same_hash = (new_source.fingerprint == cur.source.fingerprint)

        if not is_same_hash:
            reply = QMessageBox.question(
                self,
                "Xác nhận thay đổi Video",
                "Tệp video mới được chọn có mã băm (Hash) khác với video ban đầu.\n\n"
                "Thời lượng hoặc nhịp câu phụ đề có thể không hoàn toàn khớp.\n"
                "Bạn có chắc chắn muốn đổi video dự án sang tệp mới này không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        self.project_service.relink_project_video(proj_dir, new_path, force=True)
        self.current_vid = new_path

        # Keep project_dir mapping synchronized and remove stale mapping for the old corrupted video
        if old_path and self._queue_project_dirs.get(old_path) == proj_dir:
            self._queue_project_dirs.pop(old_path, None)
        for stale_key in [k for k, v in list(self._queue_project_dirs.items()) if v == proj_dir]:
            self._queue_project_dirs.pop(stale_key, None)

        fallback_srt = getattr(getattr(self, "sub_editor", None), "srt_path", None)
        if not fallback_srt:
            active_art_id = getattr(cur.state, "active_artifact_id", None) or getattr(cur.state, "subtitle_artifact_id", None)
            if active_art_id and getattr(self.project_service, "artifact_store", None):
                art = self.project_service.artifact_store.get(active_art_id)
                if art and os.path.exists(art.path):
                    fallback_srt = art.path

        new_key = new_path
        if hasattr(self, "queue_mgr") and self.queue_mgr is not None:
            if hasattr(self.queue_mgr, "replace_video_for_project"):
                replaced_key = self.queue_mgr.replace_video_for_project(
                    old_path,
                    new_path,
                    project_id=cur.project_id,
                    project_root=proj_dir,
                    fallback_srt_path=fallback_srt,
                )
                if replaced_key:
                    new_key = replaced_key
            else:
                self.queue_mgr.add_video(new_path, project_id=cur.project_id, project_root=proj_dir)
                self.queue_mgr.set_active(new_path)
            self._queue_project_dirs[new_key] = proj_dir
        self._queue_project_dirs[new_path] = proj_dir

        if hasattr(self, 'video_player') and hasattr(self.video_player, 'load_video'):
            self.video_player.load_video(new_path)

        dur_ms = 0
        from core.media.TaskQueue import get_video_duration
        try:
            dur_sec = get_video_duration(new_path)
            if dur_sec > 0:
                dur_ms = int(dur_sec * 1000)
                if hasattr(self, "queue_mgr") and hasattr(self.queue_mgr, "get_item"):
                    qitem = self.queue_mgr.get_item(new_key)
                    if isinstance(qitem, dict):
                        qitem["duration"] = dur_sec
        except Exception:
            pass

        if dur_ms > 0:
            self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, dur_ms)
            self.timeline_widget.load_project_data(
                dur_ms,
                self.timeline_data_provider.get_all_segments(),
                None,
            )
            self.generation_panel.set_video_duration(dur_ms)
        else:
            if hasattr(self, "generation_panel"):
                self.generation_panel.set_video_duration(0)
            fallback_dur = max(getattr(self.timeline_widget, "duration_ms", 0) or 0, 3600000)
            self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, fallback_dur)
            self.timeline_widget.load_project_data(
                fallback_dur,
                self.timeline_data_provider.get_all_segments(),
                None,
            )

        self._start_waveform_load(new_path, new_key)
        if hasattr(self, "generation_panel"):
            self.generation_panel.check_resumable_state()
        if hasattr(self, "_refresh_transcription_context_views"):
            self._refresh_transcription_context_views()
        if hasattr(self, "_load_or_reset_review_state_for_project"):
            self._load_or_reset_review_state_for_project()

        try:
            from core.runtime.recent_projects import add_recent_project
            add_recent_project(proj_dir, cur.name, new_path)
            self._refresh_recent_projects_menu()
            if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                self.page_dashboard.refresh_recent_projects()
        except Exception:
            pass

        Toast.show_success(self, f"Đã đổi video dự án thành công:\n{os.path.basename(new_path)}")

    def _open_project_by_path(self, project_dir: str) -> bool:
        """Mở một dự án từ đường dẫn thư mục bundle (.ai-subtitle)."""
        if not project_dir or not os.path.exists(project_dir):
            from core.runtime.recent_projects import remove_recent_project
            remove_recent_project(project_dir)
            self._refresh_recent_projects_menu()
            if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                self.page_dashboard.refresh_recent_projects()
            Toast.show_error(self, f"Thư mục dự án không còn tồn tại:\n{project_dir}")
            return False

        # Kiểm tra tính sẵn sàng của video nguồn (Source Verification & Relink)
        allow_missing = False
        relink_path = None
        try:
            source_info, current_vid, is_valid, suggested_cand = self.project_service.probe_project_source(project_dir)
        except Exception:
            is_valid = True
            suggested_cand = None

        if not is_valid:
            auto_relocated = False
            # Tầng 1: Tự động kiểm tra file lân cận khớp mã Hash 100% (Zero-Click Auto Relocate)
            if suggested_cand and os.path.exists(suggested_cand):
                try:
                    from core.project.source_fingerprint import generate_source_info
                    cand_info = generate_source_info(suggested_cand)
                    if cand_info.fingerprint == source_info.fingerprint:
                        self.project_service.relink_project_video(project_dir, suggested_cand)
                        relink_path = suggested_cand
                        auto_relocated = True
                        Toast.show_success(
                            self,
                            f"Đã tự động định vị lại video tại:\n{os.path.basename(suggested_cand)}"
                        )
                except Exception:
                    pass

            # Tầng 2: Hộp thoại Khôi phục (MissingMediaDialog)
            if not auto_relocated:
                from ui.dialogs.missing_media_dialog import MissingMediaDialog
                proj_name = os.path.basename(project_dir).replace(".ai-subtitle", "")
                dialog = MissingMediaDialog(
                    project_name=proj_name,
                    missing_path=current_vid,
                    suggested_path=suggested_cand,
                    parent=self,
                )
                dialog.exec()
                if dialog.result_action == "RELINK" and dialog.selected_video_path:
                    selected_path = dialog.selected_video_path
                    from core.project.source_fingerprint import generate_source_info
                    try:
                        sel_info = generate_source_info(selected_path)
                        if sel_info.fingerprint != source_info.fingerprint:
                            reply = QMessageBox.question(
                                self,
                                "Xác nhận thay đổi Video",
                                "Tệp video mới được chọn có mã băm (Hash) khác với video ban đầu.\n\n"
                                "Thời lượng hoặc nhịp câu phụ đề có thể không hoàn toàn khớp.\n"
                                "Bạn có chắc chắn muốn liên kết dự án với video này không?",
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No,
                            )
                            if reply != QMessageBox.Yes:
                                return False
                        self.project_service.relink_project_video(project_dir, selected_path, force=True)
                        relink_path = selected_path
                    except Exception as exc:
                        Toast.show_error(self, f"Không thể liên kết video:\n{exc}")
                        return False
                elif dialog.result_action == "OPEN_WITHOUT_VIDEO":
                    allow_missing = True
                else:  # CANCEL
                    return False

        try:
            if not self._prepare_recovery_session_switch():
                return False
            # 1. CHUYỂN TRANG NGAY LẬP TỨC (tắt fade để tránh kẹt khung Dashboard bên dưới)
            self.switch_page(1, animate=False)

            # 2. KHÓA RENDER: Chặn UI tự động co giãn khi nhồi dữ liệu lớn vào Table/Timeline
            self.page_workspace.setUpdatesEnabled(False)

            self.project_service.open_project(
                project_dir,
                allow_missing_video=allow_missing,
                relink_video_path=relink_path
            )
            self._complete_recovery_session_switch()
            self._sync_subtitle_placement_from_project()
            self.generation_panel.sync_timing_settings_from_project()
            if hasattr(self.generation_panel, 'sync_subtitle_sources_from_project'):
                self.generation_panel.sync_subtitle_sources_from_project()
            source_path = self.project_service.current_project.source.path
            self._queue_project_dirs[source_path] = project_dir
            if hasattr(self, "video_player") and hasattr(self.video_player, "load_video") and source_path and os.path.exists(source_path):
                self.video_player.load_video(source_path)
            self.workspace_service.restore_workspace()

            self._sync_subtitle_placement_from_project()
            # --- LẤY THỜI LƯỢNG AN TOÀN CHỐNG CRASH ---
            dur_ms = 0
            if hasattr(self, 'video_player') and hasattr(self.video_player, 'player'):
                dur_ms = self.video_player.player.duration()

            if dur_ms <= 0:
                vid_path = getattr(self.project_service.current_project, 'video_path', '')
                if not vid_path:
                    vid_path = self.queue_mgr.active_vid
                if vid_path and vid_path in self.queue_mgr.get_items():
                    dur_ms = int(self.queue_mgr.get_items()[vid_path].get('duration', 0) * 1000)

            if dur_ms <= 0 and self.sub_editor.all_segments:
                last_seg = self.sub_editor.all_segments[-1]
                if 'end_ms' in last_seg:
                    dur_ms = int(last_seg['end_ms']) + 5000
                else:
                    end_time_str = last_seg.get('end', '00:00:00,000') if isinstance(last_seg, dict) else '00:00:00,000'
                    dur_ms = self.sub_editor.time_str_to_ms(end_time_str) + 5000

            if dur_ms <= 0:
                dur_ms = 3600000

            # --- NẠP DỮ LIỆU (tránh render trùng lặp nếu restore_workspace đã nạp khớp) ---
            track_segs = getattr(getattr(getattr(self.timeline_widget, "container", None), "track", None), "segments", None)
            needs_timeline_reload = (
                getattr(self.timeline_widget, "duration_ms", 0) != dur_ms
                or track_segs is None
                or len(track_segs) != len(self.sub_editor.all_segments)
            )
            if needs_timeline_reload:
                self.timeline_data_provider.load_runtime_data(self.sub_editor.all_segments, dur_ms)

                waveform_data = None
                if hasattr(self.timeline_widget, 'container') and hasattr(self.timeline_widget.container, 'waveform'):
                    waveform_data = getattr(self.timeline_widget.container.waveform, 'waveform_data', None)

                self.timeline_widget.load_project_data(
                    dur_ms,
                    self.timeline_data_provider.get_all_segments(),
                    waveform_data
                )

            self.generation_panel.set_video_duration(dur_ms)
            self.generation_panel.check_resumable_state()
            self._refresh_transcription_context_views()
            self._last_generated_segment_ids = []
            self._sync_translation_batch_ui()
            if hasattr(self, "_load_or_reset_review_state_for_project"):
                self._load_or_reset_review_state_for_project()

            from core.runtime.recent_projects import add_recent_project
            cur = getattr(self.project_service, 'current_project', None)
            cur_name = cur.name if cur else os.path.basename(project_dir)
            cur_vid = getattr(cur, 'video_path', '') if cur else ''
            add_recent_project(project_dir, cur_name, cur_vid)
            self._refresh_recent_projects_menu()
            if hasattr(self, "page_dashboard") and hasattr(self.page_dashboard, "refresh_recent_projects"):
                self.page_dashboard.refresh_recent_projects()
            return True
            
        except (OSError, ValueError, KeyError, RuntimeError) as e:
            self._rollback_recovery_session_switch()
            Toast.show_error(self, f"File dự án bị hỏng hoặc không hợp lệ:\n{e!s}")
            print(f"[LỖI CRASH MỞ PROJECT] {e}")
            return False
        finally:
            # 3. MỞ KHÓA RENDER: Vẽ đồng loạt tất cả mọi thứ ra màn hình trong 1 frame duy nhất
            self.page_workspace.setUpdatesEnabled(True)
            if getattr(self.project_service, 'current_project', None):
                cur_proj = self.project_service.current_project
                if getattr(cur_proj.state, 'is_video_missing', False):
                    Toast.show_warning(
                        self,
                        f"Đã mở dự án '{cur_proj.name}' ở chế độ Không có Video.\nBạn có thể liên kết lại video bất kỳ lúc nào qua menu Dự Án."
                    )
                else:
                    Toast.show_success(self, f"Đã mở dự án: {cur_proj.name}")


    def handle_ipc_request(self, request: IpcRequest) -> None:
        if request.action is IpcAction.ACTIVATE_WINDOW:
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
        elif request.action is IpcAction.OPEN_PROJECT and request.path:
            if not self._prepare_recovery_session_switch():
                return
            try:
                self.project_service.open_project(request.path)
                self._complete_recovery_session_switch()
                self._sync_subtitle_placement_from_project()
                self.generation_panel.sync_timing_settings_from_project()
                if hasattr(self.generation_panel, 'sync_subtitle_sources_from_project'):
                    self.generation_panel.sync_subtitle_sources_from_project()
                self.workspace_service.restore_workspace()
                self._sync_subtitle_placement_from_project()
                self._refresh_transcription_context_views()
                self.activateWindow()
            except (OSError, ValueError, KeyError, RuntimeError):
                self._rollback_recovery_session_switch()
                raise
        elif request.action is IpcAction.OPEN_MEDIA and request.path:
            if hasattr(self, "queue_mgr"):
                self.queue_mgr.add_video(request.path)
            if hasattr(self, "video_player") and hasattr(self.video_player, "load_video"):
                self.video_player.load_video(request.path)
            self.activateWindow()

    def action_show_hotkeys(self):
        """Mở Bảng Tra Cứu Phím Tắt Nhanh (Pro CAT Hotkeys)."""
        from ui.dialogs.hotkeys_cheatsheet_dialog import HotkeysCheatsheetDialog
        dialog = HotkeysCheatsheetDialog(self)
        self._close_other_floating_dialogs(except_dialog=dialog)
        self._active_hotkeys_dialog = dialog
        try:
            dialog.exec()
        finally:
            if getattr(self, "_active_hotkeys_dialog", None) is dialog:
                self._active_hotkeys_dialog = None

    def action_open_model_manager(self):
        from ui.dialogs.model_manager_dialog import ModelManagerDialog
        dialog = ModelManagerDialog(self)
        self._close_other_floating_dialogs(except_dialog=dialog)
        dialog.exec()

    def _register_artifact(
        self,
        path: str,
        a_type,
        metadata: dict | None = None,
        *,
        mark_dirty: bool = True,
    ):
        self.append_log(f"\n[DEBUG] Đang thử đăng ký Artifact: {path}")
        
        if not getattr(self, 'project_service', None):
            self.append_log("❌ [DEBUG] Lỗi: project_service chưa được khởi tạo.")
            return None
            
        if not self.project_service.current_project:
            self.append_log("❌ [DEBUG] Lỗi: Không có Project nào đang mở trong RAM! (Vui lòng bấm Ctrl+O để mở Project trước khi thao tác).")
            return None
            
        if not path:
            self.append_log("❌ [DEBUG] Lỗi: Đường dẫn file truyền vào bị rỗng.")
            return None
            
        if not os.path.exists(path):
            self.append_log(f"❌ [DEBUG] Lỗi: Không tìm thấy file thực tế trên ổ cứng tại: {path}")
            return None

        from core.project.artifact import Artifact
        from core.project.artifact_types import ArtifactStatus, ArtifactType

        artifact = Artifact(
            artifact_id=str(uuid.uuid4()),
            artifact_type=a_type,
            path=path,
            created_at=datetime.now(timezone.utc).isoformat(),
            updated_at=datetime.now(timezone.utc).isoformat(),
            source_project_id=self.project_service.current_project.project_id,
            status=ArtifactStatus.READY,
            metadata=metadata or {}
        )
        self.artifact_store.register(artifact)

        # Chỉ gán active_artifact_id cho artifact Timing / Draft / Subtitle có thể chỉnh sửa;
        # tuyệt đối không để HARDSUB (.mp4) ghi đè active_artifact_id gây kẹt đọc nhầm video làm phụ đề.
        if a_type in (ArtifactType.TIMING, ArtifactType.DRAFT, ArtifactType.SUBTITLE):
            self.project_service.current_project.state.active_artifact_id = artifact.artifact_id

        # --- ĐỒNG BỘ TIMING ARTIFACT ID ---
        if a_type == ArtifactType.TIMING:
            self.project_service.current_project.state.timing_status = "READY"
            if hasattr(self.project_service.current_project.state, 'timing') and self.project_service.current_project.state.timing:
                self.project_service.current_project.state.timing.timing_artifact_id = artifact.artifact_id
        elif a_type == ArtifactType.DRAFT:
            self.project_service.current_project.state.timing_status = "READY"
            self.project_service.current_project.state.text_status = "DRAFT"
            if hasattr(self.project_service.current_project.state, 'timing') and self.project_service.current_project.state.timing:
                self.project_service.current_project.state.timing.timing_artifact_id = artifact.artifact_id
        elif a_type in (ArtifactType.SUBTITLE, ArtifactType.TRANSLATION):
            self.project_service.current_project.state.timing_status = "READY"
            self.project_service.current_project.state.text_status = "READY"

        if mark_dirty:
            self.project_service.mark_dirty()
        self.append_log(f"📦 [PROJECT] Đã lưu Artifact {a_type.name}: {os.path.basename(path)}")
        self._emit_debug_event("artifact_sync", "artifact registration completed")
        return artifact

if __name__ == "__main__":
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    
    app = QApplication(sys.argv)
    from ui.theme import Theme
    app.setStyleSheet(Theme.get_global_stylesheet())
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
