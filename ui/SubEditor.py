import copy
import json
import os
import re
import uuid

from PySide6.QtCore import Qt, Signal, QTimer, QEvent, QSize, QMetaMethod, QSignalBlocker
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from ui.widgets.icons import get_icon
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QAbstractItemDelegate,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Nạp Design System
from ui.theme import Theme
from ui.toast import Toast
from core.subtitle.edit_text_command import EditTextCommand
from core.subtitle.edit_timing_command import EditTimingCommand
from core.subtitle.add_command import AddCommand
from core.subtitle.delete_command import DeleteCommand
from core.subtitle.merge_command import MergeCommand
from core.subtitle.split_command import SplitCommand
from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import Severity
from core.subtitle.selection_controller import SelectionSource
from core.subtitle.subtitle_time_range_filter import (
    TimeRangeValidationError,
    indices_for_time_range,
    parse_minute_range,
)
from core.subtitle.subtitle_parser import parse_srt_content


def ms_to_time_str(ms: int) -> str:
    """Format milliseconds as the canonical SRT timestamp."""
    s, ms = divmod(max(0, int(ms)), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def time_str_to_ms(time_str: str) -> int:
    """Parse SRT/VTT timestamp with optional hours and dot/comma decimal; return -1 when invalid."""
    if isinstance(time_str, (int, float)) and not isinstance(time_str, bool):
        return int(time_str)
    match = re.fullmatch(r"^(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})$", str(time_str).strip())
    if not match:
        return -1
    h_str, m_str, s_str, ms_str = match.groups()
    h = int(h_str) if h_str is not None else 0
    m, s, ms = int(m_str), int(s_str), int(ms_str.ljust(3, '0'))
    if m >= 60 or s >= 60:
        return -1
    return (h * 3600 + m * 60 + s) * 1000 + ms


class CurrentSubtitleEditor(QWidget):
    changed = Signal(dict)
    scan_requested = Signal()
    previous_requested = Signal()
    next_requested = Signal()
    smart_split_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 4, 6, 4)
        root_layout.setSpacing(5)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)

        self.lbl_title = QLabel("#--")
        self.lbl_title.setObjectName("lbl_current_sub_title")
        self.lbl_title.setFont(Theme.mono_font(9, bold=True))
        self.lbl_title.setStyleSheet(f"font-weight: 600; color: {Theme.CYAN}; min-width: 32px;")
        meta_row.addWidget(self.lbl_title)
        
        input_style = f"""
            QLineEdit {{
                background-color: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                font-family: {Theme.FONT_MONO};
                font-size: 11px;
                padding: 2px 4px;
            }}
            QLineEdit:focus {{
                border: 1.5px solid {Theme.CYAN};
                background-color: {Theme.SURFACE_ELEVATED};
            }}
        """

        self.start_edit = QLineEdit()
        self.start_edit.setObjectName("inp_current_sub_start")
        self.start_edit.setFixedWidth(98)
        self.start_edit.setAlignment(Qt.AlignCenter)
        self.start_edit.setPlaceholderText("00:00:00,000")
        self.start_edit.setStyleSheet(input_style)
        meta_row.addWidget(self.start_edit)

        arrow_lbl = QLabel("→")
        arrow_lbl.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-weight: bold;")
        meta_row.addWidget(arrow_lbl)

        self.end_edit = QLineEdit()
        self.end_edit.setObjectName("inp_current_sub_end")
        self.end_edit.setFixedWidth(98)
        self.end_edit.setAlignment(Qt.AlignCenter)
        self.end_edit.setPlaceholderText("00:00:00,000")
        self.end_edit.setStyleSheet(input_style)
        meta_row.addWidget(self.end_edit)

        self.lbl_duration = QLabel("0.000s")
        self.lbl_duration.setObjectName("lbl_current_sub_duration")
        self.lbl_duration.setFont(Theme.mono_font(9))
        self.lbl_duration.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-family: {Theme.FONT_MONO}; font-size: 11px; min-width: 46px;")
        meta_row.addWidget(self.lbl_duration)

        # FR-01: Live CPS Sentinel HUD & Smart Natural Split Button
        self.lbl_cps = QLabel("")
        self.lbl_cps.setObjectName("lbl_current_sub_cps")
        self.lbl_cps.setStyleSheet(
            f"color: {Theme.WARNING}; font-family: {Theme.FONT_MONO}; font-size: 11px; font-weight: 600; "
            f"border: 1px solid {Theme.WARNING}; border-radius: 4px; padding: 1px 6px; background: rgba(245, 158, 11, 0.14);"
        )
        self.lbl_cps.hide()
        meta_row.addWidget(self.lbl_cps)

        self.btn_smart_split = QPushButton("Tách câu")
        self.btn_smart_split.setObjectName("btn_smart_split")
        self.btn_smart_split.setIcon(get_icon("split", Theme.WARNING, 14))
        self.btn_smart_split.setIconSize(QSize(14, 14))
        self.btn_smart_split.setToolTip("Tách câu tự động theo điểm ngắt tự nhiên gần giữa câu nhất")
        self.btn_smart_split.setCursor(Qt.PointingHandCursor)
        self.btn_smart_split.setFixedHeight(26)
        self.btn_smart_split.setStyleSheet(
            f"QPushButton {{ background-color: rgba(245, 158, 11, 0.14); color: {Theme.WARNING}; "
            f"border: 1px solid rgba(245, 158, 11, 0.45); border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }} "
            f"QPushButton:hover {{ background-color: rgba(245, 158, 11, 0.28); color: {Theme.TEXT_PRIMARY}; border-color: {Theme.WARNING}; }}"
        )
        self.btn_smart_split.hide()
        self.btn_smart_split.clicked.connect(self._on_smart_split_clicked)
        meta_row.addWidget(self.btn_smart_split)

        meta_row.addStretch(1)

        # Hidden text_original for backward compatibility
        self.text_original = QTextEdit(self)
        self.text_original.hide()

        # Tùy chọn tăng âm lượng gốc khi quét lại
        self.chk_boost_audio = QCheckBox("Tăng âm")
        self.chk_boost_audio.setObjectName("chk_boost_audio")
        self.chk_boost_audio.setToolTip(
            "Tăng âm lượng gốc (+6dB / 2x) đoạn này khi quét lại, giúp nhận diện rõ hơn giọng nói nhỏ hoặc bị nhạc nền lấn át"
        )
        self.chk_boost_audio.setStyleSheet(f"""
            QCheckBox#chk_boost_audio {{
                color: {Theme.TEXT_SECONDARY};
                font-size: 11px;
                font-weight: 500;
                spacing: 4px;
            }}
            QCheckBox#chk_boost_audio:hover {{
                color: {Theme.TEXT_PRIMARY};
            }}
        """)
        meta_row.addWidget(self.chk_boost_audio, alignment=Qt.AlignVCenter)

        self.btn_scan = QPushButton("Quét lại")
        self.btn_scan.setObjectName("btn_current_sub_scan")
        self.btn_scan.setProperty("variant", "secondary")
        self.btn_scan.setToolTip("Nhận diện lại âm thanh đoạn này")
        self.btn_scan.setCursor(Qt.PointingHandCursor)
        self.btn_scan.setFixedHeight(26)
        self.btn_scan.setStyleSheet(
            f"QPushButton {{ background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_PRIMARY}; "
            f"border: 1px solid {Theme.BORDER_MUTED}; border-radius: 6px; padding: 0px 10px; "
            f"min-height: 24px; max-height: 26px; font-size: 11.5px; font-weight: 600; }} "
            f"QPushButton:hover {{ background-color: {Theme.SURFACE_SOFT}; border-color: {Theme.CYAN}; color: {Theme.TEXT_PRIMARY}; }} "
            f"QPushButton:disabled {{ color: {Theme.TEXT_DISABLED}; border-color: {Theme.BORDER}; background-color: {Theme.SURFACE_ELEVATED}; }}"
        )
        self.btn_scan.clicked.connect(self.scan_requested.emit)
        meta_row.addWidget(self.btn_scan, alignment=Qt.AlignVCenter)

        self.btn_prev = QPushButton("<")
        self.btn_prev.setFixedSize(26, 26)
        self.btn_prev.setObjectName("btn_prev_segment")
        self.btn_prev.setToolTip("Dòng trước (Alt+Left)")
        self.btn_prev.setCursor(Qt.PointingHandCursor)
        self.btn_prev.setStyleSheet(
            f"QPushButton {{ background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_PRIMARY}; "
            f"border: 1px solid {Theme.BORDER_MUTED}; border-radius: 6px; padding: 0px; "
            f"min-height: 24px; max-height: 26px; font-size: 13px; font-weight: bold; }} "
            f"QPushButton:hover {{ background-color: {Theme.SURFACE_SOFT}; border-color: {Theme.CYAN}; color: {Theme.CYAN}; }}"
        )
        self.btn_prev.clicked.connect(self._previous_requested)
        meta_row.addWidget(self.btn_prev, alignment=Qt.AlignVCenter)

        self.btn_next = QPushButton(">")
        self.btn_next.setFixedSize(26, 26)
        self.btn_next.setObjectName("btn_next_segment")
        self.btn_next.setToolTip("Dòng sau (Alt+Right)")
        self.btn_next.setCursor(Qt.PointingHandCursor)
        self.btn_next.setStyleSheet(
            f"QPushButton {{ background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_PRIMARY}; "
            f"border: 1px solid {Theme.BORDER_MUTED}; border-radius: 6px; padding: 0px; "
            f"min-height: 24px; max-height: 26px; font-size: 13px; font-weight: bold; }} "
            f"QPushButton:hover {{ background-color: {Theme.SURFACE_SOFT}; border-color: {Theme.CYAN}; color: {Theme.CYAN}; }}"
        )
        self.btn_next.clicked.connect(self._next_requested)
        meta_row.addWidget(self.btn_next, alignment=Qt.AlignVCenter)

        root_layout.addLayout(meta_row)

        self.text_edit = QTextEdit()
        self.text_edit.setObjectName("txt_current_sub_content")
        self.text_edit.setPlaceholderText("Nội dung phụ đề...")
        self.text_edit.document().setDocumentMargin(1)
        self.text_edit.viewport().setStyleSheet("background: transparent;")
        self.text_edit.setFixedHeight(36)
        self.text_edit.setStyleSheet(f"""
            QTextEdit#txt_current_sub_content {{
                background-color: {Theme.SURFACE_ELEVATED};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER_MUTED};
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 12.5px;
            }}
            QTextEdit#txt_current_sub_content:focus {{
                border: 1.5px solid {Theme.CYAN};
                background-color: {Theme.SURFACE_ELEVATED};
            }}
        """)
        root_layout.addWidget(self.text_edit)
        
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        for widget in (self.start_edit, self.end_edit):
            widget.editingFinished.connect(self._emit_changed)
            widget.textChanged.connect(self.update_cps_display)
        self.text_edit.textChanged.connect(self._schedule_emit)
        self.text_edit.textChanged.connect(self.update_cps_display)
        self._debounce.timeout.connect(self._emit_changed)

    def set_time(self, start_ms, end_ms):
        start = ms_to_time_str(start_ms)
        end = ms_to_time_str(end_ms)
        for widget, value in ((self.start_edit, start), (self.end_edit, end)):
            widget.blockSignals(True)
            widget.setText(value)
            widget.blockSignals(False)
        self.lbl_duration.setText(f"{max(0, end_ms - start_ms) / 1000:.3f} s")
        self.update_cps_display()

    def set_values(self, start, end, text, original_text="", *, preserve_cursor: bool = True):
        start = ms_to_time_str(start) if isinstance(start, (int, float)) else str(start)
        end = ms_to_time_str(end) if isinstance(end, (int, float)) else str(end)
        for widget, value in ((self.start_edit, start), (self.end_edit, end)):
            if widget.text() != value:
                widget.blockSignals(True)
                widget.setText(value)
                widget.blockSignals(False)
            
        orig_text = str(original_text or "").strip()
        if self.text_original.toPlainText() != orig_text:
            self.text_original.blockSignals(True)
            self.text_original.setPlainText(orig_text)
            self.text_original.blockSignals(False)
        
        target_text = str(text or "").strip()
        current_text = self.text_edit.toPlainText()
        if current_text != target_text:
            cursor = self.text_edit.textCursor()
            pos = cursor.position()
            has_focus = self.text_edit.hasFocus()

            self.text_edit.blockSignals(True)
            self.text_edit.setPlainText(target_text)
            self.text_edit.blockSignals(False)

            if preserve_cursor and has_focus:
                new_cursor = self.text_edit.textCursor()
                new_cursor.setPosition(min(pos, len(target_text)))
                self.text_edit.setTextCursor(new_cursor)
            else:
                new_cursor = self.text_edit.textCursor()
                new_cursor.setPosition(0)
                self.text_edit.setTextCursor(new_cursor)
                self.text_edit.verticalScrollBar().setValue(0)
                self.text_edit.horizontalScrollBar().setValue(0)
        elif not preserve_cursor:
            self.text_edit.verticalScrollBar().setValue(0)
            self.text_edit.horizontalScrollBar().setValue(0)
        
        start_ms = time_str_to_ms(start)
        end_ms = time_str_to_ms(end)
        self.lbl_duration.setText(f"{max(0, end_ms - start_ms) / 1000:.3f} s")
        
        txt = str(text or "").strip()
        has_sub = bool(txt and txt != "[ Chưa có nội dung ]")
        self.btn_scan.setToolTip(
            "Nhận diện lại chữ (ASR) đoạn này" if has_sub
            else "Quét lại mốc thời gian (Timing) đoạn này"
        )
        self.update_cps_display()


    @staticmethod
    def calculate_cps(text: str, start_ms: int, end_ms: int) -> float:
        cleaned = str(text or "").strip()
        if not cleaned or cleaned == "[ Chưa có nội dung ]":
            return 0.0
        duration_s = max(0.1, (int(end_ms) - int(start_ms)) / 1000.0)
        return round(len(cleaned) / duration_s, 1)

    @staticmethod
    def split_text_at_natural_boundary(text: str) -> tuple[int, str, str]:
        """Tìm vị trí ngắt câu tự nhiên theo 4 cấp ưu tiên (bán kính +-100 ký tự):
        1. Dấu câu chính: [. ! ? … 。 ！ ？ \n]
        2. Dấu câu phụ: [, ; : 、 ， ；]
        3. Khoảng trắng
        4. Fallback CJK / không dấu: Cắt tại Midpoint len(text) // 2
        Trả về (split_idx, part1, part2)
        """
        if not text:
            return 0, "", ""
        text = text.strip()
        n = len(text)
        if n <= 1:
            return n, text, ""
        midpoint = n // 2
        r_start = max(0, midpoint - 100)
        r_end = min(n, midpoint + 100)

        def _best_idx(candidates):
            if not candidates:
                return None
            return min(candidates, key=lambda idx: abs(idx - midpoint))

        # 1. Dấu câu chính
        primary_puncts = ".!?…\n。！？"
        primary_cands = [i + 1 for i in range(r_start, min(r_end, n - 1)) if text[i] in primary_puncts]
        best = _best_idx(primary_cands)
        if best is not None:
            return best, text[:best].strip(), text[best:].strip()

        # 2. Dấu câu phụ
        secondary_puncts = ",;:、，；"
        sec_cands = [i + 1 for i in range(r_start, min(r_end, n - 1)) if text[i] in secondary_puncts]
        best = _best_idx(sec_cands)
        if best is not None:
            return best, text[:best].strip(), text[best:].strip()

        # 3. Khoảng trắng
        space_cands = [i for i in range(r_start, r_end) if text[i].isspace()]
        best = _best_idx(space_cands)
        if best is not None:
            return best, text[:best].strip(), text[best:].strip()

        # 4. Fallback CJK / Chuỗi liền mạch
        return midpoint, text[:midpoint].strip(), text[midpoint:].strip()

    @classmethod
    def get_smart_split_point(cls, text: str, start_ms: int, end_ms: int) -> tuple[int, int]:
        split_idx, _, _ = cls.split_text_at_natural_boundary(text)
        total_len = len(text.strip())
        ratio = (split_idx / total_len) if total_len > 0 else 0.5
        duration = max(0, end_ms - start_ms)
        raw_split_ms = start_ms + int(ratio * duration)
        if duration >= 400:
            split_time_ms = max(start_ms + 200, min(end_ms - 200, raw_split_ms))
        else:
            split_time_ms = start_ms + duration // 2
        return split_idx, split_time_ms

    def update_cps_display(self):
        text = self.text_edit.toPlainText().strip()
        try:
            start_ms = time_str_to_ms(self.start_edit.text())
            end_ms = time_str_to_ms(self.end_edit.text())
        except Exception:
            start_ms = 0
            end_ms = 0
        cps = self.calculate_cps(text, start_ms, end_ms)
        if cps > 20.0:
            self.lbl_cps.setText(f"⚠️ {cps:.1f} CPS")
            self.lbl_cps.show()
            self.btn_smart_split.show()
        else:
            self.lbl_cps.hide()
            self.btn_smart_split.hide()

    def _on_smart_split_clicked(self):
        text = self.text_edit.toPlainText().strip()
        try:
            start_ms = time_str_to_ms(self.start_edit.text())
            end_ms = time_str_to_ms(self.end_edit.text())
        except Exception:
            start_ms = 0
            end_ms = 0
        split_idx, split_time_ms = self.get_smart_split_point(text, start_ms, end_ms)
        self.smart_split_requested.emit(split_time_ms)

    def setTitle(self, title: str):
        if ":" in title:
            val = title.split(":")[-1].strip()
            self.lbl_title.setText(val if val != "None" else "Current Subtitle: None")
        else:
            self.lbl_title.setText(title)

    def _previous_requested(self, *_args):
        self.previous_requested.emit()

    def _next_requested(self, *_args):
        self.next_requested.emit()

    def _schedule_emit(self):
        self._debounce.start()

    def commit_pending_edit(self):
        if self._debounce.isActive():
            self._debounce.stop()
            self._emit_changed()

    def _emit_changed(self):
        self.changed.emit({"start": self.start_edit.text(), "end": self.end_edit.text(), "text": self.text_edit.toPlainText()})


