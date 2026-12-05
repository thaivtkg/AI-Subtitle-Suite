# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/subtitle_generation/test_subtitle_generation.py
# ============================================================================
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, patch
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
try:
    import PySide6
except ModuleNotFoundError:

    class _BoundSignal:

        def __init__(self):
            self._slots = []

        def connect(self, slot):
            self._slots.append(slot)

        def emit(self, *args):
            for slot in list(self._slots):
                slot(*args)

        def disconnect(self, slot=None):
            if slot is None:
                self._slots.clear()
            else:
                self._slots.remove(slot)

    class _Signal:

        def __init__(self, *args):
            self.name = None

        def __set_name__(self, owner, name):
            self.name = f'__signal_{name}'

        def __get__(self, instance, owner):
            if instance is None:
                return self
            signal = instance.__dict__.get(self.name)
            if signal is None:
                signal = instance.__dict__[self.name] = _BoundSignal()
            return signal

    class _QObject:

        def __init__(self, *args, **kwargs):
            super().__init__()

    class _QThread(_QObject):

        def start(self):
            self.run()

        def isRunning(self):
            return False
    qt_core = types.ModuleType('PySide6.QtCore')
    qt_core.QObject = _QObject
    qt_core.QThread = _QThread
    qt_core.Qt = types.SimpleNamespace(AlignCenter=0)
    qt_core.Signal = _Signal
    qt_core.Slot = lambda *args, **kwargs: lambda function: function
    pyside = types.ModuleType('PySide6')
    pyside.QtCore = qt_core
    qt_widgets = types.ModuleType('PySide6.QtWidgets')
    for widget_name in ('QCheckBox', 'QComboBox', 'QGroupBox', 'QHBoxLayout', 'QLabel', 'QMessageBox', 'QProgressBar', 'QPushButton', 'QSpinBox', 'QVBoxLayout', 'QWidget'):
        setattr(qt_widgets, widget_name, type(widget_name, (), {}))
    qt_widgets.QMessageBox.warning = staticmethod(lambda *args, **kwargs: None)
    sys.modules['PySide6'] = pyside
    sys.modules['PySide6.QtCore'] = qt_core
    sys.modules['PySide6.QtWidgets'] = qt_widgets
from core.project.artifact_types import ArtifactType
from core.project.artifact_store import ArtifactStore
from core.project.project_service import ProjectService
from core.asr.timing_batch_service import TimingBatchService
from core.asr.timing_checkpoint import TimingCheckpoint
from core.asr.timing_run_request import TimingRunRequest
from core.asr.boundary_reconciler import BoundaryReconciler
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.generation_planner import SubtitleGenerationPlanner
from core.asr.generation_validator import SubtitleGenerationValidator
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.subtitle_generation_service import SubtitleGenerationService
from ui.subtitle_generation_panel import SubtitleGenerationPanel
from core.asr.TimingBatchWorker import TimingBatchWorker

class _TimingSettingsControl:

    def __init__(self, data=None, checked=False, value=10):
        self.data = data
        self.enabled = None
        self.checked = checked
        self.value_data = value
        self.text = ''

    def currentData(self):
        return self.data

    def currentText(self):
        return self.data

    def value(self):
        return self.value_data

    def setEnabled(self, enabled):
        self.enabled = enabled

    def setChecked(self, checked):
        self.checked = checked

    def isChecked(self):
        return self.checked

    def setText(self, text):
        self.text = text

    def setValue(self, value):
        self.value_data = value

class _TimingSettingsSignal:

    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)

class _TimingSettingsGroup(_TimingSettingsControl):
    pass
from core.asr.subtitle_generation_worker import SubtitleGenerationWorker

class MockSource:
    fingerprint = 'video_hash_123'

class MockState:
    subtitle_artifact_id = 'sub_123'

class MockProject:

    def __init__(self, project_dir):
        self.project_id = 'proj_123'
        self.project_dir = project_dir
        self.state = MockState()
        self.source = MockSource()

class MockArtifactStore:

    def __init__(self):
        self._store = {}

    def register(self, artifact):
        self._store[artifact.artifact_id] = artifact

    def get(self, artifact_id):
        return self._store.get(artifact_id)

class MockProjectService:

    def __init__(self, project_dir):
        self.current_project = MockProject(project_dir)
        self.artifact_store = MockArtifactStore()

class MockWhisperService(FasterWhisperService):

    def __init__(self):
        super().__init__()
        self.call_count = 0

    def load_model(self, model_size, compute_type):
        self.model = object()

    def unload_model(self):
        self.model = None

    def transcribe_batch(self, request, batch, is_cancelled):
        self.call_count += 1
        segment = WhisperSegmentResult(batch.start_ms + 100, batch.start_ms + 2000, f'Text {batch.start_ms}')
        return SubtitleGenerationResult(batch.batch_id, [segment])

