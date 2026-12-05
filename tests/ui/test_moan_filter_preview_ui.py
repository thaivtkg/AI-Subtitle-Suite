import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QFileDialog, QInputDialog, QPushButton, QWidget

from core.asr.faster_whisper_service import FasterWhisperService
from core.media.segment_audio_exporter import build_preview_moan_suppress_filter
from core.project.project_state import ProjectState, TimingState
from core.subtitle.selection_controller import SelectionSource
from core.timeline.timeline_integration import TimelineVideoSync
from core.timeline.timeline_state import TimelineStateManager
from ui.player.timeline_widget import TimelineWidget
from ui.player.video_player import VideoPlayerWidget, build_filtered_segment_ffmpeg_cmd
from ui.subtitle_generation_panel import SubtitleGenerationPanel


class _FakeAuxAudioOutput:
    def __init__(self):
        self._volume = 0.8
        self._muted = False

    def volume(self):
        return self._volume

    def setVolume(self, v):
        self._volume = float(v)

    def isMuted(self):
        return self._muted

    def setMuted(self, m):
        self._muted = bool(m)


class _FakeAuxPlayer(QObject):
    mediaStatusChanged = Signal(object)
    errorOccurred = Signal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.audio_output = None
        self.source_history = []
        self.seeks = []
        self.playing = False
        self.current_pos = 0
        self.rate = 1.0
        self.status = QMediaPlayer.NoMedia
        self.stopped = False

    def setAudioOutput(self, ao):
        self.audio_output = ao

    def setSource(self, url):
        self.source_history.append(url)
        if url == QUrl():
            self.status = QMediaPlayer.NoMedia

    def mediaStatus(self):
        return self.status

    def setPosition(self, pos):
        self.current_pos = int(pos)
        self.seeks.append(int(pos))

    def position(self):
        return self.current_pos

    def setPlaybackRate(self, r):
        self.rate = float(r)

    def play(self):
        self.playing = True
        self.stopped = False
        if self.status == QMediaPlayer.EndOfMedia:
            self.status = QMediaPlayer.BufferedMedia

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False
        self.stopped = True
        if self.status == QMediaPlayer.EndOfMedia:
            self.status = QMediaPlayer.LoadedMedia

    def isPlaying(self):
        return bool(self.playing)

    def playbackState(self):
        return QMediaPlayer.PlayingState if self.playing else QMediaPlayer.StoppedState


def _make_panel(qtbot, *, task_mode="asr", vad_preset="live_action", moan_filter=False):
    timing = TimingState(vad_preset=vad_preset, moan_filter=moan_filter)
    state = ProjectState(task_mode=task_mode, timing=timing)
    project = SimpleNamespace(
        project_id="proj_test",
        source=SimpleNamespace(path="video.mp4", fingerprint="fp_1"),
        state=state,
    )
    project_service = SimpleNamespace(
        current_project=project,
        artifact_store=MagicMock(),
        mark_dirty=MagicMock(),
        load_timing_checkpoint=lambda: None,
    )
    gen_service = SimpleNamespace(
        project_service=project_service,
        is_running=False,
        checkpoint_manager=SimpleNamespace(load_checkpoint=lambda: None),
        checkpoint_history=[],
        initial_state=None,
    )
    panel = SubtitleGenerationPanel(gen_service)
    qtbot.addWidget(panel)
    return panel, project_service, timing


def test_sync_timing_settings_preserves_saved_moan_filter_false_on_live_action(qtbot):
    panel, project_service, timing = _make_panel(
        qtbot, task_mode="asr", vad_preset="live_action", moan_filter=False
    )
    panel.sync_timing_settings_from_project()
    assert panel.cmb_vad_preset.currentData() == "live_action"
    assert panel.chk_moan_filter.isChecked() is False

    # Toggling in Full Subtitle (asr) mode must persist to timing.moan_filter and call mark_dirty()
    project_service.mark_dirty.reset_mock()
    panel.chk_moan_filter.setChecked(True)
    assert timing.moan_filter is True
    assert project_service.mark_dirty.called

    project_service.mark_dirty.reset_mock()
    panel.chk_moan_filter.setChecked(False)
    assert timing.moan_filter is False
    assert project_service.mark_dirty.called


