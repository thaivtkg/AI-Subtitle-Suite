"""Unified compact dialog for exporting segment audio (WAV/MP3, split/merge) + optional combined SRT."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from core.media.segment_audio_exporter import DEFAULT_EDGE_FADE_MS, DEFAULT_MERGE_GAP_MS
from ui.theme import Theme


class SegmentAudioExportDialog(QDialog):
    """Single Obsidian Pro DAW dialog replacing multi-popup audio export prompts."""

    def __init__(
        self,
        segment_count: int,
        *,
        filter_mode_label: str = "âm thanh gốc",
        default_include_srt: bool = True,
        default_merge: bool = False,
        title: str = "Xuất Audio & Subtitle",
        srt_checkbox_label: str = "Xuất kèm 1 file Subtitle tổng hợp (.srt, giữ mốc gốc)",
        show_srt_option: bool = True,
        show_gap_option: bool | None = None,
        summary_text: str | None = None,
        merge_mode_label: str = "Gộp thành 1 file theo STT",
        parent=None,
    ):
        super().__init__(parent)
        self._segment_count = max(1, int(segment_count))
        self._show_srt_option = bool(show_srt_option)
        self._show_gap_option = bool(show_srt_option) if show_gap_option is None else bool(show_gap_option)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {Theme.SURFACE};
                color: {Theme.TEXT_PRIMARY};
            }}
            QLabel {{
                color: {Theme.TEXT_PRIMARY};
                background: transparent;
            }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        default_summary = (
            f"Xuất {self._segment_count} đoạn theo thứ tự STT · Chế độ âm thanh: {filter_mode_label}"
        )
        self.summary_label = QLabel(summary_text if summary_text else default_summary)
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            f"color: {Theme.TEXT_SECONDARY}; font-size: 12px; background: transparent;"
        )
        root.addWidget(self.summary_label)

        form = QFormLayout()
        form.setContentsMargins(0, 4, 0, 4)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.combo_format = QComboBox()
        self.combo_format.setObjectName("combo_export_audio_format")
        self.combo_format.addItem("WAV (Lossless .wav)", "wav")
        self.combo_format.addItem("MP3 (Nén nhẹ .mp3)", "mp3")
        self.combo_format.setFixedHeight(32)
        form.addRow("Định dạng Audio:", self.combo_format)

        self.combo_mode = None
        self.spin_gap_ms = None
        if self._segment_count > 1:
            self.combo_mode = QComboBox()
            self.combo_mode.setObjectName("combo_export_audio_mode")
            self.combo_mode.addItem("Tách từng đoạn riêng (vào thư mục)", "separate")
            self.combo_mode.addItem(merge_mode_label, "merge")
            self.combo_mode.setCurrentIndex(1 if default_merge else 0)
            self.combo_mode.setFixedHeight(32)
            form.addRow("Kiểu xuất Audio:", self.combo_mode)

            self.spin_gap_ms = QSpinBox()
            self.spin_gap_ms.setObjectName("spin_export_merge_gap")
            self.spin_gap_ms.setRange(0, 5000)
            self.spin_gap_ms.setSingleStep(100)
            self.spin_gap_ms.setValue(DEFAULT_MERGE_GAP_MS)
            self.spin_gap_ms.setSuffix(" ms")
            self.spin_gap_ms.setFixedHeight(32)
            self.spin_gap_ms.setToolTip(
                f"Khoảng nghỉ im lặng giữa các đoạn khi gộp (0 = nối sát; tự thêm fade nhẹ {DEFAULT_EDGE_FADE_MS}ms chống tách tiếng)."
            )
            form.addRow("Khoảng nghỉ khi gộp:", self.spin_gap_ms)
            self.combo_mode.currentIndexChanged.connect(self._sync_gap_enabled)
            self._sync_gap_enabled()

        root.addLayout(form)

        self.chk_include_srt = QCheckBox(srt_checkbox_label)
        self.chk_include_srt.setObjectName("chk_export_include_srt")
        if self._show_srt_option:
            self.chk_include_srt.setChecked(bool(default_include_srt))
            root.addWidget(self.chk_include_srt)
        else:
            self.chk_include_srt.setParent(self)
            self.chk_include_srt.setChecked(False)
            self.chk_include_srt.hide()

        self.chk_export_gaps = QCheckBox("Xuất kèm file Audio khoảng trống riêng (gap_*.wav/.mp3)")
        self.chk_export_gaps.setObjectName("chk_export_include_gaps")
        self.chk_export_gaps.setChecked(False)
        self.chk_export_gaps.setToolTip(
            "Xuất thêm 1 file Audio khoảng trống liên tục kèm ngữ cảnh ±1s hai mép (không cắt nhỏ, không tick/fade). "
            "Chỉ tự động tạo thêm file map (.txt) nếu tổng gap > 60s hoặc có nhiều đoạn rời nhau."
        )
        if self._segment_count > 1 and self._show_gap_option:
            root.addWidget(self.chk_export_gaps)
        else:
            self.chk_export_gaps.setParent(self)
            self.chk_export_gaps.hide()

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch()

        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.setProperty("variant", "secondary")
        self.btn_cancel.setFixedHeight(34)
        self.btn_cancel.setMinimumWidth(84)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("Tiếp tục")
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setFixedHeight(34)
        self.btn_ok.setMinimumWidth(104)
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(Qt.PointingHandCursor)
        self.btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_ok)

        root.addLayout(btn_row)
        self.adjustSize()
        self.resize(max(420, self.sizeHint().width()), self.minimumSizeHint().height())

    def _sync_gap_enabled(self) -> None:
        if self.combo_mode is not None and self.spin_gap_ms is not None:
            self.spin_gap_ms.setEnabled(self.combo_mode.currentData() == "merge")

    def is_export_gaps_checked(self) -> bool:
        return bool(self._segment_count > 1 and self._show_gap_option and self.chk_export_gaps.isChecked())

    def get_options(self) -> dict:
        mode = self.combo_mode.currentData() if self.combo_mode is not None else "separate"
        opts = {
            "audio_format": str(self.combo_format.currentData() or "wav"),
            "merge": mode == "merge",
            "merge_gap_ms": int(self.spin_gap_ms.value()) if self.spin_gap_ms is not None else DEFAULT_MERGE_GAP_MS,
            "include_srt": bool(self._show_srt_option and self.chk_include_srt.isChecked()),
        }
        if self.is_export_gaps_checked():
            opts["export_gaps"] = True
        return opts