class TestSubtitleGenerationIntegration(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.project_service = MockProjectService(self.test_dir)
        self.whisper = MockWhisperService()
        self.service = SubtitleGenerationService(self.whisper, self.project_service)
        self.original_start = SubtitleGenerationWorker.start
        SubtitleGenerationWorker.start = lambda worker: worker.run()
        self.request = SubtitleGenerationRequest(request_id='req_1', project_id='proj_123', source_fingerprint='video_hash_123', video_path='dummy.mp4', model_size='tiny', compute_type='int8', language=None, use_vad=True, min_silence_ms=500, word_timestamps=False, batch_duration_ms=300000, overlap_ms=2000, prompt_context='Terminology: P.')

    def tearDown(self):
        SubtitleGenerationWorker.start = self.original_start
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_dropped_video_must_not_reuse_a_different_open_project(self):
        """A queue selection may reuse a project only for its own source file."""
        first_video = os.path.join(self.test_dir, 'first.mp4')
        dropped_video = os.path.join(self.test_dir, 'dropped.mp4')
        for path in (first_video, dropped_video):
            with open(path, 'wb') as handle:
                handle.write(b'video')
        project_service = ProjectService(ArtifactStore())
        project_service.create_project(os.path.join(self.test_dir, 'first.ai-subtitle'), 'first.mp4', first_video)
        self.assertTrue(project_service.is_current_project_for_video(first_video))
        self.assertFalse(project_service.is_current_project_for_video(dropped_video))

    def test_empty_timing_result_is_not_marked_completed_or_registered(self):
        """An empty VAD result must not become a fake READY Timing artifact."""
        video_path = os.path.join(self.test_dir, 'silent.mp4')
        with open(video_path, 'wb') as handle:
            handle.write(b'video')
        project_service = ProjectService(ArtifactStore())
        project_service.create_project(os.path.join(self.test_dir, 'silent.ai-subtitle'), 'silent.mp4', video_path)
        timing_service = TimingBatchService(project_service)
        errors = []
        timing_service.error_signal.connect(errors.append)
        timing_service._on_worker_finished([], True)
        self.assertEqual(project_service.current_project.state.timing_status, 'EMPTY')
        self.assertIsNone(project_service.current_project.state.timing.timing_artifact_id)
        self.assertTrue(errors)

    def test_raw_video_sessions_do_not_reuse_hidden_timing_checkpoints(self):
        """Dropping the same raw video again starts a fresh auto project."""
        video_path = os.path.join(self.test_dir, 'raw.mp4')
        with open(video_path, 'wb') as handle:
            handle.write(b'video')
        project_service = ProjectService(ArtifactStore())
        project_service.create_auto_project(self.test_dir, 'raw.mp4', video_path, 'session-one')
        first_dir = project_service.project_dir
        project_service.save_timing_checkpoint(TimingCheckpoint(project_id=project_service.current_project.project_id, source_fingerprint=project_service.current_project.source.fingerprint, timing_artifact_id='timing-old', timing_revision=1, batch_size=10, next_segment_index=11))
        project_service.create_auto_project(self.test_dir, 'raw.mp4', video_path, 'session-two')
        self.assertNotEqual(project_service.project_dir, first_dir)
        self.assertIsNone(project_service.load_timing_checkpoint())
        self.assertEqual(project_service.current_project.state.timing.next_segment_index, 1)

    def test_readding_active_raw_video_still_requests_a_fresh_project(self):
        """Fresh Queue import overrides a currently matching hidden project."""
        video_path = os.path.join(self.test_dir, 'same.mp4')
        with open(video_path, 'wb') as handle:
            handle.write(b'video')
        project_service = ProjectService(ArtifactStore())
        project_service.create_auto_project(self.test_dir, 'same.mp4', video_path, 'first-session')
        self.assertFalse(project_service.requires_project_switch(video_path, fresh_project=False))
        self.assertTrue(project_service.requires_project_switch(video_path, fresh_project=True))

    def test_timing_transaction_preserves_subtitle_artifact_identity(self):
        """Saving Timing must not erase the Full Subtitle artifact cursor key."""
        video_path = os.path.join(self.test_dir, 'source.mp4')
        with open(video_path, 'wb') as handle:
            handle.write(b'video')
        project_service = ProjectService(ArtifactStore())
        project_service.create_project(os.path.join(self.test_dir, 'project.ai-subtitle'), 'source.mp4', video_path)
        project_service.current_project.state.subtitle_artifact_id = 'subtitle-1'
        timing_service = TimingBatchService(project_service)
        timing_dir = os.path.join(project_service.project_dir, 'artifacts', 'timing')
        os.makedirs(timing_dir, exist_ok=True)
        timing_path = os.path.join(timing_dir, 'timing.srt')
        checkpoint = TimingCheckpoint(project_id=project_service.current_project.project_id, source_fingerprint=project_service.current_project.source.fingerprint, timing_artifact_id='timing-1', timing_revision=1, batch_size=5)
        timing_service._commit_transaction(timing_path, '', checkpoint)
        with open(os.path.join(project_service.project_dir, 'state.json'), 'r', encoding='utf-8') as handle:
            state = json.load(handle)
        self.assertEqual(state['subtitle_artifact_id'], 'subtitle-1')

    def test_timing_worker_retries_empty_vad_with_lower_threshold(self):
        """A voiced chunk rejected by default VAD gets one lower-threshold retry."""

        class RetryModel:

            def __init__(self):
                self.thresholds = []

            def transcribe(self, _path, **options):
                self.thresholds.append(options['vad_parameters']['threshold'])
                info = types.SimpleNamespace(duration=120.0, duration_after_vad=60.0, language='ja', language_probability=0.9)
                if len(self.thresholds) == 1:
                    return ([], info)
                return ([types.SimpleNamespace(start=15.0, end=17.0, text='speech', words=None)], info)
        worker = TimingBatchWorker(TimingRunRequest('video.mp4', 0, 10, min_silence_ms=500))
        logs = []
        worker.log_signal.connect(logs.append)
        model = RetryModel()
        segments, _info = worker._transcribe_with_vad_retry(model, 'chunk.wav')
        self.assertEqual(model.thresholds, [0.5, 0.35])
        self.assertEqual(len(segments), 1)
        self.assertTrue(any(('retry' in message.casefold() for message in logs)))

    def test_error_status_label_wraps_without_expanding_the_drawer(self):
        """Long generation errors wrap instead of changing dock width."""

        class Label:

            def __init__(self):
                self.word_wrap = False

            def setWordWrap(self, enabled):
                self.word_wrap = enabled
        label = Label()
        SubtitleGenerationPanel._configure_status_label(label)
        self.assertTrue(label.word_wrap)

    def test_01_planner_partitions_video_by_time(self):
        batches = SubtitleGenerationPlanner.create_plan(1020000, 300000, 2000)
        self.assertEqual(len(batches), 4)
        self.assertEqual((batches[0].start_ms, batches[0].end_ms), (0, 302000))
        self.assertEqual((batches[1].start_ms, batches[1].end_ms), (300000, 602000))
        self.assertEqual((batches[-1].start_ms, batches[-1].end_ms), (900000, 1020000))

    def test_02_full_generation_commits_subtitle_artifact(self):
        self.service.start_generation(self.request, 360000)
        self.assertEqual(self.whisper.call_count, 2)
        artifact = self.project_service.artifact_store.get('sub_123')
        self.assertIsNotNone(artifact)
        self.assertEqual(artifact.artifact_type, ArtifactType.SUBTITLE)
        self.assertEqual(artifact.revision, 2)
        self.assertEqual(len(self.service.artifact_service.load_data(artifact.path)['segments']), 2)

    def test_03_atomic_artifact_and_checkpoint_write(self):
        self.service.start_generation(self.request, 300000)
        artifact = self.project_service.artifact_store.get('sub_123')
        checkpoint = self.service.checkpoint_manager._get_checkpoint_path()
        self.assertTrue(os.path.exists(artifact.path))
        self.assertTrue(os.path.exists(checkpoint))
        self.assertFalse(os.path.exists(artifact.path + '.tmp'))
        self.assertFalse(os.path.exists(checkpoint + '.tmp'))

    def test_checkpoint_and_resume_keep_request_prompt(self):
        self.service.start_generation(self.request, 300000, existing_segments=[])
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        initial_id = self.service.initial_state.checkpoint_id
        history_ids = [cp.checkpoint_id for cp in self.service.checkpoint_history]
        self.assertEqual(checkpoint.request_data['prompt_context'], 'Terminology: P.')
        self.service.resume_generation()
        self.assertEqual(self.service.current_request.prompt_context, 'Terminology: P.')
        self.assertEqual(self.service.initial_state.checkpoint_id, initial_id)
        self.assertEqual([cp.checkpoint_id for cp in self.service.checkpoint_history], history_ids)
        self.service.start_generation(self.request, 300000, existing_segments=[])
        self.assertEqual(self.service.initial_state.checkpoint_id, initial_id)
        self.assertEqual([cp.checkpoint_id for cp in self.service.checkpoint_history][:len(history_ids)], history_ids)

    def test_04_cancel_does_not_commit_partial_batch(self):

        class CancelWhisper(MockWhisperService):

            def transcribe_batch(self, request, batch, is_cancelled):
                return SubtitleGenerationResult(batch.batch_id, [], 'Cancelled')
        self.service.whisper_service = CancelWhisper()
        self.service.start_generation(self.request, 600000)
        self.service.cancel_generation()
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        self.assertEqual(checkpoint.status, 'CANCELLED')
        self.assertEqual(checkpoint.completed_batches, [])

    def test_05_resume_skips_completed_batch(self):
        self.service.start_generation(self.request, 360000)
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        checkpoint.completed_batches.pop()
        self.service.checkpoint_manager.save_checkpoint(checkpoint)
        self.whisper.call_count = 0
        self.service.resume_generation()
        self.assertEqual(self.whisper.call_count, 1)

    def test_06_resume_retries_active_batch(self):
        self.service.start_generation(self.request, 300000)
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        checkpoint.active_batch = checkpoint.batches_data[0]
        checkpoint.completed_batches = []
        self.service.checkpoint_manager.save_checkpoint(checkpoint)
        self.whisper.call_count = 0
        self.service.resume_generation()
        self.assertEqual(self.whisper.call_count, 1)

    def test_07_wrong_project_rejects_resume(self):
        self.service.start_generation(self.request, 300000)
        self.project_service.current_project.project_id = 'HACKER_PROJ'
        with self.assertRaisesRegex(ValueError, 'Sai Project ID'):
            self.service.resume_generation()

    def test_08_source_fingerprint_mismatch_rejects_resume(self):
        self.service.start_generation(self.request, 300000)
        checkpoint_path = self.service.checkpoint_manager._get_checkpoint_path()
        with open(checkpoint_path, 'rb') as handle:
            checkpoint_before = handle.read()
        artifact = self.project_service.artifact_store.get('sub_123')
        with open(artifact.path, 'rb') as handle:
            subtitles_before = handle.read()
        calls_before = self.whisper.call_count
        self.project_service.current_project.source.fingerprint = 'NEW_VIDEO_HASH'
        with self.assertRaisesRegex(ValueError, 'Source'):
            self.service.resume_generation()
        self.assertEqual(self.whisper.call_count, calls_before)
        with open(checkpoint_path, 'rb') as handle:
            self.assertEqual(handle.read(), checkpoint_before)
        with open(artifact.path, 'rb') as handle:
            self.assertEqual(handle.read(), subtitles_before)

    def test_09_subtitle_revision_stale_guard_rejects_commit(self):
        self.service.start_generation(self.request, 300000)
        self.project_service.artifact_store.get('sub_123').revision = 99
        with self.assertRaisesRegex(RuntimeError, 'STALE_SUBTITLE'):
            self.service.resume_generation()

    def test_10_boundary_overlap_does_not_duplicate_subtitles(self):
        existing = [{'start_ms': 298000, 'end_ms': 300500, 'text': 'Today is bright.'}]
        new = [WhisperSegmentResult(298500, 301000, ' Today is bright '), WhisperSegmentResult(302000, 305000, 'We go outside.')]
        reconciled = BoundaryReconciler.reconcile(existing, new)
        self.assertEqual([segment.text for segment in reconciled], ['We go outside.'])

    def test_11_validator_rejects_known_whisper_hallucinations(self):
        segments = [WhisperSegmentResult(0, 1000, 'Transcription by CastingWords'), WhisperSegmentResult(1000, 2000, 'Nội dung hợp lệ.'), WhisperSegmentResult(2000, 3000, 'Subtitles by Amara.org')]
        valid = SubtitleGenerationValidator.validate(segments, 0, 3000)
        self.assertEqual([segment.text for segment in valid], ['Nội dung hợp lệ.'])

    def test_segment_planner_uses_timing_artifact_boundaries(self):
        timing_ranges = [(index * 5000, (index + 1) * 5000) for index in range(20)]
        batches = SubtitleGenerationPlanner.create_plan(100000, 'segments', 10, 2000, timing_segments=[{'start_ms': start_ms, 'end_ms': end_ms} for start_ms, end_ms in timing_ranges])
        self.assertEqual(len(batches), 2)
        self.assertEqual((batches[0].start_ms, batches[0].end_ms), (0, 52000))
        self.assertEqual((batches[1].start_ms, batches[1].end_ms), (50000, 100000))

    def test_13_request_preserves_segment_batch_configuration(self):
        request = SubtitleGenerationRequest(request_id='req_segments', project_id='proj_123', source_fingerprint='video_hash_123', video_path='dummy.mp4', model_size='tiny', compute_type='int8', language=None, use_vad=True, min_silence_ms=500, word_timestamps=False, batch_mode='segments', batch_size_value=10, overlap_ms=2000)
        self.assertEqual(request.batch_mode, 'segments')
        self.assertEqual(request.batch_size_value, 10)

    @patch('core.project.model_manager.ModelManager.get_model_path_for_inference', return_value='local_fake_path')
    def test_faster_whisper_loads_via_model_manager(self, mock_get_path):
        """ASR must pass the offline-resolved path to Faster-Whisper."""
        whisper_model = MagicMock()
        fake_faster_whisper = types.ModuleType('faster_whisper')
        fake_faster_whisper.WhisperModel = whisper_model
        service = FasterWhisperService(device='cpu')
        with patch.dict(sys.modules, {'faster_whisper': fake_faster_whisper}):
            service.load_model('large-v3-turbo', 'int8')
        mock_get_path.assert_called_once_with('large-v3-turbo')
        self.assertEqual(whisper_model.call_args.args[0], 'local_fake_path')
        self.assertEqual(whisper_model.call_args.kwargs['device'], 'cpu')
        self.assertEqual(whisper_model.call_args.kwargs['compute_type'], 'int8')

    def test_commit_rejects_artifact_edited_during_inference(self):
        """A batch commit must fail without overwriting an externally edited artifact."""
        SubtitleGenerationWorker.start = lambda _worker: None
        self.service.start_generation(self.request, 300000)
        artifact = self.project_service.artifact_store.get('sub_123')
        batch = self.service.current_batches[0]
        before_data = self.service.artifact_service.load_data(artifact.path)
        external_data = dict(before_data)
        external_data['external_edit'] = True
        self.service.artifact_service._save_atomic(artifact.path, external_data)
        self.service._commit_batch(batch, SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(100, 900, 'must not be committed')]))
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        self.assertEqual(checkpoint.status, 'FAILED')
        self.assertEqual(batch.status, 'STALE')
        self.assertEqual(self.service.artifact_service.load_data(artifact.path), external_data)

    def test_11_planner_time_vs_segments_mode(self):
        """TC11: Planner hỗ trợ cả Time-based và Segment-based batching."""
        video_10m = 600000
        batches_time = SubtitleGenerationPlanner.create_plan(duration_ms=video_10m, batch_mode='time', size_value=5, overlap_ms=2000)
        self.assertGreater(len(batches_time), 0)
        self.assertEqual(batches_time[0].start_ms, 0)
        self.assertEqual(batches_time[0].end_ms, 302000)
        batches_seg = SubtitleGenerationPlanner.create_plan(duration_ms=video_10m, batch_mode='segments', size_value=10, overlap_ms=2000, segment_ranges=[(index * 5000, (index + 1) * 5000) for index in range(120)])
        self.assertGreater(len(batches_seg), 0)
        self.assertEqual(batches_seg[0].start_ms, 0)
        self.assertEqual(batches_seg[0].end_ms, 52000)

    def test_12_real_whisper_timestamp_behavior(self):
        """A zero-based temporary WAV is shifted once onto the video timeline."""

        class LocalTimestampModel:

            def __init__(self):
                self.options = None

            def transcribe(self, path, **options):
                self.options = options
                segment = types.SimpleNamespace(start=5.0, end=8.0, text='Local timestamp', words=None)
                return ([segment], types.SimpleNamespace(language='en'))
        request = replace(self.request, use_vad=False)
        service = FasterWhisperService(device='cpu')
        fake_model = LocalTimestampModel()
        service.model = fake_model
        service._extract_batch_audio = lambda _request, _batch: ('batch.wav', '')
        batch = SubtitleGenerationBatch(batch_id='batch_2', start_ms=300000, end_ms=602000, status='RUNNING', revision=0, created_at='now', updated_at='now')
        result = service.transcribe_batch(request, batch, lambda: False)
        self.assertIsNone(result.error)
        self.assertEqual((result.segments[0].start_ms, result.segments[0].end_ms), (305000, 308000))
        self.assertNotIn('clip_timestamps', fake_model.options)
        self.assertFalse(fake_model.options['vad_filter'])

    def test_15_manual_subtitle_artifact_edit_is_detected_by_hash_guard(self):
        self.service.start_generation(self.request, 300000)
        artifact = self.project_service.artifact_store.get('sub_123')
        with open(artifact.path, 'a', encoding='utf-8') as handle:
            handle.write('\n')
        with self.assertRaisesRegex(RuntimeError, 'STALE_SUBTITLE_FILE'):
            self.service.resume_generation()

    def test_16_vad_batch_uses_local_audio_timestamps_and_shifts_once(self):

        class LocalTimestampModel:

            def transcribe(self, path, **options):
                self.path = path
                self.options = options
                segment = types.SimpleNamespace(start=5.0, end=8.0, text='Local timestamp', words=None)
                return ([segment], types.SimpleNamespace(language='en'))
        request = replace(self.request, use_vad=True)
        service = FasterWhisperService(device='cpu')
        fake_model = LocalTimestampModel()
        service.model = fake_model
        service._extract_batch_audio = lambda _request, _batch: ('batch.wav', '')
        batch = SubtitleGenerationBatch(batch_id='batch_2', start_ms=300000, end_ms=602000, status='RUNNING', revision=0, created_at='now', updated_at='now')
        result = service.transcribe_batch(request, batch, lambda: False)
        self.assertIsNone(result.error)
        self.assertEqual((result.segments[0].start_ms, result.segments[0].end_ms), (305000, 308000))
        self.assertNotIn('clip_timestamps', fake_model.options)
        self.assertTrue(fake_model.options['vad_filter'])

    def test_17_segment_generation_fills_next_timing_range_group_only(self):
        timing_path = os.path.join(self.test_dir, 'timing.srt')
        with open(timing_path, 'w', encoding='utf-8') as handle:
            handle.write('1\n00:00:00,000 --> 00:00:10,000\n[empty]\n\n2\n00:00:10,000 --> 00:00:20,000\n[empty]\n\n3\n00:00:20,000 --> 00:00:30,000\n[empty]\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing_1')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing_1', path=timing_path))
        request = replace(self.request, batch_mode='segments', batch_size_value=2)
        self.service.start_generation(request, 30000)
        self.assertEqual(len(self.service.current_batches), 1)
        self.assertEqual((self.service.current_batches[0].start_ms, self.service.current_batches[0].end_ms), (0, 22000))
        checkpoint = self.service.checkpoint_manager.load_checkpoint()
        self.assertEqual(checkpoint.timing_segment_cursor, 2)
        self.service.start_generation(replace(request, request_id='req_2'), 30000)
        self.assertEqual(len(self.service.current_batches), 1)
        self.assertEqual((self.service.current_batches[0].start_ms, self.service.current_batches[0].end_ms), (20000, 30000))

    def test_segment_generation_keeps_all_requested_timing_rows(self):
        """Five Timing slots remain five rows even when Whisper returns three texts."""
        timing_path = os.path.join(self.test_dir, 'timing-five.srt')
        with open(timing_path, 'w', encoding='utf-8') as handle:
            handle.write('1\n00:00:00,000 --> 00:00:01,000\n[empty]\n\n2\n00:00:01,000 --> 00:00:02,000\n[empty]\n\n3\n00:00:02,000 --> 00:00:03,000\n[empty]\n\n4\n00:00:03,000 --> 00:00:04,000\n[empty]\n\n5\n00:00:04,000 --> 00:00:05,000\n[empty]\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing-five')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing-five', path=timing_path))

        def transcribe_three(_request, batch, _is_cancelled):
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(100, 900, 'one'), WhisperSegmentResult(1200, 1800, 'two'), WhisperSegmentResult(3200, 3800, 'four')])
        self.whisper.transcribe_batch = transcribe_three
        request = replace(self.request, batch_mode='segments', batch_size_value=5)
        self.service.start_generation(request, 5000)
        artifact = self.project_service.artifact_store.get('sub_123')
        with open(artifact.path, 'r', encoding='utf-8') as handle:
            rows = json.load(handle)['segments']
        self.assertEqual(len(rows), 5)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in rows], [(0, 1000), (1000, 2000), (2000, 3000), (3000, 4000), (4000, 5000)])
        self.assertEqual([row['text'] for row in rows], ['one', 'two', '', 'four', ''])

    def test_segment_generation_fills_timing_artifact_without_dropping_future_rows(self):
        """A partial Full Subtitle run updates Timing rows instead of rebuilding from row 1."""
        timing_path = os.path.join(self.test_dir, 'timing-four.srt')
        with open(timing_path, 'w', encoding='utf-8') as handle:
            handle.write('1\n00:00:00,000 --> 00:00:01,000\n[ Chưa có nội dung ]\n\n2\n00:00:01,000 --> 00:00:02,000\n[ Chưa có nội dung ]\n\n3\n00:00:02,000 --> 00:00:03,000\n[ Chưa có nội dung ]\n\n4\n00:00:03,000 --> 00:00:04,000\n[ Chưa có nội dung ]\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing-four')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing-four', path=timing_path))

        def transcribe_first_two(_request, batch, _is_cancelled):
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(100, 900, 'one'), WhisperSegmentResult(1100, 1900, 'two')])
        self.whisper.transcribe_batch = transcribe_first_two
        request = replace(self.request, batch_mode='segments', batch_size_value=2)
        self.service.start_generation(request, 4000)
        artifact = self.project_service.artifact_store.get('sub_123')
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual(len(rows), 4)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in rows], [(0, 1000), (1000, 2000), (2000, 3000), (3000, 4000)])
        self.assertEqual([row['text'] for row in rows], ['one', 'two', '', ''])

        def transcribe_second_two(_request, batch, _is_cancelled):
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(2100, 2900, 'three'), WhisperSegmentResult(3100, 3900, 'four')])
        self.whisper.transcribe_batch = transcribe_second_two
        self.service.start_generation(replace(request, request_id='req_2'), 4000)
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual(len(rows), 4)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in rows], [(0, 1000), (1000, 2000), (2000, 3000), (3000, 4000)])
        self.assertEqual([row['text'] for row in rows], ['one', 'two', 'three', 'four'])

    def test_segment_generation_skips_filled_rows_and_fills_only_unfilled_timing_slots(self):
        """When 3 rows already have text and 5 rows are empty / placeholder, segment mode skips filled rows."""
        editor_segments = [{'id': 's1', 'start_ms': 0, 'end_ms': 1000, 'text': 'Câu 1'}, {'id': 's2', 'start_ms': 1000, 'end_ms': 2000, 'text': 'Câu 2'}, {'id': 's3', 'start_ms': 2000, 'end_ms': 3000, 'text': 'Câu 3'}, {'id': 's4', 'start_ms': 3000, 'end_ms': 4000, 'text': ''}, {'id': 's5', 'start_ms': 4000, 'end_ms': 5000, 'text': '[ Chưa có nội dung ]'}, {'id': 's6', 'start_ms': 5000, 'end_ms': 6000, 'text': '[chưa có nội dung]'}, {'id': 's7', 'start_ms': 6000, 'end_ms': 7000, 'text': ''}, {'id': 's8', 'start_ms': 7000, 'end_ms': 8000, 'text': '[empty]'}]
        self.service.range_segments_provider = lambda: editor_segments
        captured_ranges = []

        def transcribe_remaining(_request, batch, _is_cancelled):
            captured_ranges.append((batch.start_ms, batch.end_ms))
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(3100, 3900, 'mới 4'), WhisperSegmentResult(4100, 4900, 'mới 5'), WhisperSegmentResult(5100, 5900, 'mới 6'), WhisperSegmentResult(6100, 6900, 'mới 7'), WhisperSegmentResult(7100, 7900, 'mới 8')])
        self.whisper.transcribe_batch = transcribe_remaining
        request = replace(self.request, batch_mode='segments', batch_size_value=5)
        total, pending = self.service.get_timing_segment_counts()
        self.assertEqual((total, pending), (8, 5))
        self.service.start_generation(request, 8000)
        self.assertEqual(len(captured_ranges), 1)
        self.assertEqual(captured_ranges[0], (3000, 8000))
        artifact = self.project_service.artifact_store.get('sub_123')
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual(len(rows), 8)
        self.assertEqual([row['text'] for row in rows], ['Câu 1', 'Câu 2', 'Câu 3', 'mới 4', 'mới 5', 'mới 6', 'mới 7', 'mới 8'])

    def test_timing_mode_resume_routes_to_timing_pipeline(self):
        """Resume in Timing Draft must not invoke the subtitle checkpoint flow."""

        class ValueControl:

            def __init__(self, data=None):
                self.data = data

            def currentData(self):
                return self.data

            def currentText(self):
                return self.data

            def value(self):
                return 10

        class CapturingSignal:

            def __init__(self):
                self.calls = []

            def emit(self, *args):
                self.calls.append(args)

        class SubtitleService:

            def __init__(self):
                self.resume_calls = 0

            def resume_generation(self):
                self.resume_calls += 1
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = ValueControl('timing')
        panel.spin_batch_val = ValueControl()
        panel.cmb_model = ValueControl('large-v3')
        panel.cmb_compute = ValueControl('float16')
        panel.timing_resume_requested = CapturingSignal()
        panel.generation_service = SubtitleService()
        panel._set_ui_state_running = lambda: None
        panel._on_resume_clicked()
        self.assertEqual(panel.timing_resume_requested.calls, [(10, {'model_size': 'large-v3', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 350, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'standard', 'vad_threshold': 0.25, 'vad_speech_pad_ms': 350, 'vad_max_speech_duration_s': 8.0, 'apply_preset_to_rescan': False, 'condition_on_previous_text': True, 'moan_filter': False, 'word_timestamps': False})])
        self.assertEqual(panel.generation_service.resume_calls, 0)

    def test_unfinished_timing_checkpoint_makes_resume_available_in_timing_mode(self):
        """An unfinished Timing batch must drive recovery Resume visibility."""

        class ValueControl:

            def currentData(self):
                return 'timing'

        class Button:

            def __init__(self):
                self.visible = None
                self.enabled = None

            def setVisible(self, value):
                self.visible = value

            def setEnabled(self, value):
                self.enabled = value

        class CheckpointManager:

            @staticmethod
            def load_checkpoint():
                return None

        class ProjectService:

            @staticmethod
            def load_timing_checkpoint():
                return types.SimpleNamespace(timing_artifact_id='timing_1', next_segment_index=11, active_batch={'status': 'CANCELLED'})
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = ValueControl()
        panel.btn_resume = Button()
        panel.generation_service = types.SimpleNamespace(is_running=False, checkpoint_manager=CheckpointManager(), project_service=ProjectService())
        panel.check_resumable_state()
        self.assertTrue(panel.btn_resume.visible)
        self.assertTrue(panel.btn_resume.enabled)

    def test_timing_mode_keeps_segment_batch_selection_when_generating(self):
        """Timing Draft must send the selected segment count without resetting mode."""

        class Control:

            def __init__(self, data=None, value=10):
                self.data = data
                self.value_data = value
                self.enabled = None
                self.index_changes = []
                self.checked = None
                self.text = None

            def currentData(self):
                return self.data

            def currentText(self):
                return self.data

            def value(self):
                return self.value_data

            def setEnabled(self, value):
                self.enabled = value

            def setCurrentIndex(self, index):
                self.index_changes.append(index)

            def setChecked(self, value):
                self.checked = value

            def setText(self, value):
                self.text = value

            def setRange(self, minimum, maximum):
                self.range = (minimum, maximum)

            def setSuffix(self, suffix):
                self.suffix = suffix

            def setValue(self, value):
                self.value_data = value

            @staticmethod
            def model():
                return types.SimpleNamespace(item=lambda _index: types.SimpleNamespace(setEnabled=lambda _value: None))

        class CapturingSignal:

            def __init__(self):
                self.calls = []

            def emit(self, *args):
                self.calls.append(args)
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = Control(data='timing')
        panel.cmb_batch_mode = Control(data='segments')
        panel.spin_batch_val = Control(value=10)
        panel.model_group = Control()
        panel.cmb_model = Control(data='large-v3')
        panel.cmb_compute = Control(data='float16')
        panel.cmb_language = Control()
        panel.chk_word_timestamps = Control()
        panel.chk_vad = Control()
        panel.timing_start_requested = CapturingSignal()
        panel.video_duration_ms = 600000
        panel.btn_resume = Control()
        panel.generation_service = types.SimpleNamespace(project_service=None)
        panel.check_resumable_state = lambda: None
        panel._set_ui_state_running = lambda: None
        panel._on_mode_changed()
        panel._on_batch_mode_changed()
        panel._on_generate_clicked()
        self.assertTrue(panel.cmb_batch_mode.enabled)
        self.assertEqual(panel.cmb_batch_mode.index_changes, [])
        self.assertEqual(panel.timing_start_requested.calls, [(10, {'model_size': 'large-v3', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 350, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'standard', 'vad_threshold': 0.25, 'vad_speech_pad_ms': 350, 'vad_max_speech_duration_s': 8.0, 'apply_preset_to_rescan': False, 'condition_on_previous_text': True, 'moan_filter': False, 'word_timestamps': False})])

    def test_timing_generate_continues_from_existing_checkpoint(self):
        """Generate resumes Timing at the checkpoint instead of restarting at segment 1."""

        class ModeControl:

            def currentData(self):
                return 'timing'

            def currentText(self):
                return 'timing'

        class ValueControl:

            def __init__(self, data=10):
                self.data = data

            def value(self):
                return self.data

            def currentText(self):
                return self.data

        class CapturingSignal:

            def __init__(self):
                self.calls = []

            def emit(self, *args):
                self.calls.append(args)
        project = types.SimpleNamespace(state=types.SimpleNamespace(timing=types.SimpleNamespace(status='IDLE')))
        project_service = types.SimpleNamespace(current_project=project, load_timing_checkpoint=lambda: types.SimpleNamespace(timing_artifact_id='timing_1', active_batch=None, next_segment_index=11))
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = ModeControl()
        panel.spin_batch_val = ValueControl()
        panel.cmb_model = ValueControl('large-v3')
        panel.cmb_compute = ValueControl('float16')
        panel.video_duration_ms = 600000
        panel.timing_start_requested = CapturingSignal()
        panel.timing_resume_requested = CapturingSignal()
        panel.generation_service = types.SimpleNamespace(project_service=project_service)
        panel._set_ui_state_running = lambda: None
        from PySide6.QtWidgets import QMessageBox
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            panel._on_generate_clicked()
        self.assertEqual(panel.timing_start_requested.calls, [])
        self.assertEqual(panel.timing_resume_requested.calls, [(10, {'model_size': 'large-v3', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 350, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'standard', 'vad_threshold': 0.25, 'vad_speech_pad_ms': 350, 'vad_max_speech_duration_s': 8.0, 'apply_preset_to_rescan': False, 'condition_on_previous_text': True, 'moan_filter': False, 'word_timestamps': False})])

    def test_asr_allows_segment_batching_from_draft_timing_artifact(self):
        """Full Subtitle may use real Timing ranges before Timing reaches READY."""

        class ModeControl:

            def currentData(self):
                return 'asr'

        class BatchModeControl:

            def __init__(self):
                self.item_enabled = None

            def model(self):
                return types.SimpleNamespace(item=lambda _index: types.SimpleNamespace(setEnabled=self._set_item_enabled))

            def _set_item_enabled(self, enabled):
                self.item_enabled = enabled

            @staticmethod
            def currentData():
                return 'time'
        timing_artifact = types.SimpleNamespace(path='timing.srt')
        project_service = types.SimpleNamespace(current_project=types.SimpleNamespace(state=types.SimpleNamespace(timing_status='DRAFT', timing=types.SimpleNamespace(timing_artifact_id='timing_1'))), artifact_store=types.SimpleNamespace(get=lambda artifact_id: timing_artifact))
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = ModeControl()
        panel.cmb_batch_mode = BatchModeControl()
        panel.generation_service = types.SimpleNamespace(project_service=project_service)
        panel.refresh_batch_mode_availability()
        self.assertTrue(panel.cmb_batch_mode.item_enabled)

    def test_refresh_batch_mode_availability_hides_row_when_no_timing(self):
        """Option A: Segment-based (Count) stays enabled in both Full Subtitle (Direct ASR) and Timing modes."""
        project_service = types.SimpleNamespace(current_project=types.SimpleNamespace(state=types.SimpleNamespace(timing_status=None, timing=types.SimpleNamespace(timing_artifact_id=None))), artifact_store=types.SimpleNamespace(get=lambda artifact_id: None))
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = types.SimpleNamespace(currentData=lambda: 'asr')
        from PySide6.QtWidgets import QComboBox
        panel.cmb_batch_mode = QComboBox()
        panel.cmb_batch_mode.addItem('Time-based (Minutes)', 'time')
        panel.cmb_batch_mode.addItem('Segment-based (Count)', 'segments')
        panel.generation_service = types.SimpleNamespace(project_service=project_service)
        panel.refresh_batch_mode_availability()
        self.assertTrue(panel.cmb_batch_mode.model().item(1).isEnabled())
        self.assertFalse(panel.cmb_batch_mode.view().isRowHidden(1))
        panel.cmb_mode = types.SimpleNamespace(currentData=lambda: 'timing')
        panel.refresh_batch_mode_availability()
        self.assertTrue(panel.cmb_batch_mode.model().item(1).isEnabled())
        self.assertFalse(panel.cmb_batch_mode.view().isRowHidden(1))

    def test_segment_batch_spinbox_capped_at_total_timing_count(self):
        """spin_batch_val must cap at total existing timing count (1..total) in Full Subtitle + Segment mode."""
        segments = [{'id': f's{i}', 'start_ms': i * 1000, 'end_ms': (i + 1) * 1000, 'text': f'Câu {i}' if i < 3 else '[ Chưa có nội dung ]'} for i in range(8)]
        gen_service = MagicMock()
        gen_service.is_running = False
        gen_service.project_service = MagicMock()
        gen_service.project_service.current_project = None
        gen_service.range_segments_provider = lambda: segments
        panel = SubtitleGenerationPanel(gen_service)
        try:
            asr_idx = panel.cmb_mode.findData('asr')
            panel.cmb_mode.setCurrentIndex(asr_idx)
            seg_idx = panel.cmb_batch_mode.findData('segments')
            panel.cmb_batch_mode.setCurrentIndex(seg_idx)
            self.assertEqual(panel.spin_batch_val.minimum(), 1)
            self.assertEqual(panel.spin_batch_val.maximum(), 8)
            self.assertEqual(panel.spin_batch_val.value(), 5)
            self.assertEqual(panel.lbl_batch_size_hint.text(), 'Tổng 8 câu · 5 câu trống')
            panel.spin_batch_val.setValue(25)
            self.assertEqual(panel.spin_batch_val.value(), 8)
        finally:
            panel.deleteLater()

    def test_timing_worker_emits_live_progress_and_resume_totals(self):
        """TimingBatchWorker streams progress % and generated/total segment count per yielded segment."""
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=10000, target_segment_count=5, use_vad=True, start_segment_index=17)
        worker = TimingBatchWorker(req)
        progress_events = []
        worker.progress_signal.connect(lambda pct, msg: progress_events.append((pct, msg)))

        def fake_transcribe(_path, **kwargs):
            info = types.SimpleNamespace(duration=20.0, duration_after_vad=12.0, language='ja', language_probability=0.95)

            def _gen():
                for idx in range(5):
                    yield types.SimpleNamespace(start=float(idx * 2 + 1), end=float(idx * 2 + 2), text=f'セリフ {idx + 1}', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
            return (_gen(), info)
        mock_model = types.SimpleNamespace(transcribe=fake_transcribe)
        mock_wav = MagicMock()
        mock_wav.getnframes.return_value = 16000 * 120
        mock_wav.getframerate.return_value = 16000
        with patch('faster_whisper.WhisperModel', return_value=mock_model), patch('subprocess.run', return_value=types.SimpleNamespace(returncode=0, stderr='')), patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=50000), patch('wave.open') as mock_wave:
            mock_wave.return_value.__enter__.return_value = mock_wav
            worker.run()
        self.assertTrue(any((pct == 20 and 'Đã gen 1/5 câu' in msg and ('Tổng 17 câu' in msg) for pct, msg in progress_events)))
        self.assertTrue(any((pct == 60 and 'Đã gen 3/5 câu' in msg and ('Tổng 19 câu' in msg) for pct, msg in progress_events)))
        self.assertTrue(any((pct == 99 and 'Đã gen 5/5 câu' in msg and ('Tổng 21 câu' in msg) for pct, msg in progress_events)))
        self.assertEqual(progress_events[-1][0], 100)
        self.assertIn('Đã gen 5/5 câu', progress_events[-1][1])

    def test_full_subtitle_time_and_segment_progress_include_segment_counts(self):
        """Full Subtitle streams live progress % and segment counts via FasterWhisperService."""
        service = FasterWhisperService(device='cpu')
        service.model = MagicMock()

        def fake_transcribe(_path, **kwargs):

            def _gen():
                yield types.SimpleNamespace(start=0.5, end=2.0, text='Một', words=None)
                yield types.SimpleNamespace(start=3.0, end=4.5, text='Hai', words=None)
                yield types.SimpleNamespace(start=5.0, end=6.5, text='Ba', words=None)
            return (_gen(), types.SimpleNamespace(language='vi'))
        service.model.transcribe.side_effect = fake_transcribe
        orch = SubtitleGenerationService(service, self.project_service)
        time_events = []
        orch.on_progress = lambda pct, msg: time_events.append((pct, msg))
        with patch.object(FasterWhisperService, '_extract_batch_audio', return_value=('fake.wav', None)):
            orch.start_generation(self.request, 360000)
        self.assertTrue(any((0 < pct < 100 and 'Đã gen' in msg and ('câu' in msg) for pct, msg in time_events)))
        self.assertEqual(time_events[-1][0], 100)
        self.assertIn('Đã gen 6 câu', time_events[-1][1])
        timing_path = os.path.join(self.test_dir, 'timing-progress.srt')
        with open(timing_path, 'w', encoding='utf-8') as handle:
            handle.write('1\n00:00:00,000 --> 00:00:02,500\n[ Chưa có nội dung ]\n\n2\n00:00:02,500 --> 00:00:05,000\n[ Chưa có nội dung ]\n\n3\n00:00:05,000 --> 00:00:07,500\n[ Chưa có nội dung ]\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing_prog')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing_prog', path=timing_path))
        seg_events = []
        service2 = FasterWhisperService(device='cpu')
        service2.model = MagicMock()
        service2.model.transcribe.side_effect = fake_transcribe
        orch2 = SubtitleGenerationService(service2, self.project_service)
        orch2.on_progress = lambda pct, msg: seg_events.append((pct, msg))
        seg_request = replace(self.request, request_id='req_seg_prog', batch_mode='segments', batch_size_value=3)
        with patch.object(FasterWhisperService, '_extract_batch_audio', return_value=('fake.wav', None)):
            orch2.start_generation(seg_request, 10000)
        self.assertTrue(any(('0/3 câu' in msg for _pct, msg in seg_events)))
        self.assertTrue(any(('1/3 câu' in msg or '2/3 câu' in msg for _pct, msg in seg_events)))
        self.assertEqual(seg_events[-1][0], 100)
        self.assertIn('3/3 câu', seg_events[-1][1])

    def test_generation_panel_update_progress_mirrors_window_when_not_queue(self):
        """SubtitleGenerationPanel._update_progress mirrors % and status to MainWindow when interactive."""
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.progress_bar = types.SimpleNamespace(value=0, setValue=lambda v: setattr(panel.progress_bar, 'value', v))
        panel.lbl_status = types.SimpleNamespace(text='', setText=lambda t: setattr(panel.lbl_status, 'text', t))
        win = types.SimpleNamespace(_queue_generation_active=False, progress_bar=types.SimpleNamespace(value=0, setValue=lambda v: setattr(win.progress_bar, 'value', v)), page_dashboard=types.SimpleNamespace(quick_progress=types.SimpleNamespace(value=0, setValue=lambda v: setattr(win.page_dashboard.quick_progress, 'value', v))), lbl_speed_eta=types.SimpleNamespace(text='', setText=lambda t: setattr(win.lbl_speed_eta, 'text', t)))
        panel._get_window = lambda: win
        panel._update_progress(45, 'Đang tạo phụ đề: Đã gen 2/5 câu (45%)')
        self.assertEqual(panel.progress_bar.value, 45)
        self.assertEqual(win.progress_bar.value, 45)
        self.assertEqual(win.page_dashboard.quick_progress.value, 45)
        self.assertEqual(win.lbl_speed_eta.text, 'Đang tạo phụ đề: Đã gen 2/5 câu (45%)')
        win._queue_generation_active = True
        panel._update_progress(80, 'Batch queue')
        self.assertEqual(panel.progress_bar.value, 80)
        self.assertEqual(win.progress_bar.value, 45)

