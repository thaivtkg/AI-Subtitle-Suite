# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_demo_media_viewer_c3.py
# ============================================================================
import base64
import sys
import unittest
from pathlib import Path
from PySide6.QtGui import QMovie, QPixmap
from PySide6.QtWidgets import QApplication
from core.guidance.models import MediaSpec
from ui.guidance.demo_media_viewer import DemoMediaViewer

class TestC3DemoMediaViewer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.test_dir = Path('test_media_c3')
        cls.test_dir.mkdir(exist_ok=True)
        cls.static_img = cls.test_dir / 'static.png'
        cls.static_img.touch()
        cls.gif_img = cls.test_dir / 'animated.gif'
        cls.gif_img.write_bytes(base64.b64decode('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='))

    def setUp(self):
        self.viewers = []

    def tearDown(self):
        for viewer in self.viewers:
            viewer.close()
            viewer.deleteLater()
        self.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        if cls.static_img.exists():
            cls.static_img.unlink()
        if cls.gif_img.exists():
            cls.gif_img.unlink()
        if cls.test_dir.exists():
            cls.test_dir.rmdir()

    def test_tc184_viewer_renders_static_image(self):
        """TC184: Viewer load thành công QPixmap từ đường dẫn tĩnh hợp lệ."""
        spec = MediaSpec(type='image', path=str(self.static_img))
        viewer = DemoMediaViewer()
        self.viewers.append(viewer)
        viewer.set_media(spec)
        self.assertIsNotNone(viewer.current_pixmap())
        self.assertIsNone(viewer.current_movie(), 'Ảnh tĩnh không được dùng QMovie')

    def test_tc185_viewer_renders_and_controls_gif(self):
        """TC185: Viewer load và quản lý QMovie cho GIF."""
        spec = MediaSpec(type='gif', path=str(self.gif_img))
        viewer = DemoMediaViewer()
        self.viewers.append(viewer)
        viewer.set_media(spec)
        movie = viewer.current_movie()
        self.assertIsInstance(movie, QMovie, 'Ảnh GIF phải được quản lý bằng QMovie')
        viewer.show()
        self.assertTrue(viewer.is_playing())
        viewer.hide()
        self.assertFalse(viewer.is_playing(), 'QMovie phải dừng khi Viewer bị ẩn để tiết kiệm CPU')

    def test_unsupported_media_type_fails_gracefully(self):
        """Chống video/mp4 theo đúng scope Milestone C3."""
        spec = MediaSpec(type='video', path='test.mp4')
        viewer = DemoMediaViewer()
        self.viewers.append(viewer)
        with self.assertRaises(ValueError):
            viewer.set_media(spec)


# ============================================================================
# Merged from: tests/core/test_demo_media_viewer_c3_integration.py
# ============================================================================
import base64
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication, QWidget
from core.guidance.environment import TourEnvironment
from core.guidance.catalog import TourCatalog
from core.guidance.models import CalloutSpec, DemoSpec, SafetySpec, TourDefinition, TourStep, TourStepType
from core.guidance.tour_engine import TourEngine
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.demo_media_viewer import DemoMediaViewer
from ui.guidance.dialog_observer import DialogLifecycleObserver
from ui.guidance.interaction_observer import InteractionObserverAdapter
from ui.guidance.navigation_adapter import AppRouter, NavigationAdapter
from ui.guidance.spotlight_layer import SpotlightLayerAdapter

class MockAppRouter(AppRouter):

    def current_index(self):
        return 0

    def current_subroute(self):
        return None

    def navigate_to_index(self, index, subroute=None):
        return 'mock_op'

class FakeCatalog:

    def __init__(self, guide):
        self._guide = guide

    def get_guide(self, guide_id):
        return self._guide if self._guide.guide_id == guide_id else None

class TestC3TourIntegrationRED(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.test_dir = Path('test_media_integration')
        cls.test_dir.mkdir(exist_ok=True)
        cls.static_img = cls.test_dir / 'static.png'
        cls.static_img.write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='))

    @classmethod
    def tearDownClass(cls):
        if cls.static_img.exists():
            cls.static_img.unlink()
        if cls.test_dir.exists():
            cls.test_dir.rmdir()

    def setUp(self):
        self.host_widget = QWidget()
        self.host_widget.resize(800, 600)
        self.host_widget.show()
        self.anchor_registry = AnchorRegistry()
        self.spotlight = SpotlightLayerAdapter(self.anchor_registry, self.host_widget)
        self.spotlight.attach_host(self.host_widget)
        self.dialog_observer = DialogLifecycleObserver(self.host_widget)
        self.engine = TourEngine(catalog=None, anchor_registry=self.anchor_registry, navigation=NavigationAdapter(MockAppRouter(), self.host_widget), interaction_observer=InteractionObserverAdapter(self.anchor_registry, parent=self.host_widget), spotlight=self.spotlight, dialog_observer=self.dialog_observer, progress_store=None, environment=TourEnvironment(lambda _: True), parent=self.host_widget)
        self.app.processEvents()

    def tearDown(self):
        self.engine.cancel('TEST_CLEANUP')
        self.spotlight.detach_host()
        self.host_widget.deleteLater()
        self.app.processEvents()

    def _find_media_viewer(self):
        return self.host_widget.findChild(DemoMediaViewer, 'demo_media_viewer')

    def _demo_spec(self):
        return DemoSpec(asset=str(self.static_img), media_type='image', fit='contain')

    def test_tc184_tour_engine_dispatches_demo_spec_to_spotlight(self):
        """TC184: Domain DemoSpec được map vào DemoMediaViewer ở Presentation."""
        step = TourStep(step_id='demo_step', step_type=TourStepType.DEMO, callout=CalloutSpec(title='Demo Title', body='Demo Body'), safety=SafetySpec(allow_back=True), demo=self._demo_spec())
        guide = TourDefinition(schema_version=1, guide_id='demo_guide', content_version=1, title='Demo', category='cat', estimated_minutes=1, steps=(step,))
        self.engine._catalog = FakeCatalog(guide)
        self.assertTrue(self.engine.start('demo_guide'))
        self.app.processEvents()
        viewer = self._find_media_viewer()
        self.assertIsNotNone(viewer, 'Spotlight không compose DemoMediaViewer khi nhận DemoSpec.')
        self.assertTrue(viewer.isVisible(), 'DemoMediaViewer phải hiển thị.')
        self.assertIsNotNone(viewer.current_pixmap(), 'DemoSpec chưa được resolve thành MediaSpec và nạp vào Viewer.')
        self.assertFalse(viewer.current_pixmap().isNull())

    def test_tc185_lifecycle_cleanup_on_next(self):
        """TC185: Rời DEMO step phải ẩn hoặc hủy DemoMediaViewer."""
        steps = (TourStep(step_id='step_demo', step_type=TourStepType.DEMO, callout=CalloutSpec('T1', 'B1'), safety=SafetySpec(allow_back=True), demo=self._demo_spec()), TourStep(step_id='step_info', step_type=TourStepType.INFO, callout=CalloutSpec('T2', 'B2'), safety=SafetySpec(allow_back=True)))
        guide = TourDefinition(schema_version=1, guide_id='lifecycle_guide', content_version=1, title='Lifecycle', category='cat', estimated_minutes=1, steps=steps)
        self.engine._catalog = FakeCatalog(guide)
        self.assertTrue(self.engine.start('lifecycle_guide'))
        self.app.processEvents()
        viewer = self._find_media_viewer()
        self.assertIsNotNone(viewer, 'Spotlight thiếu DemoMediaViewer ở step 1')
        self.assertTrue(viewer.isVisible())
        self.engine.next()
        self.app.processEvents()
        new_viewer = self._find_media_viewer()
        if new_viewer is not None:
            self.assertFalse(new_viewer.isVisible(), 'Viewer không bị ẩn khi sang step không có DEMO.')

    def test_tc186_catalog_resolves_relative_demo_asset_before_render(self):
        """TC186: Asset relative trong guide phải được resolve tại Catalog boundary."""
        tutorial_root = Path(tempfile.mkdtemp(prefix='c3_catalog_'))
        try:
            assets_dir = tutorial_root / 'assets'
            assets_dir.mkdir()
            asset_path = assets_dir / 'static.png'
            asset_path.write_bytes(self.static_img.read_bytes())
            guide_path = tutorial_root / 'guide.json'
            guide_path.write_text(json.dumps({'schema_version': 1, 'guide_id': 'catalog_demo_guide', 'content_version': 1, 'title': 'Catalog demo', 'description': '', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': 'demo', 'type': 'DEMO', 'demo': {'asset': 'assets/static.png', 'media_type': 'image', 'fit': 'contain'}, 'callout': {'title': 'Demo', 'body': 'Body'}}]}), encoding='utf-8')
            guide = TourCatalog(tutorial_root).load_guide('guide.json')
            self.engine._catalog = FakeCatalog(guide)
            self.assertTrue(self.engine.start('catalog_demo_guide'))
            self.app.processEvents()
            viewer = self._find_media_viewer()
            self.assertIsNotNone(viewer)
            self.assertFalse(viewer.current_pixmap().isNull(), 'Catalog asset relative chưa được resolve trước khi Qt đọc media.')
        finally:
            self.engine.cancel('TEST_CLEANUP')
            shutil.rmtree(tutorial_root, ignore_errors=True)


# ============================================================================
# Merged from: tests/core/test_hardware_checker.py
# ============================================================================
import unittest
from unittest.mock import patch, MagicMock
from core.project.hardware_checker import HardwareChecker, HardwareProfile

class TestHardwareChecker(unittest.TestCase):

    def test_detect_runs_without_error(self):
        profile = HardwareChecker.detect()
        self.assertIsInstance(profile, HardwareProfile)
        self.assertIsInstance(profile.has_cuda, bool)
        self.assertIsInstance(profile.checks, list)
        self.assertGreater(len(profile.checks), 0)
        self.assertIn(profile.recommended_model, ['tiny', 'base', 'small', 'medium', 'large-v3-turbo', 'large-v3'])
        self.assertIn(profile.recommended_compute, ['float16', 'int8_float16', 'int8'])

    @patch('torch.cuda.is_available', return_value=False)
    def test_cpu_fallback(self, _mock_cuda):
        profile = HardwareChecker.detect()
        self.assertFalse(profile.has_cuda)
        self.assertEqual(profile.recommended_compute, 'int8')
        gpu_check = next((c for c in profile.checks if c['feature'] == 'GPU CUDA Acceleration'))
        self.assertFalse(gpu_check['can_run'])
        self.assertEqual(gpu_check['status'], 'warn')

    def test_dashboard_page_has_hardware_test_buttons(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self.assertTrue(hasattr(page, 'btn_auto_test'))
        self.assertTrue(hasattr(page, 'btn_manual_test'))
        self.assertTrue(hasattr(page, 'lbl_hw_recommendation'))
        self.assertIn('Gợi ý:', page.lbl_hw_recommendation.text())

    def test_hardware_check_dialog(self):
        from ui.dialogs.hardware_check_dialog import HardwareCheckDialog
        profile = HardwareChecker.detect()
        dialog = HardwareCheckDialog(profile=profile)
        applied = []
        dialog.apply_recommended.connect(lambda m, c: applied.append((m, c)))
        dialog._on_apply_clicked()
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0], (profile.recommended_model, profile.recommended_compute))


# ============================================================================
# Merged from: tests/core/test_segment_audio_exporter.py
# ============================================================================
import array
import os
import subprocess
import wave
import pytest
from core.media.segment_audio_exporter import build_export_ffmpeg_cmd, export_merged_segments_audio, export_segment_audio, format_merged_audio_filename, format_segment_audio_filename, format_selected_export_basename
from core.runtime.runtime_paths import RuntimePaths

def _make_synthetic_stereo_48k_mp4(tmp_path) -> str:
    video_path = str(tmp_path / 'sample_48k_stereo.mp4')
    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    cmd = [ffmpeg_exe, '-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=5', '-f', 'lavfi', '-i', 'color=c=black:s=64x64:d=5', '-ac', '2', '-ar', '48000', '-c:v', 'libx264', '-t', '5', '-c:a', 'aac', video_path]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return video_path

def test_format_segment_audio_filename():
    assert format_segment_audio_filename(64, 776900, 780300, 'wav') == '0064_00-12-56-900_00-13-00-300.wav'
    assert format_segment_audio_filename(3, 1000, 2500, 'MP3') == '0003_00-00-01-000_00-00-02-500.mp3'

def test_build_export_ffmpeg_cmd_preserves_original_audio_properties():
    wav_cmd = build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 1000, 2500, 'out.wav', 'wav')
    assert '-ar' not in wav_cmd
    assert '-ac' not in wav_cmd
    assert 'pcm_s16le' in wav_cmd
    assert '-vn' in wav_cmd
    mp3_cmd = build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 10500, 12000, 'out.mp3', 'mp3')
    assert '-ar' not in mp3_cmd
    assert '-ac' not in mp3_cmd
    assert '-af' not in mp3_cmd
    assert 'libmp3lame' in mp3_cmd
    assert mp3_cmd.index('-ss') < mp3_cmd.index('-i')

def test_build_export_ffmpeg_cmd_with_audio_filter_places_af_before_codec():
    filt = 'highpass=f=80,acompressor=threshold=0.14'
    wav_cmd = build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 1000, 2500, 'out.wav', 'wav', audio_filter=filt)
    assert '-ar' not in wav_cmd
    assert '-ac' not in wav_cmd
    af_idx = wav_cmd.index('-af')
    ca_idx = wav_cmd.index('-c:a')
    assert wav_cmd[af_idx + 1] == filt
    assert af_idx + 2 == ca_idx

    mp3_cmd = build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 10500, 12000, 'out.mp3', 'mp3', audio_filter=f'  {filt}  ')
    af_idx_m = mp3_cmd.index('-af')
    ca_idx_m = mp3_cmd.index('-c:a')
    assert mp3_cmd[af_idx_m + 1] == filt
    assert af_idx_m + 2 == ca_idx_m

    blank_cmd = build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 1000, 2500, 'out.wav', 'wav', audio_filter='   ')
    assert '-af' not in blank_cmd

