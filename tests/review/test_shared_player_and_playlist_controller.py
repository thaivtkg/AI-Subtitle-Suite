"""Phase 2 Qt/pytest-qt verification for SharedPlaybackCoordinator & ReviewPlaylistController.

Covers Subtitle Final Review V1.1 Checklist items 1–6:
- Exact object identity of VideoPlayerWidget, QMediaPlayer, and QVideoSink across 100 tab switches
- Mode NONE strict silence (Space, set_position, play_segment, filtered audio & transcode callbacks)
- Workspace <-> Review context persistence (position, rate, volume, mute — never auto-play/unmute)
- PiP auto-dock on leaving Workspace & normal PiP recovery upon return
- ReviewPlaylistController async seek state machine: forward/backward/near-target/stale events/
  double-completion latch/timeout ERROR without skipping block/last block FINISHED/scrub debounce
"""

from __future__ import annotations

from unittest.mock import MagicMock

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeyEvent
from PySide6.QtMultimedia import QMediaPlayer
import pytest

from core.media.playback_coordinator import PlaybackMode
from core.review.playlist_controller import PlaylistState, ReviewPlaylistController
from core.review.preview_playlist import build_playlist_from_blocks
from ui.Gui import MainWindow
from ui.player.video_player import VideoPlayerWidget


def _mock_project_service(tmp_path):
    svc = MagicMock()
    svc.project_dir = str(tmp_path)
    svc.current_project = None
    return svc