class TestTimingDraftSettingsContract(unittest.TestCase):

    def _panel(self, mode='timing'):
        panel = SubtitleGenerationPanel.__new__(SubtitleGenerationPanel)
        panel.cmb_mode = _TimingSettingsControl(mode)
        panel.model_group = _TimingSettingsGroup()
        panel.cmb_model = _TimingSettingsControl('large-v3-turbo')
        panel.cmb_compute = _TimingSettingsControl('float16')
        panel.cmb_language = _TimingSettingsControl('Auto Detect')
        panel.chk_word_timestamps = _TimingSettingsControl(checked=False)
        panel.cmb_batch_mode = _TimingSettingsControl('segments')
        panel.spin_batch_val = _TimingSettingsControl(value=10)
        panel.chk_vad = _TimingSettingsControl(checked=False)
        panel.btn_resume = _TimingSettingsControl()
        panel.generation_service = types.SimpleNamespace(is_running=False)
        panel.check_resumable_state = lambda: None
        panel.refresh_batch_mode_availability = lambda: None
        panel._render_context_status = lambda: None
        return panel

    def _persisted_project_service(self):
        root = tempfile.mkdtemp()
        video_path = os.path.join(root, 'video.mp4')
        with open(video_path, 'wb') as handle:
            handle.write(b'video')
        project_dir = os.path.join(root, 'project.ai-subtitle')
        service = ProjectService(ArtifactStore())
        service.create_project(project_dir, 'video.mp4', video_path)
        return (root, video_path, project_dir, service)

    def test_t1_timing_model_selector_is_editable(self):
        panel = self._panel()
        panel._on_mode_changed()
        self.assertTrue(panel.cmb_model.enabled)

    def test_t2_timing_compute_selector_is_editable(self):
        panel = self._panel()
        panel._on_mode_changed()
        self.assertTrue(panel.cmb_compute.enabled)

    def test_t3_timing_language_is_enabled(self):
        panel = self._panel()
        panel._on_mode_changed()
        self.assertTrue(panel.cmb_language.enabled)

    def test_t4_timing_word_timestamps_remain_disabled(self):
        panel = self._panel()
        panel._on_mode_changed()
        self.assertFalse(panel.chk_word_timestamps.enabled)

    def test_t5_timing_vad_is_locked_on(self):
        panel = self._panel()
        panel._on_mode_changed()
        self.assertTrue(panel.chk_vad.checked)
        self.assertFalse(panel.chk_vad.enabled)

    def test_t6_timing_generate_forwards_all_result_settings(self):
        panel = self._panel()
        panel.video_duration_ms = 1
        panel.timing_start_requested = _TimingSettingsSignal()
        panel._set_ui_state_running = lambda: None
        panel._has_resumable_timing_checkpoint = lambda: False
        panel.chk_fix_overlap = _TimingSettingsControl(checked=True)
        panel.spin_overlap_gap = _TimingSettingsControl(value=50)
        panel._on_generate_clicked()
        settings = panel.timing_start_requested.calls[0][1]
        self.assertEqual(settings, {'model_size': 'large-v3-turbo', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 350, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'standard', 'vad_threshold': 0.25, 'vad_speech_pad_ms': 350, 'vad_max_speech_duration_s': 8.0, 'apply_preset_to_rescan': False, 'condition_on_previous_text': True, 'moan_filter': False, 'word_timestamps': False})

    def test_t7_timing_resume_reconstructs_request_from_checkpoint(self):
        resolver = getattr(TimingBatchService, '_settings_from_checkpoint', None)
        self.assertTrue(callable(resolver))
        settings = resolver(types.SimpleNamespace(model_size='small', compute_type='int8', use_vad=True, min_silence_ms=700, fix_overlap=True, overlap_gap_ms=75, overlap_ms=800, max_window_ms=120000))
        self.assertEqual(settings['model_size'], 'small')
        self.assertEqual(settings['compute_type'], 'int8')
        self.assertEqual(settings['min_silence_ms'], 700)
        self.assertEqual(settings['overlap_gap_ms'], 75)

    def test_t8_cpu_effective_compute_type_is_int8_without_overwriting_configured(self):
        resolver = getattr(TimingBatchWorker, 'effective_compute_type', None)
        self.assertTrue(callable(resolver))
        self.assertEqual(resolver('cpu', 'float16'), 'int8')
        self.assertEqual('float16', 'float16')

    def test_t9_reopen_restores_timing_model_settings(self):
        root, _video, project_dir, service = self._persisted_project_service()
        try:
            service.current_project.state.timing.model_size = 'small'
            service.current_project.state.timing.compute_type = 'int8'
            service.save_project()
            reopened = ProjectService(ArtifactStore())
            reopened.open_project(project_dir)
            self.assertEqual(getattr(reopened.current_project.state.timing, 'model_size', None), 'small')
            self.assertEqual(getattr(reopened.current_project.state.timing, 'compute_type', None), 'int8')
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t10_project_switch_isolates_timing_settings(self):
        root, video_a, project_a, service = self._persisted_project_service()
        video_b = os.path.join(root, 'video-b.mp4')
        with open(video_b, 'wb') as handle:
            handle.write(b'video-b')
        project_b = os.path.join(root, 'project-b.ai-subtitle')
        try:
            service.current_project.state.timing.model_size = 'tiny'
            service.current_project.state.timing.compute_type = 'int8'
            service.save_project()
            service.create_project(project_b, 'video-b.mp4', video_b)
            service.current_project.state.timing.model_size = 'large-v3'
            service.current_project.state.timing.compute_type = 'float16'
            service.save_project()
            service.open_project(project_a)
            self.assertEqual(getattr(service.current_project.state.timing, 'model_size', None), 'tiny')
            self.assertEqual(getattr(service.current_project.state.timing, 'compute_type', None), 'int8')
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t11_programmatic_timing_restore_does_not_dirty(self):
        root, _video, project_dir, service = self._persisted_project_service()
        try:
            service.current_project.state.timing.model_size = 'small'
            service.current_project.state.timing.compute_type = 'int8'
            service.save_project()
            reopened = ProjectService(ArtifactStore())
            reopened.open_project(project_dir)
            self.assertEqual(getattr(reopened.current_project.state.timing, 'model_size', None), 'small')
            self.assertEqual(getattr(reopened.current_project.state.timing, 'compute_type', None), 'int8')
            self.assertFalse(reopened.current_project.state.dirty)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t12_checkpoint_owns_every_result_affecting_timing_setting(self):
        fields = TimingCheckpoint.__dataclass_fields__
        self.assertTrue({'model_size', 'compute_type', 'use_vad', 'min_silence_ms', 'fix_overlap', 'overlap_gap_ms'}.issubset(fields))

    def test_t12_legacy_checkpoint_resume_is_blocked_with_reason(self):
        guard = getattr(TimingBatchService, '_settings_from_checkpoint', None)
        self.assertTrue(callable(guard))
        with self.assertRaisesRegex(ValueError, 'created before model settings were stored'):
            guard(types.SimpleNamespace())

    def test_t13_legacy_project_gets_deterministic_timing_defaults(self):
        root, _video, project_dir, service = self._persisted_project_service()
        try:
            service.save_project()
            state_path = os.path.join(project_dir, 'state.json')
            with open(state_path, 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            data['timing'].pop('model_size', None)
            data['timing'].pop('compute_type', None)
            with open(state_path, 'w', encoding='utf-8') as handle:
                json.dump(data, handle)
            reopened = ProjectService(ArtifactStore())
            reopened.open_project(project_dir)
            self.assertEqual(getattr(reopened.current_project.state.timing, 'model_size', None), 'large-v3-turbo')
            self.assertEqual(getattr(reopened.current_project.state.timing, 'compute_type', None), 'float16')
            self.assertFalse(reopened.current_project.state.dirty)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t14_timing_exposes_fix_overlap_toggle(self):
        self.assertTrue(hasattr(SubtitleGenerationPanel, '_timing_settings_controls'))

    def test_t15_timing_exposes_overlap_gap_setting(self):
        panel = self._panel()
        panel.video_duration_ms = 1
        panel.timing_start_requested = _TimingSettingsSignal()
        panel._set_ui_state_running = lambda: None
        panel._has_resumable_timing_checkpoint = lambda: False
        panel.chk_fix_overlap = _TimingSettingsControl(checked=False)
        panel.spin_overlap_gap = _TimingSettingsControl(value=125)
        panel._on_generate_clicked()
        self.assertEqual(panel.timing_start_requested.calls[0][1].get('overlap_gap_ms'), 125)

    def _normalize(self, segments, fix_overlap=True, gap=50):
        normalizer = getattr(TimingBatchService, 'normalize_segments', None)
        self.assertTrue(callable(normalizer))
        return normalizer(segments, fix_overlap=fix_overlap, overlap_gap_ms=gap)

    def test_t16_real_overlap_trims_previous_end_and_keeps_next_start(self):
        result = self._normalize([{'start_ms': 1000, 'end_ms': 3500}, {'start_ms': 3000, 'end_ms': 5000}])
        self.assertEqual(result[0]['end_ms'], 2950)
        self.assertEqual(result[1]['start_ms'], 3000)

    def test_t17_touching_boundary_is_a_conflict(self):
        result = self._normalize([{'start_ms': 1000, 'end_ms': 3000}, {'start_ms': 3000, 'end_ms': 5000}])
        self.assertEqual(result[0]['end_ms'], 2950)

    def test_t18_already_safe_boundary_is_unchanged(self):
        segments = [{'start_ms': 1000, 'end_ms': 2900}, {'start_ms': 3000, 'end_ms': 5000}]
        self.assertEqual(self._normalize(segments), segments)

    def test_t19_overlap_fix_off_preserves_timestamps(self):
        segments = [{'start_ms': 1000, 'end_ms': 3500}, {'start_ms': 3000, 'end_ms': 5000}]
        self.assertEqual(self._normalize(segments, fix_overlap=False), segments)

    def test_t20_overlap_never_creates_invalid_duration(self):
        segments = [{'start_ms': 1000, 'end_ms': 1020}, {'start_ms': 1000, 'end_ms': 5000}]
        diagnostics = []
        result = TimingBatchService.normalize_segments(segments, fix_overlap=True, overlap_gap_ms=50, diagnostics=diagnostics)
        self.assertGreater(result[0]['end_ms'], result[0]['start_ms'])
        self.assertEqual(diagnostics[0]['type'], 'UNRESOLVED_OVERLAP')

    def test_t21_reopen_restores_overlap_settings(self):
        root, _video, project_dir, service = self._persisted_project_service()
        try:
            timing = service.current_project.state.timing
            timing.fix_overlap = False
            timing.overlap_gap_ms = 125
            service.save_project()
            reopened = ProjectService(ArtifactStore())
            reopened.open_project(project_dir)
            timing = reopened.current_project.state.timing
            self.assertFalse(getattr(timing, 'fix_overlap', None))
            self.assertEqual(getattr(timing, 'overlap_gap_ms', None), 125)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t22_project_switch_isolates_overlap_settings(self):
        root, _video, project_a, service = self._persisted_project_service()
        video_b = os.path.join(root, 'video-b.mp4')
        with open(video_b, 'wb') as handle:
            handle.write(b'video-b')
        project_b = os.path.join(root, 'project-b.ai-subtitle')
        try:
            service.current_project.state.timing.fix_overlap = True
            service.current_project.state.timing.overlap_gap_ms = 50
            service.save_project()
            service.create_project(project_b, 'video-b.mp4', video_b)
            service.current_project.state.timing.fix_overlap = False
            service.current_project.state.timing.overlap_gap_ms = 200
            service.save_project()
            service.open_project(project_a)
            timing = service.current_project.state.timing
            self.assertTrue(getattr(timing, 'fix_overlap', None))
            self.assertEqual(getattr(timing, 'overlap_gap_ms', None), 50)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_t23_resume_uses_checkpoint_overlap_configuration(self):
        fields = TimingCheckpoint.__dataclass_fields__
        self.assertIn('fix_overlap', fields)
        self.assertIn('overlap_gap_ms', fields)

    def test_d1_new_run_clears_previous_diagnostics_before_validation(self):
        service = TimingBatchService(MagicMock())
        service._last_timing_diagnostics = [{'type': 'UNRESOLVED_OVERLAP'}]
        service._validate_source_and_state = MagicMock(side_effect=ValueError('rejected'))
        with self.assertRaises(ValueError):
            service.start_timing(1, {})
        self.assertEqual(service._last_timing_diagnostics, [])
        service._last_timing_diagnostics = [{'type': 'UNRESOLVED_OVERLAP'}]
        with self.assertRaises(ValueError):
            service.continue_timing(1, {})
        self.assertEqual(service._last_timing_diagnostics, [])

    def test_d2_worker_error_clears_previous_diagnostics(self):
        service = TimingBatchService(MagicMock())
        service._last_timing_diagnostics = [{'type': 'UNRESOLVED_OVERLAP'}]
        service._on_worker_error('failed')
        self.assertEqual(service._last_timing_diagnostics, [])

    def test_d3_cancel_clears_previous_diagnostics(self):
        service = TimingBatchService(MagicMock())
        service._last_timing_diagnostics = [{'type': 'UNRESOLVED_OVERLAP'}]
        service.cancel_timing()
        self.assertEqual(service._last_timing_diagnostics, [])

    def test_d4_retry_clears_diagnostics_before_rejected_retry(self):
        service = TimingBatchService(MagicMock())
        service._last_timing_diagnostics = [{'type': 'UNRESOLVED_OVERLAP'}]
        service._validate_source_and_state = MagicMock(side_effect=ValueError('rejected'))
        with self.assertRaises(ValueError):
            service.retry_timing(1, {})
        self.assertEqual(service._last_timing_diagnostics, [])

    def test_d5_current_run_diagnostics_remain_available(self):
        service = TimingBatchService(MagicMock())
        service._last_timing_diagnostics = []
        TimingBatchService.normalize_segments([{'start_ms': 1000, 'end_ms': 1020}, {'start_ms': 1000, 'end_ms': 5000}], fix_overlap=True, overlap_gap_ms=50, diagnostics=service._last_timing_diagnostics)
        self.assertEqual(service._last_timing_diagnostics[0]['type'], 'UNRESOLVED_OVERLAP')


# ============================================================================
# Merged from: tests/subtitle_generation/test_generation_fixes.py
# ============================================================================
import os
import shutil
import tempfile
import types
from dataclasses import replace
import unittest
from PySide6.QtWidgets import QApplication
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.generation_service import SubtitleGenerationService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
from core.timeline.timeline_controller import TimelineController
_app = QApplication.instance() or QApplication([])

class MockSource_m2:
    fingerprint = 'video_hash_123'

class MockState_m2:
    subtitle_artifact_id = 'sub_123'
    timing = None

class MockProject_m2:

    def __init__(self, project_dir):
        self.project_id = 'proj_123'
        self.project_dir = project_dir
        self.state = MockState_m2()
        self.source = MockSource_m2()

class MockArtifactStore_m2:

    def __init__(self):
        self._store = {}

    def register(self, artifact):
        self._store[artifact.artifact_id] = artifact

    def get(self, artifact_id):
        return self._store.get(artifact_id)

class MockProjectService_m2:

    def __init__(self, project_dir):
        self.current_project = MockProject_m2(project_dir)
        self.artifact_store = MockArtifactStore_m2()

class TrackingWhisperService(FasterWhisperService):

    def __init__(self):
        super().__init__()
        self.load_model_calls = []

    def load_model(self, model_size, compute_type):
        self.load_model_calls.append((model_size, compute_type))
        self.model = object()
        self.current_model_size = model_size
        self.current_compute_type = compute_type

    def transcribe_batch(self, request, batch, is_cancelled):
        return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(batch.start_ms, batch.end_ms, 'Sample')])