def test_export_merged_segments_audio_forwards_audio_filter(tmp_path, monkeypatch):
    video_path = _make_synthetic_stereo_48k_mp4(tmp_path)
    filt = 'highpass=f=80,lowpass=f=8000'
    captured_filters = []
    real_export = export_segment_audio

    def _spy_export(*args, **kwargs):
        captured_filters.append(kwargs.get('audio_filter'))
        return real_export(*args, **kwargs)

    monkeypatch.setattr('core.media.segment_audio_exporter.export_segment_audio', _spy_export)
    merged_wav = str(tmp_path / 'merged_filtered.wav')
    export_merged_segments_audio(
        video_path,
        [(3, 2200, 3000), (1, 1000, 1800)],
        merged_wav,
        audio_format='wav',
        audio_filter=filt,
    )
    assert os.path.isfile(merged_wav)
    assert captured_filters == [filt, filt]

def test_build_export_ffmpeg_cmd_rejects_invalid_range_and_format():
    with pytest.raises(ValueError):
        build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 3000, 3000, 'out.wav', 'wav')
    with pytest.raises(ValueError):
        build_export_ffmpeg_cmd('ffmpeg', 'in.mp4', 1000, 2000, 'out.ogg', 'ogg')

def test_export_segment_audio_real_wav_and_mp3_preserves_stereo_48k(tmp_path):
    video_path = _make_synthetic_stereo_48k_mp4(tmp_path)
    wav_out = str(tmp_path / 'clip.wav')
    export_segment_audio(video_path, 1200, 2700, wav_out, audio_format='wav')
    assert os.path.isfile(wav_out)
    with wave.open(wav_out, 'rb') as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000
        dur_s = wf.getnframes() / float(wf.getframerate())
        assert 1.4 <= dur_s <= 1.6
    mp3_out = str(tmp_path / 'clip.mp3')
    export_segment_audio(video_path, 2500, 4000, mp3_out, audio_format='mp3')
    assert os.path.isfile(mp3_out)
    assert os.path.getsize(mp3_out) > 1000

def test_export_segment_audio_missing_video_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        export_segment_audio(str(tmp_path / 'missing.mp4'), 0, 1000, str(tmp_path / 'out.wav'))

def test_format_merged_audio_filename_orders_by_stt():
    assert format_merged_audio_filename([12, 3, 7], 'wav') == '3-12.wav'
    assert format_merged_audio_filename([5, 2], 'MP3') == '2-5.mp3'
    assert format_merged_audio_filename([10, 1], 'wav', prefix='warning') == 'warning_1-10.wav'
    assert format_merged_audio_filename([7], 'mp3', prefix='warning') == 'warning_7.mp3'


def test_format_selected_export_basename_single_and_merged():
    assert format_selected_export_basename([12]) == '12'
    assert format_selected_export_basename([12, 3, 7]) == '3-12'
    assert format_selected_export_basename([12], prefix='warning') == 'warning_12'
    assert format_selected_export_basename([1, 10], prefix='warning') == 'warning_1-10'
    with pytest.raises(ValueError):
        format_selected_export_basename([])

def test_export_merged_segments_audio_sorts_by_stt_and_preserves_stereo_48k(tmp_path):
    video_path = _make_synthetic_stereo_48k_mp4(tmp_path)
    progress_labels = []
    merged_wav = str(tmp_path / 'merged_out.wav')
    export_merged_segments_audio(video_path, [(5, 3200, 4400), (2, 2100, 3100)], merged_wav, audio_format='wav', progress_cb=lambda done, total, label: progress_labels.append((done, total, label)))
    assert os.path.isfile(merged_wav)
    stt_steps = [label for _, _, label in progress_labels if label.startswith('STT #')]
    assert stt_steps[0] == 'STT #2'
    assert stt_steps[-1] == 'STT #5'
    with wave.open(merged_wav, 'rb') as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
        assert ch == 2
        assert sr == 48000
        dur_s = nframes / float(sr)
        assert 2.38 <= dur_s <= 2.62
    samples = array.array('h')
    samples.frombytes(raw)
    seg1_mid = samples[int(0.2 * sr * ch):int(0.8 * sr * ch)]
    gap_mid = samples[int(1.05 * sr * ch):int(1.25 * sr * ch)]
    seg2_mid = samples[int(1.5 * sr * ch):int(2.3 * sr * ch)]
    assert max((abs(v) for v in seg1_mid)) > 1000
    assert max((abs(v) for v in gap_mid)) == 0
    assert max((abs(v) for v in seg2_mid)) > 1000
    assert samples[0] == 0 and samples[-1] == 0
    merged_zero_gap = str(tmp_path / 'merged_no_gap.wav')
    export_merged_segments_audio(video_path, [(5, 3200, 4400), (2, 2100, 3100)], merged_zero_gap, audio_format='wav', gap_ms=0, edge_fade_ms=15)
    with wave.open(merged_zero_gap, 'rb') as wf:
        dur_zero = wf.getnframes() / float(wf.getframerate())
        assert 2.08 <= dur_zero <= 2.32
    merged_mp3 = str(tmp_path / 'merged_out.mp3')
    export_merged_segments_audio(video_path, [(5, 3200, 4400), (2, 2100, 3100)], merged_mp3, audio_format='mp3')
    assert os.path.isfile(merged_mp3)
    assert os.path.getsize(merged_mp3) > 1500


