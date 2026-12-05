# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_rescan_vram_guard_and_log_compression.py
# ============================================================================
import pytest
from unittest.mock import MagicMock, patch
from core.asr.faster_whisper_service import FasterWhisperService, should_downgrade_to_int8_float16
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.timing_run_request import TimingRunRequest
from core.asr.TimingBatchWorker import TimingBatchWorker

def test_rescan_uses_large_v3_and_float16_by_default(qapp):
    from ui.Gui import MainWindow
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = MagicMock()
    win.sub_editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Hello world'}]
    win.sub_editor.current_editor = MagicMock()
    win.sub_editor.current_editor.chk_boost_audio.isChecked.return_value = False
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock(project_id='p1', video_path='v.mp4')
    win.current_vid = 'v.mp4'
    win.generation_panel = MagicMock()
    win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3-turbo', 'compute_type': 'int8', 'language': 'en'}
    win.subtitle_whisper_service = MagicMock(device='cuda')
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(2.0, 8.0)), patch('core.asr.SegmentScanWorker.SegmentScanWorker.start'):
        win._on_segment_scan_requested('s1', 1000, 3000)
        assert win.scan_worker.request.model_size == 'large-v3'
        assert win.scan_worker.request.compute_type == 'float16'

def test_rescan_auto_selects_int8_float16_and_2000ms_silence_for_rtx_3050_anime_ja(qapp):
    from ui.Gui import MainWindow
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = MagicMock()
    win.sub_editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '「この俺様に一体何の」'}]
    win.sub_editor.current_editor = MagicMock()
    win.sub_editor.current_editor.chk_boost_audio.isChecked.return_value = False
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock(project_id='p1', video_path='v.mp4')
    win.current_vid = 'v.mp4'
    win.generation_panel = MagicMock()
    win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3-turbo', 'compute_type': 'int8', 'language': 'ja', 'min_silence_ms': 500}
    win.subtitle_whisper_service = MagicMock(device='cuda')
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(0.8, 4.0)), patch('core.asr.SegmentScanWorker.SegmentScanWorker.start'):
        win._on_segment_scan_requested('s1', 1000, 3000)
        assert win.scan_worker.request.model_size == 'large-v3'
        assert win.scan_worker.request.compute_type == 'int8_float16'
        assert win.scan_worker.request.min_silence_ms == 2000
        assert win.scan_worker.request.condition_on_previous_text is True

def test_faster_whisper_auto_downgrades_to_int8_float16_when_vram_exceeds_65_percent():
    service = FasterWhisperService(device='cuda')
    loaded_configs = []

    def fake_whisper_model(path, device=None, compute_type=None, download_root=None, **_kwargs):
        loaded_configs.append((path, device, compute_type))
        mock_m = MagicMock()
        seg = MagicMock(start=0.0, end=1.5, text='テスト', words=None)
        mock_m.transcribe.return_value = ([seg], MagicMock())
        return mock_m
    with patch('faster_whisper.WhisperModel', side_effect=fake_whisper_model), patch('core.project.model_manager.ModelManager.get_model_path_for_inference', return_value='large-v3'), patch('core.project.model_manager.ModelManager.prepare_models_storage', return_value='models'), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(4.2, 6.0)):
        downgrade, ratio = should_downgrade_to_int8_float16(0.65)
        assert downgrade is True
        assert abs(ratio - 0.7) < 0.01
        service.load_model('large-v3', 'float16')
        assert service.current_compute_type == 'int8_float16'
        assert loaded_configs[-1][2] == 'int8_float16'

