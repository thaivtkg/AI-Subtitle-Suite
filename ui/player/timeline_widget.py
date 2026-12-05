from PySide6.QtCore import QPoint, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget
from core.timeline.gaps import find_timeline_gaps
from core.asr.generation_range import (
    GenerationRange,
    GenerationRangeValidation,
    GenerationRangeStatus,
    validate_generation_range,
)
from ui.player.subtitle_track import SubtitleTrack
from ui.player.timeline_ruler import TimeRuler
from ui.player.waveform_view import WaveformView

from ui.theme import Theme
from ui.widgets.icons import get_icon
from core.media.jog_audio_engine import JogAudioEngine


class PlayheadOverlay(QWidget):
    """[S8-T06] Lớp phủ trong suốt chỉ dùng để vẽ Kim thời gian, tối ưu Overdraw"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)  # Xuyên chuột, không chặn click
        self.playhead_x = 0

    def set_position(self, x: int):
        self.playhead_x = x
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        
        x = self.playhead_x
        h = self.height()
        
        # 1. Vẽ kim playhead 1.5px hairline needle từ y=0 đến self.height()
        pen = QPen(QColor(Theme.DANGER))
        pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.drawLine(x, 0, x, h)

        # 2. Vẽ con trỏ diamond handle trên ruler (y: 0..8)
        from PySide6.QtGui import QPolygonF, QBrush
        from PySide6.QtCore import QPointF
        diamond = QPolygonF([
            QPointF(x, 8),
            QPointF(x - 5, 0),
            QPointF(x + 5, 0),
        ])
        painter.setBrush(QBrush(QColor(Theme.DANGER)))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(diamond)

class TimelineContainer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        # Khởi tạo các Component cốt lõi
        self.ruler = TimeRuler()
        self.ruler.setObjectName("timeline_ruler")
        self.waveform = WaveformView()
        self.waveform.setObjectName("timeline_waveform")
        self.track = SubtitleTrack()  # <--- THÊM TRACK
        self.track.setObjectName("timeline_track")
        
        self.layout.addWidget(self.ruler)
        self.layout.addWidget(self.waveform)
        self.layout.addWidget(self.track) # <--- ĐẨY VÀO LAYOUT
        self.gap_row = QWidget()
        self.gap_row.setObjectName("timeline_gap_row")
        gap_layout = QHBoxLayout(self.gap_row)
        gap_layout.setContentsMargins(6, 2, 6, 2)
        self.start_range_edit = QLineEdit()
        self.start_range_edit.setObjectName("timeline_start_range_edit")
        self.start_range_edit.setFont(Theme.mono_font(9))
        self.start_range_edit.setPlaceholderText("00:00:00,000")
        self.start_range_edit.setToolTip(
            "Mốc bắt đầu (hỗ trợ HH:MM:SS,mmm · MM:SS.mmm · MM:SS · hoặc số giây như 12.5)"
        )
        self.start_range_edit.setMaximumWidth(104)
        pin_btn_style = (
            f"QPushButton {{"
            f"  background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.CYAN}; border: 1px solid {Theme.BORDER_MUTED};"
            f"  border-radius: 6px; padding: 1px 6px; font-weight: 600; font-size: 11px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  border-color: {Theme.CYAN}; background-color: {Theme.SURFACE_SOFT}; color: {Theme.TEXT_PRIMARY};"
            f"}}"
            f"QPushButton:disabled {{"
            f"  color: {Theme.TEXT_DISABLED}; border-color: {Theme.BORDER}; background-color: {Theme.BG_APP};"
            f"}}"
        )
        self.btn_pin_start = QPushButton("In")
        self.btn_pin_start.setObjectName("btn_pin_start_playhead")
        self.btn_pin_start.setIcon(get_icon("pin", Theme.CYAN, 13))
        self.btn_pin_start.setIconSize(QSize(13, 13))
        self.btn_pin_start.setCursor(Qt.PointingHandCursor)
        self.btn_pin_start.setToolTip("Ghim mốc Playhead hiện tại vào Start (giữ video đang chạy)")
        self.btn_pin_start.setStyleSheet(pin_btn_style)
        self.btn_pin_start.setFixedHeight(self.start_range_edit.sizeHint().height())
        self.btn_pin_start.setEnabled(False)

        self.end_range_edit = QLineEdit()
        self.end_range_edit.setObjectName("timeline_end_range_edit")
        self.end_range_edit.setFont(Theme.mono_font(9))
        self.end_range_edit.setPlaceholderText("00:00:00,000")
        self.end_range_edit.setToolTip(
            "Mốc kết thúc (hỗ trợ HH:MM:SS,mmm · MM:SS.mmm · MM:SS · hoặc số giây như 15.5). Nhấn Enter để tạo Timing."
        )
        self.end_range_edit.setMaximumWidth(104)
        self.btn_pin_end = QPushButton("Out")
        self.btn_pin_end.setObjectName("btn_pin_end_playhead")
        self.btn_pin_end.setIcon(get_icon("pin", Theme.WARNING, 13))
        self.btn_pin_end.setIconSize(QSize(13, 13))
        self.btn_pin_end.setCursor(Qt.PointingHandCursor)
        self.btn_pin_end.setToolTip("Tạm dừng video & ghim chính xác mốc Playhead vào End")
        self.btn_pin_end.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.WARNING}; border: 1px solid {Theme.BORDER_MUTED};"
            f"  border-radius: 6px; padding: 1px 6px; font-weight: 600; font-size: 11px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  border-color: {Theme.WARNING}; background-color: {Theme.SURFACE_SOFT}; color: {Theme.TEXT_PRIMARY};"
            f"}}"
            f"QPushButton:disabled {{"
            f"  color: {Theme.TEXT_DISABLED}; border-color: {Theme.BORDER}; background-color: {Theme.BG_APP};"
            f"}}"
        )
        self.btn_pin_end.setFixedHeight(self.end_range_edit.sizeHint().height())
        self.btn_pin_end.setEnabled(False)
        self.range_duration = QLabel("--")
        self.range_duration.setObjectName("timeline_range_duration")
        self.range_duration.setFont(Theme.mono_font(9))
        self.range_duration.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-family: {Theme.FONT_MONO}; font-size: 11px;")
        self.range_validation = QLabel()
        self.range_validation.setObjectName("timeline_range_validation")
        self.range_validation.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.range_validation.setWordWrap(False)
        self.btn_snap_overlap = QPushButton("Snap viền")
        self.btn_snap_overlap.setObjectName("btn_snap_overlap")
        self.btn_snap_overlap.setIcon(get_icon("magnet", Theme.WARNING, 13))
        self.btn_snap_overlap.setIconSize(QSize(13, 13))
        self.btn_snap_overlap.setToolTip("Tự động co mốc kết thúc của phụ đề trước lại (cách phụ đề sau 20ms) để triệt tiêu vùng chồng lấn")
        self.btn_snap_overlap.setStyleSheet(
            f"background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.WARNING}; border: 1px solid {Theme.WARNING}; border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px;"
        )
        self.btn_snap_overlap.setEnabled(False)
        self.btn_snap_overlap.hide()

        self.btn_snap_edge_to_playhead = QPushButton("⇤ Kéo Start → Kim")
        self.btn_snap_edge_to_playhead.setObjectName("btn_snap_edge_to_playhead")
        self.btn_snap_edge_to_playhead.setCursor(Qt.PointingHandCursor)
        self.btn_snap_edge_to_playhead.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.CYAN}; border: 1px solid {Theme.CYAN};"
            f"  border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: rgba(56, 189, 248, 0.16); color: {Theme.TEXT_PRIMARY}; border-color: {Theme.ACCENT_HOVER};"
            f"}}"
        )
        self.btn_snap_edge_to_playhead.setEnabled(False)
        self.btn_snap_edge_to_playhead.hide()

        self.create_manual_gap_button = QPushButton("Tạo Timing thủ công")
        self.create_manual_gap_button.setObjectName("btn_create_manual_gap")
        self.create_manual_gap_button.setIcon(get_icon("plus", Theme.CYAN, 13))
        self.create_manual_gap_button.setIconSize(QSize(13, 13))
        self.create_manual_gap_button.setStyleSheet(
            f"background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.CYAN}; border: 1px solid {Theme.CYAN}; border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px;"
        )
        self.create_manual_gap_button.setEnabled(False)
        self.generate_gap_button = QPushButton("Generate")
        self.generate_gap_button.setEnabled(False)
        self.play_segment_button = QPushButton("Play Segment")
        self.play_segment_button.setObjectName("btn_play_segment")
        self.play_segment_button.setStyleSheet(
            f"QPushButton {{ background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_PRIMARY}; border: 1px solid {Theme.BORDER_MUTED}; "
            f"border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px; }} "
            f"QPushButton:hover {{ border-color: {Theme.CYAN}; background-color: {Theme.SURFACE_SOFT}; }}"
        )
        self.play_segment_button.setEnabled(False)
        self.play_segment_button.hide()
        self.export_audio_button = QPushButton("Xuất Audio")
        self.export_audio_button.setObjectName("btn_export_segment_audio")
        self.export_audio_button.setToolTip(
            "Xuất đoạn âm thanh của segment đang chọn (WAV / MP3, giữ chất lượng âm thanh gốc)"
        )
        self.export_audio_button.setStyleSheet(
            f"background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.CYAN}; border: 1px solid {Theme.CYAN}; "
            f"border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px;"
        )
        self.export_audio_button.setEnabled(False)
        self.export_audio_button.hide()
        self.moan_filter_button = QPushButton("Giảm chói / Rõ thoại")
        self.moan_filter_button.setObjectName("btn_timeline_moan_filter")
        self.moan_filter_button.setIcon(get_icon("headphones", Theme.TEXT_SECONDARY, 13))
        self.moan_filter_button.setIconSize(QSize(13, 13))
        self.moan_filter_button.setCheckable(True)
        self.moan_filter_button.setChecked(False)
        self.moan_filter_button.setCursor(Qt.PointingHandCursor)
        self.moan_filter_button.setToolTip(
            "Bật để nén đỉnh hét/rên và đẩy rõ phụ âm khi nghe thử đoạn sub & xuất audio "
            "(không xóa hẳn giọng rên; đồng bộ với cài đặt ASR/VAD)"
        )
        self.moan_filter_button.setStyleSheet(
            f"QPushButton {{"
            f"  background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_SECONDARY}; border: 1px solid {Theme.BORDER_MUTED};"
            f"  border-radius: 6px; padding: 2px 7px; font-weight: 600; font-size: 11px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  border-color: {Theme.TEXT_MUTED}; color: {Theme.TEXT_PRIMARY}; background-color: {Theme.SURFACE_SOFT};"
            f"}}"
            f"QPushButton:checked {{"
            f"  background-color: rgba(16, 185, 129, 0.18); color: {Theme.SUCCESS}; border: 1px solid {Theme.SUCCESS};"
            f"}}"
            f"QPushButton:checked:hover {{"
            f"  background-color: rgba(16, 185, 129, 0.28); border-color: {Theme.SUCCESS}; color: {Theme.TEXT_PRIMARY};"
            f"}}"
        )
        self.moan_filter_button.setFixedHeight(self.export_audio_button.sizeHint().height())
        gap_layout.setSpacing(5)
        gap_layout.addWidget(QLabel("Start"))
        gap_layout.addWidget(self.start_range_edit)
        gap_layout.addWidget(self.btn_pin_start)
        gap_layout.addWidget(QLabel("End"))
        gap_layout.addWidget(self.end_range_edit)
        gap_layout.addWidget(self.btn_pin_end)
        gap_layout.addWidget(QLabel("Duration"))
        gap_layout.addWidget(self.range_duration)
        gap_layout.addWidget(self.btn_snap_overlap)
        gap_layout.addWidget(self.btn_snap_edge_to_playhead)
        gap_layout.addWidget(self.create_manual_gap_button)
        gap_layout.addWidget(self.generate_gap_button)
        gap_layout.addWidget(self.play_segment_button)
        gap_layout.addWidget(self.export_audio_button)
        gap_layout.addWidget(self.moan_filter_button)
        gap_layout.addWidget(self.range_validation, stretch=1)
        self.layout.addWidget(self.gap_row)
        self.gap_row.hide()
        self.layout.addStretch()

        self.playhead = PlayheadOverlay(self)
        self._sync_playhead_geometry()

    def _sync_playhead_geometry(self):
        waveform_bottom = self.waveform.y() + self.waveform.height()
        if self.waveform.y() <= 0:
            waveform_bottom = self.ruler.height() + self.waveform.height()
        self.playhead.setGeometry(0, 0, self.width(), max(0, waveform_bottom))

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_playhead_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_playhead_geometry()

class TimelineWidget(QScrollArea):
    seek_requested = Signal(int)
    gap_selected = Signal(object)
    range_generation_requested = Signal(int, int)
    generation_range_selected = Signal()
    play_segment_requested = Signal()
    export_audio_requested = Signal()
    export_gap_audio_requested = Signal()
    moan_filter_toggled = Signal(bool)
    pause_playback_requested = Signal()
    workflow_reset = Signal()
    timing_edit_started = Signal()
    manual_timing_requested = Signal(int, int)
    snap_overlap_requested = Signal(str)
    snap_edge_to_playhead_requested = Signal(str, str, int)  # (segment_id, "start"|"end", playhead_ms)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setMinimumHeight(190)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet(f"""
            QScrollArea {{
                border: 1px solid {Theme.BORDER};
                background-color: {Theme.BG_APP};
            }}
            QScrollBar:horizontal {{
                background: {Theme.SURFACE};
                height: 14px;
                margin: 2px 4px;
                border-radius: 7px;
            }}
            QScrollBar::handle:horizontal {{
                background: {Theme.BORDER_MUTED};
                min-width: 72px;
                border: 3px solid {Theme.SURFACE};
                border-radius: 7px;
            }}
            QScrollBar::handle:horizontal:hover {{
                background: {Theme.TEXT_MUTED};
            }}
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal {{
                width: 0px;
            }}
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal {{
                background: {Theme.SURFACE};
            }}
        """)

        self.setObjectName("timeline_widget")
        self.setFocusPolicy(Qt.StrongFocus)
        self.jog_engine = JogAudioEngine(self)
        self.container = TimelineContainer()
        self.container.setObjectName("timeline_container")
        self.setWidget(self.container)

        # Anchor gap_row directly on TimelineWidget (outside the horizontally scrolled
        # TimelineContainer) so playing/scrolling never causes layout jitter, while keeping
        # self.container.gap_row and all child attributes intact for callers/tests.
        self.gap_row = self.container.gap_row
        self.container.layout.removeWidget(self.gap_row)
        self.gap_row.setParent(self)
        self.gap_row.setAutoFillBackground(True)
        self.gap_row.setStyleSheet(f"QWidget#timeline_gap_row {{ background-color: {Theme.BG_APP}; border-top: 1px solid {Theme.BORDER}; }}")
        self.gap_row.hide()

        self.duration_ms = 0
        self.selected_gap = None
        self.generation_range = None
        self.range_validation = None
        self._generation_busy = False
        self._minimum_height_before_gap = None
        self._current_playhead_ms = 0
        self.playhead_ms_provider = None
        self.pixels_per_second = 100

        # --- CƠ CHẾ AUTO-SCROLL ---
        self.auto_scroll_enabled = True
        self._internal_scroll = False # Phân biệt cuộn do Code hay do User
        self.horizontalScrollBar().valueChanged.connect(self._on_user_scroll)
        self.container.track.gap_clicked.connect(self.select_gap)
        self.container.track.segment_clicked.connect(lambda *_: self.clear_gap_selection())
        self.container.track.live_edit_updated.connect(lambda changes, mode: self.container.waveform.set_selected_range(changes[0][1], changes[0][2]) if changes else None)
        self.container.start_range_edit.editingFinished.connect(self._on_manual_range_changed)
        self.container.end_range_edit.editingFinished.connect(self._on_manual_range_changed)
        self.container.start_range_edit.textEdited.connect(self._on_manual_range_text_edited)
        self.container.end_range_edit.textEdited.connect(self._on_manual_range_text_edited)
        self.container.start_range_edit.returnPressed.connect(self._on_start_range_return_pressed)
        self.container.end_range_edit.returnPressed.connect(self._on_end_range_return_pressed)
        self.btn_pin_start = self.container.btn_pin_start
        self.btn_pin_end = self.container.btn_pin_end
        self.btn_pin_start.clicked.connect(self.pin_start_from_playhead)
        self.btn_pin_end.clicked.connect(self.pin_end_from_playhead)
        self.container.create_manual_gap_button.clicked.connect(self._emit_manual_timing_creation)
        self.container.generate_gap_button.clicked.connect(self._emit_range_generation)
        self.container.play_segment_button.clicked.connect(self.play_segment_requested.emit)
        self.export_audio_button = self.container.export_audio_button
        self._export_audio_menu = None
        self.export_audio_button.clicked.connect(self._on_export_audio_button_clicked)
        self.moan_filter_button = self.container.moan_filter_button
        self.moan_filter_button.toggled.connect(self.moan_filter_toggled.emit)
        self.btn_snap_overlap = self.container.btn_snap_overlap
        self.btn_snap_overlap.clicked.connect(lambda: self.snap_overlap_requested.emit(""))
        self.btn_snap_edge_to_playhead = self.container.btn_snap_edge_to_playhead
        self.btn_snap_edge_to_playhead.clicked.connect(self._on_snap_edge_to_playhead_clicked)
        self._overlap_count = 0
        self.container.track.overlap_status_changed.connect(self._on_overlap_status_changed)
        self._sync_pin_buttons_enabled()
        self._sync_snap_edge_button()

    def set_moan_filter_checked(self, enabled: bool):
        btn = getattr(self, "moan_filter_button", None)
        if btn is None:
            return
        with QSignalBlocker(btn):
            btn.setChecked(bool(enabled))

    def snap_overlap(self, segment_id: str = ""):
        self.snap_overlap_requested.emit(segment_id)

    def _on_overlap_status_changed(self, count: int):
        self._overlap_count = max(0, int(count or 0))
        if hasattr(self, "btn_snap_overlap"):
            self.btn_snap_overlap.setEnabled(self._overlap_count > 0)
        self._sync_gap_row_action_buttons()

    def _resolve_playhead_edge_snap_action(self, playhead_ms: int | None = None) -> tuple[str, str, int] | None:
        """Xác định hướng kéo mép Start/End tới kim Playhead theo vị trí tương đối với câu đang chọn."""
        if getattr(self, "_generation_busy", False) or self.duration_ms <= 0:
            return None
        segment = self.focused_segment
        if segment is None:
            return None
        ph = self._current_playhead_ms if playhead_ms is None else max(0, min(int(playhead_ms), int(self.duration_ms)))
        min_dur_ms = 100
        # Kim nằm bên trong câu (cắt đầu thừa) hoặc ngoài bên trái câu (mở rộng Start lùi về kim)
        if (0 <= ph < segment.start_ms) or (segment.start_ms < ph <= segment.end_ms - min_dur_ms):
            return (segment.segment_id, "start", ph)
        # Kim nằm ngoài bên phải câu (kéo End mở rộng ra tới kim)
        if segment.end_ms < ph <= self.duration_ms:
            return (segment.segment_id, "end", ph)
        return None

    def _sync_gap_row_action_buttons(self):
        """Giữ thanh thao tác dưới Timeline gọn gàng: hiển thị theo ngữ cảnh tối đa 3 nút cùng lúc."""
        c = self.container
        focused = self.focused_segment is not None
        selected_segments = [] if focused else self._selected_valid_segments()
        multi_selected = len(selected_segments) > 1
        has_exportable = focused or multi_selected
        has_overlap = getattr(self, "_overlap_count", 0) > 0
        snap_edge_action = self._resolve_playhead_edge_snap_action() if focused else None

        # Cập nhật text/enabled của btn_snap_edge_to_playhead
        edge_btn = getattr(self, "btn_snap_edge_to_playhead", None)
        if edge_btn is not None:
            if snap_edge_action is None:
                edge_btn.setEnabled(False)
            else:
                _seg_id, edge, ph = snap_edge_action
                ts = self._format_ms(ph)
                if edge == "start":
                    edge_btn.setText("⇤ Kéo Start → Kim")
                    edge_btn.setToolTip(f"Kéo mép trái (Start) của câu đang chọn tới vị trí kim Playhead ({ts})")
                else:
                    edge_btn.setText("⇥ Kéo End → Kim")
                    edge_btn.setToolTip(f"Kéo mép phải (End) của câu đang chọn tới vị trí kim Playhead ({ts})")
                edge_btn.setEnabled(True)

        if hasattr(self, "btn_snap_overlap"):
            self.btn_snap_overlap.setEnabled(has_overlap)

        # Phân bổ tối đa 3 nút hiển thị theo ngữ cảnh
        if focused:
            show_edge = snap_edge_action is not None
            show_overlap = has_overlap and (not show_edge)
            show_manual = False
            show_generate = False
            show_play = True
            show_export = True
            show_moan = (not show_edge) and (not show_overlap)
        elif multi_selected:
            show_overlap = has_overlap
            show_edge = False
            show_manual = False
            show_generate = False
            show_play = False
            show_export = True
            show_moan = True
        else:
            show_overlap = has_overlap
            show_edge = False
            show_manual = True
            show_generate = True
            show_play = False
            show_export = False
            show_moan = not show_overlap

        if hasattr(self, "btn_snap_overlap"):
            self.btn_snap_overlap.setVisible(show_overlap)
        if edge_btn is not None:
            edge_btn.setVisible(show_edge)
        c.create_manual_gap_button.setVisible(show_manual)
        c.generate_gap_button.setVisible(show_generate)
        c.play_segment_button.setVisible(show_play)
        c.export_audio_button.setVisible(show_export)
        c.moan_filter_button.setVisible(show_moan)

    def _sync_snap_edge_button(self):
        self._sync_gap_row_action_buttons()

    def _on_snap_edge_to_playhead_clicked(self):
        live_ph = self._resolve_current_playhead_ms()
        action = self._resolve_playhead_edge_snap_action(playhead_ms=live_ph)
        if action is None:
            self._sync_snap_edge_button()
            return
        seg_id, edge, ph = action
        self.snap_edge_to_playhead_requested.emit(seg_id, edge, ph)

    @property
    def focused_segment(self):
        track = self.container.track
        if self.generation_range is not None or len(track.selected_ids) != 1:
            return None
        segment = next((s for s in track.segments if s.segment_id in track.selected_ids), None)
        if segment and 0 <= segment.start_ms < segment.end_ms <= self.duration_ms:
            return segment
        return None

    def _selected_valid_segments(self):
        track = self.container.track
        if self.generation_range is not None or not track.selected_ids:
            return []
        return [
            s
            for s in track.segments
            if s.segment_id in track.selected_ids and 0 <= s.start_ms < s.end_ms <= self.duration_ms
        ]

    def refresh_segment_focus(self):
        segment = self.focused_segment
        focused = segment is not None
        selected_segments = [] if focused else self._selected_valid_segments()
        multi_selected = len(selected_segments) > 1
        has_exportable = focused or multi_selected

        self.container.start_range_edit.setReadOnly(focused or multi_selected)
        self.container.end_range_edit.setReadOnly(focused or multi_selected)
        self.container.play_segment_button.setVisible(focused)
        self.container.play_segment_button.setEnabled(focused)
        self.container.export_audio_button.setVisible(has_exportable)
        self.container.export_audio_button.setEnabled(has_exportable)
        self.container.generate_gap_button.setVisible(not has_exportable)
        self.container.create_manual_gap_button.setVisible(True)
        if has_exportable:
            self.container.create_manual_gap_button.setEnabled(self.duration_ms > 0)
            self.container.create_manual_gap_button.setToolTip(
                "Chuyển sang nhập Start / End để tạo Timing thủ công mới"
            )
        else:
            self.container.create_manual_gap_button.setToolTip(
                "Tạo 1 câu Timing trống đúng mốc Start → End đã nhập"
            )
        self._sync_pin_buttons_enabled()
        if segment:
            self._show_range_row()
            self.container.export_audio_button.setText("Xuất Audio")
            self.container.start_range_edit.setText(self._format_ms(segment.start_ms))
            self.container.end_range_edit.setText(self._format_ms(segment.end_ms))
            self.container.range_duration.setText(self._format_ms(segment.end_ms - segment.start_ms))
            self.container.range_validation.setText("Kéo mép trái/phải để chỉnh thời gian.")
            self.container.waveform.set_selected_range(segment.start_ms, segment.end_ms)
        elif multi_selected:
            self._show_range_row()
            total_ms = sum(max(0, s.end_ms - s.start_ms) for s in selected_segments)
            self.container.export_audio_button.setText(f"Xuất Audio ({len(selected_segments)} đoạn) ▾")
            self.container.start_range_edit.clear()
            self.container.end_range_edit.clear()
            self.container.range_duration.setText(self._format_ms(total_ms))
            self.container.range_validation.setText(f"Đã chọn {len(selected_segments)} đoạn phụ đề.")
        self._sync_snap_edge_button()

    def _on_export_audio_button_clicked(self):
        selected_segments = [] if self.focused_segment is not None else self._selected_valid_segments()
        if len(selected_segments) < 2:
            self.export_audio_requested.emit()
            return

        ordered = sorted(selected_segments, key=lambda s: (s.start_ms, s.end_ms))
        gap_count = sum(1 for a, b in zip(ordered, ordered[1:]) if b.start_ms > a.end_ms)

        if self._export_audio_menu is not None:
            self._export_audio_menu.close()
            self._export_audio_menu.deleteLater()

        menu = QMenu(self)
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 4px 0px;
            }}
            QMenu::item {{
                padding: 6px 14px;
                font-size: 12px;
            }}
            QMenu::item:selected {{
                background-color: rgba(56, 189, 248, 0.16);
                color: {Theme.CYAN};
            }}
            QMenu::item:disabled {{
                color: {Theme.TEXT_MUTED};
            }}
            """
        )
        act_subs = menu.addAction(
            f"Xuất Audio các đoạn sub đã chọn ({len(selected_segments)} đoạn)"
        )
        act_subs.triggered.connect(self.export_audio_requested.emit)

        act_gaps = menu.addAction(
            f"Xuất Audio khoảng giữa các đoạn sub ({gap_count} khoảng)"
        )
        act_gaps.setEnabled(gap_count > 0)
        act_gaps.triggered.connect(self.export_gap_audio_requested.emit)

        self._export_audio_menu = menu
        btn = self.export_audio_button
        menu_h = menu.sizeHint().height()
        below_pos = btn.mapToGlobal(QPoint(0, btn.height() + 2))
        screen = QGuiApplication.screenAt(below_pos) or QGuiApplication.primaryScreen()
        if screen is not None and below_pos.y() + menu_h > screen.availableGeometry().bottom():
            pos = btn.mapToGlobal(QPoint(0, -menu_h - 4))
        else:
            pos = below_pos
        menu.popup(pos)

    @staticmethod
    def _format_ms(value):
        seconds, milliseconds = divmod(value, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"

    def select_gap(self, gap):
        if gap not in self.container.track.gaps:
            return
        self.clear_gap_selection()
        self.gap_selected.emit(gap)
        self.selected_gap = gap
        self.container.track.selected_gap = gap
        self.container.track.update()
        self._show_range_row()
        self._apply_generation_range(gap.start_ms, gap.end_ms, update_fields=True)

    def _sync_gap_row_geometry(self):
        if not hasattr(self, "gap_row") or self.gap_row is None:
            return
        if self.gap_row.isHidden():
            self.setViewportMargins(0, 0, 0, 0)
            return
        gap_h = max(30, self.gap_row.sizeHint().height())
        self.setViewportMargins(0, 0, 0, gap_h)
        vp = self.viewport().geometry()
        self.gap_row.setGeometry(vp.x(), vp.y() + vp.height(), max(1, vp.width()), gap_h)
        self.gap_row.raise_()

    def _hide_range_row(self):
        self.gap_row.hide()
        self._sync_gap_row_geometry()

    def _show_range_row(self):
        self.gap_row.show()
        if self.gap_row.layout():
            self.gap_row.layout().setContentsMargins(8, 2, 8, 2)
        if self._minimum_height_before_gap is None:
            self._minimum_height_before_gap = self.minimumHeight()
        required_height = (
            self.container.ruler.height()
            + self.container.waveform.height()
            + self.container.track.height()
            + self.gap_row.sizeHint().height()
            + self.horizontalScrollBar().sizeHint().height()
            + 2 * self.frameWidth()
        )
        self.setMinimumHeight(max(self._minimum_height_before_gap, required_height))
        self._sync_gap_row_geometry()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_gap_row_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_gap_row_geometry()

    def clear_gap_selection(self):
        if not getattr(self, "_suppress_workflow_reset_pause", False):
            self.workflow_reset.emit()
        self.container.waveform.clear_selected_range()
        self.selected_gap = None
        self.generation_range = None
        self.range_validation = None
        self.container.track.selected_gap = None
        self.container.track.update()
        self.container.start_range_edit.clear()
        self.container.end_range_edit.clear()
        self.container.range_duration.setText("--")
        self.container.range_validation.clear()
        self.container.generate_gap_button.setEnabled(False)
        self.container.generate_gap_button.show()
        self.container.create_manual_gap_button.setEnabled(False)
        self.container.create_manual_gap_button.show()
        self.container.play_segment_button.hide()
        self.container.play_segment_button.setEnabled(False)
        self.container.export_audio_button.hide()
        self.container.export_audio_button.setEnabled(False)
        self.container.export_audio_button.setText("Xuất Audio")
        self.container.start_range_edit.setReadOnly(False)
        self.container.end_range_edit.setReadOnly(False)
        if self.duration_ms > 0:
            self._show_range_row()
        else:
            self._hide_range_row()
        if self._minimum_height_before_gap is not None and self.duration_ms <= 0:
            self.setMinimumHeight(self._minimum_height_before_gap)
            self._minimum_height_before_gap = None
        self._sync_pin_buttons_enabled()
        self._sync_gap_row_action_buttons()

    def _sync_pin_buttons_enabled(self):
        has_media = self.duration_ms > 0
        for attr in ("btn_pin_start", "btn_pin_end"):
            btn = getattr(self, attr, None)
            if btn is not None:
                btn.setEnabled(has_media)

    def _resolve_current_playhead_ms(self) -> int:
        val = None
        provider = getattr(self, "playhead_ms_provider", None)
        if callable(provider):
            try:
                val = int(provider())
            except Exception:
                val = None
        if val is None:
            val = int(getattr(self, "_current_playhead_ms", 0) or 0)
        if self.duration_ms > 0:
            return max(0, min(val, int(self.duration_ms)))
        return max(0, val)

    def _switch_to_manual_input_without_pause(
        self, *, clear_start: bool = False, clear_end: bool = False
    ):
        """Mở khóa nhập Start/End thủ công khi ghim playhead mà không phát workflow_reset làm pause video."""
        prev_start = self.container.start_range_edit.text()
        prev_end = self.container.end_range_edit.text()
        self._suppress_workflow_reset_pause = True
        try:
            self.generation_range_selected.emit()
            self.container.track.set_selection(set())
        finally:
            self._suppress_workflow_reset_pause = False
        self.selected_gap = None
        self.container.track.selected_gap = None
        self.container.track.update()
        self.generation_range = None
        self.range_validation = None
        self.container.waveform.clear_selected_range()
        self.container.play_segment_button.hide()
        self.container.play_segment_button.setEnabled(False)
        self.container.export_audio_button.hide()
        self.container.export_audio_button.setEnabled(False)
        self.container.export_audio_button.setText("Xuất Audio")
        self.container.generate_gap_button.show()
        self.container.generate_gap_button.setEnabled(False)
        self.container.create_manual_gap_button.show()
        self.container.create_manual_gap_button.setEnabled(False)
        self.container.start_range_edit.setReadOnly(False)
        self.container.end_range_edit.setReadOnly(False)
        if clear_start:
            self.container.start_range_edit.clear()
        else:
            self.container.start_range_edit.setText(prev_start)
        if clear_end:
            self.container.end_range_edit.clear()
        else:
            self.container.end_range_edit.setText(prev_end)
        if self.duration_ms > 0:
            self._show_range_row()
        self._sync_pin_buttons_enabled()
        self._sync_gap_row_action_buttons()

    def pin_start_from_playhead(self):
        """Ghim mốc Playhead hiện tại vào ô Start và giữ nguyên trạng thái đang phát của video."""
        if self.duration_ms <= 0:
            return
        was_focused = (
            self.focused_segment is not None
            or bool(self._selected_valid_segments())
            or self.container.start_range_edit.isReadOnly()
        )
        if was_focused:
            self._switch_to_manual_input_without_pause(clear_start=False, clear_end=True)
        playhead_ms = self._resolve_current_playhead_ms()
        self.container.start_range_edit.setText(self._format_ms(playhead_ms))
        self._on_manual_range_text_edited()

    def pin_end_from_playhead(self):
        """Phát lệnh tạm dừng video TRƯỚC rồi đọc và ghim chính xác mốc Playhead vào ô End."""
        if self.duration_ms <= 0:
            return
        self.pause_playback_requested.emit()
        playhead_ms = self._resolve_current_playhead_ms()
        was_focused = (
            self.focused_segment is not None
            or bool(self._selected_valid_segments())
            or self.container.end_range_edit.isReadOnly()
        )
        if was_focused:
            self._switch_to_manual_input_without_pause(clear_start=True, clear_end=False)
            self.container.end_range_edit.setText(self._format_ms(playhead_ms))
            self._on_manual_range_text_edited()
            self.container.range_validation.setText(
                "Đã ghim End. Hãy nhập hoặc ghim thêm mốc Start để tạo Timing."
            )
            self.container.start_range_edit.setFocus()
            return
        self.container.end_range_edit.setText(self._format_ms(playhead_ms))
        self._on_manual_range_text_edited()
        self.container.end_range_edit.setFocus()

    def set_generation_range(self, start_ms, end_ms, *, update_fields=True):
        """Set the single transient range; waveform is only its visual projection."""
        self.clear_gap_selection()
        self.generation_range_selected.emit()
        self.container.track.set_selection(set())
        self.selected_gap = None
        self.container.track.selected_gap = None
        self.container.track.update()
        self._show_range_row()
        self._apply_generation_range(start_ms, end_ms, update_fields)

    def _apply_generation_range(self, start_ms, end_ms, update_fields):
        try:
            start_ms, end_ms = int(start_ms), int(end_ms)
        except (TypeError, ValueError, OverflowError):
            self.generation_range = None
            self.container.waveform.clear_selected_range()
            self._refresh_range_validation()
            return

        self.generation_range = GenerationRange(start_ms, end_ms)
        if update_fields:
            self.container.start_range_edit.setText(self._format_ms(start_ms))
            self.container.end_range_edit.setText(self._format_ms(end_ms))
        if 0 <= start_ms < end_ms <= self.duration_ms:
            self.container.waveform.set_selected_range(start_ms, end_ms)
        else:
            self.container.waveform.clear_selected_range()
        self._refresh_range_validation()

    def begin_manual_timing_input(self):
        """Mở chế độ nhập trực tiếp Start / End để tạo Timing thủ công mới (không cần chọn Gap trước)."""
        if self.duration_ms <= 0:
            return
        self.clear_gap_selection()
        self.generation_range_selected.emit()
        self.container.track.set_selection(set())
        self.container.start_range_edit.setReadOnly(False)
        self.container.end_range_edit.setReadOnly(False)
        self._show_range_row()
        self.container.range_validation.setText(
            "Nhập Start và End (VD: 01:20,500 hoặc 80.5) rồi nhấn Enter hoặc bấm Tạo Timing."
        )
        self.container.start_range_edit.setFocus()

    def _on_manual_range_text_edited(self, *_args):
        """Xác thực trực tiếp khi người dùng đang gõ Start / End (không dịch con trỏ, bật nút ngay khi hợp lệ)."""
        if (
            self.container.start_range_edit.isReadOnly()
            or self.container.end_range_edit.isReadOnly()
        ):
            return
        from core.asr.generation_range import parse_timecode_ms

        start_text = self.container.start_range_edit.text().strip()
        end_text = self.container.end_range_edit.text().strip()
        if not start_text or not end_text:
            self.generation_range = None
            self.range_validation = None
            self.container.waveform.clear_selected_range()
            self.container.range_duration.setText("--")
            self.container.generate_gap_button.setEnabled(False)
            self.container.create_manual_gap_button.setEnabled(False)
            if start_text or end_text:
                self.container.range_validation.setText("Nhập đủ cả Start và End để tạo Timing.")
            else:
                self.container.range_validation.clear()
            return

        if self.container.track.selected_ids or self.selected_gap is not None:
            self.generation_range_selected.emit()
            self.container.track.set_selection(set())
            self.selected_gap = None
            self.container.track.selected_gap = None
            self.container.track.update()

        try:
            start_ms = parse_timecode_ms(start_text)
            end_ms = parse_timecode_ms(end_text)
        except ValueError:
            self.generation_range = None
            self.container.waveform.clear_selected_range()
            self._refresh_range_validation(GenerationRangeStatus.INVALID_FORMAT)
            return
        self._apply_generation_range(start_ms, end_ms, update_fields=False)

    def _on_start_range_return_pressed(self):
        if self.container.start_range_edit.isReadOnly():
            return
        if not self.container.end_range_edit.text().strip():
            self.container.end_range_edit.setFocus()
            return
        self._on_manual_range_text_edited()
        self._emit_manual_timing_creation()

    def _on_end_range_return_pressed(self):
        if self.container.end_range_edit.isReadOnly():
            return
        self._on_manual_range_text_edited()
        self._emit_manual_timing_creation()

    def _on_manual_range_changed(self):
        if (
            self.container.start_range_edit.isReadOnly()
            or self.container.end_range_edit.isReadOnly()
        ):
            return
        from core.asr.generation_range import parse_timecode_ms

        start_text = self.container.start_range_edit.text()
        end_text = self.container.end_range_edit.text()
        if not start_text.strip() and not end_text.strip():
            return
        self.clear_gap_selection()
        self.generation_range_selected.emit()
        self.container.track.set_selection(set())
        self.container.start_range_edit.setText(start_text)
        self.container.end_range_edit.setText(end_text)
        self.selected_gap = None
        self.container.track.selected_gap = None
        self.container.track.update()
        self._show_range_row()
        try:
            start_ms = parse_timecode_ms(self.container.start_range_edit.text())
            end_ms = parse_timecode_ms(self.container.end_range_edit.text())
        except ValueError:
            self.generation_range = None
            self.container.waveform.clear_selected_range()
            self._refresh_range_validation(GenerationRangeStatus.INVALID_FORMAT)
            return
        self._apply_generation_range(start_ms, end_ms, update_fields=False)

    def _refresh_range_validation(self, forced_status=None):
        if self.focused_segment is not None:
            self.refresh_segment_focus()
            self.container.generate_gap_button.setEnabled(False)
            return
        if forced_status is not None:
            result = GenerationRangeValidation(forced_status)
        elif self.generation_range is None:
            result = validate_generation_range(None, None, self.duration_ms)
        else:
            result = validate_generation_range(
                self.generation_range.start_ms,
                self.generation_range.end_ms,
                self.duration_ms,
                self.container.track.segments,
            )
        self.range_validation = result
        self.container.range_duration.setText(
            self._format_ms(self.generation_range.duration_ms)
            if self.generation_range and self.generation_range.end_ms > self.generation_range.start_ms
            else "--"
        )
        messages = {
            GenerationRangeStatus.VALID: "",
            GenerationRangeStatus.NO_MEDIA: "Chưa có media hợp lệ.",
            GenerationRangeStatus.INVALID_FORMAT: "Định dạng thời gian không hợp lệ.",
            GenerationRangeStatus.OUT_OF_BOUNDS: "Thời gian vượt quá độ dài media.",
            GenerationRangeStatus.EMPTY_OR_REVERSED: "Khoảng thời gian không hợp lệ.",
            GenerationRangeStatus.OVERLAPS_SUBTITLE: "Khoảng đã chọn đang chứa phụ đề.",
        }
        self.container.range_validation.setText(messages[result.status])
        self.container.generate_gap_button.setEnabled(
            result.status == GenerationRangeStatus.VALID and not self._generation_busy
        )

        self.container.create_manual_gap_button.setEnabled(
            result.status == GenerationRangeStatus.VALID
        )
        self._sync_gap_row_action_buttons()

    def _emit_manual_timing_creation(self):
        if self.focused_segment is not None or bool(self._selected_valid_segments()):
            self.begin_manual_timing_input()
            return
        if self.generation_range is None and (
            self.container.start_range_edit.text().strip()
            and self.container.end_range_edit.text().strip()
        ):
            self._on_manual_range_text_edited()
        if self.generation_range and self.range_validation and self.range_validation.status == GenerationRangeStatus.VALID:
            self.manual_timing_requested.emit(
                self.generation_range.start_ms, self.generation_range.end_ms
            )

    def _emit_range_generation(self):
        if self.generation_range and self.range_validation.status == GenerationRangeStatus.VALID:
            self.range_generation_requested.emit(
                self.generation_range.start_ms, self.generation_range.end_ms
            )

    def set_generation_busy(self, busy):
        self._generation_busy = bool(busy)
        self._refresh_range_validation()
        self._sync_snap_edge_button()

    def set_range_segments(self, segments):
        """Refresh overlap validity after editor subtitle state changes."""
        if self.generation_range is not None:
            self.container.track.segments = segments
            self._refresh_range_validation()

    def _on_user_scroll(self, value):
        """Tự động tắt Auto-scroll nếu người dùng chủ động kéo thanh cuộn"""
        if not self._internal_scroll:
            self.auto_scroll_enabled = False

    def reset_auto_scroll(self):
        """Gọi hàm này khi người dùng bấm nút Play video để bật lại cuộn tự động"""
        self.auto_scroll_enabled = True

    def load_project_data(self, duration_ms: int, segments: list, peaks_normalized=None, vad_data=None):
        self.duration_ms = duration_ms
        self.clear_gap_selection()
        self.container.track.set_selection(set())
        self.container.ruler.set_data(duration_ms)
        self.container.track.set_data(segments, duration_ms)
        self.container.track.set_gaps(find_timeline_gaps(duration_ms, segments))

        # Auto-derivation fallback nếu caller không truyền vad_data
        if vad_data is None and duration_ms > 0:
            import numpy as np
            from core.timeline.waveform_service import WaveformService
            if segments:
                vad_data = WaveformService.build_vad_density_from_intervals(duration_ms, segments)
            elif peaks_normalized is not None and len(peaks_normalized) > 0:
                amps = (peaks_normalized[:, 1] - peaks_normalized[:, 0]) / 2.0
                vad_data = np.where(amps >= 0.5, 0.85, np.where(amps >= 0.2, 0.50, 0.10)).astype(np.float32)
        if peaks_normalized is not None:
            self.container.waveform.set_data(peaks_normalized, duration_ms, vad_data=vad_data)
        elif vad_data is not None:
            self.container.waveform.set_vad_data(vad_data)
        if duration_ms > 0:
            self._show_range_row()
        else:
            self._hide_range_row()
            if self._minimum_height_before_gap is not None:
                self.setMinimumHeight(self._minimum_height_before_gap)
                self._minimum_height_before_gap = None
        self._sync_pin_buttons_enabled()

    def wheelEvent(self, event):
        if event.modifiers() == Qt.ControlModifier:
            delta = event.angleDelta().y()
            step = 20 if delta > 0 else -20
            new_zoom = max(10, min(1000, self.pixels_per_second + step))
            if new_zoom != self.pixels_per_second:
                self.set_zoom(new_zoom)
            event.accept()
            return
        super().wheelEvent(event)

    def set_vad_data(self, vad_data):
        self.container.waveform.set_vad_data(vad_data)

    def set_zoom(self, pixels_per_second: int):
        self.pixels_per_second = pixels_per_second
        self.container.ruler.set_zoom(pixels_per_second)
        self.container.waveform.set_zoom(pixels_per_second)
        self.container.track.set_zoom(pixels_per_second)
        self.container.adjustSize()

    def update_playhead(self, playhead_ms: int):
        """[S8-T33] Cập nhật vị trí kim và tự động cuộn màn hình kèm Edge-Guard"""
        self._current_playhead_ms = max(0, int(playhead_ms))
        x = int((playhead_ms / 1000.0) * self.pixels_per_second)
        self.container.playhead.set_position(x)
        self.container.track.update_playhead(playhead_ms)
        self._sync_snap_edge_button()

        if self.auto_scroll_enabled:
            self._center_on_x(x)
        else:
            # Cơ chế Edge-Guard: nếu kim đỏ tiến sát mép phải (> 75% viewport) hoặc ra khỏi mép trái (< 0), tự động bám lại
            sb = self.horizontalScrollBar().value()
            vw = self.viewport().width()
            if x > sb + int(vw * 0.75) or x < sb:
                self.auto_scroll_enabled = True
                self._center_on_x(x)

    def _center_on_x(self, x: int):
        """Tính toán khoảng cách để đưa Playhead ra giữa màn hình hiển thị"""
        self._internal_scroll = True
        viewport_width = self.viewport().width()
        target_scroll = x - (viewport_width // 2)
        
        # Đảm bảo không cuộn lố giới hạn
        max_scroll = self.horizontalScrollBar().maximum()
        target_scroll = max(0, min(target_scroll, max_scroll))
        
        self.horizontalScrollBar().setValue(target_scroll)
        self._internal_scroll = False

    def set_duration(self, duration_ms: int):
        self.duration_ms = max(0, int(duration_ms))
        if hasattr(self, "container"):
            if hasattr(self.container, "ruler"):
                self.container.ruler.set_data(self.duration_ms)
            if hasattr(self.container, "track"):
                self.container.track.duration_ms = self.duration_ms
                self.container.track.setMinimumWidth(int((self.duration_ms / 1000.0) * self.pixels_per_second))
        self._sync_pin_buttons_enabled()

    def center_on_time(self, time_ms: int):
        if self.duration_ms <= 0:
            return
        time_ms = max(0, min(int(time_ms), self.duration_ms))
        self._center_on_x(int((time_ms / 1000.0) * self.pixels_per_second))

    def mousePressEvent(self, event):
        """User click vào Timeline -> Chuyển tọa độ thành Time (ms) và phát tín hiệu Seek"""
        if getattr(self, "_input_locked", False):
            return
        self.setFocus()
        # Lấy tọa độ click tương đối với mặt cuộn bên trong
        click_x = event.pos().x() + self.horizontalScrollBar().value()
        target_ms = int((click_x / self.pixels_per_second) * 1000.0)
        target_ms = max(0, min(target_ms, self.duration_ms))
        self.seek_requested.emit(target_ms)
        super().mousePressEvent(event)
        

    def set_audio_pcm(self, pcm_data, sample_rate: int = 8000):
        if hasattr(self, "jog_engine") and self.jog_engine:
            self.jog_engine.load_pcm_data(pcm_data, sample_rate)

    def stop_jog_audio(self):
        """Dừng JogAudioEngine ngay lập tức khi chuyển mode/tab."""
        if hasattr(self, "jog_engine") and self.jog_engine:
            try:
                self.jog_engine.stop()
            except Exception:
                pass

    def set_input_locked(self, locked: bool):
        """Khóa input timeline & dừng Jog khi Shared Player không ở chế độ WORKSPACE."""
        self._input_locked = bool(locked)
        if self._input_locked:
            self.stop_jog_audio()

    def mouseReleaseEvent(self, event):
        if hasattr(self, "jog_engine") and self.jog_engine:
            self.jog_engine.stop()
        super().mouseReleaseEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Alt:
            if hasattr(self, "jog_engine") and self.jog_engine:
                self.jog_engine.stop()
        super().keyReleaseEvent(event)

    def clear(self):
        """Xóa trắng Timeline khi không có Video"""
        self._current_playhead_ms = 0
        if hasattr(self, "jog_engine") and self.jog_engine:
            self.jog_engine.stop()
            self.jog_engine.load_pcm_data(None)
        self.clear_gap_selection()
        self.container.track.set_selection(set())
        self.duration_ms = 0
        self.container.ruler.set_data(0)
        self.container.track.set_data([], 0)
        self.container.track.set_gaps([])
        self.container.waveform.set_data(None, 0)
        self.container.waveform.clear_selected_range()
        self.container.playhead.set_position(0)
        self._sync_snap_edge_button()
        self.container.adjustSize()
        self._sync_pin_buttons_enabled()