def test_export_merged_segments_audio_transition_tick_embeds_audible_pulse_and_keeps_duration(tmp_path):
    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    silent_mp4 = str(tmp_path / 'silent_48k_stereo.mp4')
    cmd = [
        ffmpeg_exe, '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000',
        '-f', 'lavfi', '-i', 'color=c=black:s=64x64:d=3',
        '-ac', '2', '-ar', '48000', '-c:v', 'libx264', '-t', '3', '-c:a', 'aac',
        silent_mp4,
    ]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags, timeout=30)
    assert proc.returncode == 0, proc.stderr

    segs = [(1, 0, 500), (2, 1000, 1500)]

    silent_gap_wav = str(tmp_path / 'merged_silent_gap.wav')
    export_merged_segments_audio(
        silent_mp4, segs, silent_gap_wav, audio_format='wav', gap_ms=400, transition_tick=False
    )
    with wave.open(silent_gap_wav, 'rb') as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    silent_samples = array.array('h')
    silent_samples.frombytes(raw)
    mid_start = int(0.55 * sr * ch)
    mid_end = int(0.85 * sr * ch)
    assert max(abs(v) for v in silent_samples[mid_start:mid_end]) == 0

    tick_gap_wav = str(tmp_path / 'merged_tick_gap.wav')
    export_merged_segments_audio(
        silent_mp4, segs, tick_gap_wav, audio_format='wav', gap_ms=400, transition_tick=True
    )
    with wave.open(tick_gap_wav, 'rb') as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
        dur_s = nframes / float(sr)
    assert 1.30 <= dur_s <= 1.50
    tick_samples = array.array('h')
    tick_samples.frombytes(raw)
    tick_mid_peak = max(abs(v) for v in tick_samples[int(0.55 * sr * ch):int(0.85 * sr * ch)])
    assert 4000 <= tick_mid_peak <= 25000
    assert max(abs(v) for v in tick_samples[int(0.51 * sr * ch):int(0.60 * sr * ch)]) == 0
    assert max(abs(v) for v in tick_samples[int(0.80 * sr * ch):int(0.89 * sr * ch)]) == 0

    tick_zero_gap_wav = str(tmp_path / 'merged_tick_zero_gap.wav')
    export_merged_segments_audio(
        silent_mp4, segs, tick_zero_gap_wav, audio_format='wav', gap_ms=0, transition_tick=True
    )
    with wave.open(tick_zero_gap_wav, 'rb') as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    zero_samples = array.array('h')
    zero_samples.frombytes(raw)
    assert max(abs(v) for v in zero_samples[int(0.45 * sr * ch):int(0.60 * sr * ch)]) >= 4000


def test_continuous_context_gap_export_criteria(tmp_path):
    import wave
    from pathlib import Path
    from core.media.gap_export_helper import (
        GapBlock,
        build_continuous_gap_blocks,
        export_smart_gap_audio_and_map,
        format_gap_map_v2_text,
    )
    from ui.Gui import MainWindow

    ffmpeg_exe = RuntimePaths.get_ffmpeg_exe()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def _make_tone_mp4(name: str, dur_s: int) -> str:
        mp4 = str(tmp_path / name)
        cmd = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={dur_s}",
            "-f", "lavfi", "-i", f"color=c=black:s=64x64:d={dur_s}",
            "-ac", "2", "-ar", "48000", "-c:v", "libx264", "-t", str(dur_s), "-c:a", "aac",
            mp4,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags, timeout=45)
        assert proc.returncode == 0, proc.stderr
        return mp4

    mp4_25 = _make_tone_mp4("ctx_25s.mp4", 25)
    mp4_82 = _make_tone_mp4("ctx_82s.mp4", 82)

    # Criterion 1: 1 short 12s gap (#1 -> #2, +-1s -> 14s <= 60s, 1 block) -> renamed _@T0, NO _map.txt
    out_short = str(tmp_path / "gap_1-2.wav")
    res_wav, res_map = export_smart_gap_audio_and_map(
        mp4_25, [(1, 2, 5000, 17000)], out_short, audio_format="wav"
    )
    assert res_map == ""
    assert res_wav == str(tmp_path / "gap_1-2_@00-00-04-000.wav")
    assert Path(res_wav).is_file()
    assert not (tmp_path / "gap_1-2_map.txt").exists()
    assert not (tmp_path / "gap_1-2_@00-00-04-000_map.txt").exists()
    with wave.open(res_wav, "rb") as wf:
        dur_s = wf.getnframes() / float(wf.getframerate())
        assert 13.8 <= dur_s <= 14.2

    # Criterion 2: 1 long 75s gap (> 60s) -> 1 single unsplit block (NOT 8s split), creates V2 _map.txt
    out_long = str(tmp_path / "gap_1-2_long.wav")
    res_wav_l, res_map_l = export_smart_gap_audio_and_map(
        mp4_82, [(1, 2, 2000, 77000)], out_long, audio_format="wav"
    )
    assert res_wav_l == out_long
    assert res_map_l == str(tmp_path / "gap_1-2_long_map.txt")
    assert Path(res_map_l).is_file()
    map_l_txt = Path(res_map_l).read_text(encoding="utf-8")
    assert "# GAP MAP V2 | mode=continuous_context | context=1000ms | sep=0ms | tick=false | fade=0ms" in map_l_txt
    assert "[B01]" in map_l_txt and "[B02]" not in map_l_txt
    assert "VIDEO_START: 00:00:01,000" in map_l_txt
    assert "VIDEO_END:   00:01:18,000" in map_l_txt
    assert "  - #1 -> #2 | 00:00:02,000 --> 00:01:17,000" in map_l_txt

    # Criterion 3: 2 gaps separated by short 700ms sub -> +-1s contexts overlap & merge into 1 continuous block
    merged_blocks = build_continuous_gap_blocks([(1, 2, 2000, 6000), (2, 3, 6700, 12000)])
    assert len(merged_blocks) == 1
    b0 = merged_blocks[0]
    assert (b0.code, b0.video_start_ms, b0.video_end_ms) == ("B01", 1000, 13000)
    assert b0.core_gaps == [(1, 2, 2000, 6000), (2, 3, 6700, 12000)]

    out_merged = str(tmp_path / "gap_merged_ctx.wav")
    res_wav_m, res_map_m = export_smart_gap_audio_and_map(
        mp4_25, [(1, 2, 2000, 6000), (2, 3, 6700, 12000)], out_merged, audio_format="wav"
    )
    assert res_map_m == ""
    assert res_wav_m == str(tmp_path / "gap_merged_ctx_@00-00-01-000.wav")
    with wave.open(res_wav_m, "rb") as wf:
        dur_m = wf.getnframes() / float(wf.getframerate())
        assert 11.8 <= dur_m <= 12.2  # 1s..13s once, no duplicated overlap audio

    # Criterion 4: 2 gaps separated by 5s sub -> 2 blocks joined by 500ms pure silence (NO tick), V2 map
    out_two = str(tmp_path / "gap_two_blocks.wav")
    res_wav_2, res_map_2 = export_smart_gap_audio_and_map(
        mp4_25, [(1, 2, 2000, 5000), (2, 3, 10000, 14000)], out_two, audio_format="wav"
    )
    assert res_wav_2 == out_two
    assert res_map_2 == str(tmp_path / "gap_two_blocks_map.txt")
    map_2_txt = Path(res_map_2).read_text(encoding="utf-8")
    assert "# GAP MAP V2 | mode=continuous_context | context=1000ms | sep=500ms | tick=false | fade=0ms" in map_2_txt
    assert "[B01]" in map_2_txt and "[B02]" in map_2_txt
    assert "VIDEO_START: 00:00:01,000" in map_2_txt
    assert "VIDEO_END:   00:00:06,000" in map_2_txt
    assert "VIDEO_START: 00:00:09,000" in map_2_txt
    assert "VIDEO_END:   00:00:15,000" in map_2_txt
    assert "  - #1 -> #2 | 00:00:02,000 --> 00:00:05,000" in map_2_txt
    assert "  - #2 -> #3 | 00:00:10,000 --> 00:00:14,000" in map_2_txt
    with wave.open(res_wav_2, "rb") as wf:
        ch = wf.getnchannels()
        sr_out = wf.getframerate()
        nframes = wf.getnframes()
        dur_2 = nframes / float(sr_out)
        # B01 = 5.0s + 0.5s silence + B02 = 6.0s -> ~11.5s
        assert 11.3 <= dur_2 <= 11.7
        raw_out = wf.readframes(nframes)
    out_samples = array.array("h")
    out_samples.frombytes(raw_out)
    # Separator window [5.05s..5.45s] MUST be pure silence (0 amplitude, NO tick!)
    sep_win = out_samples[int(5.05 * sr_out * ch) : int(5.45 * sr_out * ch)]
    assert max(abs(v) for v in sep_win) == 0

    # Criterion 5: Overlapping input subtitles never yield negative or fake gaps
    overlapping = [
        (1, 1000, 5000, "a", []),
        (2, 3000, 4000, "b", []),
        (3, 4500, 6000, "c", []),
        (4, 8000, 9000, "d", []),
    ]
    spans = MainWindow._collect_inter_segment_gap_spans(overlapping)
    assert spans == [(3, 4, 6000, 8000)]
    assert all(end_ms > start_ms for _p, _n, start_ms, end_ms in spans)