def test_timeline_moan_filter_button_placement_and_two_way_sync_without_loops(qtbot):
    from ui.Gui import MainWindow

    panel, project_service, timing = _make_panel(
        qtbot, task_mode="asr", vad_preset="live_action", moan_filter=False
    )
    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    timeline.show()

    # Placement: immediately right of export_audio_button and before range_validation
    gap_layout = timeline.gap_row.layout()
    widgets = [gap_layout.itemAt(i).widget() for i in range(gap_layout.count())]
    idx_export = widgets.index(timeline.container.export_audio_button)
    idx_moan = widgets.index(timeline.moan_filter_button)
    idx_hint = widgets.index(timeline.container.range_validation)
    assert idx_moan == idx_export + 1
    assert idx_hint == idx_moan + 1
    assert timeline.moan_filter_button.objectName() == "btn_timeline_moan_filter"
    assert timeline.moan_filter_button.text() == "Giảm chói / Rõ thoại"
    assert timeline.moan_filter_button.isCheckable() is True
    assert timeline.moan_filter_button.isEnabled() is True
    assert (
        timeline.moan_filter_button.height() == timeline.export_audio_button.sizeHint().height()
        or timeline.moan_filter_button.minimumHeight() == timeline.export_audio_button.sizeHint().height()
    )
    assert "không xóa hẳn giọng rên" in timeline.moan_filter_button.toolTip().lower()
    assert "ASR/VAD" in timeline.moan_filter_button.toolTip()

    # Wire host window with 2-way sync (timeline <-> generation_panel <-> video_player <-> VAD banner)
    vp_calls = []
    fake_vp = SimpleNamespace(
        _enabled=False,
        set_moan_filter_enabled=lambda val: (vp_calls.append(bool(val)), setattr(fake_vp, "_enabled", bool(val))),
        is_moan_filter_enabled=lambda: bool(fake_vp._enabled),
    )
    vad_banner = QPushButton("VAD")
    qtbot.addWidget(vad_banner)
    host = SimpleNamespace(
        generation_panel=panel,
        timeline_widget=timeline,
        video_player=fake_vp,
        project_service=project_service,
        btn_workspace_vad_banner=vad_banner,
    )
    host._refresh_workspace_model_banner = lambda: MainWindow._refresh_workspace_model_banner(host)
    panel._get_window = lambda: host

    tl_signal_count = []
    chk_signal_count = []
    timeline.moan_filter_toggled.connect(lambda val: tl_signal_count.append(val))
    timeline.moan_filter_toggled.connect(lambda val: MainWindow._on_timeline_moan_filter_toggled(host, val))
    panel.chk_moan_filter.toggled.connect(lambda val: chk_signal_count.append(val))

    # 1. User clicks Timeline pill -> updates chk_moan_filter (blocked), video_player, TimingState, VAD banner
    project_service.mark_dirty.reset_mock()
    timeline.moan_filter_button.setChecked(True)
    assert tl_signal_count == [True]
    assert chk_signal_count == []  # QSignalBlocker prevents loop back
    assert panel.chk_moan_filter.isChecked() is True
    assert vp_calls == [True]
    assert timing.moan_filter is True
    assert project_service.mark_dirty.called
    assert "Lọc tiếng rên / thở: Bật" in vad_banner.toolTip()

    # 2. User unchecks chk_moan_filter in ASR/VAD dialog -> updates Timeline pill (blocked), video_player, TimingState
    tl_signal_count.clear()
    chk_signal_count.clear()
    vp_calls.clear()
    project_service.mark_dirty.reset_mock()
    panel.chk_moan_filter.setChecked(False)
    assert chk_signal_count == [False]
    assert tl_signal_count == []  # set_moan_filter_checked uses QSignalBlocker
    assert timeline.moan_filter_button.isChecked() is False
    assert vp_calls == [False]
    assert timing.moan_filter is False
    assert project_service.mark_dirty.called
    assert "Lọc tiếng rên / thở: Tắt" in vad_banner.toolTip()

    # 3. Project load (sync_timing_settings_from_project) syncs Timeline pill + video_player
    timing.moan_filter = True
    tl_signal_count.clear()
    vp_calls.clear()
    panel.sync_timing_settings_from_project()
    assert panel.chk_moan_filter.isChecked() is True
    assert timeline.moan_filter_button.isChecked() is True
    assert tl_signal_count == []
    assert vp_calls == [True]


def test_build_filtered_segment_ffmpeg_cmd_hybrid_seek():
    filt = build_preview_moan_suppress_filter()
    assert filt == (
        "highpass=f=180,"
        "acompressor=threshold=-24dB:ratio=6:attack=3:release=100:makeup=1,"
        "equalizer=f=3000:t=q:w=1.2:g=4,"
        "alimiter=limit=0.90:attack=3:release=40"
    )
    assert "dynaudnorm" not in filt
    # Part 1 ASR filter must remain completely intact
    asr_filt = FasterWhisperService.build_ffmpeg_audio_filter(
        speech_filter=True, audio_boost=False, moan_filter=True
    )
    assert "dynaudnorm" in asr_filt and "acompressor=threshold=-20dB" in asr_filt
    # start_s <= 2.0 -> -i video -ss start_s, preserves original channels & sample rate with -map 0:a:0
    cmd_early = build_filtered_segment_ffmpeg_cmd("ffmpeg", "vid.mp4", 1200, 3200, "seg.wav", filt)
    assert cmd_early.index("-i") < cmd_early.index("-ss")
    assert "-t" in cmd_early and cmd_early[cmd_early.index("-t") + 1] == "2.000"
    assert "-map" in cmd_early and cmd_early[cmd_early.index("-map") + 1] == "0:a:0"
    assert "-ac" not in cmd_early
    assert "-ar" not in cmd_early
    assert "-af" in cmd_early and cmd_early[cmd_early.index("-af") + 1] == filt
    assert "pcm_s16le" in cmd_early

    # start_s > 2.0 -> -ss (start_s - 2.0) -i video -ss 2.000
    cmd_late = build_filtered_segment_ffmpeg_cmd("ffmpeg", "vid.mp4", 15500, 18000, "seg2.wav", filt)
    first_ss = cmd_late.index("-ss")
    i_idx = cmd_late.index("-i")
    assert first_ss < i_idx
    assert cmd_late[first_ss + 1] == "13.500"
    assert cmd_late[i_idx + 2] == "-ss"
    assert cmd_late[i_idx + 3] == "2.000"
    assert cmd_late[cmd_late.index("-t") + 1] == "2.500"


