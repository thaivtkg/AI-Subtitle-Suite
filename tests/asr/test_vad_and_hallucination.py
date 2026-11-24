# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_faster_whisper_hallucination_filter.py
# ============================================================================
from unittest.mock import MagicMock, patch
import pytest
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch

def test_transcribe_batch_filters_hallucinations(tmp_path):
    dummy_video = tmp_path / 'video.mp4'
    dummy_video.write_bytes(b'dummy video')
    request = SubtitleGenerationRequest(request_id='req_001', project_id='proj_001', source_fingerprint='fingerprint_001', video_path=str(dummy_video), model_size='base', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
    batch = SubtitleGenerationBatch(batch_id='batch_001', start_ms=0, end_ms=10000, status='PENDING', revision=1, created_at='2026-11-03T00:00:00', updated_at='2026-11-03T00:00:00')
    seg1 = MagicMock(start=0.0, end=2.0, text='こんにちは', words=[])
    seg2 = MagicMock(start=2.5, end=4.0, text='Diyorlar.', words=[])
    seg3 = MagicMock(start=5.0, end=7.0, text='ご視聴ありがとうございました', words=[])
    mock_model = MagicMock()
    mock_model.transcribe.return_value = ([seg1, seg2, seg3], None)
    service = FasterWhisperService()
    service.model = mock_model
    service.current_model_size = 'base'
    service.current_compute_type = 'int8'
    with patch.object(service, '_extract_batch_audio', return_value=(str(dummy_video), None)):
        result = service.transcribe_batch(request, batch, is_cancelled=lambda: False)
    assert len(result.segments) == 1
    assert result.segments[0].text == 'こんにちは'
    texts = [s.text for s in result.segments]
    assert 'Diyorlar.' not in texts
    assert 'ご視聴ありがとうございました' not in texts


# ============================================================================
# Merged from: tests/core/test_phase2_vad_and_hallucination.py
# ============================================================================
import types
from unittest.mock import MagicMock, patch
import pytest
from core.asr.generation_validator import SubtitleGenerationValidator
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.timing_run_request import TimingRunRequest
from core.asr.TimingBatchWorker import TimingBatchWorker

class TestValidatorHallucinationEnhancements:

    def test_music_symbols_detected_as_hallucinations(self):
        assert SubtitleGenerationValidator.is_hallucination('♪')
        assert SubtitleGenerationValidator.is_hallucination('♫')
        assert SubtitleGenerationValidator.is_hallucination('🎵')
        assert SubtitleGenerationValidator.is_hallucination('♩')
        assert SubtitleGenerationValidator.is_hallucination('♬')
        assert SubtitleGenerationValidator.is_hallucination('♪ ♫ 🎵 ♩ ♬')
        assert SubtitleGenerationValidator.is_hallucination('   ♪   ')

    def test_sound_tags_detected_as_hallucinations(self):
        assert SubtitleGenerationValidator.is_hallucination('[music]')
        assert SubtitleGenerationValidator.is_hallucination('(music)')
        assert SubtitleGenerationValidator.is_hallucination('[applause]')
        assert SubtitleGenerationValidator.is_hallucination('(applause)')
        assert SubtitleGenerationValidator.is_hallucination('[laughter]')
        assert SubtitleGenerationValidator.is_hallucination('(laughter)')
        assert SubtitleGenerationValidator.is_hallucination('[cheering]')
        assert SubtitleGenerationValidator.is_hallucination('(cheering)')
        assert SubtitleGenerationValidator.is_hallucination('[sound]')
        assert SubtitleGenerationValidator.is_hallucination('[MUSIC]')
        assert SubtitleGenerationValidator.is_hallucination('(Applause)')

    def test_pure_punctuation_detected_as_hallucinations(self):
        assert SubtitleGenerationValidator.is_hallucination('...')
        assert SubtitleGenerationValidator.is_hallucination('.')
        assert SubtitleGenerationValidator.is_hallucination('—')
        assert SubtitleGenerationValidator.is_hallucination('!??')
        assert SubtitleGenerationValidator.is_hallucination('   ...   ')
        assert SubtitleGenerationValidator.is_hallucination('')
        assert SubtitleGenerationValidator.is_hallucination('   ')

    def test_known_phrases_detected_as_hallucinations(self):
        assert SubtitleGenerationValidator.is_hallucination('Thank you for watching!')
        assert SubtitleGenerationValidator.is_hallucination('ご視聴ありがとうございました')
        assert SubtitleGenerationValidator.is_hallucination('Diyorlar.')
        assert SubtitleGenerationValidator.is_hallucination('đăng ký kênh')

    def test_valid_speech_not_hallucinations(self):
        assert not SubtitleGenerationValidator.is_hallucination('Xin chào các bạn')
        assert not SubtitleGenerationValidator.is_hallucination('This is a valid sentence.')
        assert not SubtitleGenerationValidator.is_hallucination('こんにちは、元気ですか？')

class TestTimingBatchWorkerVADLogic:

    def test_preset_threshold_runs_once_without_retry(self):
        """TC-VAD-FILTER-02: Preset thresholds run exactly once and never drop to 0.25."""

        class MockTranscribeModel:

            def __init__(self):
                self.calls = []

            def transcribe(self, _path, **kwargs):
                self.calls.append(kwargs)
                info = types.SimpleNamespace(duration=60.0, duration_after_vad=0.0, language='en', language_probability=0.9)
                return ([], info)
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=0, target_segment_count=5, vad_preset='cfg9', vad_threshold=0.35)
        worker = TimingBatchWorker(req)
        model = MockTranscribeModel()
        segments, _info = worker._transcribe_with_vad_retry(model, 'dummy.wav')
        assert len(model.calls) == 1
        assert model.calls[0]['vad_parameters']['threshold'] == 0.35
        assert segments == []

    def test_standard_threshold_caps_retry_at_035_and_removes_025(self):
        """Standard mode retries with 0.35 max; 0.25 fallback is completely removed."""

        class MockTranscribeModel:

            def __init__(self):
                self.thresholds = []

            def transcribe(self, _path, **kwargs):
                self.thresholds.append(kwargs['vad_parameters']['threshold'])
                info = types.SimpleNamespace(duration=60.0, duration_after_vad=30.0, language='en', language_probability=0.95)
                if len(self.thresholds) == 1:
                    return ([], info)
                return ([types.SimpleNamespace(start=1.0, end=2.0, text='valid speech', words=None)], info)
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=0, target_segment_count=5, vad_preset='standard', vad_threshold=0.5)
        worker = TimingBatchWorker(req)
        model = MockTranscribeModel()
        segments, _info = worker._transcribe_with_vad_retry(model, 'dummy.wav')
        assert model.thresholds == [0.5, 0.35]
        assert 0.25 not in model.thresholds
        assert len(segments) == 1

    def test_vad_parameters_and_suppression_flags_injected(self):
        """Verify min_speech_duration_ms=500, speech_pad_ms, max_speech_duration_s, and suppression flags."""

        class MockTranscribeModel:

            def __init__(self):
                self.last_kwargs = None

            def transcribe(self, _path, **kwargs):
                self.last_kwargs = kwargs
                info = types.SimpleNamespace(duration=60.0, duration_after_vad=30.0, language='en', language_probability=0.9)
                return ([types.SimpleNamespace(start=1.0, end=2.0, text='hello', words=None)], info)
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=0, target_segment_count=5, vad_preset='custom', vad_threshold=0.4, min_speech_duration_ms=600, vad_speech_pad_ms=300, vad_max_speech_duration_s=15.0)
        worker = TimingBatchWorker(req)
        model = MockTranscribeModel()
        worker._transcribe_with_vad_retry(model, 'dummy.wav')
        opts = model.last_kwargs
        vad_params = opts['vad_parameters']
        assert vad_params['threshold'] == 0.4
        assert vad_params['min_speech_duration_ms'] == 600
        assert vad_params['speech_pad_ms'] == 300
        assert vad_params['max_speech_duration_s'] == 15.0
        assert opts['no_speech_threshold'] == 0.6
        assert opts['log_prob_threshold'] == -1.0
        assert opts['compression_ratio_threshold'] == 2.4
        assert opts['hallucination_silence_threshold'] == 1.0