# ============================================================================
# Merged from: tests/core/test_video_metadata.py
# ============================================================================
import sys
import types
import unittest
from unittest.mock import patch
_using_pyside_stub = False
try:
    import PySide6
except ModuleNotFoundError:
    _using_pyside_stub = True
    qt_core = types.ModuleType('PySide6.QtCore')
    qt_core.QThread = type('QThread', (), {})
    qt_core.Signal = lambda *args, **kwargs: None
    pyside = types.ModuleType('PySide6')
    pyside.QtCore = qt_core
    sys.modules['PySide6'] = pyside
    sys.modules['PySide6.QtCore'] = qt_core
from core.video_metadata import VideoMetadataExtractor
if _using_pyside_stub:
    sys.modules.pop('PySide6.QtCore', None)
    sys.modules.pop('PySide6', None)

class VideoMetadataExtractorTests(unittest.TestCase):

    @staticmethod
    def _probe_data(format_name):
        return {'format': {'format_name': format_name, 'duration': '60.0'}, 'streams': []}

    @patch('core.video_metadata.os.path.getsize', return_value=1024)
    def test_mp4_extension_selects_mp4_from_ffprobe_aliases(self, _getsize):
        metadata = VideoMetadataExtractor._parse_ffprobe_data('example.mp4', self._probe_data('mov,mp4,m4a,3gp,3g2,mj2'))
        self.assertEqual(metadata['format'], 'MP4')

    @patch('core.video_metadata.os.path.getsize', return_value=1024)
    def test_mov_extension_keeps_mov_from_ffprobe_aliases(self, _getsize):
        metadata = VideoMetadataExtractor._parse_ffprobe_data('example.mov', self._probe_data('mov,mp4,m4a,3gp,3g2,mj2'))
        self.assertEqual(metadata['format'], 'MOV')


# ============================================================================
# Merged from: tests/media_import/test_media_import_direct_http.py
# ============================================================================
import unittest
import tempfile
import errno
from unittest.mock import MagicMock, patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportStage
try:
    import urllib3.exceptions
    from core.media.direct_http_adapter import DirectHTTPAdapter
    from core.media.network_safety import SafeResolvedTarget
except (ModuleNotFoundError, ImportError):
    DirectHTTPAdapter = None
    SafeResolvedTarget = None

class TestDirectHTTPAdapter(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if DirectHTTPAdapter is None:
            raise unittest.SkipTest('SUT module core.media.direct_http_adapter not implemented')

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.safety_policy = MagicMock()
        self.adapter = DirectHTTPAdapter(self.safety_policy)
        self.mock_target = MagicMock(original_url='https://example.com/video.mp4', scheme='https', hostname='example.com', port=443, resolved_ips=('93.184.216.34',))

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_connects_to_pinned_ip_with_correct_host_header(self, mock_request):
        mock_response = MagicMock(status=200, headers={'Content-Length': '1024'})
        mock_response.stream.return_value = [b'data']
        mock_request.return_value = mock_response
        self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        args, kwargs = mock_request.call_args
        actual_url = args[1] if len(args) > 1 else kwargs.get('url')
        self.assertTrue(actual_url.startswith('https://93.184.216.34'))
        self.assertEqual(kwargs.get('headers', {}).get('Host'), 'example.com')
        server_hostname = kwargs.get('server_hostname') or kwargs.get('assert_hostname')
        self.assertIn(server_hostname, [None, self.mock_target.hostname])

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_manual_redirect_chain_is_revalidated_by_safety_policy(self, mock_request):
        redirect_response = MagicMock(status=302, headers={'Location': 'https://malicious.com/video.mp4'})
        self.safety_policy.validate_url.side_effect = MediaImportError(MediaImportErrorCode.UNSAFE_URL, 'Malicious redirect')
        mock_request.return_value = redirect_response
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)
        self.safety_policy.validate_url.assert_called_once_with('https://malicious.com/video.mp4')

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_emits_indeterminate_progress_if_content_length_is_missing(self, mock_request):
        mock_response = MagicMock(status=200, headers={})
        mock_response.stream.return_value = [b'chunk1', b'chunk2']
        mock_request.return_value = mock_response
        progress_calls = []
        self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4', progress_callback=progress_calls.append)
        last_progress = progress_calls[-1]
        self.assertEqual(last_progress.stage, MediaImportStage.DOWNLOADING)
        self.assertIsNone(last_progress.total_bytes)
        self.assertIsNone(last_progress.percent)
        self.assertEqual(last_progress.downloaded_bytes, 12)

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_respects_cancellation_flag(self, mock_request):
        mock_response = MagicMock(status=200, headers={'Content-Length': '1024'})
        mock_response.stream.return_value = [b'chunk1', b'chunk2', b'chunk3']
        mock_request.return_value = mock_response
        cancel_flag = MagicMock()
        cancel_flag.is_set.side_effect = [False, True, True]
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4', cancel_flag=cancel_flag)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.DOWNLOAD_CANCELLED)

    @patch('core.media.direct_http_adapter.urllib3.PoolManager')
    def test_connects_with_pinned_ip_host_header_and_tls_sni(self, mock_pool_cls):
        mock_pool = MagicMock()
        mock_response = MagicMock(status=200, headers={'Content-Length': '1024'})
        mock_response.stream.return_value = [b'data']
        mock_pool.request.return_value = mock_response
        mock_pool_cls.return_value = mock_pool
        self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        pool_kwargs = mock_pool_cls.call_args.kwargs
        self.assertEqual(pool_kwargs['server_hostname'], 'example.com')
        self.assertEqual(pool_kwargs['assert_hostname'], 'example.com')
        args, kwargs = mock_pool.request.call_args
        actual_url = args[1] if len(args) > 1 else kwargs['url']
        self.assertTrue(actual_url.startswith('https://93.184.216.34'))
        self.assertEqual(kwargs['headers']['Host'], 'example.com')

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_maps_timeout_to_domain_error(self, mock_request):
        mock_request.side_effect = urllib3.exceptions.ConnectTimeoutError()
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.TIMEOUT)
        self.assertEqual(ctx.exception.details['exception_type'], 'ConnectTimeoutError')

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    def test_does_not_leak_url_secrets_in_error(self, mock_request):

        class LeakyException(Exception):

            def __str__(self):
                return 'Failed connection to https://example.com?token=super_secret'
        mock_request.side_effect = LeakyException()
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NETWORK_ERROR)
        self.assertNotIn('super_secret', str(ctx.exception))
        self.assertNotIn('super_secret', str(ctx.exception.details))

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    @patch('builtins.open')
    def test_maps_enospc_to_disk_full(self, mock_open, mock_request):
        mock_response = MagicMock(status=200, headers={'Content-Length': '1024'})
        mock_response.stream.return_value = [b'chunk1']
        mock_request.return_value = mock_response
        mock_file = MagicMock()
        mock_file.write.side_effect = OSError(errno.ENOSPC, 'No space left')
        mock_open.return_value.__enter__.return_value = mock_file
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.DISK_FULL)
        self.assertEqual(ctx.exception.details['exception_type'], 'OSError')

    @patch('core.media.direct_http_adapter.urllib3.PoolManager.request')
    @patch('builtins.open')
    def test_maps_eacces_to_permission_denied(self, mock_open, mock_request):
        mock_response = MagicMock(status=200, headers={'Content-Length': '1024'})
        mock_request.return_value = mock_response
        mock_open.side_effect = OSError(errno.EACCES, 'Permission denied')
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, self.temp_dir.name + '/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.PERMISSION_DENIED)
        self.assertEqual(ctx.exception.details['exception_type'], 'OSError')


# ============================================================================
# Merged from: tests/media_import/test_media_import_network_safety.py
# ============================================================================
import socket
import unittest
from unittest.mock import patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.network_safety import NetworkSafetyPolicy, SafeResolvedTarget
from core.media.url_classifier import MediaURLType, URLClassifier

