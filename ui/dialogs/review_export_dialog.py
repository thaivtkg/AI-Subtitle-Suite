"""Dedicated Export Dialog for Subtitle Final Review (V1.5 Smart Export & Legacy Compat)."""

from __future__ import annotations

import os
from typing import Callable, Optional, Union

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.review.review_export_planner import ReviewExportPlan, SmartReviewExportPlan
from core.review.review_export_worker import (
    list_planned_review_output_paths,
    list_planned_smart_review_output_paths,
)
from ui.theme import Theme


def _fmt_duration(ms: int) -> str:
    sec = max(0, int(round(ms))) / 1000.0
    return f"{sec:.2f}s"


class ReviewExportDialog(QDialog):
    """Configures Review-specific Smart Export (V1.5) or legacy V1.3 ReviewExportPlan."""

    def __init__(
        self,
        plan: Union[ReviewExportPlan, SmartReviewExportPlan],
        *,
        default_dir: str = "",
        plan_factory: Optional[Callable[[bool], SmartReviewExportPlan]] = None,
        initial_include_all_session: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.plan = plan
        self._is_smart = isinstance(plan, SmartReviewExportPlan)
        self._plan_factory = plan_factory
        self._include_all_session = bool(initial_include_all_session)
        self._updating_plan = False

        self.setModal(True)
        self.setMinimumWidth(560)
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
        root.setSpacing(10)

        # Scope selector (V1.5 Smart Export)
        self.rb_scope_selected = QRadioButton("Phạm vi đang chọn")
        self.rb_scope_selected.setObjectName("rb_review_export_scope_selected")
        self.rb_scope_session = QRadioButton("Cả phiên rà soát")
        self.rb_scope_session.setObjectName("rb_review_export_scope_session")
        if self._is_smart and callable(self._plan_factory):
            scope_row = QHBoxLayout()
            scope_row.setSpacing(14)
            self.rb_scope_selected.setChecked(not self._include_all_session)
            self.rb_scope_session.setChecked(self._include_all_session)
            self.rb_scope_selected.toggled.connect(self._on_scope_toggled)
            scope_row.addWidget(self.rb_scope_selected)
            scope_row.addWidget(self.rb_scope_session)
            scope_row.addStretch()
            root.addLayout(scope_row)

        self.lbl_summary = QLabel("")
        self.lbl_summary.setObjectName("lbl_review_export_summary")
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet(f"color: {Theme.TEXT_SECONDARY}; font-size: 12px;")
        root.addWidget(self.lbl_summary)

        form = QFormLayout()
        form.setContentsMargins(0, 4, 0, 4)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.edit_output_dir = QLineEdit(default_dir or "")
        self.edit_output_dir.setObjectName("inp_review_export_dir")
        dir_row.addWidget(self.edit_output_dir, stretch=1)
        self.btn_browse_dir = QPushButton("Chọn...")
        self.btn_browse_dir.setObjectName("btn_review_export_browse")
        self.btn_browse_dir.setProperty("variant", "secondary")
        self.btn_browse_dir.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.btn_browse_dir)
        form.addRow("Thư mục lưu:", dir_row)

        self.combo_format = QComboBox()
        self.combo_format.setObjectName("combo_review_export_format")
        self.combo_format.addItem("WAV (Lossless .wav — mặc định Review)", "wav")
        self.combo_format.addItem("MP3 (.mp3)", "mp3")
        self.combo_format.currentIndexChanged.connect(lambda _i: self._refresh_planned_files_preview())
        form.addRow("Định dạng Audio:", self.combo_format)

        self.spin_sub_sep = QSpinBox()
        self.spin_sub_sep.setObjectName("spin_review_export_sub_sep")
        self.spin_sub_sep.setRange(0, 5000)
        self.spin_sub_sep.setSingleStep(100)
        self.spin_sub_sep.setValue(300)
        self.spin_sub_sep.setSuffix(" ms")
        if not self._is_smart:
            form.addRow("Khoảng tách giữa các câu:", self.spin_sub_sep)

        self.spin_gap_sep = QSpinBox()
        self.spin_gap_sep.setObjectName("spin_review_export_gap_sep")
        self.spin_gap_sep.setRange(0, 5000)
        self.spin_gap_sep.setSingleStep(100)
        self.spin_gap_sep.setValue(500)
        self.spin_gap_sep.setSuffix(" ms")
        if not self._is_smart:
            form.addRow("Khoảng tách giữa các gap:", self.spin_gap_sep)

        root.addLayout(form)

        self.chk_export_sub_audio = QCheckBox("")
        self.chk_export_sub_audio.setObjectName("chk_review_export_sub_audio")
        self.chk_export_sub_audio.toggled.connect(self._refresh_planned_files_preview)
        root.addWidget(self.chk_export_sub_audio)

        self.chk_include_srt = QCheckBox("", self)
        self.chk_include_srt.setObjectName("chk_review_export_srt")
        self.chk_include_srt.toggled.connect(self._refresh_planned_files_preview)
        if self._is_smart:
            self.chk_include_srt.hide()
        else:
            root.addWidget(self.chk_include_srt)

        self.chk_export_gaps = QCheckBox("")
        self.chk_export_gaps.setObjectName("chk_review_export_gaps")
        self.chk_export_gaps.toggled.connect(self._refresh_planned_files_preview)
        root.addWidget(self.chk_export_gaps)

        self.chk_include_map = QCheckBox("")
        self.chk_include_map.setObjectName("chk_review_export_map")
        self.chk_include_map.toggled.connect(self._refresh_planned_files_preview)

        self.chk_audio_relative_srt = QCheckBox("")
        self.chk_audio_relative_srt.setObjectName("chk_review_export_relative_srt")
        if self._is_smart:
            root.addWidget(self.chk_include_map)
            self.chk_audio_relative_srt.hide()
        else:
            self.chk_include_map.hide()
            root.addWidget(self.chk_audio_relative_srt)

        self.chk_use_moan_filter = QCheckBox(
            "Áp dụng bộ lọc giảm chói / rõ thoại (mặc định Review dùng âm thanh gốc)", self
        )
        self.chk_use_moan_filter.setObjectName("chk_review_export_filter")
        self.chk_use_moan_filter.setChecked(False)
        if self._is_smart:
            # Advanced options are retained, but not shown in the normal export flow.
            self.btn_advanced = QPushButton("▸ Tùy chọn nâng cao")
            self.btn_advanced.setObjectName("btn_review_export_advanced")
            self.btn_advanced.setProperty("variant", "secondary")
            self.btn_advanced.setCheckable(True)
            root.addWidget(self.btn_advanced)
            self.advanced_panel = QWidget(self)
            advanced = QFormLayout(self.advanced_panel)
            advanced.setContentsMargins(0, 0, 0, 0)
            advanced.setVerticalSpacing(8)
            advanced.addRow("Tách giữa các câu:", self.spin_sub_sep)
            advanced.addRow("Tách giữa các gap:", self.spin_gap_sep)
            # Use a dropdown, not another checkbox. Keep the old internal option.
            self.combo_audio_processing = QComboBox()
            self.combo_audio_processing.addItem("Âm thanh gốc (mặc định)", False)
            self.combo_audio_processing.addItem("Giảm chói / rõ thoại", True)
            self.combo_audio_processing.currentIndexChanged.connect(
                lambda _i: self.chk_use_moan_filter.setChecked(
                    bool(self.combo_audio_processing.currentData())
                )
            )
            advanced.addRow("Xử lý âm thanh:", self.combo_audio_processing)
            self.chk_use_moan_filter.hide()
            root.addWidget(self.advanced_panel)
            self.advanced_panel.hide()
            self.btn_advanced.toggled.connect(self._toggle_advanced)
        else:
            root.addWidget(self.chk_use_moan_filter)

        self.lbl_planned_files = QLabel("")
        self.lbl_planned_files.setObjectName("lbl_review_export_planned_files")
        self.lbl_planned_files.setWordWrap(True)
        self.lbl_planned_files.setStyleSheet(
            "color: #CBD5E1; background: rgba(15, 23, 42, 0.7); border: 1px solid #334155; "
            "border-radius: 6px; padding: 6px 8px; font-size: 11px;"
        )
        root.addWidget(self.lbl_planned_files)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.setProperty("variant", "secondary")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("Xuất ngay")
        self.btn_ok.setObjectName("btn_review_export_confirm")
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self._on_accept_clicked)
        btn_row.addWidget(self.btn_ok)
        root.addLayout(btn_row)

        self.edit_output_dir.textChanged.connect(lambda _text: self._refresh_planned_files_preview())
        self._apply_plan_to_ui(self.plan)
        self.adjustSize()
        self.resize(max(560, self.sizeHint().width()), self.minimumSizeHint().height())

    def _on_scope_toggled(self, _checked: bool) -> None:
        if not self._is_smart or not callable(self._plan_factory):
            return
        use_all = not bool(_checked)
        self._include_all_session = use_all
        self.plan = self._plan_factory(use_all)
        self._apply_plan_to_ui(self.plan)
        if self._is_smart:
            self.adjustSize()

    def _toggle_advanced(self, expanded: bool) -> None:
        self.advanced_panel.setVisible(expanded)
        self.btn_advanced.setText("▾ Tùy chọn nâng cao" if expanded else "▸ Tùy chọn nâng cao")
        self.adjustSize()

    def _apply_plan_to_ui(self, plan: Union[ReviewExportPlan, SmartReviewExportPlan]) -> None:
        if isinstance(plan, SmartReviewExportPlan):
            n_sub = len(plan.sub_items)
            m_gap = len(plan.marker_items)
            self.setWindowTitle(f"Xuất Review thông minh ({n_sub} sub + {m_gap} vùng C)")
            if n_sub:
                stts_preview = ", ".join(f"#{item.stt}" for item in plan.sub_items[:10])
                if n_sub > 10:
                    stts_preview += f", ... (+{n_sub - 10})"
            else:
                stts_preview = "Không có câu cần xuất"

            if m_gap:
                gap_preview = ", ".join(
                    f"{m.gap_id}/{m.marker_id} ({_fmt_duration(m.duration_ms)})"
                    for m in plan.marker_items[:8]
                )
                if m_gap > 8:
                    gap_preview += f", ... (+{m_gap - 8})"
            else:
                gap_preview = "Không có vùng C đã gắn cờ lỗi"

            excluded_notes: list[str] = []
            if plan.excluded_sub_count > 0:
                excluded_notes.append(f"{plan.excluded_sub_count} câu Đạt/ngoài tiêu chí QC")
            if plan.excluded_marker_count > 0:
                excluded_notes.append(f"{plan.excluded_marker_count} marker chưa chốt QC / Stale")
            if plan.clean_gap_count > 0:
                excluded_notes.append(f"{plan.clean_gap_count} gap sạch không lỗi")

            summary_txt = (
                f"<b>Sub cần xuất ({n_sub}):</b> {stts_preview} "
                f"(Tổng: {_fmt_duration(plan.total_sub_duration_ms)})<br>"
                f"<b>Vùng audio C cần sửa ({m_gap}):</b> {gap_preview} "
                f"(Tổng: {_fmt_duration(plan.total_gap_duration_ms)})<br>"
                f"<b>Tên bộ Review:</b> "
                f"<code>review_{plan.file_tag}.*</code>"
            )
            if excluded_notes:
                summary_txt += (
                    f"<br><span style='color:#94A3B8;'>Đã tự động loại: {'; '.join(excluded_notes)}</span>"
                )
            self.lbl_summary.setText(summary_txt)

            self._updating_plan = True
            self.chk_export_sub_audio.setText(f"Bộ sub — Audio + SRT ({n_sub} câu)")
            self.chk_export_sub_audio.setVisible(n_sub > 0)
            self.chk_export_sub_audio.setEnabled(n_sub > 0 and m_gap > 0)
            self.chk_export_sub_audio.setChecked(n_sub > 0)
            self.chk_export_sub_audio.setToolTip(
                "Xuất đồng thời Audio và SRT kèm QC, giữ Source Time gốc."
                if m_gap else "Đây là loại dữ liệu duy nhất có thể xuất."
            )
            self.chk_include_srt.setChecked(n_sub > 0)
            self.chk_include_srt.setEnabled(n_sub > 0)

            self.chk_export_gaps.setText(f"Audio vùng C đã đánh dấu lỗi ({m_gap} đoạn)")
            self.chk_export_gaps.setVisible(m_gap > 0)
            self.chk_export_gaps.setEnabled(m_gap > 0 and n_sub > 0)
            self.chk_export_gaps.setChecked(m_gap > 0)
            self.chk_export_gaps.setToolTip(
                "Chỉ xuất marker audio đã chốt QC lỗi."
                if n_sub else "Đây là loại dữ liệu duy nhất có thể xuất."
            )

            self.chk_include_map.setText("Kèm file đối chiếu Timing (map)")
            self.chk_include_map.setToolTip("Khuyến nghị khi có nhiều đoạn hoặc audio dài.")
            self.chk_include_map.setChecked(bool(plan.recommend_map or (m_gap > 0 and n_sub == 0)))
            self._updating_plan = False
        else:
            # Legacy ReviewExportPlan path
            self.setWindowTitle(f"Xuất Audio + SRT + Gap ({len(plan.selected_items)} câu)")
            stts_preview = ", ".join(f"#{item.stt}" for item in plan.selected_items[:10])
            if len(plan.selected_items) > 10:
                stts_preview += f", ... (+{len(plan.selected_items) - 10})"
            gap_pairs_preview = ", ".join(
                (f"#{g.prev_stt}→#{g.next_stt}" if g.prev_segment_id else f"0→#{g.next_stt}")
                for g in plan.gap_items[:8]
            ) or "Không có khoảng trống dương hợp lệ"
            summary_txt = (
                f"<b>Câu đã chọn ({len(plan.selected_items)}):</b> {stts_preview} "
                f"(Tổng thoại: {_fmt_duration(plan.total_sub_duration_ms)})<br>"
                f"<b>Gap theo hàng xóm thật ({len(plan.gap_items)}):</b> {gap_pairs_preview} "
                f"(Tổng gap: {_fmt_duration(plan.total_gap_duration_ms)})<br>"
                f"<b>Tên gốc tệp:</b> <code>review_{plan.range_tag}.*</code>"
            )
            if plan.skipped_gaps:
                reasons = "; ".join(
                    f"{('0' if s.prev_stt <= 0 else f'#{s.prev_stt}')}→#{s.next_stt}: {s.reason}"
                    for s in plan.skipped_gaps[:3]
                )
                summary_txt += f"<br><span style='color:#FBBF24;'>Gap bỏ qua: {reasons}</span>"
            self.lbl_summary.setText(summary_txt)
            self.spin_gap_sep.setEnabled(bool(plan.gap_items))
            self.chk_export_sub_audio.setText(
                f"Xuất Audio tổng hợp các câu đã chọn (review_{plan.range_tag}.wav/.mp3 + _map.json)"
            )
            self.chk_export_sub_audio.setChecked(True)
            self.chk_include_srt.setText(
                f"Xuất file SRT giữ nguyên Source Time & STT gốc (review_{plan.range_tag}.srt)"
            )
            self.chk_include_srt.setChecked(True)
            has_gaps = bool(plan.gap_items)
            self.chk_export_gaps.setText(
                f"Xuất Audio khoảng trống riêng theo hàng xóm thật (gap_review_{plan.range_tag}.* + _map.txt)"
            )
            self.chk_export_gaps.setChecked(has_gaps)
            self.chk_export_gaps.setEnabled(has_gaps)
            self.chk_audio_relative_srt.setText(
                f"Xuất thêm SRT khớp mốc Audio ghép (review_{plan.range_tag}_audio_relative.srt)"
            )
            self.chk_audio_relative_srt.setChecked(False)

        self._refresh_planned_files_preview()

    def _smart_flags(self) -> tuple[bool, bool, bool]:
        """Effective choices; a checked, locked sole output is still selected."""
        sub = bool(self.plan.sub_items and self.chk_export_sub_audio.isChecked())
        gap = bool(self.plan.marker_items and self.chk_export_gaps.isChecked())
        mapping = bool(gap or (sub and self.chk_include_map.isChecked()))
        return sub, gap, mapping

    def _refresh_planned_files_preview(self) -> None:
        if self._updating_plan:
            return
        out_dir = self.edit_output_dir.text().strip() or "."
        fmt = str(self.combo_format.currentData() or "wav")
        if isinstance(self.plan, SmartReviewExportPlan):
            sub, gap, mapping = self._smart_flags()
            self.chk_include_map.setVisible(sub or gap)
            self.chk_include_map.setEnabled(sub and not gap)
            if gap and not self.chk_include_map.isChecked():
                self._updating_plan = True
                self.chk_include_map.setChecked(True)
                self._updating_plan = False
            self.chk_include_map.setToolTip("Bắt buộc khi xuất vùng C để giữ Source Time, loại vùng và QC." if gap else "File đối chiếu tùy chọn.")
            # Keep old SRT control in sync; the visible bundle is authoritative.
            if self.chk_include_srt.isChecked() != sub:
                self._updating_plan = True
                self.chk_include_srt.setChecked(sub)
                self._updating_plan = False
            self.spin_sub_sep.setEnabled(sub and len(self.plan.sub_items) > 1)
            self.spin_gap_sep.setEnabled(gap and len(self.plan.marker_items) > 1)
            self.combo_audio_processing.setEnabled(sub or gap)
            if self.plan.is_empty:
                self.lbl_planned_files.setText("Không có câu lỗi hoặc đoạn gap cần xuất trong phạm vi này.")
                self.btn_ok.setText("Không có lỗi cần xuất")
                self.btn_ok.setEnabled(False)
                return
            paths = list_planned_smart_review_output_paths(
                self.plan,
                out_dir,
                audio_format=fmt,
                export_sub_audio=sub,
                include_srt=sub,
                export_gap_audio=gap,
                include_map=mapping,
            )
            self.btn_ok.setText("Xuất ngay")
            self.btn_ok.setEnabled(bool((sub or gap) and self.edit_output_dir.text().strip()))
        else:
            paths = list_planned_review_output_paths(
                self.plan,
                out_dir,
                audio_format=fmt,
                export_sub_audio=self.chk_export_sub_audio.isChecked(),
                include_srt=self.chk_include_srt.isChecked(),
                export_gaps=self.chk_export_gaps.isEnabled() and self.chk_export_gaps.isChecked(),
                include_audio_relative_srt=bool(
                    self.chk_export_sub_audio.isChecked() and self.chk_audio_relative_srt.isChecked()
                ),
            )
            self.btn_ok.setText("Xuất ngay")
            self.btn_ok.setEnabled(bool(paths))

        names = [os.path.basename(p) for p in paths]
        self.lbl_planned_files.setText(
            "<b>Tệp sẽ tạo ({0}):</b> {1}".format(len(names), ", ".join(names) if names else "(chưa chọn mục xuất)")
        )

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Chọn thư mục xuất Review",
            self.edit_output_dir.text().strip() or os.path.expanduser("~"),
        )
        if chosen:
            self.edit_output_dir.setText(chosen)

    def _on_accept_clicked(self) -> None:
        if isinstance(self.plan, SmartReviewExportPlan):
            sub, gap, _mapping = self._smart_flags()
            if not (sub or gap):
                return
        elif not (
            (self.chk_export_sub_audio.isEnabled() and self.chk_export_sub_audio.isChecked())
            or (self.chk_include_srt.isEnabled() and self.chk_include_srt.isChecked())
            or (self.chk_export_gaps.isEnabled() and self.chk_export_gaps.isChecked())
        ):
            return
        if not self.edit_output_dir.text().strip():
            return
        self.accept()

    def get_options(self) -> dict:
        export_sub_audio = bool(self.chk_export_sub_audio.isEnabled() and self.chk_export_sub_audio.isChecked())
        include_srt = bool(self.chk_include_srt.isEnabled() and self.chk_include_srt.isChecked())
        export_gaps = bool(self.chk_export_gaps.isEnabled() and self.chk_export_gaps.isChecked())
        include_map = False
        if self._is_smart:
            export_sub_audio, export_gaps, include_map = self._smart_flags()
            include_srt = export_sub_audio
        return {
            "output_dir": self.edit_output_dir.text().strip(),
            "audio_format": str(self.combo_format.currentData() or "wav"),
            "export_sub_audio": export_sub_audio,
            "include_srt": include_srt,
            "export_gaps": export_gaps,
            "export_gap_audio": export_gaps,
            "include_map": include_map,
            "include_audio_relative_srt": bool(
                not self._is_smart and export_sub_audio and self.chk_audio_relative_srt.isChecked()
            ),
            "sub_separator_ms": int(self.spin_sub_sep.value()),
            "gap_separator_ms": int(self.spin_gap_sep.value()),
            "use_moan_filter": bool(self.chk_use_moan_filter.isChecked()),
            "include_all_session": bool(self._include_all_session),
            "active_plan": self.plan,
        }