def test_faster_whisper_transcribe_batch_rtx_3050_anime_options():
    service = FasterWhisperService(device='cuda')
    mock_model = MagicMock()
    mock_model.transcribe.return_value = ([], MagicMock(language='ja'))
    service.model = mock_model
    service._extract_batch_audio = lambda req, b: ('dummy.wav', '')
    req = SubtitleGenerationRequest(request_id='r1', project_id='p1', source_fingerprint='fp', video_path='v.mp4', model_size='large-v3', compute_type='int8_float16', language='ja', use_vad=True, min_silence_ms=500, word_timestamps=False, condition_on_previous_text=True)
    batch = SubtitleGenerationBatch(batch_id='b1', start_ms=0, end_ms=2000, status='RUNNING', revision=1, created_at='now', updated_at='now')
    with patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(0.8, 4.0)):
        service.transcribe_batch(req, batch, lambda: False)
    called_kwargs = mock_model.transcribe.call_args[1]
    assert called_kwargs['beam_size'] == 5
    assert called_kwargs['best_of'] == 5
    assert called_kwargs['patience'] == 1.0
    assert called_kwargs['temperature'] == (0.0, 0.2, 0.4)
    assert called_kwargs['log_prob_threshold'] == -1.0
    assert called_kwargs['no_speech_threshold'] == 0.6
    assert called_kwargs['compression_ratio_threshold'] == 2.4
    assert called_kwargs['condition_on_previous_text'] is True
    assert called_kwargs['vad_parameters']['min_silence_duration_ms'] == 2000

def test_timing_batch_worker_downgrades_mid_generation_on_high_vram(tmp_path):
    req = TimingRunRequest(video_path=str(tmp_path / 'video.mp4'), model_size='large-v3', compute_type='float16', language='ja', use_vad=False, min_silence_ms=500, start_ms=0, target_segment_count=2, max_window_ms=10000, overlap_ms=1000)
    worker = TimingBatchWorker(req)
    emitted_computes = []
    worker.effective_compute_signal.connect(lambda c: emitted_computes.append(c))
    vram_samples = iter([(3.0, 6.0), (4.5, 6.0), (3.2, 6.0)])

    def fake_vram():
        return next(vram_samples, (3.2, 6.0))
    created_computes = []

    def fake_whisper_model(path, device=None, compute_type=None, download_root=None, **_kwargs):
        created_computes.append(compute_type)
        m = MagicMock()
        seg1 = MagicMock(start=0.5, end=2.0, words=None, text='テスト1', no_speech_prob=0.0, avg_logprob=-0.2)
        seg2 = MagicMock(start=3.5, end=5.0, words=None, text='テスト2', no_speech_prob=0.0, avg_logprob=-0.2)
        info = MagicMock(duration=10.0)
        m.transcribe.return_value = ([seg1, seg2], info)
        return m

    def fake_ffmpeg_run(cmd, **kwargs):
        out_wav = cmd[-1]
        with open(out_wav, 'wb') as f:
            f.write(b'\x00' * 4096)
        return MagicMock(returncode=0, stderr='')
    with patch('torch.cuda.is_available', return_value=True), patch('torch.cuda.empty_cache'), patch('faster_whisper.WhisperModel', side_effect=fake_whisper_model), patch('core.project.model_manager.ModelManager.get_model_path_for_inference', return_value='large-v3'), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', side_effect=fake_vram), patch('subprocess.run', side_effect=fake_ffmpeg_run):
        worker.run()
    assert 'float16' in created_computes
    assert 'int8_float16' in created_computes
    assert emitted_computes[-1] == 'int8_float16'