class TestNetworkSafetyPolicy(unittest.TestCase):

    def setUp(self):
        self.policy = NetworkSafetyPolicy()

    def test_rejects_disallowed_schemes(self):
        blocked_urls = ['file:///etc/passwd', 'ftp://example.com/video.mp4', 'smb://server/share/file.mp4', 'data:text/plain;base64,SGVsbG8=', 'javascript:alert(1)']
        for url in blocked_urls:
            with self.subTest(url=url):
                with self.assertRaises(MediaImportError) as ctx:
                    self.policy.validate_url(url)
                self.assertIn(ctx.exception.code, [MediaImportErrorCode.UNSAFE_URL, MediaImportErrorCode.INVALID_URL])

    def test_rejects_missing_or_invalid_host(self):
        for url in ['http://', 'https:///video.mp4', 'not_a_url', 'http://example.com:99999/', 'http://8.8.8.8:0/']:
            with self.subTest(url=url):
                with self.assertRaises(MediaImportError) as ctx:
                    self.policy.validate_url(url)
                self.assertEqual(ctx.exception.code, MediaImportErrorCode.INVALID_URL)

    def test_preserves_valid_explicit_port(self):
        target = self.policy.validate_url('https://8.8.8.8:8443/media.mp4')
        self.assertEqual(target.port, 8443)

    def test_pinned_target_representation_does_not_expose_query_or_fragment(self):
        target = SafeResolvedTarget(original_url='https://example.com/media.mp4?token=SECRET#private', scheme='https', hostname='example.com', port=443, resolved_ips=('93.184.216.34',))
        self.assertNotIn('SECRET', repr(target))
        self.assertNotIn('private', str(target))

    def test_rejects_embedded_credentials(self):
        url = 'https://user:password@example.com/video.mp4'
        with self.assertRaises(MediaImportError) as ctx:
            self.policy.validate_url(url)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

    def test_rejects_private_and_reserved_ips(self):
        dangerous_ips = ['127.0.0.1', '10.0.0.1', '172.16.0.1', '192.168.1.1', '169.254.169.254', '224.0.0.1', '0.0.0.0', '100.64.0.1']
        for ip in dangerous_ips:
            with self.subTest(ip=ip):
                with self.assertRaises(MediaImportError) as ctx:
                    self.policy.validate_url(f'http://{ip}/stream.mp4')
                self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

    def test_rejects_ipv4_mapped_ipv6(self):
        mapped_ips = ['[::ffff:127.0.0.1]', '[::ffff:192.168.1.1]']
        for ip in mapped_ips:
            with self.subTest(ip=ip):
                with self.assertRaises(MediaImportError) as ctx:
                    self.policy.validate_url(f'http://{ip}/stream.mp4')
                self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

    def test_rejects_other_non_public_ipv4_and_ipv6_ranges(self):
        dangerous_hosts = ['240.0.0.1', '[::1]', '[::]', '[fe80::1]', '[fc00::1]', '[ff02::1]', '[::ffff:169.254.169.254]']
        for host in dangerous_hosts:
            with self.subTest(host=host):
                with self.assertRaises(MediaImportError) as ctx:
                    self.policy.validate_url(f'https://{host}/stream.mp4')
                self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

    @patch('socket.getaddrinfo')
    def test_rejects_mixed_dns_resolution(self, mock_getaddrinfo):
        mock_getaddrinfo.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443)), (socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('fc00::1', 443, 0, 0))]
        with self.assertRaises(MediaImportError) as ctx:
            self.policy.validate_url('https://mixed.attacker.com/video.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

    @patch('socket.getaddrinfo', side_effect=UnicodeError('label empty or too long'))
    def test_maps_malformed_dns_hostname_to_invalid_url(self, _mock_getaddrinfo):
        with self.assertRaises(MediaImportError) as ctx:
            self.policy.validate_url(f"https://{'a' * 64}.com/video.mp4")
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.INVALID_URL)

    @patch('socket.getaddrinfo')
    def test_accepts_valid_domain_and_returns_pinned_target(self, mock_getaddrinfo):
        mock_getaddrinfo.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443)), (socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('2606:2800:220:1:248:1893:25c8:1946', 443, 0, 0))]
        target = self.policy.validate_url('https://example.com/media.mp4')
        self.assertIsInstance(target, SafeResolvedTarget)
        self.assertEqual(target.original_url, 'https://example.com/media.mp4')
        self.assertEqual(target.scheme, 'https')
        self.assertEqual(target.hostname, 'example.com')
        self.assertEqual(target.port, 443)
        self.assertEqual(target.resolved_ips, ('93.184.216.34', '2606:2800:220:1:248:1893:25c8:1946'))

    @patch('socket.getaddrinfo')
    def test_redirect_revalidates_dns_and_rejects_private_target(self, mock_getaddrinfo):
        mock_getaddrinfo.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('169.254.169.254', 443))]
        with self.assertRaises(MediaImportError) as ctx:
            self.policy.validate_redirect('https://metadata.attacker/redirected.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

class TestURLClassifier(unittest.TestCase):

    def setUp(self):
        self.classifier = URLClassifier()

    def test_recognizes_direct_media_with_encoded_path_and_query(self):
        direct_urls = ['https://site/video.mp4', 'https://site/path/file%20name.MP4?token=123#frag', 'http://site/audio.m4a', 'https://site/movie.webm', 'https://site/movie.mkv', 'https://site/movie.mov', 'https://site/movie.m4v', 'https://site/audio.mp3', 'https://site/audio.wav', 'https://site/audio.opus']
        for url in direct_urls:
            with self.subTest(url=url):
                self.assertEqual(self.classifier.classify(url), MediaURLType.DIRECT_MEDIA)

    def test_leaves_webpages_as_non_direct(self):
        web_urls = ['https://youtube.com/watch?v=dQw4w9WgXcQ', 'https://site/watch?id=file.mp4', 'https://site/article/', 'http://[::1']
        for url in web_urls:
            with self.subTest(url=url):
                self.assertEqual(self.classifier.classify(url), MediaURLType.PAGE_OR_EXTRACTOR)

    def test_recognizes_audio_and_video_content_type_hints(self):
        self.assertTrue(self.classifier.is_obvious_direct_media('https://site/download', 'video/mp4; charset=binary'))
        self.assertTrue(self.classifier.is_obvious_direct_media('https://site/download', 'audio/mpeg'))
        self.assertFalse(self.classifier.is_obvious_direct_media('https://site/article', 'text/html'))


# ============================================================================
# Merged from: tests/media_import/test_media_import_pipeline.py
# ============================================================================
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportProgress, MediaImportResult, MediaImportStage
from core.media.url_classifier import MediaURLType
try:
    from core.media.media_import_service import MediaImportService
    from core.media.media_probe import MediaProbe, ProbeResult
except (ModuleNotFoundError, ImportError):
    MediaImportService = None
    MediaProbe = None
    ProbeResult = None

class TestMediaProbe(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MediaProbe is None:
            raise unittest.SkipTest('SUT MediaProbe not implemented')

    def setUp(self):
        self.probe = MediaProbe()
        self.temp_file = Path(tempfile.mktemp(suffix='.mp4'))
        self.temp_file.write_bytes(b'dummy')

    def tearDown(self):
        self.temp_file.unlink(missing_ok=True)

    @patch('subprocess.run')
    def test_probe_accepts_valid_video_stream(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout='{"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080}, {"codec_type": "audio", "codec_name": "aac"}], "format": {"duration": "120.5"}}')
        result = self.probe.probe(self.temp_file)
        self.assertIsInstance(result, ProbeResult)
        self.assertTrue(result.has_video)
        self.assertEqual(result.video_codec, 'h264')
        self.assertEqual(result.duration, 120.5)

    @patch('subprocess.run')
    def test_probe_rejects_audio_only_stream(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout='{"streams": [{"codec_type": "audio", "codec_name": "aac"}], "format": {"duration": "60.0"}}')
        with self.assertRaises(MediaImportError) as ctx:
            self.probe.probe(self.temp_file)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NO_VIDEO_STREAM)

    @patch('subprocess.run')
    def test_probe_rejects_corrupted_or_non_media(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1, stderr='Invalid data found when processing input')
        with self.assertRaises(MediaImportError) as ctx:
            self.probe.probe(self.temp_file)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.INVALID_MEDIA)

    @patch('subprocess.run')
    def test_probe_maps_format_to_safe_extension(self, mock_run):
        cases = [('mov,mp4,m4a,3gp,3g2,mj2', '.mp4'), ('matroska,webm', '.mkv'), ('avi', '.avi'), ('mpegts', '.ts'), ('mpeg', '.mpg'), ('unknown_format', '.mp4')]
        for fmt, expected_ext in cases:
            with self.subTest(fmt=fmt):
                mock_run.return_value = MagicMock(returncode=0, stdout=f'{{"streams": [{{"codec_type": "video", "codec_name": "h264"}}], "format": {{"duration": "10.0", "format_name": "{fmt}"}}}}')
                result = self.probe.probe(self.temp_file)
                self.assertEqual(result.container, fmt)
                self.assertEqual(result.extension, expected_ext)

    @patch('subprocess.run')
    def test_probe_enforces_shell_false(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout='{"streams": [{"codec_type": "video", "codec_name": "h264"}], "format": {"duration": "10.0", "format_name": "mp4"}}')
        self.probe.probe(self.temp_file)
        self.assertFalse(mock_run.call_args.kwargs['shell'])