def test_video_player_per_segment_cut_sync_fallback_and_cleanup(qtbot, tmp_path, monkeypatch):
    video1 = tmp_path / "clip1.mp4"
    video2 = tmp_path / "clip2.mp4"
    video1.write_bytes(b"\x00" * 64)
    video2.write_bytes(b"\x00" * 64)

    player = VideoPlayerWidget()
    qtbot.addWidget(player)

    # 0. VideoPlayer control bar must NOT contain any moan-filter button
    assert player.findChild(QPushButton, "btn_timeline_moan_filter") is None
    assert player.is_moan_filter_enabled() is False

    # 1. Lazy-init: aux player must NOT be created during __init__
    assert player._aux_player is None
    assert player._aux_audio_output is None

    fake_main_ao = _FakeAuxAudioOutput()
    player.audio_output = fake_main_ao
    fake_aux_player = _FakeAuxPlayer(player)
    fake_aux_ao = _FakeAuxAudioOutput()
    main_play_calls = []
    main_pause_calls = []
    main_is_playing = {"val": False}

    monkeypatch.setattr(
        player.player,
        "play",
        lambda: (main_play_calls.append(True), main_is_playing.__setitem__("val", True)),
    )
    monkeypatch.setattr(
        player.player,
        "pause",
        lambda: (main_pause_calls.append(True), main_is_playing.__setitem__("val", False)),
    )
    monkeypatch.setattr(player.player, "isPlaying", lambda: main_is_playing["val"])

    def _fake_ensure_aux():
        if player._aux_player is None:
            player._aux_player = fake_aux_player
            player._aux_audio_output = fake_aux_ao
            fake_aux_player.setAudioOutput(fake_aux_ao)
            fake_aux_ao.setVolume(fake_main_ao.volume())
            fake_aux_ao.setMuted(True)
            fake_aux_player.mediaStatusChanged.connect(player._on_aux_media_status_changed)
            fake_aux_player.errorOccurred.connect(player._on_aux_player_error)

    monkeypatch.setattr(player, "_ensure_aux_player", _fake_ensure_aux)

    started_jobs = []

    class _FakeWorker:
        def __init__(self, job_id, video_path, start_ms, end_ms, out_wav, audio_filter, parent=None):
            self.job_id = job_id
            self.video_path = video_path
            self.start_ms = start_ms
            self.end_ms = end_ms
            self.out_wav = out_wav
            self.audio_filter = audio_filter
            self.finished_signal = MagicMock()
            self.failed_signal = MagicMock()
            self.cancelled = False
            self._running = False

        def start(self):
            self._running = True
            started_jobs.append(self)

        def isRunning(self):
            return self._running

        def cancel(self):
            self.cancelled = True
            self._running = False

        def wait(self, _ms=0):
            return True

    monkeypatch.setattr("ui.player.video_player._FilteredAudioRenderWorker", _FakeWorker)
    monkeypatch.setattr("core.media.transcode_service.get_cached_transcode", lambda _p: None)
    monkeypatch.setattr("core.media.transcode_service.is_transcode_needed", lambda _p: False)

    # 2. Load video1 + enable moan filter WITHOUT focused segment -> NO whole-video render & still lazy-init!
    player.load_video(str(video1))
    player.set_moan_filter_enabled(True)
    assert player.is_moan_filter_enabled() is True
    assert len(started_jobs) == 0
    assert player._aux_player is None

    # 3. focus_segment silently pre-renders [10000, 13000] without auto-playing
    player.focus_segment(10000, 13000)
    assert len(started_jobs) == 1
    job1 = started_jobs[0]
    assert (job1.start_ms, job1.end_ms) == (10000, 13000)
    assert main_is_playing["val"] is False
    wav1 = tmp_path / "seg_10000_13000.wav"
    wav1.write_bytes(b"RIFF" + b"\x00" * 512)
    player._on_filtered_audio_ready(job1.job_id, str(video1), 10000, 13000, str(wav1))
    fake_aux_player.status = QMediaPlayer.LoadedMedia
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)
    assert player._filtered_audio_ready is True
    assert fake_aux_player.playing is False
    assert main_is_playing["val"] is False

    # 4. play_segment on the pre-rendered & loaded clip plays IMMEDIATELY (0 new workers, aux pos 0)
    player._filtered_segment_cache[
        player._build_filtered_segment_cache_key(str(video1), 10000, 13000, job1.audio_filter)
    ] = str(wav1)
    main_play_calls.clear()
    fake_aux_player.seeks.clear()
    player.play_segment(10000, 13000)
    assert len(started_jobs) == 1  # No extra worker spawned!
    assert player._filtered_audio_active is True
    assert fake_main_ao.isMuted() is True
    assert fake_aux_ao.isMuted() is False
    assert fake_aux_player.playing is True
    assert main_is_playing["val"] is True
    assert fake_aux_player.seeks[-1] == 0

    # 5. Relative position sync: expected_aux_pos = max(0, pos - start_ms) with 135ms threshold & 500ms cooldown
    # 5a. Seek tolerance (~150ms before bounds[0]): frame-seek landing at 9920ms must NOT cancel playback or drop filtered audio
    player.position_changed(9920)
    assert player._segment_playback_active is True
    assert player._filtered_audio_active is True
    assert player._segment_bounds == (10000, 13000)

    fake_aux_player.current_pos = 1000  # video at 11000ms
    fake_aux_player.seeks.clear()
    player._last_aux_resync_ts = 0.0
    # Drift 100ms (11100 - 10000 = 1100 vs 1000) <= 135ms -> no resync
    player.position_changed(11100)
    assert fake_aux_player.seeks == []
    # Drift 200ms (11200 - 10000 = 1200 vs 1000) > 135ms -> resync to relative 1200ms (NOT 11200ms!)
    player.position_changed(11200)
    assert fake_aux_player.seeks == [1200]
    # Immediate second drift within 500ms cooldown -> suppressed
    fake_aux_player.current_pos = 1200
    player.position_changed(11450)
    assert fake_aux_player.seeks == [1200]

    # set_position inside segment maps to relative offset
    fake_aux_player.seeks.clear()
    player.set_position(11750)
    assert fake_aux_player.seeks == [1750]
    # Simulate Qt6 async seek catching up to 11750ms
    player.position_changed(11750)

    # 5b. Position strictly beyond 150ms tolerance (< 10000 - 150 = 9850) DOES cancel segment playback
    player.position_changed(9800)
    assert player._segment_playback_active is False

    # 6. toggle_playback() (normal full-video playback) MUST deactivate filtered audio & restore original sound
    player.toggle_playback()
    assert player._filtered_audio_active is False
    assert player._segment_bounds is None
    assert fake_main_ao.isMuted() is False
    assert fake_aux_ao.isMuted() is True
    assert fake_aux_player.playing is False

    # 7. play_segment on an uncached clip waits for worker + LoadedMedia, then plays both
    main_play_calls.clear()
    player.play_segment(20000, 22500)
    assert len(started_jobs) == 2
    job2 = started_jobs[1]
    assert (job2.start_ms, job2.end_ms) == (20000, 22500)
    assert main_play_calls == []  # Waiting for cut+load
    assert player._pending_segment_play == (job2.job_id, 20000, 22500)

    wav2 = tmp_path / "seg_20000_22500.wav"
    wav2.write_bytes(b"RIFF" + b"\x00" * 512)
    fake_aux_player.status = QMediaPlayer.LoadingMedia
    player._on_filtered_audio_ready(job2.job_id, str(video1), 20000, 22500, str(wav2))
    assert main_play_calls == []
    fake_aux_player.status = QMediaPlayer.LoadedMedia
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)
    assert player._filtered_audio_active is True
    assert fake_main_ao.isMuted() is True
    assert fake_aux_ao.isMuted() is False
    assert main_is_playing["val"] is True
    assert fake_aux_player.playing is True
    assert fake_aux_player.seeks[-1] == 0

    # 8. FFmpeg failure during pending play_segment MUST immediately fallback to original audio
    main_play_calls.clear()
    player.play_segment(30000, 32000)
    job3 = started_jobs[-1]
    assert main_play_calls == []
    player._on_filtered_audio_failed(job3.job_id, "ffmpeg error")
    assert player._filtered_audio_active is False
    assert fake_main_ao.isMuted() is False
    assert main_is_playing["val"] is True
    assert len(main_play_calls) == 1

    # 9. Toggle OFF while active immediately restores original audio
    player.set_moan_filter_enabled(False)
    assert player.is_moan_filter_enabled() is False
    assert player._filtered_audio_active is False
    assert fake_main_ao.isMuted() is False
    assert fake_aux_ao.isMuted() is True

    # 9b. Toggle ON while currently playing focused segment (30000, 32000) pre-renders & switches seamlessly
    assert player._segment_bounds == (30000, 32000)
    assert main_is_playing["val"] is True
    player.position_changed(30000)  # Qt6 seek caught up
    player.position_changed(30750)  # Playback advanced 750ms into segment
    jobs_before_toggle_on = len(started_jobs)
    player.set_moan_filter_enabled(True)
    assert len(started_jobs) == jobs_before_toggle_on + 1
    job4 = started_jobs[-1]
    assert (job4.start_ms, job4.end_ms) == (30000, 32000)
    wav4 = tmp_path / "seg_30000_32000.wav"
    wav4.write_bytes(b"RIFF" + b"\x00" * 512)
    fake_aux_player.status = QMediaPlayer.LoadingMedia
    fake_aux_player.seeks.clear()
    player._on_filtered_audio_ready(job4.job_id, str(video1), 30000, 32000, str(wav4))
    fake_aux_player.status = QMediaPlayer.LoadedMedia
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)
    assert player._filtered_audio_active is True
    assert fake_main_ao.isMuted() is True
    assert fake_aux_ao.isMuted() is False
    assert fake_aux_player.playing is True
    assert fake_aux_player.seeks[-1] == 750  # 30750 - 30000

    # 10. LRU cache eviction (max 8) & cleanup on load_video(video2) releases source BEFORE removing files
    extra_wavs = []
    for i in range(10):
        w = tmp_path / f"lru_{i}.wav"
        w.write_bytes(b"RIFF" + b"\x00" * 128)
        extra_wavs.append(w)
        key = player._build_filtered_segment_cache_key(str(video1), i * 1000, i * 1000 + 500, "filt")
        player._remember_filtered_segment_cache(key, str(w))
    assert len(player._filtered_segment_cache) <= player._FILTERED_SEGMENT_CACHE_MAX
    assert not extra_wavs[0].exists()
    assert extra_wavs[-1].exists()

    jobs_before_video2 = len(started_jobs)
    fake_aux_player.source_history.clear()
    player.load_video(str(video2))
    assert fake_aux_player.stopped is True
    assert QUrl() in fake_aux_player.source_history
    assert not wav1.exists()
    assert not wav2.exists()
    assert not wav4.exists()
    assert not extra_wavs[-1].exists()
    assert len(started_jobs) == jobs_before_video2  # Switching to video2 must NOT start whole-video render