class TestTimingBatchWorkerResultFiltering:

    def test_filtering_drops_high_no_speech_and_hallucinations(self):
        """TC-VAD-FILTER-03: Segments with no_speech_prob >= 0.75, avg_logprob <= -1.2 & no_speech_prob >= 0.5,
        music notes, sound tags, or inconsistent language are dropped."""
        seg_normal = types.SimpleNamespace(start=0.0, end=2.0, text='Xin chào', no_speech_prob=0.1, avg_logprob=-0.3, words=None)
        seg_high_no_speech = types.SimpleNamespace(start=2.5, end=4.0, text='Drum beat', no_speech_prob=0.85, avg_logprob=-0.5, words=None)
        seg_low_logprob = types.SimpleNamespace(start=4.5, end=6.0, text='Mumble', no_speech_prob=0.55, avg_logprob=-1.3, words=None)
        seg_music_note = types.SimpleNamespace(start=6.5, end=8.0, text='♪', no_speech_prob=0.2, avg_logprob=-0.4, words=None)
        seg_sound_tag = types.SimpleNamespace(start=8.5, end=10.0, text='[music]', no_speech_prob=0.1, avg_logprob=-0.3, words=None)
        seg_hallucination = types.SimpleNamespace(start=10.5, end=12.0, text='Thank you for watching', no_speech_prob=0.1, avg_logprob=-0.3, words=None)
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=0, target_segment_count=10, music_mode=True)
        worker = TimingBatchWorker(req)
        with patch('faster_whisper.WhisperModel') as MockWhisperModel, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=100000), patch('wave.open') as mock_wave_open:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave_open.return_value.__enter__.return_value = mock_wav
            mock_instance = MagicMock()
            MockWhisperModel.return_value = mock_instance
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='vi', language_probability=0.99)
            raw_segs = [seg_normal, seg_high_no_speech, seg_low_logprob, seg_music_note, seg_sound_tag, seg_hallucination]
            mock_instance.transcribe.return_value = (raw_segs, info)
            finished_segments = []
            worker.finished_signal.connect(lambda segs, is_end: finished_segments.extend(segs))
            worker.run()
            assert len(finished_segments) == 1
            assert finished_segments[0]['start_ms'] == 0
            assert finished_segments[0]['end_ms'] == 2000

    def test_inconsistent_language_dropped(self):
        """When language='ja', Latin-only segment without Japanese characters is dropped."""
        seg_japanese = types.SimpleNamespace(start=0.0, end=2.0, text='はい、わかりました', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
        seg_latin_hallucination = types.SimpleNamespace(start=2.5, end=4.0, text='Foreign hallucination', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
        req = TimingRunRequest(video_path='dummy.mp4', start_ms=0, target_segment_count=5, language='ja')
        worker = TimingBatchWorker(req)
        with patch('faster_whisper.WhisperModel') as MockWhisperModel, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=100000), patch('wave.open') as mock_wave_open:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave_open.return_value.__enter__.return_value = mock_wav
            mock_instance = MagicMock()
            MockWhisperModel.return_value = mock_instance
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='ja', language_probability=0.99)
            mock_instance.transcribe.return_value = ([seg_japanese, seg_latin_hallucination], info)
            finished_segments = []
            worker.finished_signal.connect(lambda segs, is_end: finished_segments.extend(segs))
            worker.run()
            assert len(finished_segments) == 1
            assert finished_segments[0]['start_ms'] == 0
            assert finished_segments[0]['end_ms'] == 2000