def test_rescan_and_batch_rescan_default_vad_to_true(qapp, tmp_path):
    from ui.Gui import MainWindow
    from core.asr.SegmentScanWorker import SegmentScanWorker, BatchSegmentScanWorker
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = MagicMock()
    win.sub_editor.all_segments = [{'id': 's1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Câu có chữ'}, {'id': 's2', 'start': '00:00:03,500', 'end': '00:00:05,000', 'start_ms': 3500, 'end_ms': 5000, 'text': ''}]
    win.sub_editor.current_editor = MagicMock()
    win.sub_editor.current_editor.chk_boost_audio.isChecked.return_value = False
    win.sub_editor.current_editor.text_edit = MagicMock()
    win.sub_editor.current_editor.btn_scan = MagicMock()
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock(project_id='p1', video_path=str(tmp_path / 'v.mp4'))
    win.current_vid = str(tmp_path / 'v.mp4')
    (tmp_path / 'v.mp4').write_bytes(b'dummy')
    win.get_current_video_path = lambda: str(tmp_path / 'v.mp4')
    win.generation_panel = MagicMock()
    win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3', 'compute_type': 'int8_float16', 'language': 'ja', 'use_vad': True}
    win.subtitle_whisper_service = MagicMock(device='cuda')
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(1.0, 4.0)), patch.object(SegmentScanWorker, 'start'), patch.object(BatchSegmentScanWorker, 'start'):
        win._on_segment_scan_requested('s1', 1000, 3000)
        assert win.scan_worker.scan_mode == 'asr'
        assert win.scan_worker.request.use_vad is True
        win._on_segment_scan_requested('s2', 3500, 5000)
        assert win.scan_worker.scan_mode == 'timing'
        assert win.scan_worker.request.use_vad is True
        win._on_batch_segment_scan_requested([0, 1])
        assert win._batch_scan_worker.request.use_vad is True

def test_subtitle_generation_panel_delete_model_button(qapp):
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
    from core.project.model_manager import ModelManager
    from PySide6.QtWidgets import QMessageBox
    panel = SubtitleGenerationPanel(MagicMock())
    panel.show()
    assert hasattr(panel, 'btn_delete_model')
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True):
        idx = panel.cmb_model.findData('large-v3')
        if idx >= 0:
            panel.cmb_model.setCurrentIndex(idx)
        panel._on_model_selection_changed()
        assert not panel.btn_delete_model.isHidden()
        assert panel.btn_download_model.isHidden()
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=False):
        panel._on_model_selection_changed()
        assert panel.btn_delete_model.isHidden()
        assert not panel.btn_download_model.isHidden()
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes), patch('core.project.model_manager.ModelManager.delete_model', return_value=True) as mock_delete:
        panel._on_delete_model_clicked()
        assert mock_delete.called

def test_model_size_ordering_and_auto_select_installed_model(qapp):
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
    from core.project.model_manager import ModelManager
    from core.project.project_state import TimingState
    expected_order = ['tiny', 'base', 'small', 'large-v3-turbo', 'medium', 'large-v2', 'large-v3']
    assert SubtitleGenerationPanel._ALL_MODELS == expected_order
    supported_keys = list(ModelManager.SUPPORTED_MODELS.keys())
    assert supported_keys.index('large-v3-turbo') < supported_keys.index('large-v3')
    with patch('core.project.model_manager.ModelManager.is_installed', side_effect=lambda m: m == 'large-v3'), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(1.0, 4.0)):
        panel = SubtitleGenerationPanel(MagicMock())
        assert panel.cmb_model.currentData() == 'large-v3'
        mock_project = MagicMock()
        mock_project.state.timing = TimingState()
        mock_project.state.task_mode = 'asr'
        mock_project.state.dirty = False
        panel.generation_service.project_service.current_project = mock_project
        panel.sync_timing_settings_from_project()
        assert panel.cmb_model.currentData() == 'large-v3'
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(1.0, 4.0)):
        all_installed = {m: True for m in expected_order}
        assert SubtitleGenerationPanel._select_best_model(all_installed) == 'large-v3'