def test_gui_export_segment_audio_passes_audio_filter_when_moan_filter_enabled(qtbot, tmp_path):
    from ui.Gui import MainWindow

    video_path = str(tmp_path / "demo.mp4")
    with open(video_path, "wb") as fh:
        fh.write(b"\x00" * 64)
    out_wav = str(tmp_path / "exported.wav")

    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    host = QWidget()
    qtbot.addWidget(host)
    host._audio_export_worker = None
    host._last_audio_export_dir = ""
    host.project_service = SimpleNamespace(
        current_project=SimpleNamespace(source=SimpleNamespace(video_path=video_path))
    )
    host.queue_mgr = None
    host.timeline_widget = timeline
    host.sub_editor = SimpleNamespace(
        all_segments=[
            {"id": "s1", "stt": 1, "start_ms": 1000, "end_ms": 2500, "text": "Line 1"},
            {"id": "s2", "stt": 2, "start_ms": 3000, "end_ms": 4500, "text": "Line 2"},
        ]
    )
    host._selected = [0]
    host._get_selected_sub_indices = lambda: list(host._selected)
    host._resolve_active_export_video_path = lambda: MainWindow._resolve_active_export_video_path(host)
    host._collect_exportable_segments = lambda: MainWindow._collect_exportable_segments(host)

    created_workers = []

    class _SpyExportWorker:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            self.finished_signal = MagicMock()
            self.error_signal = MagicMock()
            self.progress_signal = MagicMock()
            self.finished = MagicMock()
            self._is_cancelled = False
            created_workers.append(self)

        def isRunning(self):
            return False

        def start(self):
            pass

        def cancel(self):
            self._is_cancelled = True

    expected_filter = build_preview_moan_suppress_filter()

    from PySide6.QtWidgets import QDialog
    from ui.dialogs.segment_audio_export_dialog import SegmentAudioExportDialog

    # Case 1: moan filter ON via video_player.is_moan_filter_enabled() -> passes expected_filter
    host.video_player = SimpleNamespace(is_moan_filter_enabled=lambda: True)
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": False},
    ), patch.object(
        QFileDialog, "getSaveFileName", return_value=(out_wav, "WAV Audio (*.wav)")
    ) as mock_save:
        MainWindow._on_export_segment_audio_requested(host)
        assert len(created_workers) == 1
        assert created_workers[-1].kwargs.get("audio_filter") == expected_filter
        assert "Giảm chói / Rõ thoại" in mock_save.call_args[0][1]

    # Case 2: moan filter OFF -> passes audio_filter=None
    host._audio_export_worker = None
    host.video_player = SimpleNamespace(is_moan_filter_enabled=lambda: False)
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": False},
    ), patch.object(
        QFileDialog, "getSaveFileName", return_value=(out_wav, "WAV Audio (*.wav)")
    ) as mock_save:
        MainWindow._on_export_segment_audio_requested(host)
        assert len(created_workers) == 2
        assert created_workers[-1].kwargs.get("audio_filter") is None
        assert "âm thanh gốc" in mock_save.call_args[0][1]

    # Case 3: Multi-segment dialog mentions filter mode when video_player is None and fallback hits timeline pill
    host._audio_export_worker = None
    host.video_player = None
    host._selected = [0, 1]
    timeline.set_moan_filter_checked(True)
    with patch("core.media.segment_audio_exporter.SegmentAudioExportWorker", _SpyExportWorker), patch.object(
        SegmentAudioExportDialog, "exec", return_value=QDialog.Accepted
    ), patch.object(
        SegmentAudioExportDialog,
        "get_options",
        return_value={"audio_format": "wav", "merge": False, "merge_gap_ms": 300, "include_srt": False},
    ), patch.object(
        QFileDialog, "getExistingDirectory", return_value=str(tmp_path)
    ) as mock_dir:
        MainWindow._on_export_segment_audio_requested(host)
        assert len(created_workers) == 3
        assert created_workers[-1].kwargs.get("audio_filter") == expected_filter
        assert "Giảm chói / Rõ thoại" in mock_dir.call_args[0][1]