class TestFasterWhisperServiceVADSettings:

    def test_transcribe_batch_vad_defaults_and_language_filter(self, tmp_path):
        dummy_video = tmp_path / 'dummy.mp4'
        dummy_video.write_bytes(b'dummy')
        req = SubtitleGenerationRequest(request_id='req_001', project_id='proj_001', source_fingerprint='fp_001', video_path=str(dummy_video), model_size='base', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
        batch = SubtitleGenerationBatch(batch_id='batch_001', start_ms=0, end_ms=10000, status='PENDING', revision=1, created_at='2026-11-14T00:00:00', updated_at='2026-11-14T00:00:00')
        mock_model = MagicMock()
        captured_options = {}

        def mock_transcribe(_path, **options):
            captured_options.update(options)
            seg1 = MagicMock(start=0.0, end=2.0, text='こんにちは', words=[])
            seg2 = MagicMock(start=2.5, end=4.0, text='Foreign hallu', words=[])
            return ([seg1, seg2], None)
        mock_model.transcribe.side_effect = mock_transcribe
        service = FasterWhisperService()
        service.model = mock_model
        service.current_model_size = 'base'
        service.current_compute_type = 'int8'
        with patch.object(service, '_extract_batch_audio', return_value=(str(dummy_video), None)):
            result = service.transcribe_batch(req, batch, is_cancelled=lambda: False)
        assert captured_options['vad_filter'] is True
        assert captured_options['hallucination_silence_threshold'] == 1.0
        assert captured_options['vad_parameters']['min_speech_duration_ms'] == 500
        assert len(result.segments) == 1
        assert result.segments[0].text == 'こんにちは'

    def test_run_defaults_to_vad_filter_true(self, tmp_path):
        dummy_video = tmp_path / 'test_run.mp4'
        dummy_video.write_bytes(b'content')
        mock_model = MagicMock()
        captured_kwargs = {}

        def mock_transcribe(_path, **kwargs):
            captured_kwargs.update(kwargs)
            seg = MagicMock(start=0.0, end=1.0, text='test')
            return ([seg], None)
        mock_model.transcribe.side_effect = mock_transcribe
        service = FasterWhisperService()
        service.model = mock_model
        service.current_model_size = 'tiny'
        service.current_compute_type = 'int8'
        with patch.object(service, 'is_loaded', return_value=True), patch('core.runtime.file_utils.atomic_save_text'):
            service.run(str(dummy_video), model_size='tiny', language='en')
        assert captured_kwargs.get('vad_filter') is True


# ============================================================================
# Merged from: tests/core/test_vad_filter_pipeline.py
# ============================================================================
import types
from unittest.mock import MagicMock, patch
import pytest
from core.asr.timing_run_request import TimingRunRequest
from core.asr.timing_checkpoint import TimingCheckpoint
from core.asr.timing_batch_service import TimingBatchService
from core.project.project_state import TimingState
from core.asr.generation_validator import SubtitleGenerationValidator
from core.asr.TimingBatchWorker import TimingBatchWorker

class TestTCVadFilter01DataContractsAndPipeline:
    """Verifies that all 5 VAD parameters travel intact through data contracts and service pipeline."""

    def test_timing_run_request_default_values(self):
        """Default values of the 5 VAD parameters on TimingRunRequest must be None."""
        request = TimingRunRequest(video_path='sample.mp4', start_ms=0, target_segment_count=10)
        assert request.vad_preset is None
        assert request.vad_threshold is None
        assert request.vad_speech_pad_ms is None
        assert request.vad_max_speech_duration_s is None
        assert request.min_speech_duration_ms is None

    def test_timing_run_request_and_checkpoint_custom_values(self):
        """Custom values are stored and accessible on TimingRunRequest and TimingCheckpoint."""
        request = TimingRunRequest(video_path='sample.mp4', start_ms=1000, target_segment_count=15, vad_preset='speech_heavy', vad_threshold=0.45, vad_speech_pad_ms=300, vad_max_speech_duration_s=25.0, min_speech_duration_ms=600)
        assert request.vad_preset == 'speech_heavy'
        assert request.vad_threshold == 0.45
        assert request.vad_speech_pad_ms == 300
        assert request.vad_max_speech_duration_s == 25.0
        assert request.min_speech_duration_ms == 600
        checkpoint = TimingCheckpoint(project_id='proj_101', source_fingerprint='fp_101', timing_artifact_id='art_101', timing_revision=2, batch_size=10, vad_preset='speech_heavy', vad_threshold=0.45, vad_speech_pad_ms=300, vad_max_speech_duration_s=25.0, min_speech_duration_ms=600)
        assert checkpoint.vad_preset == 'speech_heavy'
        assert checkpoint.vad_threshold == 0.45
        assert checkpoint.vad_speech_pad_ms == 300
        assert checkpoint.vad_max_speech_duration_s == 25.0
        assert checkpoint.min_speech_duration_ms == 600

    def test_validate_settings_retains_all_5_vad_parameters(self):
        """TimingBatchService._validate_settings(settings) retains all 5 VAD parameters without dropping."""
        raw_settings = {'model_size': 'base', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 500, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'podcast', 'vad_threshold': 0.42, 'vad_speech_pad_ms': 350, 'vad_max_speech_duration_s': 20.0, 'min_speech_duration_ms': 550}
        validated = TimingBatchService._validate_settings(raw_settings)
        assert validated['vad_preset'] == 'podcast'
        assert validated['vad_threshold'] == 0.42
        assert validated['vad_speech_pad_ms'] == 350
        assert validated['vad_max_speech_duration_s'] == 20.0
        assert validated['min_speech_duration_ms'] == 550

    def test_validate_settings_type_casting(self):
        """TimingBatchService._validate_settings casts numeric string inputs appropriately."""
        raw_settings = {'model_size': 'base', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': '500', 'fix_overlap': True, 'overlap_gap_ms': '50', 'overlap_ms': '800', 'max_window_ms': '120000', 'vad_preset': 'custom', 'vad_threshold': '0.38', 'vad_speech_pad_ms': '400', 'vad_max_speech_duration_s': '30.0', 'min_speech_duration_ms': '500'}
        validated = TimingBatchService._validate_settings(raw_settings)
        assert isinstance(validated['vad_preset'], str)
        assert isinstance(validated['vad_threshold'], float)
        assert isinstance(validated['vad_speech_pad_ms'], int)
        assert isinstance(validated['vad_max_speech_duration_s'], float)
        assert isinstance(validated['min_speech_duration_ms'], int)
        assert validated['vad_threshold'] == 0.38
        assert validated['vad_speech_pad_ms'] == 400
        assert validated['vad_max_speech_duration_s'] == 30.0
        assert validated['min_speech_duration_ms'] == 500

    def test_settings_from_checkpoint_injects_all_5_vad_parameters(self):
        """TimingBatchService._settings_from_checkpoint extracts and retains all 5 VAD parameters."""
        checkpoint = TimingCheckpoint(project_id='proj_102', source_fingerprint='fp_102', timing_artifact_id='art_102', timing_revision=1, batch_size=10, model_size='small', compute_type='int8', use_vad=True, min_silence_ms=500, fix_overlap=True, overlap_gap_ms=50, overlap_ms=800, max_window_ms=120000, vad_preset='cfg9', vad_threshold=0.35, vad_speech_pad_ms=250, vad_max_speech_duration_s=15.0, min_speech_duration_ms=500)
        settings = TimingBatchService._settings_from_checkpoint(checkpoint)
        assert settings['vad_preset'] == 'cfg9'
        assert settings['vad_threshold'] == 0.35
        assert settings['vad_speech_pad_ms'] == 250
        assert settings['vad_max_speech_duration_s'] == 15.0
        assert settings['min_speech_duration_ms'] == 500

    def test_execute_run_injects_all_5_vad_parameters_into_timing_run_request(self):
        """TimingBatchService._execute_run constructs TimingRunRequest with all 5 VAD parameters."""
        mock_project_service = MagicMock()
        mock_project = MagicMock()
        mock_project.source.path = 'video_source.mp4'
        mock_project.state.timing = TimingState()
        mock_project_service.current_project = mock_project
        service = TimingBatchService(mock_project_service)
        settings = {'model_size': 'base', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 500, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'vad_preset': 'podcast', 'vad_threshold': 0.42, 'vad_speech_pad_ms': 320, 'vad_max_speech_duration_s': 22.5, 'min_speech_duration_ms': 550}
        with patch('core.asr.timing_batch_service.TimingBatchWorker') as MockWorkerClass:
            mock_worker_instance = MagicMock()
            MockWorkerClass.return_value = mock_worker_instance
            service._execute_run(start_ms=0, target_count=5, settings=settings)
            assert MockWorkerClass.call_count == 1
            constructed_request: TimingRunRequest = MockWorkerClass.call_args[0][0]
            assert isinstance(constructed_request, TimingRunRequest)
            assert constructed_request.vad_preset == 'podcast'
            assert constructed_request.vad_threshold == 0.42
            assert constructed_request.vad_speech_pad_ms == 320
            assert constructed_request.vad_max_speech_duration_s == 22.5
            assert constructed_request.min_speech_duration_ms == 550
            assert mock_worker_instance.start.call_count == 1

class TestTCVadFilter02VADThresholdsAndRetryCapping:
    """Verifies that VAD thresholds do not drop to 0.25 and preset configs execute once."""

    def test_preset_threshold_runs_once_without_retry(self):
        """When request.vad_threshold is explicitly set, transcription runs exactly once (call_count == 1)."""
        call_records = []

        class MockModel:

            def transcribe(self, _path, **kwargs):
                call_records.append(kwargs)
                info = types.SimpleNamespace(duration=30.0, duration_after_vad=0.0, language='en', language_probability=0.9)
                return ([], info)
        request = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, vad_preset='cfg9', vad_threshold=0.35)
        worker = TimingBatchWorker(request)
        model = MockModel()
        segments, info = worker._transcribe_with_vad_retry(model, 'chunk.wav')
        assert len(call_records) == 1
        assert call_records[0]['vad_parameters']['threshold'] == 0.35
        assert segments == []

    def test_custom_preset_runs_once_even_with_empty_result(self):
        """Custom preset threshold (e.g. 0.40) must run only 1 attempt and never fall back to lower threshold."""
        call_records = []

        class MockModel:

            def transcribe(self, _path, **kwargs):
                call_records.append(kwargs)
                info = types.SimpleNamespace(duration=30.0, duration_after_vad=0.0, language='vi', language_probability=0.95)
                return ([], info)
        request = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, vad_preset='custom', vad_threshold=0.4)
        worker = TimingBatchWorker(request)
        model = MockModel()
        segments, _ = worker._transcribe_with_vad_retry(model, 'chunk.wav')
        assert len(call_records) == 1
        assert call_records[0]['vad_parameters']['threshold'] == 0.4
        assert 0.25 not in [c['vad_parameters']['threshold'] for c in call_records]
        assert segments == []

    def test_standard_threshold_caps_retry_at_035_and_removes_025(self):
        """Standard mode (0.50): attempt 1 uses 0.50, attempt 2 is capped at 0.35, and 0.25 is completely removed."""
        attempt_thresholds = []

        class MockModel:

            def transcribe(self, _path, **kwargs):
                thresh = kwargs['vad_parameters']['threshold']
                attempt_thresholds.append(thresh)
                info = types.SimpleNamespace(duration=60.0, duration_after_vad=20.0, language='en', language_probability=0.98)
                if len(attempt_thresholds) == 1:
                    return ([], info)
                return ([types.SimpleNamespace(start=0.5, end=2.0, text='valid speech', words=None)], info)
        request = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, vad_preset='standard', vad_threshold=0.5)
        worker = TimingBatchWorker(request)
        model = MockModel()
        segments, info = worker._transcribe_with_vad_retry(model, 'chunk.wav')
        assert attempt_thresholds == [0.5, 0.35]
        assert 0.25 not in attempt_thresholds
        assert len(segments) == 1
        assert segments[0].text == 'valid speech'

    def test_standard_threshold_max_two_attempts_no_025_when_empty(self):
        """Standard mode stops after attempt 2 (threshold 0.35) even if both attempts return 0 segments."""
        attempt_thresholds = []

        class MockModel:

            def transcribe(self, _path, **kwargs):
                thresh = kwargs['vad_parameters']['threshold']
                attempt_thresholds.append(thresh)
                info = types.SimpleNamespace(duration=60.0, duration_after_vad=0.0, language='en', language_probability=0.9)
                return ([], info)
        request = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, vad_preset=None, vad_threshold=None)
        worker = TimingBatchWorker(request)
        model = MockModel()
        segments, info = worker._transcribe_with_vad_retry(model, 'chunk.wav')
        assert attempt_thresholds == [0.5, 0.35]
        assert 0.25 not in attempt_thresholds
        assert segments == []

    def test_vad_parameters_receive_min_speech_duration_ms(self):
        """vad_parameters receives min_speech_duration_ms=500 by default and custom value when specified."""
        captured_kwargs = []

        class MockModel:

            def transcribe(self, _path, **kwargs):
                captured_kwargs.append(kwargs)
                info = types.SimpleNamespace(duration=20.0, duration_after_vad=10.0, language='en', language_probability=0.95)
                return ([types.SimpleNamespace(start=0.0, end=1.5, text='ok', words=None)], info)
        req_default = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5)
        worker_default = TimingBatchWorker(req_default)
        worker_default._transcribe_with_vad_retry(MockModel(), 'chunk.wav')
        assert captured_kwargs[-1]['vad_parameters']['min_speech_duration_ms'] == 500
        req_custom = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, min_speech_duration_ms=650, vad_speech_pad_ms=300, vad_max_speech_duration_s=18.0)
        worker_custom = TimingBatchWorker(req_custom)
        worker_custom._transcribe_with_vad_retry(MockModel(), 'chunk.wav')
        params = captured_kwargs[-1]['vad_parameters']
        assert params['min_speech_duration_ms'] == 650
        assert params['speech_pad_ms'] == 300
        assert params['max_speech_duration_s'] == 18.0

    def test_model_transcribe_receives_hallucination_suppression_flags(self):
        """model.transcribe receives all 4 hallucination suppression flags and VAD settings."""
        captured_kwargs = {}

        class MockModel:

            def transcribe(self, _path, **kwargs):
                captured_kwargs.update(kwargs)
                info = types.SimpleNamespace(duration=15.0, duration_after_vad=5.0, language='vi', language_probability=0.99)
                return ([types.SimpleNamespace(start=0.0, end=1.0, text='alo', words=None)], info)
        request = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5)
        worker = TimingBatchWorker(request)
        worker._transcribe_with_vad_retry(MockModel(), 'chunk.wav')
        assert captured_kwargs['vad_filter'] is True
        assert captured_kwargs['word_timestamps'] is True
        assert captured_kwargs['no_speech_threshold'] == 0.6
        assert captured_kwargs['log_prob_threshold'] == -1.0
        assert captured_kwargs['compression_ratio_threshold'] == 2.4
        assert captured_kwargs['hallucination_silence_threshold'] == 1.0

