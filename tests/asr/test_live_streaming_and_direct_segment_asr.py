import json
import os
import tempfile
import types
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

from core.asr.TimingBatchWorker import TimingBatchWorker
from core.asr.generation_service import SubtitleGenerationService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.timing_batch_service import TimingBatchService
from core.asr.timing_run_request import TimingRunRequest
from core.project.artifact_store import ArtifactStore
from core.project.project_service import ProjectService
from ui.SubEditor import SubtitleEditorWidget
from ui.subtitle_generation_panel import SubtitleGenerationPanel


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _make_project(tmp_path):
    video = tmp_path / "sample.mp4"
    video.write_bytes(b"FAKE_MP4_DATA" * 200)
    proj_dir = tmp_path / "demo.ai-subtitle"
    service = ProjectService(ArtifactStore())
    service.create_project(str(proj_dir), "demo", str(video))
    return service, str(video)


def test_timing_worker_streams_segments_with_and_without_text():
    seg1 = types.SimpleNamespace(start=1.0, end=2.5, text="こんにちは", no_speech_prob=0.1, avg_logprob=-0.2, words=None)
    seg2 = types.SimpleNamespace(start=3.0, end=4.8, text="元気ですか", no_speech_prob=0.1, avg_logprob=-0.2, words=None)

    req_timing = TimingRunRequest(video_path="v.mp4", start_ms=0, target_segment_count=2, include_text=False)
    w_timing = TimingBatchWorker(req_timing)
    out_timing = w_timing._extract_valid_segments(seg1, 0, 0)
    assert out_timing == [{"start_ms": 1000, "end_ms": 2500, "text": ""}]

    req_direct = TimingRunRequest(video_path="v.mp4", start_ms=0, target_segment_count=2, include_text=True)
    w_direct = TimingBatchWorker(req_direct)
    out_direct = w_direct._extract_valid_segments(seg1, 0, 0)
    assert out_direct == [{"start_ms": 1000, "end_ms": 2500, "text": "こんにちは"}]
    out_direct2 = w_direct._extract_valid_segments(seg2, 0, 2500)
    assert out_direct2 == [{"start_ms": 3000, "end_ms": 4800, "text": "元気ですか"}]


def test_timing_service_cancel_keeps_already_streamed_segments(qapp, tmp_path):
    project_service, _video = _make_project(tmp_path)
    timing_svc = TimingBatchService(project_service)
    timing_svc._current_settings = timing_svc._validate_settings({}, project_service.current_project.state.timing)
    timing_svc.active_batch_data = {"batch_id": "b1", "start_segment": 1, "start_ms": 0, "status": "RUNNING"}

    class FakeWorker:
        def __init__(self):
            self.running = True
            self.cancelled = False
            self.streamed_segments = [
                {"start_ms": 1000, "end_ms": 2200, "text": ""},
                {"start_ms": 2500, "end_ms": 4100, "text": ""},
            ]

        def isRunning(self):
            return self.running

        def cancel(self):
            self.cancelled = True
            self.running = False

    completed = []
    states = []
    timing_svc.batch_completed_signal.connect(lambda added, total: completed.append((added, total)))
    timing_svc.state_changed_signal.connect(lambda st, msg: states.append((st, msg)))
    timing_svc.worker = FakeWorker()

    timing_svc.cancel_timing()

    assert completed == [(2, project_service.current_project.state.timing.batch_size)]
    assert any("giữ lại 2 câu" in msg for _st, msg in states)
    art_id = project_service.current_project.state.timing.timing_artifact_id
    art = project_service.artifact_store.get(art_id)
    assert art is not None and os.path.exists(art.path)
    content = open(art.path, encoding="utf-8").read()
    assert "00:00:01,000 --> 00:00:02,200" in content
    assert "00:00:02,500 --> 00:00:04,100" in content