def test_cfg9_preset_tunable_and_apply_to_rescan_and_batch(qapp, tmp_path):
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
    from ui.Gui import MainWindow
    from core.asr.SegmentScanWorker import SegmentScanWorker, BatchSegmentScanWorker
    gen_service = MagicMock()
    mock_project = MagicMock()
    mock_project.project_id = 'proj_cfg9'
    mock_project.source.path = str(tmp_path / 'video.mp4')
    mock_project.source.fingerprint = 'fp_cfg9'
    gen_service.project_service.current_project = mock_project
    gen_service.compile_prompt_context.return_value = MagicMock(text='JA context')
    panel = SubtitleGenerationPanel(gen_service)
    idx_cfg9 = panel.cmb_vad_preset.findData('cfg9')
    assert idx_cfg9 >= 0
    panel.cmb_vad_preset.setCurrentIndex(idx_cfg9)
    assert panel.chk_vad.isChecked() is False
    assert panel.chk_word_timestamps.isChecked() is True
    assert panel.spin_min_silence.value() == 200
    assert abs(panel.spin_vad_threshold.value() - 0.10) < 0.001
    assert panel.spin_speech_pad.value() == 350
    assert abs(panel.spin_max_speech.value() - 15.0) < 0.001
    panel.spin_min_silence.setValue(350)
    assert panel.cmb_vad_preset.currentData() == 'custom'
    req_full = panel._build_asr_request()
    assert req_full.min_silence_ms == 350
    assert abs(req_full.vad_threshold - 0.10) < 0.001
    assert req_full.vad_speech_pad_ms == 350
    assert abs(req_full.vad_max_speech_duration_s - 15.0) < 0.001
    assert req_full.word_timestamps is True
    panel.cmb_vad_preset.setCurrentIndex(idx_cfg9)
    panel.chk_apply_preset_rescan.setChecked(True)
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = MagicMock()
    win.sub_editor.all_segments = [{'id': 's1', 'start': '00:00:15,000', 'end': '00:00:17,000', 'start_ms': 15000, 'end_ms': 17000, 'text': '妖魔王'}]
    win.sub_editor.current_editor = MagicMock()
    win.sub_editor.current_editor.chk_boost_audio.isChecked.return_value = False
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock(project_id='p1', video_path=str(tmp_path / 'video.mp4'))
    win.current_vid = str(tmp_path / 'video.mp4')
    (tmp_path / 'video.mp4').write_bytes(b'dummy')
    win.get_current_video_path = lambda: str(tmp_path / 'video.mp4')
    win.generation_panel = panel
    win.subtitle_whisper_service = MagicMock(device='cuda')
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=True), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(1.0, 4.0)), patch.object(SegmentScanWorker, 'start'), patch.object(BatchSegmentScanWorker, 'start'):
        win._on_segment_scan_requested('s1', 15000, 17000)
        assert win.scan_worker.request.use_vad is False
        assert win.scan_worker.request.min_silence_ms == 200
        assert abs(win.scan_worker.request.vad_threshold - 0.10) < 0.001
        assert win.scan_worker.request.vad_speech_pad_ms == 350
        assert abs(win.scan_worker.request.vad_max_speech_duration_s - 15.0) < 0.001
        assert win.scan_worker.request.word_timestamps is True
        assert win.scan_worker.request.no_speech_threshold == 0.80
        win._on_batch_segment_scan_requested([0])
        assert win._batch_scan_worker.request.use_vad is False
        assert win._batch_scan_worker.request.min_silence_ms == 200
        assert abs(win._batch_scan_worker.request.vad_threshold - 0.10) < 0.001
        assert win._batch_scan_worker.request.vad_speech_pad_ms == 350
        assert abs(win._batch_scan_worker.request.vad_max_speech_duration_s - 15.0) < 0.001
        assert win._batch_scan_worker.request.word_timestamps is True


# ============================================================================
# Merged from: tests/ui/test_segment_scan_cancel_and_progress.py
# ============================================================================
import pytest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QProgressDialog, QProgressBar, QMessageBox
from core.asr.SegmentScanWorker import BatchSegmentScanWorker, SegmentScanWorker
from ui.Gui import MainWindow