def test_timeline_track_selection_updates_segment_bounds_and_prerenders(qtbot, tmp_path, monkeypatch):
    from core.timeline.timeline_data_provider import TimelineDataProvider
    from ui.Gui import MainWindow

    video1 = tmp_path / "track_demo.mp4"
    video1.write_bytes(b"\x00" * 64)

    player = VideoPlayerWidget()
    qtbot.addWidget(player)
    timeline = TimelineWidget()
    qtbot.addWidget(timeline)
    dp = TimelineDataProvider()
    dp.load_runtime_data(
        [
            {"id": "s1", "start_ms": 4000, "end_ms": 6200, "text": "Line 1"},
            {"id": "s2", "start_ms": 8000, "end_ms": 10500, "text": "Line 2"},
        ],
        20000,
    )
    timeline.load_project_data(20000, dp.get_all_segments(), [])
    state_mgr = TimelineStateManager()
    sync = TimelineVideoSync(player, timeline, state_mgr)

    started_jobs = []

    class _FakeWorker:
        def __init__(self, job_id, video_path, start_ms, end_ms, out_wav, audio_filter, parent=None):
            self.job_id = job_id
            self.video_path = video_path
            self.start_ms = start_ms
            self.end_ms = end_ms
            self.out_wav = out_wav
            self.audio_filter = audio_filter
            self.finished_signal = MagicMock()
            self.failed_signal = MagicMock()
            self._running = False

        def start(self):
            self._running = True
            started_jobs.append(self)

        def isRunning(self):
            return self._running

        def cancel(self):
            self._running = False

        def wait(self, _ms=0):
            return True

    monkeypatch.setattr("ui.player.video_player._FilteredAudioRenderWorker", _FakeWorker)
    monkeypatch.setattr("core.media.transcode_service.get_cached_transcode", lambda _p: None)
    monkeypatch.setattr("core.media.transcode_service.is_transcode_needed", lambda _p: False)

    player.load_video(str(video1))
    player.set_moan_filter_enabled(True)
    assert player._segment_bounds is None
    assert started_jobs == []

    # 1. Track click via TimelineVideoSync sets _segment_bounds and starts pre-render
    timeline.container.track.set_selection({"s1"})
    timeline.container.track.segment_clicked.emit("s1", False)
    assert player._segment_bounds == (4000, 6200)
    assert len(started_jobs) == 1
    assert (started_jobs[0].start_ms, started_jobs[0].end_ms) == (4000, 6200)

    # 2. MainWindow._on_global_selection_changed with SelectionSource.TIMELINE also sets bounds & pre-renders
    host = SimpleNamespace(
        video_player=player,
        timeline_widget=timeline,
        sub_editor=SimpleNamespace(
            all_segments=[
                {"id": "s1", "start_ms": 4000, "end_ms": 6200, "text": "Line 1"},
                {"id": "s2", "start_ms": 8000, "end_ms": 10500, "text": "Line 2"},
            ]
        ),
        _update_timeline_batch_scan_button=lambda: None,
    )
    MainWindow._on_global_selection_changed(host, 1, "s2", SelectionSource.TIMELINE)
    assert player._segment_bounds == (8000, 10500)
    assert len(started_jobs) == 2
    assert (started_jobs[1].start_ms, started_jobs[1].end_ms) == (8000, 10500)
    assert sync is not None


