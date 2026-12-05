"""Tests for automatic Recycle Bin cleanup of dropped batch SRT and companion audio files."""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from core.media.batch_cleanup_helper import (
    collect_batch_companion_files,
    move_files_to_recycle_bin,
)
from ui.Gui import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def _make_window(monkeypatch, saved_settings_sink: list[dict] | None = None):
    monkeypatch.setattr("ui.Gui.load_settings", lambda: {})
    if saved_settings_sink is not None:
        monkeypatch.setattr("ui.Gui.save_settings", lambda data: saved_settings_sink.append(dict(data)))
    else:
        monkeypatch.setattr("ui.Gui.save_settings", lambda _data: None)
    win = MainWindow()
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock()
    return win


def test_collect_batch_companion_files_matches_strict_same_stem_only(tmp_path):
    base = "544-563"
    srt = tmp_path / f"{base}.srt"
    audio_wav = tmp_path / f"{base}.wav"
    audio_mp3 = tmp_path / f"{base}.mp3"
    gap_wav = tmp_path / f"gap_{base}.wav"
    gap_mp3 = tmp_path / f"gap_{base}.mp3"
    gap_single_wav = tmp_path / f"gap_{base}_@00-01-23-450.wav"
    gap_single_mp3 = tmp_path / f"gap_{base}_@00-02-10-005.mp3"
    gap_map = tmp_path / f"gap_{base}_map.txt"

    # Unrelated / other batch / source / subdir files that MUST NOT be matched
    other_srt = tmp_path / "564-583.srt"
    other_wav = tmp_path / "564-583.wav"
    other_gap = tmp_path / "gap_564-583_@00-02-00-000.wav"
    prefix_lookalike = tmp_path / f"{base}_backup.wav"
    source_video = tmp_path / "movie.mp4"
    subdir = tmp_path / "nested"
    subdir.mkdir()
    nested_same = subdir / f"{base}.wav"

    for p in (
        srt,
        audio_wav,
        audio_mp3,
        gap_wav,
        gap_mp3,
        gap_single_wav,
        gap_single_mp3,
        gap_map,
        other_srt,
        other_wav,
        other_gap,
        prefix_lookalike,
        source_video,
        nested_same,
    ):
        p.write_bytes(b"test")

    matched = collect_batch_companion_files(srt, include_map=True)
    matched_names = [p.name for p in matched]
    assert matched_names[0] == srt.name
    assert set(matched_names) == {
        srt.name,
        audio_wav.name,
        audio_mp3.name,
        gap_wav.name,
        gap_mp3.name,
        gap_single_wav.name,
        gap_single_mp3.name,
        gap_map.name,
    }

    matched_no_map = collect_batch_companion_files(srt, include_map=False)
    assert gap_map.name not in {p.name for p in matched_no_map}


def test_collect_batch_companion_files_respects_protected_dirs_and_files(tmp_path):
    ai_dir = tmp_path / ".ai-subtitle"
    ai_dir.mkdir()
    shadow_srt = ai_dir / "ep01_shadow.srt"
    shadow_wav = ai_dir / "ep01_shadow.wav"
    shadow_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
    shadow_wav.write_bytes(b"wav")
    assert collect_batch_companion_files(shadow_srt) == []

    proj_dir = tmp_path / "project_internal"
    proj_dir.mkdir()
    internal_srt = proj_dir / "544-563.srt"
    internal_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
    assert collect_batch_companion_files(internal_srt, protected_dirs=[proj_dir]) == []

    # Same-stem with active source video in the same folder -> refuse completely
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    video_srt = out_dir / "source_ep01.srt"
    video_mp4 = out_dir / "source_ep01.mp4"
    video_wav = out_dir / "source_ep01.wav"
    video_srt.write_text("x", encoding="utf-8")
    video_mp4.write_bytes(b"mp4")
    video_wav.write_bytes(b"wav")
    assert collect_batch_companion_files(video_srt, protected_files=[video_mp4]) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Recycle Bin only")
def test_move_files_to_recycle_bin_real_smoke(tmp_path):
    temp_file = tmp_path / "recycle_smoke_test.txt"
    temp_file.write_text("temp payload", encoding="utf-8")

    deleted, failed = move_files_to_recycle_bin([temp_file])
    assert failed == []
    assert deleted == [temp_file]
    assert not temp_file.exists()


def test_move_files_to_recycle_bin_per_file_failure_isolation(tmp_path, monkeypatch):
    f1 = tmp_path / "ok.wav"
    f2 = tmp_path / "locked.wav"
    f1.write_bytes(b"1")
    f2.write_bytes(b"2")

    def fake_recycle(path: Path):
        if path.name == "locked.wav":
            return "File is in use"
        path.unlink()
        return None

    monkeypatch.setattr("core.media.batch_cleanup_helper._recycle_single_file_windows", fake_recycle)
    deleted, failed = move_files_to_recycle_bin([f1, f2, tmp_path / "missing.wav"])
    assert deleted == [f1]
    assert failed == [(f2, "File is in use")]


