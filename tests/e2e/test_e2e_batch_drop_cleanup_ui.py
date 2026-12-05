"""Real PySide6 E2E UI & Geometry tests for ExportCenterPage, SrtDropModeDialog, and QDropEvent auto-cleanup."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QDialog

from ui.Gui import MainWindow
from ui.dialogs.timing_sync_dialog import SrtDropModeDialog
from ui.pages.export_center_page import ExportCenterPage
from ui.theme import Theme

_SCRATCH_DIR = Path(
    r"C:\Users\Kuroberus\.gemini\antigravity\brain\2887971f-d158-4402-8aa1-86f26cd08227\scratch"
)


def _artifact_dir(tmp_path: Path) -> Path:
    try:
        _SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        return _SCRATCH_DIR
    except OSError:
        return tmp_path


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture
def obsidian_stylesheet(qapp):
    prev = qapp.styleSheet()
    qapp.setStyleSheet(Theme.get_global_stylesheet())
    try:
        yield
    finally:
        qapp.setStyleSheet(prev)


def _assert_spinbox_unclipped(spin, sample_text: str) -> None:
    line_edit = spin.lineEdit()
    assert line_edit is not None
    content_w = line_edit.contentsRect().width()
    text_w = spin.fontMetrics().horizontalAdvance(sample_text)
    assert spin.width() >= 110, f"SpinBox width {spin.width()} too narrow"
    assert content_w >= text_w + 8, (
        f"SpinBox lineEdit content width {content_w}px is smaller than needed for "
        f"'{sample_text}' ({text_w}px + 8px padding)"
    )


def _make_window(monkeypatch):
    monkeypatch.setattr("ui.Gui.load_settings", lambda: {})
    monkeypatch.setattr("ui.Gui.save_settings", lambda _data: None)
    win = MainWindow()
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock()
    return win


def test_e2e_export_center_cleanup_spinbox_unclipped_and_rendered(
    qapp, obsidian_stylesheet, tmp_path
):
    page = ExportCenterPage()
    try:
        page.resize(1100, 760)
        page.show()
        qapp.processEvents()

        assert page.chk_batch_drop_auto_cleanup.isChecked() is False
        assert page.spin_batch_drop_cleanup_delay_sec.value() == 20
        assert page.spin_batch_drop_cleanup_delay_sec.isEnabled() is False

        page.chk_batch_drop_auto_cleanup.setChecked(True)
        page.spin_batch_drop_cleanup_delay_sec.setValue(20)
        qapp.processEvents()

        assert page.spin_batch_drop_cleanup_delay_sec.isEnabled() is True
        _assert_spinbox_unclipped(page.spin_batch_drop_cleanup_delay_sec, "60s")

        batch_frame = page.findChild(type(page.spin_batch_drop_cleanup_delay_sec).mro()[1], "batch_frame")
        target = batch_frame if batch_frame is not None else page
        out_png = _artifact_dir(tmp_path) / "e2e_export_center_cleanup.png"
        target.grab().save(str(out_png))
        assert out_png.exists() and out_png.stat().st_size > 0
    finally:
        page.close()
        page.deleteLater()


def test_e2e_srt_drop_mode_dialog_cleanup_controls_and_geometry(
    qapp, obsidian_stylesheet, tmp_path
):
    dlg = SrtDropModeDialog(
        total_cues=5,
        matched_count=4,
        unmatched_count=1,
        existing_count=20,
        missing_in_range_count=1,
        missing_labels=["#4 (00:01:12)"],
        range_start_ms=65_000,
        range_end_ms=92_000,
        apply_timing=True,
        auto_cleanup=True,
        cleanup_delay_sec=20,
        cleanup_file_count=4,
    )
    try:
        dlg.show()
        qapp.processEvents()

        assert dlg.cleanup_row_widget.isHidden() is False
        assert "4 file" in dlg.chk_auto_cleanup.text()
        assert dlg.get_auto_cleanup() is True
        assert dlg.get_cleanup_delay_sec() == 20
        assert dlg.spin_cleanup_delay_sec.isEnabled() is True

        _assert_spinbox_unclipped(dlg.spin_cleanup_delay_sec, "60s")
        _assert_spinbox_unclipped(dlg.spin_text_only_start, "#999")

        # Toggling off disables dialog delay spinbox
        dlg.chk_auto_cleanup.setChecked(False)
        assert dlg.spin_cleanup_delay_sec.isEnabled() is False
        dlg.chk_auto_cleanup.setChecked(True)
        qapp.processEvents()

        out_png = _artifact_dir(tmp_path) / "e2e_srt_drop_dialog.png"
        dlg.grab().save(str(out_png))
        assert out_png.exists() and out_png.stat().st_size > 0
    finally:
        dlg.close()
        dlg.deleteLater()


def test_e2e_real_qdropevent_dialog_sync_cancel_undo_and_recycle(
    qapp, obsidian_stylesheet, tmp_path, monkeypatch
):
    recycled_calls: list[list[Path]] = []

    def fake_move_recycle(paths):
        ps = [Path(p) for p in paths]
        recycled_calls.append(ps)
        for p in ps:
            if p.exists():
                p.unlink()
        return ps, []

    monkeypatch.setattr("ui.Gui.move_files_to_recycle_bin", fake_move_recycle)
    monkeypatch.setattr("ui.Gui.Toast.show_info", lambda *a, **kw: None)
    monkeypatch.setattr("ui.Gui.Toast.show_warning", lambda *a, **kw: None)
    monkeypatch.setattr("ui.Gui.Toast.show_success", lambda *a, **kw: None)

    win = _make_window(monkeypatch)
    try:
        win.resize(1200, 780)
        win.show()
        qapp.processEvents()

        def _seed_segments():
            win.sub_editor.all_segments = [
                {
                    "id": "s1",
                    "stt": "1",
                    "start": "00:00:01,000",
                    "end": "00:00:04,000",
                    "start_ms": 1000,
                    "end_ms": 4000,
                    "text": "元の1",
                    "original_text": "",
                },
                {
                    "id": "s2",
                    "stt": "2",
                    "start": "00:00:05,000",
                    "end": "00:00:08,000",
                    "start_ms": 5000,
                    "end_ms": 8000,
                    "text": "元の2",
                    "original_text": "",
                },
            ]

        _seed_segments()

        srt = tmp_path / "1-1.srt"
        wav = tmp_path / "1-1.wav"
        gap = tmp_path / "gap_1-1_@00-00-00-000.wav"
        map_txt = tmp_path / "gap_1-1_map.txt"
        other_wav = tmp_path / "2-2.wav"

        def _reset_batch_files():
            # Unmatched cue time (10s..12s) forces SrtDropModeDialog to appear
            srt.write_text(
                "1\n00:00:01,000 --> 00:00:04,000\nCâu 1 mới\n\n"
                "2\n00:00:10,000 --> 00:00:12,000\nCâu chèn mới\n",
                encoding="utf-8",
            )
            wav.write_bytes(b"wav")
            gap.write_bytes(b"gap")
            map_txt.write_text("map", encoding="utf-8")
            other_wav.write_bytes(b"keep")

        def _dispatch_real_drop():
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(srt))])
            ev = QDropEvent(
                QPointF(120.0, 120.0),
                Qt.CopyAction,
                mime,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            win.dropEvent(ev)
            qapp.processEvents()

        # Case A: Cancel SrtDropModeDialog -> 0 cleanup scheduled, ExportCenter checkbox remains OFF
        _reset_batch_files()
        with monkeypatch.context() as m:
            def _reject_exec(dlg_self):
                assert dlg_self.cleanup_row_widget.isHidden() is False
                assert "4 file" in dlg_self.chk_auto_cleanup.text()
                assert dlg_self.get_auto_cleanup() is False
                return QDialog.Rejected

            m.setattr(SrtDropModeDialog, "exec", _reject_exec)
            _dispatch_real_drop()

        assert win.page_export.chk_batch_drop_auto_cleanup.isChecked() is False
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isVisible() is False

        # Case B: Toggle ON directly inside SrtDropModeDialog (15s) -> syncs back to ExportCenter & starts bar
        with monkeypatch.context() as m:
            def _accept_and_enable_cleanup(dlg_self):
                assert dlg_self.cleanup_row_widget.isHidden() is False
                dlg_self.chk_auto_cleanup.setChecked(True)
                dlg_self.spin_cleanup_delay_sec.setValue(15)
                return QDialog.Accepted

            m.setattr(SrtDropModeDialog, "exec", _accept_and_enable_cleanup)
            _dispatch_real_drop()

        assert win.page_export.chk_batch_drop_auto_cleanup.isChecked() is True
        assert win.page_export.spin_batch_drop_cleanup_delay_sec.value() == 15
        assert win.batch_cleanup_bar.isVisible() is True
        assert "4 file" in win.lbl_batch_cleanup_status.text()
        assert "15s" in win.lbl_batch_cleanup_status.text()

        out_png = _artifact_dir(tmp_path) / "e2e_cleanup_countdown_bar.png"
        win.batch_cleanup_bar.grab().save(str(out_png))
        assert out_png.exists() and out_png.stat().st_size > 0

        # Click "Hủy xóa"
        win.btn_batch_cleanup_cancel.click()
        qapp.processEvents()
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isVisible() is False
        assert recycled_calls == []

        # Case C: Re-drop -> accept -> Ctrl+Z undo auto-cancels
        _seed_segments()
        win.page_export.spin_batch_drop_cleanup_delay_sec.setValue(5)
        with monkeypatch.context() as m:
            m.setattr(SrtDropModeDialog, "exec", lambda _self: QDialog.Accepted)
            _dispatch_real_drop()

        assert len(win._pending_batch_cleanup_jobs) == 1
        assert win.undo_manager.undo() is True
        qapp.processEvents()
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isVisible() is False
        assert recycled_calls == []

        # Case D: Re-drop -> accept -> countdown reaches 0 -> exact 4 files recycled, 2-2.wav preserved
        _seed_segments()
        with monkeypatch.context() as m:
            m.setattr(SrtDropModeDialog, "exec", lambda _self: QDialog.Accepted)
            _dispatch_real_drop()

        assert len(win._pending_batch_cleanup_jobs) == 1
        for _ in range(5):
            win._on_batch_cleanup_tick()
        qapp.processEvents()
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isVisible() is False
        assert len(recycled_calls) == 1
        assert {p.name for p in recycled_calls[0]} == {
            srt.name,
            wav.name,
            gap.name,
            map_txt.name,
        }
        assert not srt.exists() and not wav.exists() and not gap.exists() and not map_txt.exists()
        assert other_wav.exists()
    finally:
        win.close()
        win.deleteLater()