class _SubtitleTableWidget(QTableWidget):
    """QTableWidget preserving multi-row selection when right-clicking a selected row."""

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            idx = self.indexAt(pos)
            sel_model = self.selectionModel()
            if idx.isValid() and sel_model is not None and sel_model.isRowSelected(idx.row(), idx.parent()):
                event.accept()
                return
        super().mousePressEvent(event)


class SubtitleEditorWidget(QWidget):
    COL_STT = 0
    COL_START = 1
    COL_END = 2
    COL_DUR = 3
    COL_TEXT = 4
    COL_TRANSLATION = 4
    COL_ORIGINAL = None

    commit_segment = Signal(str, str, str, str, list)  # original, translated, prev, next, qc_flags
    segment_scan_requested = Signal(str, int, int) # selected indices
    force_asr_scan_requested = Signal(str, int, int)  # seg_id, start_ms, end_ms
    batch_scan_requested = Signal(list)  # list of source indices
    delete_requested = Signal(list)  # list of source indices

    seek_requested = Signal(int)
    segment_focused = Signal(int, int)
    srt_saved = Signal(str)
    live_edit_applied = Signal(list)
    save_requested = Signal(str)
    timing_committed = Signal()
    manual_add_requested = Signal(int)
    segment_split_applied = Signal(str, dict, dict)
    segment_split_undone = Signal(str, str, dict)
    segments_merge_applied = Signal(str, str, dict)
    segments_merge_undone = Signal(str, dict, dict)
    send_to_review_requested = Signal(list)  # snapshot of selected segment IDs
    mark_review_approved_requested = Signal(list)  # snapshot of selected segment IDs to mark APPROVED in Workspace

    def __init__(self, parent=None):
        super().__init__(parent)
        self.srt_path = None
        
        self.all_segments = []
        self.undo_manager = None
        self.selection_controller = None
        self.current_page = 0
        self.current_index = -1
        self.group_size = 0
        # Display-only time filter. all_segments remains the canonical full source.
        # The filter is expressed as a half-open millisecond interval [start, end).
        self._active_time_range_ms = None
        self._active_quality_filter = "all"
        self._review_approved_ids: set[str] = set()
        self._visible_source_indices = []
        self._current_page_source_indices = []
        self.ripple_shift_enabled = True
        self._is_updating_filter = False
        self.is_rendering = False
        self._is_syncing_ui = False
        self._is_applying_current_editor = False
        self._selection_anchor_index: int = -1

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(4)
        
        # ================= LỚP 1: LEFT PANEL (EDITOR) =================
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)
        
        # --- THANH ĐIỀU HƯỚNG PHÂN TRANG (PAGINATION BAR) ---
        page_layout = QHBoxLayout()
        page_layout.setContentsMargins(4, 2, 4, 2)
        page_layout.addWidget(QLabel("Hiển thị:", styleSheet=f"font-weight:bold; color:{Theme.TEXT_MUTED};"))
        
        self.group_combo = QComboBox()
        self.group_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.group_combo.setMinimumWidth(100)
        self.group_combo.addItems(["Tất cả", "1 dòng", "5 dòng", "10 dòng", "20 dòng", "50 dòng"])
        self.group_combo.currentIndexChanged.connect(self.change_group_size)
        page_layout.addWidget(self.group_combo)

        page_layout.addWidget(QLabel("Phút bắt đầu:"))
        self.range_start_input = QLineEdit()
        self.range_start_input.setObjectName("subtitleTimeRangeStart")
        self.range_start_input.setFocusPolicy(Qt.ClickFocus)
        self.range_start_input.setPlaceholderText("0")
        self.range_start_input.setToolTip("Thời điểm bắt đầu lọc, tính bằng phút. Có thể nhập số thập phân, ví dụ 1.5.")
        self.range_start_input.setAlignment(Qt.AlignCenter)
        self.range_start_input.setFixedWidth(72)
        self.range_start_input.textChanged.connect(self._on_time_range_input_changed)
        self.range_start_input.returnPressed.connect(self.apply_time_filter)
        page_layout.addWidget(self.range_start_input)

        page_layout.addWidget(QLabel("Phút kết thúc:"))
        self.range_end_input = QLineEdit()
        self.range_end_input.setObjectName("subtitleTimeRangeEnd")
        self.range_end_input.setFocusPolicy(Qt.ClickFocus)
        self.range_end_input.setPlaceholderText("5")
        self.range_end_input.setToolTip("Thời điểm kết thúc lọc, tính bằng phút; phải lớn hơn phút bắt đầu.")
        self.range_end_input.setAlignment(Qt.AlignCenter)
        self.range_end_input.setFixedWidth(72)
        self.range_end_input.textChanged.connect(self._on_time_range_input_changed)
        self.range_end_input.returnPressed.connect(self.apply_time_filter)
        page_layout.addWidget(self.range_end_input)

        self.btn_apply_range = QPushButton("Áp dụng")
        self.btn_apply_range.setObjectName("btn_secondary")
        self.btn_apply_range.setToolTip("Chỉ hiển thị phụ đề giao với khoảng thời gian đã nhập.")
        self.btn_apply_range.clicked.connect(self.apply_time_filter)
        self.btn_apply_range.hide()

        self.btn_clear_range = QPushButton("Xóa lọc")
        self.btn_clear_range.setObjectName("btn_secondary")
        self.btn_clear_range.clicked.connect(self.clear_time_filter)
        self.btn_clear_range.hide()

        self.lbl_range_count = QLabel("0 / 0 phụ đề")
        self.lbl_range_count.setStyleSheet(f"color:{Theme.TEXT_MUTED}; font-size:11px;")
        self.lbl_range_count.setToolTip("Số phụ đề đang hiển thị / tổng số phụ đề trong dữ liệu chuẩn.")
        page_layout.addWidget(self.lbl_range_count)
        page_layout.addStretch()
        
        self.btn_send_to_review = QPushButton("Rà soát")
        self.btn_send_to_review.setObjectName("btn_send_to_review")
        self.btn_send_to_review.setIcon(get_icon("check-circle", Theme.CYAN, 13))
        self.btn_send_to_review.setToolTip("Gửi các câu đang chọn sang tab Rà soát phụ đề (giữ nguyên vùng chọn ở Studio)")
        self.btn_send_to_review.clicked.connect(self._on_send_to_review_clicked)
        page_layout.addWidget(self.btn_send_to_review)

        self.btn_prev = QPushButton("◀ Trước")
        self.btn_prev.setObjectName("btn_secondary")
        self.btn_prev.clicked.connect(self.prev_page)
        page_layout.addWidget(self.btn_prev)
        
        self.lbl_page = QLabel("1 / 1")
        self.lbl_page.setFont(Theme.mono_font(9, bold=True))
        self.lbl_page.setStyleSheet(f"font-family: {Theme.FONT_MONO}; font-weight: bold; color: {Theme.CYAN}; padding: 0 10px;")
        page_layout.addWidget(self.lbl_page)
        
        self.btn_next = QPushButton("Sau ▶")
        self.btn_next.setObjectName("btn_secondary")
        self.btn_next.clicked.connect(self.next_page)
        page_layout.addWidget(self.btn_next)
        
        left_layout.addLayout(page_layout)

        # --- THANH LỌC NHANH (QUICK FILTER CHIPS) ---
        filter_chips_layout = QHBoxLayout()
        filter_chips_layout.setContentsMargins(4, 0, 4, 2)
        filter_chips_layout.setSpacing(6)
        self._quality_filter_group = QButtonGroup(self)
        self._quality_filter_group.setExclusive(True)
        chip_style = (
            f"QPushButton {{"
            f"  background-color: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_SECONDARY}; border: 1px solid {Theme.BORDER_MUTED};"
            f"  border-radius: 10px; padding: 2px 10px; font-size: 11px; font-weight: 600;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: {Theme.SURFACE_SOFT}; border-color: {Theme.TEXT_MUTED}; color: {Theme.TEXT_PRIMARY};"
            f"}}"
            f"QPushButton:checked {{"
            f"  background-color: rgba(56, 189, 248, 0.16); color: {Theme.CYAN}; border: 1px solid {Theme.CYAN};"
            f"}}"
            f"QPushButton:checked:hover {{"
            f"  background-color: rgba(56, 189, 248, 0.24); border-color: {Theme.ACCENT_HOVER}; color: {Theme.TEXT_PRIMARY};"
            f"}}"
        )
        self.chip_filter_all = QPushButton("Tất cả (0)")
        self.chip_filter_all.setObjectName("chip_filter_all")
        self.chip_filter_all.setToolTip("Hiển thị toàn bộ phụ đề")
        self.chip_filter_empty = QPushButton("Câu trống (0)")
        self.chip_filter_empty.setObjectName("chip_filter_empty")
        self.chip_filter_empty.setToolTip("Lọc các câu chưa có nội dung hoặc [ Chưa có nội dung ]")
        self.chip_filter_overlap = QPushButton("Chồng lấn (0)")
        self.chip_filter_overlap.setObjectName("chip_filter_overlap")
        self.chip_filter_overlap.setToolTip("Lọc mọi câu tham gia cặp thời gian bị chồng lấn")
        self.chip_filter_duration = QPushButton("Ngắn / Dài (0)")
        self.chip_filter_duration.setObjectName("chip_filter_duration")
        self.chip_filter_duration.setToolTip("Lọc các câu quá ngắn (< 0.5s) hoặc quá dài (> 6.0s)")
        self.chip_filter_untranslated = QPushButton("Chưa dịch (0)")
        self.chip_filter_untranslated.setObjectName("chip_filter_untranslated")
        self.chip_filter_untranslated.setToolTip(
            "Lọc các câu đã có nội dung nhưng chưa dịch sang Tiếng Việt (còn chữ gốc / sau Full Subtitle)"
        )

        for mode_key, chip_btn in (
            ("all", self.chip_filter_all),
            ("empty", self.chip_filter_empty),
            ("overlap", self.chip_filter_overlap),
            ("duration", self.chip_filter_duration),
            ("untranslated", self.chip_filter_untranslated),
        ):
            chip_btn.setCheckable(True)
            chip_btn.setCursor(Qt.PointingHandCursor)
            chip_btn.setStyleSheet(chip_style)
            chip_btn.setProperty("filter_mode", mode_key)
            self._quality_filter_group.addButton(chip_btn)
            filter_chips_layout.addWidget(chip_btn)
            chip_btn.clicked.connect(lambda _checked=False, m=mode_key: self.set_quality_filter(m))
        self.chip_filter_all.setChecked(True)
        filter_chips_layout.addStretch()
        left_layout.addLayout(filter_chips_layout)

        self.lbl_range_validation = QLabel("")
        self.lbl_range_validation.setObjectName("subtitleTimeRangeValidation")
        self.lbl_range_validation.setStyleSheet(
            f"color: {Theme.DANGER}; font-size: 11px; padding-left: 8px;"
        )
        self.lbl_range_validation.setWordWrap(True)
        self.lbl_range_validation.hide()
        left_layout.addWidget(self.lbl_range_validation)
        
        # --- BẢNG DỮ LIỆU (MODERN CARD-ROW DESIGN, EDGE-TO-EDGE) ---
        self.table = _SubtitleTableWidget()
        self.table.setObjectName("table_subtitles")
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["STT", "Bắt đầu", "Kết thúc", "Duration", "Nội dung phụ đề"])
        from PySide6.QtWidgets import QHeaderView
        self.table.horizontalHeader().setSectionResizeMode(self.COL_STT, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.COL_START, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.COL_END, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.COL_DUR, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.COL_TEXT, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        
        self.table.setShowGrid(False)  # Tắt lưới Excel
        self.table.verticalHeader().hide() # Ẩn cột số thứ tự mặc định
        self.table.verticalHeader().setDefaultSectionSize(36) # Chiều cao hàng vừa vặn
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding) # Bắt buộc giãn tối đa
        

        self.table.cellDoubleClicked.connect(self.on_row_double_clicked)
        self.table.cellChanged.connect(self.on_table_edit)
        self.table.cellClicked.connect(self._on_row_selected)
        self.table.currentCellChanged.connect(self._on_table_current_cell_changed)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        left_layout.addWidget(self.table, stretch=1)

        self.current_editor = CurrentSubtitleEditor(self)
        self.editor_group = self.current_editor
        self.inp_start = self.current_editor.start_edit
        self.inp_end = self.current_editor.end_edit
        self.lbl_duration = self.current_editor.lbl_duration
        self.txt_content = self.current_editor.text_edit
        self.current_editor.setEnabled(False)
        self.current_editor.changed.connect(self._apply_current_editor)
        self.current_editor.scan_requested.connect(self._on_current_editor_scan_requested)
        self.current_editor.previous_requested.connect(self.select_previous)
        self.current_editor.next_requested.connect(self.select_next)
        self.current_editor.smart_split_requested.connect(self._on_smart_split_requested)
        left_layout.addWidget(self.current_editor)

        # Inline quick-recovery banner when per-segment scan produces no subtitle/speech
        self._recovery_segment_id = None
        self.scan_recovery_banner = QFrame(self)
        self.scan_recovery_banner.setObjectName("scan_recovery_banner")
        self.scan_recovery_banner.setStyleSheet(
            "QFrame#scan_recovery_banner { "
            "background-color: rgba(120, 53, 15, 0.35); "
            "border: 1px solid #F59E0B; "
            "border-radius: 6px; "
            "}"
        )
        rec_layout = QHBoxLayout(self.scan_recovery_banner)
        rec_layout.setContentsMargins(8, 4, 8, 4)
        rec_layout.setSpacing(6)
        self.lbl_scan_recovery_msg = QLabel("")
        self.lbl_scan_recovery_msg.setObjectName("lbl_scan_recovery_msg")
        self.lbl_scan_recovery_msg.setWordWrap(True)
        self.lbl_scan_recovery_msg.setStyleSheet(
            "color: #FDE68A; font-size: 11px; background: transparent; border: none;"
        )
        rec_layout.addWidget(self.lbl_scan_recovery_msg, stretch=1)

        btn_style = (
            f"QPushButton {{ background: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_PRIMARY}; border: 1px solid {Theme.BORDER_MUTED}; "
            f"border-radius: 6px; padding: 3px 8px; font-size: 11px; }}"
            f"QPushButton:hover {{ border-color: {Theme.CYAN}; color: #FFFFFF; background: {Theme.SURFACE_SOFT}; }}"
        )
        self.btn_force_asr_retry = QPushButton("Tăng âm + Tắt VAD")
        self.btn_force_asr_retry.setObjectName("btn_force_asr_retry")
        self.btn_force_asr_retry.setIcon(get_icon("volume", Theme.TEXT_SECONDARY, 14))
        self.btn_force_asr_retry.setCursor(Qt.PointingHandCursor)
        self.btn_force_asr_retry.setToolTip("Ép nhận diện lại phụ đề đoạn này với tăng âm (+6dB) và tắt bộ lọc VAD")
        self.btn_force_asr_retry.setStyleSheet(btn_style)
        self.btn_force_asr_retry.clicked.connect(self._on_force_asr_retry_clicked)
        rec_layout.addWidget(self.btn_force_asr_retry)

        self.btn_manual_type_sub = QPushButton("Nhập tay")
        self.btn_manual_type_sub.setObjectName("btn_manual_type_sub")
        self.btn_manual_type_sub.setIcon(get_icon("keyboard", Theme.TEXT_SECONDARY, 14))
        self.btn_manual_type_sub.setCursor(Qt.PointingHandCursor)
        self.btn_manual_type_sub.setStyleSheet(btn_style)
        self.btn_manual_type_sub.clicked.connect(self._on_manual_type_recovery_clicked)
        rec_layout.addWidget(self.btn_manual_type_sub)

        self.btn_delete_empty_timing = QPushButton("Xóa đoạn này")
        self.btn_delete_empty_timing.setObjectName("btn_delete_empty_timing")
        self.btn_delete_empty_timing.setIcon(get_icon("trash", Theme.TEXT_SECONDARY, 14))
        self.btn_delete_empty_timing.setCursor(Qt.PointingHandCursor)
        self.btn_delete_empty_timing.setStyleSheet(btn_style)
        self.btn_delete_empty_timing.clicked.connect(self._on_delete_recovery_clicked)
        rec_layout.addWidget(self.btn_delete_empty_timing)

        self.btn_dismiss_scan_banner = QPushButton("✕")
        self.btn_dismiss_scan_banner.setObjectName("btn_dismiss_scan_banner")
        self.btn_dismiss_scan_banner.setFixedSize(22, 22)
        self.btn_dismiss_scan_banner.setCursor(Qt.PointingHandCursor)
        self.btn_dismiss_scan_banner.setStyleSheet(btn_style)
        self.btn_dismiss_scan_banner.clicked.connect(self.hide_scan_recovery_banner)
        rec_layout.addWidget(self.btn_dismiss_scan_banner)

        self.scan_recovery_banner.hide()
        left_layout.addWidget(self.scan_recovery_banner)
        for widget in (
            self.current_editor.text_edit,
            self.current_editor.start_edit,
            self.current_editor.end_edit,
        ):
            if hasattr(widget, "setUndoRedoEnabled"):
                widget.setUndoRedoEnabled(False)
            elif hasattr(widget, "setUndoEnabled"):
                widget.setUndoEnabled(False)
            widget.installEventFilter(self)
        self.shortcut_prev = QShortcut(QKeySequence("Alt+Left"), self)
        self.shortcut_prev.setObjectName("previous_subtitle")
        self.shortcut_prev.setProperty("help_label", "Previous Subtitle")
        self.shortcut_prev.setProperty("help_context", "Timeline")
        self.shortcut_prev.activated.connect(self.select_previous)

        self.shortcut_next = QShortcut(QKeySequence("Alt+Right"), self)
        self.shortcut_next.setObjectName("next_subtitle")
        self.shortcut_next.setProperty("help_label", "Next Subtitle")
        self.shortcut_next.setProperty("help_context", "Timeline")
        self.shortcut_next.activated.connect(self.select_next)

        self.shortcut_prev_alt_up = QShortcut(QKeySequence("Alt+Up"), self)
        self.shortcut_prev_alt_up.setObjectName("previous_subtitle_alt_up")
        self.shortcut_prev_alt_up.setProperty("help_label", "Previous Subtitle")
        self.shortcut_prev_alt_up.setProperty("help_context", "Timeline")
        self.shortcut_prev_alt_up.activated.connect(self.select_previous)

        self.shortcut_next_alt_down = QShortcut(QKeySequence("Alt+Down"), self)
        self.shortcut_next_alt_down.setObjectName("next_subtitle_alt_down")
        self.shortcut_next_alt_down.setProperty("help_label", "Next Subtitle")
        self.shortcut_next_alt_down.setProperty("help_context", "Timeline")
        self.shortcut_next_alt_down.activated.connect(self.select_next)

        # --- CÁC NÚT HÀNH ĐỘNG (Sẽ được Gui.py gắn vào Timeline Toolbar) ---
        from PySide6.QtWidgets import QMenu
        self.fix_overlap_btn = QPushButton("Chồng lấn ▾")
        self.fix_overlap_btn.setObjectName("btn_secondary")
        self.fix_overlap_btn.setProperty("variant", "secondary")
        self.fix_overlap_btn.setIcon(get_icon("zap", Theme.TEXT_SECONDARY, 14))
        self.fix_overlap_btn.setIconSize(QSize(14, 14))
        self.fix_overlap_btn.setEnabled(False)
        self.fix_overlap_btn.setVisible(False)
        self.fix_overlap_menu = QMenu(self)
        self.action_fix_keep_prev = self.fix_overlap_menu.addAction("Giữ Sub trước, rút Sub sau")
        self.action_fix_keep_next = self.fix_overlap_menu.addAction("Giữ Sub sau, rút Sub trước")
        self.fix_overlap_menu.addSeparator()
        self.action_fix_all = self.fix_overlap_menu.addAction("Sửa tất cả chồng lấn")
        self.fix_overlap_btn.setMenu(self.fix_overlap_menu)
        
        self.action_fix_keep_prev.triggered.connect(lambda: self.fix_overlaps(mode="keep_prev", all_overlaps=False))
        self.action_fix_keep_next.triggered.connect(lambda: self.fix_overlaps(mode="keep_next", all_overlaps=False))
        self.action_fix_all.triggered.connect(lambda: self.fix_overlaps(mode="keep_prev", all_overlaps=True))

        self.approve_btn = QPushButton("Chốt Timing")
        self.approve_btn.setProperty("variant", "success")
        self.approve_btn.setIcon(get_icon("check", Theme.BG_APP, 14))
        self.approve_btn.setIconSize(QSize(14, 14))
        self.approve_btn.clicked.connect(self.approve_timing)
        
        self.save_draft_btn = QPushButton("Lưu Draft")
        self.save_draft_btn.setObjectName("btn_secondary")
        self.save_draft_btn.setProperty("variant", "secondary")
        self.save_draft_btn.setIcon(get_icon("archive", Theme.TEXT_SECONDARY, 14))
        self.save_draft_btn.setIconSize(QSize(14, 14))
        self.save_draft_btn.clicked.connect(lambda: self.save_draft(silent=False))
        
        self.save_btn = QPushButton("Lưu SRT")
        self.save_btn.setObjectName("btn_secondary")
        self.save_btn.setProperty("variant", "secondary")
        self.save_btn.setIcon(get_icon("save", Theme.TEXT_SECONDARY, 14))
        self.save_btn.setIconSize(QSize(14, 14))
        self.save_btn.clicked.connect(self.save_srt)
        self.save_draft_btn.clicked.connect(lambda: self.save_requested.emit("draft"))
        self.save_btn.clicked.connect(lambda: self.save_requested.emit("srt"))
        self.approve_btn.clicked.connect(self.timing_committed.emit)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        main_layout.addWidget(left_panel, stretch=1)

    # ================= LOGIC ĐIỀU HƯỚNG PHÂN TRANG =================
    def update_empty_state(self):
        has_selection = 0 <= self.current_index < len(self.all_segments)
        self.editor_group.setEnabled(has_selection)
        if not has_selection:
            self.editor_group.setTitle("Current Subtitle: None")
            self._is_syncing_ui = True
            if hasattr(self, "current_editor") and hasattr(self.current_editor, "_debounce"):
                if self.current_editor._debounce.isActive():
                    self.current_editor._debounce.stop()
            for widget in (self.inp_start, self.inp_end, self.txt_content):
                widget.blockSignals(True)
                widget.clear()
                widget.blockSignals(False)
            self.lbl_duration.setText("0.000 s")
            self._is_syncing_ui = False
        self.current_editor.btn_prev.setEnabled(self.current_index > 0)
        self.current_editor.btn_next.setEnabled(
            self.current_index < len(self.all_segments) - 1 and has_selection
        )

    @staticmethod
    def _parse_bound_ms(raw_val, fallback_ms=None) -> int:
        if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
            return max(0, int(raw_val))
        if isinstance(raw_val, str):
            txt = raw_val.strip()
            if txt:
                if txt.isdigit():
                    return max(0, int(txt))
                parsed = time_str_to_ms(txt)
                if parsed >= 0:
                    return parsed
        if isinstance(fallback_ms, (int, float)) and not isinstance(fallback_ms, bool):
            return max(0, int(fallback_ms))
        return 0

    def _segment_start_end_ms(self, seg: dict) -> tuple[int, int]:
        """Ưu tiên đọc start/end (luôn được Editor & Timeline cập nhật), fallback sang start_ms/end_ms."""
        start_ms = self._parse_bound_ms(seg.get("start"), seg.get("start_ms"))
        end_ms = self._parse_bound_ms(seg.get("end"), seg.get("end_ms"))
        return start_ms, end_ms

    def _normalize_segments(self, segments: list[dict]) -> list[dict]:
        normalized = []
        for idx, raw in enumerate(segments or [], start=1):
            seg = copy.deepcopy(raw) if isinstance(raw, dict) else {}
            start_ms, end_ms = self._segment_start_end_ms(seg)
            if not seg.get("id"):
                seg["id"] = str(uuid.uuid4())
            else:
                seg["id"] = str(seg["id"])
            seg["stt"] = str(idx)
            seg["start_ms"] = start_ms
            seg["end_ms"] = end_ms
            seg["start"] = ms_to_time_str(start_ms)
            seg["end"] = ms_to_time_str(end_ms)
            if "text" not in seg or seg["text"] is None:
                seg["text"] = ""
            normalized.append(seg)
        return normalized

    def _compute_quality_filter_sets(self, base_indices: list[int]) -> dict[str, set[int]]:
        """Phân loại 1 vòng O(N) cho 3 chip lọc nhanh mà không chạm vào all_segments."""
        n = len(self.all_segments)
        times = [self._segment_start_end_ms(seg) for seg in self.all_segments]
        all_overlap_set: set[int] = set()
        for i in range(n - 1):
            if times[i][1] > times[i + 1][0]:
                all_overlap_set.add(i)
                all_overlap_set.add(i + 1)

        from core.runtime.translation_detector import is_vietnamese_translated

        empty_set: set[int] = set()
        overlap_set: set[int] = set()
        duration_set: set[int] = set()
        untranslated_set: set[int] = set()
        for idx in base_indices:
            if not (0 <= idx < n):
                continue
            seg = self.all_segments[idx]
            text = str(seg.get("text", "") or "").strip()
            is_empty = (not text) or (text == "[ Chưa có nội dung ]")
            if is_empty:
                empty_set.add(idx)
            elif not is_vietnamese_translated(seg):
                untranslated_set.add(idx)
            if idx in all_overlap_set:
                overlap_set.add(idx)
            s_ms, e_ms = times[idx]
            dur_ms = e_ms - s_ms
            if dur_ms < 500 or dur_ms > 6000:
                duration_set.add(idx)
        return {
            "empty": empty_set,
            "overlap": overlap_set,
            "duration": duration_set,
            "untranslated": untranslated_set,
        }

    def _update_quality_filter_badges(
        self,
        base_indices: list[int] | None = None,
        quality_sets: dict[str, set[int]] | None = None,
    ):
        if not hasattr(self, "chip_filter_all"):
            return
        if base_indices is None:
            base_indices = (
                indices_for_time_range(self.all_segments, self._active_time_range_ms)
                if self.all_segments
                else []
            )
        if quality_sets is None:
            quality_sets = (
                self._compute_quality_filter_sets(base_indices)
                if base_indices
                else {"empty": set(), "overlap": set(), "duration": set(), "untranslated": set()}
            )
        self.chip_filter_all.setText(f"Tất cả ({len(base_indices)})")
        self.chip_filter_empty.setText(f"Câu trống ({len(quality_sets['empty'])})")
        self.chip_filter_overlap.setText(f"Chồng lấn ({len(quality_sets['overlap'])})")
        self.chip_filter_duration.setText(f"Ngắn / Dài ({len(quality_sets['duration'])})")
        if hasattr(self, "chip_filter_untranslated"):
            self.chip_filter_untranslated.setText(
                f"Chưa dịch ({len(quality_sets.get('untranslated', ()))})"
            )

    def set_quality_filter(self, mode: str):
        normalized = mode if mode in ("all", "empty", "overlap", "duration", "untranslated") else "all"
        btn_map = {
            "all": getattr(self, "chip_filter_all", None),
            "empty": getattr(self, "chip_filter_empty", None),
            "overlap": getattr(self, "chip_filter_overlap", None),
            "duration": getattr(self, "chip_filter_duration", None),
            "untranslated": getattr(self, "chip_filter_untranslated", None),
        }
        target_btn = btn_map.get(normalized)
        if target_btn is not None:
            with QSignalBlocker(target_btn):
                target_btn.setChecked(True)
        if self._active_quality_filter != normalized:
            self._active_quality_filter = normalized
            self.current_page = 0
            self.render_page()

    def reset_quality_filter(self):
        self._active_quality_filter = "all"
        btn_all = getattr(self, "chip_filter_all", None)
        if btn_all is not None:
            with QSignalBlocker(btn_all):
                btn_all.setChecked(True)

    def _get_visible_source_indices(self):
        """Return source indices matching active time interval + quality filter chip without slicing data."""
        base_indices = indices_for_time_range(self.all_segments, self._active_time_range_ms)
        active_filter = getattr(self, "_active_quality_filter", "all")
        if active_filter == "all":
            return base_indices
        quality_sets = self._compute_quality_filter_sets(base_indices)
        target_set = quality_sets.get(active_filter)
        if target_set is None:
            return base_indices
        return [idx for idx in base_indices if idx in target_set]

    def _time_range_duration_limit_ms(self):
        duration_ms = self._video_duration_ms()
        return duration_ms if duration_ms > 0 else None

    def _on_time_range_input_changed(self, *_):
        """Auto-apply valid end minute filter, auto-clear when both are blank."""
        if getattr(self, "_is_updating_filter", False):
            return

        start_text = self.range_start_input.text().strip()
        end_text = self.range_end_input.text().strip()

        # Both inputs blank: auto-clear filter
        if not start_text and not end_text:
            self.lbl_range_validation.clear()
            self.lbl_range_validation.hide()
            if self._active_time_range_ms is not None:
                self._is_updating_filter = True
                try:
                    self._active_time_range_ms = None
                    self.current_page = 0
                    self.render_page()
                finally:
                    self._is_updating_filter = False
            return

        # If end_text is blank, user is still typing start
        if not end_text:
            self.lbl_range_validation.clear()
            self.lbl_range_validation.hide()
            return

        # If start input changed while no filter is active, wait for end input
        if self.sender() is self.range_start_input and self._active_time_range_ms is None:
            return

        effective_start = start_text if start_text else "0"
        try:
            time_range = parse_minute_range(
                effective_start,
                end_text,
                max_duration_ms=self._time_range_duration_limit_ms(),
            )
        except TimeRangeValidationError as exc:
            self.lbl_range_validation.setStyleSheet(
                f"color: {Theme.DANGER}; font-size: 11px; padding-left: 8px;"
            )
            self.lbl_range_validation.setText(str(exc))
            self.lbl_range_validation.show()
        else:
            self.lbl_range_validation.clear()
            self.lbl_range_validation.hide()
            new_range = (time_range.start_ms, time_range.end_ms) if time_range is not None else None
            if self._active_time_range_ms != new_range:
                self._is_updating_filter = True
                try:
                    self._active_time_range_ms = new_range
                    self.current_page = 0
                    self.render_page()
                finally:
                    self._is_updating_filter = False

    def apply_time_filter(self):
        """Validate both minute fields before committing a display-only time filter."""
        start_text = self.range_start_input.text().strip()
        end_text = self.range_end_input.text().strip()
        if not start_text and not end_text:
            self.clear_time_filter()
            return

        try:
            time_range = parse_minute_range(
                start_text,
                end_text,
                max_duration_ms=self._time_range_duration_limit_ms(),
            )
        except TimeRangeValidationError as exc:
            self.lbl_range_validation.setStyleSheet(
                f"color: {Theme.DANGER}; font-size: 11px; padding-left: 8px;"
            )
            self.lbl_range_validation.setText(str(exc))
            self.lbl_range_validation.show()
            Toast.show_error(self.window(), str(exc))
            return

        self._active_time_range_ms = (
            (time_range.start_ms, time_range.end_ms) if time_range is not None else None
        )
        self.lbl_range_validation.clear()
        self.lbl_range_validation.hide()
        self.current_page = 0
        self.render_page()

    def clear_time_filter(self):
        self.range_start_input.clear()
        self.range_end_input.clear()
        self._active_time_range_ms = None
        self.lbl_range_validation.clear()
        self.lbl_range_validation.hide()
        self.current_page = 0
        self.render_page()

    def change_group_size(self):
        txt = self.group_combo.currentText()
        if "Tất cả" in txt:
            self.group_size = 0
        else:
            self.group_size = int(txt.split()[0])
        self.current_page = 0
        self.render_page()

    def prev_page(self):
        if self.current_page > 0:
            self.current_page -= 1
            self.render_page()

    def next_page(self):
        visible_count = len(self._get_visible_source_indices())
        max_page = max(0, (visible_count - 1) // self.group_size) if self.group_size > 0 else 0
        if self.current_page < max_page:
            self.current_page += 1
            self.render_page()

    def _source_index_for_row(self, row: int) -> int:
        """Map a visible table row to the canonical source index, preferring stable ID."""
        if not (0 <= row < len(self._current_page_source_indices)):
            return -1
        item = self.table.item(row, self.COL_STT)
        source_index = self._current_page_source_indices[row]
        if item is None:
            return source_index if 0 <= source_index < len(self.all_segments) else -1

        segment_id = item.data(Qt.UserRole)
        stored_index = item.data(Qt.UserRole + 1)
        if segment_id is not None:
            if (isinstance(stored_index, int) and 0 <= stored_index < len(self.all_segments)
                    and self.all_segments[stored_index].get("id") == segment_id):
                return stored_index
            for idx, seg in enumerate(self.all_segments):
                if seg.get("id") == segment_id:
                    return idx
            return -1
        if isinstance(stored_index, int) and 0 <= stored_index < len(self.all_segments):
            return stored_index
        return source_index if 0 <= source_index < len(self.all_segments) else -1

    def _get_row_by_source_index(self, source_index: int) -> int:
        try:
            visible_position = self._visible_source_indices.index(source_index)
        except ValueError:
            return -1
        page = visible_position // self.group_size if self.group_size > 0 else 0
        if page != self.current_page:
            return -1
        return visible_position % self.group_size if self.group_size > 0 else visible_position

    def _get_row_by_id(self, segment_id: str) -> int:
        if segment_id is None:
            return -1
        for source_index, seg in enumerate(self.all_segments):
            if seg.get("id") == segment_id:
                return self._get_row_by_source_index(source_index)
        return -1

    def on_timeline_live_edit(self, changes: list, edit_mode: object, *args):
        """Cập nhật UI thời gian thực khi người dùng đang kéo thả trên Timeline, cập nhật all_segments nhưng KHÔNG tạo Undo."""
        if not self.all_segments:
            return
            
        current_seg_id = None
        if 0 <= self.current_index < len(self.all_segments):
            current_seg_id = self.all_segments[self.current_index].get("id")
            
        
        for seg_id, new_start_ms, new_end_ms in changes:
            # 1. Cập nhật bảng CurrentSubtitleEditor
            if current_seg_id == seg_id:
                blocker = self.current_editor.blockSignals(True)
                self.current_editor.set_time(new_start_ms, new_end_ms)
                self.current_editor.blockSignals(False)

            # 2. Cập nhật all_segments và QTableWidget
            abs_idx = -1
            for i, seg in enumerate(self.all_segments):
                if seg.get("id") == seg_id:
                    abs_idx = i
                    break
            
            if abs_idx >= 0:
                self.all_segments[abs_idx]["start"] = ms_to_time_str(new_start_ms)
                self.all_segments[abs_idx]["end"] = ms_to_time_str(new_end_ms)
                self.all_segments[abs_idx]["start_ms"] = int(new_start_ms)
                self.all_segments[abs_idx]["end_ms"] = int(new_end_ms)

                row = self._get_row_by_source_index(abs_idx)
                if row >= 0:
                    self.table.blockSignals(True)
                    try:
                        self._set_table_item(row, self.COL_START, ms_to_time_str(new_start_ms))
                        self._set_table_item(row, self.COL_END, ms_to_time_str(new_end_ms))
                        dur_ms = max(0, new_end_ms - new_start_ms)
                        self._set_table_item(row, self.COL_DUR, f"{dur_ms / 1000:.3f} s")
                    finally:
                        self.table.blockSignals(False)

    def _apply_stt_cell_visuals(self, item_id: QTableWidgetItem, seg: dict, issues=()) -> None:
        """Format STT cell with review-approved check, validation issues, and style preset cues."""
        base_stt = str(seg.get("stt", "") or "").strip()
        if not base_stt:
            g_idx = item_id.data(Qt.UserRole + 1)
            base_stt = str(int(g_idx) + 1) if isinstance(g_idx, int) else ""
        text = base_stt
        tips: list[str] = []
        fg = QColor(Theme.TEXT_SECONDARY)
        bg = QColor(0, 0, 0, 0)

        seg_id = str(seg.get("id") or "")
        is_approved = bool(seg_id and seg_id in self._review_approved_ids)
        if is_approved:
            text = f"✓ {text}"
            fg = QColor("#4ADE80")
            bg = QColor(34, 197, 94, 28)
            tips.append("✓ Đã rà soát Đạt")

        if issues:
            has_error = any(issue.severity is Severity.ERROR for issue in issues)
            text = f"{'❌' if has_error else '⚠'} {text}"
            tips.extend(f"- {issue.message}" for issue in issues)

        preset = str(seg.get("style_preset") or "normal").lower().strip()
        if preset == "loud":
            text = f"⚡ {text}"
            bg = QColor(255, 230, 0, 22)
            tips.append("Style: Nhấn mạnh (Loud)")
        elif preset == "whisper":
            text = f"🤫 {text}"
            tips.append("Style: Thì thầm (Whisper)")
        elif preset == "custom":
            text = f"🎨 {text}"
            bg = QColor(56, 189, 248, 22)
            tips.append("Style: Tùy chỉnh (Custom)")

        item_id.setText(text)
        item_id.setForeground(fg)
        item_id.setBackground(bg)
        item_id.setToolTip("\n".join(tips))

    def set_review_approved_ids(self, approved_ids) -> None:
        """Update Workspace review-approved badges in-place without disturbing selection or cursor."""
        new_set = {str(sid) for sid in (approved_ids or ()) if str(sid)}
        if new_set == self._review_approved_ids:
            return
        self._review_approved_ids = new_set
        if not self.all_segments or self.table.rowCount() == 0:
            return
        all_issues = SubtitleValidator.validate_all(self.all_segments, self._video_duration_ms())
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                item_id = self.table.item(row, self.COL_STT)
                if item_id is None:
                    continue
                g_idx = item_id.data(Qt.UserRole + 1)
                if not isinstance(g_idx, int) or not (0 <= g_idx < len(self.all_segments)):
                    continue
                self._apply_stt_cell_visuals(item_id, self.all_segments[g_idx], all_issues.get(g_idx, []))
        finally:
            self.table.blockSignals(False)
        self.table.viewport().update()

    def refresh_table(self):
        """Alias for render_page to safely update and refresh table view."""
        self.render_page()

    def render_page(self):
        self.is_rendering = True
        self.table.blockSignals(True)
        self.table.setRowCount(0)

        if not self.all_segments:
            self._visible_source_indices = []
            self._current_page_source_indices = []
            self.current_page = 0
            self.current_index = -1
            self.lbl_page.setText("1 / 1")
            self.lbl_range_count.setText("0 / 0 phụ đề")
            self.lbl_range_count.setToolTip("")
            self._update_quality_filter_badges(
                [],
                {"empty": set(), "overlap": set(), "duration": set(), "untranslated": set()},
            )
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
            self.table.clearSelection()
            self.update_empty_state()
            self.table.blockSignals(False)
            self.is_rendering = False
            return

        # This mapping is display-only. all_segments is never replaced or sliced.
        base_indices = indices_for_time_range(self.all_segments, self._active_time_range_ms)
        quality_sets = self._compute_quality_filter_sets(base_indices)
        self._update_quality_filter_badges(base_indices, quality_sets)
        active_filter = getattr(self, "_active_quality_filter", "all")
        if active_filter in quality_sets:
            target_set = quality_sets[active_filter]
            self._visible_source_indices = [idx for idx in base_indices if idx in target_set]
        else:
            self._visible_source_indices = base_indices
        visible_count = len(self._visible_source_indices)
        total_count = len(self.all_segments)
        count_text = f"{visible_count} / {total_count} phụ đề"
        if self._active_time_range_ms is not None:
            range_start_ms, range_end_ms = self._active_time_range_ms
            count_text += f"  •  {range_start_ms / 60000:g}–{range_end_ms / 60000:g} phút"
            duration_ms = self._video_duration_ms()
            if duration_ms > 0 and range_end_ms > duration_ms:
                self.lbl_range_count.setToolTip(
                    "Cảnh báo: khoảng lọc đã áp dụng vượt thời lượng video hiện tại. "
                    "Hãy điều chỉnh Phút kết thúc."
                )
            else:
                self.lbl_range_count.setToolTip(
                    "Chỉ hiển thị phụ đề có thời gian giao với khoảng [phút bắt đầu, phút kết thúc). "
                    "Dữ liệu gốc và Timeline không bị cắt."
                )
        else:
            self.lbl_range_count.setToolTip(
                "Số hàng đang hiển thị / tổng số phụ đề trong dữ liệu chuẩn."
            )
        self.lbl_range_count.setText(count_text)
        if self.range_start_input.text().strip() or self.range_end_input.text().strip():
            self._on_time_range_input_changed()

        if self.group_size == 0:
            self.current_page = 0
            page_start, page_end = 0, visible_count
            self.lbl_page.setText("Tất cả")
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
        else:
            max_page = max(1, (visible_count + self.group_size - 1) // self.group_size)
            self.current_page = max(0, min(self.current_page, max_page - 1))
            page_start = self.current_page * self.group_size
            page_end = min(page_start + self.group_size, visible_count)
            self.lbl_page.setText(f"{self.current_page + 1} / {max_page}")
            self.btn_prev.setEnabled(self.current_page > 0)
            self.btn_next.setEnabled(self.current_page < max_page - 1)

        page_source_indices = self._visible_source_indices[page_start:page_end]
        self._current_page_source_indices = list(page_source_indices)
        all_issues = SubtitleValidator.validate_all(self.all_segments, self._video_duration_ms())
        self.table.setRowCount(len(page_source_indices))

        for row, global_index in enumerate(page_source_indices):
            seg = self.all_segments[global_index]
            start_raw = seg.get('start', seg.get('start_ms', 0))
            end_raw = seg.get('end', seg.get('end_ms', 0))
            start_text = self.ms_to_time_str(start_raw) if isinstance(start_raw, (int, float)) else str(start_raw or "00:00:00,000")
            end_text = self.ms_to_time_str(end_raw) if isinstance(end_raw, (int, float)) else str(end_raw or "00:00:00,000")
            item_id = QTableWidgetItem(str(seg.get('stt', global_index + 1)))
            item_id.setTextAlignment(Qt.AlignCenter)
            item_id.setFont(Theme.mono_font(9, bold=True))
            item_id.setForeground(QColor(Theme.TEXT_SECONDARY))
            item_id.setFlags(item_id.flags() & ~Qt.ItemIsEditable)
            # Store the identity and canonical index on the item; never infer identity
            # from a row number after filtering or pagination.
            item_id.setData(Qt.UserRole, seg.get("id"))
            item_id.setData(Qt.UserRole + 1, global_index)
            issues = all_issues.get(global_index, [])
            self._apply_stt_cell_visuals(item_id, seg, issues)

            self.table.setItem(row, self.COL_STT, item_id)
            self._set_table_item(row, self.COL_START, start_text)
            self._set_table_item(row, self.COL_END, end_text)
            try:
                s_ms = self.time_str_to_ms(start_text) if not isinstance(start_raw, (int, float)) else int(start_raw)
                e_ms = self.time_str_to_ms(end_text) if not isinstance(end_raw, (int, float)) else int(end_raw)
                duration_ms = max(0, e_ms - s_ms)
                duration_text = f"{duration_ms / 1000:.3f} s"
            except (ValueError, TypeError):
                duration_text = "--"
            self._set_table_item(row, self.COL_DUR, duration_text, readonly=True)

            clean_text = str(seg.get('text', '')).strip()
            display_text = clean_text if clean_text else "[ Chưa có nội dung ]"
            text_item = QTableWidgetItem(display_text)
            text_item.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)

            if not clean_text:
                text_item.setForeground(QColor(Theme.TEXT_DISABLED))
                font = text_item.font()
                font.setItalic(True)
                text_item.setFont(font)

            # Render existing Auto-QC flags without changing underlying data.
            qc_flags = seg.get('metadata', {}).get('qc_flags', [])
            if qc_flags:
                if 'alignment_failed_fallback' in qc_flags:
                    text_item.setBackground(QColor('#5c1a1a'))
                    text_item.setToolTip('Lỗi gộp dòng: Hệ thống tự động trả về câu gốc để tránh gãy cấu trúc.')
                else:
                    text_item.setBackground(QColor('#5c4a1a'))
                    text_item.setToolTip('Cảnh báo Auto-QC:\n' + '\n'.join(f'- {f}' for f in qc_flags))

            self.table.setItem(row, self.COL_TEXT, text_item)

        self.table.blockSignals(False)
        self.update_empty_state()
        self._load_current_editor()
        self.sync_to_controller()
        self.check_overlaps()
        ctrl = getattr(self, "selection_controller", None)
        ctrl_indices = (
            sorted(
                {
                    int(i)
                    for i in (getattr(ctrl, "selected_indices", None) or ())
                    if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(self.all_segments)
                }
            )
            if ctrl is not None
            else []
        )
        if len(ctrl_indices) > 1:
            from PySide6.QtCore import QItemSelectionModel

            self.table.blockSignals(True)
            self.table.clearSelection()
            for idx in ctrl_indices:
                row = self._get_row_by_source_index(idx)
                if row >= 0:
                    self.table.selectionModel().select(
                        self.table.model().index(row, 0),
                        QItemSelectionModel.Select | QItemSelectionModel.Rows,
                    )
            self.table.blockSignals(False)
        elif 0 <= self.current_index < len(self.all_segments):
            row = self._get_row_by_source_index(self.current_index)
            if row >= 0:
                self.table.blockSignals(True)
                self.table.selectRow(row)
                self.table.blockSignals(False)
        self.is_rendering = False

    def update_row_text_in_place(self, source_index: int, text: str) -> None:
        """Cập nhật tức thì ô nội dung trên bảng & CurrentSubtitleEditor mà không phá vùng chọn nhiều dòng."""
        clean_text = str(text or "").strip()
        row = self._get_row_by_source_index(source_index)
        if 0 <= row < self.table.rowCount():
            self.table.blockSignals(True)
            try:
                display_text = clean_text if clean_text else "[ Chưa có nội dung ]"
                text_item = QTableWidgetItem(display_text)
                text_item.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
                if not clean_text:
                    text_item.setForeground(QColor(Theme.TEXT_DISABLED))
                    font = text_item.font()
                    font.setItalic(True)
                    text_item.setFont(font)
                self.table.setItem(row, self.COL_TEXT, text_item)
            finally:
                self.table.blockSignals(False)
            self.table.viewport().update()
        if self.current_index == source_index and hasattr(self, "current_editor"):
            te = self.current_editor.text_edit
            te.blockSignals(True)
            try:
                te.setPlainText(clean_text)
            finally:
                te.blockSignals(False)
            if hasattr(self.current_editor, "update_cps_display"):
                self.current_editor.update_cps_display()
        self._update_quality_filter_badges()

    def _video_duration_ms(self):
        try:
            player = getattr(self.window(), "video_player", None)
            getter = getattr(player, "get_video_duration_ms", None)
            if getter:
                return max(0, int(getter()))
            return max(0, int(player.player.duration())) if player is not None else 0
        except (AttributeError, TypeError, ValueError):
            return 0

    def _has_blocking_validation_errors(self):
        return any(
            issue.severity is Severity.ERROR
            for issues in SubtitleValidator.validate_all(self.all_segments, self._video_duration_ms()).values()
            for issue in issues
        )

    def _set_table_item(self, row, col, text, readonly=False):
        item = QTableWidgetItem(str(text))
        if readonly or col in (self.COL_STT, self.COL_DUR):
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        if col in (self.COL_STT, self.COL_START, self.COL_END, self.COL_DUR):
            item.setTextAlignment(Qt.AlignCenter)
            item.setFont(Theme.mono_font(9))
            if col in (self.COL_START, self.COL_END):
                item.setForeground(QColor(Theme.TEXT_SECONDARY))
            elif col == self.COL_DUR:
                item.setForeground(QColor(Theme.TEXT_MUTED))
        self.table.setItem(row, col, item)

    def sync_to_controller(self):
        data = []
        for seg in self.all_segments:
            try:
                start_ms = self.time_str_to_ms(seg['start'])
            except Exception:
                start_ms = seg.get('start_ms', 0)
            try:
                end_ms = self.time_str_to_ms(seg['end'])
            except Exception:
                end_ms = seg.get('end_ms', 0)
            raw_text = seg['text']
            if not raw_text.strip() or raw_text == "[ Chưa có nội dung ]": raw_text = "[ Chưa có nội dung ]"
            try:
                stt = int(seg['stt'])
            except (ValueError, TypeError):
                stt = 0
            data.append((start_ms, end_ms, raw_text, stt))
        self.live_edit_applied.emit(data)

    def commit_pending_edit(self):
        self.current_editor.commit_pending_edit()
        for editor in self.table.findChildren(QLineEdit):
            position = editor.mapTo(
                self.table.viewport(), editor.rect().center()
            )
            index = self.table.indexAt(position)
            if not index.isValid():
                continue
            self.table.commitData(editor)
            self.table.closeEditor(editor, QAbstractItemDelegate.NoHint)

    def on_table_edit(self, row, col):
        manager = self._undo_manager()
        if self.is_rendering or manager is None: return
        
        abs_idx = self._source_index_for_row(row)
        if not (0 <= abs_idx < len(self.all_segments)): return

        segment = self.all_segments[abs_idx]
        old_start = segment['start']
        old_end = segment['end']

        it_stt = self.table.item(row, self.COL_STT)
        it_start = self.table.item(row, self.COL_START)
        it_end = self.table.item(row, self.COL_END)
        it_text = self.table.item(row, self.COL_TEXT)

        if it_stt and it_start and it_end and it_text:
            try:
                start_ms = self.time_str_to_ms(it_start.text())
                end_ms = self.time_str_to_ms(it_end.text())
                if start_ms >= end_ms:
                    raise ValueError("Start phải nhỏ hơn End")
            except ValueError:
                # [S6-FIX] Dùng Toast Error thay cho QMessageBox
                Toast.show_error(self.window(), "Timestamp không hợp lệ (Chuẩn: HH:MM:SS,mmm)")
                self.table.blockSignals(True)
                it_start.setText(self._display_time_value(old_start))
                it_end.setText(self._display_time_value(old_end))
                self.table.blockSignals(False)
                return

            new_start, new_end = it_start.text(), it_end.text()
            new_start = self._coerce_time_value(old_start, new_start)
            new_end = self._coerce_time_value(old_end, new_end)
            raw_text = it_text.text()
            if raw_text == "[ Chưa có nội dung ]": raw_text = ""
            if new_start != old_start or new_end != old_end:
                changes = self._build_timing_changes(abs_idx, old_start, old_end, new_start, new_end)
                manager.push(
                    EditTimingCommand(changes, data_provider=self.all_segments)
                )
                self.live_edit_applied.emit(self.all_segments)
                main_win = self.window()
                if hasattr(main_win, "video_player") and hasattr(main_win.video_player, "refresh_current_subtitle"):
                    main_win.video_player.refresh_current_subtitle()

            if segment['text'] != raw_text:
                def _on_table_edit_executed():
                    self.live_edit_applied.emit(self.all_segments)
                    win = self.window()
                    if hasattr(win, "video_player") and hasattr(win.video_player, "refresh_current_subtitle"):
                        win.video_player.refresh_current_subtitle()

                manager.push(
                    EditTextCommand(abs_idx, segment['text'], raw_text, self.all_segments, on_executed=_on_table_edit_executed,
                                    sync_translation=bool(segment.get("original_text") and (segment.get("translation") or segment.get("translation_status") == "ACCEPTED")))
                )
                self.live_edit_applied.emit(self.all_segments)
                main_win = self.window()
                if hasattr(main_win, "video_player") and hasattr(main_win.video_player, "refresh_current_subtitle"):
                    main_win.video_player.refresh_current_subtitle()
                
            # Emit TM commit
            orig = segment.get("original_text", "").strip()
            if orig and orig != "[Unknown Source]":
                prev_orig = self.all_segments[abs_idx - 1].get("original_text", "") if abs_idx > 0 else ""
                next_orig = self.all_segments[abs_idx + 1].get("original_text", "") if abs_idx < len(self.all_segments) - 1 else ""
                qc_flags = segment.get("metadata", {}).get("qc_flags", [])
                self.commit_segment.emit(orig, raw_text, prev_orig, next_orig, qc_flags)

    def _get_selected_source_indices(self) -> list[int]:
        """Lấy danh sách index nguồn (toàn cục) của các hàng đang được chọn trên bảng."""
        selected_ranges = self.table.selectedRanges()
        indices = set()
        for r in selected_ranges:
            for row in range(r.topRow(), r.bottomRow() + 1):
                idx = self._source_index_for_row(row)
                if 0 <= idx < len(self.all_segments):
                    indices.add(idx)
        return sorted(list(indices))

    def get_selected_source_indices(self) -> list[int]:
        """Public alias cho `_get_selected_source_indices()`."""
        return self._get_selected_source_indices()

    def get_selected_or_current_indices(self) -> list[int]:
        """Lấy danh sách index nguồn đang được chọn (nhiều câu) hoặc câu hiện tại (đơn lẻ)."""
        selected = self._get_selected_source_indices()
        if selected:
            return selected
        if 0 <= self.current_index < len(self.all_segments):
            return [self.current_index]
        return []

    def resolve_review_ids_for_indices(self, indices) -> list[str]:
        """Resolve canonical stable segment IDs for Review without mutating Studio data."""
        from core.review.preview_range_planner import segment_stable_id

        segs = self.all_segments or ()
        ordered = sorted({int(i) for i in (indices or ()) if 0 <= int(i) < len(segs)})
        ids: list[str] = []
        seen: set[str] = set()
        for idx in ordered:
            sid = segment_stable_id(segs[idx], idx)
            if sid and sid not in seen:
                seen.add(sid)
                ids.append(sid)
        return ids

    def _validate_snapshot_review_ids(self, snapshot_ids: list[str]) -> list[str]:
        """Filter snapshot IDs against current live segments without changing Studio selection."""
        from core.review.preview_range_planner import segment_stable_id

        live_ids = {
            segment_stable_id(seg, i)
            for i, seg in enumerate(self.all_segments or ())
        }
        return [sid for sid in snapshot_ids if sid in live_ids]

    def _show_table_context_menu(self, pos):
        """Menu chuột phải nhận diện âm thanh, dịch AI, đổi Style hoặc Quét lại âm lượng cho các dòng đang chọn."""
        row = self.table.rowAt(pos.y())
        selected_indices = self._get_selected_source_indices()
        clicked_idx = self._source_index_for_row(row) if row >= 0 else -1
        if 0 <= clicked_idx < len(self.all_segments):
            if clicked_idx not in selected_indices:
                selected_indices = [clicked_idx]
        ctrl = getattr(self, "selection_controller", None)
        if ctrl is not None:
            ctrl_indices = sorted(
                i
                for i in (getattr(ctrl, "selected_indices", None) or ())
                if 0 <= i < len(self.all_segments)
            )
            if (
                len(ctrl_indices) > len(selected_indices)
                and set(selected_indices).issubset(set(ctrl_indices))
                and (clicked_idx < 0 or clicked_idx in ctrl_indices)
            ):
                selected_indices = ctrl_indices
        if not selected_indices:
            selected_indices = self.get_selected_or_current_indices()
        if not selected_indices:
            from PySide6.QtWidgets import QMenu
            menu = QMenu(self)
            act_add_playhead = menu.addAction("Tạo câu phụ đề mới tại Playhead")
            act_add_playhead.setIcon(get_icon("plus", Theme.TEXT_SECONDARY, 14))
            action = menu.exec(self.table.viewport().mapToGlobal(pos))
            if action == act_add_playhead:
                self.manual_add_requested.emit(-1)
            return

        count = len(selected_indices)
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)

        act_insert_after = menu.addAction("Chèn câu mới ngay sau câu này")
        act_insert_after.setIcon(get_icon("plus", Theme.TEXT_SECONDARY, 14))
        act_add_playhead = menu.addAction("Tạo câu phụ đề mới tại Playhead")
        act_add_playhead.setIcon(get_icon("plus", Theme.TEXT_SECONDARY, 14))
        menu.addSeparator()

        # 1. Nhận diện âm thanh Whisper, Gửi Rà soát phụ đề, Đánh dấu Đạt và Xóa câu
        review_snapshot_ids = self.resolve_review_ids_for_indices(selected_indices)
        review_tooltip = "Gửi phạm vi sang tab Rà soát phụ đề — không xóa hay di chuyển câu khỏi Studio"
        approve_tooltip = "Đánh dấu Đạt trực tiếp tại Video Workspace mà không cần chuyển sang tab Rà soát"
        if count > 1:
            act_asr = menu.addAction(f"Nhận diện âm thanh Whisper ({count} câu đã chọn)")
            act_asr.setIcon(get_icon("mic", Theme.TEXT_SECONDARY, 14))
            act_review = menu.addAction(
                f"Gửi {len(review_snapshot_ids)} câu đã chọn sang Rà soát phụ đề"
            )
            act_review.setIcon(get_icon("check-circle", Theme.CYAN, 14))
            act_review.setToolTip(review_tooltip)
            act_review.setEnabled(bool(review_snapshot_ids))
            act_approve = menu.addAction(f"Đánh dấu Đạt ({len(review_snapshot_ids)} câu)")
            act_approve.setIcon(get_icon("check", "#4ADE80", 14))
            act_approve.setToolTip(approve_tooltip)
            act_approve.setEnabled(bool(review_snapshot_ids))
        else:
            act_asr = menu.addAction("Nhận diện âm thanh câu này")
            act_asr.setIcon(get_icon("mic", Theme.TEXT_SECONDARY, 14))
            act_review = menu.addAction("Gửi câu này sang Rà soát phụ đề")
            act_review.setIcon(get_icon("check-circle", Theme.CYAN, 14))
            act_review.setToolTip(review_tooltip)
            act_review.setEnabled(bool(review_snapshot_ids))
            act_approve = menu.addAction("Đánh dấu Đạt")
            act_approve.setIcon(get_icon("check", "#4ADE80", 14))
            act_approve.setToolTip(approve_tooltip)
            act_approve.setEnabled(bool(review_snapshot_ids))

        menu.addSeparator()
        style_menu = menu.addMenu("Đổi Style phụ đề")
        style_menu.setIcon(get_icon("sliders", Theme.TEXT_SECONDARY, 14))
        act_style_normal = style_menu.addAction("Normal (Mặc định)")
        act_style_loud = style_menu.addAction("⚡ Loud (Nhấn mạnh)")
        act_style_whisper = style_menu.addAction("🤫 Whisper (Thì thầm)")
        act_style_custom = style_menu.addAction("🎨 Custom (Tùy chỉnh)")
        style_menu.addSeparator()
        act_reanalyze_style = style_menu.addAction("🔊 Phân tích lại âm lượng (Loud / Whisper)")

        menu.addSeparator()
        delete_label = (
            f"Xóa {count} câu đã chọn (Delete)" if count > 1 else "Xóa câu này (Delete)"
        )
        act_delete = menu.addAction(delete_label)
        act_delete.setIcon(get_icon("trash", Theme.DANGER, 14))

        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        if action == act_insert_after:
            idx = selected_indices[-1]
            if 0 <= idx < len(self.all_segments):
                after_ms = self.time_str_to_ms(self.all_segments[idx]["end"])
                self.trigger_add(after_ms, self._video_duration_ms())
        elif action == act_add_playhead:
            self.manual_add_requested.emit(-1)
        elif action == act_asr:
            self.batch_scan_requested.emit(selected_indices)
        elif action == act_review:
            valid_ids = self._validate_snapshot_review_ids(review_snapshot_ids)
            if valid_ids:
                self.send_to_review_requested.emit(valid_ids)
        elif action == act_approve:
            valid_ids = self._validate_snapshot_review_ids(review_snapshot_ids)
            if valid_ids:
                self.mark_review_approved_requested.emit(valid_ids)
        elif action == act_style_normal:
            self._set_style_preset_for_indices(selected_indices, "normal")
        elif action == act_style_loud:
            self._set_style_preset_for_indices(selected_indices, "loud")
        elif action == act_style_whisper:
            self._set_style_preset_for_indices(selected_indices, "whisper")
        elif action == act_style_custom:
            self._set_style_preset_for_indices(selected_indices, "custom")
        elif action == act_reanalyze_style:
            self._on_reanalyze_audio_style_clicked(selected_indices)
        elif action == act_delete:
            if self.isSignalConnected(QMetaMethod.fromSignal(self.delete_requested)):
                self.delete_requested.emit(list(selected_indices))
            else:
                self.trigger_delete(explicit_indices=selected_indices)

    def _set_style_preset_for_indices(self, indices: list[int], new_preset: str):
        """Thay đổi style preset có hỗ trợ hoàn tác Undo/Redo."""
        from core.subtitle.edit_style_command import EditStyleCommand

        preset_clean = (new_preset or "normal").lower().strip()
        changes = []
        for idx in indices:
            if 0 <= idx < len(self.all_segments):
                old_p = str(self.all_segments[idx].get("style_preset") or "normal").lower().strip()
                if old_p != preset_clean:
                    changes.append({"index": idx, "old_preset": old_p, "new_preset": preset_clean})
        if not changes:
            return
        cmd = EditStyleCommand(changes, self.all_segments)
        if self.undo_manager is not None:
            self.undo_manager.push(cmd)
        else:
            cmd.redo()
        self.render_page()
        self.live_edit_applied.emit(self.all_segments)
        main_win = self.window()
        if hasattr(main_win, "video_player") and main_win.video_player and hasattr(main_win.video_player, "refresh_current_subtitle"):
            main_win.video_player.refresh_current_subtitle()
        if hasattr(main_win, "inspector_panel") and hasattr(main_win.inspector_panel, "set_current_preset"):
            main_win.inspector_panel.set_current_preset(preset_clean)
        if hasattr(main_win, "project_service") and main_win.project_service:
            main_win.project_service.mark_dirty()

    def _on_reanalyze_audio_style_clicked(self, target_indices: list[int]):
        """Phân tích lại năng lượng âm thanh cho các câu được chọn để gán Normal / Loud / Whisper."""
        main_win = self.window()
        video_path = main_win.get_current_video_path() if hasattr(main_win, "get_current_video_path") else None
        if not video_path or not os.path.exists(video_path):
            Toast.show_warning(main_win, "Chưa có video nguồn để phân tích âm lượng.")
            return
        try:
            from core.subtitle.audio_energy_analyzer import AudioEnergyAnalyzer
            from core.subtitle.edit_style_command import EditStyleCommand

            peaks = AudioEnergyAnalyzer.get_peaks_data(video_path)
            valid_indices = [i for i in target_indices if 0 <= i < len(self.all_segments)]
            if not valid_indices:
                return
            old_presets = {
                i: str(self.all_segments[i].get("style_preset") or "normal").lower().strip()
                for i in valid_indices
            }
            AudioEnergyAnalyzer.analyze_segments(peaks, self.all_segments, target_indices=valid_indices)
            changes = [
                {
                    "index": i,
                    "old_preset": old_presets[i],
                    "new_preset": str(self.all_segments[i].get("style_preset") or "normal").lower().strip(),
                }
                for i in valid_indices
                if old_presets[i] != str(self.all_segments[i].get("style_preset") or "normal").lower().strip()
            ]
            if changes:
                # Khôi phục trạng thái cũ trước khi push để GlobalUndoManager thực thi redo chuẩn
                for ch in changes:
                    self.all_segments[ch["index"]]["style_preset"] = ch["old_preset"]
                cmd = EditStyleCommand(changes, self.all_segments, text="Phân tích lại Style theo âm lượng")
                if self.undo_manager is not None:
                    self.undo_manager.push(cmd)
                else:
                    cmd.redo()
                self.render_page()
                self.live_edit_applied.emit(self.all_segments)
                if hasattr(main_win, "video_player") and main_win.video_player and hasattr(main_win.video_player, "refresh_current_subtitle"):
                    main_win.video_player.refresh_current_subtitle()
                if hasattr(main_win, "inspector_panel") and hasattr(main_win.inspector_panel, "set_current_preset"):
                    curr_idx = self.current_index if 0 <= self.current_index < len(self.all_segments) else valid_indices[0]
                    main_win.inspector_panel.set_current_preset(self.all_segments[curr_idx].get("style_preset", "normal"))
                if hasattr(main_win, "project_service") and main_win.project_service:
                    main_win.project_service.mark_dirty()
                Toast.show_success(main_win, f"Đã phân tích lại âm lượng và cập nhật Style cho {len(changes)} câu.")
            else:
                Toast.show_info(main_win, "Style âm lượng của các câu đã chọn không thay đổi.")
        except Exception as e:
            Toast.show_warning(main_win, f"Không thể phân tích âm lượng: {e}")

    def _on_table_selection_changed(self):
        if getattr(self, "_is_syncing_ui", False) or getattr(self, "is_rendering", False):
            return
        selected = self._get_selected_source_indices()
        if len(selected) > 1:
            selected_ids = set()
            for idx in selected:
                if 0 <= idx < len(self.all_segments):
                    seg = self.all_segments[idx]
                    sid = str(seg.get("id") or seg.get("stt") or (idx + 1))
                    seg["id"] = sid
                    selected_ids.add(sid)
            if self._selection_anchor_index < 0:
                self._selection_anchor_index = selected[0]
            self.current_index = selected[0]
            self._load_current_editor()
            if hasattr(self.current_editor, "lbl_title"):
                self.current_editor.lbl_title.setText(f"#{selected[0] + 1} ({len(selected)} câu)")
            if hasattr(self.current_editor, "btn_scan"):
                self.current_editor.btn_scan.setText(f"Quét lại ({len(selected)})")
            if self.selection_controller and hasattr(self.selection_controller, "select_multiple"):
                self.selection_controller.select_multiple(selected, selected_ids, SelectionSource.EDITOR)

    def _on_row_selected(self, row, _column):
        abs_idx = self._source_index_for_row(row)
        if not (0 <= abs_idx < len(self.all_segments)):
            return
        modifiers = QApplication.keyboardModifiers()
        selected = self._get_selected_source_indices()
        has_shift = bool(modifiers & Qt.ShiftModifier)
        has_ctrl = bool(modifiers & Qt.ControlModifier)
        ctrl = getattr(self, "selection_controller", None)
        ctrl_indices = (
            [int(i) for i in (getattr(ctrl, "selected_indices", None) or ()) if 0 <= int(i) < len(self.all_segments)]
            if ctrl is not None
            else []
        )

        # Preserve cross-page Shift+Click / Ctrl+Click selection ranges when pagination is active
        if has_shift and 0 <= self._selection_anchor_index < len(self.all_segments):
            visible = self._visible_source_indices or list(range(len(self.all_segments)))
            if self._selection_anchor_index in visible and abs_idx in visible:
                p_a = visible.index(self._selection_anchor_index)
                p_b = visible.index(abs_idx)
                lo, hi = (p_a, p_b) if p_a <= p_b else (p_b, p_a)
                ranged = visible[lo : hi + 1]
                base = set(ctrl_indices) if has_ctrl else set()
                selected = sorted(base.union(ranged))
            elif ctrl_indices:
                selected = sorted(set(ctrl_indices).union(selected).union({abs_idx}))
        elif has_ctrl and ctrl_indices:
            merged = set(ctrl_indices)
            if abs_idx in merged and len(merged) > 1 and abs_idx not in selected:
                merged.remove(abs_idx)
            else:
                merged.add(abs_idx)
            selected = sorted(merged)

        is_multi = has_ctrl or has_shift or len(selected) > 1
        if is_multi:
            if abs_idx not in selected and not has_ctrl:
                selected.append(abs_idx)
                selected = sorted(list(set(selected)))
            if not has_shift:
                self._selection_anchor_index = abs_idx
            self.current_index = abs_idx
            self._load_current_editor()
            if hasattr(self.current_editor, "lbl_title"):
                self.current_editor.lbl_title.setText(f"#{abs_idx + 1} ({len(selected)} câu)")
            if hasattr(self.current_editor, "btn_scan"):
                self.current_editor.btn_scan.setText(f"Quét lại ({len(selected)})")
            if ctrl is not None and len(selected) > len(self._get_selected_source_indices()):
                from PySide6.QtCore import QItemSelectionModel

                self.table.blockSignals(True)
                self.table.clearSelection()
                for idx in selected:
                    vis_r = self._get_row_by_source_index(idx)
                    if vis_r >= 0:
                        self.table.selectionModel().select(
                            self.table.model().index(vis_r, 0),
                            QItemSelectionModel.Select | QItemSelectionModel.Rows,
                        )
                self.table.blockSignals(False)
            selected_ids = {str(self.all_segments[i].get("id") or self.all_segments[i].get("stt") or (i + 1)) for i in selected if 0 <= i < len(self.all_segments)}
            if self.selection_controller and hasattr(self.selection_controller, "select_multiple"):
                self.selection_controller.select_multiple(selected, selected_ids, SelectionSource.EDITOR)
            return
        self._selection_anchor_index = abs_idx
        if hasattr(self.current_editor, "btn_scan"):
            self.current_editor.btn_scan.setText("Quét lại")
        self.select_segment(abs_idx)

    def _on_table_current_cell_changed(self, currentRow, _currentColumn, _previousRow, _previousColumn):
        if getattr(self, "_is_syncing_ui", False) or len(self._get_selected_source_indices()) > 1:
            return
        if not self.is_rendering and currentRow >= 0:
            abs_idx = self._source_index_for_row(currentRow)
            if 0 <= abs_idx < len(self.all_segments) and abs_idx != self.current_index:
                modifiers = QApplication.keyboardModifiers()
                if not (modifiers & (Qt.ControlModifier | Qt.ShiftModifier)):
                    self.select_segment(abs_idx)

    def select_previous(self):
        if hasattr(self, "current_editor"):
            self.current_editor.commit_pending_edit()
        if self.current_index > 0:
            self.select_segment(self.current_index - 1)

    def select_next(self):
        if hasattr(self, "current_editor"):
            self.current_editor.commit_pending_edit()
        if self.current_index < len(self.all_segments) - 1:
            self.select_segment(self.current_index + 1)

    def select_segment(self, index: int):
        if not (0 <= index < len(self.all_segments)):
            return
        if self.selection_controller and not self._is_syncing_ui:
            request_activation = getattr(
                self.selection_controller, "request_editor_activation", None
            )
            if request_activation:
                request_activation(index, self.all_segments[index].get("id"))
            self.selection_controller.select(
                index, self.all_segments[index].get("id"), SelectionSource.EDITOR
            )
            return
        self._select_segment_ui(index, source=SelectionSource.EDITOR)

    def sync_multi_selection(self, indices: list[int], segment_ids: set[str], source=None):
        if source == SelectionSource.EDITOR:
            return
        if not indices or len(indices) <= 1:
            return
        self._is_syncing_ui = True
        try:
            if self.group_size > 0 and self._visible_source_indices:
                first_visible = next((i for i in indices if i in self._visible_source_indices), None)
                if first_visible is not None:
                    visible_pos = self._visible_source_indices.index(first_visible)
                    target_page = visible_pos // self.group_size
                    if target_page != self.current_page:
                        self.current_page = target_page
                        self.render_page()
            self.table.blockSignals(True)
            self.table.clearSelection()
            from PySide6.QtCore import QItemSelectionModel
            first_row = -1
            for idx in indices:
                row = self._get_row_by_source_index(idx)
                if row >= 0:
                    if first_row < 0:
                        first_row = row
                    model_idx = self.table.model().index(row, 0)
                    self.table.selectionModel().select(model_idx, QItemSelectionModel.Select | QItemSelectionModel.Rows)
            if first_row >= 0:
                item = self.table.item(first_row, self.COL_STT)
                if item:
                    self.table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
            self.table.blockSignals(False)
        finally:
            self._is_syncing_ui = False

        self.current_index = indices[0]
        self._load_current_editor()
        if hasattr(self.current_editor, "lbl_title"):
            self.current_editor.lbl_title.setText(f"#{self.current_index + 1} ({len(indices)} câu)")
        if hasattr(self.current_editor, "btn_scan"):
            self.current_editor.btn_scan.setText(f"Quét lại ({len(indices)})")

    def sync_selection(self, index, segment_id, source=None):
        target_idx = -1
        if segment_id:
            target_idx = next(
                (i for i, seg in enumerate(self.all_segments) if seg.get("id") == segment_id),
                -1,
            )
        if target_idx < 0 and 0 <= index < len(self.all_segments):
            target_idx = index

        if 0 <= target_idx < len(self.all_segments):
            self._is_syncing_ui = True
            self._select_segment_ui(target_idx, source=source)
            self._is_syncing_ui = False
        else:
            self.current_index = -1
            self.update_empty_state()

    def _select_segment_ui(self, index: int, source=None):
        self.current_index = index
        self.update_empty_state()
        seg = self.all_segments[index]
        seg_id = str(seg.get("id") or seg.get("stt") or (index + 1))
        if getattr(self, "_recovery_segment_id", None) not in (None, seg_id):
            self.hide_scan_recovery_banner()
        self.current_editor.setEnabled(True)
        self.current_editor.setTitle(f"Current Subtitle: #{index + 1}")
        if hasattr(self.current_editor, "btn_scan"):
            self.current_editor.btn_scan.setText("Quét lại")
        seg_key = (index, seg.get("id"))
        preserve_cursor = getattr(self, "_loaded_editor_key", None) == seg_key
        self._loaded_editor_key = seg_key
        self.current_editor.set_values(
            seg["start"],
            seg["end"],
            seg["text"],
            original_text=seg.get("original_text", ""),
            preserve_cursor=preserve_cursor,
        )
        main_win = self.window()
        if hasattr(main_win, "inspector_panel") and hasattr(main_win.inspector_panel, "set_current_preset"):
            main_win.inspector_panel.set_current_preset(seg.get("style_preset", "normal"))
        table_has_focus = False
        if hasattr(self, "table") and self.table:
            table_has_focus = self.table.hasFocus() or (
                hasattr(self.table, "viewport") and self.table.viewport().hasFocus()
            )
        effective_source = source
        if effective_source is None and hasattr(self, "selection_controller") and self.selection_controller:
            effective_source = getattr(self.selection_controller, "last_source", None)
        is_background_sync = effective_source in (SelectionSource.TIMELINE, SelectionSource.PLAYBACK)
        if hasattr(self.current_editor, "text_edit") and not table_has_focus and not is_background_sync:
            self.current_editor.text_edit.setFocus()

        # If the selected ID is included by the active range but is on another
        # filtered page, navigate to that page. If it is outside the filter, keep
        # the filter and show the current editor without falsely selecting another row.
        try:
            visible_pos = self._visible_source_indices.index(index)
        except ValueError:
            visible_pos = -1
        if visible_pos >= 0:
            target_page = visible_pos // self.group_size if self.group_size > 0 else 0
            if target_page != self.current_page:
                self.current_page = target_page
                self.render_page()

        self.table.blockSignals(True)
        row = self._get_row_by_source_index(index)
        if row >= 0:
            self.table.selectRow(row)
            if effective_source == SelectionSource.PLAYBACK:
                item0 = self.table.item(row, 0)
                if item0 is not None:
                    self.table.scrollToItem(item0)
        else:
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
        self.table.blockSignals(False)

    def sync_playback_highlight(self, absolute_index: int):
        """Select the playing subtitle without assuming visible row == source index."""
        if not (0 <= absolute_index < len(self.all_segments)):
            return
        if self.current_index != absolute_index and hasattr(self, "current_editor"):
            self.current_editor.commit_pending_edit()
        if self.selection_controller and not self._is_syncing_ui:
            prev_selected = self.selection_controller.selected_index
            prev_id = self.selection_controller.selected_segment_id
            target_id = self.all_segments[absolute_index].get("id")
            self.selection_controller.select(
                absolute_index, target_id, SelectionSource.PLAYBACK
            )
            if prev_selected == absolute_index and prev_id == target_id:
                self.current_index = absolute_index
                self._load_current_editor()
            return

        self.current_index = absolute_index
        try:
            visible_pos = self._visible_source_indices.index(absolute_index)
        except ValueError:
            self._is_syncing_ui = True
            self.table.clearSelection()
            self._load_current_editor()
            self.update_empty_state()
            self._is_syncing_ui = False
            return

        # Translate the filtered-list position into the page-local table row.
        target_page = visible_pos // self.group_size if self.group_size > 0 else 0
        if target_page != self.current_page:
            self.current_page = target_page
            self.render_page()
        row_in_table = visible_pos % self.group_size if self.group_size > 0 else visible_pos
        self._is_syncing_ui = True
        self.table.selectRow(row_in_table)
        item0 = self.table.item(row_in_table, 0)
        if item0 is not None:
            self.table.scrollToItem(item0)
        self._load_current_editor()
        self.update_empty_state()
        self._is_syncing_ui = False

    def _load_current_editor(self):
        if self._is_applying_current_editor:
            return
        if 0 <= self.current_index < len(self.all_segments):
            seg = self.all_segments[self.current_index]
            self.current_editor.setEnabled(True)
            self.current_editor.setTitle(f"Current Subtitle: #{self.current_index + 1}")
            seg_key = (self.current_index, seg.get("id"))
            preserve_cursor = getattr(self, "_loaded_editor_key", None) == seg_key
            self._loaded_editor_key = seg_key
            self.current_editor.set_values(
                seg["start"], 
                seg["end"], 
                seg["text"], 
                original_text=seg.get("original_text", ""),
                preserve_cursor=preserve_cursor,
            )
            main_win = self.window()
            if hasattr(main_win, "inspector_panel") and hasattr(main_win.inspector_panel, "set_current_preset"):
                main_win.inspector_panel.set_current_preset(seg.get("style_preset", "normal"))
            seg_sid = str(seg.get("id") or seg.get("stt") or (self.current_index + 1))
            if getattr(self, "_recovery_segment_id", None) not in (None, seg_sid):
                self.hide_scan_recovery_banner()
            txt = str(seg.get("text", "")).strip()
            has_sub = bool(txt and txt != "[ Chưa có nội dung ]")
            if hasattr(self.current_editor, "btn_scan"):
                self.current_editor.btn_scan.setToolTip(
                    "Nhận diện lại chữ (ASR) đoạn này" if has_sub
                    else "Quét lại mốc thời gian (Timing) đoạn này"
                )

    def _on_current_editor_scan_requested(self):
        if not self.all_segments:
            return
        selected = self.get_selected_or_current_indices()
        if len(selected) > 1:
            self.batch_scan_requested.emit(selected)
            return
        if self.current_index < 0 or self.current_index >= len(self.all_segments):
            return
        seg = self.all_segments[self.current_index]
        seg_id = str(seg.get("id") or seg.get("stt") or (self.current_index + 1))
        seg["id"] = seg_id
        start_ms, end_ms = self._segment_start_end_ms(seg)
        self.segment_scan_requested.emit(seg_id, int(start_ms), int(end_ms))

    def show_scan_recovery_banner(self, segment_id: str, message: str):
        """Show non-blocking diagnostic + quick actions when per-segment scan finds no subtitle."""
        self._recovery_segment_id = str(segment_id)
        if hasattr(self, "lbl_scan_recovery_msg"):
            self.lbl_scan_recovery_msg.setText(f"⚠️ {message}")
        if hasattr(self, "scan_recovery_banner"):
            self.scan_recovery_banner.show()

    def hide_scan_recovery_banner(self):
        self._recovery_segment_id = None
        if hasattr(self, "scan_recovery_banner"):
            self.scan_recovery_banner.hide()

    def _on_force_asr_retry_clicked(self):
        if not self.all_segments or not (0 <= self.current_index < len(self.all_segments)):
            return
        seg = self.all_segments[self.current_index]
        seg_id = str(seg.get("id") or seg.get("stt") or (self.current_index + 1))
        seg["id"] = seg_id
        start_ms, end_ms = self._segment_start_end_ms(seg)
        self.current_editor.chk_boost_audio.setChecked(True)
        self.hide_scan_recovery_banner()
        self.force_asr_scan_requested.emit(seg_id, int(start_ms), int(end_ms))

    def _on_manual_type_recovery_clicked(self):
        self.hide_scan_recovery_banner()
        txt = self.current_editor.text_edit.toPlainText().strip()
        if txt == "[ Chưa có nội dung ]":
            self.current_editor.text_edit.blockSignals(True)
            self.current_editor.text_edit.clear()
            self.current_editor.text_edit.blockSignals(False)
        self.current_editor.text_edit.setFocus()

    def _on_delete_recovery_clicked(self):
        self.hide_scan_recovery_banner()
        self.trigger_delete()

    def _apply_current_editor(self, values=None):
        manager = self._undo_manager()
        if self._is_syncing_ui or self._is_applying_current_editor or self.current_index < 0 or manager is None:
            return
        self._is_applying_current_editor = True
        try:
            if values is None:
                values = {
                    "start": self.inp_start.text(),
                    "end": self.inp_end.text(),
                    "text": self.txt_content.toPlainText(),
                }
            abs_idx = self.current_index
            if not (0 <= abs_idx < len(self.all_segments)):
                return
            segment = self.all_segments[abs_idx]
            try:
                start_ms = self.time_str_to_ms(values["start"])
                end_ms = self.time_str_to_ms(values["end"])
                if start_ms < 0 or end_ms < 0 or start_ms >= end_ms:
                    raise ValueError
            except ValueError:
                self._is_syncing_ui = True
                self.inp_start.setText(self._display_time_value(segment["start"]))
                self.inp_end.setText(self._display_time_value(segment["end"]))
                self._is_syncing_ui = False
                return

            new_start = self._coerce_time_value(segment["start"], values["start"])
            new_end = self._coerce_time_value(segment["end"], values["end"])
            
            # Hard clamp to prevent overlap
            start_ms = self.time_str_to_ms(new_start)
            end_ms = self.time_str_to_ms(new_end)
            
            if abs_idx > 0:
                prev_seg = self.all_segments[abs_idx - 1]
                prev_end_ms = self.time_str_to_ms(prev_seg["end"])
                if start_ms < prev_end_ms:
                    start_ms = prev_end_ms
                    new_start = self.ms_to_time_str(start_ms)
                    
            ripple = getattr(self, "ripple_shift_enabled", True)
            if not ripple and abs_idx < len(self.all_segments) - 1:
                next_seg = self.all_segments[abs_idx + 1]
                next_start_ms = self.time_str_to_ms(next_seg["start"])
                if end_ms > next_start_ms:
                    end_ms = next_start_ms
                    new_end = self.ms_to_time_str(end_ms)
                    
            # Also ensure start < end after clamping
            if start_ms >= end_ms:
                # If invalid, fallback to original
                new_start = segment["start"]
                new_end = segment["end"]

            if new_start != segment["start"] or new_end != segment["end"]:
                changes = self._build_timing_changes(
                    abs_idx,
                    segment["start"],
                    segment["end"],
                    new_start,
                    new_end,
                )
                manager.push(
                    EditTimingCommand(
                        changes,
                        data_provider=self.all_segments,
                    )
                )
                self.live_edit_applied.emit(self.all_segments)
                main_win = self.window()
                if hasattr(main_win, "video_player") and hasattr(main_win.video_player, "refresh_current_subtitle"):
                    main_win.video_player.refresh_current_subtitle()
            if values["text"] != segment["text"]:
                def _on_editor_edit_executed():
                    self.live_edit_applied.emit(self.all_segments)
                    win = self.window()
                    if hasattr(win, "video_player") and hasattr(win.video_player, "refresh_current_subtitle"):
                        win.video_player.refresh_current_subtitle()

                manager.push(
                    EditTextCommand(abs_idx, segment["text"], values["text"], self.all_segments, on_executed=_on_editor_edit_executed,
                                    sync_translation=bool(segment.get("original_text") and (segment.get("translation") or segment.get("translation_status") == "ACCEPTED")))
                )
                self.live_edit_applied.emit(self.all_segments)
                main_win = self.window()
                if hasattr(main_win, "video_player") and hasattr(main_win.video_player, "refresh_current_subtitle"):
                    main_win.video_player.refresh_current_subtitle()
                
            # Emit TM commit
            orig = segment.get("original_text", "").strip()
            if orig and orig != "[Unknown Source]":
                prev_orig = self.all_segments[abs_idx - 1].get("original_text", "") if abs_idx > 0 else ""
                next_orig = self.all_segments[abs_idx + 1].get("original_text", "") if abs_idx < len(self.all_segments) - 1 else ""
                qc_flags = segment.get("metadata", {}).get("qc_flags", [])
                self.commit_segment.emit(orig, values["text"], prev_orig, next_orig, qc_flags)
        finally:
            self._is_applying_current_editor = False

    def _build_timing_changes(self, abs_idx: int, old_start, old_end, new_start, new_end) -> list:
        changes = [{
            "index": abs_idx,
            "old_start": old_start,
            "old_end": old_end,
            "new_start": new_start,
            "new_end": new_end,
        }]

        if not getattr(self, "ripple_shift_enabled", True):
            return changes

        old_end_ms = self.time_str_to_ms(old_end)
        new_end_ms = self.time_str_to_ms(new_end)
        ripple_delta_ms = new_end_ms - old_end_ms

        if ripple_delta_ms == 0:
            return changes

        for i in range(abs_idx + 1, len(self.all_segments)):
            seg = self.all_segments[i]
            cur_s = seg["start"]
            cur_e = seg["end"]
            s_ms = self.time_str_to_ms(cur_s)
            e_ms = self.time_str_to_ms(cur_e)

            shifted_s_ms = max(0, s_ms + ripple_delta_ms)
            shifted_e_ms = max(shifted_s_ms + 50, e_ms + ripple_delta_ms)

            changes.append({
                "index": i,
                "old_start": cur_s,
                "old_end": cur_e,
                "new_start": self._coerce_time_value(cur_s, self.ms_to_time_str(shifted_s_ms)),
                "new_end": self._coerce_time_value(cur_e, self.ms_to_time_str(shifted_e_ms)),
            })

        return changes


    @staticmethod
    def _coerce_time_value(old_value, value):
        if isinstance(old_value, (int, float)) and not isinstance(old_value, bool):
            return time_str_to_ms(value)
        return value

    @staticmethod
    def _display_time_value(value):
        return ms_to_time_str(value) if isinstance(value, (int, float)) else str(value)

    def trigger_delete(self, explicit_indices=None) -> int:
        if not self.all_segments or self.undo_manager is None:
            return 0

        if explicit_indices is not None:
            raw_indices = list(explicit_indices)
        else:
            raw_indices = self._get_selected_source_indices()
            if not raw_indices and self.selection_controller is not None:
                raw_indices = list(getattr(self.selection_controller, "selected_indices", []) or [])
            if not raw_indices and 0 <= self.current_index < len(self.all_segments):
                raw_indices = [self.current_index]

        indices = sorted(
            {
                int(idx)
                for idx in raw_indices
                if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(self.all_segments)
            }
        )
        if not indices:
            return 0

        if self.current_index in indices:
            if hasattr(self, "current_editor") and hasattr(self.current_editor, "_debounce"):
                if self.current_editor._debounce.isActive():
                    self.current_editor._debounce.stop()
            if hasattr(self, "_tm_debounce") and self._tm_debounce.isActive():
                self._tm_debounce.stop()
            self._loaded_editor_key = None

        self.hide_scan_recovery_banner()
        self.undo_manager.push(DeleteCommand(indices, self.all_segments))
        self.render_page()

        if not self.all_segments:
            self.current_index = -1
            self.current_page = 0
            if self.selection_controller is not None:
                self.selection_controller.clear_selection(SelectionSource.EDITOR)
            self.update_empty_state()
        else:
            next_idx = min(indices[0], len(self.all_segments) - 1)
            next_seg = self.all_segments[next_idx]
            if self.selection_controller is not None:
                self.selection_controller.select(
                    next_idx, next_seg.get("id"), SelectionSource.EDITOR
                )
            self._select_segment_ui(next_idx, source=SelectionSource.EDITOR)

        self.live_edit_applied.emit(self.all_segments)
        project_service = getattr(self, "project_service", None)
        if project_service is not None and callable(getattr(project_service, "mark_dirty", None)):
            project_service.mark_dirty()
        return len(indices)

    def _on_split_applied(self, original_id: str, seg1: dict, seg2: dict):
        self.segment_split_applied.emit(original_id, seg1, seg2)

    def _on_split_undone(self, original_id: str, new_id: str, original_seg: dict):
        self.segment_split_undone.emit(original_id, new_id, original_seg)

    def _on_merge_applied(self, id1: str, id2: str, merged_seg: dict):
        self.segments_merge_applied.emit(id1, id2, merged_seg)

    def _on_merge_undone(self, id1: str, seg1: dict, seg2: dict):
        self.segments_merge_undone.emit(id1, seg1, seg2)

    def trigger_merge(self, explicit_indices=None):
        if self.undo_manager is None or not self.all_segments:
            return
        selected = sorted(
            explicit_indices
            if explicit_indices is not None
            else self._get_selected_source_indices()
        )
        if len(selected) < 2 and getattr(self, "selection_controller", None) is not None:
            ctrl_indices = sorted(getattr(self.selection_controller, "selected_indices", []) or [])
            if len(ctrl_indices) >= 2:
                selected = ctrl_indices

        if len(selected) >= 2:
            if selected != list(range(selected[0], selected[-1] + 1)):
                try:
                    from ui.toast import Toast
                    Toast.show_warning(self.window(), "Chỉ có thể gộp các câu phụ đề nằm liền kề nhau!")
                except Exception:
                    pass
                return
            target_start = selected[0]
            merge_count = len(selected)
        else:
            target_start = self.current_index
            merge_count = 2

        if target_start < 0 or target_start + merge_count > len(self.all_segments):
            return

        self.undo_manager.push(
            MergeCommand(
                target_start,
                self.all_segments,
                on_applied=self._on_merge_applied,
                on_undone=self._on_merge_undone,
                count=merge_count,
            )
        )
        if 0 <= target_start < len(self.all_segments):
            self.current_index = target_start
            merged_id = self.all_segments[target_start].get("id")
            if getattr(self, "selection_controller", None) is not None:
                self.selection_controller.select(target_start, merged_id, SelectionSource.EDITOR)
            else:
                self._select_segment_ui(target_start, source=SelectionSource.EDITOR)


    def _on_smart_split_requested(self, split_time_ms: int):
        self.trigger_split(split_time_ms)

    def trigger_split(self, playhead_ms: int):
        if not self.all_segments or self.undo_manager is None:
            return

        def _get_range(seg):
            return self._segment_start_end_ms(seg)

        target_idx = -1
        if 0 <= self.current_index < len(self.all_segments):
            s_ms, e_ms = _get_range(self.all_segments[self.current_index])
            if s_ms <= playhead_ms < e_ms:
                target_idx = self.current_index

        if target_idx == -1:
            for idx, seg in enumerate(self.all_segments):
                s_ms, e_ms = _get_range(seg)
                if s_ms <= playhead_ms < e_ms:
                    target_idx = idx
                    break

        if target_idx == -1:
            return

        start_ms, end_ms = _get_range(self.all_segments[target_idx])
        # shortcut: 200ms boundary guard prevents sub-frame slivers, upgrade to dynamic threshold if fps changes
        if (playhead_ms - start_ms >= 200) and (end_ms - playhead_ms >= 200):
            self.undo_manager.push(
                SplitCommand(
                    target_idx,
                    playhead_ms,
                    self.all_segments,
                    on_applied=self._on_split_applied,
                    on_undone=self._on_split_undone,
                )
            )
            new_idx = target_idx + 1
            if 0 <= new_idx < len(self.all_segments):
                self.current_index = new_idx
                new_seg = self.all_segments[new_idx]
                if getattr(self, "selection_controller", None) and new_seg.get("id"):
                    self.selection_controller.select(new_idx, new_seg.get("id"), SelectionSource.EDITOR)
                if hasattr(self, "render_page"):
                    self.render_page()

    def nudge_selected_segment(self, delta_ms: int, target: str = "both"):
        if self.current_index < 0:
            if hasattr(self, "table") and self.table.currentRow() >= 0:
                self.current_index = self._source_index_for_row(self.table.currentRow())
            elif getattr(self, "selection_controller", None) and self.selection_controller.selected_segment_id:
                sid = self.selection_controller.selected_segment_id
                self.current_index = next((i for i, s in enumerate(self.all_segments) if s.get("id") == sid), -1)

        if self.current_index < 0 or self.current_index >= len(self.all_segments):
            return
        manager = self._undo_manager()
        if manager is None:
            return

        if hasattr(self, "current_editor"):
            self.current_editor.commit_pending_edit()

        abs_idx = self.current_index
        segment = self.all_segments[abs_idx]
        old_start = segment["start"]
        old_end = segment["end"]
        start_ms = self.time_str_to_ms(old_start)
        end_ms = self.time_str_to_ms(old_end)

        # 1. Xác định mốc biên an toàn của câu liền trước và liền sau
        prev_end_ms = 0
        if abs_idx > 0:
            prev_seg = self.all_segments[abs_idx - 1]
            prev_end_ms = self.time_str_to_ms(prev_seg.get("end", 0))

        next_start_ms = float('inf')
        if abs_idx < len(self.all_segments) - 1:
            next_seg = self.all_segments[abs_idx + 1]
            next_start_ms = self.time_str_to_ms(next_seg.get("start", 0))

        # 2. Xử lý từng mốc thời gian có khóa biên an toàn
        if target == "start":
            # Không cho phép lùi mốc đầu vượt quá đuôi của câu trước
            min_allowed = prev_end_ms
            start_ms = max(min_allowed, start_ms + delta_ms)
            # Không cho phép mốc đầu vượt quá đuôi của chính nó
            if start_ms >= end_ms:
                start_ms = max(min_allowed, end_ms - 50)

        elif target == "end":
            # Đuôi câu tối thiểu cách đầu câu 50ms
            end_ms = max(start_ms + 50, end_ms + delta_ms)
            # Nếu Ripple Shift TẮT: Không cho phép vượt quá đầu câu kế tiếp
            if not getattr(self, "ripple_shift_enabled", True) and next_start_ms != float('inf'):
                max_allowed = max(start_ms + 50, next_start_ms)
                end_ms = min(max_allowed, end_ms)

        else:  # "both" (Dịch chuyển cả đoạn)
            shift = delta_ms
            if shift < 0:
                # Lùi: Giới hạn bởi đuôi câu trước
                max_backward = max(0, start_ms - prev_end_ms)
                shift = max(-max_backward, shift)
            elif shift > 0 and not getattr(self, "ripple_shift_enabled", True):
                # Tiến (khi tắt Ripple): Giới hạn bởi đầu câu sau
                if next_start_ms != float('inf'):
                    max_forward = max(0, next_start_ms - end_ms)
                    shift = min(max_forward, shift)
            start_ms += shift
            end_ms += shift

        new_start = self._coerce_time_value(old_start, self.ms_to_time_str(start_ms))
        new_end = self._coerce_time_value(old_end, self.ms_to_time_str(end_ms))

        if new_start != old_start or new_end != old_end:
            changes = self._build_timing_changes(
                abs_idx, old_start, old_end, new_start, new_end
            )
            manager.push(
                EditTimingCommand(
                    changes, data_provider=self.all_segments
                )
            )
            self.current_editor.set_time(start_ms, end_ms)
            self.live_edit_applied.emit(self.all_segments)

    def trigger_add(self, playhead_ms: int, video_duration_ms: int = 0, end_ms: int | None = None, text: str = "") -> int:
        manager = self._undo_manager()
        if manager is None:
            return -1

        start_ms = max(0, int(playhead_ms))

        def _seg_bounds(seg):
            return self._segment_start_end_ms(seg)

        if end_ms is None:
            # Check if start_ms falls inside an existing segment (s_ms <= start_ms < e_ms)
            for seg in self.all_segments:
                s_ms, e_ms = _seg_bounds(seg)
                if s_ms <= start_ms < e_ms:
                    start_ms = e_ms
                    break

            insert_idx = len(self.all_segments)
            for i, seg in enumerate(self.all_segments):
                if _seg_bounds(seg)[0] > start_ms:
                    insert_idx = i
                    break

            target_end = start_ms + 2000
            if video_duration_ms > 0:
                target_end = min(target_end, int(video_duration_ms))
            if insert_idx < len(self.all_segments):
                next_start = _seg_bounds(self.all_segments[insert_idx])[0]
                target_end = min(target_end, next_start)
            end_ms = target_end
        else:
            end_ms = int(end_ms)
            insert_idx = len(self.all_segments)
            for i, seg in enumerate(self.all_segments):
                s_bound = _seg_bounds(seg)[0]
                if s_bound >= end_ms or s_bound > start_ms:
                    insert_idx = i
                    break

        if end_ms <= start_ms:
            return -1

        manager.push(AddCommand(insert_idx, start_ms, end_ms, self.all_segments, text=text))

        if len(self.all_segments) == 0 or isinstance(self.all_segments[0].get("start"), str) or isinstance(self.all_segments[insert_idx].get("start"), int):
            if isinstance(self.all_segments[insert_idx].get("start"), int):
                self.all_segments[insert_idx]["start"] = self.ms_to_time_str(start_ms)
                self.all_segments[insert_idx]["end"] = self.ms_to_time_str(end_ms)
                self.all_segments[insert_idx]["start_ms"] = start_ms
                self.all_segments[insert_idx]["end_ms"] = end_ms

        self.current_index = insert_idx
        self.render_page()
        self._load_current_editor()
        self.live_edit_applied.emit(self.all_segments)
        if getattr(self, "selection_controller", None) and self.all_segments[insert_idx].get("id"):
            self.selection_controller.select(insert_idx, self.all_segments[insert_idx].get("id"), SelectionSource.EDITOR)
        return insert_idx

    def _undo_manager(self):
        if self.undo_manager is not None:
            return self.undo_manager
        window = self.window()
        timeline = getattr(window, "timeline_widget", None)
        manager = getattr(timeline, "undo_manager", None)
        if manager is None:
            controller = getattr(window, "timeline_controller", None)
            manager = getattr(controller, "undo_manager", None)
        return manager

    def _on_send_to_review_clicked(self):
        """Emit a snapshot of selected segment IDs to Subtitle Review without altering Workspace selection."""
        from core.review.preview_range_planner import segment_stable_id

        segs = self.all_segments or ()
        indices: list[int] = []
        ctrl = getattr(self, "selection_controller", None)
        if ctrl is not None:
            ctrl_indices = [
                int(i)
                for i in (getattr(ctrl, "selected_indices", None) or ())
                if 0 <= int(i) < len(segs)
            ]
            if ctrl_indices:
                indices = ctrl_indices
            else:
                selected_set = getattr(ctrl, "selected_ids", set()) or set()
                if selected_set:
                    indices = [
                        i
                        for i, seg in enumerate(segs)
                        if segment_stable_id(seg, i) in selected_set or seg.get("id") in selected_set
                    ]
        if not indices and hasattr(self, "_get_selected_source_indices"):
            indices = self._get_selected_source_indices()
        if not indices and 0 <= self.current_index < len(segs):
            indices = [self.current_index]
        ids = self.resolve_review_ids_for_indices(indices)
        self.send_to_review_requested.emit(ids)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and self.current_index >= 0:
            modifiers = event.modifiers()
            key = event.key()
            if modifiers & Qt.AltModifier:
                if key in (Qt.Key_Up, Qt.Key_Left):
                    self.select_previous()
                    if hasattr(self.current_editor, "text_edit"):
                        self.current_editor.text_edit.setFocus()
                        self.current_editor.text_edit.selectAll()
                    return True
                elif key in (Qt.Key_Down, Qt.Key_Right):
                    self.select_next()
                    if hasattr(self.current_editor, "text_edit"):
                        self.current_editor.text_edit.setFocus()
                        self.current_editor.text_edit.selectAll()
                    return True

            if key in (Qt.Key_Return, Qt.Key_Enter) and modifiers & Qt.ControlModifier:
                self.setFocus()
                return True
            manager = self._undo_manager()
            if manager is not None and key == Qt.Key_Z and modifiers & Qt.ControlModifier:
                (manager.redo if modifiers & Qt.ShiftModifier else manager.undo)()
                return True
            if manager is not None and key == Qt.Key_Y and modifiers & Qt.ControlModifier:
                manager.redo()
                return True
        return super().eventFilter(obj, event)

    def highlight_row_by_stt(self, stt):
        target_idx = -1
        target_id = None
        for i, seg in enumerate(self.all_segments):
            if str(seg.get('stt', i + 1)).strip() == str(stt).strip():
                target_idx = i
                target_id = seg.get("id")
                break

        if target_idx == -1:
            return

        if self.current_index != target_idx and hasattr(self, "current_editor"):
            self.current_editor.commit_pending_edit()

        # 1. Cập nhật current_index và làm mới thanh biên tập trên cùng (Current Subtitle)
        self.current_index = target_idx
        self._load_current_editor()

        # 2. Phát tín hiệu đồng bộ để Timeline Track & Waveform sáng theo câu đang phát
        if getattr(self, "selection_controller", None):
            self.selection_controller.select(
                target_idx, target_id, SelectionSource.PLAYBACK
            )

        try:
            visible_pos = self._visible_source_indices.index(target_idx)
        except ValueError:
            self.table.clearSelection()
            return

        target_page = visible_pos // self.group_size if self.group_size > 0 else 0
        if target_page != self.current_page:
            self.current_page = target_page
            self.render_page()

        row_in_table = visible_pos % self.group_size if self.group_size > 0 else visible_pos
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.selectRow(row_in_table)
        item = self.table.item(row_in_table, self.COL_STT)
        if item:
            self.table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
        self.table.blockSignals(False)

    def clear_highlight(self):
        self.table.clearSelection()

    # ================= LOGIC FILE I/O =================
    def ms_to_time_str(self, ms):
        return ms_to_time_str(ms)

    def time_str_to_ms(self, time_str):
        value = time_str_to_ms(time_str)
        if value < 0:
            raise ValueError("Sai định dạng HH:MM:SS,mmm")
        return value

    def load_srt_file(self, srt_path):
        if not srt_path or not os.path.exists(srt_path):
            return
        media_exts = (
            ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".ts",
            ".m2ts", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a",
        )
        if str(srt_path).lower().endswith(media_exts):
            return
        try:
            if os.path.getsize(srt_path) > 20 * 1024 * 1024:
                return
        except OSError:
            return
        with open(srt_path, "r", encoding="utf-8", errors="ignore") as handle:
            segments = parse_srt_content(handle.read())
        self._load_segments(segments, srt_path)

    def load_canonical_segments(self, segments, srt_path):
        rows = copy.deepcopy(segments)
        for index, row in enumerate(rows, 1):
            row["stt"] = str(index)
            row["start"] = ms_to_time_str(row["start_ms"])
            row["end"] = ms_to_time_str(row["end_ms"])
        self._load_segments(rows, srt_path)

    def upsert_streamed_segment(
        self,
        start_ms: int,
        end_ms: int,
        text: str = "",
        *,
        is_timing: bool = False,
    ) -> int:
        """Live-insert or update one newly generated segment in the editor table immediately."""
        start_ms = max(0, int(start_ms))
        end_ms = max(start_ms + 1, int(end_ms))
        display_text = (
            "[ Chưa có nội dung ]"
            if is_timing or not str(text or "").strip()
            else str(text).strip()
        )
        start_str = ms_to_time_str(start_ms)
        end_str = ms_to_time_str(end_ms)

        target_idx = None
        if not is_timing:
            mid_ms = (start_ms + end_ms) // 2
            for idx, row in enumerate(self.all_segments):
                r_start, r_end = self._segment_start_end_ms(row)
                r_text = str(row.get("text", "") or "").strip()
                is_empty_slot = r_text in {"", "[ Chưa có nội dung ]"}
                if is_empty_slot and (
                    (abs(int(r_start) - start_ms) <= 350 and abs(int(r_end) - end_ms) <= 350)
                    or (int(r_start) <= mid_ms <= int(r_end))
                ):
                    row["text"] = display_text
                    row["original_text"] = display_text
                    row["status"] = "generated"
                    target_idx = idx
                    break

        if target_idx is None:
            for idx, row in enumerate(self.all_segments):
                r_start, r_end = self._segment_start_end_ms(row)
                if abs(int(r_start) - start_ms) <= 120 and abs(int(r_end) - end_ms) <= 120:
                    if not is_timing:
                        row["text"] = display_text
                        row["original_text"] = display_text
                    target_idx = idx
                    break

        if target_idx is None:
            new_row = {
                "id": str(uuid.uuid4()),
                "stt": str(len(self.all_segments) + 1),
                "start": start_str,
                "end": end_str,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "text": display_text,
                "original_text": "" if is_timing else display_text,
                "status": "draft" if is_timing else "generated",
            }
            self.all_segments.append(new_row)
            self.all_segments.sort(key=self._segment_start_end_ms)
            target_idx = self.all_segments.index(new_row)
            for idx, row in enumerate(self.all_segments, 1):
                row["stt"] = str(idx)

        if getattr(self, "group_size", 0) > 0:
            self.current_page = target_idx // self.group_size
        else:
            self.current_page = 0
        self.render_page()
        self.update_draft_progress()
        local_row = self._get_row_by_source_index(target_idx)
        if 0 <= local_row < self.table.rowCount():
            item = self.table.item(local_row, 0)
            if item is not None:
                self.table.scrollToItem(item)
        return target_idx

    def _load_segments(self, segments, srt_path):
        self.all_segments = self._normalize_segments(segments)
        self.srt_path = srt_path
        self.current_page = 0
        self.reset_quality_filter()
        
        if self.undo_manager:
            self.undo_manager.clear()
        if self.selection_controller:
            self.selection_controller.clear_selection(SelectionSource.PROGRAMMATIC)
            
        if not self.auto_resolve_overlaps():
            self.render_page()
            self.update_draft_progress()

    def save_srt(self):
        from PySide6.QtWidgets import QFileDialog
        import os

        if self._has_blocking_validation_errors():
            QMessageBox.critical(
                self,
                "Lỗi Phụ Đề",
                "Phụ đề đang chứa lỗi thời gian nghiêm trọng (❌). Vui lòng sửa trước khi xuất file.",
            )
            return
        
        path = self.srt_path
        if not path or not path.endswith('.srt'):
            base = os.path.splitext(path)[0] if path else "Project"
            default_name = f"{base}.srt"
            path, _ = QFileDialog.getSaveFileName(self, "Xuất file SRT", default_name, "SubRip Subtitle (*.srt)")
            if not path: return None
            
        from core.subtitle.export_service import generate_srt_content
            
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(generate_srt_content(self.all_segments))
                
            self.srt_path = path 
            # [S6-FIX] Cắt ngắn đường dẫn và hiện Toast
            file_name = os.path.basename(path)
            Toast.show_success(self.window(), f"Đã xuất SRT: {file_name}")
            self.srt_saved.emit(self.srt_path)
        except Exception as e:
            Toast.show_error(self.window(), f"Lỗi lưu SRT: {e!s}")

    def save_draft(self, filepath=None, silent=False):
        import json
        import os
        from PySide6.QtWidgets import QFileDialog
        
        explicit_path = bool(filepath)
        path = filepath or self.srt_path
        
        if explicit_path:
            if not path.endswith('.ai-subtitle-draft'):
                base = os.path.splitext(path)[0]
                path = f"{base}.ai-subtitle-draft"
        elif silent:
            if not path:
                path = "Project.ai-subtitle-draft"
            elif not path.endswith('.ai-subtitle-draft'):
                base = os.path.splitext(path)[0]
                path = f"{base}.ai-subtitle-draft"
        else:
            base = os.path.splitext(path)[0] if path else "Project"
            default_name = f"{base}.ai-subtitle-draft"
            path, _ = QFileDialog.getSaveFileName(self, "Lưu Timing Artifact", default_name, "AI Subtitle Draft (*.ai-subtitle-draft)")
            
        if not path: return None
        
        try:
            if not getattr(self, "project_service", None):
                return None
            self.project_service.save_draft(path, self.all_segments)
            if self.undo_manager:
                self.undo_manager.mark_saved()
                
            self.srt_path = path
            
            if not silent:
                file_name = os.path.basename(path)
                Toast.show_success(self.window(), f"Đã bảo lưu Draft: {file_name}")
            return path
        except Exception as e:
            if not silent: 
                Toast.show_error(self.window(), f"Lỗi lưu Draft: {e!s}")
            return None

    def load_draft_file(self, draft_path):
        if not getattr(self, "project_service", None) or not draft_path:
            return
        data = self.project_service.load_draft(draft_path)
        self._load_segments(data.get("segments", []), draft_path)

    def on_row_double_clicked(self, row, column):
        start_item = self.table.item(row, 1)
        end_item = self.table.item(row, 2)
        if start_item and end_item:
            try:
                start_ms = self.time_str_to_ms(start_item.text())
                end_ms = self.time_str_to_ms(end_item.text())
                self.segment_focused.emit(start_ms, end_ms)
            except ValueError:
                pass

    def approve_timing(self):
        if not self.all_segments:
            return
            
        for seg in self.all_segments:
            seg['status'] = 'final'
            
        Toast.show_success(self.window(), "Đã chốt Timing! Sẵn sàng tạo phụ đề.")

    def update_draft_progress(self):
        if not self.all_segments:
            self.next_empty_idx = -1
            return

        self.next_empty_idx = -1
        for i, seg in enumerate(self.all_segments):
            if not seg.get('text', '').strip() or seg.get('status') == 'timing_only':
                self.next_empty_idx = i
                break


    def auto_resolve_overlaps(self):
        if not self.all_segments or self.undo_manager is None:
            return False

        changes = []
        MIN_DURATION_MS = 100
        prev_end_ms = self._segment_start_end_ms(self.all_segments[0])[1]

        for i in range(len(self.all_segments) - 1):
            s2 = self.all_segments[i + 1]
            next_start_ms, next_end_ms = self._segment_start_end_ms(s2)

            if prev_end_ms > next_start_ms and (next_end_ms - prev_end_ms) >= MIN_DURATION_MS:
                new_start_str = self.ms_to_time_str(prev_end_ms)
                changes.append({
                    "index": i + 1,
                    "old_start": s2["start"],
                    "old_end": s2["end"],
                    "new_start": new_start_str,
                    "new_end": s2["end"],
                })
                prev_end_ms = next_end_ms
            else:
                prev_end_ms = next_end_ms

        if changes:
            from ui.toast import Toast
            self.undo_manager.push(EditTimingCommand(changes, data_provider=self.all_segments))
            Toast.show_info(self.window(), f"⚡ Đã tự động sửa {len(changes)} chồng lấn.\n(Nhấn Ctrl+Z để Hoàn tác)")
            return True

        return False

    def check_overlaps(self):
        overlaps = 0
        self.overlap_pairs = []
        for i in range(len(self.all_segments) - 1):
            s1 = self.all_segments[i]
            s2 = self.all_segments[i + 1]
            end_ms = self._segment_start_end_ms(s1)[1]
            next_start_ms = self._segment_start_end_ms(s2)[0]
            if end_ms > next_start_ms:
                overlaps += 1
                self.overlap_pairs.append(i)
                
        if overlaps > 0:
            self.fix_overlap_btn.setText(f"Chồng lấn ({overlaps})")
            self.fix_overlap_btn.setEnabled(True)
            self.fix_overlap_btn.setVisible(True)
        else:
            self.fix_overlap_btn.setText("Chồng lấn ▾")
            self.fix_overlap_btn.setEnabled(False)
            self.fix_overlap_btn.setVisible(False)

    def fix_overlaps(self, mode="keep_prev", all_overlaps=False):
        if not self.overlap_pairs or self.undo_manager is None:
            return
            
        targets = self.overlap_pairs if all_overlaps else [self.overlap_pairs[0]]
        if not all_overlaps and self.current_index in self.overlap_pairs:
            targets = [self.current_index]
            
        changes = []
        for i in targets:
            s1 = self.all_segments[i]
            s2 = self.all_segments[i + 1]
            end_ms = self.time_str_to_ms(s1["end"])
            next_start_ms = self.time_str_to_ms(s2["start"])
            
            if end_ms <= next_start_ms:
                continue
                
            if mode == "keep_prev":
                new_next_start_ms = end_ms
                next_end_ms = self.time_str_to_ms(s2["end"])
                if new_next_start_ms > next_end_ms - 100:
                    new_next_start_ms = next_end_ms - 100
                changes.append({
                    "index": i + 1,
                    "old_start": s2["start"],
                    "old_end": s2["end"],
                    "new_start": self.ms_to_time_str(new_next_start_ms),
                    "new_end": s2["end"],
                })
            else:
                new_end_ms = next_start_ms
                start_ms = self.time_str_to_ms(s1["start"])
                if new_end_ms < start_ms + 100:
                    new_end_ms = start_ms + 100
                changes.append({
                    "index": i,
                    "old_start": s1["start"],
                    "old_end": s1["end"],
                    "new_start": s1["start"],
                    "new_end": self.ms_to_time_str(new_end_ms),
                })
                
        if changes:
            self.undo_manager.push(EditTimingCommand(changes, data_provider=self.all_segments))
            self.render_page()
            