class TestMediaImportService(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MediaImportService is None:
            raise unittest.SkipTest('SUT MediaImportService not implemented')

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.media_imports_dir = Path(self.temp_dir) / 'media_imports'
        self.media_imports_dir.mkdir(parents=True, exist_ok=True)
        self.safety_policy = MagicMock()
        self.url_classifier = MagicMock()
        self.direct_adapter = MagicMock()
        self.ytdlp_adapter = MagicMock()
        self.media_probe = MagicMock()
        self.service = MediaImportService(safety_policy=self.safety_policy, url_classifier=self.url_classifier, direct_adapter=self.direct_adapter, ytdlp_adapter=self.ytdlp_adapter, media_probe=self.media_probe, storage_root=self.media_imports_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_pipeline_emits_stages_in_order_and_atomic_finalizes(self):
        url = 'https://example.com/video.mp4'
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        target = MagicMock(original_url=url, hostname='example.com', resolved_ips=('93.184.216.34',))
        self.safety_policy.validate_url.return_value = target

        def fake_download(_target, dest_path, progress_callback=None, cancel_flag=None):
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'dummy_video_payload')
            return MediaImportResult(str(dest), url, 'video.mp4', 19, 'video/mp4', {})
        self.direct_adapter.download.side_effect = fake_download
        self.media_probe.probe.return_value = ProbeResult(True, 'h264', 10.0, 1920, 1080)
        stages_emitted = []

        def progress_cb(progress):
            if not stages_emitted or stages_emitted[-1] != progress.stage:
                stages_emitted.append(progress.stage)
        result = self.service.import_from_url(url, progress_callback=progress_cb)
        self.assertEqual(stages_emitted, [MediaImportStage.RESOLVING, MediaImportStage.DOWNLOADING, MediaImportStage.VALIDATING, MediaImportStage.FINALIZING])
        final_file = Path(result.local_path)
        self.assertTrue(final_file.exists())
        self.assertEqual(final_file.name, 'source.mp4')
        self.assertNotIn('.staging', final_file.parts)
        self.assertFalse((final_file.parent / '.staging').exists())

    def test_pipeline_cleans_up_staging_on_probe_failure(self):
        url = 'https://example.com/audio.mp3'
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url=url, resolved_ips=('93.184.216.34',))

        def fake_download(_target, dest_path, progress_callback=None, cancel_flag=None):
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'dummy_audio_payload')
            return MediaImportResult(str(dest), url, 'audio.mp3', 19, 'audio/mp3', {})
        self.direct_adapter.download.side_effect = fake_download
        self.media_probe.probe.side_effect = MediaImportError(MediaImportErrorCode.NO_VIDEO_STREAM, 'Audio-only streams not supported')
        with self.assertRaises(MediaImportError) as ctx:
            self.service.import_from_url(url)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NO_VIDEO_STREAM)
        self.assertEqual(len(list(self.media_imports_dir.iterdir())), 0)

    def test_pipeline_routes_webpage_to_ytdlp_adapter(self):
        url = 'https://youtube.com/watch?v=123'
        self.url_classifier.classify.return_value = MediaURLType.PAGE_OR_EXTRACTOR
        self.safety_policy.validate_url.return_value = MagicMock(original_url=url, resolved_ips=('93.184.216.34',))

        def fake_download(_target, dest_path, progress_callback=None, cancel_flag=None):
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'dummy_ytdlp_payload')
            return MediaImportResult(str(dest), url, 'watch.mp4', 19, 'mp4', {})
        self.ytdlp_adapter.download.side_effect = fake_download
        self.media_probe.probe.return_value = ProbeResult(True, 'vp9', 50.0, 1280, 720)
        self.service.import_from_url(url)
        self.ytdlp_adapter.download.assert_called_once()
        self.direct_adapter.download.assert_not_called()

    def _mock_success_download(self, adapter):

        def download(_target, dest_path, _callback, _cancel_flag):
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'data')
            return MediaImportResult(str(dest), 'url', 'test.mp4', 4, 'video/mp4', {})
        adapter.download.side_effect = download

    def test_direct_invalid_media_falls_back_to_ytdlp(self):
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self._mock_success_download(self.direct_adapter)
        self._mock_success_download(self.ytdlp_adapter)
        self.media_probe.probe.side_effect = [MediaImportError(MediaImportErrorCode.INVALID_MEDIA, 'HTML payload'), ProbeResult(True, 'h264', 10.0, 1920, 1080)]
        self.service.import_from_url('https://url')
        self.direct_adapter.download.assert_called_once()
        self.ytdlp_adapter.download.assert_called_once()

    def test_direct_network_error_does_not_fall_back(self):
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self.direct_adapter.download.side_effect = MediaImportError(MediaImportErrorCode.NETWORK_ERROR, '')
        with self.assertRaises(MediaImportError) as ctx:
            self.service.import_from_url('https://url')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NETWORK_ERROR)
        self.ytdlp_adapter.download.assert_not_called()

    def test_webpage_unsupported_falls_back_to_direct(self):
        self.url_classifier.classify.return_value = MediaURLType.PAGE_OR_EXTRACTOR
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self.ytdlp_adapter.download.side_effect = MediaImportError(MediaImportErrorCode.UNSUPPORTED_URL, '')
        self._mock_success_download(self.direct_adapter)
        self.media_probe.probe.return_value = ProbeResult(True, 'h264', 10.0, 1920, 1080)
        self.service.import_from_url('https://url')
        self.ytdlp_adapter.download.assert_called_once()
        self.direct_adapter.download.assert_called_once()

    def test_direct_audio_only_does_not_fall_back(self):
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self._mock_success_download(self.direct_adapter)
        self.media_probe.probe.side_effect = MediaImportError(MediaImportErrorCode.NO_VIDEO_STREAM, '')
        with self.assertRaises(MediaImportError) as ctx:
            self.service.import_from_url('https://url')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NO_VIDEO_STREAM)
        self.ytdlp_adapter.download.assert_not_called()

    @patch('os.replace')
    def test_finalize_failure_is_mapped_and_cleaned(self, mock_replace):
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self._mock_success_download(self.direct_adapter)
        self.media_probe.probe.return_value = ProbeResult(True, 'h264', 10.0, 1920, 1080)
        mock_replace.side_effect = OSError('Access Denied')
        with self.assertRaises(MediaImportError) as ctx:
            self.service.import_from_url('https://url')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.FINALIZE_FAILED)
        self.assertEqual(len(list(self.media_imports_dir.iterdir())), 0)

    def test_custom_destination_does_not_use_queue_storage(self):
        project_media = Path(self.temp_dir) / 'Demo.ai-subtitle' / 'media'
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://example.com/video.mp4', resolved_ips=('1.1.1.1',))
        self._mock_success_download(self.direct_adapter)
        self.media_probe.probe.return_value = ProbeResult(True, 'h264', 10.0, 1920, 1080)
        result = self.service.import_from_url('https://example.com/video.mp4', destination_dir=project_media)
        self.assertEqual(Path(result.local_path).parent.resolve(), project_media.resolve())
        self.assertNotIn(self.media_imports_dir.resolve(), Path(result.local_path).resolve().parents)

    def test_custom_destination_refuses_existing_canonical_source(self):
        project_media = Path(self.temp_dir) / 'Demo.ai-subtitle' / 'media'
        project_media.mkdir(parents=True)
        existing = project_media / 'source.mp4'
        existing.write_bytes(b'existing-project-source')
        self.url_classifier.classify.return_value = MediaURLType.DIRECT_MEDIA
        self.safety_policy.validate_url.return_value = MagicMock(original_url='https://example.com/video.mp4', resolved_ips=('1.1.1.1',))
        self._mock_success_download(self.direct_adapter)
        self.media_probe.probe.return_value = ProbeResult(True, 'h264', 10.0, 1920, 1080)
        with self.assertRaises(MediaImportError) as ctx:
            self.service.import_from_url('https://example.com/video.mp4', destination_dir=project_media)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.FINALIZE_FAILED)
        self.assertEqual(existing.read_bytes(), b'existing-project-source')

    def test_webpage_auth_drm_network_no_fallback(self):
        self.url_classifier.classify.return_value = MediaURLType.PAGE_OR_EXTRACTOR
        target = MagicMock(original_url='https://url', resolved_ips=('1.1.1.1',))
        self.safety_policy.validate_url.return_value = target
        for error_code in (MediaImportErrorCode.AUTH_REQUIRED, MediaImportErrorCode.DRM_OR_PROTECTED, MediaImportErrorCode.TIMEOUT, MediaImportErrorCode.NETWORK_ERROR):
            with self.subTest(error_code=error_code):
                self.ytdlp_adapter.reset_mock()
                self.direct_adapter.reset_mock()
                self.ytdlp_adapter.download.side_effect = MediaImportError(error_code, '')
                with self.assertRaises(MediaImportError) as ctx:
                    self.service.import_from_url('https://url')
                self.assertEqual(ctx.exception.code, error_code)
                self.ytdlp_adapter.download.assert_called_once()
                self.direct_adapter.download.assert_not_called()


# ============================================================================
# Merged from: tests/media_import/test_media_import_security.py
# ============================================================================
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
try:
    import yt_dlp
except ImportError:

    class DownloadError(Exception):
        pass
    yt_dlp = MagicMock()
    yt_dlp.utils = SimpleNamespace(DownloadError=DownloadError)
    sys.modules['yt_dlp'] = yt_dlp
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.network_safety import NetworkSafetyPolicy, SafeResolvedTarget, SafeSocketContext
from core.media.yt_dlp_adapter import YtDlpAdapter
try:
    from core.media.source_guard import SourceGuard
except (ImportError, ModuleNotFoundError, OSError):
    SourceGuard = None