def test_batch_segment_scan_cancel_cleans_up_and_rescan_allowed(qapp, tmp_path):
    """Xác thực khi bấm Hủy trong box gen sub, worker dừng an toàn,
    dọn dẹp state và cho phép quét lại ngay mà không bị báo 'Quá trình AI đang chạy'.
    """
    win = MainWindow.__new__(MainWindow)
    win.sub_editor = MagicMock()
    win.sub_editor.all_segments = [{'id': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'start_ms': 1000, 'end_ms': 3000, 'text': 'Câu 1'}, {'id': '2', 'start': '00:00:04,000', 'end': '00:00:06,000', 'start_ms': 4000, 'end_ms': 6000, 'text': 'Câu 2'}]
    win.project_service = MagicMock()
    win.project_service.current_project = MagicMock(project_id='p1', video_path=str(tmp_path / 'video.mp4'))
    win.current_vid = str(tmp_path / 'video.mp4')
    (tmp_path / 'video.mp4').write_bytes(b'dummy')
    win.get_current_video_path = lambda: str(tmp_path / 'video.mp4')
    win.generation_panel = MagicMock()
    win.generation_panel._timing_settings.return_value = {'model_size': 'large-v3-turbo'}
    win.subtitle_whisper_service = MagicMock()
    win.scan_worker = None
    win._batch_scan_worker = None
    with patch.object(BatchSegmentScanWorker, 'start') as mock_start, patch('ui.toast.Toast.show_info'):
        win._on_batch_segment_scan_requested([0, 1])
        assert win._batch_scan_worker is not None
        assert mock_start.called
        win._batch_scan_worker.cancel()
        assert win._batch_scan_worker._is_cancelled is True
        win._batch_scan_worker.finished.emit()
        assert getattr(win, '_batch_scan_worker', None) is None
        assert win._is_any_ai_process_running() is False
    with patch.object(BatchSegmentScanWorker, 'start') as mock_start2, patch.object(QMessageBox, 'warning') as mock_warn, patch('ui.toast.Toast.show_success') as mock_toast_success:
        win._on_batch_segment_scan_requested([0, 1])
        assert mock_warn.called is False
        assert mock_start2.called is True
        assert win._batch_scan_worker is not None
        win._batch_scan_worker.finished_signal.emit()
        assert mock_toast_success.called is True
        assert getattr(win, '_batch_scan_worker', None) is None

def test_batch_segment_scan_detailed_progress_signal():
    """Xác thực detailed_progress_signal phát ra đúng tỷ lệ % và chuỗi mô tả tầng."""
    request = MagicMock()
    request.model_size = 'large-v3-turbo'
    request.source_language = 'ja'
    whisper_service = MagicMock()
    segments = [{'id': '1', 'start_ms': 1000, 'end_ms': 3000, 'text': 'C1', 'has_sub': True, 'scan_mode': 'asr'}, {'id': '2', 'start_ms': 4000, 'end_ms': 6000, 'text': 'C2', 'has_sub': True, 'scan_mode': 'asr'}]
    worker = BatchSegmentScanWorker(segments, request, whisper_service)
    emitted = []
    errors = []
    worker.error_signal.connect(lambda err: errors.append(err))
    worker.detailed_progress_signal.connect(lambda pct, msg: emitted.append((pct, msg)))

    def fake_fallback(service, req, sid, s_ms, e_ms, is_cancelled_fn, force_no_vad=False, on_tier_callback=None):
        if on_tier_callback:
            on_tier_callback(1, 3, 'Tầng 1/3: Nhận diện tiêu chuẩn (VAD)')
            on_tier_callback(2, 3, 'Tầng 2/3: Tăng âm & Hạ ngưỡng VAD')
        return ('Văn bản nhận diện', '')
    with patch('core.asr.SegmentScanWorker._transcribe_segment_with_fallback', side_effect=fake_fallback):
        worker.run()
    assert not errors, f'Worker raised errors: {errors}'
    assert len(emitted) > 0
    assert any(('Tầng 1/3' in msg for _, msg in emitted))
    assert any(('Tầng 2/3' in msg for _, msg in emitted))
    assert any((pct == 100 for pct, _ in emitted))