class TestTCVadFilter03SegmentFilteringAndHallucinations:
    """Verifies that non-speech, music notes, sound tags, and foreign hallucinations are dropped."""

    def test_segments_with_high_no_speech_prob_dropped_including_music_mode(self):
        """Segments with no_speech_prob >= 0.75 are dropped even when music_mode=True."""
        seg_high_1 = types.SimpleNamespace(start=0.0, end=2.0, text='Drum thump', no_speech_prob=0.75, avg_logprob=-0.4, words=None)
        seg_high_2 = types.SimpleNamespace(start=2.5, end=4.0, text='Bass beat', no_speech_prob=0.88, avg_logprob=-0.3, words=None)
        seg_valid = types.SimpleNamespace(start=4.5, end=6.5, text='Lời bài hát rõ ràng', no_speech_prob=0.2, avg_logprob=-0.2, words=None)
        request = TimingRunRequest(video_path='song.mp4', start_ms=0, target_segment_count=5, music_mode=True)
        worker = TimingBatchWorker(request)
        with patch('faster_whisper.WhisperModel') as MockWhisper, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=50000), patch('wave.open') as mock_wave:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave.return_value.__enter__.return_value = mock_wav
            model_mock = MagicMock()
            MockWhisper.return_value = model_mock
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='vi', language_probability=0.99)
            model_mock.transcribe.return_value = ([seg_high_1, seg_high_2, seg_valid], info)
            emitted = []
            worker.finished_signal.connect(lambda segs, is_end: emitted.extend(segs))
            worker.run()
            assert len(emitted) == 1
            assert emitted[0]['start_ms'] == 4500
            assert emitted[0]['end_ms'] == 6500

    def test_segments_with_low_logprob_and_moderate_no_speech_dropped(self):
        """Segments with avg_logprob <= -1.2 and no_speech_prob >= 0.5 are dropped."""
        seg_low_dual = types.SimpleNamespace(start=0.0, end=2.0, text='Inaudible mumbling', no_speech_prob=0.55, avg_logprob=-1.35, words=None)
        seg_boundary_dual = types.SimpleNamespace(start=2.5, end=4.0, text='Exact boundary condition', no_speech_prob=0.5, avg_logprob=-1.2, words=None)
        seg_low_logprob_only = types.SimpleNamespace(start=4.5, end=6.0, text='Low logprob but speech clear', no_speech_prob=0.3, avg_logprob=-1.4, words=None)
        seg_mod_no_speech_only = types.SimpleNamespace(start=6.5, end=8.0, text='Moderate no speech but high confidence', no_speech_prob=0.6, avg_logprob=-0.5, words=None)
        request = TimingRunRequest(video_path='video.mp4', start_ms=0, target_segment_count=5)
        worker = TimingBatchWorker(request)
        with patch('faster_whisper.WhisperModel') as MockWhisper, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=50000), patch('wave.open') as mock_wave:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave.return_value.__enter__.return_value = mock_wav
            model_mock = MagicMock()
            MockWhisper.return_value = model_mock
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='en', language_probability=0.99)
            raw = [seg_low_dual, seg_boundary_dual, seg_low_logprob_only, seg_mod_no_speech_only]
            model_mock.transcribe.return_value = (raw, info)
            emitted = []
            worker.finished_signal.connect(lambda segs, is_end: emitted.extend(segs))
            worker.run()
            assert len(emitted) == 2
            assert emitted[0]['start_ms'] == 4500
            assert emitted[1]['start_ms'] == 6500

    def test_segments_with_music_notes_and_sound_tags_dropped(self):
        """Segments containing only music notes, sound tags, pure punctuation, or known hallucinations are dropped."""
        notes = ['♪', '♫', '🎵', '♩', '♬', '♪ ♫ 🎵', '  ♪  ']
        sound_tags = ['[music]', '(music)', '[applause]', '(applause)', '[laughter]', '(laughter)', '[cheering]', '(cheering)', '[sound]']
        punctuations = ['...', '---', '!?', '.', '   ...   ', '']
        hallucinations = ['Thank you for watching!', 'ご視聴ありがとうございました', 'Diyorlar.', 'đăng ký kênh', 'amara.org', 'subtitles by']
        for text in notes + sound_tags + punctuations + hallucinations:
            assert SubtitleGenerationValidator.is_hallucination(text) is True, f"Failed for text: '{text}'"
        legit = ['Xin chào mọi người', 'Good morning Vietnam', 'こんにちは世界', 'Today we discuss technology']
        for text in legit:
            assert SubtitleGenerationValidator.is_hallucination(text) is False, f"False positive for: '{text}'"

    def test_filter_inconsistent_language_called_when_language_set(self):
        """When language is set (e.g. 'ja'), Latin-only segments without Japanese characters are dropped."""
        seg_japanese = types.SimpleNamespace(start=0.0, end=2.0, text='ありがとうございます', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
        seg_latin_hallu = types.SimpleNamespace(start=2.5, end=4.5, text='Subtitles by someone else and foreign speech', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
        request = TimingRunRequest(video_path='anime.mp4', start_ms=0, target_segment_count=5, language='ja')
        worker = TimingBatchWorker(request)
        with patch('faster_whisper.WhisperModel') as MockWhisper, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=50000), patch('wave.open') as mock_wave:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave.return_value.__enter__.return_value = mock_wav
            model_mock = MagicMock()
            MockWhisper.return_value = model_mock
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='ja', language_probability=0.99)
            model_mock.transcribe.return_value = ([seg_japanese, seg_latin_hallu], info)
            emitted = []
            worker.finished_signal.connect(lambda segs, is_end: emitted.extend(segs))
            worker.run()
            assert len(emitted) == 1
            assert emitted[0]['start_ms'] == 0
            assert emitted[0]['end_ms'] == 2000

    def test_auto_detect_language_bypasses_language_filter(self):
        """When language is 'Auto Detect' or None, language consistency filter does not drop foreign segments."""
        seg_english = types.SimpleNamespace(start=0.0, end=2.0, text='Hello and welcome', no_speech_prob=0.1, avg_logprob=-0.2, words=None)
        request = TimingRunRequest(video_path='multilingual.mp4', start_ms=0, target_segment_count=5, language='Auto Detect')
        worker = TimingBatchWorker(request)
        with patch('faster_whisper.WhisperModel') as MockWhisper, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=50000), patch('wave.open') as mock_wave:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 10
            mock_wav.getframerate.return_value = 16000
            mock_wave.return_value.__enter__.return_value = mock_wav
            model_mock = MagicMock()
            MockWhisper.return_value = model_mock
            info = types.SimpleNamespace(duration=10.0, duration_after_vad=10.0, language='en', language_probability=0.99)
            model_mock.transcribe.return_value = ([seg_english], info)
            emitted = []
            worker.finished_signal.connect(lambda segs, is_end: emitted.extend(segs))
            worker.run()
            assert len(emitted) == 1
            assert emitted[0]['start_ms'] == 0
            assert emitted[0]['end_ms'] == 2000

    def test_comprehensive_result_mapping_drops_all_hallucination_types(self):
        """Comprehensive verification: mixes valid segments with high no_speech_prob, low logprob,
        notes, tags, hallucinations, and pure punctuation, ensuring ONLY valid segments survive."""
        raw_segs = [types.SimpleNamespace(start=0.0, end=2.0, text='Chào mừng đến với hội thảo', no_speech_prob=0.05, avg_logprob=-0.2, words=None), types.SimpleNamespace(start=2.5, end=4.0, text='Drum solo', no_speech_prob=0.82, avg_logprob=-0.3, words=None), types.SimpleNamespace(start=4.5, end=6.0, text='Muffled sound', no_speech_prob=0.52, avg_logprob=-1.25, words=None), types.SimpleNamespace(start=6.5, end=8.0, text='♪ ♫', no_speech_prob=0.1, avg_logprob=-0.3, words=None), types.SimpleNamespace(start=8.5, end=10.0, text='[applause]', no_speech_prob=0.1, avg_logprob=-0.3, words=None), types.SimpleNamespace(start=10.5, end=11.5, text='...', no_speech_prob=0.1, avg_logprob=-0.3, words=None), types.SimpleNamespace(start=12.0, end=14.0, text='ご視聴ありがとうございました', no_speech_prob=0.1, avg_logprob=-0.3, words=None), types.SimpleNamespace(start=14.5, end=17.0, text='Phần thuyết trình tiếp theo', no_speech_prob=0.1, avg_logprob=-0.25, words=None)]
        request = TimingRunRequest(video_path='lecture.mp4', start_ms=0, target_segment_count=5)
        worker = TimingBatchWorker(request)
        with patch('faster_whisper.WhisperModel') as MockWhisper, patch('subprocess.run') as mock_subproc, patch('os.path.exists', return_value=True), patch('os.path.getsize', return_value=100000), patch('wave.open') as mock_wave:
            mock_subproc.return_value = types.SimpleNamespace(returncode=0, stderr='')
            mock_wav = MagicMock()
            mock_wav.getnframes.return_value = 16000 * 20
            mock_wav.getframerate.return_value = 16000
            mock_wave.return_value.__enter__.return_value = mock_wav
            model_mock = MagicMock()
            MockWhisper.return_value = model_mock
            info = types.SimpleNamespace(duration=20.0, duration_after_vad=20.0, language='vi', language_probability=0.99)
            model_mock.transcribe.return_value = (raw_segs, info)
            emitted = []
            worker.finished_signal.connect(lambda segs, is_end: emitted.extend(segs))
            worker.run()
            assert len(emitted) == 2
            assert emitted[0]['start_ms'] == 0
            assert emitted[0]['end_ms'] == 2000
            assert emitted[1]['start_ms'] == 14500
            assert emitted[1]['end_ms'] == 17000