def test_generation_service_direct_segment_asr_without_timing_and_cancel_retention(qapp, tmp_path):
    project_service, video_path = _make_project(tmp_path)
    whisper_svc = MagicMock()
    gen_svc = SubtitleGenerationService(whisper_svc, project_service)

    streamed_ui = []
    completed_batches = []
    gen_svc.on_segment_streamed = lambda seg: streamed_ui.append(seg)
    gen_svc.on_batch_complete = lambda batch, segs: completed_batches.append((batch, segs))

    launched_workers = []

    class FakeDirectWorker:
        def __init__(self, req):
            self.request = req
            self.running = False
            self.cancelled = False
            self.streamed_segments = []
            self._progress_cb = []
            self._stream_cb = []
            self._finished_cb = []
            self._error_cb = []
            self.progress_signal = types.SimpleNamespace(connect=lambda fn: self._progress_cb.append(fn))
            self.segment_streamed_signal = types.SimpleNamespace(connect=lambda fn: self._stream_cb.append(fn))
            self.finished_signal = types.SimpleNamespace(connect=lambda fn: self._finished_cb.append(fn))
            self.error_signal = types.SimpleNamespace(connect=lambda fn: self._error_cb.append(fn))
            launched_workers.append(self)

        def isRunning(self):
            return self.running

        def cancel(self):
            self.cancelled = True
            self.running = False

        def start(self):
            self.running = True
            # Simulate 2 live streamed segments before user presses Cancel
            for seg in (
                {"start_ms": 1000, "end_ms": 2600, "text": "Câu một trực tiếp"},
                {"start_ms": 3000, "end_ms": 4800, "text": "Câu hai trực tiếp"},
            ):
                self.streamed_segments.append(seg)
                for fn in self._stream_cb:
                    fn(seg)

    request = SubtitleGenerationRequest(
        request_id="req_direct_1",
        project_id=project_service.current_project.project_id,
        source_fingerprint=project_service.current_project.source.fingerprint,
        video_path=video_path,
        model_size="large-v3",
        compute_type="int8",
        language="vi",
        use_vad=True,
        min_silence_ms=350,
        word_timestamps=False,
        batch_mode="segments",
        batch_size_value=5,
        direct_segment_asr=False,  # Auto-falls back to Direct ASR because no Timing Draft exists
    )

    with patch("core.asr.TimingBatchWorker.TimingBatchWorker", FakeDirectWorker):
        gen_svc.start_generation(request, 60000)

    assert len(launched_workers) == 1
    assert launched_workers[0].request.include_text is True
    assert launched_workers[0].request.target_segment_count == 5
    assert launched_workers[0].request.start_ms == 0
    assert len(streamed_ui) == 2

    # Cancel mid-run -> must keep the 2 already-streamed segments on disk!
    gen_svc.cancel_generation()

    art_id = project_service.current_project.state.subtitle_artifact_id
    art = project_service.artifact_store.get(art_id)
    saved = json.loads(open(art.path, encoding="utf-8").read())
    assert [s["text"] for s in saved["segments"]] == ["Câu một trực tiếp", "Câu hai trực tiếp"]
    assert len(completed_batches) == 1


def test_sub_editor_upsert_streamed_segment_timing_and_fill_in_place(qapp):
    editor = SubtitleEditorWidget()
    try:
        idx0 = editor.upsert_streamed_segment(1000, 2500, "", is_timing=True)
        assert idx0 == 0
        assert len(editor.all_segments) == 1
        assert editor.all_segments[0]["text"] == "[ Chưa có nội dung ]"

        # Streaming Full Subtitle text into the existing empty timing slot updates in-place
        idx_filled = editor.upsert_streamed_segment(1050, 2480, "Xin chào thế giới", is_timing=False)
        assert idx_filled == 0
        assert len(editor.all_segments) == 1
        assert editor.all_segments[0]["text"] == "Xin chào thế giới"

        # Streaming a brand-new segment appends in chronological order
        idx1 = editor.upsert_streamed_segment(3000, 4500, "Câu tiếp theo", is_timing=False)
        assert idx1 == 1
        assert len(editor.all_segments) == 2
        assert editor.all_segments[1]["stt"] == "2"
    finally:
        editor.deleteLater()


