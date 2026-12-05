"""Subtitle Final Review Page (Tab ID 10 / Stack Index 6).

Implements Subtitle Final Review V1.1:
- Hosts the SINGLE shared `video_stack` inside `self.review_player_host` (no second player!).
- Dedicated Preview Time transport slider & readouts (never confused with Source Time).
- Mode A (Selected Subtitles with adaptive padding 1–5s) & Mode B (Full Timeline Audit 50s/60s/2s).
- Paginated QC table (20 rows/page) for smooth handling of 801–5,000+ subtitles.
- Compact Quick Edit (Text + Source Start/End) and Add Missing Speech (Source Time) routed
  strictly through MainWindow's GlobalUndoManager adapter without mutating Workspace focus/playhead.
- Explicit user-only Approval + 6 QC statuses + independent metrics (Approved % & Coverage %).
"""

from __future__ import annotations

import copy
import math
from typing import Callable, Optional, Sequence
import uuid

from PySide6.QtCore import QEvent, QItemSelectionModel, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QDialog,
    QRadioButton,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.review.playlist_controller import PlaylistState, ReviewPlaylistController
from core.review.preview_playlist import PreviewBlock, VirtualPreviewPlaylist, build_playlist_from_blocks
from core.review.preview_range_planner import (
    DEFAULT_PADDING_BUDGET_MS,
    MAX_PADDING_BUDGET_MS,
    MIN_PADDING_BUDGET_MS,
    build_selected_mode_playlists,
    build_timeline_audit_turns,
    find_turn_index_by_core_time,
    find_uncovered_gaps,
    parse_time_to_ms,
    segment_stable_id,
)
from core.review.review_export_planner import (
    MIN_GAP_AUDIT_MS,
    build_gap_audit_scope,
    build_audio_audit_scope,
    plan_smart_review_export,
)
from core.review.review_state import (
    ISSUE_TAG_EXTRA_SUB,
    ISSUE_TAG_MISSING_SPEECH,
    ISSUE_TAG_STYLE_ERROR,
    ISSUE_TAG_WRONG_TEXT,
    ISSUE_TAG_WRONG_TIMING,
    GapMarker,
    GapScopeItem,
    ModeACursor,
    ModeCCursor,
    PersistedReviewSession,
    ReviewMetrics,
    ReviewSessionState,
    ReviewStatus,
    uncovered_subranges,
)
from ui.player.review_timeline import ReviewMiniTimeline
from ui.theme import Theme
from ui.widgets.icons import get_icon

PAGE_SIZE_DEFAULT = 20

_STATUS_LABELS: dict[str, tuple[str, str]] = {
    ReviewStatus.PENDING: ("Chưa duyệt", "#94A3B8"),
    ReviewStatus.PREVIEWED: ("Đã xem thử", "#38BDF8"),
    ReviewStatus.APPROVED: ("Đạt ✓", "#4ADE80"),
    ReviewStatus.MISSING_SPEECH: ("Thiếu thoại", "#F87171"),
    ReviewStatus.NEEDS_FIX: ("Cần sửa", "#FB7185"),
    ReviewStatus.RECHECK: ("Cần duyệt lại", "#FBBF24"),
}


def ms_to_srt_str(ms: int) -> str:
    ms = max(0, int(ms))
    s, rem = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


def format_mmss(ms: int) -> str:
    ms = max(0, int(ms))
    s, rem = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class _ReviewNoticeLabel(QLabel):
    """One-line notice that never grows the shared player pane; full text on hover."""

    def __init__(self):
        super().__init__("")
        self._full_notice = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(28)

    def setText(self, text):
        self._full_notice = str(text or "")
        self.setToolTip(self._full_notice)
        self._refresh_elision()

    def _refresh_elision(self):
        available = max(0, self.contentsRect().width() - 20)
        super().setText(self.fontMetrics().elidedText(
            self._full_notice, Qt.TextElideMode.ElideRight, available
        ))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_elision()


class _ReviewTableWidget(QTableWidget):
    """QC table supporting multi-select preservation on right-click and page-scoped Ctrl+A."""

    right_click_unselected_row = Signal(int)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            idx = self.indexAt(pos)
            if not idx.isValid():
                event.accept()
                return
            row = idx.row()
            sm = self.selectionModel()
            if sm is not None and sm.isRowSelected(row, self.rootIndex()):
                # Preserve existing multi-row (and off-page) selection when right-clicking inside group
                sm.setCurrentIndex(self.model().index(row, 0), QItemSelectionModel.NoUpdate)
                event.accept()
                return
            if sm is not None:
                self.right_click_unselected_row.emit(row)
                sm.setCurrentIndex(
                    self.model().index(row, 0),
                    QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows,
                )
            event.accept()
            return
        super().mousePressEvent(event)

    def selectAll(self) -> None:
        sm = self.selectionModel()
        if sm is None or self.rowCount() <= 0:
            return
        for row in range(self.rowCount()):
            sm.select(self.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)