def test_play_segment_stale_position_and_end_of_media_replay_recovery(qtbot, tmp_path, monkeypatch):
    """Mô phỏng đúng bug video_1.mp4: Qt6 async seek trả position cũ ở cuối đoạn + phát lại sau EndOfMedia."""
    video = tmp_path / "video_1.mp4"
    video.write_bytes(b"\x00" * 64)
    start_ms, end_ms = 975238, 976909  # câu #78 (duration = 1671ms)

    player = VideoPlayerWidget()
    qtbot.addWidget(player)

    fake_main_ao = _FakeAuxAudioOutput()
    player.audio_output = fake_main_ao
    fake_aux_player = _FakeAuxPlayer(player)
    fake_aux_ao = _FakeAuxAudioOutput()

    # Mô phỏng Qt6 Windows async seek: setPosition(975238) chưa đổi player.position() ngay (vẫn là 976909)
    stale_main_pos = {"pos": end_ms}
    main_is_playing = {"val": False}

    def _stale_set_position(_pos):
        # Async seek chưa xong -> position() vẫn trả vị trí cũ ở cuối câu!
        pass

    def _main_play():
        main_is_playing["val"] = True
        # Qt6 bắn playingChanged(True) đồng bộ ngay bên trong self.player.play()
        player._on_playing_changed(True)

    def _main_pause():
        main_is_playing["val"] = False
        player._on_playing_changed(False)

    monkeypatch.setattr(player.player, "position", lambda: stale_main_pos["pos"])
    monkeypatch.setattr(player.player, "setPosition", _stale_set_position)
    monkeypatch.setattr(player.player, "play", _main_play)
    monkeypatch.setattr(player.player, "pause", _main_pause)
    monkeypatch.setattr(player.player, "isPlaying", lambda: main_is_playing["val"])
    monkeypatch.setattr("core.media.transcode_service.get_cached_transcode", lambda _p: None)
    monkeypatch.setattr("core.media.transcode_service.is_transcode_needed", lambda _p: False)

    def _fake_ensure_aux():
        if player._aux_player is None:
            player._aux_player = fake_aux_player
            player._aux_audio_output = fake_aux_ao
            fake_aux_player.setAudioOutput(fake_aux_ao)
            fake_aux_ao.setVolume(fake_main_ao.volume())
            fake_aux_ao.setMuted(True)
            fake_aux_player.mediaStatusChanged.connect(player._on_aux_media_status_changed)
            fake_aux_player.errorOccurred.connect(player._on_aux_player_error)

    monkeypatch.setattr(player, "_ensure_aux_player", _fake_ensure_aux)

    # Nạp sẵn clip WAV đã lọc cho [975238, 976909]
    player.load_video(str(video))
    player.set_moan_filter_enabled(True)
    audio_filter = player._get_filtered_audio_filter_str()
    cache_key = player._build_filtered_segment_cache_key(str(video), start_ms, end_ms, audio_filter)
    wav_path = tmp_path / "seg_78.wav"
    wav_path.write_bytes(b"RIFF" + b"\x00" * 512)
    player._remember_filtered_segment_cache(cache_key, str(wav_path))
    player._segment_bounds = (start_ms, end_ms)
    player._on_filtered_audio_ready(player._filtered_audio_job_id, str(video), start_ms, end_ms, str(wav_path))
    fake_aux_player.status = QMediaPlayer.LoadedMedia
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)

    # 1. Bấm Play Segment khi main.position() vẫn kẹt ở cuối đoạn (976909)
    fake_aux_player.seeks.clear()
    player.play_segment(start_ms, end_ms)
    assert player.get_current_time_ms() == start_ms
    assert fake_aux_player.seeks == [0]  # TUYỆT ĐỐI không bị đẩy tới 1671ms!
    assert fake_aux_player.position() == 0
    assert fake_aux_player.isPlaying() is True
    assert fake_main_ao.isMuted() is True
    assert fake_aux_ao.isMuted() is False

    # Stale positionChanged(976909) trong < 0.40s không được dừng segment hay đẩy aux ra cuối
    player.position_changed(end_ms)
    assert player._segment_playback_active is True
    assert fake_aux_player.position() == 0
    assert fake_aux_player.isPlaying() is True

    # Khi seek thật bắt kịp (975260ms), xóa pending seek target
    stale_main_pos["pos"] = 975260
    player.position_changed(975260)
    assert player._pending_seek_target_ms is None

    # 2. Phục hồi tự động trong position_changed() nếu _aux_player từng rơi sang Stopped/EndOfMedia giữa đoạn
    fake_aux_player.playing = False
    fake_aux_player.status = QMediaPlayer.EndOfMedia
    fake_aux_player.current_pos = end_ms - start_ms
    player._last_aux_resync_ts = 0.0
    stale_main_pos["pos"] = 975900
    player.position_changed(975900)
    assert fake_aux_player.position() == 975900 - start_ms
    assert fake_aux_player.isPlaying() is True

    # 3. Bấm Play Segment lần 2 sau khi _aux_player vừa kết thúc ở EndOfMedia và main.position() đứng cuối đoạn
    stale_main_pos["pos"] = end_ms
    main_is_playing["val"] = False
    fake_aux_player.playing = False
    fake_aux_player.status = QMediaPlayer.EndOfMedia
    fake_aux_player.current_pos = end_ms - start_ms
    fake_aux_player.seeks.clear()
    player.play_segment(start_ms, end_ms)
    assert fake_aux_player.seeks and all(pos == 0 for pos in fake_aux_player.seeks)
    assert (end_ms - start_ms) not in fake_aux_player.seeks
    assert fake_aux_player.position() == 0
    assert fake_aux_player.isPlaying() is True
    assert fake_aux_ao.isMuted() is False
    assert fake_main_ao.isMuted() is True


