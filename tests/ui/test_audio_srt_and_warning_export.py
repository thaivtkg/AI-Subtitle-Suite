import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from ui.Gui import MainWindow
from ui.dialogs.segment_audio_export_dialog import SegmentAudioExportDialog
from ui.quality_inspector_panel import QualityInspectorPanel


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class _ImmediateExportWorker:
    def __init__(self, video_path, export_items, **kwargs):
        self.video_path = video_path
        self.export_items = list(export_items)
        self.kwargs = kwargs
        self._is_cancelled = False
        self._finished_cbs = []
        self._error_cbs = []
        self._done_cbs = []
        self.finished_signal = SimpleNamespace(connect=lambda fn: self._finished_cbs.append(fn))
        self.error_signal = SimpleNamespace(connect=lambda fn: self._error_cbs.append(fn))
        self.progress_signal = SimpleNamespace(connect=lambda _fn: None)
        self.finished = SimpleNamespace(connect=lambda fn: self._done_cbs.append(fn))

    def isRunning(self):
        return False

    def cancel(self):
        self._is_cancelled = True

    def start(self):
        merge_out = self.kwargs.get("merge_output_path")
        out_paths = [merge_out] if merge_out else [item.output_path for item in self.export_items]
        for p in out_paths:
            with open(p, "wb") as f:
                f.write(b"RIFF_FAKE_AUDIO")
        for fn in self._finished_cbs:
            fn(out_paths)
        for fn in self._done_cbs:
            fn()


def _make_export_host(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"FAKE_VIDEO")
    host = SimpleNamespace(
        _audio_export_worker=None,
        _last_audio_export_dir=str(tmp_path),
        video_player=SimpleNamespace(is_moan_filter_enabled=lambda: False),
        timeline_widget=SimpleNamespace(
            export_audio_button=MagicMock(),
            refresh_segment_focus=MagicMock(),
        ),
        sub_editor=SimpleNamespace(
            all_segments=[
                {
                    "id": "s1",
                    "stt": 1,
                    "start": 500,
                    "end": 1800,
                    "start_ms": 500,
                    "end_ms": 1800,
                    "text": "Bản đang hiển thị trên Editor #1",
                    "original_text": "Original Japanese #1",
                },
                {
                    "id": "s2",
                    "stt": 2,
                    "start": 2100,
                    "end": 3400,
                    "start_ms": 2100,
                    "end_ms": 3400,
                    "text": "Bản đang hiển thị trên Editor #2",
                    "original_text": "Original Japanese #2",
                },
                {
                    "id": "s3",
                    "stt": 3,
                    "start": 5000,
                    "end": 6200,
                    "start_ms": 5000,
                    "end_ms": 6200,
                    "text": "Bản đang hiển thị trên Editor #3",
                    "original_text": "Original Japanese #3",
                },
            ]
        ),
        _selected=[0],
    )
    host._get_selected_sub_indices = lambda: list(host._selected)
    host._resolve_active_export_video_path = lambda: str(video)
    return host


def test_unified_export_dialog_options_and_gap_toggle(qapp):
    dlg_single = SegmentAudioExportDialog(1, default_include_srt=True)
    try:
        assert dlg_single.combo_mode is None
        assert dlg_single.spin_gap_ms is None
        assert dlg_single.get_options() == {
            "audio_format": "wav",
            "merge": False,
            "merge_gap_ms": 300,
            "include_srt": True,
        }
    finally:
        dlg_single.deleteLater()

    dlg_multi = SegmentAudioExportDialog(3, default_include_srt=True, default_merge=False)
    try:
        assert dlg_multi.combo_mode is not None
        assert not dlg_multi.spin_gap_ms.isEnabled()
        dlg_multi.combo_mode.setCurrentIndex(1)  # merge
        assert dlg_multi.spin_gap_ms.isEnabled()
        dlg_multi.combo_format.setCurrentIndex(1)  # mp3
        dlg_multi.spin_gap_ms.setValue(500)
        dlg_multi.chk_include_srt.setChecked(False)
        assert dlg_multi.get_options() == {
            "audio_format": "mp3",
            "merge": True,
            "merge_gap_ms": 500,
            "include_srt": False,
        }
    finally:
        dlg_multi.deleteLater()


def test_export_audio_single_and_separate_folder_write_one_combined_srt_with_editor_text(qapp, tmp_path):
    host = _make_export_host(tmp_path)
    out_single = str(tmp_path / "single_0001.wav")

    # Cancel in dialog -> aborts before QFileDialog
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _ImmediateExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Rejected
    ), patch.object(QFileDialog, "getSaveFileName", return_value=(out_single, "WAV Audio (*.wav)")) as mock_save:
        MainWindow._on_export_segment_audio_requested(host)
        mock_save.assert_not_called()

    # Single segment + include_srt=True -> writes 1 audio + 1 SRT with Editor text & original timestamps
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _ImmediateExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": True},
    ), patch.object(QFileDialog, "getSaveFileName", return_value=(out_single, "WAV Audio (*.wav)")), patch(
        "ui.toast.Toast.show_success"
    ):
        MainWindow._on_export_segment_audio_requested(host)
        srt_text = open(str(tmp_path / "single_0001.srt"), encoding="utf-8").read()
        assert "00:00:00,500 --> 00:00:01,800" in srt_text
        assert "Bản đang hiển thị trên Editor #1" in srt_text
        assert "Original Japanese #1" not in srt_text

    # Multiple separate audio files into folder -> writes N audio files + EXACTLY 1 combined SRT!
    sep_dir = tmp_path / "separate_out"
    sep_dir.mkdir()
    host._selected = [2, 0]
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _ImmediateExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "mp3", "merge": False, "merge_gap_ms": 300, "include_srt": True},
    ), patch.object(QFileDialog, "getExistingDirectory", return_value=str(sep_dir)), patch(
        "ui.toast.Toast.show_success"
    ):
        MainWindow._on_export_segment_audio_requested(host)
        files = sorted(os.listdir(sep_dir))
        mp3_files = [f for f in files if f.endswith(".mp3")]
        srt_files = [f for f in files if f.endswith(".srt")]
        assert len(mp3_files) == 2
        assert len(srt_files) == 1
        combined_text = open(os.path.join(sep_dir, srt_files[0]), encoding="utf-8").read()
        assert "00:00:00,500 --> 00:00:01,800" in combined_text
        assert "00:00:05,000 --> 00:00:06,200" in combined_text
        assert "Bản đang hiển thị trên Editor #1" in combined_text
        assert "Bản đang hiển thị trên Editor #3" in combined_text