def test_panel_enables_direct_segment_asr_without_timing_and_toggles_override_checkbox(qapp):
    mock_svc = MagicMock()
    mock_svc.is_running = False
    mock_svc.project_service = MagicMock()
    mock_svc.project_service.current_project = None
    panel = SubtitleGenerationPanel(mock_svc)
    try:
        panel.cmb_mode.setCurrentIndex(panel.cmb_mode.findData("asr"))
        panel.refresh_batch_mode_availability()
        assert panel.cmb_batch_mode.findData("time") == -1
        assert panel.cmb_batch_mode.currentData() == "segments"
        seg_idx = panel.cmb_batch_mode.findData("segments")
        assert panel.cmb_batch_mode.model().item(seg_idx).isEnabled()
        panel.cmb_batch_mode.setCurrentIndex(seg_idx)

        # No timing -> direct mode automatically, range 1..50, checkbox hidden
        assert panel.spin_batch_val.minimum() == 1
        assert panel.spin_batch_val.maximum() == 50
        assert not panel.chk_direct_segment_asr.isVisibleTo(panel)
        assert "không cần Timing sẵn" in panel.lbl_batch_size_hint.text()

        # With unfilled timing -> checkbox appears and toggling switches to direct 1..50 range
        panel._get_current_segments = lambda: [
            {"id": f"s{i}", "start_ms": i * 1000, "end_ms": (i + 1) * 1000, "text": "[ Chưa có nội dung ]"}
            for i in range(6)
        ]
        panel._sync_batch_spin_limits(reset_default=True)
        assert panel.chk_direct_segment_asr.isVisibleTo(panel)
        assert panel.spin_batch_val.maximum() == 6

        panel.chk_direct_segment_asr.setChecked(True)
        assert panel.spin_batch_val.maximum() == 50
        assert "Gen tiếp sau câu #6" in panel.lbl_batch_size_hint.text()

        # Drawer horizontal overflow regression: batch hint & long SRT names must never push scroll content wider than drawer viewport
        from PySide6.QtWidgets import QScrollArea
        panel.take_model_config_widget()
        panel.take_asr_vad_config_widget()
        panel.cmb_subtitle_source.addItem("very_long_external_subtitle_filename_that_should_elide_cleanly_2026.srt", "ext_long")
        panel.cmb_subtitle_source.setCurrentIndex(1)
        panel.resize(470, 720)
        panel.show()
        qapp.processEvents()
        sa = panel.findChild(QScrollArea)
        assert sa is not None
        assert sa.widget().minimumSizeHint().width() <= sa.viewport().width()
        assert sa.widget().width() <= sa.viewport().width()

        # Completion status text auto-clears after timeout and is cancelled if a new run starts
        panel.lbl_status.setText("Hoàn tất tạo phụ đề · Đã gen 5 câu mới (100%).")
        panel._on_finish()
        assert panel._status_clear_timer.isActive()
        panel._clear_transient_status()
        assert panel.lbl_status.text() == ""

        panel._schedule_status_auto_clear(4000)
        assert panel._status_clear_timer.isActive()
        panel._set_ui_state_running()
        assert not panel._status_clear_timer.isActive()
    finally:
        panel.close()
        panel.deleteLater()