def test_export_center_drop_cleanup_defaults_and_settings_persistence(qapp, monkeypatch):
    saved: list[dict] = []
    win = _make_window(monkeypatch, saved_settings_sink=saved)
    try:
        chk = win.page_export.chk_batch_drop_auto_cleanup
        spin = win.page_export.spin_batch_drop_cleanup_delay_sec
        assert chk.isChecked() is False
        assert spin.value() == 20
        assert spin.isEnabled() is False

        chk.setChecked(True)
        assert spin.isEnabled() is True
        spin.setValue(15)
        win.close()

        assert saved
        assert saved[-1]["batch_drop_auto_cleanup"] is True
        assert saved[-1]["batch_drop_cleanup_delay_sec"] == 15
    finally:
        win.deleteLater()


def test_dropped_srt_cleanup_lifecycle_off_cancel_undo_close_and_expiry(qapp, tmp_path, monkeypatch):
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
        win.sub_editor.all_segments = [
            {
                "id": "s1",
                "stt": "1",
                "start": "00:00:01,000",
                "end": "00:00:04,000",
                "start_ms": 1000,
                "end_ms": 4000,
                "text": "orig",
                "original_text": "",
            }
        ]
        srt = tmp_path / "1-1.srt"
        wav = tmp_path / "1-1.wav"
        gap = tmp_path / "gap_1-1_@00-00-00-000.wav"
        map_txt = tmp_path / "gap_1-1_map.txt"
        other_wav = tmp_path / "2-2.wav"

        def _reset_files():
            srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nDịch mới\n", encoding="utf-8")
            wav.write_bytes(b"wav")
            gap.write_bytes(b"gap")
            map_txt.write_text("map", encoding="utf-8")
            other_wav.write_bytes(b"keep")

        _reset_files()

        # 1) Feature OFF by default -> never schedules cleanup even on successful drop
        win.page_export.chk_batch_drop_auto_cleanup.setChecked(False)
        monkeypatch.setattr(win, "_import_batch_translation_from_paths", lambda *a, **kw: 1)
        assert win._handle_dropped_srt_paths([str(srt)]) == 1
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isVisible() is False

        # 2) Feature ON, but import returned 0 (cancelled / unmatched) -> never schedules
        win.page_export.chk_batch_drop_auto_cleanup.setChecked(True)
        win.page_export.spin_batch_drop_cleanup_delay_sec.setValue(20)
        monkeypatch.setattr(win, "_import_batch_translation_from_paths", lambda *a, **kw: 0)
        assert win._handle_dropped_srt_paths([str(srt)]) == 0
        assert win._pending_batch_cleanup_jobs == []

        # 3) Cancel button stops countdown and deletes 0 files
        monkeypatch.setattr(win, "_import_batch_translation_from_paths", lambda *a, **kw: 1)
        assert win._handle_dropped_srt_paths([str(srt)]) == 1
        assert len(win._pending_batch_cleanup_jobs) == 1
        assert win.batch_cleanup_bar.isHidden() is False
        win.btn_batch_cleanup_cancel.click()
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isHidden() is True
        assert recycled_calls == []
        assert srt.exists() and wav.exists() and gap.exists() and map_txt.exists()

        # 4) Undo (Ctrl+Z) auto-cancels pending cleanup
        win.page_export.chk_batch_import_apply_timing.setChecked(False)
        win.page_export.chk_batch_drop_auto_cleanup.setChecked(True)
        win.page_export.spin_batch_drop_cleanup_delay_sec.setValue(20)
        # Trigger real import in merge mode via drop wrapper by passing drop_mode
        orig_import = MainWindow._import_batch_translation_from_paths
        monkeypatch.setattr(
            win,
            "_import_batch_translation_from_paths",
            lambda paths, create_missing_timings=True, **_kw: orig_import(
                win, paths, create_missing_timings=create_missing_timings, drop_mode="merge"
            ),
        )
        assert win._handle_dropped_srt_paths([str(srt)]) == 1
        assert len(win._pending_batch_cleanup_jobs) == 1
        assert win.undo_manager.undo() is True
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isHidden() is True
        assert recycled_calls == []

        # 5) Expiry after countdown ticks moves ONLY exact companion files to Recycle Bin
        win.page_export.spin_batch_drop_cleanup_delay_sec.setValue(5)
        assert win._handle_dropped_srt_paths([str(srt)]) == 1
        assert win._pending_batch_cleanup_jobs[0]["remaining_sec"] == 5
        for _ in range(4):
            win._on_batch_cleanup_tick()
            assert len(win._pending_batch_cleanup_jobs) == 1
            assert recycled_calls == []
        win._on_batch_cleanup_tick()
        assert win._pending_batch_cleanup_jobs == []
        assert win.batch_cleanup_bar.isHidden() is True
        assert len(recycled_calls) == 1
        assert {p.name for p in recycled_calls[0]} == {
            srt.name,
            wav.name,
            gap.name,
            map_txt.name,
        }
        assert not srt.exists() and not wav.exists() and not gap.exists() and not map_txt.exists()
        assert other_wav.exists()

        # 6) closeEvent cancels pending cleanup without deleting
        _reset_files()
        assert win._handle_dropped_srt_paths([str(srt)]) == 1
        assert len(win._pending_batch_cleanup_jobs) == 1
        win.close()
        assert win._pending_batch_cleanup_jobs == []
        assert len(recycled_calls) == 1
        assert srt.exists() and wav.exists() and gap.exists() and map_txt.exists()
    finally:
        win.close()
        win.deleteLater()