class TestSileroVadAntiSaturationAndResumeSync:
    """Regression coverage for Silero VAD LSTM saturation reset and continue_timing settings sync."""

    def test_silero_vad_anti_saturation_resets_state_on_bgm_and_preserves_on_speech(self):
        """Anti-saturation patch resets (h, c) after non-speech/saturated windows and preserves it across speech."""
        import numpy as np
        from faster_whisper.vad import SileroVADModel
        from core.asr.faster_whisper_service import ensure_silero_vad_anti_saturation_patch
        ensure_silero_vad_anti_saturation_patch()
        ensure_silero_vad_anti_saturation_patch()
        assert getattr(SileroVADModel, '_anti_saturation_patched', False) is True
        seen_states = []
        mock_session = MagicMock()

        def fake_run(_output_names, feeds):
            idx = len(seen_states)
            h_in = feeds['h'].copy()
            c_in = feeds['c'].copy()
            seen_states.append((h_in, c_in, feeds['input'].shape[0]))
            if idx == 0:
                out = np.full((feeds['input'].shape[0], 1), 0.1, dtype=np.float32)
                c_next = np.full((1, 1, 128), 6.0, dtype=np.float32)
            elif idx == 1:
                out = np.full((feeds['input'].shape[0], 1), 0.8, dtype=np.float32)
                c_next = np.full((1, 1, 128), 5.0, dtype=np.float32)
            elif idx == 2:
                out = np.full((feeds['input'].shape[0], 1), 0.7, dtype=np.float32)
                c_next = np.full((1, 1, 128), 25.0, dtype=np.float32)
            else:
                out = np.full((feeds['input'].shape[0], 1), 0.9, dtype=np.float32)
                c_next = np.full((1, 1, 128), 2.0, dtype=np.float32)
            h_next = np.full((1, 1, 128), float(idx + 1), dtype=np.float32)
            return (out, h_next, c_next)
        mock_session.run.side_effect = fake_run
        vad = SileroVADModel.__new__(SileroVADModel)
        vad.session = mock_session
        audio = np.ones(512 * 256, dtype=np.float32)
        audio_snapshot = audio.copy()
        probs = vad(audio)
        assert probs.shape == (256, 1)
        assert np.array_equal(audio, audio_snapshot)
        assert len(seen_states) == 4
        assert all((frame_count == 64 for _h, _c, frame_count in seen_states))
        assert np.all(seen_states[1][0] == 0.0) and np.all(seen_states[1][1] == 0.0)
        assert np.all(seen_states[2][0] == 2.0) and np.all(seen_states[2][1] == 5.0)
        assert np.all(seen_states[3][0] == 0.0) and np.all(seen_states[3][1] == 0.0)

    def test_continue_timing_applies_updated_language_and_vad_preset_from_ui(self, tmp_path):
        """continue_timing applies UI/project language and cfg9 VAD preset over stale checkpoint values."""
        from core.project.artifact import Artifact
        from core.project.artifact_store import ArtifactStore
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.project_service import ProjectService
        video_path = tmp_path / 'GIRO-11.mp4'
        video_path.write_bytes(b'video-data')
        project_dir = tmp_path / 'GIRO-11.ai-subtitle'
        project_service = ProjectService(ArtifactStore())
        project = project_service.create_project(str(project_dir), 'GIRO-11', str(video_path))
        srt_path = project_dir / 'artifacts' / 'timing' / 'GIRO_11_timing.srt'
        srt_path.parent.mkdir(parents=True, exist_ok=True)
        srt_path.write_text('1\n00:00:01,000 --> 00:00:02,000\nLine 1\n\n', encoding='utf-8')
        artifact = Artifact(artifact_id='art_timing_1', artifact_type=ArtifactType.TIMING, path=str(srt_path), created_at='2026-11-14T00:00:00', updated_at='2026-11-14T00:00:00', source_project_id=project.project_id, status=ArtifactStatus.READY, revision=1, metadata={})
        project_service.artifact_store.register(artifact)
        project.state.timing.timing_artifact_id = 'art_timing_1'
        stale_checkpoint = TimingCheckpoint(project_id=project.project_id, source_fingerprint=project.source.fingerprint, timing_artifact_id='art_timing_1', timing_revision=1, batch_size=5, model_size='large-v3', compute_type='float16', use_vad=True, min_silence_ms=500, fix_overlap=True, overlap_gap_ms=50, overlap_ms=800, max_window_ms=120000, language='zh', vad_preset=None, vad_threshold=None, vad_speech_pad_ms=None, vad_max_speech_duration_s=None, min_speech_duration_ms=None)
        project_service.save_timing_checkpoint(stale_checkpoint)
        timing_service = TimingBatchService(project_service)
        captured = []
        timing_service._execute_run = lambda **kwargs: captured.append(kwargs)
        ui_settings = {'model_size': 'large-v3', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 300, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'language': 'ja', 'vad_preset': 'cfg9', 'vad_threshold': 0.35, 'vad_speech_pad_ms': 300, 'vad_max_speech_duration_s': 6.0}
        timing_service.continue_timing(5, ui_settings)
        assert len(captured) == 1
        effective = captured[0]['settings']
        assert effective['language'] == 'ja'
        assert effective['vad_preset'] == 'cfg9'
        assert effective['vad_threshold'] == 0.35
        assert effective['vad_speech_pad_ms'] == 300
        assert effective['vad_max_speech_duration_s'] == 6.0
        assert effective['min_silence_ms'] == 300
        updated_cp = project_service.load_timing_checkpoint()
        assert updated_cp.language == 'ja'
        assert updated_cp.vad_preset == 'cfg9'
        assert updated_cp.vad_threshold == 0.35
        assert updated_cp.vad_speech_pad_ms == 300
        assert updated_cp.vad_max_speech_duration_s == 6.0
        assert updated_cp.min_silence_ms == 300
        project_service.save_timing_checkpoint(stale_checkpoint)
        project.state.timing.language = 'ja'
        project.state.timing.vad_preset = 'cfg9'
        project.state.timing.vad_threshold = 0.35
        project.state.timing.vad_speech_pad_ms = 300
        project.state.timing.vad_max_speech_duration_s = 6.0
        project.state.timing.min_silence_ms = 300
        captured.clear()
        timing_service.continue_timing(5, {})
        assert len(captured) == 1
        assert captured[0]['settings']['language'] == 'ja'
        assert captured[0]['settings']['vad_preset'] == 'cfg9'
        assert captured[0]['settings']['vad_threshold'] == 0.35
        assert captured[0]['settings']['min_silence_ms'] == 300


# ============================================================================
# Merged from: tests/subtitle_generation/test_segment_scan_hallucination_filter.py
# ============================================================================
from unittest.mock import MagicMock
import pytest
from PySide6.QtCore import QObject
from core.asr.generation_validator import SubtitleGenerationValidator
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
from core.asr.SegmentScanWorker import SegmentScanWorker