class TestYtDlpSSRFClosure(unittest.TestCase):

    def setUp(self):
        self.safety_policy = NetworkSafetyPolicy()
        self.adapter = YtDlpAdapter(safety_policy=self.safety_policy)
        self.target = SafeResolvedTarget(original_url='https://public-video.example.com/watch?v=test', scheme='https', hostname='public-video.example.com', port=443, resolved_ips=('93.184.216.34',))

    @patch('yt_dlp.YoutubeDL')
    def test_tc131_ytdlp_blocks_rebinding_or_nested_internal_ip(self, mock_ydl_cls):
        dest = tempfile.mktemp(suffix='.mp4')
        mock_ydl = MagicMock()

        def fake_extract(url, download=True):
            import socket
            socket.getaddrinfo('evil-redirect.example.com', 443)
            return {'filepath': dest}
        mock_ydl.extract_info.side_effect = fake_extract
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with patch('socket.getaddrinfo') as mock_gai:
            import socket
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('169.254.169.254', 443))]
            with self.assertRaises(MediaImportError) as ctx:
                self.adapter.download(self.target, dest)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)
        self.assertIn('blocked', str(ctx.exception).lower())

    @patch('yt_dlp.YoutubeDL')
    def test_ytdlp_adapter_forces_direct_connection(self, mock_ydl_cls):
        dest = Path(tempfile.mktemp(suffix='.mp4'))
        dest.write_bytes(b'data')
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {'filepath': str(dest), 'ext': 'mp4', 'extractor': 'test'}
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        try:
            self.adapter.download(self.target, dest)
            opts = mock_ydl_cls.call_args.kwargs['params']
            self.assertEqual(opts.get('proxy'), '')
            self.assertTrue(opts.get('hls_prefer_native'))
        finally:
            dest.unlink(missing_ok=True)

    @patch('yt_dlp.YoutubeDL')
    def test_ytdlp_adapter_maps_wrapped_blocked_gaierror(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.side_effect = yt_dlp.utils.DownloadError('ERROR: Unable to download API page: <urlopen error [Errno -2] Blocked connection to unsafe IP: 169.254.169.254>')
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.target, tempfile.mktemp(suffix='.mp4'))
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.UNSAFE_URL)

