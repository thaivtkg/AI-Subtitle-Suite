import os
from typing import Optional

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.media.segment_audio_exporter import format_selected_export_basename
from ui.theme import Theme
from ui.widgets.icons import get_icon


class ExportCenterPage(QWidget):
    export_srt_requested = Signal()
    burn_hardsub_requested = Signal()
    export_batch_translation_requested = Signal(int, int)  # (start_index_1_based, count)
    import_batch_translation_requested = Signal()
    open_review_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(12)

        title = QLabel("Export & Delivery Center")
        title.setProperty("class", "PageTitle")
        title.setStyleSheet(f"font-size: 18px; font-weight: 600; color: {Theme.TEXT_PRIMARY}; border: none;")
        root_layout.addWidget(title)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("export_center_scroll_area")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("export_center_scroll_content")
        # Scope transparency strictly to scroll_content so child buttons keep opaque theme surfaces
        self.scroll_content.setStyleSheet("QWidget#export_center_scroll_content { background: transparent; }")
        layout = QVBoxLayout(self.scroll_content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(14)

        # 0. Soft QC Warning Card (non-blocking — never locks export buttons)
        self.qc_warning_frame = QFrame()
        self.qc_warning_frame.setObjectName("export_qc_warning_frame")
        self.qc_warning_frame.setStyleSheet(
            "QFrame#export_qc_warning_frame { background-color: #2A2112; "
            "border: 1px solid #F59E0B; border-radius: 8px; }"
        )
        qc_layout = QHBoxLayout(self.qc_warning_frame)
        qc_layout.setContentsMargins(14, 10, 14, 10)
        qc_layout.setSpacing(10)
        self.lbl_qc_warning = QLabel("")
        self.lbl_qc_warning.setObjectName("lbl_export_qc_warning")
        self.lbl_qc_warning.setWordWrap(True)
        self.lbl_qc_warning.setStyleSheet(
            "color: #FEF3C7; font-size: 12px; font-weight: 500; border: none; background: transparent;"
        )
        qc_layout.addWidget(self.lbl_qc_warning, stretch=1)
        self.btn_open_review_from_export = QPushButton("Mở Rà soát phụ đề")
        self.btn_open_review_from_export.setObjectName("btn_open_review_from_export")
        self.btn_open_review_from_export.setProperty("variant", "secondary")
        self.btn_open_review_from_export.setStyleSheet(self._qc_review_button_style("#F59E0B", "#FBBF24"))
        self.btn_open_review_from_export.clicked.connect(self.open_review_requested.emit)
        qc_layout.addWidget(self.btn_open_review_from_export)
        self.qc_warning_frame.hide()
        layout.addWidget(self.qc_warning_frame)

        # 1. Format Selection Card
        fmt_frame = QFrame()
        fmt_frame.setObjectName("fmt_frame")
        fmt_frame.setStyleSheet(
            f"QFrame#fmt_frame {{ background-color: {Theme.SURFACE_ELEVATED}; border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        fmt_layout = QVBoxLayout(fmt_frame)
        fmt_layout.setContentsMargins(16, 14, 16, 14)
        fmt_layout.setSpacing(10)

        lbl_f_title = QLabel("Định dạng xuất phụ đề (Softsub):")
        lbl_f_title.setStyleSheet(f"font-weight: bold; color: {Theme.CYAN}; border: none;")
        fmt_layout.addWidget(lbl_f_title)

        self.chk_srt = QCheckBox("SubRip Subtitle (*.srt) — Chuẩn phát hành quốc tế")
        self.chk_srt.setObjectName("chk_srt")
        self.chk_srt.setChecked(True)
        self.chk_vtt = QCheckBox("WebVTT (*.vtt) — Chuẩn Web & HTML5 Video")
        self.chk_vtt.setObjectName("chk_vtt")
        self.chk_txt = QCheckBox("Plain Text (*.txt) — Bản gỡ băng thuần văn bản")
        self.chk_txt.setObjectName("chk_txt")

        fmt_layout.addWidget(self.chk_srt)
        fmt_layout.addWidget(self.chk_vtt)
        fmt_layout.addWidget(self.chk_txt)
        layout.addWidget(fmt_frame)

        # 2. Hardsub Options Card
        hs_frame = QFrame()
        hs_frame.setObjectName("hs_frame")
        hs_frame.setStyleSheet(
            f"QFrame#hs_frame {{ background-color: {Theme.SURFACE}; border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        hs_layout = QVBoxLayout(hs_frame)
        hs_layout.setContentsMargins(16, 14, 16, 14)
        hs_layout.setSpacing(10)

        lbl_hs_title = QLabel("Xuất Video Hardsub (FFmpeg GPU Acceleration):")
        lbl_hs_title.setStyleSheet(f"font-weight: bold; color: {Theme.CYAN}; border: none;")
        lbl_hs_title.setToolTip("Tự động kích hoạt bộ tăng tốc phần cứng GPU (NVIDIA NVENC, Intel QSV, AMD AMF) hoặc fallback về CPU (libx264).")
        hs_layout.addWidget(lbl_hs_title)

        self.chk_hardsub = QCheckBox("Render MP4 Hardsub (Chèn cứng phụ đề vào video)")
        self.chk_hardsub.setObjectName("chk_hardsub")
        self.chk_hardsub.setChecked(False)
        self.chk_hardsub.setToolTip("Tự động kích hoạt thêm tiến trình Render Hardsub sau khi xuất xong file phụ đề (Softsub). Mặc định tắt để tránh tiêu tốn CPU/GPU không mong muốn.")
        hs_layout.addWidget(self.chk_hardsub)
        layout.addWidget(hs_frame)

        # 3. Output Directory
        out_frame = QFrame()
        out_frame.setObjectName("out_frame")
        out_frame.setStyleSheet(
            f"QFrame#out_frame {{ background-color: {Theme.SURFACE}; border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        out_layout = QHBoxLayout(out_frame)
        out_layout.setContentsMargins(16, 12, 16, 12)
        out_layout.setSpacing(8)

        lbl_out = QLabel("Thư mục lưu:")
        lbl_out.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-weight: 600; border: none;")
        self.out_edit = QLineEdit()
        self.out_edit.setObjectName("out_edit")
        self.out_edit.setPlaceholderText("Đường dẫn lưu trữ kết quả...")
        self.btn_browse = QPushButton("Chọn...")
        self.btn_browse.setObjectName("btn_browse_out")
        self.btn_browse.setProperty("variant", "secondary")
        self.btn_browse.clicked.connect(self._select_dir)

        out_layout.addWidget(lbl_out)
        out_layout.addWidget(self.out_edit, stretch=1)
        out_layout.addWidget(self.btn_browse)
        layout.addWidget(out_frame)

        # 4. External Translation Batching Frame
        batch_frame = QFrame()
        batch_frame.setObjectName("batch_frame")
        batch_frame.setStyleSheet(
            f"QFrame#batch_frame {{ background-color: {Theme.SURFACE}; border: 1px solid {Theme.BORDER}; border-radius: 8px; }}"
        )
        batch_layout = QVBoxLayout(batch_frame)
        batch_layout.setContentsMargins(16, 12, 16, 12)
        batch_layout.setSpacing(8)
        lbl_batch_title = QLabel("Dịch ngoài theo đợt (External Translation Batch)")
        lbl_batch_title.setStyleSheet(f"font-weight: bold; color: {Theme.CYAN}; border: none;")
        batch_layout.addWidget(lbl_batch_title)
        self.lbl_batch_progress = QLabel("Tiến độ: Chưa có phụ đề trong dự án.")
        self.lbl_batch_progress.setObjectName("lbl_batch_progress")
        self.lbl_batch_progress.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px; border: none;")
        batch_layout.addWidget(self.lbl_batch_progress)
        row_ctrl = QHBoxLayout()
        row_ctrl.setSpacing(10)
        lbl_start = QLabel("Bắt đầu từ câu #:")
        lbl_start.setStyleSheet(f"color: {Theme.TEXT_PRIMARY}; border: none;")
        row_ctrl.addWidget(lbl_start)
        self._total_count = 0
        self._translated_count = 0
        self.spin_batch_start = QSpinBox()
        self.spin_batch_start.setObjectName("spin_batch_start")
        self.spin_batch_start.setRange(1, 99999)
        self.spin_batch_start.setValue(1)
        self.spin_batch_start.setFixedWidth(120)
        self.spin_batch_start.valueChanged.connect(self._on_batch_start_changed)
        row_ctrl.addWidget(self.spin_batch_start)
        lbl_count = QLabel("Số câu xuất:")
        lbl_count.setStyleSheet(f"color: {Theme.TEXT_PRIMARY}; border: none;")
        row_ctrl.addWidget(lbl_count)
        self.spin_batch_count = QSpinBox()
        self.spin_batch_count.setObjectName("spin_batch_count")
        self.spin_batch_count.setRange(1, 500)
        self.spin_batch_count.setValue(5)
        self.spin_batch_count.setFixedWidth(120)
        self.spin_batch_count.valueChanged.connect(self._on_batch_count_changed)
        row_ctrl.addWidget(self.spin_batch_count)
        row_ctrl.addStretch()
        self.btn_export_batch = QPushButton("Xuất đợt dịch (SRT)")
        self.btn_export_batch.setObjectName("btn_export_batch")
        self.btn_export_batch.setProperty("variant", "secondary")
        self.btn_export_batch.clicked.connect(self._on_export_batch_clicked)
        row_ctrl.addWidget(self.btn_export_batch)
        self.btn_import_batch = QPushButton("Nạp bản dịch vào Studio (SRT)")
        self.btn_import_batch.setObjectName("btn_import_batch")
        self.btn_import_batch.setProperty("variant", "secondary")
        self.btn_import_batch.clicked.connect(self.import_batch_translation_requested.emit)
        row_ctrl.addWidget(self.btn_import_batch)
        batch_layout.addLayout(row_ctrl)

        row_audio = QHBoxLayout()
        row_audio.setSpacing(10)

        self.chk_batch_export_audio = QCheckBox("Xuất kèm Audio gộp theo STT")
        self.chk_batch_export_audio.setObjectName("chk_batch_export_audio")
        self.chk_batch_export_audio.setChecked(False)
        self.chk_batch_export_audio.setToolTip(
            "Bật để xuất đồng thời file Audio (.wav/.mp3) và file .srt giữ nguyên mốc thời gian gốc "
            "(không cộng dồn duration của audio). Bỏ chọn nếu chỉ muốn xuất file .srt."
        )
        self.chk_batch_export_audio.toggled.connect(self._on_batch_audio_options_changed)
        row_audio.addWidget(self.chk_batch_export_audio)

        self.combo_batch_audio_format = QComboBox()
        self.combo_batch_audio_format.setObjectName("combo_batch_audio_format")
        self.combo_batch_audio_format.addItem("WAV (.wav)", "wav")
        self.combo_batch_audio_format.addItem("MP3 (.mp3)", "mp3")
        self.combo_batch_audio_format.setFixedWidth(120)
        self.combo_batch_audio_format.setEnabled(False)
        self.combo_batch_audio_format.currentIndexChanged.connect(self._on_batch_audio_options_changed)
        row_audio.addWidget(self.combo_batch_audio_format)

        self.chk_batch_export_include_gaps = QCheckBox("Xuất kèm file Gap riêng")
        self.chk_batch_export_include_gaps.setObjectName("chk_batch_export_include_gaps")
        self.chk_batch_export_include_gaps.setChecked(False)
        self.chk_batch_export_include_gaps.setEnabled(False)
        self.chk_batch_export_include_gaps.setToolTip(
            "Xuất thêm 1 file Audio khoảng trống liên tục kèm ngữ cảnh ±1s hai mép (không cắt nhỏ, không tick/fade). "
            "Chỉ tự động tạo thêm file map (.txt) nếu tổng gap > 60s hoặc có nhiều đoạn rời nhau."
        )
        self.chk_batch_export_include_gaps.toggled.connect(self._on_batch_audio_options_changed)
        row_audio.addWidget(self.chk_batch_export_include_gaps)

        self.lbl_batch_filename_preview = QLabel("")
        self.lbl_batch_filename_preview.setObjectName("lbl_batch_filename_preview")
        self.lbl_batch_filename_preview.setStyleSheet(
            f"color: {Theme.TEXT_MUTED}; font-size: 11px; border: none;"
        )
        row_audio.addWidget(self.lbl_batch_filename_preview)
        row_audio.addStretch()

        self.chk_batch_import_apply_timing = QCheckBox("Cập nhật cả Timing khi nạp")
        self.chk_batch_import_apply_timing.setObjectName("chk_batch_import_apply_timing")
        self.chk_batch_import_apply_timing.setChecked(False)
        self.chk_batch_import_apply_timing.setToolTip(
            "Bật để áp dụng luôn mốc Start/End mới từ file SRT khi bấm 'Nạp bản dịch vào Studio (SRT)' "
            "(hỗ trợ khớp dự phòng theo thứ tự câu nếu mốc Start bị dời > 500ms). "
            "Tắt để chỉ cập nhật chữ và giữ nguyên Timing cũ."
        )
        row_audio.addWidget(self.chk_batch_import_apply_timing)

        batch_layout.addLayout(row_audio)

        row_drop_cleanup = QHBoxLayout()
        row_drop_cleanup.setSpacing(8)
        self.chk_batch_drop_auto_cleanup = QCheckBox(
            "Tự chuyển SRT + Audio cùng đợt vào Thùng rác khi kéo thả sau"
        )
        self.chk_batch_drop_auto_cleanup.setObjectName("chk_batch_drop_auto_cleanup")
        self.chk_batch_drop_auto_cleanup.setChecked(False)
        self.chk_batch_drop_auto_cleanup.setToolTip(
            "Chỉ kích hoạt khi kéo thả file .srt vào app và nạp thành công.\n"
            "Sau thời gian đếm ngược, tự chuyển vào Windows Recycle Bin các file cùng tên đợt <base> "
            "(<base>.srt, <base>.wav/.mp3, gap_<base>*.wav/.mp3, gap_<base>_map.txt).\n"
            "Có nút Hủy xóa và tự hủy nếu bấm Ctrl+Z hoặc đóng ứng dụng."
        )
        self.spin_batch_drop_cleanup_delay_sec = QSpinBox()
        self.spin_batch_drop_cleanup_delay_sec.setObjectName("spin_batch_drop_cleanup_delay_sec")
        self.spin_batch_drop_cleanup_delay_sec.setRange(5, 60)
        self.spin_batch_drop_cleanup_delay_sec.setValue(20)
        self.spin_batch_drop_cleanup_delay_sec.setSuffix("s")
        self.spin_batch_drop_cleanup_delay_sec.setFixedWidth(120)
        self.spin_batch_drop_cleanup_delay_sec.setEnabled(False)
        self.chk_batch_drop_auto_cleanup.toggled.connect(
            self.spin_batch_drop_cleanup_delay_sec.setEnabled
        )
        row_drop_cleanup.addWidget(self.chk_batch_drop_auto_cleanup)
        row_drop_cleanup.addWidget(self.spin_batch_drop_cleanup_delay_sec)
        row_drop_cleanup.addStretch()
        batch_layout.addLayout(row_drop_cleanup)

        layout.addWidget(batch_frame)

        layout.addStretch()

        self.scroll_area.setWidget(self.scroll_content)
        root_layout.addWidget(self.scroll_area, stretch=1)

        # Action Buttons (pinned below scroll area)
        act_row = QHBoxLayout()
        act_row.setSpacing(10)

        self.btn_exp_sub = QPushButton(" Xuất file Phụ đề (Softsub)")
        self.btn_exp_sub.setObjectName("btn_export_softsub")
        self.btn_exp_sub.setIcon(get_icon("save", Theme.TEXT_SECONDARY, 15))
        self.btn_exp_sub.setIconSize(QSize(15, 15))
        self.btn_exp_sub.setProperty("variant", "secondary")
        self.btn_exp_sub.clicked.connect(self.export_srt_requested.emit)

        self.btn_exp_video = QPushButton(" Render Video Hardsub")
        self.btn_exp_video.setObjectName("btn_export_hardsub")
        self.btn_exp_video.setIcon(get_icon("video", "#FFFFFF", 15))
        self.btn_exp_video.setIconSize(QSize(15, 15))
        self.btn_exp_video.setProperty("variant", "primary")
        self.btn_exp_video.clicked.connect(self.burn_hardsub_requested.emit)

        act_row.addWidget(self.btn_exp_sub)
        act_row.addWidget(self.btn_exp_video, stretch=1)
        root_layout.addLayout(act_row)

    def _select_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất kết quả")
        if d:
            self.out_edit.setText(d)

    def _on_export_batch_clicked(self):
        start = self.spin_batch_start.value()
        count = self.spin_batch_count.value()
        self.export_batch_translation_requested.emit(start, count)

    def _on_batch_start_changed(self, new_start: int):
        if self._total_count > 0:
            remaining = max(1, self._total_count - new_start + 1)
            self.spin_batch_count.setMaximum(remaining)
            if self.spin_batch_count.value() > remaining:
                self.spin_batch_count.setValue(remaining)
            self._update_batch_label()

    def _on_batch_count_changed(self, _new_count: int):
        self._update_batch_label()

    def _update_batch_label(self):
        self._refresh_batch_filename_preview()
        if self._total_count == 0 or self._translated_count >= self._total_count:
            return
        start = self.spin_batch_start.value()
        count = self.spin_batch_count.value()
        end_suggest = min(self._total_count, start + count - 1)
        self.lbl_batch_progress.setText(
            f"Tiến độ: Đã dịch {self._translated_count}/{self._total_count} câu  •  Đợt tiếp theo: Câu #{start} đến #{end_suggest}"
        )
        self.lbl_batch_progress.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px; border: none;")

    def update_translation_progress(self, current_start: Optional[int], total_count: int, translated_count: int):
        self._total_count = total_count
        self._translated_count = translated_count
        with QSignalBlocker(self.spin_batch_start), QSignalBlocker(self.spin_batch_count):
            if total_count == 0:
                self.lbl_batch_progress.setText("Tiến độ: Chưa có phụ đề trong dự án.")
                self.lbl_batch_progress.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px; border: none;")
                self.spin_batch_start.setMaximum(1)
                self.spin_batch_start.setValue(1)
                self.spin_batch_count.setMaximum(1)
                self.spin_batch_count.setValue(1)
            elif current_start is None or (total_count > 0 and translated_count >= total_count):
                self.lbl_batch_progress.setText(
                    f"Tiến độ: Đã hoàn thành dịch toàn bộ ({translated_count}/{total_count} câu)!"
                )
                self.lbl_batch_progress.setStyleSheet(f"color: {Theme.SUCCESS}; font-weight: bold; font-size: 11px; border: none;")
                self.spin_batch_start.setMaximum(total_count)
                self.spin_batch_start.setValue(total_count)
                self.spin_batch_count.setMaximum(1)
                self.spin_batch_count.setValue(1)
            else:
                self.spin_batch_start.setMaximum(total_count)
                start_val = min(total_count, max(1, current_start))
                remaining = max(1, total_count - start_val + 1)

                self.spin_batch_start.setValue(start_val)
                self.spin_batch_count.setMaximum(remaining)
                suggested_count = min(5, remaining)
                self.spin_batch_count.setValue(suggested_count)

                end_suggest = min(total_count, start_val + suggested_count - 1)
                self.lbl_batch_progress.setText(
                    f"Tiến độ: Đã dịch {translated_count}/{total_count} câu  •  Đợt tiếp theo: Câu #{start_val} đến #{end_suggest}"
                )
                self.lbl_batch_progress.setStyleSheet(f"color: {Theme.TEXT_MUTED}; font-size: 11px; border: none;")
        self._refresh_batch_filename_preview()

    def _on_batch_audio_options_changed(self, *_args):
        include_audio = self.chk_batch_export_audio.isChecked()
        self.combo_batch_audio_format.setEnabled(include_audio)
        if hasattr(self, "chk_batch_export_include_gaps"):
            self.chk_batch_export_include_gaps.setEnabled(include_audio)
        self.btn_export_batch.setText(
            "Xuất đợt dịch (SRT + Audio)" if include_audio else "Xuất đợt dịch (SRT)"
        )
        self._refresh_batch_filename_preview()

    def _refresh_batch_filename_preview(self):
        if self._total_count <= 0:
            self.lbl_batch_filename_preview.setText("")
            return
        start = max(1, self.spin_batch_start.value())
        count = max(1, self.spin_batch_count.value())
        end = min(self._total_count, start + count - 1)
        stts = list(range(start, end + 1))
        if not stts:
            self.lbl_batch_filename_preview.setText("")
            return
        base_name = format_selected_export_basename(stts)
        if self.chk_batch_export_audio.isChecked():
            fmt = str(self.combo_batch_audio_format.currentData() or "wav")
            include_gaps = bool(
                hasattr(self, "chk_batch_export_include_gaps")
                and self.chk_batch_export_include_gaps.isChecked()
                and len(stts) > 1
            )
            gap_suffix = f" + gap_{base_name}.{fmt} (+ map nếu gap dài)" if include_gaps else ""
            self.lbl_batch_filename_preview.setText(f"Tệp đề xuất: {base_name}.srt + {base_name}.{fmt}{gap_suffix}")
        else:
            self.lbl_batch_filename_preview.setText(f"Tệp đề xuất: {base_name}.srt")

    @staticmethod
    def _qc_review_button_style(border_color: str, hover_border: str) -> str:
        return (
            "QPushButton#btn_open_review_from_export { "
            f"background-color: #262A34; color: #F8FAFC; border: 1px solid {border_color}; "
            "border-radius: 6px; padding: 6px 14px; font-weight: 600; }"
            "QPushButton#btn_open_review_from_export:hover { "
            f"background-color: #343A49; color: #FFFFFF; border-color: {hover_border}; }}"
            "QPushButton#btn_open_review_from_export:pressed { "
            "background-color: #1C1F26; color: #F8FAFC; }"
            "QPushButton#btn_open_review_from_export:focus { "
            "border: 1.5px solid #38BDF8; }"
            "QPushButton#btn_open_review_from_export:disabled { "
            "background-color: #1C1F26; color: #6E7687; border-color: #232732; }"
        )

    def update_qc_summary(self, metrics) -> None:
        """Display soft, non-blocking QC readiness notice (NEVER disables export buttons)."""
        if metrics is None or getattr(metrics, "total_subtitles", 0) == 0:
            self.qc_warning_frame.hide()
            return
        cov_txt = (
            f"{metrics.coverage_ratio * 100.0:.0f}%"
            if getattr(metrics, "coverage_ratio", None) is not None
            else "N/A"
        )
        app_txt = (
            f"{metrics.approved_count}/{metrics.total_subtitles} "
            f"({metrics.approved_ratio * 100.0:.0f}%)"
            if getattr(metrics, "approved_ratio", None) is not None
            else "N/A"
        )
        if metrics.has_unreviewed_or_issues:
            details = []
            unapproved = max(0, metrics.total_subtitles - metrics.approved_count)
            if unapproved > 0:
                details.append(f"{unapproved} câu chưa Đạt")
            if metrics.recheck_count > 0:
                details.append(f"{metrics.recheck_count} cần duyệt lại")
            if metrics.needs_fix_count > 0:
                details.append(f"{metrics.needs_fix_count} cần sửa")
            if metrics.missing_speech_count > 0 or metrics.open_missing_issues > 0:
                details.append(f"{metrics.missing_speech_count + metrics.open_missing_issues} thiếu thoại")
            self.qc_warning_frame.setStyleSheet(
                "QFrame#export_qc_warning_frame { background-color: #2A2112; "
                "border: 1px solid #F59E0B; border-radius: 8px; }"
            )
            self.lbl_qc_warning.setStyleSheet(
                "color: #FEF3C7; font-size: 12px; font-weight: 500; border: none; background: transparent;"
            )
            self.btn_open_review_from_export.setStyleSheet(
                self._qc_review_button_style("#F59E0B", "#FBBF24")
            )
            self.lbl_qc_warning.setText(
                f"⚠️ Cảnh báo QC (mềm — vẫn xuất bình thường): Duyệt câu {app_txt} • Phủ timeline {cov_txt} "
                f"({', '.join(details)})."
            )
            self.qc_warning_frame.show()
        else:
            self.qc_warning_frame.setStyleSheet(
                "QFrame#export_qc_warning_frame { background-color: #11261B; "
                "border: 1px solid #22C55E; border-radius: 8px; }"
            )
            self.lbl_qc_warning.setStyleSheet(
                "color: #DCFCE7; font-size: 12px; font-weight: 500; border: none; background: transparent;"
            )
            self.btn_open_review_from_export.setStyleSheet(
                self._qc_review_button_style("#22C55E", "#4ADE80")
            )
            self.lbl_qc_warning.setText(
                f"✅ QC đã đạt toàn bộ: Duyệt câu {app_txt} • Phủ timeline {cov_txt}."
            )
            self.qc_warning_frame.show()