def test_aux_media_status_changed_does_not_retrigger_set_position_loop(qtbot, tmp_path, monkeypatch):
    """Tái hiện vòng lặp thật trên Qt6: play()/setPosition() bắn LoadedMedia <-> BufferedMedia liên tục."""
    video = tmp_path / "loop_test.mp4"
    video.write_bytes(b"\x00" * 64)
    start_ms, end_ms = 5000, 7000

    player = VideoPlayerWidget()
    qtbot.addWidget(player)

    fake_main_ao = _FakeAuxAudioOutput()
    player.audio_output = fake_main_ao
    fake_aux_ao = _FakeAuxAudioOutput()

    class _Qt6FeedbackAuxPlayer(_FakeAuxPlayer):
        """Mô phỏng hành vi thật của Qt6 FFmpeg backend: setPosition()/play() bắn lại mediaStatusChanged."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self._guard = 0

        def setPosition(self, pos):
            super().setPosition(pos)
            # Nếu code có vòng lặp vô tận, guard chặn sau 20 lần để test fail rõ ràng thay vì RecursionError
            if self.playing and self._guard < 20:
                self._guard += 1
                self.status = QMediaPlayer.LoadedMedia
                self.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)
                self.status = QMediaPlayer.BufferedMedia
                self.mediaStatusChanged.emit(QMediaPlayer.BufferedMedia)

        def play(self):
            super().play()
            self.status = QMediaPlayer.BufferedMedia
            self.mediaStatusChanged.emit(QMediaPlayer.BufferedMedia)

    fake_aux_player = _Qt6FeedbackAuxPlayer(player)
    main_is_playing = {"val": False}
    monkeypatch.setattr(player.player, "position", lambda: start_ms)
    monkeypatch.setattr(player.player, "setPosition", lambda _p: None)
    monkeypatch.setattr(
        player.player,
        "play",
        lambda: (main_is_playing.__setitem__("val", True), player._on_playing_changed(True)),
    )
    monkeypatch.setattr(player.player, "pause", lambda: main_is_playing.__setitem__("val", False))
    monkeypatch.setattr(player.player, "isPlaying", lambda: main_is_playing["val"])
    monkeypatch.setattr("core.media.transcode_service.get_cached_transcode", lambda _p: None)
    monkeypatch.setattr("core.media.transcode_service.is_transcode_needed", lambda _p: False)

    def _fake_ensure_aux():
        if player._aux_player is None:
            player._aux_player = fake_aux_player
            player._aux_audio_output = fake_aux_ao
            fake_aux_player.setAudioOutput(fake_aux_ao)
            fake_aux_ao.setVolume(fake_main_ao.volume())
            fake_aux_ao.setMuted(True)
            fake_aux_player.mediaStatusChanged.connect(player._on_aux_media_status_changed)
            fake_aux_player.errorOccurred.connect(player._on_aux_player_error)

    monkeypatch.setattr(player, "_ensure_aux_player", _fake_ensure_aux)

    player.load_video(str(video))
    player.set_moan_filter_enabled(True)
    audio_filter = player._get_filtered_audio_filter_str()
    cache_key = player._build_filtered_segment_cache_key(str(video), start_ms, end_ms, audio_filter)
    wav_path = tmp_path / "seg_loop.wav"
    wav_path.write_bytes(b"RIFF" + b"\x00" * 512)
    player._remember_filtered_segment_cache(cache_key, str(wav_path))
    player._segment_bounds = (start_ms, end_ms)
    player._on_filtered_audio_ready(player._filtered_audio_job_id, str(video), start_ms, end_ms, str(wav_path))
    fake_aux_player.status = QMediaPlayer.LoadedMedia
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)

    activate_calls = []
    orig_activate = player._activate_filtered_audio
    monkeypatch.setattr(
        player,
        "_activate_filtered_audio",
        lambda *a, **kw: (activate_calls.append((a, kw)), orig_activate(*a, **kw))[1],
    )

    fake_aux_player.seeks.clear()
    player.play_segment(start_ms, end_ms)
    # Emit thêm LoadedMedia & BufferedMedia nhiều lần lúc đang phát -> KHÔNG được kích hoạt lại
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.BufferedMedia)
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.LoadedMedia)
    fake_aux_player.mediaStatusChanged.emit(QMediaPlayer.BufferedMedia)

    assert len(activate_calls) == 1
    assert fake_aux_player.seeks == [0]
    assert fake_aux_player.isPlaying() is True
    assert player._filtered_audio_active is True


def test_video_player_and_jog_engine_follow_default_audio_output_change(qapp, monkeypatch):
    """When OS default audio device changes at runtime (e.g., putting on headphones), QAudioOutput (main+aux) and JogAudioEngine switch automatically."""
    from ui.player.video_player import VideoPlayerWidget
    from core.media.jog_audio_engine import JogAudioEngine

    class _FakeDevice:
        def __init__(self, dev_id: bytes):
            self._id = dev_id

        def isNull(self):
            return False

        def id(self):
            return self._id

    class _FakeAudioOutput:
        def __init__(self, dev):
            self._dev = dev
            self.set_calls = []

        def device(self):
            return self._dev

        def setDevice(self, dev):
            self._dev = dev
            self.set_calls.append(bytes(dev.id()))

    speaker = _FakeDevice(b"speakers-01")
    headphones = _FakeDevice(b"bt-headphones-02")
    current_default = [speaker]

    monkeypatch.setattr(
        "ui.player.video_player.QMediaDevices.defaultAudioOutput",
        staticmethod(lambda: current_default[0]),
    )

    player = VideoPlayerWidget()
    player.audio_output = _FakeAudioOutput(speaker)
    player._aux_audio_output = _FakeAudioOutput(speaker)

    # Unchanged device -> no redundant setDevice calls
    assert player._sync_default_audio_output() is False
    assert player.audio_output.set_calls == []
    assert player._aux_audio_output.set_calls == []

    # User puts on Bluetooth headphones -> default switches -> both main & aux audio outputs switch
    current_default[0] = headphones
    assert player._sync_default_audio_output() is True
    assert player.audio_output.set_calls == [b"bt-headphones-02"]
    assert player._aux_audio_output.set_calls == [b"bt-headphones-02"]

    # Subsequent check with same headphones -> no-op
    assert player._sync_default_audio_output() is False
    assert player.audio_output.set_calls == [b"bt-headphones-02"]

    # JogAudioEngine switches QAudioSink when default audio output changes
    created_sinks = []

    class _FakeSink:
        def __init__(self, dev, fmt, parent=None):
            self.dev_id = bytes(dev.id())
            self.stopped = False
            self.deleted = False
            created_sinks.append(self)

        def stop(self):
            self.stopped = True

        def deleteLater(self):
            self.deleted = True

    monkeypatch.setattr(
        "PySide6.QtMultimedia.QMediaDevices.defaultAudioOutput",
        staticmethod(lambda: current_default[0]),
    )
    monkeypatch.setattr("PySide6.QtMultimedia.QAudioSink", _FakeSink)

    current_default[0] = speaker
    jog = JogAudioEngine()
    assert len(created_sinks) == 1
    assert created_sinks[0].dev_id == b"speakers-01"
    assert jog._sync_default_audio_device() is False

    current_default[0] = headphones
    assert jog._sync_default_audio_device() is True
    assert created_sinks[0].stopped is True
    assert created_sinks[0].deleted is True
    assert len(created_sinks) == 2
    assert created_sinks[1].dev_id == b"bt-headphones-02"

    player.close()