def test_quality_inspector_warning_export_includes_warning_notes_and_exact_timestamps(qapp, tmp_path):
    panel = QualityInspectorPanel()
    try:
        segments = [
            {
                "id": "w1",
                "stt": 1,
                "start": 0,
                "end": 1200,
                "start_ms": 0,
                "end_ms": 1200,
                "text": "A" * 52,
            },
            {
                "id": "ok",
                "stt": 2,
                "start": 2000,
                "end": 4000,
                "start_ms": 2000,
                "end_ms": 4000,
                "text": "Bình thường",
            },
            {
                "id": "w3",
                "stt": 3,
                "start": 5000,
                "end": 8000,
                "start_ms": 5000,
                "end_ms": 8000,
                "text": "C" * 48,
            },
        ]
        # Even while STALE, clicking export_warnings_button auto-refreshes and emits deduplicated warning map!
        panel.set_segments(segments)
        assert panel.export_warnings_button.isEnabled()
        emitted = []
        panel.export_warnings_requested.connect(emitted.append)
        panel.export_warnings_button.click()

        assert len(emitted) == 1
        warning_map = emitted[0]
        assert list(warning_map.keys()) == [0, 2]
        assert any("reading_speed" in n for n in warning_map[0])
        assert any("line_too_long" in n for n in warning_map[0])
        assert any("line_too_long" in n for n in warning_map[2])

        # Export separate audio files + 1 combined Warning SRT
        warn_dir = tmp_path / "warnings_out"
        warn_dir.mkdir()
        host = _make_export_host(tmp_path)
        host.sub_editor.all_segments = segments
        captured_items = []

        class _SpyImmediateWorker(_ImmediateExportWorker):
            def __init__(self, video_path, export_items, **kwargs):
                super().__init__(video_path, export_items, **kwargs)
                captured_items.extend(export_items)

        with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyImmediateWorker), patch.object(
            SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
        ), patch.object(
            SegmentAudioExportDialog,
            "get_options",
            return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": True},
        ), patch.object(QFileDialog, "getExistingDirectory", return_value=str(warn_dir)), patch(
            "ui.toast.Toast.show_success"
        ) as mock_ok:
            MainWindow._on_export_quality_warnings_requested(host, warning_map)
            mock_ok.assert_called_once()

        # Audio slices match the exact [start_ms, end_ms] of the warning subtitles
        assert [(it.stt, it.start_ms, it.end_ms) for it in captured_items] == [
            (1, 0, 1200),
            (3, 5000, 8000),
        ]

        srt_files = [f for f in os.listdir(warn_dir) if f.endswith(".srt")]
        assert len(srt_files) == 1
        assert srt_files[0].startswith("warnings_")
        srt_text = open(os.path.join(warn_dir, srt_files[0]), encoding="utf-8").read()
        assert "[WARNING #1:" in srt_text
        assert "reading_speed" in srt_text
        assert "line_too_long" in srt_text
        assert "[WARNING #3:" in srt_text
        assert "00:00:00,000 --> 00:00:01,200" in srt_text
        assert "00:00:05,000 --> 00:00:08,000" in srt_text
        assert "A" * 52 in srt_text
        assert "C" * 48 in srt_text
        assert "Bình thường" not in srt_text
    finally:
        panel.deleteLater()