def test_filter_inconsistent_language():
    assert SubtitleGenerationValidator.filter_inconsistent_language('Diyorlar.', 'ja') == ''
    assert SubtitleGenerationValidator.filter_inconsistent_language('Thank you.', 'ja') == ''
    assert SubtitleGenerationValidator.filter_inconsistent_language('Watching', 'ja') == ''
    assert SubtitleGenerationValidator.filter_inconsistent_language('はい、そうです', 'ja') == 'はい、そうです'
    assert SubtitleGenerationValidator.filter_inconsistent_language('OKです', 'ja') == 'OKです'
    assert SubtitleGenerationValidator.filter_inconsistent_language('Thank you.', 'en') == 'Thank you.'

def test_segment_scan_worker_filters_hallucinations(qtbot):
    mock_service = MagicMock()
    mock_service.transcribe_batch.return_value = SubtitleGenerationResult(batch_id='scan_1', segments=[WhisperSegmentResult(1000, 2500, 'Diyorlar.')], error=None)
    req = SubtitleGenerationRequest(request_id='test_req', project_id='test_p', source_fingerprint='fp', video_path='v.mp4', model_size='tiny', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
    worker = SegmentScanWorker(segment_id='seg_1', start_ms=1000, end_ms=3000, request=req, whisper_service=mock_service, scan_mode='asr')
    completed_text = []
    errors = []
    worker.finished_signal.connect(lambda seg_id, text: completed_text.append(text))
    worker.error_signal.connect(lambda seg_id, error: errors.append((seg_id, error)))
    worker.run()
    assert completed_text == []
    assert len(errors) == 1
    assert errors[0][0] == 'seg_1'
    assert 'Không nhận diện' in errors[0][1]
    assert 'khác ngôn ngữ' in errors[0][1]

def test_segment_scan_worker_3tier_fallback_recovers_speech():
    mock_service = MagicMock()
    captured_requests = []

    def fake_transcribe(req, batch, is_cancelled):
        captured_requests.append((req.use_vad, req.audio_boost, req.vad_threshold, req.min_speech_duration_ms, req.no_speech_threshold, req.log_prob_threshold, batch.start_ms, batch.end_ms))
        if len(captured_requests) < 3:
            return SubtitleGenerationResult(batch_id=batch.batch_id, segments=[], error=None)
        return SubtitleGenerationResult(batch_id=batch.batch_id, segments=[WhisperSegmentResult(1000, 2000, 'うん')], error=None)
    mock_service.transcribe_batch.side_effect = fake_transcribe
    req = SubtitleGenerationRequest(request_id='test_fallback', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='tiny', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False, min_speech_duration_ms=150)
    worker = SegmentScanWorker(segment_id='seg_fb', start_ms=1000, end_ms=2000, request=req, whisper_service=mock_service, scan_mode='asr')
    completed = []
    errors = []
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
    worker.run()
    assert errors == []
    assert completed == [('seg_fb', 'うん')]
    assert len(captured_requests) == 3
    assert captured_requests[0][0] is True
    assert captured_requests[0][3] == 150
    assert (captured_requests[0][6], captured_requests[0][7]) == (1000, 2000)
    assert captured_requests[1][0] is True
    assert captured_requests[1][1] is True
    assert captured_requests[1][2] == 0.2
    assert captured_requests[1][3] == 100
    assert (captured_requests[1][6], captured_requests[1][7]) == (940, 2150)
    assert captured_requests[2][0] is False
    assert captured_requests[2][1] is True
    assert captured_requests[2][4] == 0.85
    assert captured_requests[2][5] == -1.5

def test_segment_scan_worker_hallucination_only_reports_clear_reason():
    mock_service = MagicMock()
    mock_service.transcribe_batch.return_value = SubtitleGenerationResult(batch_id='scan_h', segments=[WhisperSegmentResult(1000, 2000, '♪ ♪')], error=None)
    req = SubtitleGenerationRequest(request_id='req_h', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='tiny', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False)
    worker = SegmentScanWorker('seg_h', 1000, 2000, req, mock_service, scan_mode='asr')
    errors = []
    worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
    worker.run()
    assert len(errors) == 1
    assert 'Không nhận diện được giọng nói trong đoạn đã chọn' in errors[0][1]
    assert 'tạp âm/nhạc nền hoặc ảo giác' in errors[0][1]

def test_segment_scan_force_no_vad_runs_single_tier():
    mock_service = MagicMock()
    mock_service.transcribe_batch.return_value = SubtitleGenerationResult(batch_id='scan_f', segments=[WhisperSegmentResult(1000, 2200, 'Hello')], error=None)
    req = SubtitleGenerationRequest(request_id='req_f', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='tiny', compute_type='int8', language='en', use_vad=False, min_silence_ms=500, word_timestamps=False, audio_boost=True, no_speech_threshold=0.85, log_prob_threshold=-1.5)
    worker = SegmentScanWorker('seg_f', 1000, 2200, req, mock_service, scan_mode='asr', force_no_vad=True)
    completed = []
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.run()
    assert completed == [('seg_f', 'Hello')]
    assert mock_service.transcribe_batch.call_count == 1

def test_subeditor_scan_recovery_banner_quick_actions(qapp):
    from unittest.mock import patch
    from ui.SubEditor import SubtitleEditorWidget
    from ui.Gui import MainWindow
    from core.subtitle.global_undo_manager import GlobalUndoManager
    editor = SubtitleEditorWidget()
    editor.undo_manager = GlobalUndoManager()
    editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:02,500', 'start_ms': 1000, 'end_ms': 2500, 'text': '[ Chưa có nội dung ]'}, {'id': 's2', 'start': '00:00:03,000', 'end': '00:00:05,000', 'start_ms': 3000, 'end_ms': 5000, 'text': 'Existing text'}]
    editor.render_page()
    editor.select_segment(0)
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = editor
    win.append_log = MagicMock()
    win._is_any_ai_process_running = lambda: False
    with patch('ui.Gui.Toast.show_warning') as mock_warn:
        win._on_segment_scan_error('s1', 'Không nhận diện được giọng nói trong đoạn đã chọn — Tạp âm.')
        mock_warn.assert_called_once()
    assert not editor.scan_recovery_banner.isHidden()
    editor.select_segment(1)
    assert editor.scan_recovery_banner.isHidden()
    assert editor.all_segments[1]['text'] == 'Existing text'
    editor.select_segment(0)
    win._on_segment_scan_error('s1', 'NO_SPEECH_DETECTED')
    assert not editor.scan_recovery_banner.isHidden()
    forced = []
    editor.force_asr_scan_requested.connect(lambda sid, s, e: forced.append((sid, s, e)))
    editor.btn_force_asr_retry.click()
    assert forced == [('s1', 1000, 2500)]
    assert editor.current_editor.chk_boost_audio.isChecked() is True
    assert editor.scan_recovery_banner.isHidden()
    editor.show_scan_recovery_banner('s1', 'Thử lại')
    editor.btn_manual_type_sub.click()
    assert editor.current_editor.text_edit.toPlainText() == ''
    assert editor.scan_recovery_banner.isHidden()
    editor.show_scan_recovery_banner('s1', 'Đoạn trống')
    editor.btn_delete_empty_timing.click()
    assert len(editor.all_segments) == 1
    assert editor.all_segments[0]['id'] == 's2'

def test_faster_whisper_forwards_custom_thresholds(tmp_path):
    from unittest.mock import patch
    from core.asr.faster_whisper_service import FasterWhisperService
    from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
    svc = FasterWhisperService(device='cpu')
    svc.model = MagicMock()
    svc.model.transcribe.return_value = ([], MagicMock())
    req = SubtitleGenerationRequest(request_id='req_thr', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='tiny', compute_type='int8', language='ja', use_vad=True, min_silence_ms=300, word_timestamps=False, min_speech_duration_ms=150, no_speech_threshold=0.85, log_prob_threshold=-1.5)
    batch = SubtitleGenerationBatch('b1', 1000, 2500, 'RUNNING', 1, 'now', 'now')
    dummy_wav = tmp_path / 'audio.wav'
    dummy_wav.write_bytes(b'RIFF')
    with patch.object(FasterWhisperService, '_extract_batch_audio', return_value=(str(dummy_wav), None)):
        svc.transcribe_batch(req, batch, lambda: False)
    kwargs = svc.model.transcribe.call_args.kwargs
    assert kwargs['no_speech_threshold'] == 0.85
    assert kwargs['log_prob_threshold'] == -1.5
    assert kwargs['vad_parameters']['min_speech_duration_ms'] == 150

def test_resolve_tier3_context_combines_neighbors_and_skips_placeholders():
    from core.asr.SegmentScanWorker import resolve_tier3_context
    all_segments = [{'id': '1', 'start': 1000, 'end': 3000, 'text': 'さっきの話だけど'}, {'id': '2', 'start': 3200, 'end': 4200, 'text': '[ Chưa có nội dung ]'}, {'id': '3', 'start': 4500, 'end': 5300, 'text': ''}, {'id': '4', 'start': 5600, 'end': 7500, 'text': '本当に大丈夫？'}]
    ctx_window, ctx_prompt = resolve_tier3_context(all_segments, '3', 4500, 5300)
    assert ctx_window == (3050, 7650)
    assert 'さっきの話だけど' in ctx_prompt
    assert 'Chưa có nội dung' not in ctx_prompt

def test_segment_scan_short_clip_phantom_defers_to_tier3_combined_context():
    from core.asr.SegmentScanWorker import SegmentScanWorker
    captured_requests = []
    captured_batches = []
    completed = []
    errors = []

    class FakeService:

        def load_model(self, model_size, compute_type):
            pass

        def transcribe_batch(self, request, batch, check_cancel):
            captured_requests.append(request)
            captured_batches.append(batch)
            idx = len(captured_requests)
            if idx in (1, 2):
                segs = [WhisperSegmentResult(start_ms=batch.start_ms, end_ms=batch.end_ms, text='はい、ありがとうございます。')]
            else:
                segs = [WhisperSegmentResult(start_ms=1000, end_ms=7000, text='えっと待ってくれそうかな', words=[{'word': 'えっと', 'start_ms': 1200, 'end_ms': 2000}, {'word': '待って', 'start_ms': 4050, 'end_ms': 4450}, {'word': 'くれ', 'start_ms': 4460, 'end_ms': 4750}, {'word': 'そうかな', 'start_ms': 5800, 'end_ms': 6600}])]
            return SubtitleGenerationResult(batch_id=batch.batch_id, segments=segs, error=None)
    req = SubtitleGenerationRequest(request_id='test_tier3_ctx', project_id='p1', source_fingerprint='fp', video_path='dummy.mp4', model_size='large-v3', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False, min_speech_duration_ms=150)
    worker = SegmentScanWorker(segment_id='seg-3', start_ms=4000, end_ms=4800, request=req, whisper_service=FakeService(), context_window=(1000, 7000), context_prompt='さっきの話')
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
    worker.run()
    assert errors == []
    assert len(captured_requests) == 3
    tier3_req = captured_requests[2]
    tier3_batch = captured_batches[2]
    assert tier3_req.use_vad is False
    assert tier3_req.word_timestamps is True
    assert (tier3_req.prompt_context or '') == ''
    assert (tier3_req.hotwords or '') == ''
    assert tier3_batch.start_ms == 1000
    assert tier3_batch.end_ms == 7000
    assert completed == [('seg-3', '待ってくれ')]

def test_segment_scan_ungrounded_short_clip_phantom_reports_hallucination_filtered():
    from core.asr.SegmentScanWorker import SegmentScanWorker
    completed = []
    errors = []

    class FakeService:

        def load_model(self, model_size, compute_type):
            pass

        def transcribe_batch(self, request, batch, check_cancel):
            return SubtitleGenerationResult(batch_id=batch.batch_id, segments=[WhisperSegmentResult(start_ms=batch.start_ms, end_ms=batch.end_ms, text='はい、ありがとうございます。')], error=None)
    req = SubtitleGenerationRequest(request_id='test_phantom_filter', project_id='p1', source_fingerprint='fp', video_path='dummy.mp4', model_size='large-v3', compute_type='int8', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False, min_speech_duration_ms=150)
    worker = SegmentScanWorker(segment_id='seg-short', start_ms=4000, end_ms=4800, request=req, whisper_service=FakeService(), context_window=(2500, 6300), context_prompt='')
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
    worker.run()
    assert completed == []
    assert len(errors) == 1
    seg_id, msg = errors[0]
    assert seg_id == 'seg-short'
    assert 'ảo giác AI đã bị lọc' in msg

def test_extract_text_for_target_span_preserves_whole_japanese_words_and_excludes_next_word():
    """Regression for line #62 (GHKO63_01): never slice 'やめてー' + 'こっちも' into 'めてーこ'."""
    from core.asr.SegmentScanWorker import _extract_text_for_target_span
    segs_spaced = [WhisperSegmentResult(start_ms=749700, end_ms=751500, text='あー やめてー', words=[{'word': 'あー', 'start_ms': 749700, 'end_ms': 750340}, {'word': ' や', 'start_ms': 750340, 'end_ms': 750840}, {'word': 'め', 'start_ms': 750840, 'end_ms': 751160}, {'word': 'て', 'start_ms': 751160, 'end_ms': 751340}, {'word': 'ー', 'start_ms': 751340, 'end_ms': 751500}]), WhisperSegmentResult(start_ms=752060, end_ms=753100, text='こっちも', words=[{'word': 'こ', 'start_ms': 752060, 'end_ms': 752400}, {'word': 'っち', 'start_ms': 752400, 'end_ms': 752940}, {'word': 'も', 'start_ms': 752940, 'end_ms': 753100}])]
    extracted_a, has_outside_a = _extract_text_for_target_span(segs_spaced, 750750, 752430)
    assert extracted_a == 'やめてー'
    assert has_outside_a is True
    segs_unspaced = [WhisperSegmentResult(start_ms=748920, end_ms=751500, text='あーやめてー', words=[{'word': 'あー', 'start_ms': 748920, 'end_ms': 749640}, {'word': 'や', 'start_ms': 749640, 'end_ms': 750900}, {'word': 'め', 'start_ms': 750900, 'end_ms': 751180}, {'word': 'て', 'start_ms': 751180, 'end_ms': 751340}, {'word': 'ー', 'start_ms': 751340, 'end_ms': 751500}]), WhisperSegmentResult(start_ms=752060, end_ms=753080, text='こっちも', words=[{'word': 'こ', 'start_ms': 752060, 'end_ms': 752400}, {'word': 'っち', 'start_ms': 752400, 'end_ms': 752920}, {'word': 'も', 'start_ms': 752920, 'end_ms': 753080}])]
    extracted_b, has_outside_b = _extract_text_for_target_span(segs_unspaced, 750750, 752430)
    assert extracted_b == 'やめてー'
    assert has_outside_b is True

def test_extract_text_for_target_span_edge_punctuation_and_katakana_english_units():
    from core.asr.SegmentScanWorker import _extract_text_for_target_span
    segs_ja = [WhisperSegmentResult(start_ms=1000, end_ms=2600, text='、スーパー,', words=[{'word': '、', 'start_ms': 1205, 'end_ms': 1215}, {'word': 'スー', 'start_ms': 1030, 'end_ms': 1240}, {'word': 'パー', 'start_ms': 1240, 'end_ms': 1800}, {'word': ',', 'start_ms': 1800, 'end_ms': 1850}])]
    txt_ja, has_out_ja = _extract_text_for_target_span(segs_ja, 1200, 2000)
    assert txt_ja == 'スーパー'
    assert has_out_ja is False
    segs_en = [WhisperSegmentResult(start_ms=1000, end_ms=3000, text='Hello world next', words=[{'word': 'Hello', 'start_ms': 1000, 'end_ms': 1400}, {'word': ' world', 'start_ms': 1500, 'end_ms': 1950}, {'word': ' next', 'start_ms': 1980, 'end_ms': 2700}])]
    txt_en, has_out_en = _extract_text_for_target_span(segs_en, 1450, 2100)
    assert txt_en == 'world'
    assert has_out_en is True

def test_courtesy_hallucination_guard_hard_and_contextual_rules():
    from core.asr.generation_validator import SubtitleGenerationValidator
    from core.asr.SegmentScanWorker import _is_short_clip_suspect_hallucination
    for phrase in ('ご清聴ありがとうございました', 'ご清聴ありがとうございました。', '次の動画でお会いしましょう', '次の動画でお会いしましょう。'):
        for nsp in (0.01, 0.05, 0.53, 0.8):
            assert SubtitleGenerationValidator.is_low_cps_courtesy_hallucination(phrase, duration_s=1.5, no_speech_prob=nsp) is True
        assert SubtitleGenerationValidator.filter_hallucinated_segments([WhisperSegmentResult(start_ms=0, end_ms=1500, text=phrase)]) == []
        assert _is_short_clip_suspect_hallucination(phrase) is True
    for phrase in ('はい、ごちそうさまでした', 'ごちそうさまでした。', 'はい、どうもありがとうございました', 'どうもありがとうございました', 'はい、ありがとうございました'):
        assert SubtitleGenerationValidator.is_low_cps_courtesy_hallucination(phrase, duration_s=1.6, no_speech_prob=0.53) is True
    assert _is_short_clip_suspect_hallucination('はい、ごちそうさまでした') is True
    assert _is_short_clip_suspect_hallucination('ごちそうさまでした') is True
    assert SubtitleGenerationValidator.is_low_cps_courtesy_hallucination('ごちそうさまでした', duration_s=1.6, no_speech_prob=0.1) is False
    assert SubtitleGenerationValidator.is_low_cps_courtesy_hallucination('はい、ごちそうさまでした', duration_s=1.6, no_speech_prob=0.1) is False

def test_ffmpeg_audio_filter_all_four_combinations_no_clipping_chain():
    from core.asr.faster_whisper_service import FasterWhisperService
    f_none = FasterWhisperService.build_ffmpeg_audio_filter(speech_filter=False, audio_boost=False)
    f_speech = FasterWhisperService.build_ffmpeg_audio_filter(speech_filter=True, audio_boost=False)
    f_boost = FasterWhisperService.build_ffmpeg_audio_filter(speech_filter=False, audio_boost=True)
    f_both = FasterWhisperService.build_ffmpeg_audio_filter(speech_filter=True, audio_boost=True)
    assert f_none is None
    assert f_speech == 'highpass=f=80,lowpass=f=7800,dynaudnorm=f=150:g=15'
    assert f_boost == 'volume=2.0,alimiter=limit=0.95:attack=5:release=50'
    assert f_both == 'highpass=f=80,lowpass=f=7800,dynaudnorm=f=150:g=15:m=20:p=0.92,alimiter=limit=0.95:attack=5:release=50'
    assert 'volume=2.0' not in f_both
    assert 'dynaudnorm' in f_both and 'alimiter=limit=0.95' in f_both

def test_segment_scan_tier1_exact_and_tier2_tight_left_pad():
    from core.asr.SegmentScanWorker import SegmentScanWorker
    captured_windows = []

    class FakeService:

        def load_model(self, _model_size, _compute_type):
            pass

        def transcribe_batch(self, _request, batch, _check_cancel):
            captured_windows.append((batch.start_ms, batch.end_ms))
            if len(captured_windows) == 1:
                return SubtitleGenerationResult(batch_id=batch.batch_id, segments=[], error=None)
            return SubtitleGenerationResult(batch_id=batch.batch_id, segments=[WhisperSegmentResult(start_ms=819900, end_ms=821100, text='気持ちいいもん')], error=None)
    req = SubtitleGenerationRequest(request_id='req_pad', project_id='p1', source_fingerprint='fp', video_path='dummy.mp4', model_size='large-v3', compute_type='int8_float16', language='ja', use_vad=True, min_silence_ms=300, word_timestamps=True)
    completed = []
    worker = SegmentScanWorker('69', 819890, 821600, req, FakeService())
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.run()
    assert captured_windows[0] == (819890, 821600)
    assert captured_windows[1] == (819830, 821750)
    assert captured_windows[1][0] > 819740
    assert completed == [('69', '気持ちいいもん')]

def _make_lv3_request() -> SubtitleGenerationRequest:
    return SubtitleGenerationRequest(request_id='req_lp_guard', project_id='p1', source_fingerprint='fp', video_path='dummy.mp4', model_size='large-v3', compute_type='int8_float16', language='ja', use_vad=True, min_silence_ms=300, word_timestamps=True, vad_threshold=0.35, vad_speech_pad_ms=250, vad_max_speech_duration_s=6.0, condition_on_previous_text=False)

def _run_scan_with_tier_outputs(tier_outputs, *, start_ms=893220, end_ms=894840, force_no_vad=False, context_window=None):
    call_idx = {'n': 0}

    class FakeService:

        def load_model(self, _model_size, _compute_type):
            pass

        def transcribe_batch(self, _request, batch, _check_cancel):
            i = call_idx['n']
            call_idx['n'] += 1
            segs = tier_outputs[i] if i < len(tier_outputs) else []
            return SubtitleGenerationResult(batch_id=batch.batch_id, segments=segs, error=None)
    completed = []
    errors = []
    worker = SegmentScanWorker('74', start_ms, end_ms, _make_lv3_request(), FakeService(), force_no_vad=force_no_vad, context_window=context_window)
    worker.finished_signal.connect(lambda sid, txt: completed.append((sid, txt)))
    worker.error_signal.connect(lambda sid, err: errors.append((sid, err)))
    worker.run()
    return (completed, errors, call_idx['n'])

def test_tier2_and_tier3_auto_fallback_blocks_low_logprob_hallucination():
    completed, errors, calls = _run_scan_with_tier_outputs([[WhisperSegmentResult(893220, 894800, 'ああああああ', avg_logprob=-1.157)], [WhisperSegmentResult(893220, 894800, 'なんでなんで', avg_logprob=-1.285)], [WhisperSegmentResult(893220, 894800, 'なんでなんで', avg_logprob=-1.285)]])
    assert completed == []
    assert len(errors) == 1
    assert calls == 3

def test_tier2_auto_fallback_blocks_two_beat_repetition_under_minus_095():
    completed, errors, _calls = _run_scan_with_tier_outputs([[], [WhisperSegmentResult(893220, 894800, 'なんでなんで', avg_logprob=-1.02)], [WhisperSegmentResult(893220, 894800, 'ラムラム', avg_logprob=-0.98)]])
    assert completed == []
    assert len(errors) == 1

@pytest.mark.parametrize('phrase', ['やだやだ', 'だめだめ', 'まだまだ', '待って待って'])
def test_tier2_auto_fallback_preserves_valid_confident_two_beat_japanese(phrase):
    completed, errors, calls = _run_scan_with_tier_outputs([[], [WhisperSegmentResult(893220, 894800, phrase, avg_logprob=-0.45)]])
    assert errors == []
    assert completed == [('74', phrase)]
    assert calls == 2

@pytest.mark.parametrize('lp', [-0.98, -1.2])
def test_tier1_standard_never_blocked_by_fallback_logprob_floor(lp):
    completed, errors, calls = _run_scan_with_tier_outputs([[WhisperSegmentResult(893220, 894800, 'やめて', avg_logprob=lp)]])
    assert errors == []
    assert completed == [('74', 'やめて')]
    assert calls == 1

def test_manual_force_no_vad_rescue_never_blocked_by_auto_fallback_guard():
    completed, errors, calls = _run_scan_with_tier_outputs([[WhisperSegmentResult(893220, 894800, 'なんでなんで', avg_logprob=-1.25)]], force_no_vad=True)
    assert errors == []
    assert completed == [('74', 'なんでなんで')]
    assert calls == 1

def test_tier2_legacy_mock_without_avg_logprob_passes_through():
    completed, errors, calls = _run_scan_with_tier_outputs([[], [WhisperSegmentResult(893220, 894800, 'なんでなんで')]])
    assert errors == []
    assert completed == [('74', 'なんでなんで')]
    assert calls == 2

def test_tier2_weighted_avg_logprob_preserves_clear_long_sentence_with_short_low_fragment():
    completed, errors, _calls = _run_scan_with_tier_outputs([[], [WhisperSegmentResult(893220, 894400, 'それが好きなんでしょ', avg_logprob=-0.35), WhisperSegmentResult(894400, 894800, 'うん', avg_logprob=-1.25)]])
    assert errors == []
    assert completed == [('74', 'それが好きなんでしょ うん')]

def test_tier3_context_tier_weights_only_target_overlapping_segments():
    completed, errors, calls = _run_scan_with_tier_outputs([[], [], [WhisperSegmentResult(890000, 892500, 'ノイズノイズノイズノイズ', avg_logprob=-2.5), WhisperSegmentResult(893300, 894700, 'やめてー', avg_logprob=-0.5)]], start_ms=893220, end_ms=894840, context_window=(890000, 896000))
    assert errors == []
    assert completed == [('74', 'やめてー')]
    assert calls == 3

def test_shift_raw_segment_preserves_none_avg_logprob():
    from types import SimpleNamespace
    from core.asr.faster_whisper_service import FasterWhisperService
    seg_without_lp = SimpleNamespace(start=0.5, end=1.5, text='テスト')
    shifted = FasterWhisperService._shift_raw_segment(seg_without_lp, 1.0)
    assert shifted.avg_logprob is None
    seg_with_lp = SimpleNamespace(start=0.5, end=1.5, text='テスト', avg_logprob=-0.42)
    shifted2 = FasterWhisperService._shift_raw_segment(seg_with_lp, 1.0)
    assert shifted2.avg_logprob == pytest.approx(-0.42)