def test_batch_scan_progress_dialog_ui(qapp):
    """Xác thực giao diện QProgressDialog hiển thị thanh % và độ cao nhãn thông tin."""
    win = MainWindow.__new__(MainWindow)
    dlg = win._create_batch_scan_progress_dialog(10)
    try:
        assert isinstance(dlg, QProgressDialog)
        pbar = dlg.findChild(QProgressBar)
        assert pbar is not None
        assert pbar.isTextVisible() is True
        assert pbar.format() == '%p%'
        assert dlg.maximum() == 100
        assert dlg.minimum() == 0
    finally:
        dlg.close()


def test_whisper_load_falls_back_on_cuda_oom_and_timing_worker_uses_it(tmp_path):
    from core.asr.faster_whisper_service import (
        build_whisper_fallback_candidates,
        is_cuda_oom_error,
        load_whisper_model_with_oom_fallback,
    )

    assert build_whisper_fallback_candidates('cuda', 'float16') == [('cuda', 'float16'), ('cuda', 'int8_float16'), ('cuda', 'int8'), ('cpu', 'int8')]
    assert build_whisper_fallback_candidates('cuda', 'int8') == [('cuda', 'int8'), ('cpu', 'int8')]
    assert build_whisper_fallback_candidates('cpu', 'int8') == [('cpu', 'int8')]
    assert is_cuda_oom_error(RuntimeError('CUDA failed with error out of memory')) is True
    assert is_cuda_oom_error(RuntimeError('model file missing')) is False

    attempts = []

    def fake_model(path, device=None, compute_type=None, **_kw):
        attempts.append((device, compute_type))
        if device == 'cuda':
            raise RuntimeError('CUDA failed with error out of memory')
        return MagicMock()

    with patch('faster_whisper.WhisperModel', side_effect=fake_model), patch('torch.cuda.empty_cache'):
        _m, dev, comp = load_whisper_model_with_oom_fallback('large-v3', device='cuda', compute_type='int8_float16', download_root='m', local_files_only=True)
    assert (dev, comp) == ('cpu', 'int8')
    assert attempts == [('cuda', 'int8_float16'), ('cuda', 'int8'), ('cpu', 'int8')]

    # Non-OOM errors must still propagate
    with patch('faster_whisper.WhisperModel', side_effect=RuntimeError('bad model')):
        with pytest.raises(RuntimeError, match='bad model'):
            load_whisper_model_with_oom_fallback('x', device='cuda', compute_type='float16', download_root='m', local_files_only=True)

    # TimingBatchWorker.run must survive OOM at load time (the reported crash)
    req = TimingRunRequest(video_path=str(tmp_path / 'video.mp4'), model_size='large-v3', compute_type='int8_float16', language='ja', use_vad=False, start_ms=0, target_segment_count=1, max_window_ms=10000, overlap_ms=0)
    worker = TimingBatchWorker(req)
    errors = []
    computes = []
    worker.error_signal.connect(errors.append)
    worker.effective_compute_signal.connect(computes.append)
    seg = MagicMock(start=0.5, end=2.0, words=None, text='テスト', no_speech_prob=0.0, avg_logprob=-0.2)
    cpu_model = MagicMock()
    cpu_model.transcribe.return_value = ([seg], MagicMock(duration=10.0))

    def worker_model(path, device=None, compute_type=None, **_kw):
        if device == 'cuda':
            raise RuntimeError('CUDA failed with error out of memory')
        return cpu_model

    def fake_ffmpeg_run(cmd, **kwargs):
        with open(cmd[-1], 'wb') as f:
            f.write(b'\x00' * 4096)
        return MagicMock(returncode=0, stderr='')

    with patch('torch.cuda.is_available', return_value=True), patch('torch.cuda.empty_cache'), patch('faster_whisper.WhisperModel', side_effect=worker_model), patch('core.project.model_manager.ModelManager.get_model_path_for_inference', return_value='large-v3'), patch('core.project.hardware_checker.HardwareChecker.get_vram_usage', return_value=(0.8, 4.0)), patch('subprocess.run', side_effect=fake_ffmpeg_run):
        worker.run()
    assert not errors, errors
    assert computes[-1] == 'int8'