def test_direct_segment_asr_syncs_authoritative_live_srt_rows_and_preserves_preset(tmp_path):
    """When live editor rows (with SRT string timestamps) are ahead of stale artifact, direct segment ASR must continue after live end_ms instead of duplicating."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from core.asr.generation_service import SubtitleGenerationService
    from core.asr.subtitle_generation_request import SubtitleGenerationRequest

    artifact_path = tmp_path / "sub.sub.json"
    stored = {
        "segments": [
            {"id": "old1", "start_ms": 1000, "end_ms": 5000, "text": "Old stale", "status": "generated"}
        ]
    }
    artifact = SimpleNamespace(artifact_id="art1", path=str(artifact_path), revision=1, updated_at="")

    proj = SimpleNamespace(
        project_id="p1",
        source=SimpleNamespace(fingerprint="fp1", path="demo.mp4"),
        state=SimpleNamespace(subtitle_artifact_id="art1"),
    )
    proj_svc = SimpleNamespace(current_project=proj, mark_dirty=MagicMock())
    whisper = MagicMock()
    svc = SubtitleGenerationService(whisper, proj_svc)
    svc.artifact_service = MagicMock()
    svc.artifact_service.load_data.side_effect = lambda _p: {"segments": list(stored["segments"])}
    svc.artifact_service._save_atomic.side_effect = lambda _p, d: stored.__setitem__("segments", list(d["segments"]))
    svc.artifact_service.content_hash.return_value = "h1"
    svc.checkpoint_manager = MagicMock()

    # Live editor has 2 rows using SRT strings up to 00:14:23,924 (863924 ms)
    live_rows = [
        {"id": "r1", "start": "00:00:01,000", "end": "00:00:05,000", "text": "Edited 1"},
        {"id": "r2", "start": "00:14:21,954", "end": "00:14:23,924", "text": "Edited 2"},
    ]
    req = SubtitleGenerationRequest(
        request_id="req1",
        project_id="p1",
        source_fingerprint="fp1",
        video_path="demo.mp4",
        model_size="large-v3",
        compute_type="float16",
        language="ja",
        use_vad=True,
        min_silence_ms=300,
        word_timestamps=False,
        batch_mode="segments",
        batch_size_value=10,
        vad_threshold=0.45,
        vad_speech_pad_ms=250,
        vad_max_speech_duration_s=6.0,
        moan_filter=True,
        condition_on_previous_text=False,
        direct_segment_asr=True,
    )

    captured_reqs = []
    class _FakeWorker:
        def __init__(self, treq):
            captured_reqs.append(treq)
            self.progress_signal = MagicMock()
            self.segment_streamed_signal = MagicMock()
            self.finished_signal = MagicMock()
            self.error_signal = MagicMock()
            self.finished = MagicMock()
        def start(self):
            pass

    with patch("core.asr.TimingBatchWorker.TimingBatchWorker", _FakeWorker):
        svc._start_direct_segment_generation(req, artifact, existing_segments=live_rows)

    assert len(captured_reqs) == 1
    treq = captured_reqs[0]
    assert treq.start_ms == 863924
    assert treq.start_segment_index == 3
    assert treq.vad_threshold == 0.45
    assert len(stored["segments"]) == 2
    assert stored["segments"][1]["end_ms"] == 863924


def test_faster_whisper_bounded_vad_streaming_shifts_slice_offsets(tmp_path):
    """Streaming callback during max_speech_duration_s slicing must shift timestamps by sp_start instead of duplicating at batch start."""
    import wave
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from core.asr.faster_whisper_service import FasterWhisperService
    from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
    from core.asr.subtitle_generation_request import SubtitleGenerationRequest

    wav_path = tmp_path / "batch.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * (16000 * 20))  # 20s

    svc = FasterWhisperService()
    svc.device = "cpu"
    svc.current_model_size = "large-v3"
    svc.current_compute_type = "int8"

    call_idx = {"n": 0}
    def _fake_transcribe(_audio, **_opts):
        call_idx["n"] += 1
        seg = SimpleNamespace(
            start=0.5,
            end=2.5,
            text="こんにちは" if call_idx["n"] == 1 else "ありがとう",
            no_speech_prob=0.1,
            avg_logprob=-0.2,
            compression_ratio=1.0,
            words=None,
        )
        return iter([seg]), SimpleNamespace(language="ja", duration=5.0, duration_after_vad=2.0)

    svc.model = SimpleNamespace(transcribe=_fake_transcribe)
    svc._extract_batch_audio = lambda _req, _batch: (str(wav_path), str(tmp_path))

    streamed = []
    svc._segment_stream_callback = streamed.append

    req = SubtitleGenerationRequest(
        request_id="r1",
        project_id="p1",
        source_fingerprint="fp",
        video_path="demo.mp4",
        model_size="large-v3",
        compute_type="int8",
        language="ja",
        use_vad=True,
        min_silence_ms=300,
        word_timestamps=False,
        batch_mode="time",
        batch_size_value=1,
        vad_threshold=0.45,
        vad_speech_pad_ms=250,
        vad_max_speech_duration_s=6.0,
    )
    batch = SubtitleGenerationBatch(
        batch_id="b1", start_ms=10000, end_ms=30000, status="RUNNING", revision=1, created_at="", updated_at=""
    )

    fake_chunks = [
        {"start": 0, "end": 5 * 16000},
        {"start": 12 * 16000, "end": 17 * 16000},
    ]
    with patch("faster_whisper.audio.decode_audio", return_value=[0.0] * (16000 * 20)), \
         patch("faster_whisper.vad.get_speech_timestamps", return_value=fake_chunks):
        res = svc.transcribe_batch(req, batch, is_cancelled=lambda: False)

    assert len(streamed) == 2
    assert streamed[0]["start_ms"] == 10500 and streamed[0]["end_ms"] == 12500
    assert streamed[1]["start_ms"] == 22500 and streamed[1]["end_ms"] == 24500
    assert len(res.segments) == 2
    assert res.segments[0].start_ms == 10500
    assert res.segments[1].start_ms == 22500


def test_timing_batch_worker_progressive_slices_deduplicates_overlap_echo(tmp_path):
    """Progressive 25s slices with 2.0s overlap must drop duplicate echo text & <0.35s clamped stubs across boundaries."""
    import wave
    from types import SimpleNamespace
    from core.asr.TimingBatchWorker import TimingBatchWorker
    from core.asr.timing_run_request import TimingRunRequest

    wav_path = tmp_path / "long_chunk.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * (16000 * 35))  # 35s -> 2 slices: [0..25] and [23..35]

    req = TimingRunRequest(
        video_path="demo.mp4",
        start_ms=0,
        target_segment_count=10,
        model_size="large-v3",
        vad_preset="custom",
        vad_threshold=0.45,
        vad_speech_pad_ms=250,
        vad_max_speech_duration_s=6.0,
        include_text=True,
    )
    worker = TimingBatchWorker(req)
    slice_calls = {"n": 0}

    def _fake_transcribe(_sub_wav, **_kw):
        slice_calls["n"] += 1
        if slice_calls["n"] == 1:
            segs = [
                SimpleNamespace(start=22.5, end=24.8, text="こんにちは", no_speech_prob=0.1, avg_logprob=-0.2, words=None),
            ]
        else:
            # Offset = 23.0s -> [0.0..2.2] shifts to [23.0..25.2] (same text echo!) and [3.0..5.0] shifts to [26.0..28.0] (new!)
            segs = [
                SimpleNamespace(start=0.0, end=2.2, text="こんにちは", no_speech_prob=0.1, avg_logprob=-0.2, words=None),
                SimpleNamespace(start=3.0, end=5.0, text="ありがとう", no_speech_prob=0.1, avg_logprob=-0.2, words=None),
            ]
        return iter(segs), SimpleNamespace(language="ja", language_probability=0.99, duration_after_vad=3.0)

    fake_model = SimpleNamespace(transcribe=_fake_transcribe)
    segs, _info = worker._transcribe_progressive_slices(fake_model, str(wav_path), {"language": "ja"})
    assert [s.text for s in segs] == ["こんにちは", "ありがとう"]