def test_shared_player_single_instance_identity_across_100_switches(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        vp = win.video_player
        main_player = vp.player
        video_sink = vp.video_item.videoSink()

        # Simulate loaded source (without touching real disk/decoder)
        sample_mp4 = tmp_path / "sample.mp4"
        sample_mp4.write_bytes(b"mp4")
        dummy_url = QUrl.fromLocalFile(str(sample_mp4))
        vp._original_video_path = str(sample_mp4)
        vp._playback_video_path = str(sample_mp4)
        win.sub_editor.all_segments = [
            {"id": "seg_00001", "start_ms": 0, "end_ms": 1500, "text": "Sample"},
        ]
        set_source_calls = []
        orig_set_source = main_player.setSource
        monkeypatch.setattr(main_player, "setSource", lambda u: (set_source_calls.append(u), orig_set_source(u)))

        # Only ONE VideoPlayerWidget exists in the entire MainWindow
        all_vps = win.findChildren(VideoPlayerWidget)
        assert len(all_vps) == 1
        assert all_vps[0] is vp

        # V1.3 Lease + Navigation across Workspace (1), Empty Review (10), Send Review, Export (5), Locked Workspace (1), End Review -> 100 steps
        sequence = [1, 10, 0, 1, "send_review", 5, 1, 10, "end_review", 1]
        for step in range(100):
            nav_id = sequence[step % len(sequence)]
            if nav_id == "send_review":
                win._on_send_to_review_requested(["seg_00001"])
            elif nav_id == "end_review":
                win._end_review_session_and_release_player(return_to_workspace=False, skip_unsaved_prompt=True)
            else:
                win.switch_page(nav_id, animate=False)
            assert win.video_player is vp
            assert win.video_player.player is main_player
            assert win.video_player.video_item.videoSink() is video_sink
            coord = win.playback_coordinator
            if nav_id == "send_review" or (nav_id == 10 and coord.is_review_owner()):
                assert coord.mode == PlaybackMode.REVIEW
                assert win.video_stack.parentWidget() is win.page_subtitle_review.review_player_host
                assert win.video_stack.currentIndex() == 0
            elif nav_id == 1 and not coord.is_review_owner():
                assert coord.mode == PlaybackMode.WORKSPACE
                assert win.video_stack.parentWidget() is win.workspace_player_host
                assert win.video_stack.currentIndex() == 0
            else:
                assert coord.mode == PlaybackMode.NONE
                assert win.video_stack.currentIndex() == 0

        # Switching tabs NEVER calls setSource / reloads decoder!
        assert set_source_calls == []
        assert len(win.findChildren(VideoPlayerWidget)) == 1
    finally:
        win.close()


def test_mode_none_strict_silence_and_stale_callbacks_blocked(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.switch_page(1, animate=False)
        vp = win.video_player
        play_calls = []
        monkeypatch.setattr(vp.player, "play", lambda: play_calls.append("play"))
        monkeypatch.setattr(vp.player, "isPlaying", lambda: False)

        # Enter Export Center -> Mode NONE
        win.switch_page(5, animate=False)
        assert win.playback_coordinator.mode == PlaybackMode.NONE
        assert vp.get_playback_mode() == "none"

        # 1. Space key / shortcut in NONE does nothing
        win._toggle_playback_shortcut()
        vp.toggle_playback()
        # 2. Delayed segment play / focus / slider release in NONE do nothing
        vp.play_segment(1000, 3000)
        vp.focus_segment(1000, 3000)
        vp._was_playing_before_scrub = True
        vp._on_slider_released()
        # 3. Stale filtered audio / transcode callbacks in NONE NEVER auto-play
        vp._original_video_path = str(tmp_path / "a.mp4")
        vp._moan_filter_enabled = True
        vp._segment_bounds = (1000, 3000)
        vp._filtered_audio_job_id = 7
        vp._pending_segment_play = (7, 1000, 3000)
        vp._on_filtered_audio_failed(7, "err")
        vp._on_transcode_finished(str(tmp_path / "a.mp4"), str(tmp_path / "a_fast.mp4"))

        assert play_calls == []
    finally:
        win.close()


def test_pip_auto_docks_on_leaving_workspace_and_restores_cleanly(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.switch_page(1, animate=False)
        sample_mp4 = tmp_path / "pip_sample.mp4"
        sample_mp4.write_bytes(b"mp4")
        win.video_player._original_video_path = str(sample_mp4)
        win.sub_editor.all_segments = [
            {"id": "seg_00001", "start_ms": 0, "end_ms": 1500, "text": "PiP"},
        ]
        win.detach_pip_video()
        assert win.video_stack.currentIndex() == 1
        assert win.pip_window.isVisible()

        # Direct open of Review OR explicit send -> PiP must close and stack index must reset to 0
        win.switch_page(10, animate=False)
        assert not win.pip_window.isVisible()
        assert win.video_stack.currentIndex() == 0

        # Active Review via send -> PiP remains blocked (V1.1/V1.2 disable PiP in Review)
        win._on_send_to_review_requested(["seg_00001"])
        win.toggle_pip_video()
        assert not win.pip_window.isVisible()
        assert win.video_stack.currentIndex() == 0

        # Moving to Workspace while Review owns lease STILL blocks PiP; releasing Review restores PiP cleanly
        win.switch_page(1, animate=False)
        win.toggle_pip_video()
        assert not win.pip_window.isVisible()

        win._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
        win.toggle_pip_video()
        assert win.pip_window.isVisible()
        assert win.video_stack.currentIndex() == 1
        win.dock_pip_video()
        assert not win.pip_window.isVisible()
        assert win.video_stack.currentIndex() == 0
    finally:
        win.close()


def test_workspace_review_preserves_mute_volume_rate_and_never_autoplays(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("ui.Gui.save_settings", lambda *_a, **_kw: None)
    win = MainWindow(
        project_service=_mock_project_service(tmp_path),
        media_import_service=MagicMock(),
    )
    qtbot.addWidget(win)
    try:
        win.switch_page(1, animate=False)
        vp = win.video_player
        v_mp4 = tmp_path / "v.mp4"
        v_mp4.write_bytes(b"mp4")
        vp._original_video_path = str(v_mp4)
        win.sub_editor.all_segments = [
            {"id": "seg_00001", "start_ms": 0, "end_ms": 1500, "text": "Line 1"},
        ]
        vp.slider_volume.setValue(45)
        vp.audio_output.setMuted(True)
        vp.player.setPlaybackRate(1.5)
        vp._moan_filter_enabled = True

        play_calls = []
        monkeypatch.setattr(vp.player, "play", lambda: play_calls.append("play"))

        # Explicit send to Review: rate=1.0, mute stays True (never forced unmute), workspace slider hidden
        win._on_send_to_review_requested(["seg_00001"])
        assert win.playback_coordinator.mode == PlaybackMode.REVIEW
        assert vp.player.playbackRate() == pytest.approx(1.0)
        assert vp.audio_output.isMuted() is True
        assert vp.slider_volume.value() == 45
        assert vp.slider_seek.isHidden() is True
        assert vp.btn_pip.isHidden() is True
        assert play_calls == []

        # Explicit release back to Workspace: rate=1.5, mute stays True, moan_filter_enabled restored, controls visible
        win._end_review_session_and_release_player(return_to_workspace=True, skip_unsaved_prompt=True)
        assert vp.player.playbackRate() == pytest.approx(1.5)
        assert vp.audio_output.isMuted() is True
        assert vp._moan_filter_enabled is True
        assert vp.slider_seek.isHidden() is False
        assert vp.btn_pip.isHidden() is False
        assert play_calls == []
    finally:
        win.close()


def test_playlist_controller_state_machine_stale_events_completion_timeout_and_debounce(qtbot, monkeypatch):
    vp = VideoPlayerWidget()
    qtbot.addWidget(vp)
    try:
        vp.set_playback_mode("review", epoch=1)
        vp._original_video_path = "C:/fake/video.mp4"

        backend_pos = [0]
        play_calls = []
        pause_calls = []
        seek_calls = []

        monkeypatch.setattr(vp.player, "position", lambda: backend_pos[0])
        monkeypatch.setattr(vp.player, "setPosition", lambda p: seek_calls.append(int(p)))
        monkeypatch.setattr(vp.player, "play", lambda: play_calls.append("play"))
        monkeypatch.setattr(vp.player, "pause", lambda: pause_calls.append("pause"))

        ctrl = ReviewPlaylistController(vp, seek_timeout_ms=120, scrub_debounce_ms=40)
        pl = build_playlist_from_blocks(
            [
                {"source_start_ms": 1000, "source_end_ms": 4000, "selected_ids": ("s1",)},
                {"source_start_ms": 10000, "source_end_ms": 13000, "selected_ids": ("s2",)},
            ],
            source_duration_ms=20000,
        )
        ctrl.load_playlist(pl)
        assert ctrl.state == PlaylistState.PAUSED
        assert ctrl.current_block_index == 0

        completed = []
        finished = []
        played_spans = []
        timeouts = []
        ctrl.block_completed.connect(lambda idx, _b: completed.append(idx))
        ctrl.playlist_finished.connect(lambda: finished.append(True))
        ctrl.played_span_recorded.connect(lambda s, e: played_spans.append((s, e)))
        ctrl.seek_timeout.connect(lambda idx, exp: timeouts.append((idx, exp)))

        # 1. Start play -> SEEKING to 1000ms
        ctrl.play()
        assert ctrl.state == PlaylistState.SEEKING
        assert seek_calls[-1] == 1000
        assert play_calls == []  # must wait for real backend confirmation!

        # 2. Stale backend position (e.g. 8500ms from previous seek) is IGNORED
        vp.backend_position_changed.emit(8500)
        assert ctrl.state == PlaylistState.SEEKING
        assert play_calls == []

        # 3. Real backend confirms arrival near 1000ms -> PLAYING
        backend_pos[0] = 1020
        vp.backend_position_changed.emit(1020)
        assert ctrl.state == PlaylistState.PLAYING
        assert len(play_calls) == 1

        # 4. Contiguous ticks record played spans
        vp.backend_position_changed.emit(2000)
        vp.backend_position_changed.emit(3000)
        assert played_spans == [(1020, 2000), (2000, 3000)]

        # 5. Reach end of Block 0 -> double completion events latched ONCE, transitions to Block 1 SEEKING
        vp.backend_position_changed.emit(4000)
        vp.backend_position_changed.emit(4050)  # duplicate end tick
        assert completed == [0]
        assert ctrl.current_block_index == 1
        assert ctrl.state == PlaylistState.SEEKING
        assert seek_calls[-1] == 10000

        # 6. Confirm arrival at Block 1 and finish last block -> FINISHED
        backend_pos[0] = 10000
        vp.backend_position_changed.emit(10000)
        assert ctrl.state == PlaylistState.PLAYING
        vp.backend_position_changed.emit(13000)
        assert completed == [0, 1]
        assert finished == [True]
        assert ctrl.state == PlaylistState.FINISHED

        # 7. Seek timeout -> ERROR, does NOT skip block!
        ctrl.seek_preview(500, debounce=False)
        assert ctrl.current_block_index == 0
        assert ctrl.state == PlaylistState.SEEKING
        qtbot.waitUntil(lambda: ctrl.state == PlaylistState.ERROR, timeout=600)
        assert timeouts == [(0, 1500)]
        assert ctrl.current_block_index == 0  # never skipped!

        # 8. Debounced paused scrubbing coalesces rapid drags to only final request
        seek_calls.clear()
        ctrl.seek_preview(100, debounce=True)
        ctrl.seek_preview(600, debounce=True)
        ctrl.seek_preview(1200, debounce=True)
        assert seek_calls == []
        qtbot.waitUntil(lambda: len(seek_calls) == 1, timeout=400)
        assert seek_calls == [2200]
    finally:
        vp.close()


def test_review_play_for_review_never_unmutes_user_mute(qtbot):
    """Regression: _deactivate_filtered_audio must NEVER force unmute user mute on Review play/switch."""
    vp = VideoPlayerWidget()
    qtbot.addWidget(vp)
    try:
        vp.audio_output.setMuted(True)
        vp.set_playback_mode("review", epoch=1)
        assert vp.audio_output.isMuted() is True
        vp.play_for_review()
        assert vp.audio_output.isMuted() is True
        vp.set_playback_mode("none", epoch=2)
        assert vp.audio_output.isMuted() is True
    finally:
        vp.shutdown()
        vp.close()


def test_issue_seek_respects_sync_position_update_and_handles_zero_delta(qtbot, monkeypatch):
    """Regression: Synchronous player.position() update on setPosition() must NOT bypass async confirmation,
    while a true 0-delta seek (already at target BEFORE setPosition) must confirm cleanly."""
    vp = VideoPlayerWidget()
    qtbot.addWidget(vp)
    try:
        vp.set_playback_mode("review", epoch=1)
        vp._original_video_path = "C:/fake/sync_seek.mp4"
        backend_pos = [0]

        def _sync_pos_seek(target):
            # Emulate Qt6 QMediaPlayer updating player.position() synchronously without emitting yet
            backend_pos[0] = int(target)

        monkeypatch.setattr(vp, "seek_for_review", _sync_pos_seek)
        monkeypatch.setattr(vp, "play_for_review", lambda: None)
        monkeypatch.setattr(vp.player, "pause", lambda: None)
        monkeypatch.setattr(vp.player, "position", lambda: backend_pos[0])

        pl = build_playlist_from_blocks(
            [{"source_start_ms": 1000, "source_end_ms": 4000, "selected_ids": ("s1",)}],
            source_duration_ms=10000,
        )
        ctrl = ReviewPlaylistController(vp, seek_timeout_ms=180, scrub_debounce_ms=20)
        ctrl.load_playlist(pl)

        # Case A: pre_seek_pos=0 -> target=1000, sync position jumps to 1000 without backend signal -> MUST time out!
        ctrl.seek_preview(0, debounce=False)
        assert ctrl.state == PlaylistState.SEEKING
        qtbot.waitUntil(lambda: ctrl.state == PlaylistState.ERROR, timeout=500)

        # Case B: pre_seek_pos is ALREADY 1000 BEFORE setPosition(1000) -> 0-delta fallback confirms cleanly!
        backend_pos[0] = 1000
        ctrl.seek_preview(0, debounce=False)
        qtbot.waitUntil(lambda: ctrl.state == PlaylistState.PAUSED, timeout=400)
    finally:
        vp.close()


def test_boundary_ownership_contiguous_validation_and_mini_timeline_block_end_selection(qtbot):
    """Regression: contiguous shared boundary owned by next block, contiguous range validation,
    and ReviewMiniTimeline Shift+drag ending cleanly at exact block end."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent
    from ui.player.review_timeline import ReviewMiniTimeline

    pl_contig = build_playlist_from_blocks(
        [
            {"source_start_ms": 0, "source_end_ms": 1000, "selected_ids": ("s1",)},
            {"source_start_ms": 1000, "source_end_ms": 2000, "selected_ids": ("s2",)},
        ],
        source_duration_ms=2000,
    )
    mapped = pl_contig.source_to_preview(1000, preferred_block_index=0, include_end=True)
    assert mapped is not None and mapped[1].block_index == 1 and mapped[0] == 1000
    assert pl_contig.validate_source_range_single_block(500, 1500) is True

    pl_jump = build_playlist_from_blocks(
        [
            {"source_start_ms": 1000, "source_end_ms": 3000, "selected_ids": ("s1",)},
            {"source_start_ms": 10000, "source_end_ms": 12000, "selected_ids": ("s2",)},
        ],
        source_duration_ms=15000,
    )
    tl = ReviewMiniTimeline()
    qtbot.addWidget(tl)
    tl.resize(400, 100)
    tl.set_playlist_data(pl_jump)

    selected_ranges = []
    rejected = []
    tl.source_range_selected.connect(lambda s, e: selected_ranges.append((s, e)))
    tl.discontinuity_selection_rejected.connect(lambda: rejected.append(True))

    # Shift+drag from x=50 (preview 500ms) to x=200 (exact preview_end_ms=2000ms of Block 0)
    press = QMouseEvent(
        QEvent.MouseButtonPress, QPointF(50.0, 50.0), QPointF(50.0, 50.0),
        Qt.LeftButton, Qt.LeftButton, Qt.ShiftModifier,
    )
    move = QMouseEvent(
        QEvent.MouseMove, QPointF(200.0, 50.0), QPointF(200.0, 50.0),
        Qt.NoButton, Qt.LeftButton, Qt.ShiftModifier,
    )
    release = QMouseEvent(
        QEvent.MouseButtonRelease, QPointF(200.0, 50.0), QPointF(200.0, 50.0),
        Qt.LeftButton, Qt.NoButton, Qt.ShiftModifier,
    )
    tl.mousePressEvent(press)
    tl.mouseMoveEvent(move)
    tl.mouseReleaseEvent(release)

    assert rejected == []
    assert selected_ranges == [(1500, 3000)]
    tl.close()


def test_real_mp4_review_playlist_two_blocks_and_mute_preserved(qtbot, tmp_path):
    """Real Qt6 Multimedia E2E: play 2 non-contiguous blocks from an FFmpeg-generated MP4 while muted."""
    import os
    import subprocess
    from core.runtime.runtime_paths import RuntimePaths

    ffmpeg = RuntimePaths.get_ffmpeg_exe()
    if not ffmpeg or not os.path.exists(ffmpeg):
        pytest.skip("FFmpeg unavailable for real-media test")

    mp4 = str(tmp_path / "review_real_e2e.mp4")
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=7",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=7",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-c:a", "aac", mp4,
        ],
        check=True,
    )

    vp = VideoPlayerWidget()
    qtbot.addWidget(vp)
    try:
        vp.load_video(mp4)
        qtbot.waitUntil(lambda: vp.player.duration() > 0, timeout=4000)
        vp.audio_output.setMuted(True)
        vp.set_playback_mode("review", epoch=1)
        assert vp.audio_output.isMuted() is True

        pl = build_playlist_from_blocks(
            [
                {"source_start_ms": 1000, "source_end_ms": 2000, "selected_ids": ("s1",)},
                {"source_start_ms": 4500, "source_end_ms": 5500, "selected_ids": ("s2",)},
            ],
            source_duration_ms=7000,
        )
        ctrl = ReviewPlaylistController(vp)
        completed = []
        finished = []
        spans = []
        ctrl.block_completed.connect(lambda idx, _b: completed.append(idx))
        ctrl.playlist_finished.connect(lambda: finished.append(True))
        ctrl.played_span_recorded.connect(lambda s, e: spans.append((s, e)))

        ctrl.load_playlist(pl, seek_now=True)
        ctrl.play()
        qtbot.waitUntil(lambda: bool(finished), timeout=6000)

        assert completed == [0, 1]
        assert ctrl.state == PlaylistState.FINISHED
        assert len(spans) > 0
        # Mute MUST remain True throughout real multi-block playback!
        assert vp.audio_output.isMuted() is True
    finally:
        vp.shutdown()
        vp.close()