class TestSourceGuard(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source_file = self.root / 'source.mp4'
        self.source_file.write_bytes(b'media-content')
        self.guard = SourceGuard()

    def test_source_guard_verifies_path_confinement_and_integrity(self):
        allowed_root = self.root / 'bundle'
        valid_path = allowed_root / 'media' / 'source.mp4'
        valid_path.parent.mkdir(parents=True, exist_ok=True)
        valid_path.write_bytes(b'data')
        self.assertTrue(self.guard.is_confined(valid_path, allowed_root))
        traversal_path = allowed_root / '..' / 'outside.mp4'
        self.assertFalse(self.guard.is_confined(traversal_path, allowed_root))
        self.assertTrue(self.guard.verify_integrity(valid_path))

class TestNetworkSafetyConcurrencyAndGuard(unittest.TestCase):

    def test_safe_socket_context_guards_child_threads_globally(self):
        policy = NetworkSafetyPolicy()
        with patch('socket.getaddrinfo') as mock_gai:
            mock_gai.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.168.1.100', 443))]
            with SafeSocketContext(policy):
                result_error = []

                def child_task():
                    try:
                        socket.getaddrinfo('evil-redirect.com', 443)
                    except Exception as exc:
                        result_error.append(exc)
                thread = threading.Thread(target=child_task)
                thread.start()
                thread.join()
        self.assertEqual(len(result_error), 1)
        self.assertIsInstance(result_error[0], socket.gaierror)


# ============================================================================
# Merged from: tests/media_import/test_media_import_service.py
# ============================================================================
import dataclasses
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportProgress, MediaImportResult, MediaImportStage
from core.runtime.runtime_paths import RuntimePaths

class TestMediaImportContracts(unittest.TestCase):

    def test_media_import_stage_contract(self):
        self.assertEqual({stage.value for stage in MediaImportStage}, {'RESOLVING', 'DOWNLOADING', 'VALIDATING', 'FINALIZING'})

    def test_progress_supports_indeterminate_download(self):
        progress = MediaImportProgress(stage=MediaImportStage.DOWNLOADING)
        self.assertEqual(progress.downloaded_bytes, 0)
        self.assertIsNone(progress.total_bytes)
        self.assertIsNone(progress.percent)
        self.assertIsNone(progress.speed_bytes_per_sec)
        self.assertIsNone(progress.eta_seconds)

    def test_error_taxonomy_contains_required_codes(self):
        required_codes = {'INVALID_URL', 'UNSAFE_URL', 'UNSUPPORTED_URL', 'NETWORK_ERROR', 'TIMEOUT', 'HTTP_ERROR', 'AUTH_REQUIRED', 'DRM_OR_PROTECTED', 'MEDIA_NOT_FOUND', 'INVALID_MEDIA', 'NO_VIDEO_STREAM', 'DISK_FULL', 'PERMISSION_DENIED', 'DOWNLOAD_CANCELLED', 'FINALIZE_FAILED', 'UNKNOWN'}
        enum_codes = {item.value for item in MediaImportErrorCode}
        self.assertTrue(required_codes.issubset(enum_codes))
        err = MediaImportError(MediaImportErrorCode.UNSAFE_URL, 'Access to private IP blocked', details={'ip': '127.0.0.1'})
        self.assertIsInstance(err, Exception)
        self.assertEqual(err.code, MediaImportErrorCode.UNSAFE_URL)
        self.assertEqual(str(err), 'Access to private IP blocked')
        self.assertEqual(err.details, {'ip': '127.0.0.1'})

    def test_models_are_frozen(self):
        progress = MediaImportProgress(MediaImportStage.DOWNLOADING, 1024, 2048, 50.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            progress.downloaded_bytes = 2048
        result = MediaImportResult('/path/to/media.mp4', 'https://example.com/video.mp4', 'media.mp4', 2048, 'video/mp4', {'duration': 12.5})
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.size_bytes = 4096

    def test_media_imports_dir_is_app_owned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            with patch.dict(os.environ, {'LOCALAPPDATA': str(temp_root)}):
                import_dir = RuntimePaths.get_media_imports_dir()
                self.assertEqual(import_dir, RuntimePaths.get_user_data_dir() / 'media_imports')
                self.assertTrue(str(import_dir).startswith(str(temp_root)))

    def test_ensure_user_data_dirs_does_not_create_media_imports_dir(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict(os.environ, {'LOCALAPPDATA': str(Path(temp_dir))}):
                import_dir = RuntimePaths.get_media_imports_dir()
                self.assertFalse(import_dir.exists())
                RuntimePaths.ensure_user_data_dirs()
                self.assertFalse(import_dir.exists())


# ============================================================================
# Merged from: tests/media_import/test_media_import_ui.py
# ============================================================================
import sys
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication
from core.media.media_import_models import MediaImportProgress, MediaImportStage
try:
    from ui.dialogs.media_import_dialog import MediaImportDialog, MediaImportDialogState
except (ModuleNotFoundError, ImportError):
    MediaImportDialog = None
    MediaImportDialogState = None

class TestMediaImportUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MediaImportDialog is None:
            raise unittest.SkipTest('SUT UI/Worker not implemented')
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.mock_service = MagicMock()
        self.dialog = MediaImportDialog(self.mock_service, mode='queue')

    def test_full_transition_and_worker_success(self):
        self.assertEqual(self.dialog.current_state, MediaImportDialogState.IDLE)
        self.dialog.url_input.setText('https://example.com/video')
        with patch('ui.dialogs.media_import_dialog.MediaImportWorker') as worker_cls:
            worker = MagicMock()
            worker_cls.return_value = worker
            self.dialog.import_btn.click()
            self.assertEqual(self.dialog.current_state, MediaImportDialogState.RESOLVING)
            worker.start.assert_called_once()
            self.dialog._on_progress(MediaImportProgress(MediaImportStage.DOWNLOADING, percent=50.0))
            self.assertEqual(self.dialog.current_state, MediaImportDialogState.DOWNLOADING)
            self.dialog._on_progress(MediaImportProgress(MediaImportStage.RESOLVING))
            self.assertEqual(self.dialog.current_state, MediaImportDialogState.DOWNLOADING)
            result = MagicMock()
            self.dialog._on_succeeded(result)
            self.assertIs(self.dialog.result, result)

    def test_dialog_uses_dark_theme_stylesheet(self):
        self.assertIn('QDialog', self.dialog.styleSheet())
        self.assertIn('QPushButton', self.dialog.styleSheet())

    def test_indeterminate_progress_sets_range_zero(self):
        self.dialog._set_state(MediaImportDialogState.DOWNLOADING)
        self.dialog._on_progress(MediaImportProgress(MediaImportStage.DOWNLOADING, downloaded_bytes=1024))
        self.assertEqual(self.dialog.progress_bar.minimum(), 0)
        self.assertEqual(self.dialog.progress_bar.maximum(), 0)

    def test_close_running_dialog_cancels_and_waits(self):
        self.dialog.url_input.setText('https://test')
        with patch('ui.dialogs.media_import_dialog.MediaImportWorker') as worker_cls:
            worker = MagicMock()
            worker_cls.return_value = worker
            self.dialog.import_btn.click()
            event = MagicMock()
            self.dialog.closeEvent(event)
            event.ignore.assert_called_once()
            self.assertEqual(self.dialog.current_state, MediaImportDialogState.CANCELLING)
            self.assertTrue(self.dialog._close_pending)
            worker.cancel.assert_called_once()
            with patch.object(self.dialog, 'reject') as reject:
                self.dialog._on_cancelled()
                self.assertEqual(self.dialog.current_state, MediaImportDialogState.CANCELLED)
                reject.assert_not_called()
                self.dialog._on_worker_thread_finished()
                reject.assert_called_once()


# ============================================================================
# Merged from: tests/media_import/test_media_import_worker.py
# ============================================================================
import sys
import threading
import unittest
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportProgress, MediaImportResult, MediaImportStage
try:
    from core.media.media_import_worker import MediaImportWorker
except (ModuleNotFoundError, ImportError):
    MediaImportWorker = None

class TestMediaImportWorker(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MediaImportWorker is None:
            raise unittest.SkipTest('SUT MediaImportWorker not implemented')
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.mock_service = MagicMock()
        self.url = 'https://example.com/video.mp4'
        self.worker = MediaImportWorker(self.mock_service, self.url)

    def test_worker_emits_finished_signal_on_success(self):
        expected_result = MediaImportResult(local_path='/tmp/source.mp4', original_url=self.url, filename='source.mp4', size_bytes=1024, media_type='video/mp4', metadata={})
        self.mock_service.import_from_url.return_value = expected_result
        emitted_results = []
        self.worker.succeeded.connect(emitted_results.append)
        self.worker.run()
        self.assertEqual(emitted_results, [expected_result])
        self.mock_service.import_from_url.assert_called_once()

    def test_worker_emits_error_signal_on_failure(self):
        expected_error = MediaImportError(MediaImportErrorCode.UNSUPPORTED_URL, 'Cannot extract media')
        self.mock_service.import_from_url.side_effect = expected_error
        emitted_errors = []
        self.worker.failed.connect(emitted_errors.append)
        self.worker.run()
        self.assertEqual(len(emitted_errors), 1)
        self.assertEqual(emitted_errors[0].code, MediaImportErrorCode.UNSUPPORTED_URL)

    def test_worker_routes_progress_callback_to_signal(self):

        def fake_import(url, progress_callback, cancel_flag):
            progress_callback(MediaImportProgress(stage=MediaImportStage.RESOLVING))
            progress_callback(MediaImportProgress(stage=MediaImportStage.DOWNLOADING))
            return MagicMock()
        self.mock_service.import_from_url.side_effect = fake_import
        emitted_progress = []
        self.worker.progress_changed.connect(emitted_progress.append)
        self.worker.run()
        self.assertEqual([progress.stage for progress in emitted_progress], [MediaImportStage.RESOLVING, MediaImportStage.DOWNLOADING])

    def test_worker_cancel_method_sets_threading_event(self):
        self.assertIsInstance(self.worker.cancel_flag, threading.Event)
        self.assertFalse(self.worker.cancel_flag.is_set())
        self.worker.cancel()
        self.assertTrue(self.worker.cancel_flag.is_set())
        self.mock_service.import_from_url.return_value = MagicMock()
        self.worker.run()
        self.assertEqual(self.mock_service.import_from_url.call_args.kwargs['cancel_flag'], self.worker.cancel_flag)

    def test_worker_cancelled_emits_cancelled_not_failed(self):
        self.mock_service.import_from_url.side_effect = MediaImportError(MediaImportErrorCode.DOWNLOAD_CANCELLED, 'Cancelled')
        emitted_errors = []
        emitted_cancels = []
        self.worker.failed.connect(emitted_errors.append)
        self.worker.cancelled.connect(lambda: emitted_cancels.append(True))
        self.worker.run()
        self.assertEqual(emitted_errors, [])
        self.assertEqual(emitted_cancels, [True])

    def test_worker_forwards_destination_dir(self):
        destination = '/tmp/Demo.ai-subtitle/media'
        self.mock_service.import_from_url.return_value = MagicMock()
        worker = MediaImportWorker(self.mock_service, self.url, destination_dir=destination)
        worker.run()
        self.assertEqual(self.mock_service.import_from_url.call_args.kwargs['destination_dir'], destination)


# ============================================================================
# Merged from: tests/media_import/test_media_import_yt_dlp.py
# ============================================================================
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportProgress, MediaImportStage
if 'yt_dlp' not in sys.modules:
    fake_yt_dlp = ModuleType('yt_dlp')
    fake_utils = ModuleType('yt_dlp.utils')

    class FakeDownloadError(Exception):
        pass
    fake_utils.DownloadError = FakeDownloadError
    fake_yt_dlp.utils = fake_utils
    fake_yt_dlp.YoutubeDL = MagicMock()
    sys.modules['yt_dlp'] = fake_yt_dlp
    sys.modules['yt_dlp.utils'] = fake_utils
import yt_dlp
from core.media.yt_dlp_adapter import YtDlpAdapter

class TestYtDlpAdapter(unittest.TestCase):

    def setUp(self):
        self.adapter = YtDlpAdapter()
        self.mock_target = MagicMock(original_url='https://youtube.com/watch?v=123', resolved_ips=('93.184.216.34',), hostname='youtube.com')

    @patch('core.media.yt_dlp_adapter.yt_dlp.YoutubeDL')
    def test_maps_authentication_errors(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.side_effect = yt_dlp.utils.DownloadError('Sign in to confirm you’re not a bot')
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, '/tmp/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.AUTH_REQUIRED)

    @patch('core.media.yt_dlp_adapter.yt_dlp.YoutubeDL')
    def test_maps_drm_and_unsupported_errors(self, mock_ydl_cls):
        error_cases = [('This video is DRM protected', MediaImportErrorCode.DRM_OR_PROTECTED), ('Unsupported URL: https://example.com', MediaImportErrorCode.UNSUPPORTED_URL), ('No video formats found', MediaImportErrorCode.NO_VIDEO_STREAM), ('urlopen error timed out', MediaImportErrorCode.TIMEOUT), ('Connection refused', MediaImportErrorCode.NETWORK_ERROR)]
        for error_msg, expected_code in error_cases:
            with self.subTest(error_msg=error_msg):
                mock_ydl = MagicMock()
                mock_ydl.extract_info.side_effect = yt_dlp.utils.DownloadError(error_msg)
                mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
                with self.assertRaises(MediaImportError) as ctx:
                    self.adapter.download(self.mock_target, '/tmp/out.mp4')
                self.assertEqual(ctx.exception.code, expected_code)

    @patch('core.media.yt_dlp_adapter.yt_dlp.YoutubeDL')
    def test_emits_standardized_progress(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        progress_calls = []

        def trigger_progress(*_args, **_kwargs):
            hooks = mock_ydl_cls.call_args.kwargs.get('params', {}).get('progress_hooks', [])
            for hook in hooks:
                hook({'status': 'downloading', 'downloaded_bytes': 500, 'total_bytes': 1000, 'speed': 100, 'eta': 5})
            return {'ext': 'mp4', 'title': 'test', 'requested_downloads': [{'filepath': '/tmp/out.mp4'}]}
        mock_ydl.extract_info.side_effect = trigger_progress
        self.adapter.download(self.mock_target, '/tmp/out.mp4', progress_callback=progress_calls.append)
        progress = progress_calls[0]
        self.assertEqual(progress.stage, MediaImportStage.DOWNLOADING)
        self.assertEqual(progress.downloaded_bytes, 500)
        self.assertEqual(progress.total_bytes, 1000)
        self.assertEqual(progress.speed_bytes_per_sec, 100)
        self.assertEqual(progress.eta_seconds, 5)
        self.assertEqual(progress.percent, 50.0)

    @patch('core.media.yt_dlp_adapter.yt_dlp.YoutubeDL')
    def test_respects_cancellation_flag(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        cancel_flag = MagicMock()
        cancel_flag.is_set.return_value = True

        def trigger_progress(*_args, **_kwargs):
            for hook in mock_ydl_cls.call_args.kwargs.get('params', {}).get('progress_hooks', []):
                hook({'status': 'downloading'})
        mock_ydl.extract_info.side_effect = trigger_progress
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, '/tmp/out.mp4', cancel_flag=cancel_flag)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.DOWNLOAD_CANCELLED)

    @patch('yt_dlp.YoutubeDL')
    def test_enforces_safe_ydl_options(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {'filepath': '/tmp/out.mp4'}
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with patch('pathlib.Path.exists', return_value=True), patch('pathlib.Path.stat') as mock_stat:
            mock_stat.return_value.st_size = 500
            self.adapter.download(self.mock_target, '/tmp/out.mp4')
        opts = mock_ydl_cls.call_args.kwargs['params']
        self.assertEqual(opts['format'], 'bestvideo*+bestaudio/best')
        self.assertTrue(opts['noplaylist'])
        self.assertNotIn('cookiesfrombrowser', opts)
        self.assertNotIn('username', opts)
        self.assertNotIn('password', opts)
        self.assertNotIn('external_downloader', opts)

    @patch('yt_dlp.YoutubeDL')
    def test_rejects_unconfined_output_path(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        mock_ydl.extract_info.return_value = {'filepath': '/etc/passwd'}
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with self.assertRaises(MediaImportError) as ctx:
            self.adapter.download(self.mock_target, '/tmp/staging/out.mp4')
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.FINALIZE_FAILED)
        self.assertIn('unsafe output path', str(ctx.exception))

    @patch('yt_dlp.YoutubeDL')
    def test_appends_ext_placeholder_to_outtmpl_and_accepts_merged_path(self, mock_ydl_cls):
        mock_ydl = MagicMock()
        merged_path = '/tmp/staging/ytdlp_download.mkv'
        mock_ydl.extract_info.return_value = {'filepath': merged_path}
        mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
        with patch('pathlib.Path.exists', return_value=True), patch('pathlib.Path.stat') as mock_stat:
            mock_stat.return_value.st_size = 500
            result = self.adapter.download(self.mock_target, '/tmp/staging/ytdlp_download')
        opts = mock_ydl_cls.call_args.kwargs['params']
        expected = str(Path('/tmp/staging/ytdlp_download.%(ext)s').resolve())
        self.assertEqual(opts['outtmpl'], expected)
        self.assertEqual(result.local_path, str(Path(merged_path).resolve()))