def test_liquid_overlay_list_stays_pinned_and_avoids_duplicate_hover_pill(qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QListWidget
    from ui.liquid_physics import apply_liquid_overlay
    from ui.quality_inspector_panel import QualityInspectorPanel

    lw = QListWidget()
    lw.resize(320, 180)
    for i in range(15):
        lw.addItem(f"Warning · #{i + 1} line_too_long\nDòng dài nhất: {45 + i} ký tự")
    overlay = apply_liquid_overlay(lw)
    lw.show()
    qapp.processEvents()
    try:
        # Moving mouse over QListWidget must NOT activate a duplicate/lagging LiquidOverlay hover pill (QSS owns hover)
        rect3 = lw.visualItemRect(lw.item(3))
        pos3 = QPointF(rect3.center())
        ev_move = QMouseEvent(QEvent.MouseMove, pos3, pos3, Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        overlay.eventFilter(lw.viewport(), ev_move)
        assert overlay._hover_y < 0
        assert overlay._hover_alpha == 0.0

        # Active selection blob must stay pinned to (0, 0) AND snap immediately (zero drift onto wrong row) when viewport scrolls
        lw.setCurrentRow(6)
        for _ in range(60):
            overlay._update_physics()
        lw.verticalScrollBar().setValue(5)
        qapp.processEvents()
        assert overlay.x() == 0 and overlay.y() == 0
        rect6 = lw.visualItemRect(lw.item(6))
        expected_y6 = rect6.y() + rect6.height() / 2.0
        assert abs(overlay._target_y - expected_y6) < 1e-6
        assert abs(overlay._blob_y - expected_y6) < 1e-6
        assert overlay._velocity_y == 0.0

        # Deselecting while currentItem remains set (Ctrl+click / clearSelection) must immediately hide the active blob
        lw.clearSelection()
        qapp.processEvents()
        assert lw.currentItem() is not None and not lw.currentItem().isSelected()
        assert overlay._target_y < 0 and overlay._blob_y < 0

        # When the selected item scrolls completely out of the viewport, active blob clears
        lw.setCurrentRow(6)
        lw.verticalScrollBar().setValue(0)
        qapp.processEvents()
        assert overlay.x() == 0 and overlay.y() == 0
        if lw.visualItemRect(lw.item(6)).top() >= lw.viewport().height():
            assert overlay._target_y < 0 and overlay._blob_y < 0
    finally:
        lw.close()
        lw.deleteLater()

    # QualityInspectorPanel rows must use compact sizeHint (no bloated ~68px dead-zone)
    # and MUST render a single visible hover frame (fill + border) even under the global stylesheet + LiquidOverlay.
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QHoverEvent, QImage, QPainter
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    from ui.theme import Theme

    prev_qss = qapp.styleSheet()
    qapp.setStyleSheet(Theme.get_global_stylesheet())
    panel = QualityInspectorPanel()
    panel.resize(400, 480)
    panel.set_segments([{"start": i * 1000, "end": i * 1000 + 500, "text": "x" * 50} for i in range(6)])
    panel.refresh()
    panel_overlay = apply_liquid_overlay(panel.issue_list)
    panel.show()
    qapp.processEvents()
    try:
        lw_qi = panel.issue_list
        vr = lw_qi.visualItemRect(lw_qi.item(0))
        assert 40 <= vr.height() <= 56

        # Tab-focusing an unselected list must NOT paint a phantom selection blob on row 0
        lw_qi.setFocus(Qt.TabFocusReason)
        qapp.processEvents()
        panel_overlay._sync_active_target()
        assert len(lw_qi.selectedItems()) == 0
        assert panel_overlay._target_y < 0 and panel_overlay._blob_y < 0

        # Real viewport QHoverEvent must render a visible hover frame (SURFACE_SOFT fill + BORDER_MUTED border)
        vp = lw_qi.viewport()
        dpr = vp.devicePixelRatioF()
        r1 = lw_qi.visualItemRect(lw_qi.item(1))
        pos1 = QPointF(r1.center())
        qapp.sendEvent(vp, QHoverEvent(QEvent.HoverEnter, pos1, pos1, pos1))
        qapp.sendEvent(vp, QHoverEvent(QEvent.HoverMove, pos1, pos1, pos1))
        qapp.processEvents()
        vp_img = vp.grab().toImage()
        assert vp_img.pixelColor(int((r1.width() - 16) * dpr), int(r1.center().y() * dpr)).name().lower() == Theme.SURFACE_SOFT.lower()
        assert vp_img.pixelColor(int((r1.width() // 2) * dpr), int((r1.top() + 2) * dpr)).name().lower() == Theme.BORDER_MUTED.lower()

        def _paint_item(row_idx: int, state_flags) -> QImage:
            rect = lw_qi.visualItemRect(lw_qi.item(row_idx))
            img = QImage(rect.width(), rect.height(), QImage.Format_ARGB32)
            img.fill(QColor(Theme.SURFACE))
            painter = QPainter(img)
            try:
                opt = QStyleOptionViewItem()
                lw_qi.initViewItemOption(opt)
                opt.rect = QRect(0, 0, rect.width(), rect.height())
                opt.state = state_flags
                opt.text = lw_qi.item(row_idx).text()
                lw_qi.itemDelegate().paint(painter, opt, lw_qi.model().index(row_idx, 0))
            finally:
                painter.end()
            return img

        # Normal item stays transparent over Theme.SURFACE
        img_normal = _paint_item(1, QStyle.State_Enabled)
        assert img_normal.pixelColor(vr.width() - 12, vr.height() // 2).name().lower() == Theme.SURFACE.lower()

        # Hovered unselected item renders a visible rounded frame (SURFACE_SOFT fill + BORDER_MUTED 1px border)
        img_hover = _paint_item(1, QStyle.State_Enabled | QStyle.State_MouseOver)
        assert img_hover.pixelColor(vr.width() - 12, vr.height() // 2).name().lower() == Theme.SURFACE_SOFT.lower()
        assert img_hover.pixelColor(vr.width() // 2, 2).name().lower() == Theme.BORDER_MUTED.lower()
        assert img_hover.pixelColor(vr.width() - 5, vr.height() // 2).name().lower() == Theme.BORDER_MUTED.lower()

        # Selected+hovered item must NOT paint hover border over the transparent selected border (avoids double frame with LiquidOverlay)
        img_sel_hover = _paint_item(1, QStyle.State_Enabled | QStyle.State_Selected | QStyle.State_MouseOver)
        assert img_sel_hover.pixelColor(vr.width() - 12, vr.height() // 2).name().lower() == Theme.SURFACE_SOFT.lower()
        assert img_sel_hover.pixelColor(vr.width() // 2, 2).name().lower() != Theme.BORDER_MUTED.lower()

        # LiquidOverlay active blob settles to exact geometric center (0px residual error) and clears on empty list
        lw_qi.setCurrentRow(0)
        lw_qi.setCurrentRow(2)
        for _ in range(80):
            panel_overlay._update_physics()
        r2 = lw_qi.visualItemRect(lw_qi.item(2))
        assert panel_overlay._target_y == r2.y() + r2.height() / 2.0
        assert panel_overlay._blob_y == panel_overlay._target_y
        assert panel_overlay._velocity_y == 0.0
        assert panel_overlay._hover_y < 0 and panel_overlay._hover_alpha == 0.0

        panel.set_segments([])
        panel_overlay._sync_active_target()
        assert panel_overlay._target_y < 0 and panel_overlay._blob_y < 0
    finally:
        panel.close()
        panel.deleteLater()
        qapp.setStyleSheet(prev_qss)


def test_win32_reload_splash_animates_smoothly_while_main_thread_is_blocked():
    import os
    import time
    from main import _Win32ReloadSplash

    if os.name != "nt":
        pytest.skip("Windows-only native splash thread")
    splash = _Win32ReloadSplash((80, 80, 320, 220))
    assert splash.start(timeout=1.0) is True
    try:
        # Must use WS_EX_NOACTIVATE (0x08000000) so it never steals focus / deadlocks cross-thread activation
        import ctypes
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        ex_style = ctypes.windll.user32.GetWindowLongW(ctypes.c_void_p(splash._hwnd), GWL_EXSTYLE)
        assert ex_style & WS_EX_NOACTIVATE, f"Expected WS_EX_NOACTIVATE on reload splash, got 0x{ex_style:x}"
        # Block the main thread (simulating synchronous Qt reload/import work)
        time.sleep(0.45)
        frames = splash.frame_count
    finally:
        splash.close()
    assert frames >= 10, f"Expected threaded Win32 spinner to keep rendering while main thread sleeps, got {frames}"


def test_stop_window_media_resources_cleans_timers_and_players():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from main import _stop_window_media_resources

    stats_timer = MagicMock()
    transcode_worker = MagicMock()
    transcode_worker.isRunning.return_value = True
    player = MagicMock()
    vp = SimpleNamespace(
        _transcode_worker=transcode_worker,
        shutdown=MagicMock(),
        cleanup=MagicMock(),
        player=player,
        _aux_player=None,
    )
    jog = MagicMock()
    win = SimpleNamespace(
        stats_timer=stats_timer,
        video_player=vp,
        timeline_widget=SimpleNamespace(jog_engine=jog),
    )

    _stop_window_media_resources(win)
    stats_timer.stop.assert_called_once()
    transcode_worker.cancel.assert_called_once()
    transcode_worker.wait.assert_called_once_with(1000)
    vp.shutdown.assert_called_once()
    player.stop.assert_called_once()
    player.setVideoOutput.assert_called_once_with(None)
    player.setAudioOutput.assert_called_once_with(None)
    jog.stop.assert_called_once()


def test_windows_ffmpeg_hw_decode_disabled_and_video_player_shutdown_clears_sink(qapp):
    import os
    import main as app_main
    from ui.player.video_player import VideoPlayerWidget

    if os.name == "nt":
        assert os.environ.get("QT_FFMPEG_DECODING_HW_DEVICE_TYPES") == ","
        assert os.environ.get("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES") == ","

    vp = VideoPlayerWidget()
    try:
        assert vp.player is not None
        assert vp.video_item.scene() is vp.scene
        vp.shutdown()
        assert vp.player is None
        assert vp.audio_output is None
        assert vp.video_item.scene() is None
    finally:
        vp.close()
        vp.deleteLater()
        qapp.processEvents()


def test_smooth_progress_bar_animates_forward_and_returns_to_zero(qapp):
    import time
    from ui.widgets.smooth_progress_bar import SmoothProgressBar

    bar = SmoothProgressBar()
    bar.setRange(0, 100)
    bar.setFormat("0%")
    bar.resize(300, 22)
    bar.show()
    qapp.processEvents()
    try:
        # 1. Forward animation: logical value updates immediately, display value interpolates smoothly
        bar.setFormat("60% · Đã gen 6/10 câu")
        bar.setValue(60)
        assert bar.value() == 60
        assert bar.format() == "60% · Đã gen 6/10 câu"
        assert bar.display_value < 60.0

        t0 = time.perf_counter()
        saw_intermediate = False
        while time.perf_counter() - t0 < 0.8:
            qapp.processEvents()
            if 5.0 < bar.display_value < 55.0:
                saw_intermediate = True
            if abs(bar.display_value - 60.0) < 0.1:
                break
            time.sleep(0.01)
        assert saw_intermediate, "Expected smooth intermediate frames while climbing"
        assert abs(bar.display_value - 60.0) < 0.2

        # 2. Climb to 100% then return smoothly to 0% (even if setValue(0) arrives mid-climb)
        bar.setFormat("100% · Hoàn tất")
        bar.setValue(100)
        bar.setValue(0)
        bar.setFormat("0%")
        assert bar.value() == 0

        t1 = time.perf_counter()
        reached_peak = False
        saw_return_mid = False
        while time.perf_counter() - t1 < 2.2:
            qapp.processEvents()
            if bar.display_value >= 99.0:
                reached_peak = True
            if reached_peak and 5.0 < bar.display_value < 90.0:
                saw_return_mid = True
            if reached_peak and bar.display_value <= 0.05 and bar._value_anim.state() != bar._value_anim.State.Running:
                break
            time.sleep(0.01)
        assert reached_peak, "Expected bar to finish reaching 100% before retracting"
        assert saw_return_mid, "Expected smooth retracting frames from 100% back to 0%"
        assert bar.display_value <= 0.1
        assert not bar._shimmer_timer.isActive()
    finally:
        bar.close()


def test_smooth_progress_bar_inside_qprogressdialog_updates_via_cpp_setvalue(qapp):
    import time
    from PySide6.QtWidgets import QProgressDialog
    from ui.widgets.smooth_progress_bar import SmoothProgressBar

    dlg = QProgressDialog("Đang xử lý...", "Hủy", 0, 100)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    bar = SmoothProgressBar.attach_to_dialog(dlg, height=16, text_visible=False)
    dlg.show()
    qapp.processEvents()
    try:
        # Calls C++ QProgressDialog::setValue -> non-virtual QProgressBar::setValue -> valueChanged
        dlg.setValue(25)
        assert bar.value() == 25
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < 0.7:
            qapp.processEvents()
            if abs(bar.display_value - 25.0) < 0.1:
                break
            time.sleep(0.01)
        assert abs(bar.display_value - 25.0) < 0.2
    finally:
        dlg.close()


def test_batch_scan_updates_editor_table_and_timeline_live_per_segment(qapp, tmp_path):
    from unittest.mock import MagicMock, patch
    from ui.Gui import MainWindow

    fake_video = tmp_path / "demo.mp4"
    fake_video.write_bytes(b"fake")

    win = MainWindow()
    try:
        win.sub_editor.all_segments = [
            {"id": "s1", "stt": "1", "start": "00:00:01,000", "end": "00:00:02,000", "text": ""},
            {"id": "s2", "stt": "2", "start": "00:00:03,000", "end": "00:00:04,000", "text": ""},
            {"id": "s3", "stt": "3", "start": "00:00:05,000", "end": "00:00:06,000", "text": ""},
        ]
        win.sub_editor.current_index = 0
        win.sub_editor.render_page()
        assert win.sub_editor.table.item(0, win.sub_editor.COL_TEXT).text() == "[ Chưa có nội dung ]"
        assert win.sub_editor.table.item(1, win.sub_editor.COL_TEXT).text() == "[ Chưa có nội dung ]"

        win.get_current_video_path = MagicMock(return_value=str(fake_video))
        win.timeline_controller.sync_from_editor_segments = MagicMock()

        with patch("core.asr.SegmentScanWorker.BatchSegmentScanWorker.start"):
            win._on_batch_segment_scan_requested([0, 1, 2])
            worker = win._batch_scan_worker
            assert worker is not None

            # Emit segment 1 & 2 completed BEFORE worker finishes (mid-batch!)
            worker.segment_completed_signal.emit("s1", "こんにちは")
            worker.segment_completed_signal.emit("s2", "ありがとう")
            qapp.processEvents()

            assert win.sub_editor.table.item(0, win.sub_editor.COL_TEXT).text() == "こんにちは"
            assert win.sub_editor.table.item(1, win.sub_editor.COL_TEXT).text() == "ありがとう"
            assert win.sub_editor.table.item(2, win.sub_editor.COL_TEXT).text() == "[ Chưa có nội dung ]"
            assert win.sub_editor.current_editor.text_edit.toPlainText() == "こんにちは"
            assert win.timeline_controller.sync_from_editor_segments.call_count >= 2

            # Cleanly close dialog
            worker.finished_signal.emit()
            qapp.processEvents()
    finally:
        win.close()


def test_gap_export_dialog_hides_srt_checkbox_and_shrinks_compactly(qapp):
    dlg_with_srt = SegmentAudioExportDialog(1, show_srt_option=True)
    dlg_no_srt = SegmentAudioExportDialog(
        1,
        show_srt_option=False,
        title="Xuất Audio khoảng trống",
        summary_text="Xuất 1 khoảng trống giữa 2 đoạn sub đã chọn · Chế độ âm thanh: âm thanh gốc",
    )
    dlg_multi_with_srt = SegmentAudioExportDialog(3, show_srt_option=True)
    dlg_multi_no_srt = SegmentAudioExportDialog(
        3,
        show_srt_option=False,
        title="Xuất Audio khoảng trống",
        merge_mode_label="Gộp thành 1 file theo thứ tự",
    )
    try:
        assert not dlg_with_srt.chk_include_srt.isHidden()
        assert dlg_no_srt.chk_include_srt.isHidden()
        assert dlg_no_srt.get_options()["include_srt"] is False
        assert dlg_no_srt.minimumSizeHint().height() < dlg_with_srt.minimumSizeHint().height()

        assert dlg_multi_no_srt.chk_include_srt.isHidden()
        assert dlg_multi_no_srt.combo_mode is not None
        assert dlg_multi_no_srt.spin_gap_ms is not None
        assert dlg_multi_no_srt.get_options()["include_srt"] is False
        assert dlg_multi_no_srt.minimumSizeHint().height() < dlg_multi_with_srt.minimumSizeHint().height()
    finally:
        for d in (dlg_with_srt, dlg_no_srt, dlg_multi_with_srt, dlg_multi_no_srt):
            d.deleteLater()


def test_timeline_export_audio_button_menu_for_single_vs_multi_selection(qapp):
    from core.timeline.timeline_data_provider import TimelineDataProvider
    from ui.player.timeline_widget import TimelineWidget

    tl = TimelineWidget()
    try:
        dp = TimelineDataProvider()
        dp.load_runtime_data(
            [
                {"id": "s1", "start_ms": 500, "end_ms": 1800, "text": "Sub 1"},
                {"id": "s2", "start_ms": 2400, "end_ms": 3400, "text": "Sub 2"},
                {"id": "s3", "start_ms": 3400, "end_ms": 4200, "text": "Sub 3"},
            ],
            10000,
        )
        tl.load_project_data(10000, dp.get_all_segments(), [])
        emitted_sub = []
        emitted_gap = []
        tl.export_audio_requested.connect(lambda: emitted_sub.append(True))
        tl.export_gap_audio_requested.connect(lambda: emitted_gap.append(True))

        # Single selection -> emits export_audio_requested directly, no menu
        tl.container.track.set_selection({"s1"})
        tl.refresh_segment_focus()
        tl.export_audio_button.click()
        assert emitted_sub == [True]
        assert emitted_gap == []
        assert tl._export_audio_menu is None

        # Multi-selection with 1 positive gap (s1 -> s2) -> opens menu with 2 actions
        tl.container.track.set_selection({"s1", "s2"})
        tl.refresh_segment_focus()
        assert "2" in tl.export_audio_button.text()
        tl.export_audio_button.click()
        menu = tl._export_audio_menu
        assert menu is not None
        actions = menu.actions()
        assert len(actions) == 2
        assert "khoảng giữa" in actions[1].text().lower()
        assert actions[1].isEnabled()
        actions[1].trigger()
        assert emitted_gap == [True]
        menu.close()

        # Multi-selection touching with 0ms gap (s2 -> s3) -> gap action disabled
        tl.container.track.set_selection({"s2", "s3"})
        tl.refresh_segment_focus()
        tl.export_audio_button.click()
        menu2 = tl._export_audio_menu
        assert menu2 is not None
        assert not menu2.actions()[1].isEnabled()
        menu2.close()
    finally:
        if tl._export_audio_menu is not None:
            tl._export_audio_menu.close()
        tl.close()


def test_inter_segment_gap_audio_export_two_subs_and_multi_subs_split_merge(qapp, tmp_path):
    import array
    import subprocess
    import time
    import wave
    from core.runtime.runtime_paths import RuntimePaths

    # Build a 5-second test WAV/MP4 audio source via FFmpeg for real merge duration verification
    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    sample_mp4 = tmp_path / "gap_sample.mp4"
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=5",
            "-c:a",
            "aac",
            str(sample_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    host = _make_export_host(tmp_path)
    host._resolve_active_export_video_path = lambda: str(sample_mp4)
    host.sub_editor.all_segments = [
        {"id": "s1", "stt": 1, "start_ms": 500, "end_ms": 1200, "text": "Sub 1"},
        {"id": "s2", "stt": 2, "start_ms": 1200, "end_ms": 1800, "text": "Sub 2"},
        {"id": "s3", "stt": 3, "start_ms": 2300, "end_ms": 3000, "text": "Sub 3"},
        {"id": "s4", "stt": 4, "start_ms": 3600, "end_ms": 4200, "text": "Sub 4"},
    ]

    # Case A: 2 subs with positive gap (s2: 1200..1800, s3: 2300..3000) -> 1 gap (1800..2300), default name gap_2-3.wav, no SRT
    host._selected = [2, 1]
    captured_items = []
    captured_dlg_kwargs = {}

    class _SpyImmediateWorker(_ImmediateExportWorker):
        def __init__(self, video_path, export_items, **kwargs):
            super().__init__(video_path, export_items, **kwargs)
            captured_items.extend(export_items)

    orig_init = SegmentAudioExportDialog.__init__

    def _spy_init(self_dlg, segment_count, **kwargs):
        captured_dlg_kwargs["segment_count"] = segment_count
        captured_dlg_kwargs.update(kwargs)
        orig_init(self_dlg, segment_count, **kwargs)

    out_single_gap = str(tmp_path / "gap_2-3.wav")
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyImmediateWorker), patch.object(
        SegmentAudioExportDialog, "__init__", _spy_init
    ), patch.object(SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        # Even if include_srt were True from a mock, show_srt_option=False must suppress SRT!
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": True},
    ), patch.object(
        QFileDialog, "getSaveFileName", return_value=(out_single_gap, "WAV Audio (*.wav)")
    ) as mock_save, patch("ui.toast.Toast.show_success") as mock_ok:
        MainWindow._on_export_inter_segment_gap_audio_requested(host)
        mock_ok.assert_called_once()
        suggested_path = mock_save.call_args[0][2]
        assert os.path.basename(suggested_path) == "gap_2-3.wav"

    assert captured_dlg_kwargs["segment_count"] == 1
    assert captured_dlg_kwargs["show_srt_option"] is False
    assert [(it.start_ms, it.end_ms) for it in captured_items] == [(1800, 2300)]
    assert not os.path.exists(str(tmp_path / "gap_2-3.srt"))

    # Case B1: 4 subs including 0ms touching pair (s1..s2 skipped) -> 2 gaps (1800..2300, 3000..3600), split into folder
    sep_dir = tmp_path / "gap_split"
    sep_dir.mkdir()
    host._selected = [0, 1, 2, 3]
    captured_items.clear()
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyImmediateWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": False},
    ), patch.object(QFileDialog, "getExistingDirectory", return_value=str(sep_dir)), patch(
        "ui.toast.Toast.show_success"
    ) as mock_ok:
        MainWindow._on_export_inter_segment_gap_audio_requested(host)
        mock_ok.assert_called_once()

    assert [(it.start_ms, it.end_ms) for it in captured_items] == [(1800, 2300), (3000, 3600)]
    split_files = sorted(os.listdir(sep_dir))
    assert len([f for f in split_files if f.startswith("gap_") and f.endswith(".wav")]) == 2
    assert [f for f in split_files if f.endswith(".srt")] == []

    # Case B2: Merge mode using REAL SegmentAudioExportWorker -> Continuous Context merges (1800..2300) & (3000..3600)
    # separated by 700ms s3 into 1 continuous block [800..4600] (~3.8s <= 60s) -> renamed _@00-00-00-800.wav, NO _map.txt
    merged_gap_wav = str(tmp_path / "gap_1-4.wav")
    expected_renamed_gap = tmp_path / "gap_1-4_@00-00-00-800.wav"
    with patch.object(SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": True, "merge_gap_ms": 400, "include_srt": False},
    ), patch.object(
        QFileDialog, "getSaveFileName", return_value=(merged_gap_wav, "WAV Audio (*.wav)")
    ) as mock_save, patch("ui.toast.Toast.show_success") as mock_ok, patch(
        "ui.toast.Toast.show_warning"
    ) as mock_warn:
        MainWindow._on_export_inter_segment_gap_audio_requested(host)
        t0 = time.time()
        while host._audio_export_worker is not None and time.time() - t0 < 20:
            qapp.processEvents()
            time.sleep(0.05)
        assert mock_warn.call_count == 0
        assert mock_ok.call_count == 1
        assert os.path.basename(mock_save.call_args[0][2]) == "gap_1-4.wav"
        assert expected_renamed_gap.is_file()
        assert not (tmp_path / "gap_1-4_map.txt").exists()
        with wave.open(str(expected_renamed_gap), "rb") as wf:
            sr = wf.getframerate()
            nframes = wf.getnframes()
            dur_s = nframes / float(sr)
            assert 3.65 <= dur_s <= 3.95

    # Case C: Touching subs only (s1: 500..1200, s2: 1200..1800) -> 0 gaps -> Toast.show_info, dialog NOT opened
    host._selected = [0, 1]
    with patch.object(SegmentAudioExportDialog, "exec") as mock_exec, patch(
        "ui.toast.Toast.show_info"
    ) as mock_info:
        MainWindow._on_export_inter_segment_gap_audio_requested(host)
        mock_info.assert_called_once()
        mock_exec.assert_not_called()


def test_separate_gap_audio_plus_subtitle_audio_and_srt_in_segment_export(qapp, tmp_path):
    """SegmentAudioExportDialog chk_export_gaps exports a separate gap_*.wav alongside main audio + SRT."""
    from pathlib import Path
    from core.media.segment_audio_exporter import SegmentAudioExportWorker

    dlg = SegmentAudioExportDialog(3, default_include_srt=True, default_merge=True)
    dlg_hidden = SegmentAudioExportDialog(3, show_srt_option=False)
    try:
        assert dlg.chk_export_gaps.objectName() == "chk_export_include_gaps"
        assert dlg.chk_export_gaps.isVisibleTo(dlg) is True
        assert dlg.chk_export_gaps.isChecked() is False
        assert dlg.is_export_gaps_checked() is False
        assert dlg.get_options() == {
            "audio_format": "wav",
            "merge": True,
            "merge_gap_ms": 300,
            "include_srt": True,
        }

        dlg.chk_export_gaps.setChecked(True)
        assert dlg.is_export_gaps_checked() is True
        assert dlg.get_options() == {
            "audio_format": "wav",
            "merge": True,
            "merge_gap_ms": 300,
            "include_srt": True,
            "export_gaps": True,
        }
        assert dlg_hidden.is_export_gaps_checked() is False
    finally:
        dlg.deleteLater()
        dlg_hidden.deleteLater()

    fake_video = tmp_path / "ep.mp4"
    fake_video.write_bytes(b"mp4")
    out_wav = str(tmp_path / "1-3.wav")
    host = SimpleNamespace(
        _audio_export_worker=None,
        _last_audio_export_dir=str(tmp_path),
        sub_editor=SimpleNamespace(
            all_segments=[
                {"stt": "1", "start_ms": 500, "end_ms": 1800, "text": "Câu 1"},
                {"stt": "2", "start_ms": 2300, "end_ms": 3000, "text": "Câu 2"},
                {"stt": "3", "start_ms": 3600, "end_ms": 4800, "text": "Câu 3"},
            ],
            time_str_to_ms=lambda v: int(v),
        ),
        _resolve_active_export_video_path=lambda: str(fake_video),
    )

    merge_calls = []
    smart_gap_calls = []

    def _fake_export_merged(
        video_path,
        segs,
        output_path,
        *,
        audio_format="wav",
        progress_cb=None,
        is_cancelled=None,
        gap_ms=300,
        edge_fade_ms=8,
        audio_filter=None,
        transition_tick=False,
    ):
        merge_calls.append((list(segs), output_path, audio_format, transition_tick))
        Path(output_path).write_bytes(b"RIFF")
        return output_path

    def _fake_smart_gap(
        video_path,
        gap_spans,
        output_path,
        *,
        audio_format="wav",
        progress_cb=None,
        is_cancelled=None,
        tick_sep_ms=500,
        edge_fade_ms=0,
        audio_filter=None,
        min_gap_ms=1,
        context_ms=1000,
        map_min_duration_ms=60_000,
        video_duration_ms=0,
        transition_tick=False,
        **_extra,
    ):
        smart_gap_calls.append(
            (list(gap_spans), output_path, audio_format, tick_sep_ms, edge_fade_ms, min_gap_ms, context_ms, map_min_duration_ms, transition_tick)
        )
        out_p = Path(output_path)
        renamed = out_p.with_name(f"{out_p.stem}_@00-00-00-800{out_p.suffix}")
        renamed.write_bytes(b"RIFF")
        return str(renamed), ""

    class _SyncWorker(SegmentAudioExportWorker):
        def start(self):
            self.run()

    records = [
        (1, 500, 1800, "Câu 1", []),
        (2, 2300, 3000, "Câu 2", []),
        (3, 3600, 4800, "Câu 3", []),
    ]
    with patch("core.media.segment_audio_exporter.export_merged_segments_audio", side_effect=_fake_export_merged), \
         patch("core.media.gap_export_helper.export_smart_gap_audio_and_map", side_effect=_fake_smart_gap), \
         patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SyncWorker), \
         patch.object(SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted), \
         patch.object(SegmentAudioExportDialog, "get_options", return_value={
             "audio_format": "wav", "merge": True, "merge_gap_ms": 300, "include_srt": True, "export_gaps": True,
         }), \
         patch.object(QFileDialog, "getSaveFileName", return_value=(out_wav, "WAV Audio (*.wav)")), \
         patch("ui.toast.Toast.show_success") as mock_ok:
        MainWindow._run_segment_audio_and_srt_export(host, records, default_include_srt=True)
        mock_ok.assert_called_once()

    assert len(merge_calls) == 1
    assert len(smart_gap_calls) == 1
    main_segs, main_path, main_fmt, main_tick = merge_calls[0]
    gap_spans, gap_path, gap_fmt, gap_tick_sep, gap_fade, gap_min, gap_ctx, gap_map_min, gap_tick = smart_gap_calls[0]
    assert main_path == str(tmp_path / "1-3.wav")
    assert main_fmt == "wav"
    assert main_tick is False
    assert main_segs == [(1, 500, 1800), (2, 2300, 3000), (3, 3600, 4800)]
    assert gap_path == str(tmp_path / "gap_1-3.wav")
    assert gap_fmt == "wav"
    assert (gap_tick_sep, gap_fade, gap_min, gap_ctx, gap_map_min, gap_tick) == (500, 0, 1, 1000, 60_000, False)
    assert gap_spans == [(1, 2, 1800, 2300), (2, 3, 3000, 3600)]
    assert (tmp_path / "1-3.wav").is_file()
    assert (tmp_path / "gap_1-3_@00-00-00-800.wav").is_file()
    assert not (tmp_path / "gap_1-3_map.txt").exists()
    assert "Đã gộp và xuất 3 đoạn" in mock_ok.call_args[0][1]
    assert "gap_1-3_@00-00-00-800.wav" in mock_ok.call_args[0][1]
    assert "_map.txt" not in mock_ok.call_args[0][1]
    srt_text = (tmp_path / "1-3.srt").read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:01,800" in srt_text
    assert "00:00:02,300 --> 00:00:03,000" in srt_text
    assert "00:00:03,600 --> 00:00:04,800" in srt_text


def test_export_center_batch_separate_gap_file_preview_export_and_persists(qapp, tmp_path):
    """ExportCenterPage chk_batch_export_include_gaps previews + exports separate gap_*.wav alongside audio + SRT and persists."""
    from pathlib import Path
    from core.media.segment_audio_exporter import SegmentAudioExportWorker

    saved_store = {}

    def _fake_load():
        return dict(saved_store)

    def _fake_save(data):
        saved_store.clear()
        saved_store.update(data)

    fake_video = tmp_path / "clip.mp4"
    fake_video.write_bytes(b"mp4")

    with patch("ui.Gui.load_settings", side_effect=_fake_load), \
         patch("ui.Gui.save_settings", side_effect=_fake_save):
        win = MainWindow()
        try:
            assert win.page_export.chk_batch_export_include_gaps.isEnabled() is False
            assert win.page_export.chk_batch_export_include_gaps.isChecked() is False

            win.queue_mgr.add_video(str(fake_video))
            win.queue_mgr.set_active(str(fake_video))
            win.page_export.out_edit.setText(str(tmp_path))
            win.sub_editor.all_segments = [
                {"id": "s1", "stt": "1", "start": "00:00:00,500", "end": "00:00:01,800", "text": "おはよう"},
                {"id": "s2", "stt": "2", "start": "00:00:02,600", "end": "00:00:03,900", "text": "こんばんは"},
            ]
            win.page_export.update_translation_progress(1, 2, 0)

            win.page_export.chk_batch_export_audio.setChecked(True)
            assert win.page_export.chk_batch_export_include_gaps.isEnabled() is True
            win.page_export.chk_batch_export_include_gaps.setChecked(True)
            assert "1-2.srt + 1-2.wav + gap_1-2.wav (+ map nếu gap dài)" in win.page_export.lbl_batch_filename_preview.text()

            merged_calls = []
            smart_gap_calls = []

            def _fake_export_merged(
                video_path,
                segs,
                output_path,
                *,
                audio_format="wav",
                progress_cb=None,
                is_cancelled=None,
                gap_ms=300,
                edge_fade_ms=8,
                audio_filter=None,
            ):
                merged_calls.append((list(segs), output_path, audio_format))
                Path(output_path).write_bytes(b"RIFF")
                return output_path

            def _fake_smart_gap(
                video_path,
                gap_spans,
                output_path,
                *,
                audio_format="wav",
                progress_cb=None,
                is_cancelled=None,
                tick_sep_ms=500,
                edge_fade_ms=0,
                audio_filter=None,
                min_gap_ms=1,
                context_ms=1000,
                map_min_duration_ms=60_000,
                video_duration_ms=0,
                transition_tick=False,
                **_extra,
            ):
                smart_gap_calls.append(
                    (list(gap_spans), output_path, audio_format, tick_sep_ms, edge_fade_ms, min_gap_ms, context_ms, map_min_duration_ms, transition_tick)
                )
                out_p = Path(output_path)
                renamed = out_p.with_name(f"{out_p.stem}_@00-00-00-800{out_p.suffix}")
                renamed.write_bytes(b"RIFF")
                return str(renamed), ""

            class _SyncBatchWorker(SegmentAudioExportWorker):
                def start(self):
                    self.run()

            def _accept(_parent, _title, default_path, _flt):
                return (default_path, "SRT Files (*.srt)")

            with patch("core.media.segment_audio_exporter.export_merged_segments_audio", side_effect=_fake_export_merged), \
                 patch("core.media.gap_export_helper.export_smart_gap_audio_and_map", side_effect=_fake_smart_gap), \
                 patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SyncBatchWorker), \
                 patch.object(QFileDialog, "getSaveFileName", side_effect=_accept), \
                 patch("PySide6.QtWidgets.QProgressDialog.show"), \
                 patch("ui.toast.Toast.show_success") as mock_ok:
                win._on_export_batch_translation_requested(1, 2)
                mock_ok.assert_called_once()

            assert len(merged_calls) == 1
            assert merged_calls[0] == (
                [(1, 500, 1800), (2, 2600, 3900)],
                str(tmp_path / "1-2.wav"),
                "wav",
            )
            assert smart_gap_calls == [([(1, 2, 1800, 2600)], str(tmp_path / "gap_1-2.wav"), "wav", 500, 0, 1, 1000, 60_000, False)]
            assert (tmp_path / "1-2.wav").is_file()
            assert (tmp_path / "gap_1-2_@00-00-00-800.wav").is_file()
            assert not (tmp_path / "gap_1-2_map.txt").exists()
            assert "_map.txt" not in mock_ok.call_args[0][1]
            srt_content = (tmp_path / "1-2.srt").read_text(encoding="utf-8")
            assert "00:00:00,500 --> 00:00:01,800" in srt_content
            assert "00:00:02,600 --> 00:00:03,900" in srt_content

            win.close()
        finally:
            win.deleteLater()

        assert saved_store.get("batch_export_include_gaps") is True

        win2 = MainWindow()
        try:
            assert win2.page_export.chk_batch_export_include_gaps.isChecked() is True
        finally:
            win2.close()
            win2.deleteLater()
