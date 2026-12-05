from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.timing_sync import _ms_to_srt_str
from ui.theme import Theme


def _parse_time_input_ms(text: str) -> int | None:
    raw = str(text or "").strip().replace(".", ",")
    if not raw:
        return None
    ms = SubtitleValidator._to_ms(raw)
    if ms is not None:
        return ms
    # Support MM:SS,mmm or MM:SS or seconds
    parts = raw.split(":")
    try:
        if len(parts) == 2:
            mins = int(parts[0])
            sec_parts = parts[1].split(",")
            secs = int(sec_parts[0])
            millis = int(sec_parts[1].ljust(3, "0")[:3]) if len(sec_parts) > 1 else 0
            if 0 <= mins and 0 <= secs < 60:
                return (mins * 60 + secs) * 1000 + millis
        elif len(parts) == 1:
            val = float(raw.replace(",", "."))
            if val >= 0:
                return int(round(val * 1000))
    except ValueError:
        return None
    return None


class _SignedShiftSpinBox(QSpinBox):
    """QSpinBox allowing intuitive `-` and `+` entry even when cursor follows `0`."""

    plusPressed = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Minus:
            le = self.lineEdit()
            if le is not None:
                clean = self.cleanText().strip()
                all_selected = le.hasSelectedText() and le.selectedText().strip() in (clean, le.text().strip())
                if clean in ("", "0") or all_selected:
                    le.setText("-" + self.suffix())
                    le.setCursorPosition(1)
                    event.accept()
                    return
                if not clean.startswith("-") and le.cursorPosition() > 0:
                    self.setValue(-abs(self.value()))
                    event.accept()
                    return
        elif event.key() == Qt.Key_Plus:
            if self.value() < 0:
                self.setValue(abs(self.value()))
            self.plusPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class TimingSyncDialog(QDialog):
    """Unified Obsidian dialog for Bulk Shift / Ripple-to-Playhead, 2-Point Sync, and Auto-Snap to Speech/VAD."""

    def __init__(
        self,
        *,
        segments: list[dict],
        selected_indices: list[int],
        playhead_ms: int = 0,
        has_waveform: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self._segments = list(segments or [])
        self._selected_indices = sorted({i for i in (selected_indices or []) if 0 <= i < len(self._segments)})
        self._playhead_ms = max(0, int(playhead_ms or 0))
        self._has_waveform = bool(has_waveform)
        self.result_payload: dict | None = None

        self.setWindowTitle("Đồng bộ Timing")
        self.setMinimumWidth(480)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_shift_tab(), "Dịch mốc & Ripple")
        self.tabs.addTab(self._build_two_point_tab(), "2-Point Sync (FPS)")
        self.tabs.addTab(self._build_snap_vad_tab(), "Snap Sóng âm / VAD")
        root.addWidget(self.tabs)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch()

        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.setProperty("variant", "secondary")
        self.btn_cancel.setMinimumHeight(34)
        self.btn_cancel.setMinimumWidth(92)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_apply = QPushButton("Áp dụng")
        self.btn_apply.setProperty("variant", "primary")
        self.btn_apply.setMinimumHeight(34)
        self.btn_apply.setMinimumWidth(110)
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self._on_apply)

        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_apply)
        root.addLayout(btn_row)

        self._update_shift_preview()
        self._update_two_point_preview()

    def _seg_start_ms(self, idx: int) -> int:
        if not (0 <= idx < len(self._segments)):
            return 0
        seg = self._segments[idx]
        if seg.get("start_ms") is not None:
            return int(seg["start_ms"])
        raw_start = seg.get("start")
        if isinstance(raw_start, (int, float)) and not isinstance(raw_start, bool):
            return int(raw_start)
        if isinstance(raw_start, str) and raw_start.strip().isdigit():
            return int(raw_start.strip())
        return int(SubtitleValidator._to_ms(raw_start) or 0)

    def _seg_stt_number(self, idx: int) -> int:
        if 0 <= idx < len(self._segments):
            raw = str(self._segments[idx].get("stt", idx + 1) or (idx + 1)).strip()
            try:
                return max(1, int(raw))
            except (TypeError, ValueError):
                pass
        return idx + 1

    def _format_selected_scope_detail(self) -> tuple[str, str]:
        """Return `(compact_text, full_text)` describing count and #STT ranges of selected_indices."""
        if not self._selected_indices:
            return ("0 câu", "")
        stts = [self._seg_stt_number(i) for i in self._selected_indices]
        runs: list[tuple[int, int]] = []
        run_s = run_e = stts[0]
        for s in stts[1:]:
            if s == run_e + 1:
                run_e = s
            else:
                runs.append((run_s, run_e))
                run_s = run_e = s
        runs.append((run_s, run_e))
        parts = [f"#{a}–#{b}" if b > a else f"#{a}" for a, b in runs]
        full_desc = f"{len(stts)} câu: " + ", ".join(parts)
        if len(parts) > 4:
            compact_desc = f"{len(stts)} câu: " + ", ".join(parts[:3]) + f", … (+{len(parts) - 3} nhóm)"
        else:
            compact_desc = full_desc
        return compact_desc, full_desc

    def _build_shift_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        self._syncing_shift_ui = False

        form = QFormLayout()
        form.setSpacing(8)

        dir_btn_style = (
            f"QPushButton {{ background: {Theme.SURFACE_ELEVATED}; color: {Theme.TEXT_SECONDARY}; "
            f"border: 1px solid {Theme.BORDER}; border-radius: 6px; padding: 0 10px; font-weight: 600; }}"
            f"QPushButton:hover {{ border-color: {Theme.ACCENT}; color: {Theme.TEXT_PRIMARY}; }}"
        )
        self.btn_shift_early = QPushButton("Kéo sớm (-)")
        self.btn_shift_early.setObjectName("btn_shift_early")
        self.btn_shift_early.setCheckable(True)
        self.btn_shift_early.setMinimumHeight(32)
        self.btn_shift_early.setToolTip("Giảm mốc thời gian (dịch phụ đề xuất hiện sớm hơn)")
        self.btn_shift_early.setStyleSheet(
            dir_btn_style
            + f"QPushButton:checked {{ background: rgba(56, 189, 248, 0.20); color: {Theme.ACCENT}; border-color: {Theme.ACCENT}; }}"
        )

        self.btn_shift_late = QPushButton("Đẩy trễ (+)")
        self.btn_shift_late.setObjectName("btn_shift_late")
        self.btn_shift_late.setCheckable(True)
        self.btn_shift_late.setChecked(True)
        self.btn_shift_late.setMinimumHeight(32)
        self.btn_shift_late.setToolTip("Tăng mốc thời gian (dịch phụ đề xuất hiện muộn hơn)")
        self.btn_shift_late.setStyleSheet(
            dir_btn_style
            + f"QPushButton:checked {{ background: rgba(74, 222, 128, 0.18); color: {Theme.SUCCESS}; border-color: {Theme.SUCCESS}; }}"
        )

        self._shift_dir_group = QButtonGroup(self)
        self._shift_dir_group.setExclusive(True)
        self._shift_dir_group.addButton(self.btn_shift_early)
        self._shift_dir_group.addButton(self.btn_shift_late)

        self.spin_shift_ms = _SignedShiftSpinBox()
        self.spin_shift_ms.setObjectName("spin_shift_ms")
        self.spin_shift_ms.setRange(-3_600_000, 3_600_000)
        self.spin_shift_ms.setSingleStep(100)
        self.spin_shift_ms.setSuffix(" ms")
        self.spin_shift_ms.setFixedHeight(32)

        offset_row = QHBoxLayout()
        offset_row.setSpacing(6)
        offset_row.addWidget(self.btn_shift_early)
        offset_row.addWidget(self.btn_shift_late)
        offset_row.addWidget(self.spin_shift_ms, stretch=1)
        form.addRow("Độ lệch (+ trễ / - sớm):", offset_row)

        self.lbl_shift_preview = QLabel("")
        self.lbl_shift_preview.setObjectName("lbl_shift_preview")
        self.lbl_shift_preview.setWordWrap(True)
        self.lbl_shift_preview.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px;")
        form.addRow("", self.lbl_shift_preview)

        self.cmb_shift_scope = QComboBox()
        self.cmb_shift_scope.setFixedHeight(32)
        self.cmb_shift_scope.addItem(f"Toàn bộ ({len(self._segments)} câu)", "all")
        anchor = self._selected_indices[0] if self._selected_indices else 0
        self.cmb_shift_scope.addItem(
            f"Từ câu #{self._seg_stt_number(anchor)} về cuối ({max(0, len(self._segments) - anchor)} câu · Ripple)",
            "from_selected",
        )
        if self._selected_indices:
            compact_desc, full_desc = self._format_selected_scope_detail()
            self.cmb_shift_scope.addItem(
                f"Chỉ các câu đang chọn ({compact_desc})",
                "selected",
            )
            self.cmb_shift_scope.setToolTip(f"Phạm vi đang chọn: {full_desc}")
        form.addRow("Phạm vi áp dụng:", self.cmb_shift_scope)
        layout.addLayout(form)

        self._shift_dir_group.buttonToggled.connect(self._on_shift_direction_toggled)
        self.spin_shift_ms.valueChanged.connect(self._on_shift_value_changed)
        if self.spin_shift_ms.lineEdit() is not None:
            self.spin_shift_ms.lineEdit().textChanged.connect(self._on_shift_text_changed)
        self.spin_shift_ms.plusPressed.connect(self._on_shift_plus_pressed)
        self.cmb_shift_scope.currentIndexChanged.connect(lambda _: self._update_shift_preview())

        self.btn_fill_playhead_delta = QPushButton(
            f"Lấy độ lệch từ câu #{self._seg_stt_number(anchor)} → Kim Playhead ({_ms_to_srt_str(self._playhead_ms)})"
        )
        self.btn_fill_playhead_delta.setProperty("variant", "secondary")
        self.btn_fill_playhead_delta.setMinimumHeight(32)
        self.btn_fill_playhead_delta.setEnabled(bool(self._segments))
        self.btn_fill_playhead_delta.clicked.connect(self._fill_delta_from_playhead)
        layout.addWidget(self.btn_fill_playhead_delta)

        tip = QLabel("Mẹo nhanh: ngoài Timeline có thể bấm Ctrl+Shift+J để dịch dây chuyền câu đang chọn và các câu sau tới đúng vị trí Kim Playhead.")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(tip)
        layout.addStretch()
        return page

    def current_shift_delta_ms(self) -> int:
        val = int(self.spin_shift_ms.value())
        if val == 0:
            return 0
        if val < 0:
            return val
        return -val if self.btn_shift_early.isChecked() else val

    def _on_shift_direction_toggled(self, btn, checked: bool) -> None:
        if self._syncing_shift_ui or not checked:
            return
        self._syncing_shift_ui = True
        try:
            if btn is self.btn_shift_late and self.spin_shift_ms.value() < 0:
                self.spin_shift_ms.setValue(abs(self.spin_shift_ms.value()))
        finally:
            self._syncing_shift_ui = False
        self._update_shift_preview()

    def _on_shift_value_changed(self, value: int) -> None:
        if self._syncing_shift_ui:
            return
        self._syncing_shift_ui = True
        try:
            if int(value) < 0:
                self.btn_shift_early.setChecked(True)
        finally:
            self._syncing_shift_ui = False
        self._update_shift_preview()

    def _on_shift_text_changed(self, text: str) -> None:
        if self._syncing_shift_ui:
            return
        stripped = str(text or "").lstrip()
        self._syncing_shift_ui = True
        try:
            if stripped.startswith("-"):
                self.btn_shift_early.setChecked(True)
            elif stripped.startswith("+"):
                self.btn_shift_late.setChecked(True)
        finally:
            self._syncing_shift_ui = False
        self._update_shift_preview()

    def _on_shift_plus_pressed(self) -> None:
        self._syncing_shift_ui = True
        try:
            self.btn_shift_late.setChecked(True)
            if self.spin_shift_ms.value() < 0:
                self.spin_shift_ms.setValue(abs(self.spin_shift_ms.value()))
        finally:
            self._syncing_shift_ui = False
        self._update_shift_preview()

    def _update_shift_preview(self) -> None:
        if not self._segments:
            self.lbl_shift_preview.setText("Chưa có câu phụ đề để xem trước.")
            self.lbl_shift_preview.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px;")
            return
        delta = self.current_shift_delta_ms()
        if delta == 0:
            self.lbl_shift_preview.setText("Không đổi mốc thời gian (0 ms)")
            self.lbl_shift_preview.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px;")
            return
        anchor = self._selected_indices[0] if self._selected_indices else 0
        stt = self._seg_stt_number(anchor)
        orig_ms = self._seg_start_ms(anchor)
        new_ms = max(0, orig_ms + delta)
        fmt_abs = f"{abs(delta):,}".replace(",", ".")
        verb = "giảm" if delta < 0 else "tăng"
        clamped_note = " · kẹp ≥ 0" if (orig_ms + delta) < 0 else ""
        self.lbl_shift_preview.setText(
            f"Xem trước câu #{stt}: {_ms_to_srt_str(orig_ms)} → {_ms_to_srt_str(new_ms)} ({verb} {fmt_abs} ms{clamped_note})"
        )
        color = Theme.ACCENT if delta < 0 else Theme.SUCCESS
        self.lbl_shift_preview.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600;")

    def _fill_delta_from_playhead(self):
        anchor = self._selected_indices[0] if self._selected_indices else 0
        if not (0 <= anchor < len(self._segments)):
            return
        delta = int(round(self._playhead_ms - self._seg_start_ms(anchor)))
        self._syncing_shift_ui = True
        try:
            if delta < 0:
                self.btn_shift_early.setChecked(True)
            else:
                self.btn_shift_late.setChecked(True)
            self.spin_shift_ms.setValue(delta)
            idx = self.cmb_shift_scope.findData("from_selected")
            if idx >= 0:
                self.cmb_shift_scope.setCurrentIndex(idx)
        finally:
            self._syncing_shift_ui = False
        self._update_shift_preview()

    def _build_two_point_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        n = max(1, len(self._segments))
        form = QFormLayout()
        form.setSpacing(8)

        # Anchor 1
        row1 = QHBoxLayout()
        self.spin_anchor1_idx = QSpinBox()
        self.spin_anchor1_idx.setRange(1, n)
        self.spin_anchor1_idx.setPrefix("Câu #")
        self.spin_anchor1_idx.setValue(1)
        self.spin_anchor1_idx.setFixedHeight(32)
        self.txt_anchor1_target = QLineEdit(_ms_to_srt_str(self._seg_start_ms(0)))
        self.txt_anchor1_target.setFixedHeight(32)
        btn_ph1 = QPushButton("Lấy Kim")
        btn_ph1.setProperty("variant", "secondary")
        btn_ph1.setFixedHeight(32)
        btn_ph1.clicked.connect(lambda: self.txt_anchor1_target.setText(_ms_to_srt_str(self._playhead_ms)))
        row1.addWidget(self.spin_anchor1_idx)
        row1.addWidget(self.txt_anchor1_target, stretch=1)
        row1.addWidget(btn_ph1)
        form.addRow("Mốc đầu:", row1)

        # Anchor 2
        row2 = QHBoxLayout()
        self.spin_anchor2_idx = QSpinBox()
        self.spin_anchor2_idx.setRange(1, n)
        self.spin_anchor2_idx.setPrefix("Câu #")
        self.spin_anchor2_idx.setValue(n)
        self.spin_anchor2_idx.setFixedHeight(32)
        self.txt_anchor2_target = QLineEdit(_ms_to_srt_str(self._seg_start_ms(n - 1)))
        self.txt_anchor2_target.setFixedHeight(32)
        btn_ph2 = QPushButton("Lấy Kim")
        btn_ph2.setProperty("variant", "secondary")
        btn_ph2.setFixedHeight(32)
        btn_ph2.clicked.connect(lambda: self.txt_anchor2_target.setText(_ms_to_srt_str(self._playhead_ms)))
        row2.addWidget(self.spin_anchor2_idx)
        row2.addWidget(self.txt_anchor2_target, stretch=1)
        row2.addWidget(btn_ph2)
        form.addRow("Mốc cuối:", row2)

        layout.addLayout(form)

        self.lbl_two_point_preview = QLabel("")
        self.lbl_two_point_preview.setWordWrap(True)
        self.lbl_two_point_preview.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-size: 11px;")
        layout.addWidget(self.lbl_two_point_preview)

        self.spin_anchor1_idx.valueChanged.connect(
            lambda v: self.txt_anchor1_target.setText(_ms_to_srt_str(self._seg_start_ms(v - 1)))
        )
        self.spin_anchor2_idx.valueChanged.connect(
            lambda v: self.txt_anchor2_target.setText(_ms_to_srt_str(self._seg_start_ms(v - 1)))
        )
        self.txt_anchor1_target.textChanged.connect(lambda _: self._update_two_point_preview())
        self.txt_anchor2_target.textChanged.connect(lambda _: self._update_two_point_preview())
        layout.addStretch()
        return page

    def _update_two_point_preview(self):
        if len(self._segments) < 2:
            self.lbl_two_point_preview.setText("Cần ít nhất 2 câu phụ đề để dùng 2-Point Sync.")
            return
        i1 = self.spin_anchor1_idx.value() - 1
        i2 = self.spin_anchor2_idx.value() - 1
        t1 = _parse_time_input_ms(self.txt_anchor1_target.text())
        t2 = _parse_time_input_ms(self.txt_anchor2_target.text())
        o1 = self._seg_start_ms(i1)
        o2 = self._seg_start_ms(i2)
        if i1 == i2 or o2 <= o1 or t1 is None or t2 is None or t2 <= t1:
            self.lbl_two_point_preview.setText("Nhập mốc đầu < mốc cuối (định dạng HH:MM:SS,mmm hoặc MM:SS).")
            return
        scale = (t2 - t1) / float(o2 - o1)
        self.lbl_two_point_preview.setText(
            f"Gốc: #{i1 + 1} ({_ms_to_srt_str(o1)}) → #{i2 + 1} ({_ms_to_srt_str(o2)}) · "
            f"Tỷ lệ co giãn: {scale * 100:.3f}% (đầu {t1 - o1:+d}ms, cuối {t2 - o2:+d}ms)"
        )

    def _build_snap_vad_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.cmb_snap_scope = QComboBox()
        self.cmb_snap_scope.setFixedHeight(32)
        if self._selected_indices:
            compact_desc, full_desc = self._format_selected_scope_detail()
            self.cmb_snap_scope.addItem(
                f"Các câu đang chọn ({compact_desc})",
                "selected",
            )
            self.cmb_snap_scope.setToolTip(f"Phạm vi đang chọn: {full_desc}")
        self.cmb_snap_scope.addItem(f"Toàn bộ ({len(self._segments)} câu)", "all")
        form.addRow("Phạm vi:", self.cmb_snap_scope)

        self.spin_snap_max_ms = QSpinBox()
        self.spin_snap_max_ms.setRange(50, 1000)
        self.spin_snap_max_ms.setSingleStep(50)
        self.spin_snap_max_ms.setValue(400)
        self.spin_snap_max_ms.setSuffix(" ms")
        self.spin_snap_max_ms.setFixedHeight(32)
        form.addRow("Biên dịch tối đa (±):", self.spin_snap_max_ms)

        self.spin_snap_min_gap = QSpinBox()
        self.spin_snap_min_gap.setRange(0, 200)
        self.spin_snap_min_gap.setSingleStep(10)
        self.spin_snap_min_gap.setValue(20)
        self.spin_snap_min_gap.setSuffix(" ms")
        self.spin_snap_min_gap.setFixedHeight(32)
        form.addRow("Khoảng trống an toàn:", self.spin_snap_min_gap)

        layout.addLayout(form)

        status_text = (
            "Sẵn sàng khớp mép Start/End vào cụm sóng âm thực tế (không tạo chồng lấn)."
            if self._has_waveform
            else "Chưa có dữ liệu sóng âm — hãy mở video và đợi Waveform tải xong."
        )
        lbl = QLabel(status_text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(
            f"color: {Theme.TEXT_MUTED if self._has_waveform else Theme.WARNING}; font-size: 11px;"
        )
        layout.addWidget(lbl)
        layout.addStretch()
        return page

    def _on_apply(self):
        tab_idx = self.tabs.currentIndex()
        if tab_idx == 0:
            self.spin_shift_ms.interpretText()
            self.result_payload = {
                "mode": "shift",
                "delta_ms": self.current_shift_delta_ms(),
                "scope": self.cmb_shift_scope.currentData(),
                "anchor_index": self._selected_indices[0] if self._selected_indices else 0,
                "selected_indices": list(self._selected_indices),
            }
            self.accept()
        elif tab_idx == 1:
            t1 = _parse_time_input_ms(self.txt_anchor1_target.text())
            t2 = _parse_time_input_ms(self.txt_anchor2_target.text())
            if t1 is None or t2 is None:
                self.lbl_two_point_preview.setText("Định dạng thời gian không hợp lệ.")
                return
            self.result_payload = {
                "mode": "two_point",
                "idx1": self.spin_anchor1_idx.value() - 1,
                "target1_ms": t1,
                "idx2": self.spin_anchor2_idx.value() - 1,
                "target2_ms": t2,
            }
            self.accept()
        else:
            self.result_payload = {
                "mode": "snap_vad",
                "scope": self.cmb_snap_scope.currentData(),
                "selected_indices": list(self._selected_indices),
                "max_shift_ms": int(self.spin_snap_max_ms.value()),
                "min_gap_ms": int(self.spin_snap_min_gap.value()),
            }
            self.accept()


class SrtDropModeDialog(QDialog):
    """Choose how to import a dropped external .srt when unmatched or missing-in-range cues exist."""

    def __init__(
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
        default_start_row: int = 1,
        apply_timing: bool = False,
        auto_cleanup: bool | None = None,
        cleanup_delay_sec: int = 20,
        cleanup_file_count: int = 0,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Chọn chế độ nạp file SRT")
        self.setMinimumWidth(520)
        self.setMaximumWidth(680)
        self.setModal(True)
        self._missing_in_range_count = max(0, int(missing_in_range_count or 0))
        labels_list = list(missing_labels or [])
        labels_str = ", ".join(labels_list)
        if len(labels_list) > 4:
            short_str = ", ".join(labels_list[:4]) + f" … (+{len(labels_list) - 4} câu)"
        else:
            short_str = labels_str

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        range_tag = ""
        if range_end_ms > range_start_ms:
            range_tag = (
                f" · vùng <b>{self._format_hms(range_start_ms)} → "
                f"{self._format_hms(range_end_ms)}</b>"
            )
        summary_html = (
            f"File SRT có <b>{total_cues}</b> câu "
            f"(<b>{matched_count}</b> khớp mốc, <b>{unmatched_count}</b> lệch/mới){range_tag} · "
            f"dự án hiện có <b>{existing_count}</b> câu."
        )
        if self._missing_in_range_count > 0:
            detail_tag = f" (<b>{html.escape(short_str)}</b>)" if short_str else ""
            summary_html += (
                f"<br>Phát hiện <b>{self._missing_in_range_count}</b> câu cũ{detail_tag} "
                "nằm trong vùng SRT nhưng không có trong file."
            )
        summary = QLabel(summary_html)
        summary.setWordWrap(True)
        summary.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-size: 12px;")
        if len(labels_list) > 4 and labels_str:
            summary.setToolTip(f"Danh sách đầy đủ ({len(labels_list)} câu):\n{labels_str}")
        layout.addWidget(summary)

        self._group = QButtonGroup(self)
        self.rb_merge = QRadioButton(
            "Gộp thông minh (Khớp câu theo sóng/mốc thời gian + tạo timing mới cho câu chưa có)"
        )
        self.rb_replace = QRadioButton(
            f"Thay thế toàn bộ ({existing_count} câu hiện tại bằng {total_cues} câu từ file SRT)"
        )
        self.rb_text_only = QRadioButton("Chỉ nạp lời theo thứ tự STT (giữ nguyên 100% timing hiện có)")
        self.rb_merge.setChecked(True)
        for rb in (self.rb_merge, self.rb_replace, self.rb_text_only):
            self._group.addButton(rb)

        layout.addWidget(self.rb_merge)

        self.chk_apply_timing = QCheckBox("Cập nhật cả Timing cho các câu đã khớp mốc")
        self.chk_apply_timing.setChecked(bool(apply_timing))
        self.chk_apply_timing.setStyleSheet(
            f"margin-left: 22px; color: {Theme.TEXT_PRIMARY}; font-size: 12px;"
        )
        self.chk_apply_timing.setToolTip(
            "Khi bật, các câu khớp mốc sẽ cập nhật cả Start/End mới từ file SRT. "
            "Khi tắt, chỉ cập nhật nội dung lời và giữ nguyên mốc cũ."
        )
        layout.addWidget(self.chk_apply_timing)

        self.chk_prune_missing = QCheckBox()
        if self._missing_in_range_count > 0:
            self.chk_prune_missing.setChecked(True)
            detail_tag = f": {short_str}" if short_str else ""
            self.chk_prune_missing.setText(
                f"Xóa {self._missing_in_range_count} câu thừa không có trong file SRT{detail_tag}"
            )
            self.chk_prune_missing.setStyleSheet(
                f"margin-left: 22px; color: {Theme.WARNING}; font-size: 12px;"
            )
            if labels_str:
                self.chk_prune_missing.setToolTip(f"Danh sách đầy đủ:\n{labels_str}")
        else:
            self.chk_prune_missing.setChecked(False)
            self.chk_prune_missing.hide()
        layout.addWidget(self.chk_prune_missing)

        layout.addWidget(self.rb_replace)
        layout.addWidget(self.rb_text_only)

        start_row = QHBoxLayout()
        start_row.setContentsMargins(24, 0, 0, 0)
        lbl_start = QLabel("Bắt đầu thay lời từ câu:")
        lbl_start.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 12px;")
        self.spin_text_only_start = QSpinBox()
        self.spin_text_only_start.setRange(1, max(1, existing_count))
        self.spin_text_only_start.setValue(max(1, min(default_start_row, max(1, existing_count))))
        self.spin_text_only_start.setPrefix("#")
        self.spin_text_only_start.setMinimumWidth(120)
        self.spin_text_only_start.setFixedHeight(30)
        self.spin_text_only_start.setEnabled(False)

        self.rb_merge.toggled.connect(self.chk_apply_timing.setEnabled)
        self.rb_merge.toggled.connect(self.chk_prune_missing.setEnabled)
        self.rb_text_only.toggled.connect(self.spin_text_only_start.setEnabled)

        start_row.addWidget(lbl_start)
        start_row.addWidget(self.spin_text_only_start)
        start_row.addStretch()
        layout.addLayout(start_row)

        self.cleanup_row_widget = QWidget()
        cleanup_row = QHBoxLayout(self.cleanup_row_widget)
        cleanup_row.setContentsMargins(0, 4, 0, 0)
        cleanup_row.setSpacing(8)
        cleanup_label = (
            f"Tự chuyển {int(cleanup_file_count)} file đợt này (SRT + Audio) vào Thùng rác sau"
            if int(cleanup_file_count or 0) > 0
            else "Tự chuyển SRT + Audio cùng đợt vào Thùng rác sau"
        )
        self.chk_auto_cleanup = QCheckBox(cleanup_label)
        self.chk_auto_cleanup.setObjectName("chk_dialog_auto_cleanup")
        self.chk_auto_cleanup.setChecked(bool(auto_cleanup))
        self.chk_auto_cleanup.setStyleSheet(f"color: {Theme.TEXT_PRIMARY}; font-size: 12px;")
        self.spin_cleanup_delay_sec = QSpinBox()
        self.spin_cleanup_delay_sec.setObjectName("spin_dialog_cleanup_delay_sec")
        self.spin_cleanup_delay_sec.setRange(5, 60)
        try:
            resolved_delay = max(5, min(60, int(cleanup_delay_sec or 20)))
        except (TypeError, ValueError):
            resolved_delay = 20
        self.spin_cleanup_delay_sec.setValue(resolved_delay)
        self.spin_cleanup_delay_sec.setSuffix("s")
        self.spin_cleanup_delay_sec.setFixedWidth(120)
        self.spin_cleanup_delay_sec.setFixedHeight(32)
        self.spin_cleanup_delay_sec.setEnabled(bool(auto_cleanup))
        self.chk_auto_cleanup.toggled.connect(self.spin_cleanup_delay_sec.setEnabled)
        cleanup_row.addWidget(self.chk_auto_cleanup)
        cleanup_row.addWidget(self.spin_cleanup_delay_sec)
        cleanup_row.addStretch()
        layout.addWidget(self.cleanup_row_widget)
        if auto_cleanup is None:
            self.cleanup_row_widget.hide()

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch()
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.setProperty("variant", "secondary")
        self.btn_cancel.setMinimumHeight(34)
        self.btn_cancel.setMinimumWidth(92)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_ok = QPushButton("Áp dụng")
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setMinimumHeight(34)
        self.btn_ok.setMinimumWidth(104)
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)

        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_ok)
        layout.addLayout(btns)

    @staticmethod
    def _format_hms(ms: int) -> str:
        total_sec = max(0, int(ms) // 1000)
        h = total_sec // 3600
        m = (total_sec % 3600) // 60
        s = total_sec % 60
        return f"{h:02d}:{m:02d}:{s:02d}"

    def get_apply_timing(self) -> bool:
        return bool(self.chk_apply_timing.isChecked())

    def get_auto_cleanup(self) -> bool:
        return bool(self.chk_auto_cleanup.isChecked())

    def get_cleanup_delay_sec(self) -> int:
        return int(self.spin_cleanup_delay_sec.value())

    def get_choice(self) -> tuple[str, int, bool]:
        if self.rb_replace.isChecked():
            return "replace", 0, False
        if self.rb_text_only.isChecked():
            return "text_only", max(0, self.spin_text_only_start.value() - 1), False
        return "merge", 0, bool(self.chk_prune_missing.isChecked())