class SubtitleReviewPage(QWidget):
    """Master page for Subtitle Final Review V1.4 (Batch QC · Persistent Session · Shared Player)."""

    _DEFAULT_EMPTY_MESSAGE = (
        "Chưa có phiên Rà soát.\n"
        "Hãy chọn một hoặc nhiều câu ở Video Workspace, rồi bấm chuột phải → "
        "'Gửi ... sang Rà soát phụ đề' hoặc bấm nút 'Rà soát'."
    )

    open_in_studio_requested = Signal(str)  # segment_id (ONLY when user explicitly clicks)
    open_workspace_requested = Signal()  # empty-state navigation back to Studio Workspace
    start_mode_b_requested = Signal()  # explicit start Mode B timeline audit
    end_review_session_requested = Signal()  # explicit release player lease back to Workspace
    review_completion_requested = Signal()  # explicit QC completion, never a navigation side effect
    export_selected_requested = Signal(list)  # selected segment_ids for Review Audio+SRT+Gap export
    edit_segment_requested = Signal(str, str, int, int)  # (segment_id, new_text, new_start_ms, new_end_ms)
    add_missing_speech_requested = Signal(int, int, str)  # (source_start_ms, source_end_ms, text)
    review_state_changed = Signal()
    retry_save_requested = Signal()

    def __init__(
        self,
        *,
        playlist_controller: Optional[ReviewPlaylistController] = None,
        hash_provider: Optional[Callable[[dict], tuple[str, str, str]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("page_subtitle_review")
        self._playlist_controller = playlist_controller
        self._hash_provider = hash_provider

        self._session_active: bool = False
        self._session_id: str = ""
        self._active_session_epoch: int = 0
        self._last_granted_epoch: int = 0
        self._deactivated_epoch: int = 0
        self._restoring_session: bool = False
        self._corrupt_banner_msg: Optional[str] = None
        self._save_error_msg: Optional[str] = None
        self._segments: list[dict] = []
        self._seg_by_id: dict[str, tuple[int, dict]] = {}
        self._duration_ms: int = 0
        self._selected_snapshot_ids: list[str] = []
        self._mode_a_preview_key = None
        self._mode_a_preview_segments: list[dict] = []
        self._batch_selected_ids: list[str] = []
        self._current_page_ids: list[str] = []
        self._extra_ranges: list[tuple[int, int]] = []
        self._review_state: ReviewSessionState = ReviewSessionState()

        self._mode: str = "selected"  # "selected" (Mode A) | "timeline_audit" (Mode B) | "gap_audit" (Mode C)
        self._previous_sub_mode: str = "selected"
        self._queue_view: str = "pending"  # "pending" | "approved"
        self._turns: list[VirtualPreviewPlaylist] = []
        self._turn_index: int = 0
        self._active_filter: str = "ALL"
        self._page_size: int = PAGE_SIZE_DEFAULT
        self._current_page: int = 0
        self._filtered_ids: list[str] = []
        self._active_segment_id: Optional[str] = None
        self._playing_segment_id: Optional[str] = None
        self._loaded_focus_note: str = ""
        self._note_dirty_by_user: bool = False
        self._syncing_table_selection: bool = False
        self._was_playing_before_slider_drag: bool = False

        # Mode C (Gap Audit & Mark-and-Lock) runtime state
        self._gap_scope_target_ids: list[str] = []
        self._active_gap_id: Optional[str] = None
        self._active_marker_id: Optional[str] = None
        self._mark_state: str = "IDLE"  # "IDLE" | "MARKING"
        self._marking_gap_id: Optional[str] = None
        self._marking_start_ms: Optional[int] = None
        self._syncing_gap_table: bool = False
        self._syncing_marker_table: bool = False

        self._cursor_save_timer = QTimer(self)
        self._cursor_save_timer.setSingleShot(True)
        self._cursor_save_timer.setInterval(1500)
        self._cursor_save_timer.timeout.connect(self._on_cursor_debounce_flush)

        self._init_ui()
        if self._playlist_controller is not None:
            self.bind_playlist_controller(self._playlist_controller)
        self.enter_empty_state(clear_playlist=False)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # Corrupt sidecar / Save error non-blocking warning banner
        self.corrupt_banner = QFrame()
        self.corrupt_banner.setObjectName("review_corrupt_banner")
        self.corrupt_banner.setStyleSheet(
            "QFrame#review_corrupt_banner { background-color: rgba(127, 29, 29, 0.85); "
            "border: 1px solid #EF4444; border-radius: 6px; }"
        )
        cb_layout = QHBoxLayout(self.corrupt_banner)
        cb_layout.setContentsMargins(10, 5, 10, 5)
        cb_layout.setSpacing(8)
        self.lbl_corrupt_error = QLabel("")
        self.lbl_corrupt_error.setStyleSheet("color: #FEE2E2; font-size: 11px; border: none; background: transparent;")
        cb_layout.addWidget(self.lbl_corrupt_error, stretch=1)
        self.btn_retry_save_sidecar = QPushButton("Thử lưu lại")
        self.btn_retry_save_sidecar.setObjectName("btn_review_retry_save")
        self.btn_retry_save_sidecar.setStyleSheet(
            "QPushButton { background: #DC2626; color: #FFFFFF; border: 1px solid #FCA5A5; "
            "border-radius: 5px; padding: 3px 10px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: #EF4444; }"
        )
        self.btn_retry_save_sidecar.clicked.connect(self.retry_save_requested.emit)
        self.btn_retry_save_sidecar.hide()
        cb_layout.addWidget(self.btn_retry_save_sidecar)
        self.corrupt_banner.hide()
        root.addWidget(self.corrupt_banner)

        # 1. Top Control & Progress Bar (2 compact rows so controls never clip at 1366px)
        top_bar = QFrame()
        top_bar.setObjectName("review_top_bar")
        top_bar.setStyleSheet(
            f"QFrame#review_top_bar {{ background-color: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        top_layout = QVBoxLayout(top_bar)
        top_layout.setContentsMargins(10, 6, 10, 6)
        top_layout.setSpacing(6)

        top_row_1 = QHBoxLayout()
        top_row_1.setContentsMargins(0, 0, 0, 0)
        top_row_1.setSpacing(8)

        self.combo_mode = QComboBox()
        self.combo_mode.setObjectName("combo_review_mode")
        self.combo_mode.addItem("Chế độ A — Câu đã chọn", "selected")
        self.combo_mode.addItem("Chế độ B — Nghiệm thu timeline", "timeline_audit")
        self.combo_mode.addItem("Chế độ C — Nghiệm thu audio", "gap_audit")
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)
        top_row_1.addWidget(self.combo_mode)

        lbl_pad = QLabel("Ngữ cảnh:")
        lbl_pad.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-size: 11px; border: none;")
        top_row_1.addWidget(lbl_pad)

        self.spin_padding_ms = QSpinBox()
        self.spin_padding_ms.setObjectName("spin_review_padding_ms")
        self.spin_padding_ms.setRange(MIN_PADDING_BUDGET_MS, MAX_PADDING_BUDGET_MS)
        self.spin_padding_ms.setSingleStep(500)
        self.spin_padding_ms.setValue(DEFAULT_PADDING_BUDGET_MS)
        self.spin_padding_ms.setSuffix(" ms")
        # Leave ample room for Obsidian Liquid QSpinBox padding-right: 28px + up/down arrows
        self.spin_padding_ms.setMinimumWidth(132)
        self.spin_padding_ms.valueChanged.connect(self._on_padding_budget_changed)
        top_row_1.addWidget(self.spin_padding_ms)

        self.combo_gaps = QComboBox()
        self.combo_gaps.setObjectName("combo_review_gaps")
        self.combo_gaps.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_gaps.setMinimumWidth(210)
        self.combo_gaps.addItem("Khoảng trống (Gap)...", None)
        self.combo_gaps.activated.connect(self._on_gap_selected)
        top_row_1.addWidget(self.combo_gaps)
        top_row_1.addStretch()

        self.btn_end_review_session = QPushButton("Kết thúc rà soát / Trả player")
        self.btn_end_review_session.setObjectName("btn_review_end_session")
        self.btn_end_review_session.setProperty("variant", "secondary")
        self.btn_end_review_session.setToolTip(
            "Kết thúc phiên rà soát và trả quyền điều khiển Video Player về Video Workspace."
        )
        self.btn_end_review_session.clicked.connect(self.end_review_session_requested.emit)
        top_row_1.addWidget(self.btn_end_review_session)
        top_layout.addLayout(top_row_1)

        top_row_2 = QHBoxLayout()
        top_row_2.setContentsMargins(0, 0, 0, 0)
        top_row_2.setSpacing(8)

        # Turn Navigation (explicit zero-padding style so ◀/▶ never crush under global QPushButton padding)
        turn_nav_btn_style = (
            f"QPushButton {{ background-color: {Theme.SURFACE_SOFT}; color: {Theme.TEXT_PRIMARY}; "
            f"border: 1px solid {Theme.BORDER_MUTED}; border-radius: 6px; padding: 0px; "
            f"font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ border-color: {Theme.ACCENT}; background-color: {Theme.SURFACE_ELEVATED}; }}"
            f"QPushButton:pressed {{ background-color: {Theme.SURFACE}; }}"
            f"QPushButton:focus {{ border-color: {Theme.ACCENT}; }}"
            f"QPushButton:disabled {{ background-color: {Theme.SURFACE}; color: {Theme.TEXT_MUTED}; "
            f"border: 1px solid {Theme.BORDER}; }}"
        )

        self.btn_prev_turn = QPushButton("◀")
        self.btn_prev_turn.setObjectName("btn_review_prev_turn")
        self.btn_prev_turn.setToolTip("Đợt trước")
        self.btn_prev_turn.setFixedSize(36, 32)
        self.btn_prev_turn.setStyleSheet(turn_nav_btn_style)
        self.btn_prev_turn.clicked.connect(self._on_prev_turn)
        top_row_2.addWidget(self.btn_prev_turn)

        self.lbl_turn_info = QLabel("Đợt 1 / 1")
        self.lbl_turn_info.setObjectName("lbl_review_turn_info")
        self.lbl_turn_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_turn_info.setMinimumWidth(68)
        self.lbl_turn_info.setStyleSheet(f"color: {Theme.CYAN}; font-weight: 600; font-size: 11px; border: none;")
        top_row_2.addWidget(self.lbl_turn_info)

        self.btn_next_turn = QPushButton("▶")
        self.btn_next_turn.setObjectName("btn_review_next_turn")
        self.btn_next_turn.setToolTip("Đợt tiếp theo")
        self.btn_next_turn.setFixedSize(36, 32)
        self.btn_next_turn.setStyleSheet(turn_nav_btn_style)
        self.btn_next_turn.clicked.connect(self._on_next_turn)
        top_row_2.addWidget(self.btn_next_turn)

        self.btn_confirm_turn_range = QPushButton("✓ Xác nhận đợt đã nghe")
        self.btn_confirm_turn_range.setObjectName("btn_confirm_turn_range")
        self.btn_confirm_turn_range.setProperty("variant", "secondary")
        self.btn_confirm_turn_range.clicked.connect(self._on_confirm_turn_range_clicked)
        top_row_2.addWidget(self.btn_confirm_turn_range)

        self.btn_expand_context = QPushButton("+ Mở rộng ngữ cảnh")
        self.btn_expand_context.setObjectName("btn_review_expand_context")
        self.btn_expand_context.setProperty("variant", "secondary")
        self.btn_expand_context.clicked.connect(self._on_expand_context_clicked)
        top_row_2.addWidget(self.btn_expand_context)

        top_row_2.addStretch()

        # Two independent progress readouts
        self.lbl_approved_progress = QLabel("Duyệt câu: N/A")
        self.lbl_approved_progress.setObjectName("lbl_review_approved_progress")
        self.lbl_approved_progress.setStyleSheet("color: #4ADE80; font-weight: 600; font-size: 11px; border: none;")
        top_row_2.addWidget(self.lbl_approved_progress)

        self.lbl_coverage_progress = QLabel("Phủ timeline: N/A")
        self.lbl_coverage_progress.setObjectName("lbl_review_coverage_progress")
        self.lbl_coverage_progress.setStyleSheet("color: #38BDF8; font-weight: 600; font-size: 11px; border: none;")
        top_row_2.addWidget(self.lbl_coverage_progress)
        top_layout.addLayout(top_row_2)

        root.addWidget(top_bar)

        # 2. Main Split Area: Left Shared Player Host + Preview Transport | Right QC Table + Quick Edit
        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)

        # --- LEFT PANE: Shared Player Host + Dedicated Preview Transport ---
        left_pane = QWidget()
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # Persistent zero-margin host for the single shared `video_stack`
        self.review_player_host = QWidget()
        self.review_player_host.setObjectName("review_player_host")
        self.review_player_host.setMinimumSize(320, 220)
        host_layout = QVBoxLayout(self.review_player_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)

        self.empty_player_placeholder = QFrame()
        self.empty_player_placeholder.setObjectName("review_empty_placeholder")
        self.empty_player_placeholder.setStyleSheet(
            f"QFrame#review_empty_placeholder {{ background-color: #0B0D12; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        ep_layout = QVBoxLayout(self.empty_player_placeholder)
        ep_layout.setContentsMargins(20, 20, 20, 20)
        ep_layout.setSpacing(12)
        ep_layout.addStretch()
        self.lbl_empty_state_msg = QLabel(
            "Chưa có phiên Rà soát.\n"
            "Hãy chọn một hoặc nhiều câu ở Video Workspace, rồi bấm chuột phải → "
            "'Gửi ... sang Rà soát phụ đề' hoặc bấm nút 'Rà soát'."
        )
        self.lbl_empty_state_msg.setObjectName("lbl_review_empty_state_msg")
        self.lbl_empty_state_msg.setWordWrap(True)
        self.lbl_empty_state_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty_state_msg.setStyleSheet(
            "color: #CBD5E1; font-size: 13px; background: transparent; border: none;"
        )
        ep_layout.addWidget(self.lbl_empty_state_msg)
        self.btn_open_workspace = QPushButton("Mở Video Workspace")
        self.btn_open_workspace.setObjectName("btn_review_open_workspace")
        self.btn_open_workspace.setProperty("variant", "primary")
        self.btn_open_workspace.clicked.connect(self.open_workspace_requested.emit)
        ep_layout.addWidget(self.btn_open_workspace, alignment=Qt.AlignmentFlag.AlignCenter)

        self.btn_start_mode_b = QPushButton("Bắt đầu nghiệm thu toàn timeline (Chế độ B)")
        self.btn_start_mode_b.setObjectName("btn_review_start_mode_b")
        self.btn_start_mode_b.setProperty("variant", "secondary")
        self.btn_start_mode_b.clicked.connect(self.start_mode_b_requested.emit)
        ep_layout.addWidget(self.btn_start_mode_b, alignment=Qt.AlignmentFlag.AlignCenter)
        ep_layout.addStretch()
        host_layout.addWidget(self.empty_player_placeholder)

        left_layout.addWidget(self.review_player_host, stretch=1)

        # Boundary / Seek warning strip
        self.lbl_review_notice = _ReviewNoticeLabel()
        self.lbl_review_notice.setObjectName("lbl_review_notice")
        self.lbl_review_notice.setStyleSheet(
            "color: #FBBF24; background: rgba(245, 158, 11, 0.14); border: 1px solid #F59E0B; "
            "border-radius: 5px; padding: 3px 8px; font-size: 11px;"
        )
        self.lbl_review_notice.hide()
        # Reserve a stable height and ignore the length of warning text in splitter sizing.
        notice_slot = QWidget()
        notice_slot.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        notice_slot.setFixedHeight(28)
        notice_layout = QVBoxLayout(notice_slot)
        notice_layout.setContentsMargins(0, 0, 0, 0)
        notice_layout.setSpacing(0)
        notice_layout.addWidget(self.lbl_review_notice)
        left_layout.addWidget(notice_slot)

        # Dedicated Preview Time Transport Bar (completely decoupled from Workspace source slider)
        transport = QFrame()
        transport.setObjectName("review_preview_transport")
        transport.setStyleSheet(
            f"QFrame#review_preview_transport {{ background: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        t_layout = QVBoxLayout(transport)
        t_layout.setContentsMargins(8, 6, 8, 6)
        t_layout.setSpacing(4)

        row_slider = QHBoxLayout()
        row_slider.setSpacing(8)
        self.btn_play_pause = QPushButton()
        self.btn_play_pause.setObjectName("btn_review_play_pause")
        self.btn_play_pause.setIcon(get_icon("play", "#FFFFFF", 15))
        self.btn_play_pause.setIconSize(QSize(15, 15))
        self.btn_play_pause.setFixedSize(32, 30)
        self.btn_play_pause.setToolTip("Phát / Tạm dừng playlist ảo (Space)")
        self.btn_play_pause.clicked.connect(self._on_play_pause_clicked)
        row_slider.addWidget(self.btn_play_pause)

        self.btn_replay_block = QPushButton("↺ Nghe lại")
        self.btn_replay_block.setObjectName("btn_review_replay_block")
        self.btn_replay_block.setProperty("variant", "secondary")
        self.btn_replay_block.clicked.connect(self._on_replay_block_clicked)
        row_slider.addWidget(self.btn_replay_block)

        self.btn_retry_seek = QPushButton("Thử seek lại")
        self.btn_retry_seek.setObjectName("btn_review_retry_seek")
        self.btn_retry_seek.setProperty("variant", "secondary")
        self.btn_retry_seek.clicked.connect(self._on_retry_seek_clicked)
        self.btn_retry_seek.hide()
        row_slider.addWidget(self.btn_retry_seek)

        self.slider_preview = QSlider(Qt.Horizontal)
        self.slider_preview.setObjectName("slider_review_preview")
        self.slider_preview.setRange(0, 0)
        self.slider_preview.sliderPressed.connect(self._on_preview_slider_pressed)
        self.slider_preview.sliderMoved.connect(self._on_preview_slider_moved)
        self.slider_preview.sliderReleased.connect(self._on_preview_slider_released)
        row_slider.addWidget(self.slider_preview, stretch=1)
        t_layout.addLayout(row_slider)

        row_times = QHBoxLayout()
        self.lbl_preview_time = QLabel("Preview: 00:00 / 00:00")
        self.lbl_preview_time.setObjectName("lbl_review_preview_time")
        self.lbl_preview_time.setFont(Theme.mono_font(8))
        self.lbl_preview_time.setStyleSheet(f"color: {Theme.CYAN}; border: none;")
        row_times.addWidget(self.lbl_preview_time)

        row_times.addStretch()

        self.lbl_source_time = QLabel("Source: 00:00:00,000")
        self.lbl_source_time.setObjectName("lbl_review_source_time")
        self.lbl_source_time.setFont(Theme.mono_font(8))
        self.lbl_source_time.setStyleSheet("color: #CBD5E1; border: none;")
        row_times.addWidget(self.lbl_source_time)
        t_layout.addLayout(row_times)

        left_layout.addWidget(transport)
        self.main_splitter.addWidget(left_pane)

        # --- RIGHT PANE: Stacked Mode A/B Queue Panel | Mode C Gap Audit Panel ---
        right_pane = QWidget()
        right_outer_layout = QVBoxLayout(right_pane)
        right_outer_layout.setContentsMargins(0, 0, 0, 0)
        right_outer_layout.setSpacing(0)

        self.right_stack = QStackedWidget()
        self.right_stack.setObjectName("review_right_stack")

        self.panel_sub_review = QWidget()
        self.panel_sub_review.setObjectName("panel_review_sub_queue")
        right_layout = QVBoxLayout(self.panel_sub_review)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)

        # Pending Queue tabs (V1.5): Đang rà soát (N) | Đã trả về Workspace (M) | Mode C
        queue_tab_row = QHBoxLayout()
        queue_tab_row.setContentsMargins(0, 0, 0, 0)
        queue_tab_row.setSpacing(6)
        queue_tab_style = (
            f"QPushButton {{ background: {Theme.SURFACE_ELEVATED}; color: #CBD5E1; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600; }}"
            "QPushButton:checked { background: rgba(56, 189, 248, 0.20); color: #38BDF8; border-color: #38BDF8; }"
            "QPushButton:disabled { color: #64748B; }"
        )
        self.btn_queue_pending = QPushButton("Đang rà soát (0)")
        self.btn_queue_pending.setObjectName("btn_review_queue_pending")
        self.btn_queue_pending.setCheckable(True)
        self.btn_queue_pending.setChecked(True)
        self.btn_queue_pending.setStyleSheet(queue_tab_style)
        self.btn_queue_pending.clicked.connect(lambda: self._set_queue_view("pending"))
        queue_tab_row.addWidget(self.btn_queue_pending)

        self.btn_queue_approved = QPushButton("Đã trả về Workspace (0)")
        self.btn_queue_approved.setObjectName("btn_review_queue_approved")
        self.btn_queue_approved.setCheckable(True)
        self.btn_queue_approved.setChecked(False)
        self.btn_queue_approved.setStyleSheet(queue_tab_style)
        self.btn_queue_approved.clicked.connect(lambda: self._set_queue_view("approved"))
        queue_tab_row.addWidget(self.btn_queue_approved)

        self.btn_requeue_approved = QPushButton("↩ Đưa lại rà soát")
        self.btn_requeue_approved.setObjectName("btn_review_requeue_approved")
        self.btn_requeue_approved.setProperty("variant", "secondary")
        self.btn_requeue_approved.clicked.connect(self._on_requeue_approved_clicked)
        self.btn_requeue_approved.hide()
        queue_tab_row.addWidget(self.btn_requeue_approved)

        queue_tab_row.addStretch()

        self.btn_open_mode_c = QPushButton("Nghiệm thu audio Chế độ C")
        self.btn_open_mode_c.setObjectName("btn_review_open_mode_c")
        self.btn_open_mode_c.setStyleSheet(
            "QPushButton { background: rgba(250, 204, 21, 0.14); color: #FACC15; "
            "border: 1px solid #EAB308; border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(250, 204, 21, 0.24); }"
            "QPushButton:disabled { background: #1E293B; color: #64748B; border-color: #334155; }"
        )
        self.btn_open_mode_c.clicked.connect(self._choose_audio_audit_scope)
        queue_tab_row.addWidget(self.btn_open_mode_c)
        right_layout.addLayout(queue_tab_row)

        # Filter bar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        self._filter_buttons: dict[str, QPushButton] = {}
        filter_specs = [
            ("ALL", "Tất cả"),
            ("UNREVIEWED", "Chưa duyệt"),
            (ISSUE_TAG_MISSING_SPEECH, "Thiếu thoại"),
            (ISSUE_TAG_WRONG_TEXT, "Sai nội dung"),
            (ISSUE_TAG_WRONG_TIMING, "Sai timing"),
            (ISSUE_TAG_EXTRA_SUB, "Thừa sub"),
            (ReviewStatus.RECHECK, "Cần duyệt lại"),
            (ISSUE_TAG_STYLE_ERROR, "Lỗi style (cũ)"),
        ]
        for key, label in filter_specs:
            btn = QPushButton(label)
            btn.setObjectName(f"btn_review_filter_{key.lower()}")
            btn.setCheckable(True)
            btn.setChecked(key == "ALL")
            btn.setStyleSheet(
                f"QPushButton {{ background: {Theme.SURFACE_ELEVATED}; color: #CBD5E1; "
                f"border: 1px solid {Theme.BORDER}; border-radius: 6px; padding: 2px 7px; font-size: 11px; }}"
                f"QPushButton:checked {{ background: rgba(56, 189, 248, 0.18); color: #38BDF8; border-color: #38BDF8; }}"
            )
            btn.clicked.connect(lambda _c=False, k=key: self.set_filter(k))
            self._filter_buttons[key] = btn
            filter_row.addWidget(btn)
        filter_row.addStretch()
        right_layout.addLayout(filter_row)

        # Paginated QC Table (max 20 rows rendered per page, ExtendedSelection for Ctrl/Shift batch export)
        self.table = _ReviewTableWidget(0, 4)
        self.table.setObjectName("review_qc_table")
        self.table.setHorizontalHeaderLabels(["#", "Source Time", "Nội dung", "Trạng thái QC"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.right_click_unselected_row.connect(self._on_table_right_click_unselected_row)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.currentCellChanged.connect(self._on_table_current_cell_changed)
        self.table.cellDoubleClicked.connect(self._on_table_double_clicked)
        right_layout.addWidget(self.table, stretch=1)

        # Batch Selection & Single Smart Review Export Bar (T27-T35)
        batch_row = QHBoxLayout()
        batch_row.setContentsMargins(0, 0, 0, 0)
        batch_row.setSpacing(6)
        self.lbl_batch_selection = QLabel("Đã chọn 0 câu")
        self.lbl_batch_selection.setObjectName("lbl_review_batch_selection")
        self.lbl_batch_selection.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        batch_row.addWidget(self.lbl_batch_selection)

        self.btn_select_filtered = QPushButton("Chọn tất cả lọc")
        self.btn_select_filtered.setObjectName("btn_review_select_filtered")
        self.btn_select_filtered.setProperty("variant", "secondary")
        self.btn_select_filtered.clicked.connect(self.select_all_filtered)
        batch_row.addWidget(self.btn_select_filtered)

        self.btn_clear_selection = QPushButton("Bỏ chọn tất cả")
        self.btn_clear_selection.setObjectName("btn_review_clear_selection")
        self.btn_clear_selection.setProperty("variant", "secondary")
        self.btn_clear_selection.clicked.connect(self.clear_batch_selection)
        batch_row.addWidget(self.btn_clear_selection)

        batch_row.addStretch()
        self.btn_export_review = QPushButton("Xuất Review (0 sub + 0 vùng C)")
        self.btn_export_review.setObjectName("btn_review_export_selected")
        self.btn_export_review.setIcon(get_icon("download", "#F8FAFC", 14))
        self.btn_export_review.setIconSize(QSize(14, 14))
        self.btn_export_review.setToolTip(
            "Xuất Review thông minh: chỉ xuất câu lỗi và đoạn gap đã gắn cờ lỗi."
        )
        self.btn_export_review.setStyleSheet(
            "QPushButton { background: #0284C7; color: #FFFFFF; border: 1px solid #38BDF8; "
            "border-radius: 6px; padding: 5px 12px; font-weight: 600; font-size: 11px; }"
            "QPushButton:hover { background: #0EA5E9; border-color: #7DD3FC; }"
            "QPushButton:pressed { background: #0369A1; }"
            "QPushButton:disabled { background: #1E293B; color: #CBD5E1; border: 1px solid #475569; }"
        )
        self.btn_export_review.clicked.connect(self._on_export_selected_clicked)
        batch_row.addWidget(self.btn_export_review)
        right_layout.addLayout(batch_row)

        # Pagination controls
        page_row = QHBoxLayout()
        self.btn_page_prev = QPushButton("◀ Trước")
        self.btn_page_prev.setObjectName("btn_review_page_prev")
        self.btn_page_prev.setProperty("variant", "secondary")
        self.btn_page_prev.clicked.connect(self.prev_page)
        page_row.addWidget(self.btn_page_prev)

        self.lbl_page_info = QLabel("Trang 1 / 1 (0 câu)")
        self.lbl_page_info.setObjectName("lbl_review_page_info")
        self.lbl_page_info.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-size: 11px;")
        page_row.addWidget(self.lbl_page_info)

        self.btn_page_next = QPushButton("Sau ▶")
        self.btn_page_next.setObjectName("btn_review_page_next")
        self.btn_page_next.setProperty("variant", "secondary")
        self.btn_page_next.clicked.connect(self.next_page)
        page_row.addWidget(self.btn_page_next)
        page_row.addStretch()
        right_layout.addLayout(page_row)

        # Compact Quick Edit + QC Action Panel
        edit_frame = QFrame()
        edit_frame.setObjectName("review_quick_edit_frame")
        edit_frame.setStyleSheet(
            f"QFrame#review_quick_edit_frame {{ background: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        ef_layout = QVBoxLayout(edit_frame)
        ef_layout.setContentsMargins(8, 6, 8, 6)
        ef_layout.setSpacing(5)

        self.lbl_quick_edit_focus = QLabel("Focus sửa nhanh / QC: --")
        self.lbl_quick_edit_focus.setObjectName("lbl_review_quick_edit_focus")
        self.lbl_quick_edit_focus.setStyleSheet("color: #38BDF8; font-size: 11px; border: none;")
        ef_layout.addWidget(self.lbl_quick_edit_focus)

        time_row = QHBoxLayout()
        time_row.setSpacing(6)
        lbl_s = QLabel("Source Start:")
        lbl_s.setStyleSheet("color: #CBD5E1; font-size: 11px; border: none;")
        self.edit_start = QLineEdit()
        self.edit_start.setObjectName("review_edit_start")
        self.edit_start.setPlaceholderText("00:00:00,000")
        self.edit_start.setFixedWidth(110)

        lbl_e = QLabel("End:")
        lbl_e.setStyleSheet("color: #CBD5E1; font-size: 11px; border: none;")
        self.edit_end = QLineEdit()
        self.edit_end.setObjectName("review_edit_end")
        self.edit_end.setPlaceholderText("00:00:02,000")
        self.edit_end.setFixedWidth(110)

        self.btn_apply_edit = QPushButton("Lưu sửa")
        self.btn_apply_edit.setObjectName("btn_review_apply_edit")
        self.btn_apply_edit.setProperty("variant", "primary")
        self.btn_apply_edit.clicked.connect(self._on_apply_quick_edit)

        self.btn_add_missing = QPushButton("➕ Thêm thoại thiếu")
        self.btn_add_missing.setObjectName("btn_review_add_missing")
        self.btn_add_missing.setProperty("variant", "secondary")
        self.btn_add_missing.clicked.connect(self._on_add_missing_speech_clicked)

        self.btn_open_studio = QPushButton("↗ Mở ở Studio")
        self.btn_open_studio.setObjectName("btn_review_open_studio")
        self.btn_open_studio.setProperty("variant", "secondary")
        self.btn_open_studio.clicked.connect(self._on_open_in_studio_clicked)

        time_row.addWidget(lbl_s)
        time_row.addWidget(self.edit_start)
        time_row.addWidget(lbl_e)
        time_row.addWidget(self.edit_end)
        time_row.addWidget(self.btn_apply_edit)
        time_row.addWidget(self.btn_add_missing)
        time_row.addStretch()
        time_row.addWidget(self.btn_open_studio)
        ef_layout.addLayout(time_row)

        self.edit_text = QPlainTextEdit()
        self.edit_text.setObjectName("review_edit_text")
        self.edit_text.setPlaceholderText("Chỉnh sửa nhanh nội dung câu phụ đề đang chọn...")
        self.edit_text.setMaximumHeight(56)
        ef_layout.addWidget(self.edit_text)

        qc_row = QHBoxLayout()
        qc_row.setSpacing(6)
        self.btn_approve = QPushButton("✓ Đạt")
        self.btn_approve.setObjectName("btn_review_approve")
        self.btn_approve.setStyleSheet(
            "QPushButton { background: rgba(34, 197, 94, 0.22); color: #4ADE80; "
            "border: 1px solid #22C55E; border-radius: 6px; padding: 4px 10px; font-weight: 600; }"
            "QPushButton:disabled { background: #1E293B; color: #64748B; border: 1px solid #334155; }"
        )
        self.btn_approve.clicked.connect(self._on_approve_clicked)

        self.btn_flag_missing = QPushButton("⚠ Thiếu thoại")
        self.btn_flag_missing.setObjectName("btn_review_flag_missing")
        self.btn_flag_missing.setProperty("variant", "secondary")
        self.btn_flag_missing.clicked.connect(
            lambda: self._on_flag_issue_clicked(ReviewStatus.MISSING_SPEECH, ISSUE_TAG_MISSING_SPEECH)
        )

        self.btn_flag_text = QPushButton("✎ Sai chữ")
        self.btn_flag_text.setObjectName("btn_review_flag_text")
        self.btn_flag_text.setProperty("variant", "secondary")
        self.btn_flag_text.clicked.connect(
            lambda: self._on_flag_issue_clicked(ReviewStatus.NEEDS_FIX, ISSUE_TAG_WRONG_TEXT)
        )

        self.btn_flag_timing = QPushButton("⏱ Sai timing")
        self.btn_flag_timing.setObjectName("btn_review_flag_timing")
        self.btn_flag_timing.setProperty("variant", "secondary")
        self.btn_flag_timing.clicked.connect(
            lambda: self._on_flag_issue_clicked(ReviewStatus.NEEDS_FIX, ISSUE_TAG_WRONG_TIMING)
        )

        self.btn_flag_extra_sub = QPushButton("✕ Thừa sub / Không có thoại")
        self.btn_flag_extra_sub.setObjectName("btn_review_flag_extra_sub")
        self.btn_flag_extra_sub.setStyleSheet(
            "QPushButton { background: rgba(239, 68, 68, 0.14); color: #FCA5A5; "
            "border: 1px solid #EF4444; border-radius: 6px; padding: 4px 10px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(239, 68, 68, 0.24); }"
            "QPushButton:disabled { background: #1E293B; color: #64748B; border: 1px solid #334155; }"
        )
        self.btn_flag_extra_sub.clicked.connect(
            lambda: self._on_flag_issue_clicked(ReviewStatus.NEEDS_FIX, ISSUE_TAG_EXTRA_SUB)
        )

        self.btn_qc_more = QPushButton("QC khác")
        self.btn_qc_more.setObjectName("btn_review_qc_more")
        self.btn_qc_more.setProperty("variant", "secondary")
        self._qc_more_menu = QMenu(self.btn_qc_more)
        self.act_qc_style_legacy = self._qc_more_menu.addAction("🎨 Lỗi style (cũ)")
        self.act_qc_style_legacy.triggered.connect(
            lambda: self._on_flag_issue_clicked(ReviewStatus.NEEDS_FIX, ISSUE_TAG_STYLE_ERROR)
        )
        self._qc_more_menu.addSeparator()
        self.act_qc_recheck = self._qc_more_menu.addAction("↺ Cần duyệt lại")
        self.act_qc_recheck.triggered.connect(
            lambda: self._apply_batch_qc_action(ReviewStatus.RECHECK, None, "Cần duyệt lại")
        )
        self.act_qc_pending = self._qc_more_menu.addAction("○ Chưa duyệt")
        self.act_qc_pending.triggered.connect(
            lambda: self._apply_batch_qc_action(ReviewStatus.PENDING, None, "Chưa duyệt")
        )
        self.btn_qc_more.setMenu(self._qc_more_menu)

        self.edit_note = QLineEdit()
        self.edit_note.setObjectName("review_edit_note")
        self.edit_note.setPlaceholderText("Ghi chú QC...")
        self.edit_note.textChanged.connect(self._on_note_text_changed)

        qc_row.addWidget(self.btn_approve)
        qc_row.addWidget(self.btn_flag_missing)
        qc_row.addWidget(self.btn_flag_text)
        qc_row.addWidget(self.btn_flag_timing)
        qc_row.addWidget(self.btn_flag_extra_sub)
        qc_row.addWidget(self.btn_qc_more)
        qc_row.addStretch()
        ef_layout.addLayout(qc_row)
        ef_layout.addWidget(self.edit_note)

        right_layout.addWidget(edit_frame)
        self.right_stack.addWidget(self.panel_sub_review)

        # --- Page 1 of right_stack: Mode C — Nghiệm thu Gap (NO Export button, NO Đạt button!) ---
        self.panel_gap_audit = QWidget()
        self.panel_gap_audit.setObjectName("panel_review_gap_audit")
        gap_layout = QVBoxLayout(self.panel_gap_audit)
        gap_layout.setContentsMargins(0, 0, 0, 0)
        gap_layout.setSpacing(6)

        gap_hdr = QHBoxLayout()
        gap_hdr.setSpacing(6)
        self.btn_gap_prev = QPushButton("◀")
        self.btn_gap_prev.setObjectName("btn_gap_prev")
        self.btn_gap_prev.setFixedSize(32, 28)
        self.btn_gap_prev.setProperty("variant", "secondary")
        self.btn_gap_prev.clicked.connect(self._on_gap_prev_clicked)
        gap_hdr.addWidget(self.btn_gap_prev)

        self.lbl_gap_counter = QLabel("Vùng 0 / 0")
        self.lbl_gap_counter.setObjectName("lbl_gap_counter")
        self.lbl_gap_counter.setStyleSheet("color: #F8FAFC; font-weight: 700; font-size: 12px;")
        gap_hdr.addWidget(self.lbl_gap_counter)

        self.btn_gap_next = QPushButton("▶")
        self.btn_gap_next.setObjectName("btn_gap_next")
        self.btn_gap_next.setFixedSize(32, 28)
        self.btn_gap_next.setProperty("variant", "secondary")
        self.btn_gap_next.clicked.connect(self._on_gap_next_clicked)
        gap_hdr.addWidget(self.btn_gap_next)

        self.lbl_gap_flagged_badge = QLabel("Đã đánh dấu: 0 đoạn")
        self.lbl_gap_flagged_badge.setObjectName("lbl_gap_flagged_badge")
        self.lbl_gap_flagged_badge.setStyleSheet(
            "color: #FACC15; background: rgba(250, 204, 21, 0.14); border: 1px solid #CA8A04; "
            "border-radius: 5px; padding: 3px 8px; font-size: 11px; font-weight: 600;"
        )
        gap_hdr.addWidget(self.lbl_gap_flagged_badge)
        gap_hdr.addStretch()
        self.btn_resume_audio_c = QPushButton("Mở vùng C đã lưu")
        self.btn_resume_audio_c.clicked.connect(lambda: self.enter_mode_c(scope_kind="resume", selected_ids=[]))
        self.btn_resume_audio_c.hide()
        gap_hdr.addWidget(self.btn_resume_audio_c)

        self.btn_return_mode_a = QPushButton("↩ Về A")
        self.btn_return_mode_a.setObjectName("btn_gap_return_mode_a")
        self.btn_return_mode_a.setProperty("variant", "secondary")
        self.btn_return_mode_a.clicked.connect(self.return_to_mode_a)
        gap_hdr.addWidget(self.btn_return_mode_a)
        gap_layout.addLayout(gap_hdr)

        # Gap Table
        self.gap_table = QTableWidget(0, 7)
        self.gap_table.setObjectName("review_gap_table")
        self.gap_table.setHorizontalHeaderLabels(
            ["Vùng", "Audio nguồn", "Source Time", "Thời lượng", "Đã nghe", "Marker", "Trạng thái"]
        )
        self.gap_table.verticalHeader().setVisible(False)
        self.gap_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.gap_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.gap_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        gh = self.gap_table.horizontalHeader()
        gh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        gh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        gh.setSectionResizeMode(2, QHeaderView.Stretch)
        gh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        gh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        gh.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        gh.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.gap_table.currentCellChanged.connect(self._on_gap_table_current_changed)
        gap_layout.addWidget(self.gap_table, stretch=2)

        # Mark & Lock Bar (M key / Esc)
        mark_bar = QFrame()
        mark_bar.setObjectName("review_mark_lock_bar")
        mark_bar.setStyleSheet(
            f"QFrame#review_mark_lock_bar {{ background: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        mb_layout = QHBoxLayout(mark_bar)
        mb_layout.setContentsMargins(8, 6, 8, 6)
        mb_layout.setSpacing(6)

        self.lbl_mark_state = QLabel("Sẵn sàng")
        self.lbl_mark_state.setObjectName("lbl_gap_mark_state")
        self.lbl_mark_state.setStyleSheet(
            "color: #38BDF8; background: rgba(56, 189, 248, 0.14); border: 1px solid #0284C7; "
            "border-radius: 5px; padding: 3px 8px; font-size: 11px; font-weight: 600;"
        )
        mb_layout.addWidget(self.lbl_mark_state)

        self.btn_mark_toggle = QPushButton("M — Bắt đầu đánh dấu")
        self.btn_mark_toggle.setObjectName("btn_gap_mark_toggle")
        self.btn_mark_toggle.setStyleSheet(
            "QPushButton { background: rgba(250, 204, 21, 0.20); color: #FDE047; "
            "border: 1px solid #EAB308; border-radius: 6px; padding: 4px 10px; font-weight: 700; font-size: 11px; }"
            "QPushButton:hover { background: rgba(250, 204, 21, 0.30); }"
            "QPushButton:disabled { background: #1E293B; color: #64748B; border-color: #334155; }"
        )
        self.btn_mark_toggle.clicked.connect(self.trigger_mark_key)
        mb_layout.addWidget(self.btn_mark_toggle)

        self.btn_mark_cancel = QPushButton("Esc — Hủy")
        self.btn_mark_cancel.setObjectName("btn_gap_mark_cancel")
        self.btn_mark_cancel.setProperty("variant", "secondary")
        self.btn_mark_cancel.clicked.connect(lambda: self.cancel_active_marking("Đã hủy đoạn đang đánh dấu (Esc)."))
        mb_layout.addWidget(self.btn_mark_cancel)

        self.btn_gap_revalidate = QPushButton("Làm mới Gap")
        self.btn_gap_revalidate.setObjectName("btn_gap_revalidate")
        self.btn_gap_revalidate.setProperty("variant", "secondary")
        self.btn_gap_revalidate.setToolTip("Kiểm tra lại gap với timeline nguồn; không tự duyệt marker cũ.")
        self.btn_gap_revalidate.clicked.connect(self._on_gap_revalidate_clicked)
        self.btn_gap_revalidate.hide()
        mb_layout.addWidget(self.btn_gap_revalidate)
        self.btn_discard_stale_region = QPushButton("Bỏ vùng lỗi thời…")
        self.btn_discard_stale_region.clicked.connect(self._discard_stale_region_clicked)
        self.btn_discard_stale_region.hide()
        mb_layout.addWidget(self.btn_discard_stale_region)

        mb_layout.addStretch()

        self.btn_gap_heard_next = QPushButton("✓ Đã nghe / Sang gap sau")
        self.btn_gap_heard_next.setObjectName("btn_gap_heard_next")
        self.btn_gap_heard_next.setProperty("variant", "secondary")
        self.btn_gap_heard_next.clicked.connect(self._on_gap_heard_next_clicked)
        mb_layout.addWidget(self.btn_gap_heard_next)
        gap_layout.addWidget(mark_bar)

        # Marker Table + Marker Editor
        marker_frame = QFrame()
        marker_frame.setObjectName("review_marker_editor")
        marker_frame.setStyleSheet(
            f"QFrame#review_marker_editor {{ background: {Theme.SURFACE_ELEVATED}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        mf_layout = QVBoxLayout(marker_frame)
        mf_layout.setContentsMargins(8, 6, 8, 6)
        mf_layout.setSpacing(6)

        self.marker_table = QTableWidget(0, 4)
        self.marker_table.setObjectName("review_marker_table")
        self.marker_table.setHorizontalHeaderLabels(["Marker", "Source Time", "Thời lượng", "Trạng thái"])
        self.marker_table.verticalHeader().setVisible(False)
        self.marker_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.marker_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.marker_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.marker_table.setMaximumHeight(92)
        mh = self.marker_table.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(1, QHeaderView.Stretch)
        mh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.marker_table.currentCellChanged.connect(self._on_marker_table_current_changed)
        mf_layout.addWidget(self.marker_table)

        m_time_row = QHBoxLayout()
        m_time_row.setSpacing(5)
        lbl_ms = QLabel("Start:")
        lbl_ms.setStyleSheet("color: #CBD5E1; font-size: 11px; border: none;")
        self.edit_marker_start = QLineEdit()
        self.edit_marker_start.setObjectName("gap_marker_edit_start")
        self.edit_marker_start.setPlaceholderText("00:00:00,000")
        self.edit_marker_start.setFixedWidth(104)

        self.btn_marker_start_minus = QPushButton("-50ms")
        self.btn_marker_start_minus.setObjectName("btn_gap_marker_start_minus")
        self.btn_marker_start_minus.setProperty("variant", "secondary")
        self.btn_marker_start_minus.clicked.connect(lambda: self._nudge_active_marker(-50, 0))

        self.btn_marker_start_plus = QPushButton("+50ms")
        self.btn_marker_start_plus.setObjectName("btn_gap_marker_start_plus")
        self.btn_marker_start_plus.setProperty("variant", "secondary")
        self.btn_marker_start_plus.clicked.connect(lambda: self._nudge_active_marker(50, 0))

        lbl_me = QLabel("End:")
        lbl_me.setStyleSheet("color: #CBD5E1; font-size: 11px; border: none;")
        self.edit_marker_end = QLineEdit()
        self.edit_marker_end.setObjectName("gap_marker_edit_end")
        self.edit_marker_end.setPlaceholderText("00:00:00,000")
        self.edit_marker_end.setFixedWidth(104)

        self.btn_marker_end_minus = QPushButton("-50ms")
        self.btn_marker_end_minus.setObjectName("btn_gap_marker_end_minus")
        self.btn_marker_end_minus.setProperty("variant", "secondary")
        self.btn_marker_end_minus.clicked.connect(lambda: self._nudge_active_marker(0, -50))

        self.btn_marker_end_plus = QPushButton("+50ms")
        self.btn_marker_end_plus.setObjectName("btn_gap_marker_end_plus")
        self.btn_marker_end_plus.setProperty("variant", "secondary")
        self.btn_marker_end_plus.clicked.connect(lambda: self._nudge_active_marker(0, 50))

        self.lbl_marker_duration = QLabel("0.00s")
        self.lbl_marker_duration.setObjectName("lbl_gap_marker_duration")
        self.lbl_marker_duration.setStyleSheet("color: #FACC15; font-size: 11px; font-weight: 600; border: none;")

        self.btn_marker_apply_time = QPushButton("Lưu mốc")
        self.btn_marker_apply_time.setObjectName("btn_gap_marker_apply_time")
        self.btn_marker_apply_time.setProperty("variant", "secondary")
        self.btn_marker_apply_time.clicked.connect(self._on_marker_apply_time_clicked)

        m_time_row.addWidget(lbl_ms)
        m_time_row.addWidget(self.edit_marker_start)
        m_time_row.addWidget(self.btn_marker_start_minus)
        m_time_row.addWidget(self.btn_marker_start_plus)
        m_time_row.addWidget(lbl_me)
        m_time_row.addWidget(self.edit_marker_end)
        m_time_row.addWidget(self.btn_marker_end_minus)
        m_time_row.addWidget(self.btn_marker_end_plus)
        m_time_row.addWidget(self.lbl_marker_duration)
        m_time_row.addWidget(self.btn_marker_apply_time)
        m_time_row.addStretch()
        mf_layout.addLayout(m_time_row)

        m_qc_row = QHBoxLayout()
        m_qc_row.setSpacing(6)
        self.btn_marker_preview = QPushButton("▶ Nghe đoạn")
        self.btn_marker_preview.setObjectName("btn_gap_marker_preview")
        self.btn_marker_preview.setProperty("variant", "secondary")
        self.btn_marker_preview.clicked.connect(self._on_marker_preview_clicked)

        self.btn_marker_flag_missing = QPushButton("⚠ Thiếu thoại")
        self.btn_marker_flag_missing.setObjectName("btn_gap_marker_flag_missing")
        self.btn_marker_flag_missing.setStyleSheet(
            "QPushButton { background: rgba(245, 158, 11, 0.20); color: #FBBF24; "
            "border: 1px solid #F59E0B; border-radius: 6px; padding: 4px 10px; font-weight: 600; }"
            "QPushButton:disabled { background: #1E293B; color: #64748B; border-color: #334155; }"
        )
        self.btn_marker_flag_missing.clicked.connect(lambda: self._on_marker_set_qc_clicked("missing_speech"))

        self.btn_marker_flag_check = QPushButton("? Cần kiểm tra")
        self.btn_marker_flag_check.setObjectName("btn_gap_marker_flag_check")
        self.btn_marker_flag_check.setProperty("variant", "secondary")
        self.btn_marker_flag_check.clicked.connect(lambda: self._on_marker_set_qc_clicked("needs_check"))

        self.btn_marker_dismiss = QPushButton("Bỏ đánh dấu")
        self.btn_marker_dismiss.setObjectName("btn_gap_marker_dismiss")
        self.btn_marker_dismiss.setProperty("variant", "secondary")
        self.btn_marker_dismiss.clicked.connect(self._on_marker_dismiss_clicked)

        self.btn_marker_delete = QPushButton("🗑 Xóa")
        self.btn_marker_delete.setObjectName("btn_gap_marker_delete")
        self.btn_marker_delete.setProperty("variant", "secondary")
        self.btn_marker_delete.clicked.connect(self._on_marker_delete_clicked)

        self.edit_marker_note = QLineEdit()
        self.edit_marker_note.setObjectName("gap_marker_edit_note")
        self.edit_marker_note.setPlaceholderText("Ghi chú đoạn đánh dấu...")

        m_qc_row.addWidget(self.btn_marker_preview)
        m_qc_row.addWidget(self.btn_marker_flag_missing)
        m_qc_row.addWidget(self.btn_marker_flag_check)
        m_qc_row.addWidget(self.btn_marker_dismiss)
        m_qc_row.addWidget(self.btn_marker_delete)
        self.btn_marker_reuse = QPushButton("Dùng lại mốc")
        self.btn_marker_reuse.setObjectName("btn_gap_marker_reuse")
        self.btn_marker_reuse.setProperty("variant", "secondary")
        self.btn_marker_reuse.clicked.connect(self._on_marker_reuse_clicked)
        self.btn_marker_reuse.hide()
        m_qc_row.addWidget(self.btn_marker_reuse)
        m_qc_row.addWidget(self.edit_marker_note, stretch=1)
        mf_layout.addLayout(m_qc_row)

        gap_layout.addWidget(marker_frame)
        self.right_stack.addWidget(self.panel_gap_audit)
        right_outer_layout.addWidget(self.right_stack)

        self.main_splitter.addWidget(right_pane)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 2)
        self.main_splitter.setSizes([480, 960])
        root.addWidget(self.main_splitter, stretch=1)

        # 3. Bottom Preview-Time Mini Timeline
        self.mini_timeline = ReviewMiniTimeline(self)
        self.mini_timeline.preview_seek_requested.connect(self._on_mini_timeline_seek)
        self.mini_timeline.source_range_selected.connect(self._on_mini_timeline_range_selected)
        self.mini_timeline.discontinuity_selection_rejected.connect(self._on_discontinuity_rejected)
        self.mini_timeline.marker_clicked.connect(self._on_mini_timeline_marker_clicked)
        root.addWidget(self.mini_timeline)
        self._install_shortcut_event_filters()
        self._sync_top_bar_control_widths()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange, QEvent.Type.Polish):
            self._sync_top_bar_control_widths()

    def _sync_top_bar_control_widths(self) -> None:
        """Keep top-bar spinbox and comboboxes wide enough for active font metrics + QSS chrome."""
        if not hasattr(self, "spin_padding_ms"):
            return
        le = self.spin_padding_ms.lineEdit()
        spin_fm = le.fontMetrics() if le is not None else self.spin_padding_ms.fontMetrics()
        max_spin_text_w = max(
            spin_fm.horizontalAdvance(f"{MAX_PADDING_BUDGET_MS} ms"),
            spin_fm.horizontalAdvance(self.spin_padding_ms.text()),
        )
        # QSpinBox QSS chrome (left/right padding + 28px padding-right + arrows + borders) ~52-64px
        self.spin_padding_ms.setMinimumWidth(max(132, max_spin_text_w + 68))

        mode_fm = self.combo_mode.fontMetrics()
        max_mode_w = max(
            (mode_fm.horizontalAdvance(self.combo_mode.itemText(i)) for i in range(self.combo_mode.count())),
            default=0,
        )
        # QComboBox QSS chrome (left/right padding + 24px padding-right + 22px drop-down + borders) ~56px
        self.combo_mode.setMinimumWidth(max(220, max_mode_w + 68))

        gap_fm = self.combo_gaps.fontMetrics()
        gap_texts = [t for t in (self.combo_gaps.itemText(0), self.combo_gaps.currentText()) if t]
        max_gap_w = max((gap_fm.horizontalAdvance(t) for t in gap_texts), default=0)
        self.combo_gaps.setMinimumWidth(max(210, max_gap_w + 68))
        self.combo_gaps.updateGeometry()

    # ------------------------------------------------------------------
    # Controller binding & Data Synchronization
    # ------------------------------------------------------------------

    def bind_playlist_controller(self, controller: ReviewPlaylistController) -> None:
        self._playlist_controller = controller
        controller.state_changed.connect(self._on_controller_state_changed)
        controller.preview_position_changed.connect(self._on_controller_preview_position_changed)
        controller.block_completed.connect(self._on_controller_block_completed)
        if hasattr(controller, "block_end_latched"):
            controller.block_end_latched.connect(self._on_controller_block_end_latched)
        controller.seek_timeout.connect(self._on_controller_seek_timeout)
        controller.played_span_recorded.connect(self._on_controller_played_span)

    def set_hash_provider(self, fn: Optional[Callable[[dict], tuple[str, str, str]]]) -> None:
        self._hash_provider = fn

    def has_active_session(self) -> bool:
        return bool(self._session_active)

    def is_mode_a_queue_completed(self) -> bool:
        """Completion is about the entire active scope, not the visible filter/page.

        An approved-only re-review remains open until the user explicitly changes QC.
        """
        if not self._session_active or self._mode != "selected" or self._queue_view != "pending":
            return False
        live_scope = [sid for sid in self._selected_snapshot_ids if sid in self._seg_by_id]
        if not live_scope and not self._review_state.review_session.gap_scope:
            return False
        records = self._review_state.records
        if any(
            (rec := records.get(sid)) is None or rec.status != ReviewStatus.APPROVED
            for sid in live_scope
        ):
            return False
        if self.has_unsaved_quick_edit():
            return False
        rs = self._review_state.review_session
        if any(
            (g.duration_ms >= MIN_GAP_AUDIT_MS or getattr(g, "region_kind", "gap") == "sub_audio") and g.status not in ("heard", "skipped", "has_error")
            for g in (rs.gap_scope or ())
        ):
            return False
        if any(
            m.status in ("DRAFT", "LOCKED", "STALE")
            or (m.is_exportable and not m.exported_at)
            for m in (rs.gap_markers or ())
        ):
            return False
        return True

    @property
    def selected_scope_ids(self) -> list[str]:
        return list(self._selected_snapshot_ids)

    @property
    def batch_selected_ids(self) -> list[str]:
        return list(self._batch_selected_ids)

    def _ordered_session_ids(self) -> list[str]:
        if self._mode == "selected":
            return [sid for sid in self._selected_snapshot_ids if sid in self._seg_by_id]
        return [segment_stable_id(seg, idx) for idx, seg in enumerate(self._segments)]

    def _update_banner_visibility(self) -> None:
        if self._save_error_msg:
            self.lbl_corrupt_error.setText(f"⚠️ {self._save_error_msg}")
            self.btn_retry_save_sidecar.show()
            self.corrupt_banner.show()
        elif self._corrupt_banner_msg:
            self.lbl_corrupt_error.setText(f"⚠️ {self._corrupt_banner_msg}")
            self.btn_retry_save_sidecar.hide()
            self.corrupt_banner.show()
        else:
            self.btn_retry_save_sidecar.hide()
            self.corrupt_banner.hide()

    def show_save_error(self, message: Optional[str]) -> None:
        self._save_error_msg = str(message) if message else None
        self._update_banner_visibility()

    def show_pending_media_state(self, message: str) -> None:
        """Show waiting-for-media guidance on the placeholder without discarding saved disk state."""
        if hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText(str(message or self._DEFAULT_EMPTY_MESSAGE))
        if hasattr(self, "empty_player_placeholder"):
            self.empty_player_placeholder.show()

    def _on_note_text_changed(self, _text: str = "") -> None:
        if not self._restoring_session and self._session_active:
            self._note_dirty_by_user = True

    def _on_cursor_debounce_flush(self) -> None:
        if self._session_active and not self._restoring_session:
            self.review_state_changed.emit()

    def _resolve_qc_targets(self) -> tuple[list[str], bool]:
        """Return `(target_segment_ids, from_batch_selection)`.

        Priority: valid batch selection across pages/filters -> single valid focused row -> empty.
        """
        if not self._session_active:
            return [], False
        allowed = set(self._ordered_session_ids())
        seen: set[str] = set()
        valid_batch: list[str] = []
        for sid in self._batch_selected_ids:
            if sid in allowed and sid in self._seg_by_id and sid not in seen:
                seen.add(sid)
                valid_batch.append(sid)
        if valid_batch:
            return valid_batch, True
        focus_id = self._active_segment_id
        if focus_id and focus_id in allowed and focus_id in self._seg_by_id:
            return [focus_id], False
        return [], False

    def _set_queue_view(self, queue_view: str) -> None:
        if not self._session_active:
            return
        qv = "approved" if str(queue_view).strip().lower() == "approved" else "pending"
        self._queue_view = qv
        with QSignalBlocker(self.btn_queue_pending):
            self.btn_queue_pending.setChecked(qv == "pending")
        with QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_approved.setChecked(qv == "approved")
        self.btn_requeue_approved.setVisible(qv == "approved")
        self._current_page = 0
        self._refresh_table_and_metrics()
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_requeue_approved_clicked(self) -> None:
        """Explicitly pull APPROVED rows back into active queue as RECHECK (T03)."""
        if not self._session_active:
            return
        targets, _from_batch = self._resolve_qc_targets()
        approved_targets = [
            sid
            for sid in targets
            if (self._review_state.records.get(sid) is not None and self._review_state.records[sid].status == ReviewStatus.APPROVED)
        ]
        if not approved_targets:
            return
        if self.has_unsaved_quick_edit():
            self._show_notice("Hãy lưu sửa nhanh trước khi đưa câu lại hàng đợi rà soát.")
            return
        for sid in approved_targets:
            self._review_state.set_segment_status(sid, ReviewStatus.RECHECK)
        self._batch_selected_ids = list(approved_targets)
        self._active_segment_id = approved_targets[0]
        self._show_requeued_targets(approved_targets)
        self._refresh_table_and_metrics()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _show_requeued_targets(self, target_ids: Sequence[str]) -> None:
        """Keep reclassified rows visible in the pending queue, without leaving Review."""
        self._queue_view = "pending"
        self._active_filter = "ALL"
        with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_pending.setChecked(True)
            self.btn_queue_approved.setChecked(False)
        self.btn_requeue_approved.hide()
        for key, btn in self._filter_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(key == "ALL")
        self._batch_selected_ids = list(target_ids)
        self._active_segment_id = target_ids[0] if target_ids else None
        pending_ids = [sid for sid in self._ordered_session_ids() if self._matches_filter(sid)]
        self._current_page = (
            pending_ids.index(self._active_segment_id) // self._page_size
            if self._active_segment_id in pending_ids else 0
        )

    def _compute_smart_export_counts(self) -> tuple[int, int, list[str]]:
        """Return `(n_err_subs, m_flagged_gaps, candidate_scope_ids)` for Mode A Smart Export button."""
        if not self._session_active:
            return 0, 0, []
        if self._batch_selected_ids:
            try:
                plan = plan_smart_review_export(
                    self._segments,
                    self._review_state,
                    sub_scope_ids=self._batch_selected_ids,
                    include_all_session=False,
                    duration_ms=self._duration_ms,
                )
                return len(plan.sub_items), len(plan.marker_items), list(self._batch_selected_ids)
            except Exception:
                return 0, 0, list(self._batch_selected_ids)
        try:
            sess_plan = plan_smart_review_export(
                self._segments,
                self._review_state,
                sub_scope_ids=self._ordered_session_ids(),
                include_all_session=True,
                duration_ms=self._duration_ms,
            )
            return len(sess_plan.sub_items), len(sess_plan.marker_items), []
        except Exception:
            return 0, 0, []

    def _update_smart_export_button(self) -> None:
        if not self._session_active:
            self.btn_export_review.setText("Xuất Review (0 sub + 0 vùng C)")
            self.btn_export_review.setEnabled(False)
            self.btn_export_review.setToolTip("Không có lỗi cần xuất")
            return
        n_sub, m_gap, _scope = self._compute_smart_export_counts()
        self.btn_export_review.setText(f"Xuất Review ({n_sub} sub + {m_gap} vùng C)")
        has_errors = (n_sub + m_gap) > 0
        self.btn_export_review.setEnabled(has_errors)
        if has_errors:
            self.btn_export_review.setToolTip(
                f"Xuất Review ({n_sub} câu + {m_gap} đoạn gap đã gắn cờ)."
            )
        else:
            self.btn_export_review.setToolTip("Không có lỗi cần xuất")

    def _update_qc_action_labels_and_state(self) -> None:
        targets, _from_batch = self._resolve_qc_targets()
        n = len(targets) if self._session_active else 0
        if n > 0:
            self.btn_approve.setText(f"✓ Đạt ({n})")
            self.btn_flag_missing.setText(f"⚠ Thiếu thoại ({n})")
            self.btn_flag_text.setText(f"✎ Sai chữ ({n})")
            self.btn_flag_timing.setText(f"⏱ Sai timing ({n})")
            self.btn_flag_extra_sub.setText(f"✕ Thừa sub / Không có thoại ({n})")
            self.btn_qc_more.setText(f"QC khác ({n})")
        else:
            self.btn_approve.setText("✓ Đạt")
            self.btn_flag_missing.setText("⚠ Thiếu thoại")
            self.btn_flag_text.setText("✎ Sai chữ")
            self.btn_flag_timing.setText("⏱ Sai timing")
            self.btn_flag_extra_sub.setText("✕ Thừa sub / Không có thoại")
            self.btn_qc_more.setText("QC khác")

        has_target = bool(self._session_active and n > 0)
        in_approved_tab = self._queue_view == "approved"
        self.btn_approve.setEnabled(has_target and not in_approved_tab)
        self.btn_flag_text.setEnabled(has_target)
        self.btn_flag_timing.setEnabled(has_target)
        self.btn_flag_extra_sub.setEnabled(has_target)
        self.btn_qc_more.setEnabled(has_target)
        self.btn_requeue_approved.setEnabled(bool(self._session_active and in_approved_tab and has_target))
        # Missing speech at current timeline/source gap works even when no segment target is selected (Q10)
        self.btn_flag_missing.setEnabled(bool(self._session_active))

    def _update_batch_selection_ui(self) -> None:
        if not self._session_active:
            self.lbl_batch_selection.setText("Đã chọn 0 câu")
            self._update_smart_export_button()
            self.btn_clear_selection.setEnabled(False)
            self.btn_open_mode_c.setEnabled(False)
            self.btn_select_filtered.setEnabled(False)
            self.lbl_quick_edit_focus.setText("Focus sửa nhanh / QC: --")
            self._update_qc_action_labels_and_state()
            return
        allowed = set(self._ordered_session_ids())
        self._batch_selected_ids = [sid for sid in self._batch_selected_ids if sid in allowed]
        total_sel = len(self._batch_selected_ids)
        hidden_cnt = sum(1 for sid in self._batch_selected_ids if sid not in set(self._current_page_ids))
        if total_sel > 0 and hidden_cnt > 0:
            self.lbl_batch_selection.setText(f"Đã chọn {total_sel} câu ({hidden_cnt} ngoài trang/bộ lọc)")
        else:
            self.lbl_batch_selection.setText(f"Đã chọn {total_sel} câu")
        self._update_smart_export_button()
        self.btn_clear_selection.setEnabled(total_sel > 0)
        self.btn_open_mode_c.setEnabled(bool(total_sel or self._review_state.review_session.gap_scope))
        self.btn_select_filtered.setEnabled(bool(self._filtered_ids))

        pair = self._seg_by_id.get(self._active_segment_id) if (self._active_segment_id and self._active_segment_id in allowed) else None
        if pair is not None:
            idx, seg = pair
            stt_label = str(seg.get("stt", idx + 1) or (idx + 1))
            if total_sel > 1:
                self.lbl_quick_edit_focus.setText(
                    f"Focus sửa nhanh: Câu #{stt_label} (chỉ sửa câu này)"
                )
            else:
                self.lbl_quick_edit_focus.setText(f"Focus sửa nhanh / QC: Câu #{stt_label}")
        else:
            self.lbl_quick_edit_focus.setText("Focus sửa nhanh / QC: Chưa xác định")
        self._update_qc_action_labels_and_state()

    def select_all_filtered(self) -> None:
        if not self._session_active:
            return
        self._batch_selected_ids = list(self._filtered_ids)
        self._sync_table_selection_to_batch()
        self._update_batch_selection_ui()
        if not self._restoring_session:
            self.review_state_changed.emit()

    def clear_batch_selection(self) -> None:
        if not self._session_active:
            return
        self._batch_selected_ids = []
        self._sync_table_selection_to_batch()
        self._update_batch_selection_ui()
        if not self._restoring_session:
            self.review_state_changed.emit()

    def _on_export_selected_clicked(self) -> None:
        if not self._session_active:
            return
        n_sub, m_gap, target_ids = self._compute_smart_export_counts()
        if (n_sub + m_gap) <= 0:
            self._show_notice("Không có dữ liệu đủ điều kiện xuất trong phạm vi này.")
            return
        self.export_selected_requested.emit(list(target_ids))

    def _sync_table_selection_to_batch(self) -> None:
        sm = self.table.selectionModel()
        if sm is None:
            return
        self._syncing_table_selection = True
        try:
            with QSignalBlocker(self.table), QSignalBlocker(sm):
                sm.clearSelection()
                batch_set = set(self._batch_selected_ids)
                focus_row = -1
                for row, sid in enumerate(self._current_page_ids):
                    if sid in batch_set:
                        sm.select(
                            self.table.model().index(row, 0),
                            QItemSelectionModel.Select | QItemSelectionModel.Rows,
                        )
                    if sid == self._active_segment_id:
                        focus_row = row
                if focus_row >= 0:
                    sm.setCurrentIndex(
                        self.table.model().index(focus_row, 0),
                        QItemSelectionModel.NoUpdate,
                    )
        finally:
            self._syncing_table_selection = False

    def _set_review_controls_enabled(self, enabled: bool) -> None:
        for ctrl in (
            self.combo_mode,
            self.spin_padding_ms,
            self.combo_gaps,
            self.btn_end_review_session,
            self.btn_expand_context,
            self.btn_confirm_turn_range,
            self.btn_play_pause,
            self.btn_replay_block,
            self.btn_retry_seek,
            self.slider_preview,
            self.edit_start,
            self.edit_end,
            self.edit_text,
            self.edit_note,
            self.btn_apply_edit,
            self.btn_add_missing,
            self.btn_open_studio,
            self.btn_approve,
            self.btn_flag_missing,
            self.btn_flag_text,
            self.btn_flag_timing,
            self.btn_flag_extra_sub,
            self.btn_qc_more,
            self.btn_queue_pending,
            self.btn_queue_approved,
            self.btn_requeue_approved,
            self.btn_open_mode_c,
            self.btn_select_filtered,
            self.btn_clear_selection,
            self.btn_gap_prev,
            self.btn_gap_next,
            self.btn_return_mode_a,
            self.btn_mark_toggle,
            self.btn_mark_cancel,
            self.btn_gap_heard_next,
            self.btn_gap_revalidate,
            self.btn_marker_reuse,
            self.btn_marker_preview,
            self.btn_marker_apply_time,
            self.btn_marker_start_minus,
            self.btn_marker_start_plus,
            self.btn_marker_end_minus,
            self.btn_marker_end_plus,
            self.btn_marker_flag_missing,
            self.btn_marker_flag_check,
            self.btn_marker_dismiss,
            self.btn_marker_delete,
            self.edit_marker_start,
            self.edit_marker_end,
            self.edit_marker_note,
            *self._filter_buttons.values(),
        ):
            ctrl.setEnabled(enabled)
        self._update_smart_export_button()
        if not enabled:
            self.btn_prev_turn.setEnabled(False)
            self.btn_next_turn.setEnabled(False)
            self.btn_page_prev.setEnabled(False)
            self.btn_page_next.setEnabled(False)

    def enter_empty_state(self, *, clear_playlist: bool = True) -> None:
        """Reset all UI display & preview state to EMPTY while preserving saved QC sidecar records."""
        self._cursor_save_timer.stop()
        self._deactivated_epoch = max(
            int(getattr(self, "_deactivated_epoch", 0)),
            int(getattr(self, "_last_granted_epoch", 0)),
        )
        self._session_active = False
        self._session_id = ""
        self._active_session_epoch += 1
        self._segments = []
        self._seg_by_id = {}
        self._selected_snapshot_ids = []
        self._mode_a_preview_key = None
        self._mode_a_preview_segments = []
        self._batch_selected_ids = []
        self._current_page_ids = []
        self._extra_ranges = []
        self._turns = []
        self._filtered_ids = []
        self._active_segment_id = None
        self._playing_segment_id = None
        self._loaded_focus_note = ""
        self._note_dirty_by_user = False
        self._duration_ms = 0
        self._turn_index = 0
        self._current_page = 0
        self._mode = "selected"
        self._previous_sub_mode = "selected"
        self._queue_view = "pending"
        self._active_filter = "ALL"
        self._gap_scope_target_ids = []
        self._active_gap_id = None
        self._active_marker_id = None
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None

        if clear_playlist and self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)
            self._playlist_controller.load_playlist(None)

        self.mini_timeline.reset_empty()
        self.right_stack.setCurrentIndex(0)

        with QSignalBlocker(self.combo_mode):
            self.combo_mode.setCurrentIndex(0)
        with QSignalBlocker(self.combo_gaps):
            self.combo_gaps.clear()
            self.combo_gaps.addItem("Khoảng trống...", None)
        with QSignalBlocker(self.slider_preview):
            self.slider_preview.setRange(0, 0)
            self.slider_preview.setValue(0)
        for k, btn in self._filter_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(k == "ALL")
        with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_pending.setChecked(True)
            self.btn_queue_pending.setText("Đang rà soát (0)")
            self.btn_queue_approved.setChecked(False)
            self.btn_queue_approved.setText("Đã trả về Workspace (0)")
        self.btn_requeue_approved.hide()
        self._syncing_table_selection = True
        try:
            with QSignalBlocker(self.table):
                self.table.setRowCount(0)
            with QSignalBlocker(self.gap_table):
                self.gap_table.setRowCount(0)
            with QSignalBlocker(self.marker_table):
                self.marker_table.setRowCount(0)
        finally:
            self._syncing_table_selection = False

        with QSignalBlocker(self.edit_start), QSignalBlocker(self.edit_end), QSignalBlocker(self.edit_text), QSignalBlocker(self.edit_note):
            self.edit_start.clear()
            self.edit_end.clear()
            self.edit_text.clear()
            self.edit_note.clear()
        with QSignalBlocker(self.edit_marker_start), QSignalBlocker(self.edit_marker_end), QSignalBlocker(self.edit_marker_note):
            self.edit_marker_start.clear()
            self.edit_marker_end.clear()
            self.edit_marker_note.clear()

        self.lbl_turn_info.setText("Đợt 0 / 0")
        self.lbl_preview_time.setText("Preview: 00:00 / 00:00")
        self.lbl_source_time.setText("Source: --")
        self.lbl_page_info.setText("Trang 0 / 0 (0 câu)")
        self.lbl_gap_counter.setText("Vùng 0 / 0")
        self.lbl_gap_flagged_badge.setText("Đã đánh dấu: 0 đoạn")
        self.lbl_mark_state.setText("Sẵn sàng")
        self.btn_mark_toggle.setText("M — Bắt đầu đánh dấu")
        self.lbl_approved_progress.setText("Chưa có phiên")
        self.lbl_coverage_progress.setText("Phủ timeline: N/A")
        self.lbl_review_notice.hide()
        self.btn_retry_seek.hide()
        self.btn_play_pause.setIcon(get_icon("play", "#FFFFFF", 15))
        if hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
        if hasattr(self, "empty_player_placeholder"):
            self.empty_player_placeholder.show()
        self._set_review_controls_enabled(False)
        self._update_batch_selection_ui()
        self._sync_top_bar_control_widths()

    def set_review_state(
        self,
        state: ReviewSessionState,
        *,
        corrupt_error: Optional[str] = None,
    ) -> None:
        """Bind persisted QC state without ever auto-activating a Review UI/playback session."""
        self._review_state = state
        with QSignalBlocker(self.spin_padding_ms):
            self.spin_padding_ms.setValue(
                max(MIN_PADDING_BUDGET_MS, min(MAX_PADDING_BUDGET_MS, int(state.padding_budget_ms or DEFAULT_PADDING_BUDGET_MS)))
            )
        self._corrupt_banner_msg = str(corrupt_error) if corrupt_error else None
        self._save_error_msg = None
        self._update_banner_visibility()

        if self._session_active:
            self._refresh_table_and_metrics()
        else:
            self.enter_empty_state(clear_playlist=False)

    @property
    def review_state(self) -> ReviewSessionState:
        return self._review_state

    @property
    def current_playlist(self) -> Optional[VirtualPreviewPlaylist]:
        if 0 <= self._turn_index < len(self._turns):
            return self._turns[self._turn_index]
        return None

    def set_waveform_cache(self, waveform_data, chunk_ms: int = 10, vad_data=None) -> None:
        self.mini_timeline.set_waveform_cache(waveform_data, chunk_ms=chunk_ms, vad_data=vad_data)

    def _hydrate_source_segments(
        self,
        segments: Sequence[dict],
        duration_ms: int,
        *,
        precomputed_seg_by_id: Optional[dict[str, tuple[int, dict]]] = None,
    ) -> None:
        self._segments = list(segments or ())
        self._seg_by_id = (
            precomputed_seg_by_id
            if precomputed_seg_by_id is not None
            else {segment_stable_id(seg, i): (i, seg) for i, seg in enumerate(self._segments)}
        )
        if duration_ms > 0:
            self._duration_ms = int(duration_ms)
        elif self._segments:
            last = self._segments[-1]
            raw_e = last.get("end_ms") if last.get("end_ms") is not None else last.get("end", 0)
            self._duration_ms = max(self._duration_ms, parse_time_to_ms(raw_e))

    def _save_mode_a_cursor(self) -> None:
        src_ms = (
            int(self._playlist_controller.current_source_ms)
            if self._playlist_controller is not None and self.current_playlist is not None
            else int(self._review_state.review_session.review_position_ms or 0)
        )
        self._review_state.review_session.a_cursor = ModeACursor(
            page=max(0, int(self._current_page)),
            selected_ids=list(self._batch_selected_ids),
            focus_id=self._active_segment_id,
            source_ms=max(0, src_ms),
            filter_key=str(self._active_filter or "ALL"),
            queue_view=str(self._queue_view or "pending"),
        )

    def _save_mode_c_cursor(self) -> None:
        src_ms = (
            int(self._playlist_controller.current_source_ms)
            if self._playlist_controller is not None and self.current_playlist is not None
            else int(self._review_state.review_session.c_cursor.source_ms or 0)
        )
        self._review_state.review_session.c_cursor = ModeCCursor(
            gap_id=self._active_gap_id,
            source_ms=max(0, src_ms),
            marker_id=self._active_marker_id,
        )

    def capture_session_snapshot(self, *, workspace_return_position_ms: Optional[int] = None) -> None:
        """Synchronize live Review session & cursor state into `self._review_state.review_session`."""
        if self._restoring_session or not self._session_active:
            return
        pl = self.current_playlist
        src_ms = (
            int(self._playlist_controller.current_source_ms)
            if self._playlist_controller is not None and pl is not None
            else int(self._review_state.review_session.review_position_ms or 0)
        )
        blk_idx = (
            int(self._playlist_controller.current_block_index)
            if self._playlist_controller is not None and pl is not None
            else int(self._review_state.review_session.block_index or 0)
        )
        rs = self._review_state.review_session
        rs.status = "active"
        rs.session_id = str(self._session_id or rs.session_id or uuid.uuid4().hex)
        rs.mode = str(self._mode or "selected")
        rs.scope_ids = list(self._selected_snapshot_ids) if self._mode in ("selected", "gap_audit") else list(rs.scope_ids)
        rs.batch_selected_ids = list(self._batch_selected_ids)
        rs.active_segment_id = self._active_segment_id
        rs.filter_key = str(self._active_filter or "ALL")
        rs.current_page = max(0, int(self._current_page))
        rs.turn_index = max(0, int(self._turn_index))
        rs.turn_core_start_ms = int(pl.core_start_ms) if (pl is not None and pl.core_start_ms is not None) else None
        rs.turn_core_end_ms = int(pl.core_end_ms) if (pl is not None and pl.core_end_ms is not None) else None
        rs.review_position_ms = max(0, src_ms)
        rs.block_index = max(0, blk_idx)
        rs.padding_budget_ms = int(self.spin_padding_ms.value())
        rs.extra_ranges = list(self._extra_ranges)
        if self._mode == "gap_audit":
            self._save_mode_c_cursor()
        else:
            self._save_mode_a_cursor()
        if workspace_return_position_ms is not None:
            rs.workspace_return_position_ms = max(0, int(workspace_return_position_ms))

    def activate_selection(
        self,
        selected_ids: Sequence[str],
        segments: Sequence[dict],
        duration_ms: int,
        *,
        session_epoch: int | None = None,
        session_id: str = "",
    ) -> bool:
        """Explicit activation path: scope Mode A exclusively to validated `selected_ids`."""
        segs_list = list(segments or ())
        seg_by_id = {segment_stable_id(seg, i): (i, seg) for i, seg in enumerate(segs_list)}
        requested_set = {str(s).strip() for s in (selected_ids or ()) if str(s).strip()}
        valid_ids = [
            segment_stable_id(seg, i)
            for i, seg in enumerate(segs_list)
            if segment_stable_id(seg, i) in requested_set
        ]
        if not valid_ids:
            self.enter_empty_state(clear_playlist=True)
            return False

        if session_epoch is not None and int(session_epoch) <= int(getattr(self, "_deactivated_epoch", 0)):
            return False

        all_already_approved = all(
            (self._review_state.records.get(sid) is not None and self._review_state.records[sid].status == ReviewStatus.APPROVED)
            for sid in valid_ids
        )
        initial_queue_view = "approved" if all_already_approved else "pending"

        self._session_active = True
        self._session_id = str(session_id or uuid.uuid4().hex)
        granted_epoch = (
            int(session_epoch) if session_epoch is not None else (self._active_session_epoch + 1)
        )
        self._active_session_epoch = granted_epoch
        self._last_granted_epoch = max(int(getattr(self, "_last_granted_epoch", 0)), granted_epoch)
        self._mode = "selected"
        self._previous_sub_mode = "selected"
        self._queue_view = initial_queue_view
        self._review_state.mode = "selected"
        # Fresh session: clear stale Mode C snapshot from prior ended session
        self._review_state.review_session.gap_scope = []
        self._review_state.review_session.c_active_region_ids = None
        self._review_state.review_session.gap_markers = []
        self._review_state.review_session.gap_heard_ranges = {}
        self._review_state.review_session.gap_skipped_ids = []
        self._review_state.review_session.c_cursor = ModeCCursor()
        self._gap_scope_target_ids = []
        self._active_gap_id = None
        self._active_marker_id = None
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None
        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)

        self._active_filter = "ALL"
        for k, btn in self._filter_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(k == "ALL")
        with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_pending.setChecked(initial_queue_view == "pending")
            self.btn_queue_approved.setChecked(initial_queue_view == "approved")
        self.btn_requeue_approved.setVisible(initial_queue_view == "approved")
        self.right_stack.setCurrentIndex(0)

        self._current_page = 0
        self._turn_index = 0
        self._extra_ranges = []
        self._hydrate_source_segments(segs_list, duration_ms, precomputed_seg_by_id=seg_by_id)
        self._selected_snapshot_ids = valid_ids
        self._batch_selected_ids = []
        self._review_state.selected_ids = list(valid_ids)
        self._active_segment_id = valid_ids[0]

        with QSignalBlocker(self.combo_mode):
            self.combo_mode.setCurrentIndex(0)
        if hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
        if hasattr(self, "empty_player_placeholder"):
            self.empty_player_placeholder.hide()
        self._set_review_controls_enabled(True)
        self._refresh_gaps_combo()
        self._rebuild_playlist(preserve_position=False)
        self._refresh_table_and_metrics()
        self.capture_session_snapshot()
        return True

    def activate_mode_b(
        self,
        segments: Sequence[dict],
        duration_ms: int,
        *,
        session_epoch: int | None = None,
        session_id: str = "",
    ) -> bool:
        """Explicit activation path for Mode B (Full Timeline Audit) without prior Mode A selection."""
        segs_list = list(segments or ())
        if not segs_list and int(duration_ms or 0) <= 0:
            self.enter_empty_state(clear_playlist=True)
            return False
        if session_epoch is not None and int(session_epoch) <= int(getattr(self, "_deactivated_epoch", 0)):
            return False

        seg_by_id = {segment_stable_id(seg, i): (i, seg) for i, seg in enumerate(segs_list)}
        self._session_active = True
        self._session_id = str(session_id or uuid.uuid4().hex)
        granted_epoch = (
            int(session_epoch) if session_epoch is not None else (self._active_session_epoch + 1)
        )
        self._active_session_epoch = granted_epoch
        self._last_granted_epoch = max(int(getattr(self, "_last_granted_epoch", 0)), granted_epoch)
        self._mode = "timeline_audit"
        self._previous_sub_mode = "timeline_audit"
        self._queue_view = "pending"
        self._review_state.mode = "timeline_audit"
        self._review_state.review_session.gap_scope = []
        self._review_state.review_session.c_active_region_ids = None
        self._review_state.review_session.gap_markers = []
        self._review_state.review_session.gap_heard_ranges = {}
        self._review_state.review_session.gap_skipped_ids = []
        self._review_state.review_session.c_cursor = ModeCCursor()
        self._gap_scope_target_ids = []
        self._active_gap_id = None
        self._active_marker_id = None
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None
        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)

        self._active_filter = "ALL"
        for k, btn in self._filter_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(k == "ALL")
        with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_pending.setChecked(True)
            self.btn_queue_approved.setChecked(False)
        self.btn_requeue_approved.hide()
        self.right_stack.setCurrentIndex(0)

        self._current_page = 0
        self._turn_index = 0
        self._extra_ranges = []
        self._selected_snapshot_ids = []
        self._batch_selected_ids = []
        self._hydrate_source_segments(segs_list, duration_ms, precomputed_seg_by_id=seg_by_id)
        self._review_state.selected_ids = []
        self._active_segment_id = segment_stable_id(segs_list[0], 0) if segs_list else None

        idx_b = self.combo_mode.findData("timeline_audit")
        with QSignalBlocker(self.combo_mode):
            if idx_b >= 0:
                self.combo_mode.setCurrentIndex(idx_b)
        if hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
        if hasattr(self, "empty_player_placeholder"):
            self.empty_player_placeholder.hide()
        self._set_review_controls_enabled(True)
        self._refresh_gaps_combo()
        self._rebuild_playlist(preserve_position=False)
        self._refresh_table_and_metrics()
        self.capture_session_snapshot()
        return True

    def restore_persisted_session(
        self,
        persisted: PersistedReviewSession,
        segments: Sequence[dict],
        duration_ms: int,
        *,
        session_epoch: int,
        seek_now: bool = False,
    ) -> tuple[bool, Optional[str]]:
        """Restore a previously active persisted Review session cleanly in PAUSED state."""
        if int(session_epoch) <= int(getattr(self, "_deactivated_epoch", 0)):
            return False, None
        segs_list = list(segments or ())
        seg_by_id = {segment_stable_id(seg, i): (i, seg) for i, seg in enumerate(segs_list)}

        self._cursor_save_timer.stop()
        self._restoring_session = True
        notice_msg: Optional[str] = None
        try:
            mode = str(persisted.mode or "selected")
            if mode == "selected_block":
                mode = "selected"
            if mode not in ("selected", "timeline_audit", "gap_audit"):
                mode = "selected"

            valid_scope: list[str] = []
            valid_extra = [
                (max(0, int(s)), max(0, int(e)))
                for s, e in (persisted.extra_ranges or ())
                if int(e) > int(s)
            ]
            if duration_ms > 0:
                valid_extra = [
                    (min(s, duration_ms), min(e, duration_ms))
                    for s, e in valid_extra
                    if min(e, duration_ms) > min(s, duration_ms)
                ]

            if mode in ("selected", "gap_audit"):
                req_set = set(persisted.scope_ids or ())
                valid_scope = [
                    segment_stable_id(seg, i)
                    for i, seg in enumerate(segs_list)
                    if segment_stable_id(seg, i) in req_set
                ]
                if mode == "selected" and not valid_scope and not valid_extra and not persisted.gap_scope:
                    self.enter_empty_state(clear_playlist=True)
                    return False, "Các câu phụ đề trong phiên Chế độ A trước đó không còn tồn tại trong dự án."
                if mode == "gap_audit" and not persisted.gap_scope and not valid_scope:
                    self.enter_empty_state(clear_playlist=True)
                    return False, "Không còn dữ liệu gap hợp lệ để khôi phục Chế độ C."
            else:
                if not segs_list and int(duration_ms or 0) <= 0:
                    self.enter_empty_state(clear_playlist=True)
                    return False, "Dự án chưa có dữ liệu phụ đề hoặc thời lượng hợp lệ để khôi phục Chế độ B."

            self._session_active = True
            self._session_id = str(persisted.session_id or uuid.uuid4().hex)
            self._active_session_epoch = int(session_epoch)
            self._last_granted_epoch = max(int(getattr(self, "_last_granted_epoch", 0)), int(session_epoch))
            self._mode = mode
            self._previous_sub_mode = "selected" if valid_scope or mode == "selected" else "timeline_audit"
            self._extra_ranges = list(valid_extra)
            self._hydrate_source_segments(segs_list, duration_ms, precomputed_seg_by_id=seg_by_id)
            self._selected_snapshot_ids = valid_scope
            self._queue_view = "approved" if (persisted.a_cursor.queue_view == "approved" or
                                                   persisted.filter_key == ReviewStatus.APPROVED) else "pending"
            self._mark_state = "IDLE"
            self._marking_gap_id = None
            self._marking_start_ms = None

            budget = max(
                MIN_PADDING_BUDGET_MS,
                min(MAX_PADDING_BUDGET_MS, int(persisted.padding_budget_ms or DEFAULT_PADDING_BUDGET_MS)),
            )
            with QSignalBlocker(self.spin_padding_ms):
                self.spin_padding_ms.setValue(budget)
            idx_mode = self.combo_mode.findData(mode)
            with QSignalBlocker(self.combo_mode):
                if idx_mode >= 0:
                    self.combo_mode.setCurrentIndex(idx_mode)

            # Reconcile Mode C gaps/markers against current segments cleanly
            if self._review_state.review_session.gap_scope:
                self._review_state.reconcile_gap_scope_with_segments(
                    self._segments,
                    duration_ms=self._duration_ms,
                    source_fingerprint=self._review_state.source_fingerprint,
                )

            if mode == "gap_audit":
                self._review_state.recover_unreviewed_markers(
                    self._segments, duration_ms=self._duration_ms,
                    source_fingerprint=self._review_state.source_fingerprint,
                )
                if not self._mode_c_gaps():
                    notice_msg = "Chưa chọn vùng audio. QC cũ vẫn được lưu."

            if mode == "gap_audit":
                self.right_stack.setCurrentIndex(1)
                self._active_gap_id = persisted.c_cursor.gap_id
                self._active_marker_id = persisted.c_cursor.marker_id
                gap = self._ensure_active_gap_selected()
                pl = self._build_mode_c_playlist(gap)
                self._turns = [pl] if pl is not None else []
                self._turn_index = 0
                target_src_ms = max(0, int(persisted.c_cursor.source_ms or persisted.review_position_ms or 0))
                if gap is not None:
                    if gap.gap_id != persisted.c_cursor.gap_id:
                        target_src_ms = gap.start_ms
                        self._active_marker_id = None
                    else:
                        target_src_ms = max(gap.start_ms, min(gap.end_ms, target_src_ms))
                resolved_block = 0
                resolved_src = target_src_ms
                self._update_turn_controls(pl)
                if self._playlist_controller is not None:
                    self._playlist_controller.set_stop_at_block_end(False)
                    self._playlist_controller.load_playlist(
                        pl,
                        initial_block_index=0,
                        initial_source_ms=resolved_src,
                        seek_now=seek_now,
                    )
                if pl is not None and not pl.is_empty and self._playlist_controller is not None:
                    prev_ms = self._playlist_controller.current_preview_ms
                    with QSignalBlocker(self.slider_preview):
                        self.slider_preview.setValue(max(0, min(int(prev_ms), pl.total_preview_ms)))
                    self.lbl_preview_time.setText(
                        f"Preview: {format_mmss(prev_ms)} / {format_mmss(pl.total_preview_ms)}"
                    )
                    self.lbl_source_time.setText(f"Source: {ms_to_srt_str(resolved_src)} ({gap.gap_id if gap else 'Gap'})")
            else:
                self.right_stack.setCurrentIndex(0)
                if self._playlist_controller is not None:
                    self._playlist_controller.set_stop_at_block_end(False)
                if mode == "timeline_audit":
                    self._turns = build_timeline_audit_turns(self._segments, duration_ms=self._duration_ms)
                else:
                    self._turns = self._build_mode_a_turns(budget)
                    self._clear_mode_a_overlay()

                target_src_ms = max(0, int(persisted.review_position_ms or 0))
                if self._duration_ms > 0:
                    target_src_ms = min(self._duration_ms, target_src_ms)

                resolved_turn = 0
                resolved_block = 0
                resolved_src = target_src_ms
                if self._turns:
                    saved_t = max(0, int(persisted.turn_index or 0))
                    if mode == "timeline_audit":
                        found_t = find_turn_index_by_core_time(self._turns, target_src_ms, duration_ms=self._duration_ms)
                        if found_t is None and persisted.turn_core_start_ms is not None:
                            found_t = find_turn_index_by_core_time(
                                self._turns,
                                int(persisted.turn_core_start_ms),
                                duration_ms=self._duration_ms,
                            )
                        resolved_turn = found_t if found_t is not None else min(saved_t, len(self._turns) - 1)
                    else:
                        if saved_t < len(self._turns) and self._turns[saved_t].source_to_preview(target_src_ms, include_end=True) is not None:
                            resolved_turn = saved_t
                        else:
                            matched_t = None
                            for ti, t_pl in enumerate(self._turns):
                                if t_pl.source_to_preview(target_src_ms, include_end=True) is not None:
                                    matched_t = ti
                                    break
                            resolved_turn = matched_t if matched_t is not None else min(saved_t, len(self._turns) - 1)

                    self._turn_index = resolved_turn
                    pl = self._turns[resolved_turn]
                    if pl is not None and not pl.is_empty:
                        mapped = pl.source_to_preview(target_src_ms, include_end=True)
                        if mapped is not None:
                            _p_ms, blk = mapped
                            resolved_block = blk.block_index
                            resolved_src = target_src_ms
                        else:
                            nearest = pl.find_nearest_block_for_source(target_src_ms)
                            if nearest is not None:
                                resolved_block = nearest.block_index
                                resolved_src = nearest.source_start_ms
                                if target_src_ms > 0:
                                    notice_msg = (
                                        f"Vị trí rà soát cũ ({ms_to_srt_str(target_src_ms)}) không còn khớp chính xác — "
                                        f"đã chọn Block #{nearest.block_index + 1} gần nhất (đang tạm dừng)."
                                    )
                            else:
                                resolved_block = 0
                                resolved_src = pl.blocks[0].source_start_ms
                else:
                    self._turn_index = 0
                    pl = None

                self._update_turn_controls(pl)
                if self._playlist_controller is not None:
                    self._playlist_controller.load_playlist(
                        pl,
                        initial_block_index=resolved_block,
                        initial_source_ms=resolved_src,
                        seek_now=seek_now,
                    )
                if pl is not None and not pl.is_empty and self._playlist_controller is not None:
                    prev_ms = self._playlist_controller.current_preview_ms
                    with QSignalBlocker(self.slider_preview):
                        self.slider_preview.setValue(max(0, min(int(prev_ms), pl.total_preview_ms)))
                    self.lbl_preview_time.setText(
                        f"Preview: {format_mmss(prev_ms)} / {format_mmss(pl.total_preview_ms)}"
                    )
                    self.lbl_source_time.setText(f"Source: {ms_to_srt_str(resolved_src)} (B{resolved_block + 1})")

            # Restore queue_view, filter, page, batch selection & focus strictly inside live scope
            self._queue_view = (
                "approved" if persisted.a_cursor.queue_view == "approved" else "pending"
            )
            with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
                self.btn_queue_pending.setChecked(self._queue_view == "pending")
                self.btn_queue_approved.setChecked(self._queue_view == "approved")
            self.btn_requeue_approved.setVisible(self._queue_view == "approved")

            f_key = str(persisted.filter_key or "ALL")
            if f_key == ReviewStatus.APPROVED:
                self._queue_view = "approved"
                f_key = "ALL"
            if f_key not in self._filter_buttons:
                f_key = "ALL"
            self._active_filter = f_key
            for k, btn in self._filter_buttons.items():
                with QSignalBlocker(btn):
                    btn.setChecked(k == f_key)
            self._current_page = max(0, int(persisted.current_page or 0))

            allowed = set(self._ordered_session_ids())
            self._batch_selected_ids = [
                sid for sid in (persisted.batch_selected_ids or ()) if sid in allowed and sid in self._seg_by_id
            ]
            if persisted.active_segment_id and persisted.active_segment_id in allowed and persisted.active_segment_id in self._seg_by_id:
                self._active_segment_id = persisted.active_segment_id
            elif self._batch_selected_ids:
                self._active_segment_id = self._batch_selected_ids[0]
            else:
                ordered = self._ordered_session_ids()
                self._active_segment_id = ordered[0] if ordered else None

            if hasattr(self, "lbl_empty_state_msg"):
                self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
            self._set_review_controls_enabled(True)
            self._refresh_gaps_combo()
            self._refresh_table_and_metrics()
            if mode == "gap_audit":
                self._refresh_mode_c_ui()
            self.sync_player_surface_state()
            if notice_msg:
                self._show_notice(notice_msg)
        finally:
            self._restoring_session = False

        self.capture_session_snapshot()
        return True, notice_msg

    def refresh_active_scope(
        self,
        segments: Sequence[dict],
        *,
        duration_ms: int = 0,
        preserve_position: bool = True,
        added_segment_id: Optional[str] = None,
    ) -> bool:
        """Update live Studio segments inside an already-active Review session without pulling extra rows."""
        if not self._session_active:
            return False
        self._hydrate_source_segments(segments, duration_ms)
        if added_segment_id:
            aid = str(added_segment_id).strip()
            if aid and aid in self._seg_by_id:
                scope_set = set(self._selected_snapshot_ids) | {aid}
                self._selected_snapshot_ids = [
                    segment_stable_id(seg, i)
                    for i, seg in enumerate(self._segments)
                    if segment_stable_id(seg, i) in scope_set
                ]
                self._active_segment_id = aid
        else:
            self._selected_snapshot_ids = [
                sid for sid in self._selected_snapshot_ids if sid in self._seg_by_id
            ]
        self._review_state.selected_ids = list(self._selected_snapshot_ids)

        allowed = set(self._ordered_session_ids())
        removed_from_batch = [sid for sid in self._batch_selected_ids if sid not in allowed]
        if removed_from_batch:
            self._batch_selected_ids = [sid for sid in self._batch_selected_ids if sid in allowed]
            self._show_notice(
                f"Đã loại {len(removed_from_batch)} câu khỏi danh sách chọn xuất vì dữ liệu nguồn vừa xóa hoặc ngoài phạm vi."
            )

        if self._mode == "selected" and not self._selected_snapshot_ids and not self._review_state.review_session.gap_scope:
            self.enter_empty_state(clear_playlist=True)
            return False

        self._refresh_gaps_combo()
        if self._mode == "gap_audit":
            gap = self._ensure_active_gap_selected()
            old_src = self._playlist_controller.current_source_ms if self._playlist_controller is not None else None
            if self._mark_state == "MARKING":
                self.cancel_active_marking("Dữ liệu nguồn vừa cập nhật; hãy đánh dấu lại.")
            self._select_gap(gap.gap_id if gap else None, initial_source_ms=old_src, seek_now=preserve_position)
        else:
            self._rebuild_playlist(preserve_position=preserve_position)
        self._refresh_table_and_metrics()
        return True

    def sync_segments(
        self,
        segments: Sequence[dict],
        *,
        duration_ms: int = 0,
        selected_ids: Optional[Sequence[str]] = None,
        preserve_position: bool = True,
    ) -> None:
        """Backward-compatible wrapper: activates ONLY when `selected_ids` is provided; otherwise requires active session."""
        if selected_ids is not None:
            self.activate_selection(selected_ids, segments, duration_ms)
            return
        self.refresh_active_scope(segments, duration_ms=duration_ms, preserve_position=preserve_position)

    def load_selected_snapshot(self, selected_ids: Sequence[str], segments: Sequence[dict], duration_ms: int) -> bool:
        """Invoked when user sends selected subtitles from Studio Workspace into Review Mode A."""
        return self.activate_selection(selected_ids, segments, duration_ms)

    def _scope_time_bounds_ms(self) -> Optional[tuple[int, int]]:
        mins: list[int] = []
        maxs: list[int] = []
        for sid in (self._mode_a_preview_ids() if self._mode == "selected" else self._selected_snapshot_ids):
            pair = self._seg_by_id.get(sid)
            if pair is None:
                continue
            _i, seg = pair
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            s_ms, e_ms = parse_time_to_ms(raw_s), parse_time_to_ms(raw_e)
            if e_ms > s_ms:
                mins.append(s_ms)
                maxs.append(e_ms)
        if not mins or not maxs:
            return None
        return min(mins), max(maxs)

    def _refresh_gaps_combo(self) -> None:
        if not self._session_active:
            with QSignalBlocker(self.combo_gaps):
                self.combo_gaps.clear()
                self.combo_gaps.addItem("Khoảng trống...", None)
            self._sync_top_bar_control_widths()
            return

        gaps = find_uncovered_gaps(self._segments, duration_ms=self._duration_ms, min_gap_ms=1000)
        if self._mode == "selected":
            bounds = self._scope_time_bounds_ms()
            budget = int(self.spin_padding_ms.value())
            allowed_intervals: list[tuple[int, int]] = list(self._extra_ranges) if self._mode_a_preview_ids() else []
            if bounds is not None:
                allowed_intervals.append((max(0, bounds[0] - budget), bounds[1] + budget))
            for blk in (self.current_playlist.blocks if self.current_playlist and self._mode_a_preview_ids() else ()):
                allowed_intervals.append((blk.source_start_ms, blk.source_end_ms))
            if allowed_intervals:
                gaps = [
                    (gs, ge)
                    for gs, ge in gaps
                    if any(gs < ae and ge > as_ for as_, ae in allowed_intervals)
                ]
            else:
                gaps = []
        with QSignalBlocker(self.combo_gaps):
            self.combo_gaps.clear()
            self.combo_gaps.addItem(f"Khoảng trống ({len(gaps)})...", None)
            for s, e in gaps[:60]:
                self.combo_gaps.addItem(f"Gap {format_mmss(s)}–{format_mmss(e)} ({(e - s) / 1000:.1f}s)", (s, e))
        self._sync_top_bar_control_widths()

    def sync_player_surface_state(self) -> None:
        """Keep video surface, source/preview readouts and transport aligned with active playlist."""
        pl = self.current_playlist
        has_playlist = bool(self._session_active and pl is not None and not pl.is_empty)
        host_layout = self.review_player_host.layout() if hasattr(self, "review_player_host") else None
        if host_layout is not None:
            for i in range(host_layout.count()):
                item = host_layout.itemAt(i)
                w = item.widget() if item is not None else None
                if w is not None and w is not getattr(self, "empty_player_placeholder", None):
                    w.setVisible(has_playlist)

        is_c = self._mode == "gap_audit"
        self.combo_gaps.setEnabled(self._session_active and not is_c)
        self.spin_padding_ms.setEnabled(self._session_active and not is_c)
        if has_playlist:
            if hasattr(self, "lbl_empty_state_msg"):
                self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
            if hasattr(self, "empty_player_placeholder"):
                self.empty_player_placeholder.hide()
            for ctrl in (
                self.btn_play_pause,
                self.btn_replay_block,
                self.slider_preview,
                self.btn_confirm_turn_range,
                self.btn_expand_context,
            ):
                ctrl.setEnabled(True)
            self.btn_confirm_turn_range.setEnabled(not is_c)
            self.btn_expand_context.setEnabled(not is_c)
            return

        if self._session_active and self._mode == "selected":
            if hasattr(self, "lbl_empty_state_msg"):
                if self._selected_snapshot_ids and self._queue_view == "pending":
                    self.lbl_empty_state_msg.setText(
                        "Không còn phụ đề cần rà soát.\n"
                        "Nếu còn gap cần xử lý, mở Chế độ C. Các đoạn đã đánh dấu vẫn được giữ."
                    )
                else:
                    self.lbl_empty_state_msg.setText("Không có phụ đề trong hàng đợi đang xem.")
        elif self._session_active and is_c and hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText("Chưa có vùng audio đang phát. Về A để gửi câu hoặc mở vùng C đã lưu.")
        elif hasattr(self, "lbl_empty_state_msg"):
            self.lbl_empty_state_msg.setText(self._DEFAULT_EMPTY_MESSAGE)
        if hasattr(self, "empty_player_placeholder"):
            self.empty_player_placeholder.show()

        self.lbl_turn_info.setText("Đợt 0 / 0")
        self.lbl_preview_time.setText("Preview: 00:00 / 00:00")
        self.lbl_source_time.setText("Source: --")
        self.mini_timeline.set_playhead_preview_ms(0)
        self.lbl_review_notice.hide()
        with QSignalBlocker(self.slider_preview):
            self.slider_preview.setRange(0, 0)
            self.slider_preview.setValue(0)
        self.btn_play_pause.setIcon(get_icon("play", "#FFFFFF", 15))
        self.btn_retry_seek.hide()
        self._review_state.review_position_ms = 0
        self._review_state.block_index = 0
        if self._playlist_controller is not None:
            vp = getattr(self._playlist_controller, "video_player", None)
            overlay = getattr(vp, "subtitle_overlay", None) if vp is not None else None
            if overlay is not None and hasattr(overlay, "clear_subtitle") and vp.get_playback_mode() == "review":
                try:
                    overlay.clear_subtitle()
                except Exception:
                    pass
        for ctrl in (
            self.btn_play_pause,
            self.btn_replay_block,
            self.slider_preview,
            self.btn_confirm_turn_range,
            self.btn_expand_context,
            self.btn_prev_turn,
            self.btn_next_turn,
        ):
            ctrl.setEnabled(False)

    def _mode_a_preview_ids(self) -> list[str]:
        """Playback scope follows the QC queue, never the current page/chip."""
        approved_view = self._queue_view == "approved"
        records = self._review_state.records
        return sorted((sid for sid in self._selected_snapshot_ids
                       if sid in self._seg_by_id and
                       ((records.get(sid) is not None and
                         records[sid].status == ReviewStatus.APPROVED) == approved_view)),
                      key=lambda sid: self._seg_by_id[sid][0])

    def review_overlay_segments(self):
        """None means normal full-source rendering (B/C); [] means no Review overlay."""
        if not self._session_active:
            return []
        if self._mode != "selected":
            return None
        return self._mode_a_preview_segments

    def _build_mode_a_turns(self, budget: int) -> list[VirtualPreviewPlaylist]:
        ids = self._mode_a_preview_ids()
        self._mode_a_preview_key = (self._queue_view, tuple(ids))
        # Preserve canonical identities even for imported rows without an explicit id.
        self._mode_a_preview_segments = [dict(self._seg_by_id[sid][1], id=sid) for sid in ids]
        if not ids:
            return []
        # The full source track remains the padding/neighbor authority. Explicit
        # context ranges must not resurrect an approved subtitle in the pending queue.
        cuts = []
        if self._queue_view == "pending":
            for sid, (_idx, seg) in self._seg_by_id.items():
                rec = self._review_state.records.get(sid)
                if rec is not None and rec.status == ReviewStatus.APPROVED:
                    cuts.append((parse_time_to_ms(seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)),
                                 parse_time_to_ms(seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0))))
        extras = [span for a, b in self._extra_ranges
                  for span in uncovered_subranges(a, b, cuts)]
        return build_selected_mode_playlists(
            self._segments, ids, duration_ms=self._duration_ms,
            budget_ms=budget, extra_ranges=extras, max_turn_duration_ms=120_000,
        )

    def _clear_mode_a_overlay(self) -> None:
        ctrl = self._playlist_controller
        vp = getattr(ctrl, "video_player", None)
        if vp is not None and vp.get_playback_mode() == "review":
            vp._current_playback_sub = None
            vp.subtitle_overlay.clear_subtitle()

    def _rebuild_playlist(self, *, preserve_position: bool = True,
                          target_segment_id: Optional[str] = None) -> None:
        if not self._session_active:
            self._turns = []
            self._turn_index = 0
            return
        old_source_ms = (
            self._playlist_controller.current_source_ms
            if self._playlist_controller is not None
            else self._review_state.review_position_ms
        )
        budget = int(self.spin_padding_ms.value())
        self._review_state.padding_budget_ms = budget

        if self._mode == "timeline_audit":
            self._turns = build_timeline_audit_turns(
                self._segments,
                duration_ms=self._duration_ms,
            )
        else:
            self._turns = self._build_mode_a_turns(budget)
            self._clear_mode_a_overlay()
            self._set_playing_segment_highlight(None)
            # Select the next remaining subtitle after QC. Otherwise keep the
            # current source only if it belongs to the rebuilt playlist.
            target = None
            if target_segment_id in self._mode_a_preview_ids():
                seg = self._seg_by_id[target_segment_id][1]
                target = parse_time_to_ms(seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0))
            elif preserve_position:
                target = old_source_ms
            self._turn_index = max(0, min(self._turn_index, len(self._turns) - 1))
            mapped = None
            if target is not None:
                for ti, turn in enumerate(self._turns):
                    mapped = turn.source_to_preview(target)
                    if mapped is not None:
                        self._turn_index = ti
                        break
            pl = self.current_playlist
            if not pl or pl.is_empty:
                self._turns = []
                self._turn_index = 0
                pl = None
            self._review_state.turn_index = self._turn_index
            self._update_turn_controls(pl)
            if self._playlist_controller is not None:
                if pl is None:
                    self._playlist_controller.load_playlist(None)
                else:
                    block = mapped[1] if mapped is not None else pl.blocks[0]
                    src = target if mapped is not None else block.source_start_ms
                    self._playlist_controller.load_playlist(
                        pl, initial_block_index=block.block_index,
                        initial_source_ms=src, seek_now=True,
                    )
            self._sync_mini_timeline()
            self.sync_player_surface_state()
            return

        if not self._turns:
            self._turn_index = 0
        else:
            self._turn_index = max(0, min(self._turn_index, len(self._turns) - 1))
        self._review_state.turn_index = self._turn_index

        pl = self.current_playlist
        self._update_turn_controls(pl)

        if self._playlist_controller is not None:
            should_seek_start = (not preserve_position) and pl is not None and not pl.is_empty
            self._playlist_controller.load_playlist(pl, initial_block_index=0, seek_now=should_seek_start)
            if preserve_position and pl is not None and not pl.is_empty:
                if pl.source_to_preview(old_source_ms) is not None:
                    self._playlist_controller.seek_to_source(old_source_ms, auto_play=False)
                else:
                    if old_source_ms > 0:
                        nearest = pl.find_nearest_block_for_source(old_source_ms)
                        if nearest is not None:
                            self._show_notice(
                                f"Vị trí cũ ({ms_to_srt_str(old_source_ms)}) không còn nằm trong playlist mới — "
                                f"đang tạm dừng. Bấm Play hoặc chọn Block #{nearest.block_index + 1}."
                            )
                    else:
                        self._playlist_controller.seek_to_source(pl.blocks[0].source_start_ms, auto_play=False)
        self._sync_mini_timeline()
        self.sync_player_surface_state()

    def _update_turn_controls(self, pl: Optional[VirtualPreviewPlaylist]) -> None:
        total_turns = max(1, len(self._turns))
        self.lbl_turn_info.setText(f"Đợt {self._turn_index + 1} / {total_turns}")
        self.btn_prev_turn.setEnabled(self._turn_index > 0)
        self.btn_next_turn.setEnabled(self._turn_index < total_turns - 1)

        total_ms = pl.total_preview_ms if pl else 0
        with QSignalBlocker(self.slider_preview):
            self.slider_preview.setRange(0, max(0, total_ms))
            self.slider_preview.setValue(0)
        self.lbl_preview_time.setText(f"Preview: 00:00 / {format_mmss(total_ms)}")

        # Show boundary warning if Mode B turn bisects a subtitle
        warnings: list[str] = []
        if pl is not None:
            for blk in pl.blocks:
                warnings.extend(blk.boundary_warning_ids)
        if warnings:
            self._show_notice(
                f"⚠️ Có {len(warnings)} phụ đề vắt qua biên đợt (đã giữ overlap 2s để rà soát biên)."
            )
        else:
            self.lbl_review_notice.hide()

    def _show_notice(self, message: str) -> None:
        self.lbl_review_notice.setText(message)
        self.lbl_review_notice.show()

    def _sync_mini_timeline(self) -> None:
        status_map = {sid: rec.status for sid, rec in self._review_state.records.items()}
        self.mini_timeline.set_playlist_data(
            self.current_playlist,
            segments=(self._mode_a_preview_segments if self._mode == "selected" else self._segments),
            status_map=status_map,
            reviewed_ranges=self._review_state.reviewed_ranges,
            missing_issues=self._review_state.missing_speech_issues,
        )
        if self._mode == "gap_audit" and self._active_gap_id:
            gap_markers = self._review_state.get_gap_markers(self._active_gap_id)
            live_range = None
            if (
                self._mark_state == "MARKING"
                and self._marking_gap_id == self._active_gap_id
                and self._marking_start_ms is not None
            ):
                cur_ms = (
                    int(self._playlist_controller.current_source_ms)
                    if self._playlist_controller is not None
                    else self._marking_start_ms
                )
                live_range = (self._marking_start_ms, max(self._marking_start_ms, cur_ms))
            heard = self._review_state.review_session.gap_heard_ranges.get(self._active_gap_id, ())
            self.mini_timeline.set_gap_audit_overlays(
                gap_markers,
                active_marker_id=self._active_marker_id,
                live_mark_range=live_range,
                heard_ranges=heard,
            )
        else:
            self.mini_timeline.set_gap_audit_overlays(())
        self.mini_timeline.set_playing_segment_id(
            self._playing_segment_id if self._mode in ("selected", "timeline_audit") else None
        )

    def _find_segment_id_at_source_ms(self, source_ms: int) -> Optional[str]:
        pos = int(source_ms)
        visible_preview_ids = set(self._mode_a_preview_ids()) if self._mode == "selected" else None
        for sid in self._current_page_ids:
            if visible_preview_ids is not None and sid not in visible_preview_ids:
                continue
            pair = self._seg_by_id.get(sid)
            if pair is None:
                continue
            _i, seg = pair
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            s_ms, e_ms = parse_time_to_ms(raw_s), parse_time_to_ms(raw_e)
            if s_ms <= pos < e_ms:
                return sid
        source_segments = self._mode_a_preview_segments if self._mode == "selected" else self._segments
        for idx, seg in enumerate(source_segments):
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            s_ms, e_ms = parse_time_to_ms(raw_s), parse_time_to_ms(raw_e)
            if s_ms <= pos < e_ms:
                return segment_stable_id(seg, idx)
        return None

    def _apply_table_row_playing_style(self, row: int, sid: str, is_playing: bool) -> None:
        if row < 0 or row >= self.table.rowCount():
            return
        pair = self._seg_by_id.get(sid)
        stt_str = str(pair[1].get("stt", pair[0] + 1)) if pair is not None else ""
        bg = QBrush(QColor(56, 189, 248, 38)) if is_playing else QBrush()
        for col in range(4):
            item = self.table.item(row, col)
            if item is None:
                continue
            item.setBackground(bg)
            f = QFont(item.font())
            f.setBold(is_playing and col in (0, 2, 3))
            item.setFont(f)
            if col == 0:
                item.setText(f"▶ {stt_str}" if is_playing else stt_str)
                item.setForeground(QColor("#38BDF8") if is_playing else QBrush())
            elif col in (1, 2):
                item.setForeground(QColor("#E0F2FE") if is_playing else QBrush())

    def _set_playing_segment_highlight(self, sid: Optional[str]) -> None:
        norm = str(sid) if sid else None
        if norm == self._playing_segment_id:
            return
        prev = self._playing_segment_id
        self._playing_segment_id = norm
        if prev and prev in self._current_page_ids:
            self._apply_table_row_playing_style(self._current_page_ids.index(prev), prev, False)
        if norm and norm in self._current_page_ids:
            row = self._current_page_ids.index(norm)
            self._apply_table_row_playing_style(row, norm, True)
            item0 = self.table.item(row, 0)
            if item0 is not None:
                self.table.scrollToItem(item0)
        self.mini_timeline.set_playing_segment_id(
            norm if self._mode in ("selected", "timeline_audit") else None
        )

    # ------------------------------------------------------------------
    # Filtering, Pagination (20/page) & Pending Queue Render (V1.5)
    # ------------------------------------------------------------------

    def set_filter(self, filter_key: str) -> None:
        if not self._session_active:
            return
        if filter_key == ReviewStatus.APPROVED:
            self._queue_view = "approved"
            self._active_filter = "ALL"
            with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
                self.btn_queue_pending.setChecked(False)
                self.btn_queue_approved.setChecked(True)
            self.btn_requeue_approved.show()
            for k, btn in self._filter_buttons.items():
                with QSignalBlocker(btn):
                    btn.setChecked(k == "ALL")
        else:
            self._queue_view = "pending"
            self._active_filter = filter_key
            with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
                self.btn_queue_pending.setChecked(True)
                self.btn_queue_approved.setChecked(False)
            self.btn_requeue_approved.hide()
            for k, btn in self._filter_buttons.items():
                with QSignalBlocker(btn):
                    btn.setChecked(k == filter_key)
        self._current_page = 0
        self._refresh_table_and_metrics()
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _matches_filter(self, sid: str) -> bool:
        rec = self._review_state.records.get(sid)
        st = rec.status if rec is not None else ReviewStatus.PENDING
        tags = rec.issue_tags if rec is not None else []
        if self._queue_view == "approved":
            return st == ReviewStatus.APPROVED
        # Active pending queue view strictly excludes APPROVED items (T01-T04)
        if st == ReviewStatus.APPROVED:
            return False
        f = self._active_filter
        if f == "ALL":
            return True
        if f == "UNREVIEWED":
            return st in (ReviewStatus.PENDING, ReviewStatus.PREVIEWED)
        if f == ReviewStatus.RECHECK:
            return st == ReviewStatus.RECHECK
        if f == ISSUE_TAG_MISSING_SPEECH:
            return st == ReviewStatus.MISSING_SPEECH or ISSUE_TAG_MISSING_SPEECH in tags
        return f in tags

    @staticmethod
    def _format_qc_cell_status(rec) -> tuple[str, str]:
        st = rec.status if rec is not None else ReviewStatus.PENDING
        tags = rec.issue_tags if rec is not None else []
        if st == ReviewStatus.NEEDS_FIX:
            if ISSUE_TAG_EXTRA_SUB in tags:
                return ("Thừa sub / K.thoại", "#FCA5A5")
            if ISSUE_TAG_WRONG_TEXT in tags:
                return ("Sai chữ", "#FB7185")
            if ISSUE_TAG_WRONG_TIMING in tags:
                return ("Sai timing", "#FB7185")
            if ISSUE_TAG_STYLE_ERROR in tags:
                return ("Lỗi style (cũ)", "#F472B6")
        return _STATUS_LABELS.get(st, ("Chưa duyệt", "#94A3B8"))

    def _refresh_table_and_metrics(self) -> None:
        if not self._session_active:
            return
        splitter_sizes = self.main_splitter.sizes()
        if self._mode in ("selected", "gap_audit"):
            scope_ids = [sid for sid in self._selected_snapshot_ids if sid in self._seg_by_id]
        else:
            scope_ids = [segment_stable_id(seg, idx) for idx, seg in enumerate(self._segments)]

        pending_cnt = 0
        approved_cnt = 0
        for sid in scope_ids:
            rec = self._review_state.records.get(sid)
            if rec is not None and rec.status == ReviewStatus.APPROVED:
                approved_cnt += 1
            else:
                pending_cnt += 1
        self.btn_queue_pending.setText(f"Đang rà soát ({pending_cnt})")
        self.btn_queue_approved.setText(f"Đã trả về Workspace ({approved_cnt})")

        scope_set = set(scope_ids)
        self._filtered_ids = [sid for sid in scope_ids if self._matches_filter(sid)]
        filtered_set = set(self._filtered_ids)
        total_filtered = len(self._filtered_ids)
        total_pages = max(1, math.ceil(total_filtered / self._page_size))
        self._current_page = max(0, min(self._current_page, total_pages - 1))
        self._review_state.current_page = self._current_page

        start = self._current_page * self._page_size
        page_ids = self._filtered_ids[start : start + self._page_size]
        self._current_page_ids = list(page_ids)
        if self._active_segment_id not in filtered_set:
            self._active_segment_id = page_ids[0] if page_ids else (self._filtered_ids[0] if self._filtered_ids else None)
        elif self._active_segment_id not in scope_set:
            self._active_segment_id = page_ids[0] if page_ids else None

        self.lbl_page_info.setText(f"Trang {self._current_page + 1} / {total_pages} ({total_filtered} câu)")
        self.btn_page_prev.setEnabled(self._current_page > 0)
        self.btn_page_next.setEnabled(self._current_page < total_pages - 1)

        self._syncing_table_selection = True
        try:
            with QSignalBlocker(self.table):
                self.table.setRowCount(len(page_ids))
                for row, sid in enumerate(page_ids):
                    pair = self._seg_by_id.get(sid)
                    if pair is None:
                        continue
                    idx, seg = pair
                    raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
                    raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
                    s_ms, e_ms = parse_time_to_ms(raw_s), parse_time_to_ms(raw_e)

                    rec = self._review_state.records.get(sid)
                    st_label, st_color = self._format_qc_cell_status(rec)

                    item_stt = QTableWidgetItem(str(seg.get("stt", idx + 1)))
                    item_stt.setData(Qt.UserRole, sid)
                    item_time = QTableWidgetItem(f"{format_mmss(s_ms)} → {format_mmss(e_ms)}")
                    item_text = QTableWidgetItem(str(seg.get("text", "") or "").replace("\n", " "))
                    item_status = QTableWidgetItem(st_label)
                    item_status.setForeground(QColor(st_color))

                    self.table.setItem(row, 0, item_stt)
                    self.table.setItem(row, 1, item_time)
                    self.table.setItem(row, 2, item_text)
                    self.table.setItem(row, 3, item_status)
                    if self._playing_segment_id and sid == self._playing_segment_id:
                        self._apply_table_row_playing_style(row, sid, True)
        finally:
            self._syncing_table_selection = False

        self._sync_table_selection_to_batch()
        self._update_batch_selection_ui()
        self._refresh_metrics_labels()
        self._load_active_segment_into_quick_editor()
        if self._mode == "selected":
            key = (self._queue_view, tuple(self._mode_a_preview_ids()))
            if key != self._mode_a_preview_key:
                self._rebuild_playlist(preserve_position=True, target_segment_id=self._active_segment_id)
                self._refresh_gaps_combo()
            else:
                self._sync_mini_timeline()
            has_preview = bool(self.current_playlist and not self.current_playlist.is_empty)
            self.btn_add_missing.setEnabled(has_preview)
            self.btn_flag_missing.setEnabled(has_preview)
            self.combo_gaps.setEnabled(has_preview)
        else:
            self._sync_mini_timeline()
            self.btn_add_missing.setEnabled(self._mode != "gap_audit")
            self.combo_gaps.setEnabled(self._mode != "gap_audit")
        if len(splitter_sizes) == 2 and all(size > 0 for size in splitter_sizes):
            self.main_splitter.setSizes(splitter_sizes)

    def _refresh_metrics_labels(self) -> Optional[ReviewMetrics]:
        if not self._session_active:
            self.lbl_approved_progress.setText("Chưa có phiên")
            self.lbl_coverage_progress.setText("Phủ timeline: N/A")
            return None
        metrics = self._review_state.compute_metrics(self._segments, self._duration_ms)
        if self._mode == "selected":
            scope_ids = [sid for sid in self._selected_snapshot_ids if sid in self._seg_by_id]
            scope_total = len(scope_ids)
            if scope_total <= 0:
                self.lbl_approved_progress.setText("Duyệt nhóm: N/A")
            else:
                scope_approved = sum(
                    1
                    for sid in scope_ids
                    if (self._review_state.records.get(sid) is not None and self._review_state.records[sid].status == ReviewStatus.APPROVED)
                )
                pct = (scope_approved / float(scope_total)) * 100.0
                self.lbl_approved_progress.setText(
                    f"Duyệt nhóm: {scope_approved}/{scope_total} ({pct:.0f}%)"
                )
        elif metrics.approved_ratio is None:
            self.lbl_approved_progress.setText("Duyệt câu: N/A")
        else:
            pct = metrics.approved_ratio * 100.0
            self.lbl_approved_progress.setText(
                f"Duyệt câu: {metrics.approved_count}/{metrics.total_subtitles} ({pct:.0f}%)"
            )
        if metrics.coverage_ratio is None:
            self.lbl_coverage_progress.setText("Phủ timeline: N/A")
        else:
            cov = metrics.coverage_ratio * 100.0
            self.lbl_coverage_progress.setText(f"Phủ timeline: {cov:.0f}%")
        return metrics

    def prev_page(self) -> None:
        if not self._session_active:
            return
        if self._current_page > 0:
            self._current_page -= 1
            self._refresh_table_and_metrics()
            if not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()

    def next_page(self) -> None:
        if not self._session_active:
            return
        total_pages = max(1, math.ceil(len(self._filtered_ids) / self._page_size))
        if self._current_page < total_pages - 1:
            self._current_page += 1
            self._refresh_table_and_metrics()
            if not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()

    def _load_active_segment_into_quick_editor(self) -> None:
        sid = self._active_segment_id if self._session_active else None
        allowed = set(self._ordered_session_ids()) if self._session_active else set()
        pair = self._seg_by_id.get(sid) if (sid and sid in allowed) else None
        if pair is None:
            with QSignalBlocker(self.edit_start), QSignalBlocker(self.edit_end), QSignalBlocker(self.edit_text), QSignalBlocker(self.edit_note):
                self.edit_start.clear()
                self.edit_end.clear()
                self.edit_text.clear()
                self.edit_note.clear()
            self._loaded_focus_note = ""
            self._note_dirty_by_user = False
            self.btn_apply_edit.setEnabled(False)
            self.btn_open_studio.setEnabled(False)
            self._update_batch_selection_ui()
            return
        _idx, seg = pair
        self.btn_apply_edit.setEnabled(True)
        self.btn_open_studio.setEnabled(True)
        raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
        raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
        with QSignalBlocker(self.edit_start), QSignalBlocker(self.edit_end), QSignalBlocker(self.edit_text), QSignalBlocker(self.edit_note):
            self.edit_start.setText(ms_to_srt_str(parse_time_to_ms(raw_s)))
            self.edit_end.setText(ms_to_srt_str(parse_time_to_ms(raw_e)))
            self.edit_text.setPlainText(str(seg.get("text", "") or ""))
            rec = self._review_state.records.get(sid)
            loaded_note = rec.note if rec is not None else ""
            self.edit_note.setText(loaded_note)
        self._loaded_focus_note = loaded_note
        self._note_dirty_by_user = False
        self._update_batch_selection_ui()

    def has_unsaved_quick_edit(self) -> bool:
        """Return True when the active quick editor holds unapplied edits compared to live data."""
        if not self._session_active or not self._active_segment_id:
            return False
        pair = self._seg_by_id.get(self._active_segment_id)
        if pair is None:
            return False
        _idx, seg = pair
        raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
        raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
        orig_s = ms_to_srt_str(parse_time_to_ms(raw_s))
        orig_e = ms_to_srt_str(parse_time_to_ms(raw_e))
        orig_text = str(seg.get("text", "") or "")
        return (
            self.edit_start.text().strip() != orig_s
            or self.edit_end.text().strip() != orig_e
            or self.edit_text.toPlainText() != orig_text
        )

    def _activate_turn(self, target_index: int, *, seek_now: bool = False) -> bool:
        """Switch to `target_index` cleanly without rebuilding all turns or touching selection."""
        if not self._turns:
            return False
        clamped = max(0, min(int(target_index), len(self._turns) - 1))
        if self._playlist_controller is not None:
            self._playlist_controller.cancel(pause=True)
        self._turn_index = clamped
        self._review_state.turn_index = clamped
        pl = self.current_playlist
        self._update_turn_controls(pl)
        if self._playlist_controller is not None:
            self._playlist_controller.load_playlist(pl, initial_block_index=0, seek_now=seek_now)
        self._sync_mini_timeline()
        return True

    def navigate_to_segment(self, segment_id: str, *, auto_play: bool = False) -> bool:
        """Navigate playhead to `segment_id`; in Mode B auto-jumps to the owning core turn."""
        if not self._session_active:
            return False
        sid = str(segment_id or "").strip()
        pair = self._seg_by_id.get(sid)
        if pair is None or self._playlist_controller is None:
            self._show_notice("⚠️ Không tìm thấy câu phụ đề trong dữ liệu phiên hiện tại.")
            return False
        _idx, seg = pair
        raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
        s_ms = parse_time_to_ms(raw_s)
        if s_ms < 0 or (self._duration_ms > 0 and s_ms > self._duration_ms):
            self._show_notice(
                f"⚠️ Mốc thời gian của câu ({ms_to_srt_str(s_ms)}) nằm ngoài thời lượng timeline hợp lệ."
            )
            return False

        self._active_segment_id = sid
        self._load_active_segment_into_quick_editor()

        if self._mode == "timeline_audit":
            target_turn = find_turn_index_by_core_time(self._turns, s_ms, duration_ms=self._duration_ms)
            if target_turn is None:
                self._show_notice(
                    f"⚠️ Không tìm thấy đợt Chế độ B chứa mốc {ms_to_srt_str(s_ms)} trong timeline hợp lệ."
                )
                return False
            if target_turn != self._turn_index:
                self._activate_turn(target_turn, seek_now=False)
            ok = self._playlist_controller.seek_to_source(s_ms, auto_play=auto_play)
            if ok:
                pl = self.current_playlist
                has_boundary_warn = bool(pl and any(b.boundary_warning_ids for b in pl.blocks))
                if not has_boundary_warn:
                    self.lbl_review_notice.hide()
                return True
            self._show_notice(
                "⚠️ Không thể điều hướng tới câu này (kiểm tra quyền phát Rà soát hoặc trạng thái video)."
            )
            return False

        # Mode A: seek inside Mode A turns only (never silently switches to Mode B!)
        if self._playlist_controller.seek_to_source(s_ms, auto_play=auto_play):
            self.lbl_review_notice.hide()
            return True
        for t_idx, turn_pl in enumerate(self._turns):
            if turn_pl.source_to_preview(s_ms, include_end=True) is not None:
                self._activate_turn(t_idx, seek_now=False)
                if self._playlist_controller.seek_to_source(s_ms, auto_play=auto_play):
                    self.lbl_review_notice.hide()
                    return True
                break
        self._show_notice(
            "Câu này nằm ngoài phạm vi Chế độ A hiện tại — hãy gửi thêm câu từ Workspace, bấm '+ Mở rộng ngữ cảnh', hoặc chuyển sang Chế độ B."
        )
        return False

    # ------------------------------------------------------------------
    # UI Event Handlers & Mode C Gap Audit / Mark-and-Lock (V1.5)
    # ------------------------------------------------------------------

    def _on_mode_changed(self, _index: int) -> None:
        if not self._session_active:
            return
        new_mode = str(self.combo_mode.currentData() or "selected")
        if self._mark_state == "MARKING" and new_mode != self._mode:
            with QSignalBlocker(self.combo_mode):
                self.combo_mode.setCurrentIndex(self.combo_mode.findData(self._mode))
            self._show_notice("Hãy chốt hoặc hủy marker trước khi đổi chế độ.")
            return
        if new_mode == self._mode:
            return
        if new_mode == "gap_audit":
            self._choose_audio_audit_scope()
            return
        was_gap_audit = self._mode == "gap_audit"
        if was_gap_audit and new_mode == "selected":
            self.return_to_mode_a()
            return
        if was_gap_audit:
            self.cancel_active_marking()
            self._save_mode_c_cursor()
            if self._playlist_controller is not None:
                self._playlist_controller.set_stop_at_block_end(False)
        else:
            self._save_mode_a_cursor()

        self._mode = new_mode
        self._previous_sub_mode = new_mode
        self._review_state.mode = new_mode
        self.right_stack.setCurrentIndex(0)
        self._turn_index = 0
        self._rebuild_playlist(preserve_position=False)
        self._refresh_gaps_combo()
        self._refresh_table_and_metrics()
        if new_mode == "timeline_audit":
            self._show_notice(
                "Chế độ B: Đang mở rộng phạm vi rà toàn bộ timeline (giữ nguyên nhóm đã gửi để quay lại Chế độ A)."
            )
        elif not self._selected_snapshot_ids and not self._extra_ranges:
            self._show_notice(
                "Chế độ A: Chưa có câu đã chọn — gửi câu từ Video Workspace hoặc chuyển lại Chế độ B."
            )
        if not self._restoring_session:
            self.capture_session_snapshot()
        self.review_state_changed.emit()
        if new_mode == "selected" and self.is_mode_a_queue_completed():
            self.review_completion_requested.emit()

    def _choose_audio_audit_scope(self, *_args, selected_ids=None) -> bool:
        """A single entry point for the combo, button and context menu."""
        if not self._session_active:
            return False
        ids = list(dict.fromkeys(self._batch_selected_ids if selected_ids is None else selected_ids))
        ids = [sid for sid in ids if sid in set(self._ordered_session_ids())]
        if not ids:
            return self.enter_mode_c(scope_kind="empty", selected_ids=[])
        dialog = QDialog(self)
        dialog.setWindowTitle("Nghiệm thu audio — Chế độ C")
        dialog.setMinimumWidth(480)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(12)
        summary = QLabel(f"Đã chọn {len(ids)} câu. Chọn phạm vi audio cần nghiệm thu:")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        choices = {}
        approved_ids = [sid for sid, rec in self._review_state.records.items()
                        if rec.status == ReviewStatus.APPROVED]
        try:
            regions = build_audio_audit_scope(self._segments, ids, duration_ms=self._duration_ms,
                source_fingerprint=self._review_state.source_fingerprint,
                approved_segment_ids=approved_ids, scope_kind="both")
        except ValueError as exc:
            with QSignalBlocker(self.combo_mode):
                self.combo_mode.setCurrentIndex(self.combo_mode.findData(self._mode))
            self._show_notice(str(exc))
            return False
        n_gap = sum(g.region_kind == "gap" for g in regions)
        n_sub = sum(g.region_kind == "sub_audio" for g in regions)
        for kind, label, count in (
            ("gap", f"Chỉ Gap giữa các câu ({n_gap} vùng)", n_gap),
            ("sub_audio", f"Chỉ Audio các subtitle đã chọn ({n_sub} vùng)", n_sub),
            ("both", f"Audio subtitle + Gap ({n_sub + n_gap} vùng)", n_sub + n_gap),
        ):
            radio = QRadioButton(label, dialog)
            radio.setEnabled(count > 0)
            choices[kind] = radio
            layout.addWidget(radio)
        choices["both" if n_gap and n_sub else "sub_audio" if n_sub else "gap"].setChecked(True)
        info = QLabel("Gap dưới 500ms được loại. Audio subtitle không áp dụng ngưỡng này.\n"
                      "Marker đã lưu ở các nhóm khác không bị xóa.")
        info.setWordWrap(True)
        layout.addWidget(info)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Hủy", dialog)
        cancel.clicked.connect(dialog.reject)
        confirm = QPushButton("Chuyển sang C", dialog)
        confirm.setProperty("variant", "primary")
        confirm.setEnabled(bool(regions))
        confirm.clicked.connect(dialog.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        layout.addLayout(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            with QSignalBlocker(self.combo_mode):
                self.combo_mode.setCurrentIndex(self.combo_mode.findData(self._mode))
            return False
        kind = next(k for k, radio in choices.items() if radio.isChecked())
        return self.enter_mode_c(scope_kind=kind, selected_ids=ids)

    def enter_mode_c(self, *_args, scope_kind=None, selected_ids=None) -> bool:
        """Mode C uses typed source regions; explicit selections never erase prior QC."""
        if not self._session_active:
            return False
        previous = self._mode if self._mode != "gap_audit" else self._previous_sub_mode
        def reject(message):
            with QSignalBlocker(self.combo_mode):
                self.combo_mode.setCurrentIndex(self.combo_mode.findData(self._mode))
            self._show_notice(message)
            return False
        if self._mode != "gap_audit" and self.has_unsaved_quick_edit():
            return reject("Hãy lưu sửa nhanh trước khi chuyển sang chế độ C.")
        if self._mark_state == "MARKING":
            return reject("Hãy chốt hoặc hủy marker trước khi đổi phạm vi.")
        rs = self._review_state.review_session
        requested = list(self._batch_selected_ids if selected_ids is None else selected_ids)
        allowed = set(self._ordered_session_ids())
        requested = [sid for sid in dict.fromkeys(requested) if sid in allowed]
        if scope_kind is None:
            scope_kind = "gap" if requested else "empty"
        if scope_kind == "empty":
            rs.c_active_region_ids = []
        elif scope_kind == "resume":
            if not any(g.is_auditable for g in rs.gap_scope):
                return reject("Chưa có vùng audio. Hãy chọn câu ở chế độ A hoặc B trước.")
            rs.c_active_region_ids = None
        else:
            if not requested:
                return reject("Hãy chọn ít nhất một câu phụ đề để nghiệm thu audio.")
            approved_ids = [sid for sid, rec in self._review_state.records.items()
                            if rec.status == ReviewStatus.APPROVED]
            try:
                regions = build_audio_audit_scope(self._segments, requested,
                    duration_ms=self._duration_ms, source_fingerprint=self._review_state.source_fingerprint,
                    approved_segment_ids=approved_ids, scope_kind=scope_kind)
            except ValueError as exc:
                return reject(str(exc))
            if not regions:
                return reject(f"Không có vùng hợp lệ (gap phải từ {MIN_GAP_AUDIT_MS}ms).")
            self._review_state.activate_audio_audit_scope(regions)
            self._gap_scope_target_ids = requested
        self._review_state.reconcile_gap_scope_with_segments(
            self._segments, duration_ms=self._duration_ms,
            source_fingerprint=self._review_state.source_fingerprint,
        )
        if scope_kind not in ("empty",):
            self._review_state.recover_unreviewed_markers(
                self._segments, duration_ms=self._duration_ms,
                source_fingerprint=self._review_state.source_fingerprint,
            )
        if self._mode != "gap_audit":
            self._previous_sub_mode = previous
            self._save_mode_a_cursor()

        self._set_playing_segment_highlight(None)
        self._mode = "gap_audit"
        self._review_state.mode = "gap_audit"
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None
        idx_c = self.combo_mode.findData("gap_audit")
        with QSignalBlocker(self.combo_mode):
            if idx_c >= 0:
                self.combo_mode.setCurrentIndex(idx_c)
        self.right_stack.setCurrentIndex(1)

        c_cur = self._review_state.review_session.c_cursor
        if c_cur.gap_id and any(g.gap_id == c_cur.gap_id for g in self._mode_c_gaps()):
            self._active_gap_id = c_cur.gap_id
            self._active_marker_id = c_cur.marker_id
            init_src = c_cur.source_ms if c_cur.source_ms > 0 else None
        else:
            self._active_gap_id = None
            self._active_marker_id = None
            gap0 = self._ensure_active_gap_selected()
            init_src = gap0.start_ms if gap0 is not None else None

        self._select_gap(self._active_gap_id, initial_source_ms=init_src, seek_now=True)
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()
        return True

    def return_to_mode_a(self) -> None:
        """Return from Mode C back to Mode A restoring A's saved cursor cleanly (T13)."""
        if not self._session_active:
            return
        if self._mark_state == "MARKING":
            self._show_notice("Hãy chốt hoặc hủy marker trước khi về A.")
            return
        self.cancel_active_marking()
        self._save_mode_c_cursor()
        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)

        target_mode = "selected" if (self._selected_snapshot_ids or self._extra_ranges) else self._previous_sub_mode
        if target_mode not in ("selected", "timeline_audit"):
            target_mode = "selected"
        self._mode = target_mode
        self._review_state.mode = target_mode
        idx_m = self.combo_mode.findData(target_mode)
        with QSignalBlocker(self.combo_mode):
            if idx_m >= 0:
                self.combo_mode.setCurrentIndex(idx_m)
        self.right_stack.setCurrentIndex(0)

        a_cur = self._review_state.review_session.a_cursor
        allowed = set(self._ordered_session_ids())
        self._queue_view = "approved" if a_cur.queue_view == "approved" else "pending"
        with QSignalBlocker(self.btn_queue_pending), QSignalBlocker(self.btn_queue_approved):
            self.btn_queue_pending.setChecked(self._queue_view == "pending")
            self.btn_queue_approved.setChecked(self._queue_view == "approved")
        self.btn_requeue_approved.setVisible(self._queue_view == "approved")
        f_key = a_cur.filter_key if a_cur.filter_key in self._filter_buttons else "ALL"
        self._active_filter = f_key
        for k, btn in self._filter_buttons.items():
            with QSignalBlocker(btn):
                btn.setChecked(k == f_key)
        self._current_page = max(0, int(a_cur.page or 0))
        self._batch_selected_ids = [sid for sid in (a_cur.selected_ids or ()) if sid in allowed]
        if a_cur.focus_id and a_cur.focus_id in allowed:
            self._active_segment_id = a_cur.focus_id

        self._rebuild_playlist(preserve_position=False)
        if a_cur.source_ms > 0 and self._playlist_controller is not None:
            for ti, turn_pl in enumerate(self._turns):
                if turn_pl.source_to_preview(a_cur.source_ms, include_end=True) is not None:
                    if ti != self._turn_index:
                        self._activate_turn(ti, seek_now=False)
                    self._playlist_controller.seek_to_source(a_cur.source_ms, auto_play=False)
                    break
        self._refresh_gaps_combo()
        self._refresh_table_and_metrics()
        self.capture_session_snapshot()
        self.review_state_changed.emit()
        if self.is_mode_a_queue_completed():
            self.review_completion_requested.emit()

    def _mode_c_gaps(self) -> list[GapScopeItem]:
        """Only eligible gaps are navigable; keep legacy short-gap QC in the sidecar."""
        rs = self._review_state.review_session
        active = getattr(rs, "c_active_region_ids", None)
        allowed = set(active) if active is not None else None
        return sorted((g for g in rs.gap_scope if g.is_auditable and (allowed is None or g.gap_id in allowed)),
                      key=lambda g: (g.start_ms, g.end_ms, g.gap_id))

    def _ensure_active_gap_selected(self) -> Optional[GapScopeItem]:
        gaps = self._mode_c_gaps()
        if not gaps:
            self._active_gap_id = None
            self._active_marker_id = None
            return None
        if self._active_gap_id:
            found = next((g for g in gaps if g.gap_id == self._active_gap_id), None)
            if found is not None:
                return found
        self._active_gap_id = gaps[0].gap_id
        return gaps[0]

    def _build_mode_c_playlist(self, gap: Optional[GapScopeItem]) -> Optional[VirtualPreviewPlaylist]:
        if gap is None or not gap.is_auditable or gap.status == "stale":
            return None
        return build_playlist_from_blocks(
            [
                {
                    "source_start_ms": int(gap.start_ms),
                    "source_end_ms": int(gap.end_ms),
                    "core_start_ms": int(gap.start_ms),
                    "core_end_ms": int(gap.end_ms),
                }
            ],
            mode="gap_audit",
            source_duration_ms=int(self._duration_ms or 0),
            core_start_ms=int(gap.start_ms),
            core_end_ms=int(gap.end_ms),
        )

    def _select_gap(
        self,
        gap_id: Optional[str],
        *,
        initial_source_ms: Optional[int] = None,
        seek_now: bool = True,
    ) -> None:
        if not self._session_active:
            return
        if self._mark_state == "MARKING" and self._marking_gap_id != gap_id:
            self._show_notice("Hãy chốt hoặc hủy marker trước khi chuyển vùng.")
            return
        if gap_id:
            self._active_gap_id = str(gap_id)
        gap = self._ensure_active_gap_selected()
        pl = self._build_mode_c_playlist(gap)
        self._turns = [pl] if pl is not None else []
        self._turn_index = 0
        self._update_turn_controls(pl)

        if gap is not None:
            init_ms = int(initial_source_ms) if initial_source_ms is not None else int(gap.start_ms)
            init_ms = max(gap.start_ms, min(gap.end_ms, init_ms))
            markers = self._review_state.get_gap_markers(gap.gap_id)
            marker_ids = [m.marker_id for m in markers]
            if self._active_marker_id not in marker_ids:
                self._active_marker_id = markers[0].marker_id if markers else None
        else:
            init_ms = 0
            self._active_marker_id = None

        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)
            self._playlist_controller.load_playlist(
                pl,
                initial_block_index=0,
                initial_source_ms=init_ms,
                seek_now=bool(seek_now and not self._restoring_session),
            )
        self._refresh_mode_c_ui(rebuild_playlist=False)
        self.sync_player_surface_state()

    def _refresh_mode_c_ui(self, *, rebuild_playlist: bool = False) -> None:
        if not self._session_active or self._mode != "gap_audit":
            return
        gaps = self._mode_c_gaps()
        gap = self._ensure_active_gap_selected()
        if rebuild_playlist or (gap is None or gap.status == "stale") and self.current_playlist is not None:
            pl = self._build_mode_c_playlist(gap)
            self._turns = [pl] if pl is not None else []
            self._turn_index = 0
            self._update_turn_controls(pl)
            if self._playlist_controller is not None:
                self._playlist_controller.load_playlist(
                    pl,
                    initial_block_index=0,
                    initial_source_ms=(gap.start_ms if gap is not None else 0),
                    seek_now=False,
                )

        cur_gap_idx = next((i for i, g in enumerate(gaps) if gap is not None and g.gap_id == gap.gap_id), -1)
        if gaps and cur_gap_idx >= 0:
            self.lbl_gap_counter.setText(f"Vùng {cur_gap_idx + 1} / {len(gaps)}")
        else:
            self.lbl_gap_counter.setText("Vùng 0 / 0")
        self.btn_resume_audio_c.setVisible(any(g.is_auditable for g in self._review_state.review_session.gap_scope))
        self.btn_resume_audio_c.setEnabled(self._mark_state != "MARKING")
        self.btn_gap_prev.setEnabled(cur_gap_idx > 0 and self._mark_state != "MARKING")
        self.btn_gap_next.setEnabled(0 <= cur_gap_idx < len(gaps) - 1 and self._mark_state != "MARKING")
        self.gap_table.setEnabled(self._mark_state != "MARKING")

        total_flagged = sum(1 for m in self._review_state.review_session.gap_markers if m.is_exportable and not m.exported_at)
        self.lbl_gap_flagged_badge.setText(f"Chờ xuất: {total_flagged} đoạn")
        self.lbl_gap_flagged_badge.setVisible(bool(gaps))

        gap_status_map = {
            "unheard": ("Chưa nghe", "#94A3B8"),
            "heard": ("Đã nghe", "#4ADE80"),
            "has_error": ("Có lỗi", "#FACC15"),
            "skipped": ("Đã bỏ qua", "#64748B"),
            "stale": ("Stale", "#EF4444"),
        }
        self._syncing_gap_table = True
        try:
            with QSignalBlocker(self.gap_table):
                self.gap_table.setRowCount(len(gaps))
                for row, g in enumerate(gaps):
                    pair_txt = (
                        f"#{g.left_stt}→#{g.right_stt}"
                        if (g.left_stt and g.left_stt > 0)
                        else f"0→#{g.right_stt}"
                    )
                    if g.region_kind == "sub_audio":
                        pair_txt = f"Audio sub #{g.right_stt}"
                    heard_pct = int(round(self._review_state.get_gap_heard_ratio(g.gap_id) * 100.0))
                    m_cnt = sum(1 for m in self._review_state.get_gap_markers(g.gap_id) if m.status != "DISMISSED")
                    st_lbl, st_col = gap_status_map.get(g.status, ("Chưa nghe", "#94A3B8"))
                    it_gid = QTableWidgetItem(g.gap_id)
                    it_gid.setData(Qt.UserRole, g.gap_id)
                    self.gap_table.setItem(row, 0, it_gid)
                    self.gap_table.setItem(row, 1, QTableWidgetItem(pair_txt))
                    self.gap_table.setItem(
                        row, 2, QTableWidgetItem(f"{ms_to_srt_str(g.start_ms)} – {ms_to_srt_str(g.end_ms)}")
                    )
                    self.gap_table.setItem(row, 3, QTableWidgetItem(f"{g.duration_ms / 1000.0:.2f}s"))
                    self.gap_table.setItem(row, 4, QTableWidgetItem(f"{heard_pct}%"))
                    self.gap_table.setItem(row, 5, QTableWidgetItem(str(m_cnt)))
                    it_st = QTableWidgetItem(st_lbl)
                    it_st.setForeground(QColor(st_col))
                    self.gap_table.setItem(row, 6, it_st)
                if cur_gap_idx >= 0:
                    self.gap_table.selectRow(cur_gap_idx)
        finally:
            self._syncing_gap_table = False

        # Marker list & editor for active gap
        markers = self._review_state.get_gap_markers(gap.gap_id) if gap is not None else []
        if self._active_marker_id not in {m.marker_id for m in markers}:
            self._active_marker_id = markers[0].marker_id if markers else None

        marker_status_map = {
            "LOCKED": ("Chưa QC", "#FACC15"),
            "FLAGGED": ("Chờ xuất", "#FB923C"),
            "DISMISSED": ("Bỏ đánh dấu", "#64748B"),
            "STALE": ("Stale", "#EF4444"),
        }
        self._syncing_marker_table = True
        try:
            with QSignalBlocker(self.marker_table):
                self.marker_table.setRowCount(len(markers))
                sel_m_row = -1
                for row, m in enumerate(markers):
                    st_lbl, st_col = marker_status_map.get(m.status, (m.status, "#94A3B8"))
                    if m.status == "FLAGGED":
                        st_lbl = "Thiếu thoại" if m.qc_tag == "missing_speech" else "Cần kiểm tra"
                    it_id = QTableWidgetItem(m.marker_id)
                    it_id.setData(Qt.UserRole, m.marker_id)
                    self.marker_table.setItem(row, 0, it_id)
                    self.marker_table.setItem(
                        row, 1, QTableWidgetItem(f"{ms_to_srt_str(m.start_ms)} → {ms_to_srt_str(m.end_ms)}")
                    )
                    self.marker_table.setItem(row, 2, QTableWidgetItem(f"{m.duration_ms / 1000.0:.2f}s"))
                    it_mst = QTableWidgetItem(st_lbl)
                    it_mst.setForeground(QColor(st_col))
                    self.marker_table.setItem(row, 3, it_mst)
                    if m.marker_id == self._active_marker_id:
                        sel_m_row = row
                if sel_m_row >= 0:
                    self.marker_table.selectRow(sel_m_row)
        finally:
            self._syncing_marker_table = False

        # Mark & Lock bar status
        is_stale_gap = gap is None or gap.status == "stale"
        if self._mark_state == "MARKING" and self._marking_start_ms is not None:
            self.lbl_mark_state.setText(f"Đang đánh dấu (Start {ms_to_srt_str(self._marking_start_ms)})")
            self.btn_mark_toggle.setText("M — Chốt Timing")
            self.btn_mark_cancel.setEnabled(True)
        else:
            self.btn_mark_toggle.setText("M — Bắt đầu đánh dấu")
            self.btn_mark_cancel.setEnabled(False)
            active_m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
            if gap is None:
                self.lbl_mark_state.setText("Chưa chọn vùng audio — về A để gửi câu")
            elif is_stale_gap:
                self.lbl_mark_state.setText("Gap lỗi thời (Stale)")
            elif active_m is not None and active_m.status == "FLAGGED":
                tag_lbl = "Thiếu thoại" if active_m.qc_tag == "missing_speech" else "Cần kiểm tra"
                self.lbl_mark_state.setText(f"{active_m.marker_id}: {tag_lbl} — {'Đã xuất' if active_m.exported_at else 'Chờ xuất'}")
            elif active_m is not None and active_m.status == "LOCKED":
                self.lbl_mark_state.setText(f"{active_m.marker_id}: Đã khóa Timing (chọn QC)")
            else:
                self.lbl_mark_state.setText("Sẵn sàng")
        self.btn_mark_toggle.setEnabled(not is_stale_gap)
        self.btn_discard_stale_region.setVisible(gap is not None and is_stale_gap)
        self.btn_discard_stale_region.setEnabled(self._mark_state != "MARKING")
        self.btn_gap_revalidate.setVisible(gap is not None and is_stale_gap)
        self.btn_gap_revalidate.setEnabled(gap is not None and is_stale_gap and self._mark_state != "MARKING")
        self.btn_gap_heard_next.setText("✓ Xác nhận / Về A" if cur_gap_idx == len(gaps) - 1 else "✓ Xác nhận / Vùng sau")
        self.btn_gap_heard_next.setEnabled(gap is not None and gap.status != "stale" and self._mark_state != "MARKING")

        self._load_active_marker_into_editor()
        self._sync_mini_timeline()
        self._update_smart_export_button()
        self.sync_player_surface_state()

    def _load_active_marker_into_editor(self) -> None:
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        has_m = m is not None
        gap = self._review_state.get_gap_item(m.gap_id) if m is not None else None
        active_gap = self._review_state.get_gap_item(self._active_gap_id) if self._active_gap_id else None
        can_edit = bool(m is not None and m.status in ("LOCKED", "FLAGGED") and gap is not None and gap.status != "stale" and self._mark_state != "MARKING")
        can_flag_whole_gap = bool(
            m is None
            and active_gap is not None
            and active_gap.status != "stale"
            and self._mark_state != "MARKING"
        )
        can_reuse = bool(m is not None and m.status == "STALE" and gap is not None and gap.status != "stale")
        self.btn_marker_reuse.setVisible(can_reuse)
        self.btn_marker_reuse.setEnabled(can_reuse and self._mark_state != "MARKING")
        with QSignalBlocker(self.edit_marker_start), QSignalBlocker(self.edit_marker_end), QSignalBlocker(self.edit_marker_note):
            if m is not None:
                self.edit_marker_start.setText(ms_to_srt_str(m.start_ms))
                self.edit_marker_end.setText(ms_to_srt_str(m.end_ms))
                self.edit_marker_note.setText(m.note or "")
                self.lbl_marker_duration.setText(f"{m.duration_ms / 1000.0:.2f}s")
            elif active_gap is not None:
                self.edit_marker_start.setText(ms_to_srt_str(active_gap.start_ms))
                self.edit_marker_end.setText(ms_to_srt_str(active_gap.end_ms))
                self.edit_marker_note.clear()
                self.lbl_marker_duration.setText(f"{active_gap.duration_ms / 1000.0:.2f}s")
            else:
                self.edit_marker_start.clear()
                self.edit_marker_end.clear()
                self.edit_marker_note.clear()
                self.lbl_marker_duration.setText("0.00s")

        for ctrl in (
            self.edit_marker_start,
            self.edit_marker_end,
            self.btn_marker_apply_time,
            self.btn_marker_start_minus,
            self.btn_marker_start_plus,
            self.btn_marker_end_minus,
            self.btn_marker_end_plus,
            self.btn_marker_dismiss,
        ):
            ctrl.setEnabled(can_edit)
        for ctrl in (
            self.edit_marker_note,
            self.btn_marker_preview,
            self.btn_marker_flag_missing,
            self.btn_marker_flag_check,
        ):
            ctrl.setEnabled(can_edit or can_flag_whole_gap)
        whole_tip = (
            "Duyệt/gắn QC trực tiếp cho cả đoạn gap hiện tại (không cần bấm M đánh dấu trước)"
            if can_flag_whole_gap
            else "Gắn trạng thái QC cho đoạn đánh dấu đang chọn"
        )
        self.btn_marker_flag_missing.setToolTip(whole_tip)
        self.btn_marker_flag_check.setToolTip(whole_tip)
        self.btn_marker_delete.setEnabled(has_m and self._mark_state != "MARKING")

    def trigger_mark_key(self) -> bool:
        """Handle M key / button: IDLE -> MARKING -> LOCKED using confirmed backend timestamps ONLY."""
        if not self._session_active or self._mode != "gap_audit":
            return False
        gap = self._ensure_active_gap_selected()
        if gap is None or gap.status == "stale":
            self._show_notice("⚠️ Gap hiện tại không hợp lệ hoặc đã Stale — không thể đánh dấu.")
            return False
        if self._playlist_controller is None:
            return False

        confirmed_ms = self._playlist_controller.get_confirmed_source_ms()
        if confirmed_ms is None:
            self._show_notice("⏳ Player đang seek hoặc chưa sẵn sàng — chưa thể chốt mốc.")
            return False

        if self._mark_state == "IDLE":
            clamped = max(gap.start_ms, min(gap.end_ms, int(confirmed_ms)))
            if clamped >= gap.end_ms:
                self._show_notice("⚠️ Playhead đang ở cuối gap — hãy tua lại trước cuối gap để bắt đầu đánh dấu.")
                return False
            self._mark_state = "MARKING"
            self._marking_gap_id = gap.gap_id
            self._marking_start_ms = clamped
            self._playlist_controller.set_stop_at_block_end(True)
            if self._playlist_controller.state != PlaylistState.PLAYING:
                # Start playback strictly from current confirmed position (never jumps to gap start T15!)
                self._playlist_controller.play()
            self._refresh_mode_c_ui()
            return True

        # Second M press: capture confirmed timestamp BEFORE pausing!
        end_ms = int(confirmed_ms)
        self._playlist_controller.pause()
        self._playlist_controller.set_stop_at_block_end(False)

        start_ms = self._marking_start_ms
        mark_gid = self._marking_gap_id
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None

        if mark_gid != gap.gap_id or start_ms is None or end_ms <= start_ms:
            self._show_notice("⚠️ Khoảng đánh dấu không hợp lệ (End phải lớn hơn Start trong cùng một gap).")
            self._refresh_mode_c_ui()
            return False

        try:
            marker = self._review_state.add_gap_marker(
                gap.gap_id,
                start_ms,
                end_ms,
                source_fingerprint=self._review_state.source_fingerprint,
            )
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            self._refresh_mode_c_ui()
            return False

        self._active_marker_id = marker.marker_id
        self.lbl_review_notice.hide()
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()
        return True

    def cancel_active_marking(self, reason: str = "") -> bool:
        """Cleanly cancel any uncommitted MARKING draft (T22 / T38)."""
        was_marking = self._mark_state == "MARKING"
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None
        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)
        if was_marking:
            if reason:
                self._show_notice(reason)
            if self._mode == "gap_audit":
                self._refresh_mode_c_ui()
            else:
                self._sync_mini_timeline()
        return was_marking

    def _on_controller_block_end_latched(self, _block_index: int, source_end_ms: int) -> None:
        """Auto-latch active MARKING draft when reaching end of gap without bleeding into next gap (T21)."""
        if not self._session_active or self._mode != "gap_audit":
            return
        if self._mark_state != "MARKING" or self._marking_start_ms is None or not self._marking_gap_id:
            return
        gap = self._review_state.get_gap_item(self._marking_gap_id)
        start_ms = self._marking_start_ms
        self._mark_state = "IDLE"
        self._marking_gap_id = None
        self._marking_start_ms = None
        if self._playlist_controller is not None:
            self._playlist_controller.set_stop_at_block_end(False)

        if gap is None:
            self._refresh_mode_c_ui()
            return
        end_ms = min(gap.end_ms, int(source_end_ms))
        if end_ms <= start_ms:
            self._show_notice("⚠️ Đã tới cuối gap — chưa đủ độ dài để tạo đoạn đánh dấu.")
            self._refresh_mode_c_ui()
            return
        try:
            marker = self._review_state.add_gap_marker(
                gap.gap_id,
                start_ms,
                end_ms,
                source_fingerprint=self._review_state.source_fingerprint,
            )
            self._active_marker_id = marker.marker_id
            self._show_notice(
                f"Đã tự chốt mốc {marker.marker_id} tại cuối gap ({ms_to_srt_str(end_ms)}) — chọn Thiếu thoại / Cần kiểm tra nếu cần xuất."
            )
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_gap_prev_clicked(self) -> None:
        gaps = self._mode_c_gaps()
        idx = next((i for i, g in enumerate(gaps) if g.gap_id == self._active_gap_id), -1)
        if idx > 0:
            self._select_gap(gaps[idx - 1].gap_id, seek_now=True)
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_gap_next_clicked(self) -> None:
        gaps = self._mode_c_gaps()
        idx = next((i for i, g in enumerate(gaps) if g.gap_id == self._active_gap_id), -1)
        if 0 <= idx < len(gaps) - 1:
            self._select_gap(gaps[idx + 1].gap_id, seek_now=True)
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_gap_heard_next_clicked(self) -> None:
        """Mark clean gap as heard/skipped (never erroneous!) and advance to next gap (T28)."""
        if not self._session_active or self._mode != "gap_audit" or self._mark_state == "MARKING":
            return
        self.cancel_active_marking()
        gap = self._ensure_active_gap_selected()
        if gap is None:
            return
        heard_ratio = self._review_state.get_gap_heard_ratio(gap.gap_id)
        skipped = heard_ratio < 0.85
        if skipped and QMessageBox.question(self, "Vùng chưa nghe đủ",
                f"Mới nghe {heard_ratio:.0%}. Bỏ qua phần chưa nghe?", QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        self._review_state.mark_gap_heard_or_skipped(gap.gap_id, skipped=skipped)
        gaps = self._mode_c_gaps()
        idx = next((i for i, g in enumerate(gaps) if g.gap_id == gap.gap_id), -1)
        if 0 <= idx < len(gaps) - 1:
            self._select_gap(gaps[idx + 1].gap_id, seek_now=True)
        else:
            self.return_to_mode_a()
            return
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_gap_table_current_changed(self, current_row: int, _c: int, _pr: int, _pc: int) -> None:
        if self._syncing_gap_table or not self._session_active or self._mode != "gap_audit":
            return
        item = self.gap_table.item(current_row, 0)
        if item is None:
            return
        gid = str(item.data(Qt.UserRole) or "")
        if gid and gid != self._active_gap_id:
            self._select_gap(gid, seek_now=True)
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_marker_table_current_changed(self, current_row: int, _c: int, _pr: int, _pc: int) -> None:
        if self._syncing_marker_table or not self._session_active or self._mode != "gap_audit":
            return
        item = self.marker_table.item(current_row, 0)
        if item is None:
            return
        mid = str(item.data(Qt.UserRole) or "")
        if mid and mid != self._active_marker_id:
            self._active_marker_id = mid
            self._refresh_mode_c_ui()

    def _on_mini_timeline_marker_clicked(self, marker_id: str) -> None:
        if self._session_active and self._mode == "gap_audit":
            self._active_marker_id = str(marker_id)
            self._refresh_mode_c_ui()

    def _nudge_active_marker(self, delta_start_ms: int, delta_end_ms: int) -> None:
        if self._mark_state == "MARKING":
            return
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is None:
            return
        new_s = max(0, int(m.start_ms) + int(delta_start_ms))
        new_e = max(0, int(m.end_ms) + int(delta_end_ms))
        try:
            self._review_state.update_gap_marker_timing(m.marker_id, new_s, new_e)
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            return
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_marker_apply_time_clicked(self) -> None:
        if self._mark_state == "MARKING":
            return
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is None:
            return
        try:
            new_s = parse_time_to_ms(self.edit_marker_start.text())
            new_e = parse_time_to_ms(self.edit_marker_end.text())
            self._review_state.update_gap_marker_timing(m.marker_id, new_s, new_e)
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            return
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_marker_preview_clicked(self) -> None:
        if self._mark_state == "MARKING":
            return
        if not self._session_active or self._mode != "gap_audit" or self._playlist_controller is None:
            return
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is not None:
            self.cancel_active_marking()
            self._playlist_controller.play_source_range(m.start_ms, m.end_ms)
            return
        gap = self._ensure_active_gap_selected()
        if gap is None or gap.status == "stale":
            return
        self.cancel_active_marking()
        self._playlist_controller.play_source_range(gap.start_ms, gap.end_ms)

    def _on_marker_set_qc_clicked(self, qc_tag: str) -> None:
        if not self._session_active or self._mode != "gap_audit" or self._mark_state == "MARKING":
            return
        note = self.edit_marker_note.text().strip()
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is None:
            gap = self._ensure_active_gap_selected()
            if gap is None or gap.status == "stale":
                return
            try:
                m = self._review_state.add_gap_marker(
                    gap.gap_id,
                    gap.start_ms,
                    gap.end_ms,
                    source_fingerprint=self._review_state.source_fingerprint,
                    note=note,
                )
            except ValueError as exc:
                self._show_notice(f"⚠️ {exc}")
                return
            self._active_marker_id = m.marker_id
        try:
            self._review_state.set_gap_marker_qc(
                m.marker_id,
                qc_tag,
                note=note,
            )
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            return
        self.lbl_review_notice.hide()
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_marker_dismiss_clicked(self) -> None:
        if self._mark_state == "MARKING":
            return
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is None:
            return
        self._review_state.dismiss_gap_marker(m.marker_id)
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _recover_current_gap(self) -> bool:
        if not self._session_active or self._mode != "gap_audit":
            return False
        gap = self._ensure_active_gap_selected()
        if gap is None or gap.status != "stale":
            return False
        self.cancel_active_marking()
        if self._playlist_controller is not None:
            self._playlist_controller.pause()
        try:
            fresh = self._review_state.revalidate_gap(
                gap.gap_id, self._segments, duration_ms=self._duration_ms,
                source_fingerprint=self._review_state.source_fingerprint,
            )
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            return False
        self._select_gap(fresh.gap_id, initial_source_ms=fresh.start_ms, seek_now=True)
        self._show_notice("Gap đã được kiểm tra lại. Có thể đánh dấu mới; marker cũ cần dùng lại mốc và QC lại.")
        return True

    def _discard_stale_region_clicked(self) -> None:
        gap = self._ensure_active_gap_selected()
        if gap is None or gap.status != "stale" or self._mark_state == "MARKING":
            return
        n = len(self._review_state.get_gap_markers(gap.gap_id))
        if QMessageBox.question(self, "Bỏ vùng lỗi thời", f"Bỏ vùng {gap.gap_id} và {n} marker liên quan khỏi phiên? Không xóa subtitle nguồn.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._review_state.discard_stale_audio_region(gap.gap_id)
        self._active_gap_id = None
        self._active_marker_id = None
        if not self._mode_c_gaps():
            self.return_to_mode_a()
            return
        self._select_gap(None)
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_gap_revalidate_clicked(self) -> None:
        if self._recover_current_gap():
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_marker_reuse_clicked(self) -> None:
        if not self._session_active or self._mode != "gap_audit" or self._mark_state == "MARKING":
            return
        marker = self._review_state.get_gap_marker(self._active_marker_id)
        if marker is None or marker.status != "STALE":
            return
        if QMessageBox.question(
            self, "Dùng lại mốc marker",
            "Chỉ dùng lại Start/End nếu còn nằm trong gap của cùng video. "
            "QC cũ không được khôi phục; hãy nghe lại rồi đánh dấu lỗi. Tiếp tục?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        try:
            self._review_state.reuse_stale_marker(marker.marker_id)
        except ValueError as exc:
            self._show_notice(f"⚠️ {exc}")
            return
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    def _on_marker_delete_clicked(self) -> None:
        if self._mark_state == "MARKING":
            return
        m = self._review_state.get_gap_marker(self._active_marker_id) if self._active_marker_id else None
        if m is None:
            return
        gid = m.gap_id
        self._review_state.delete_gap_marker(m.marker_id)
        self._active_marker_id = None
        gap = self._review_state.get_gap_item(gid)
        if gap is not None and gap.status == "stale" and gid == self._active_gap_id:
            self._recover_current_gap()
        self._refresh_mode_c_ui()
        self.capture_session_snapshot()
        self.review_state_changed.emit()

    @staticmethod
    def _is_text_input_focused() -> bool:
        fw = QApplication.focusWidget()
        return isinstance(fw, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox))

    def _install_shortcut_event_filters(self) -> None:
        self.installEventFilter(self)
        for w in (
            self.table,
            self.gap_table,
            self.marker_table,
            self.mini_timeline,
            self.slider_preview,
            self.btn_play_pause,
            self.btn_mark_toggle,
            self.btn_mark_cancel,
        ):
            w.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and self._session_active and self._mode == "gap_audit":
            if event.isAutoRepeat() or self._is_text_input_focused():
                return False
            key = event.key()
            if key == Qt.Key.Key_M and not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
                self.trigger_mark_key()
                return True
            if key == Qt.Key.Key_Escape and self._mark_state == "MARKING":
                self.cancel_active_marking("Đã hủy đoạn đang đánh dấu (Esc).")
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        if self._session_active and self._mode == "gap_audit":
            if not event.isAutoRepeat() and not self._is_text_input_focused():
                if event.key() == Qt.Key.Key_M and not (
                    event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
                ):
                    self.trigger_mark_key()
                    event.accept()
                    return
                if event.key() == Qt.Key.Key_Escape and self._mark_state == "MARKING":
                    self.cancel_active_marking("Đã hủy đoạn đang đánh dấu (Esc).")
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _on_padding_budget_changed(self, _val: int) -> None:
        if not self._session_active:
            return
        if self._mode == "selected":
            self._refresh_gaps_combo()
            self._rebuild_playlist(preserve_position=True)
            self.review_state_changed.emit()

    def _on_expand_context_clicked(self) -> None:
        if self._mode == "gap_audit":
            return
        """Manually expand context around the active block/segment by ±2s."""
        if not self._session_active:
            return
        pl = self.current_playlist
        if pl is None or pl.is_empty:
            return
        blk = (
            self._playlist_controller.current_block
            if self._playlist_controller is not None
            else pl.blocks[0]
        )
        if blk is None:
            return
        ext_s = max(0, blk.source_start_ms - 2000)
        ext_e = blk.source_end_ms + 2000
        if self._duration_ms > 0:
            ext_e = min(self._duration_ms, ext_e)
        self._extra_ranges.append((ext_s, ext_e))
        self._mode = "selected"
        with QSignalBlocker(self.combo_mode):
            self.combo_mode.setCurrentIndex(0)
        self._refresh_gaps_combo()
        self._rebuild_playlist(preserve_position=True)
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_gap_selected(self, index: int) -> None:
        if self._mode == "gap_audit":
            return
        self._sync_top_bar_control_widths()
        if not self._session_active or (self._mode == "selected" and not self._mode_a_preview_ids()):
            return
        data = self.combo_gaps.itemData(index)
        if not data:
            return
        s, e = int(data[0]), int(data[1])
        if self._mode == "timeline_audit":
            target_turn = find_turn_index_by_core_time(self._turns, s, duration_ms=self._duration_ms)
            if target_turn is None:
                self._show_notice(f"⚠️ Khoảng trống {ms_to_srt_str(s)} nằm ngoài timeline hợp lệ.")
                return
            if target_turn != self._turn_index:
                self._activate_turn(target_turn, seek_now=False)
            if self._playlist_controller is not None:
                self._playlist_controller.seek_to_source(s, auto_play=False)
            if not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()
            return

        self._extra_ranges.append((s, e))
        self._mode = "selected"
        with QSignalBlocker(self.combo_mode):
            self.combo_mode.setCurrentIndex(0)
        self._rebuild_playlist(preserve_position=False)
        # Switch to whichever turn contains the selected gap before seeking
        for t_idx, turn_pl in enumerate(self._turns):
            if turn_pl.source_to_preview(s) is not None:
                if t_idx != self._turn_index:
                    self._activate_turn(t_idx, seek_now=False)
                break
        if self._playlist_controller is not None:
            self._playlist_controller.seek_to_source(s, auto_play=False)
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_prev_turn(self) -> None:
        if self._mode == "gap_audit":
            return
        if not self._session_active:
            return
        if self._turn_index > 0:
            self._activate_turn(self._turn_index - 1, seek_now=True)
            if not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()

    def _on_next_turn(self) -> None:
        if self._mode == "gap_audit":
            return
        if not self._session_active:
            return
        if self._turn_index < len(self._turns) - 1:
            self._activate_turn(self._turn_index + 1, seek_now=True)
            if not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()

    def _on_confirm_turn_range_clicked(self) -> None:
        if self._mode == "gap_audit":
            return
        if not self._session_active:
            return
        pl = self.current_playlist
        if pl is None or pl.is_empty:
            return
        skipped_all: list[tuple[int, int]] = []
        if pl.core_start_ms is not None and pl.core_end_ms is not None and pl.core_end_ms > pl.core_start_ms:
            skipped_all = self._review_state.confirm_reviewed_range(pl.core_start_ms, pl.core_end_ms)
        else:
            for blk in pl.blocks:
                c_s = blk.core_start_ms if blk.core_start_ms is not None else blk.source_start_ms
                c_e = blk.core_end_ms if blk.core_end_ms is not None else blk.source_end_ms
                skipped_all.extend(self._review_state.confirm_reviewed_range(c_s, c_e))
        if skipped_all:
            self._show_notice(
                f"Đã xác nhận đợt thủ công (lưu ý: có {len(skipped_all)} khoảng chưa phát hết qua audio)."
            )
        else:
            self.lbl_review_notice.hide()
        self._refresh_metrics_labels()
        self._sync_mini_timeline()
        self.review_state_changed.emit()

    def _on_play_pause_clicked(self) -> None:
        if self._session_active and self._playlist_controller is not None:
            self._playlist_controller.toggle_play_pause()

    def _on_replay_block_clicked(self) -> None:
        if self._session_active and self._playlist_controller is not None:
            self._playlist_controller.replay_current_block()

    def _on_retry_seek_clicked(self) -> None:
        if not self._session_active:
            return
        self.btn_retry_seek.hide()
        self.lbl_review_notice.hide()
        if self._playlist_controller is not None:
            self._playlist_controller.retry_last_seek()

    def _on_preview_slider_pressed(self) -> None:
        if not self._session_active or self._playlist_controller is None:
            return
        if self._mode == "gap_audit":
            self.cancel_active_marking("Đã hủy đoạn đang đánh dấu do thao tác tua slider.")
        self._was_playing_before_slider_drag = (
            self._playlist_controller.state == PlaylistState.PLAYING
        )
        if self._was_playing_before_slider_drag:
            self._playlist_controller.pause()

    def _on_preview_slider_moved(self, value: int) -> None:
        if self._session_active and self._playlist_controller is not None:
            self._playlist_controller.seek_preview(int(value), debounce=True, resume_if_playing=False)

    def _on_preview_slider_released(self) -> None:
        if not self._session_active or self._playlist_controller is None:
            return
        resume = bool(self._was_playing_before_slider_drag)
        self._was_playing_before_slider_drag = False
        self._playlist_controller.seek_preview(
            int(self.slider_preview.value()),
            debounce=False,
            resume_if_playing=resume,
        )
        if not self._restoring_session:
            self.capture_session_snapshot()
            self.review_state_changed.emit()

    def _on_mini_timeline_seek(self, preview_ms: int, is_final: bool) -> None:
        if self._session_active and self._playlist_controller is not None:
            if self._mode == "gap_audit":
                self.cancel_active_marking("Đã hủy đoạn đang đánh dấu do thao tác tua timeline.")
            self._playlist_controller.seek_preview(
                int(preview_ms), debounce=not is_final, resume_if_playing=False
            )
            if is_final and not self._restoring_session:
                self.capture_session_snapshot()
                self.review_state_changed.emit()

    def _on_mini_timeline_range_selected(self, source_start_ms: int, source_end_ms: int) -> None:
        if not self._session_active:
            return
        if self._mode == "gap_audit":
            if self._mark_state == "MARKING":
                self._show_notice("Hãy chốt hoặc hủy marker M trước khi kéo chọn vùng.")
                return
            gap = self._ensure_active_gap_selected()
            if gap is None:
                return
            try:
                marker = self._review_state.add_gap_marker(
                    gap.gap_id,
                    source_start_ms,
                    source_end_ms,
                    source_fingerprint=self._review_state.source_fingerprint,
                )
            except ValueError as exc:
                self._show_notice(f"⚠️ {exc}")
                return
            self._active_marker_id = marker.marker_id
            self._refresh_mode_c_ui()
            self.capture_session_snapshot()
            self.review_state_changed.emit()
            return
        self.edit_start.setText(ms_to_srt_str(source_start_ms))
        self.edit_end.setText(ms_to_srt_str(source_end_ms))
        self._show_notice(
            f"Đã chọn khoảng Source Time {ms_to_srt_str(source_start_ms)} → {ms_to_srt_str(source_end_ms)}. "
            "Bấm '➕ Thêm thoại thiếu' để tạo phụ đề."
        )

    def _on_discontinuity_rejected(self) -> None:
        if self._session_active:
            self._show_notice("⚠️ Không thể chọn hoặc tạo phụ đề vắt qua điểm nhảy (discontinuity) giữa 2 block!")

    def _on_table_right_click_unselected_row(self, row: int) -> None:
        if not self._session_active or not (0 <= row < len(self._current_page_ids)):
            return
        sid = self._current_page_ids[row]
        self._batch_selected_ids = [sid]
        self._active_segment_id = sid
        self._load_active_segment_into_quick_editor()
        if not self._restoring_session:
            self._cursor_save_timer.start()

    def _on_table_selection_changed(self) -> None:
        if self._syncing_table_selection or not self._session_active:
            return
        sm = self.table.selectionModel()
        if sm is not None:
            selected_rows = sorted({idx.row() for idx in sm.selectedRows()})
        else:
            selected_rows = sorted({it.row() for it in self.table.selectedItems()})
        selected_on_page = {
            self._current_page_ids[r]
            for r in selected_rows
            if 0 <= r < len(self._current_page_ids)
        }
        page_set = set(self._current_page_ids)
        new_batch_set = (set(self._batch_selected_ids) - page_set) | selected_on_page
        self._batch_selected_ids = [
            sid for sid in self._ordered_session_ids() if sid in new_batch_set
        ]

        cur_row = self.table.currentRow()
        if 0 <= cur_row < len(self._current_page_ids):
            self._active_segment_id = self._current_page_ids[cur_row]
        elif selected_rows:
            r0 = selected_rows[0]
            if 0 <= r0 < len(self._current_page_ids):
                self._active_segment_id = self._current_page_ids[r0]
        self._load_active_segment_into_quick_editor()
        if not self._restoring_session:
            self._cursor_save_timer.start()

    def _on_table_current_cell_changed(
        self, current_row: int, _current_col: int, _prev_row: int, _prev_col: int
    ) -> None:
        if self._syncing_table_selection or not self._session_active:
            return
        if 0 <= current_row < len(self._current_page_ids):
            sid = self._current_page_ids[current_row]
            if sid != self._active_segment_id:
                self._active_segment_id = sid
                self._load_active_segment_into_quick_editor()
                if not self._restoring_session:
                    self._cursor_save_timer.start()

    def _on_table_double_clicked(self, row: int, _col: int) -> None:
        if not self._session_active:
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        sid = item.data(Qt.UserRole)
        if sid:
            self.navigate_to_segment(str(sid), auto_play=False)

    def _show_table_context_menu(self, pos) -> None:
        if not self._session_active:
            return
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        if not (0 <= row < len(self._current_page_ids)):
            return
        row_sid = self._current_page_ids[row]
        if row_sid not in set(self._batch_selected_ids):
            self._on_table_right_click_unselected_row(row)

        count = len(self._batch_selected_ids)
        targets, _from_batch = self._resolve_qc_targets()
        target_count = len(targets)

        selected_ids = list(self._batch_selected_ids)
        menu = QMenu(self.table)
        act_gap = menu.addAction(f"Nghiệm thu gap ({count} câu)")
        act_audio = menu.addAction(f"Nghiệm thu audio Chế độ C ({count} câu)")
        act_resume = menu.addAction("Tiếp tục tất cả vùng C đã gửi") if self._review_state.review_session.gap_scope else None
        menu.addSeparator()
        act_export = None
        n_sub, m_gap, _scope = self._compute_smart_export_counts()
        if (n_sub + m_gap) > 0:
            act_export = menu.addAction(f"Xuất Review ({n_sub} sub + {m_gap} vùng C)")

        act_approve_direct = menu.addAction(f"✓ Đánh dấu Đạt ({target_count} câu)")
        act_approve_direct.setEnabled(target_count > 0 and self._queue_view != "approved")
        qc_menu = menu.addMenu(f"Đánh dấu QC khác ({target_count} câu)" if target_count != 1 else "Đánh dấu QC câu này")
        qc_specs = [
            ("⚠ Thiếu thoại", ReviewStatus.MISSING_SPEECH, ISSUE_TAG_MISSING_SPEECH, "Thiếu thoại"),
            ("✎ Sai chữ", ReviewStatus.NEEDS_FIX, ISSUE_TAG_WRONG_TEXT, "Sai chữ"),
            ("⏱ Sai timing", ReviewStatus.NEEDS_FIX, ISSUE_TAG_WRONG_TIMING, "Sai timing"),
            ("✕ Thừa sub / Không có thoại", ReviewStatus.NEEDS_FIX, ISSUE_TAG_EXTRA_SUB, "Thừa sub / Không có thoại"),
            ("🎨 Lỗi style (cũ)", ReviewStatus.NEEDS_FIX, ISSUE_TAG_STYLE_ERROR, "Lỗi style (cũ)"),
            ("↺ Cần duyệt lại", ReviewStatus.RECHECK, None, "Cần duyệt lại"),
            ("○ Chưa duyệt", ReviewStatus.PENDING, None, "Chưa duyệt"),
        ]
        qc_actions = {}
        for label, status_val, tag_val, short_label in qc_specs:
            act = qc_menu.addAction(label)
            qc_actions[act] = (status_val, tag_val, short_label)
        qc_menu.setEnabled(target_count > 0)

        menu.addSeparator()
        act_jump = act_listen = act_studio = None
        if count == 1:
            act_jump = menu.addAction("Đến đợt chứa câu")
            act_listen = menu.addAction("Nghe câu này")
            act_studio = menu.addAction("Mở ở Studio")
        act_clear = menu.addAction("Bỏ chọn tất cả") if count > 0 else None

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_gap:
            self.enter_mode_c(scope_kind="gap", selected_ids=selected_ids)
        elif chosen is act_audio:
            self._choose_audio_audit_scope(selected_ids=selected_ids)
        elif act_resume is not None and chosen is act_resume:
            self.enter_mode_c(scope_kind="resume", selected_ids=[])
        elif act_export is not None and chosen is act_export:
            self._on_export_selected_clicked()
        elif chosen is act_approve_direct:
            self._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt")
        elif chosen in qc_actions:
            status_val, tag_val, short_label = qc_actions[chosen]
            self._apply_batch_qc_action(status_val, tag_val, short_label)
        elif chosen is act_jump:
            self.navigate_to_segment(row_sid, auto_play=False)
        elif chosen is act_listen:
            self.navigate_to_segment(row_sid, auto_play=True)
        elif chosen is act_studio:
            self.open_in_studio_requested.emit(row_sid)
        elif act_clear is not None and chosen is act_clear:
            self.clear_batch_selection()

    def _compute_hashes_for_segment(self, seg: dict) -> tuple[str, str, str]:
        if callable(self._hash_provider):
            return self._hash_provider(seg)
        from core.review.review_state import (
            compute_segment_audio_hash,
            compute_segment_content_hash,
            compute_segment_visual_hash,
        )

        src_fp = self._review_state.source_fingerprint
        track_id = self._review_state.active_subtitle_source_id
        full_h = compute_segment_content_hash(seg, source_fingerprint=src_fp, active_track_id=track_id)
        audio_h = compute_segment_audio_hash(seg, source_fingerprint=src_fp, active_track_id=track_id)
        visual_h = compute_segment_visual_hash(seg)
        return full_h, audio_h, visual_h

    def _apply_batch_qc_action(
        self,
        status: str,
        tag: Optional[str],
        action_label: str,
        *,
        confirm_hidden: bool = True,
    ) -> bool:
        """Apply a QC status/tag across all valid batch targets (or single valid focus) atomically."""
        if not self._session_active:
            return False

        if self.has_unsaved_quick_edit():
            self._show_notice("Hãy lưu sửa nhanh trước khi đánh dấu QC để không mất nội dung đang sửa.")
            return False
        self._cursor_save_timer.stop()
        targets, from_batch = self._resolve_qc_targets()
        raw_note = self.edit_note.text().strip()

        # Q10: Gap-only Missing Speech branch when no subtitle target exists
        if status == ReviewStatus.MISSING_SPEECH and not targets:
            s_ms = parse_time_to_ms(self.edit_start.text())
            e_ms = parse_time_to_ms(self.edit_end.text())
            if e_ms <= s_ms:
                cur = self._playlist_controller.current_source_ms if self._playlist_controller else 0
                s_ms, e_ms = cur, cur + 2000
                if self._duration_ms > 0:
                    e_ms = min(self._duration_ms, e_ms)
            self._review_state.add_missing_speech_issue(s_ms, e_ms, note=raw_note)
            self._refresh_table_and_metrics()
            self.capture_session_snapshot()
            self.review_state_changed.emit()
            return True

        if not targets:
            return False

        if from_batch and confirm_hidden:
            visible_set = set(self._current_page_ids)
            hidden_cnt = sum(1 for sid in targets if sid not in visible_set)
            if hidden_cnt > 0:
                ans = QMessageBox.question(
                    self,
                    "Xác nhận QC hàng loạt",
                    f"Áp dụng '{action_label}' cho {len(targets)} câu đã chọn "
                    f"(gồm {hidden_cnt} câu ở trang khác hoặc đang bị bộ lọc ẩn)?\n\n"
                    "Nội dung và timing của từng câu sẽ được giữ nguyên.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return False

        # Only override notes if the user actively entered or cleared note text
        note_to_apply: Optional[str] = None
        if self._note_dirty_by_user:
            note_to_apply = raw_note
        elif len(targets) == 1 and raw_note != self._loaded_focus_note:
            note_to_apply = raw_note
        elif len(targets) > 1 and raw_note != "" and raw_note != self._loaded_focus_note:
            note_to_apply = raw_note

        # Pre-validate & prepare per-segment hashes before mutating state
        frozen_targets = list(targets)
        prepared_entries: list[tuple[str, int, int, tuple[str, str, str] | None]] = []
        for sid in frozen_targets:
            pair = self._seg_by_id.get(sid)
            if pair is None:
                continue
            _idx, seg = pair
            raw_s = seg.get("start_ms") if seg.get("start_ms") is not None else seg.get("start", 0)
            raw_e = seg.get("end_ms") if seg.get("end_ms") is not None else seg.get("end", 0)
            s_ms = parse_time_to_ms(raw_s)
            e_ms = parse_time_to_ms(raw_e)
            hashes = self._compute_hashes_for_segment(seg) if status == ReviewStatus.APPROVED else None
            prepared_entries.append((sid, s_ms, e_ms, hashes))

        if not prepared_entries:
            return False

        # Atomic commit with full rollback on any exception (Q08)
        pre_filtered = list(self._filtered_ids)
        old_records = copy.deepcopy(self._review_state.records)
        old_issues = copy.deepcopy(self._review_state.missing_speech_issues)
        old_updated_at = self._review_state.updated_at
        try:
            for sid, s_ms, e_ms, hashes in prepared_entries:
                if status == ReviewStatus.APPROVED:
                    assert hashes is not None
                    full_h, audio_h, visual_h = hashes
                    self._review_state.approve_segment(
                        sid,
                        content_hash=full_h,
                        audio_hash=audio_h,
                        visual_hash=visual_h,
                        start_ms=s_ms,
                        end_ms=e_ms,
                        note=note_to_apply,
                    )
                else:
                    tags_arg = [tag] if tag else []
                    self._review_state.set_segment_status(
                        sid,
                        status,
                        issue_tags=tags_arg,
                        note=note_to_apply,
                    )
                    if status == ReviewStatus.MISSING_SPEECH:
                        self._review_state.add_missing_speech_issue(
                            s_ms,
                            e_ms,
                            note=(note_to_apply or ""),
                        )
        except Exception as exc:
            self._review_state.records = old_records
            self._review_state.missing_speech_issues = old_issues
            self._review_state.updated_at = old_updated_at
            self._show_notice(f"⚠️ Lỗi cập nhật QC hàng loạt ({exc}) — đã hoàn tác toàn bộ thay đổi.")
            return False

        # V1.5 Pending Queue semantics: approving dequeues approved rows & cleans batch selection (T01-T04)
        if status == ReviewStatus.APPROVED:
            approved_set = {sid for sid, *_ in prepared_entries}
            self._batch_selected_ids = [sid for sid in self._batch_selected_ids if sid not in approved_set]
            first_idx = next((i for i, sid in enumerate(pre_filtered) if sid in approved_set), 0)
            next_focus = None
            for cand in pre_filtered[first_idx:]:
                if cand not in approved_set:
                    next_focus = cand
                    break
            if next_focus is None:
                for cand in reversed(pre_filtered[:first_idx]):
                    if cand not in approved_set:
                        next_focus = cand
                        break
            self._active_segment_id = next_focus

        # Moving an approved row to any non-approved status must reveal it in
        # the pending queue, not leave the user on the now-empty approved tab.
        requeued = status != ReviewStatus.APPROVED and any(
            old_records.get(sid) is not None and old_records[sid].status == ReviewStatus.APPROVED
            for sid, *_ in prepared_entries
        )
        if requeued:
            self._show_requeued_targets([sid for sid, *_ in prepared_entries])
        sb = self.table.verticalScrollBar()
        scroll_val = sb.value() if sb is not None else 0
        self._note_dirty_by_user = False
        self._refresh_table_and_metrics()
        if sb is not None and not requeued:
            sb.setValue(scroll_val)

        if status == ReviewStatus.APPROVED and self._queue_view == "pending" and not self._filtered_ids:
            if any(
                self._review_state.records.get(sid) is None
                or self._review_state.records[sid].status != ReviewStatus.APPROVED
                for sid in self._ordered_session_ids()
            ):
                self._show_notice("Bộ lọc hiện tại đã hết câu; vẫn còn câu cần rà soát.")
            elif not self.is_mode_a_queue_completed():
                self._show_notice("Đã duyệt hết sub. Kiểm tra các gap còn lại trước khi kết thúc phiên.")
        elif requeued:
            self._show_notice(f"Đã đưa {len(prepared_entries)} câu về hàng đợi rà soát.")
        else:
            filtered_set = set(self._filtered_ids)
            hidden_after = sum(1 for sid, *_ in prepared_entries if sid not in filtered_set)
            if status != ReviewStatus.APPROVED and hidden_after > 0:
                self._show_notice(
                    f"Đã cập nhật '{action_label}' cho {len(prepared_entries)} câu "
                    f"({hidden_after} câu hiện bị bộ lọc ẩn nhưng vẫn giữ lựa chọn)."
                )

        self.capture_session_snapshot()
        self.review_state_changed.emit()
        if status == ReviewStatus.APPROVED and self.is_mode_a_queue_completed():
            self.review_completion_requested.emit()
        return True

    def _on_approve_clicked(self) -> None:
        self._apply_batch_qc_action(ReviewStatus.APPROVED, None, "Đạt")

    def _on_flag_issue_clicked(self, status: str, tag: str) -> None:
        label_map = {
            ISSUE_TAG_MISSING_SPEECH: "Thiếu thoại",
            ISSUE_TAG_WRONG_TEXT: "Sai chữ",
            ISSUE_TAG_WRONG_TIMING: "Sai timing",
            ISSUE_TAG_EXTRA_SUB: "Thừa sub / Không có thoại",
            ISSUE_TAG_STYLE_ERROR: "Lỗi style (cũ)",
        }
        self._apply_batch_qc_action(status, tag, label_map.get(tag, status))

    def _on_apply_quick_edit(self) -> None:
        if not self._session_active:
            return
        sid = self._active_segment_id
        if not sid or sid not in self._seg_by_id:
            return
        s_ms = parse_time_to_ms(self.edit_start.text())
        e_ms = parse_time_to_ms(self.edit_end.text())
        if e_ms <= s_ms:
            self._show_notice("⚠️ Source End phải lớn hơn Source Start.")
            return
        text = self.edit_text.toPlainText()
        self.edit_segment_requested.emit(sid, text, s_ms, e_ms)

    def _on_add_missing_speech_clicked(self) -> None:
        if not self._session_active:
            return
        s_ms = parse_time_to_ms(self.edit_start.text())
        e_ms = parse_time_to_ms(self.edit_end.text())
        if e_ms <= s_ms:
            cur = self._playlist_controller.current_source_ms if self._playlist_controller else 0
            s_ms = cur
            e_ms = cur + 2000
            if self._duration_ms > 0:
                e_ms = min(self._duration_ms, e_ms)
        pl = self.current_playlist
        if pl is not None and not pl.is_empty and not pl.validate_source_range_single_block(s_ms, e_ms):
            self._show_notice(
                "⚠️ Không thể tạo phụ đề vượt quá điểm nhảy giữa hai block hoặc nằm ngoài block hiện tại."
            )
            return
        text = self.edit_text.toPlainText().strip()
        self.add_missing_speech_requested.emit(s_ms, e_ms, text)

    def _on_open_in_studio_clicked(self) -> None:
        if self._session_active and self._active_segment_id:
            self.open_in_studio_requested.emit(self._active_segment_id)

    # ------------------------------------------------------------------
    # Controller Signal Handlers (never rebuild full table per tick!)
    # ------------------------------------------------------------------

    def _on_controller_state_changed(self, state_val: str) -> None:
        if not self._session_active:
            self.btn_play_pause.setIcon(get_icon("play", "#FFFFFF", 15))
            self._set_playing_segment_highlight(None)
            return
        if state_val == PlaylistState.PLAYING.value:
            self.btn_play_pause.setIcon(get_icon("pause", "#FFFFFF", 15))
            self.btn_retry_seek.hide()
            if self._mode in ("selected", "timeline_audit") and self._playlist_controller is not None:
                self._set_playing_segment_highlight(
                    self._find_segment_id_at_source_ms(int(self._playlist_controller.current_source_ms))
                )
        else:
            self.btn_play_pause.setIcon(get_icon("play", "#FFFFFF", 15))
            if state_val in (
                PlaylistState.FINISHED.value,
                PlaylistState.IDLE.value,
                PlaylistState.ERROR.value,
            ):
                self._set_playing_segment_highlight(None)
            if state_val == PlaylistState.PAUSED.value and not self._restoring_session:
                self.capture_session_snapshot()
                self._cursor_save_timer.start()

    def _on_controller_preview_position_changed(self, preview_ms: int, source_ms: int, block_index: int) -> None:
        if not self._session_active:
            return
        pl = self.current_playlist
        if pl is None or pl.is_empty:
            return
        total_ms = pl.total_preview_ms
        if not self.slider_preview.isSliderDown():
            with QSignalBlocker(self.slider_preview):
                self.slider_preview.setValue(max(0, min(int(preview_ms), total_ms)))
        self.lbl_preview_time.setText(f"Preview: {format_mmss(preview_ms)} / {format_mmss(total_ms)}")
        tag_lbl = self._active_gap_id if (self._mode == "gap_audit" and self._active_gap_id) else f"B{block_index + 1}"
        self.lbl_source_time.setText(f"Source: {ms_to_srt_str(source_ms)} ({tag_lbl})")
        self.mini_timeline.set_playhead_preview_ms(preview_ms)
        if self._mode in ("selected", "timeline_audit"):
            self._set_playing_segment_highlight(self._find_segment_id_at_source_ms(int(source_ms)))
        else:
            self._set_playing_segment_highlight(None)
        if (
            self._mode == "gap_audit"
            and self._mark_state == "MARKING"
            and self._marking_gap_id == self._active_gap_id
            and self._marking_start_ms is not None
        ):
            self.mini_timeline.set_gap_audit_overlays(
                self._review_state.get_gap_markers(self._active_gap_id),
                active_marker_id=self._active_marker_id,
                live_mark_range=(self._marking_start_ms, max(self._marking_start_ms, int(source_ms))),
                heard_ranges=self._review_state.review_session.gap_heard_ranges.get(self._active_gap_id, ()),
            )
        self._review_state.review_position_ms = int(source_ms)
        self._review_state.block_index = int(block_index)
        if not self._restoring_session:
            if self._playlist_controller is not None and self._playlist_controller.state == PlaylistState.PLAYING:
                if not self._cursor_save_timer.isActive():
                    self._cursor_save_timer.start()
            else:
                self._cursor_save_timer.start()

    def _on_controller_block_completed(self, _block_index: int, blk: PreviewBlock) -> None:
        if not self._session_active:
            return
        # Mark selected segments inside completed block as PREVIEWED ONLY — NEVER APPROVED!
        changed = False
        for sid in blk.selected_ids:
            rec = self._review_state.get_record(sid)
            if rec.status == ReviewStatus.PENDING:
                self._review_state.mark_previewed(sid)
                changed = True
        if changed:
            self._refresh_table_and_metrics()
            self.review_state_changed.emit()

    def _on_controller_seek_timeout(self, block_index: int, expected_source_ms: int) -> None:
        if not self._session_active or not self.current_playlist or self.current_playlist.is_empty:
            return
        if self._mode == "gap_audit":
            self.cancel_active_marking()
        self._show_notice(
            f"⚠️ Seek quá hạn tại Block #{block_index + 1} ({ms_to_srt_str(expected_source_ms)}). "
            "Không tự bỏ qua block — bấm 'Thử seek lại'."
        )
        self.btn_retry_seek.show()

    def _on_controller_played_span(self, start_ms: int, end_ms: int) -> None:
        if not self._session_active:
            return
        self._review_state.record_played_span(start_ms, end_ms)
        if self._mode == "gap_audit" and self._active_gap_id:
            self._review_state.record_gap_heard_span(self._active_gap_id, start_ms, end_ms)
            gap_row = next(
                (i for i, g in enumerate(self._mode_c_gaps()) if g.gap_id == self._active_gap_id),
                -1,
            )
            if gap_row >= 0 and gap_row < self.gap_table.rowCount():
                heard_pct = int(round(self._review_state.get_gap_heard_ratio(self._active_gap_id) * 100.0))
                it = self.gap_table.item(gap_row, 4)
                if it is not None:
                    it.setText(f"{heard_pct}%")
                gap = self._review_state.get_gap_item(self._active_gap_id)
                status_item = self.gap_table.item(gap_row, 6)
                if gap is not None and gap.status == "heard" and status_item is not None:
                    status_item.setText("Đã nghe")
                    status_item.setForeground(QColor("#4ADE80"))