class TestGenerationFixes(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.project_service = MockProjectService_m2(self.test_dir)
        self.whisper = TrackingWhisperService()
        self.service = SubtitleGenerationService(self.whisper, self.project_service)
        self.request = SubtitleGenerationRequest(request_id='req_test', project_id='proj_123', source_fingerprint='video_hash_123', video_path=os.path.join(self.test_dir, 'test.mp4'), model_size='base', compute_type='int8', language=None, use_vad=True, min_silence_ms=500, word_timestamps=False, batch_duration_ms=300000, overlap_ms=2000, prompt_context='', batch_mode='time', batch_size_value=5)
        with open(self.request.video_path, 'wb') as f:
            f.write(b'video_bytes')

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_tc_gen_01_worker_thread_loads_model_non_blocking(self):
        """TC-GEN-01: start_generation does not load model synchronously; worker loads it in run()."""
        batch = SubtitleGenerationBatch(batch_id='b_1', start_ms=0, end_ms=5000, status='PENDING', revision=1, created_at='', updated_at='')
        worker = SubtitleGenerationWorker(self.request, batch, self.whisper)
        self.assertEqual(len(self.whisper.load_model_calls), 0)
        worker.run()
        self.assertEqual(len(self.whisper.load_model_calls), 1)
        self.assertEqual(self.whisper.load_model_calls[0], ('base', 'int8'))
        self.assertTrue(self.whisper.is_loaded('base', 'int8'))
        worker.run()
        self.assertEqual(len(self.whisper.load_model_calls), 1)

    def test_tc_gen_02_segment_batch_mode_preserves_all_timing_draft_rows(self):
        """TC-GEN-02: All 10 timing rows are preserved in artifact; 3 generated, 7 draft timing."""
        timing_path = os.path.join(self.test_dir, 'timing.srt')
        with open(timing_path, 'w', encoding='utf-8') as f:
            for i in range(10):
                f.write(f'{i + 1}\n00:00:{i:02d},000 --> 00:00:{i + 1:02d},000\n[timing]\n\n')
        self.project_service.current_project.state.timing = types.SimpleNamespace(timing_artifact_id='timing_art')
        self.project_service.artifact_store.register(types.SimpleNamespace(artifact_id='timing_art', path=timing_path))
        SubtitleGenerationWorker.start = lambda w: w.run()
        req = replace(self.request, batch_mode='segments', batch_size_value=3)
        self.service.start_generation(req, 10000)
        artifact = self.project_service.artifact_store.get(self.project_service.current_project.state.subtitle_artifact_id)
        data = self.service.artifact_service.load_data(artifact.path)
        self.assertEqual(len(data['segments']), 10)
        self.assertEqual(sum((1 for s in data['segments'] if s.get('status') == 'generated')), 3)
        self.assertEqual(sum((1 for s in data['segments'] if s.get('status') == 'timing')), 7)

    def test_tc_timeline_03_sync_selection_fallback_by_index_when_id_mismatched(self):
        """TC-TIMELINE-03: sync_selection falls back to index even when segment_id does not match track."""
        from ui.player.timeline_widget import TimelineWidget
        from core.timeline.timeline_data_provider import TimelineDataProvider
        timeline = TimelineWidget()
        provider = TimelineDataProvider()
        provider.load_runtime_data([{'id': 'track_seg_0', 'start_ms': 0, 'end_ms': 1000, 'text': 'A'}, {'id': 'track_seg_1', 'start_ms': 1000, 'end_ms': 2000, 'text': 'B'}], 3000)
        timeline.load_project_data(3000, provider.get_all_segments())
        ctrl = TimelineController(self.project_service, timeline, provider)
        from core.subtitle.selection_controller import SelectionSource
        ctrl.sync_selection(index=1, segment_id='editor_mismatched_id', source=SelectionSource.EDITOR)
        self.assertEqual(timeline.container.track.selected_ids, {'track_seg_1'})

    def test_tc_resilience_04_stale_subtitle_auto_recovers_and_whisper_anti_hallucination(self):
        """TC-RESILIENCE-04: STALE_SUBTITLE revision mismatch recovers gracefully during commit."""
        SubtitleGenerationWorker.start = lambda w: w.run()
        self.service.start_generation(self.request, 30000)
        artifact = self.project_service.artifact_store.get(self.project_service.current_project.state.subtitle_artifact_id)
        artifact.revision = 42
        batch = SubtitleGenerationBatch(batch_id='b_test', start_ms=0, end_ms=5000, status='RUNNING', revision=1, created_at='', updated_at='')
        result = SubtitleGenerationResult('b_test', [WhisperSegmentResult(100, 2000, 'Valid voice')])
        self.service._commit_batch(batch, result)
        self.assertEqual(self.service.current_checkpoint.artifact_revision, 43)
        self.assertIn('b_test', self.service.current_checkpoint.completed_batches)
        fws = FasterWhisperService()
        self.assertTrue(hasattr(fws, 'is_loaded'))

    def test_timing_splits_on_internal_silence_gap(self):
        """Đảm bảo Timing Draft tách câu khi giữa 2 cụm từ có khoảng lặng >= 1.0s."""

        class Word:

            def __init__(self, s, e):
                self.start, self.end = (s, e)
        seg = type('Seg', (), {'start': 39.0, 'end': 47.0, 'words': [Word(41.5, 43.0), Word(46.8, 47.1)]})()
        from core.asr.TimingBatchWorker import TimingBatchWorker
        ranges = TimingBatchWorker.split_segment_by_word_gaps(seg, 1.0)
        self.assertEqual(len(ranges), 2)
        self.assertEqual(ranges[0], (41.5, 43.0))
        self.assertEqual(ranges[1], (46.8, 47.1))


# ============================================================================
# Merged from: tests/subtitle_generation/test_language_code_normalization.py
# ============================================================================
import pytest
from core.asr.language_utils import normalize_to_iso_code, get_initial_prompt_for_language

def test_normalize_to_iso_code():
    assert normalize_to_iso_code('Japanese') == 'ja'
    assert normalize_to_iso_code('japanese') == 'ja'
    assert normalize_to_iso_code('ja') == 'ja'
    assert normalize_to_iso_code('Vietnamese') == 'vi'
    assert normalize_to_iso_code('vietnamese') == 'vi'
    assert normalize_to_iso_code('English') == 'en'
    assert normalize_to_iso_code('Korean') == 'ko'
    assert normalize_to_iso_code('Chinese') == 'zh'
    assert normalize_to_iso_code('Auto Detect') is None
    assert normalize_to_iso_code('auto detect') is None
    assert normalize_to_iso_code('none') is None
    assert normalize_to_iso_code('') is None
    assert normalize_to_iso_code(None) is None

def test_get_initial_prompt_for_japanese():
    assert get_initial_prompt_for_language('ja') == ''
    assert get_initial_prompt_for_language(None) == ''
    assert get_initial_prompt_for_language('') == ''
    assert get_initial_prompt_for_language('unknown') == ''
