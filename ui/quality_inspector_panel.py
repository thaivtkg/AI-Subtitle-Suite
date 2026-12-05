import copy

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import QComboBox, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget

from core.subtitle import QualitySeverity, SubtitleQualityAnalyzer
from ui.theme import Theme


class QualityInspectorPanel(QWidget):
    jump_requested = Signal(int)
    export_warnings_requested = Signal(object)
    fix_small_gaps_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments = []
        self._issues = []
        self._video_duration_ms = 0
        self.analysis_state = "NO_SOURCE"
        self._analysis_timer = QTimer(self)
        self._analysis_timer.setSingleShot(True)
        self._analysis_timer.setInterval(300)
        self._analysis_timer.timeout.connect(self.refresh)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("QUALITY INSPECTOR"))
        self.summary_label = QLabel("0 Errors · 0 Warnings · 0 Info")
        layout.addWidget(self.summary_label)
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["All", "Errors", "Warnings", "Info"])
        self.filter_combo.currentIndexChanged.connect(self._render_issues)
        layout.addWidget(self.filter_combo)
        self.issue_list = QListWidget()
        self.issue_list.currentItemChanged.connect(
            lambda _current, _previous: self._update_navigation_state()
        )
        self.issue_list.setStyleSheet(
            f"""
            QListWidget, QListWidget::viewport {{
                background-color: {Theme.SURFACE};
                color: {Theme.TEXT_PRIMARY};
                border: 1px solid {Theme.BORDER};
                outline: none;
            }}
            QListWidget::item {{
                padding: 4px 10px;
                border-radius: 8px;
                margin: 2px 4px;
                border: 1px solid transparent;
                background-color: transparent;
            }}
            QListWidget::item:hover:!selected {{
                background-color: {Theme.SURFACE_SOFT};
                border: 1px solid {Theme.BORDER_MUTED};
                color: {Theme.TEXT_PRIMARY};
            }}
            QListWidget::item:selected {{
                background-color: {Theme.SURFACE_SOFT};
                border: 1px solid transparent;
                color: {Theme.TEXT_PRIMARY};
            }}
            """
        )
        layout.addWidget(self.issue_list)
        self.empty_state_label = QLabel()
        self.empty_state_label.setAlignment(Qt.AlignCenter)
        self.empty_state_label.setStyleSheet(f"color: {Theme.TEXT_MUTED}; padding: 12px;")
        layout.addWidget(self.empty_state_label)
        self.jump_button = QPushButton("Jump to subtitle")
        self.jump_button.clicked.connect(self._jump_to_selected)
        layout.addWidget(self.jump_button)
        self.export_warnings_button = QPushButton("Xuất Audio && SRT (Warnings)")
        self.export_warnings_button.setObjectName("btn_export_quality_warnings")
        self.export_warnings_button.setProperty("variant", "secondary")
        self.export_warnings_button.setToolTip(
            "Xuất file .srt tổng hợp (có ghi chú loại Warning của từng câu) kèm Audio đúng mốc thời gian các câu Warning"
        )
        self.export_warnings_button.setEnabled(False)
        self.export_warnings_button.clicked.connect(self._export_warnings)
        layout.addWidget(self.export_warnings_button)
        self.fix_small_gaps_button = QPushButton("Auto-fix Gap nhỏ")
        self.fix_small_gaps_button.setObjectName("btn_fix_small_gaps")
        self.fix_small_gaps_button.setProperty("variant", "secondary")
        self.fix_small_gaps_button.setToolTip(
            "Tự động nối các khoảng hở nhỏ (1–99ms) về 0ms (hoặc dãn 100ms nếu vượt 7s) để tránh nháy phụ đề"
        )
        self.fix_small_gaps_button.setEnabled(False)
        self.fix_small_gaps_button.clicked.connect(self._fix_small_gaps)
        layout.addWidget(self.fix_small_gaps_button)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        layout.addWidget(self.refresh_button)

    def set_video_duration(self, duration_ms: int):
        self._video_duration_ms = max(0, int(duration_ms or 0))

    def set_segments(self, segments, video_duration_ms: int | None = None):
        if video_duration_ms is not None:
            self._video_duration_ms = max(0, int(video_duration_ms or 0))
        self._analysis_timer.stop()
        self._replace_snapshot(segments, "STALE")

    def mark_segments_stale(self, segments, video_duration_ms: int | None = None):
        if video_duration_ms is not None:
            self._video_duration_ms = max(0, int(video_duration_ms or 0))
        self._replace_snapshot(segments, "STALE")
        if self._segments:
            self._analysis_timer.start()

    def _replace_snapshot(self, segments, state):
        self._segments = copy.deepcopy(list(segments or []))
        self.analysis_state = "NO_SOURCE" if not self._segments else state
        self._issues = []
        self._update_summary()
        self._render_issues()

    def refresh(self):
        self._analysis_timer.stop()
        if not self._segments:
            self._replace_snapshot([], "NO_SOURCE")
            return
        self._issues = SubtitleQualityAnalyzer.analyze(
            self._segments, video_duration_ms=self._video_duration_ms
        )
        self.analysis_state = "CURRENT"
        self._update_summary()
        self._render_issues()

    def _update_summary(self):
        counts = {
            severity: sum(issue.severity is severity for issue in self._issues)
            for severity in QualitySeverity
        }
        self.summary_label.setText(
            f"{counts[QualitySeverity.ERROR]} Errors · "
            f"{counts[QualitySeverity.WARNING]} Warnings · "
            f"{counts[QualitySeverity.INFO]} Info"
        )

    def _render_issues(self):
        severity = {
            "Errors": QualitySeverity.ERROR,
            "Warnings": QualitySeverity.WARNING,
            "Info": QualitySeverity.INFO,
        }.get(self.filter_combo.currentText())
        self.issue_list.clear()
        self.issue_list.ensurePolished()
        line_h = QFontMetrics(self.issue_list.font()).lineSpacing()
        for issue in self._issues:
            if severity is not None and issue.severity is not severity:
                continue
            item_text = f"{issue.severity.name.title()} · #{issue.subtitle_index + 1} {issue.rule_id}\n{issue.message}"
            self.issue_list.addItem(item_text)
            item = self.issue_list.item(self.issue_list.count() - 1)
            item.setData(Qt.UserRole, issue.subtitle_index)
            # Compact row height avoids Windows 11 QStyle's extra vertical padding dead-zone that triggers hover prematurely.
            item.setSizeHint(QSize(0, line_h * (item_text.count("\n") + 1) + 16))
            severity_color = {
                QualitySeverity.ERROR: Theme.DANGER,
                QualitySeverity.WARNING: Theme.WARNING,
                QualitySeverity.INFO: Theme.CYAN,
            }[issue.severity]
            item.setForeground(QColor(severity_color))
        has_issues = self.issue_list.count() > 0
        self.empty_state_label.setVisible(not has_issues)
        if has_issues:
            empty_text = ""
        elif self.analysis_state == "NO_SOURCE":
            empty_text = "No active subtitles to inspect"
        elif self.analysis_state == "STALE":
            empty_text = "Subtitles changed. Refresh to reanalyze."
        else:
            empty_text = "No quality issues found"
        self.empty_state_label.setText(empty_text)
        self._update_navigation_state()

    def get_warning_issues_by_subtitle(self) -> dict[int, list[str]]:
        """Group Warning descriptions by unique sorted subtitle_index."""
        grouped: dict[int, list[str]] = {}
        for issue in self._issues:
            if issue.severity is not QualitySeverity.WARNING:
                continue
            idx = int(issue.subtitle_index)
            if not (0 <= idx < len(self._segments)):
                continue
            note = f"{issue.rule_id}: {issue.message}"
            bucket = grouped.setdefault(idx, [])
            if note not in bucket:
                bucket.append(note)
        return dict(sorted(grouped.items()))

    def _update_navigation_state(self):
        item = self.issue_list.currentItem()
        has_valid_issue = (
            self.analysis_state == "CURRENT"
            and item is not None
            and item.data(Qt.UserRole) is not None
        )
        self.jump_button.setEnabled(has_valid_issue)
        if hasattr(self, "export_warnings_button"):
            warning_map = self.get_warning_issues_by_subtitle()
            if self.analysis_state == "CURRENT":
                has_warnings = bool(warning_map)
                self.export_warnings_button.setEnabled(has_warnings)
                self.export_warnings_button.setText(
                    f"Xuất Audio && SRT ({len(warning_map)} câu Warning)"
                    if has_warnings
                    else "Xuất Audio && SRT (Warnings)"
                )
            elif self.analysis_state == "STALE" and self._segments:
                self.export_warnings_button.setEnabled(True)
                self.export_warnings_button.setText("Xuất Audio && SRT (Warnings)")
            else:
                self.export_warnings_button.setEnabled(False)
                self.export_warnings_button.setText("Xuất Audio && SRT (Warnings)")
        if hasattr(self, "fix_small_gaps_button"):
            small_gap_count = sum(1 for issue in self._issues if issue.rule_id == "gap_too_small")
            if self.analysis_state == "CURRENT":
                self.fix_small_gaps_button.setEnabled(small_gap_count > 0)
                self.fix_small_gaps_button.setText(
                    f"Auto-fix Gap nhỏ ({small_gap_count})"
                    if small_gap_count > 0
                    else "Auto-fix Gap nhỏ"
                )
            elif self.analysis_state == "STALE" and self._segments:
                self.fix_small_gaps_button.setEnabled(True)
                self.fix_small_gaps_button.setText("Auto-fix Gap nhỏ")
            else:
                self.fix_small_gaps_button.setEnabled(False)
                self.fix_small_gaps_button.setText("Auto-fix Gap nhỏ")

    def _jump_to_selected(self):
        item = self.issue_list.currentItem()
        if item is not None:
            self.jump_requested.emit(int(item.data(Qt.UserRole)))

    def _export_warnings(self):
        if self.analysis_state == "STALE" and self._segments:
            self.refresh()
        warning_map = self.get_warning_issues_by_subtitle()
        if warning_map:
            self.export_warnings_requested.emit(warning_map)

    def _fix_small_gaps(self):
        if self.analysis_state == "STALE" and self._segments:
            self.refresh()
        if any(issue.rule_id == "gap_too_small" for issue in self._issues):
            self.fix_small_gaps_requested.emit()
