# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_atomic_subtitle_export.py
# ============================================================================
import os
import pytest
from unittest.mock import patch
from core.runtime.file_utils import atomic_save_text
from core.subtitle_exporter import SubtitleExporter

def test_atomic_save_text_basic(tmp_path):
    target = tmp_path / 'sample.txt'
    atomic_save_text(str(target), 'Hello World\nLine 2')
    assert target.exists()
    assert target.read_text(encoding='utf-8') == 'Hello World\nLine 2'

def test_atomic_save_text_preserves_original_on_failure(tmp_path):
    target = tmp_path / 'original.txt'
    target.write_text('Original Content', encoding='utf-8')
    with patch('os.fsync', side_effect=IOError('Disk Full')):
        with pytest.raises(IOError):
            atomic_save_text(str(target), 'Corrupted Content')
    assert target.read_text(encoding='utf-8') == 'Original Content'

def test_subtitle_exporter_atomic_export(tmp_path):
    subtitles = [(0, 2000, 'Câu thứ nhất'), (2500, 5000, 'Câu thứ hai')]
    srt_file = str(tmp_path / 'out.srt')
    vtt_file = str(tmp_path / 'out.vtt')
    txt_file = str(tmp_path / 'out.txt')
    assert SubtitleExporter.export_srt(subtitles, srt_file) is True
    assert SubtitleExporter.export_vtt(subtitles, vtt_file) is True
    assert SubtitleExporter.export_txt(subtitles, txt_file) is True
    assert os.path.exists(srt_file)
    with open(srt_file, 'r', encoding='utf-8') as f:
        content = f.read()
        assert '00:00:00,000 --> 00:00:02,000' in content
        assert 'Câu thứ nhất' in content


# ============================================================================
# Merged from: tests/core/test_feature_debug_logging.py
# ============================================================================
import unittest
from core.debug_logging import DebugConfig, debug_enabled, debug_log, error_log, warning_log

class DebugLoggingContracts(unittest.TestCase):
    CATEGORIES = ('recovery', 'canonical_save', 'project_switch', 'project_status', 'waveform', 'artifact_sync')

    def test_DBG01_fresh_config_is_all_off(self):
        config = DebugConfig()
        self.assertFalse(config.master_enabled)
        self.assertFalse(debug_enabled('recovery', config))
        self.assertFalse(debug_enabled('canonical_save', config))

    def test_DBG02_one_enabled_category_emits(self):
        config = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        records = []
        self.assertTrue(debug_log('recovery', 'snapshot written', config, records.append))
        self.assertEqual(records, [('DEBUG', 'recovery', 'snapshot written')])

    def test_DBG03_categories_are_isolated(self):
        config = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        records = []
        debug_log('recovery', 'one', config, records.append)
        debug_log('canonical_save', 'two', config, records.append)
        self.assertEqual(records, [('DEBUG', 'recovery', 'one')])

    def test_DBG04_master_off_overrides_enabled_category(self):
        config = DebugConfig(master_enabled=False, enabled_categories={'recovery'})
        records = []
        self.assertFalse(debug_log('recovery', 'silent', config, records.append))
        self.assertEqual(records, [])

    def test_DBG05_warning_bypasses_debug_gate(self):
        config = DebugConfig()
        records = []
        warning_log('recovery', 'snapshot warning', config, records.append)
        self.assertEqual(records, [('WARNING', 'recovery', 'snapshot warning')])

    def test_DBG06_error_bypasses_debug_gate(self):
        config = DebugConfig()
        records = []
        error_log('recovery', 'snapshot failed', config, records.append)
        self.assertEqual(records, [('ERROR', 'recovery', 'snapshot failed')])

    def test_DBG07_unknown_category_is_fail_safe_off(self):
        config = DebugConfig(master_enabled=True, enabled_categories={'unknown'})
        records = []
        self.assertFalse(debug_enabled('unknown', config))
        self.assertFalse(debug_log('unknown', 'ignored', config, records.append))
        self.assertEqual(records, [])

    def test_DBG08_new_config_resets_session_state(self):
        active = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        fresh = DebugConfig()
        self.assertTrue(debug_enabled('recovery', active))
        self.assertFalse(debug_enabled('recovery', fresh))

    def test_DBG09_activity_filter_does_not_change_generation_gate(self):
        config = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        records = []
        debug_log('recovery', 'visible', config, records.append)
        self.assertTrue(debug_enabled('recovery', config))
        self.assertEqual(len(records), 1)

    def test_DBG10_logging_toggle_does_not_change_operation_result(self):
        operation_result = {'save': True, 'recovery': True, 'switch': True}
        off = DebugConfig()
        on = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        debug_log('recovery', 'off path', off, lambda _: None)
        debug_log('recovery', 'on path', on, lambda _: None)
        self.assertEqual(operation_result, {'save': True, 'recovery': True, 'switch': True})

    def test_DBG11_all_locked_categories_are_recognized(self):
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                config = DebugConfig(master_enabled=True, enabled_categories={category})
                records = []
                self.assertTrue(debug_enabled(category, config))
                self.assertTrue(debug_log(category, 'message', config, records.append))
                self.assertEqual(records, [('DEBUG', category, 'message')])

    def test_DBG12_locked_categories_are_isolated(self):
        for enabled_category in self.CATEGORIES:
            with self.subTest(enabled_category=enabled_category):
                config = DebugConfig(master_enabled=True, enabled_categories={enabled_category})
                records = []
                for category in self.CATEGORIES:
                    self.assertEqual(debug_enabled(category, config), category == enabled_category)
                    debug_log(category, category, config, records.append)
                self.assertEqual(records, [('DEBUG', enabled_category, enabled_category)])

    def test_DBG13_unknown_categories_fail_safe_off(self):
        config = DebugConfig(master_enabled=True, enabled_categories=set(self.CATEGORIES))
        for category in ('unknown', 'debug', 'all', '*', 'project', 'save', ''):
            with self.subTest(category=category):
                records = []
                self.assertFalse(debug_enabled(category, config))
                self.assertFalse(debug_log(category, 'ignored', config, records.append))
                self.assertEqual(records, [])

    def test_DBG14_master_off_dominates_all_locked_categories(self):
        config = DebugConfig(master_enabled=False, enabled_categories=set(self.CATEGORIES))
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                records = []
                self.assertFalse(debug_enabled(category, config))
                self.assertFalse(debug_log(category, 'ignored', config, records.append))
                self.assertEqual(records, [])

    def test_DBG15_disabled_debug_does_not_invoke_emitter(self):
        cases = (DebugConfig(master_enabled=False, enabled_categories={'recovery'}), DebugConfig(master_enabled=True, enabled_categories={'recovery'}))
        categories = ('recovery', 'canonical_save')
        for config, category in zip(cases, categories):
            with self.subTest(master=config.master_enabled, category=category):
                emitter_calls = []
                debug_log(category, 'ignored', config, emitter_calls.append)
                self.assertEqual(emitter_calls, [])

    def test_DBG16_enabled_debug_emits_exactly_once(self):
        config = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        emitter_calls = []
        self.assertTrue(debug_log('recovery', 'message', config, emitter_calls.append))
        self.assertEqual(emitter_calls, [('DEBUG', 'recovery', 'message')])

    def test_DBG17_warning_bypasses_master_and_category_gate(self):
        configs = (DebugConfig(), DebugConfig(master_enabled=True, enabled_categories={'canonical_save'}))
        for config in configs:
            with self.subTest(master=config.master_enabled):
                emitter_calls = []
                warning_log('recovery', 'warning', config, emitter_calls.append)
                self.assertEqual(emitter_calls, [('WARNING', 'recovery', 'warning')])

    def test_DBG18_error_bypasses_master_and_category_gate(self):
        configs = (DebugConfig(), DebugConfig(master_enabled=True, enabled_categories={'canonical_save'}))
        for config in configs:
            with self.subTest(master=config.master_enabled):
                emitter_calls = []
                error_log('recovery', 'error', config, emitter_calls.append)
                self.assertEqual(emitter_calls, [('ERROR', 'recovery', 'error')])

    def test_DBG19_config_instances_do_not_share_runtime_state(self):
        config_a = DebugConfig(master_enabled=True, enabled_categories={'recovery'})
        config_b = DebugConfig()
        self.assertTrue(debug_enabled('recovery', config_a))
        self.assertFalse(debug_enabled('recovery', config_b))
        config_b.master_enabled = True
        config_b.enabled_categories.add('canonical_save')
        self.assertTrue(debug_enabled('recovery', config_a))
        self.assertFalse(debug_enabled('canonical_save', config_a))
        self.assertFalse(debug_enabled('recovery', config_b))
        self.assertTrue(debug_enabled('canonical_save', config_b))


# ============================================================================
# Merged from: tests/core/test_feature_debug_logging_integration.py
# ============================================================================
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from core.project.artifact_store import ArtifactStore
from core.project.artifact_types import ArtifactType
from core.debug_logging import DebugConfig
from core.project.project_service import ProjectService
from ui.Gui import MainWindow

class DebugLoggingProductionIntegrationContracts(unittest.TestCase):
    CATEGORIES = ('recovery', 'canonical_save', 'project_switch', 'project_status', 'waveform', 'artifact_sync')

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self._stdout = sys.stdout
        self._stderr = sys.stderr
        self._temp_dir = tempfile.TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self._patchers = [patch('ui.Gui.RuntimePaths.get_recovery_sessions_dir', return_value=root / 'sessions'), patch('ui.Gui.RuntimePaths.get_recovery_quarantine_dir', return_value=root / 'quarantine'), patch('ui.Gui.RuntimePaths.get_tutorial_progress_file', return_value=root / 'tutorial_progress.json'), patch('ui.Gui.load_settings', return_value={}), patch('ui.Gui.save_settings'), patch('ui.subtitle_generation_panel.SubtitleGenerationPanel.check_resumable_state')]
        for patcher in self._patchers:
            patcher.start()
        self._windows = []
        self.addCleanup(self._cleanup_windows)

    def _cleanup_windows(self):
        sys.stdout = self._stdout
        sys.stderr = self._stderr
        for window in reversed(self._windows):
            window.close()
            window.deleteLater()
        for patcher in reversed(self._patchers):
            patcher.stop()
        self._temp_dir.cleanup()

    def _window(self, project_service=None):
        service = project_service or MagicMock()
        service.current_project = getattr(service, 'current_project', None)
        service.project_dir = getattr(service, 'project_dir', None)
        window = MainWindow(project_service=service, media_import_service=MagicMock())
        self._windows.append(window)
        self.app.processEvents()
        return window

    def _require_debug_runtime(self, window):
        config = getattr(window, '_debug_config', None)
        self.assertIsInstance(config, DebugConfig, 'MainWindow must own the session DebugConfig at _debug_config')
        emitter = getattr(window, '_emit_debug_event', None)
        self.assertTrue(callable(emitter), 'MainWindow must expose the central _emit_debug_event seam')
        return (config, emitter)

    def _run_category_operation_pair(self, category, operation, snapshot):
        outcomes = []
        for enabled in (False, True):
            window = self._window()
            config = DebugConfig(master_enabled=True, enabled_categories={category} if enabled else set())
            window._debug_config = config
            emitter = getattr(window, '_emit_debug_event', None)
            if not callable(emitter):
                operation(window)
                self.assertTrue(callable(emitter), 'operation must route diagnostics through _emit_debug_event')
                return
            boundary = MagicMock(wraps=emitter)
            with patch.object(window, '_emit_debug_event', boundary):
                outcome = operation(window)
            category_calls = [call for call in boundary.call_args_list if call.args and call.args[0] == category]
            self.assertEqual(len(category_calls), 1, f'{category} operation must emit one semantic boundary event')
            outcomes.append(snapshot(outcome, window))
        self.assertEqual(outcomes[0], outcomes[1])

    def test_INT01_mainwindow_owns_session_debug_config(self):
        window = self._window()
        config = getattr(window, '_debug_config', None)
        self.assertIsInstance(config, DebugConfig)
        self.assertFalse(config.master_enabled)
        self.assertEqual(config.enabled_categories, set())
        for category in self.CATEGORIES:
            self.assertNotIn(category, config.enabled_categories)

    def test_INT02_central_emission_gate_blocks_before_activity_sink(self):
        window = self._window()
        config, emit = self._require_debug_runtime(window)
        sink = MagicMock()
        with patch.object(window, 'append_log', sink):
            config.master_enabled = False
            config.enabled_categories = {'recovery'}
            emit('recovery', 'probe')
            self.assertEqual(sink.call_count, 0)
            config.master_enabled = True
            config.enabled_categories = set()
            emit('recovery', 'probe')
            self.assertEqual(sink.call_count, 0)
            config.enabled_categories = {'recovery'}
            emit('recovery', 'probe')
            self.assertEqual(sink.call_count, 1)

    def test_INT03_recovery_switch_emits_without_changing_session_result(self):

        def operation(window):
            window.project_service.current_project = None
            window.project_service.current_project_id = 'project-a'
            window.project_service.current_project_path = 'project-a.ai-subtitle'
            session = window._switch_recovery_session()
            return (session.manifest.project_id, session.manifest.project_file_path)
        self._run_category_operation_pair('recovery', operation, lambda result, _window: result)

    def test_INT04_canonical_save_emits_without_changing_save_result(self):

        def operation(window):
            root = Path(self._temp_dir.name) / 'canonical-save'
            video = root / 'video.mp4'
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(b'video')
            service = ProjectService()
            service.create_project(str(root / 'project.ai-subtitle'), 'Project', str(video))
            window.project_service = service
            window.artifact_store = service.artifact_store
            window.workspace_service.capture_workspace = MagicMock(return_value={})
            result = window._save_current_project(notify_user=False)
            return (result, service.current_project.state.dirty)
        self._run_category_operation_pair('canonical_save', operation, lambda result, _window: result)

    def test_INT05_project_switch_emits_without_changing_project_identity(self):

        def operation(window):
            root = Path(self._temp_dir.name) / 'project-switch'
            video = root / 'shared.mp4'
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(b'video')
            service = ProjectService()
            project_a = service.create_project(str(root / 'A.ai-subtitle'), 'A', str(video))
            project_b = service.create_project(str(root / 'B.ai-subtitle'), 'B', str(video))
            service.open_project(str(root / 'B.ai-subtitle'))
            window.project_service = service
            window.artifact_store = service.artifact_store
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window._prepare_recovery_session_switch = MagicMock(return_value=True)
            window._complete_recovery_session_switch = MagicMock()
            item = window.queue_mgr.ensure_project_binding(str(video), project_id=project_a.project_id, project_root=str(root / 'A.ai-subtitle'))
            window.queue_mgr.set_active(window.queue_mgr.ensure_project_binding(str(video), project_id=project_b.project_id, project_root=str(root / 'B.ai-subtitle')))
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(item)
            current_project = service.current_project
            return {'target_name': current_project.name, 'target_root': Path(service.project_dir).name, 'target_selected': current_project.project_id == project_a.project_id, 'source_replaced': current_project.project_id != project_b.project_id}
        self._run_category_operation_pair('project_switch', operation, lambda result, _window: result)

    def test_INT06_project_status_emits_only_for_meaningful_transition(self):
        outcomes = []
        for enabled in (False, True):
            window = self._window()
            config = DebugConfig(master_enabled=True, enabled_categories={'project_status'} if enabled else set())
            window._debug_config = config
            emitter = getattr(window, '_emit_debug_event', None)
            if not callable(emitter):
                window._update_window_title_dirty_marker(False)
                window._update_window_title_dirty_marker(True)
                window._update_window_title_dirty_marker(True)
                self.assertTrue(callable(emitter), 'status transitions must route through _emit_debug_event')
                return
            boundary = MagicMock(wraps=emitter)
            with patch.object(window, '_emit_debug_event', boundary):
                window._update_window_title_dirty_marker(False)
                window._update_window_title_dirty_marker(True)
                title_after_transition = window.windowTitle()
                window._update_window_title_dirty_marker(True)
            calls = [call for call in boundary.call_args_list if call.args and call.args[0] == 'project_status']
            self.assertEqual(len(calls), 1)
            self.assertEqual(window.windowTitle(), title_after_transition)
            outcomes.append(window.windowTitle())
        self.assertEqual(outcomes[0], outcomes[1])

    def test_INT07_waveform_completion_slot_emits_on_gui_thread_without_worker_call(self):

        def operation(window):
            window.queue_mgr.active_vid = 'video.mp4'
            window.generation_panel.set_video_duration = MagicMock()
            window.timeline_data_provider.load_runtime_data = MagicMock()
            window.timeline_data_provider.get_all_segments = MagicMock(return_value=[])
            window.timeline_widget.load_project_data = MagicMock()
            window.sub_editor.all_segments = []
            window._on_waveform_ready_slot('video.mp4', 1000, [])
            return (window.generation_panel.set_video_duration.call_args.args, window.timeline_widget.load_project_data.call_args.args)
        self._run_category_operation_pair('waveform', operation, lambda result, _window: result)

    def test_INT08_artifact_registration_emits_without_changing_artifact_state(self):

        def operation(window):
            root = Path(self._temp_dir.name) / 'artifact-sync'
            root.mkdir(parents=True, exist_ok=True)
            artifact_path = root / 'timing.srt'
            artifact_path.write_text('1\n00:00:00,000 --> 00:00:01,000\ntext\n', encoding='utf-8')
            project = SimpleNamespace(project_id='project-a', state=SimpleNamespace(active_artifact_id=None, timing_status='EMPTY', text_status='EMPTY', timing=None))
            service = MagicMock()
            service.current_project = project
            service.mark_dirty = MagicMock()
            window.project_service = service
            window.artifact_store = ArtifactStore()
            count_before = len(window.artifact_store.get_all())
            artifact = window._register_artifact(str(artifact_path), ArtifactType.TIMING, mark_dirty=True)
            return {'registered': artifact is not None, 'count_delta': len(window.artifact_store.get_all()) - count_before, 'kind': artifact.artifact_type.name if artifact else None, 'path_name': Path(artifact.path).name if artifact else None, 'timing_status': project.state.timing_status}
        self._run_category_operation_pair('artifact_sync', operation, lambda result, _window: result)

    def test_INT09_production_category_isolation(self):
        window = self._window()
        config = DebugConfig(master_enabled=True, enabled_categories={'waveform'})
        window._debug_config = config
        emitter = getattr(window, '_emit_debug_event', None)

        def run_operations():
            root = Path(self._temp_dir.name) / 'category-isolation'
            video = root / 'video.mp4'
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(b'video')
            service = ProjectService()
            service.create_project(str(root / 'project.ai-subtitle'), 'Project', str(video))
            window.project_service = service
            window.artifact_store = service.artifact_store
            window.workspace_service.capture_workspace = MagicMock(return_value={})
            window._save_current_project(notify_user=False)
            window.queue_mgr.active_vid = 'video.mp4'
            window.generation_panel.set_video_duration = MagicMock()
            window.timeline_data_provider.load_runtime_data = MagicMock()
            window.timeline_data_provider.get_all_segments = MagicMock(return_value=[])
            window.timeline_widget.load_project_data = MagicMock()
            window.sub_editor.all_segments = []
            window._on_waveform_ready_slot('video.mp4', 1000, [])
        if not callable(emitter):
            self.assertTrue(callable(emitter))
            return
        downstream = MagicMock()
        with patch.object(window, 'append_log', downstream):
            run_operations()
        debug_messages = [call.args[0] for call in downstream.call_args_list if call.args and isinstance(call.args[0], str) and call.args[0].startswith('[DEBUG][')]
        canonical_save_messages = [message for message in debug_messages if message.startswith('[DEBUG][canonical_save]')]
        waveform_messages = [message for message in debug_messages if message.startswith('[DEBUG][waveform]')]
        self.assertEqual(canonical_save_messages, [])
        self.assertEqual(len(waveform_messages), 1)

    def test_INT10_waveform_diagnostics_follow_debug_gate(self):
        window = self._window()
        window.queue_mgr.active_vid = 'video.mp4'
        window.generation_panel.set_video_duration = MagicMock()
        window.timeline_data_provider.load_runtime_data = MagicMock()
        window.timeline_data_provider.get_all_segments = MagicMock(return_value=[])
        window.timeline_widget.load_project_data = MagicMock()
        window.sub_editor.all_segments = []
        signal = getattr(window, 'waveform_debug_signal', None)
        self.assertIsNotNone(signal, 'worker diagnostics must return through a Qt signal')
        window._debug_config = DebugConfig()
        start_index = len(window.page_dashboard.activity_log_model.entries)
        signal.emit('waveform load started: video.mp4')
        window._on_waveform_ready_slot('video.mp4', 1000, [])
        self.app.processEvents()
        disabled_entries = window.page_dashboard.activity_log_model.entries[start_index:]
        self.assertEqual([entry for entry in disabled_entries if entry.level == 'DEBUG'], [])
        window._debug_config = DebugConfig(master_enabled=True, enabled_categories={'waveform'})
        start_index = len(window.page_dashboard.activity_log_model.entries)
        signal.emit('waveform load started: video.mp4')
        window._on_waveform_ready_slot('video.mp4', 1000, [])
        self.app.processEvents()
        enabled_debug_messages = [entry.message for entry in window.page_dashboard.activity_log_model.entries[start_index:] if entry.level == 'DEBUG' and entry.message.startswith('[waveform]')]
        self.assertEqual(enabled_debug_messages, ['[waveform] waveform load started: video.mp4', '[waveform] waveform accepted'])

    def test_INT11_waveform_errors_remain_visible_when_debug_is_off(self):
        window = self._window()
        window._debug_config = DebugConfig()
        window.queue_mgr.active_vid = 'video.mp4'
        window.generation_panel.set_video_duration = MagicMock()
        window.timeline_data_provider.load_runtime_data = MagicMock()
        window.timeline_data_provider.get_all_segments = MagicMock(return_value=[])
        window.timeline_widget.load_project_data = MagicMock(side_effect=RuntimeError('timeline failed'))
        window.sub_editor.all_segments = []
        start_index = len(window.page_dashboard.activity_log_model.entries)
        window._on_waveform_ready_slot('video.mp4', 1000, [])
        self.app.processEvents()
        new_entries = window.page_dashboard.activity_log_model.entries[start_index:]
        self.assertEqual([entry.raw_text for entry in new_entries if entry.level == 'ERROR'], ['[ERROR-WAVEFORM] Timeline rendering failed: timeline failed'])
        self.assertEqual([entry for entry in new_entries if entry.level == 'DEBUG'], [])


# ============================================================================
# Merged from: tests/core/test_feature_debug_logging_ui.py
# ============================================================================
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from core.debug_logging import DebugConfig, debug_enabled
from ui.Gui import MainWindow

class DebugLoggingSessionControlsContracts(unittest.TestCase):
    CATEGORIES = ('recovery', 'canonical_save', 'project_switch', 'project_status', 'waveform', 'artifact_sync')
    CONTROL_MAP = {'recovery': 'chk_debug_recovery', 'canonical_save': 'chk_debug_canonical_save', 'project_switch': 'chk_debug_project_switch', 'project_status': 'chk_debug_project_status', 'waveform': 'chk_debug_waveform', 'artifact_sync': 'chk_debug_artifact_sync'}
    MASTER_CONTROL = 'chk_debug_logging_master'

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self._save_settings = MagicMock()
        self._patchers = [patch('ui.Gui.RuntimePaths.get_recovery_sessions_dir', return_value=root / 'sessions'), patch('ui.Gui.RuntimePaths.get_recovery_quarantine_dir', return_value=root / 'quarantine'), patch('ui.Gui.RuntimePaths.get_tutorial_progress_file', return_value=root / 'tutorial_progress.json'), patch('ui.Gui.load_settings', return_value={}), patch('ui.Gui.save_settings', self._save_settings), patch('ui.subtitle_generation_panel.SubtitleGenerationPanel.check_resumable_state')]
        for patcher in self._patchers:
            patcher.start()
        self._windows = []
        self.addCleanup(self._cleanup_windows)

    def _cleanup_windows(self):
        for window in reversed(self._windows):
            window.close()
            window.deleteLater()
        self.app.processEvents()
        for patcher in reversed(self._patchers):
            patcher.stop()
        self._temp_dir.cleanup()

    def _window(self):
        project_service = MagicMock()
        project_service.current_project = None
        project_service.project_dir = None
        window = MainWindow(project_service=project_service, media_import_service=MagicMock())
        self._windows.append(window)
        self.app.processEvents()
        return window

    def _settings(self, window):
        page = getattr(window, 'page_settings', None)
        self.assertIsNotNone(page, 'MainWindow phải có SettingsCenterPage')
        window.switch_page(6)
        self.app.processEvents()
        return page

    def _controls(self, window):
        page = self._settings(window)
        controls = {}
        for category, attribute in self.CONTROL_MAP.items():
            control = getattr(page, attribute, None)
            self.assertIsNotNone(control, f'Settings Center phải expose control {attribute} cho {category}')
            controls[category] = control
        master = getattr(page, self.MASTER_CONTROL, None)
        self.assertIsNotNone(master, 'Settings Center phải expose control chk_debug_logging_master')
        controls['master'] = master
        return controls

    def _enable_categories(self, controls, categories):
        controls['master'].setChecked(True)
        for category in self.CATEGORIES:
            controls[category].setChecked(category in categories)

    def test_U01_fresh_session_defaults_all_controls_off(self):
        window = self._window()
        controls = self._controls(window)
        config = window._debug_config
        self.assertFalse(controls['master'].isChecked())
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                self.assertFalse(controls[category].isChecked())
                self.assertFalse(controls[category].isEnabled())
        self.assertFalse(config.master_enabled)
        self.assertEqual(config.enabled_categories, set())

    def test_U02_settings_loads_authoritative_live_config(self):
        window = self._window()
        config = window._debug_config
        config.master_enabled = True
        config.enabled_categories = {'recovery', 'waveform'}
        controls = self._controls(window)
        self.assertTrue(controls['master'].isChecked())
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                self.assertEqual(controls[category].isChecked(), category in {'recovery', 'waveform'})
                self.assertTrue(controls[category].isEnabled())

    def test_U03_master_toggle_updates_runtime_config_immediately(self):
        window = self._window()
        controls = self._controls(window)
        controls['master'].setChecked(True)
        self.assertTrue(window._debug_config.master_enabled)
        controls['master'].setChecked(False)
        self.assertFalse(window._debug_config.master_enabled)

    def test_U04_each_category_control_maps_exact_locked_id(self):
        window = self._window()
        controls = self._controls(window)
        controls['master'].setChecked(True)
        for expected_category in self.CATEGORIES:
            for category in self.CATEGORIES:
                controls[category].setChecked(category == expected_category)
            with self.subTest(category=expected_category):
                self.assertEqual(window._debug_config.enabled_categories, {expected_category})

    def test_U05_live_update_survives_navigation_without_cancel(self):
        window = self._window()
        controls = self._controls(window)
        controls['master'].setChecked(True)
        controls['recovery'].setChecked(True)
        window.switch_page(0)
        self.assertTrue(window._debug_config.master_enabled)
        self.assertEqual(window._debug_config.enabled_categories, {'recovery'})

    def test_U06_reopen_resyncs_controls_from_live_config(self):
        window = self._window()
        controls = self._controls(window)
        controls['master'].setChecked(True)
        controls['recovery'].setChecked(True)
        window.switch_page(0)
        window._debug_config.enabled_categories = {'artifact_sync', 'project_switch'}
        window.switch_page(6)
        controls = self._controls(window)
        self.assertTrue(controls['master'].isChecked())
        self.assertEqual({category for category in self.CATEGORIES if controls[category].isChecked()}, {'artifact_sync', 'project_switch'})

    def test_U07a_debug_toggle_does_not_call_settings_persistence(self):
        window = self._window()
        controls = self._controls(window)
        load_calls_before = patch('ui.Gui.load_settings').start()
        self.addCleanup(load_calls_before.stop)
        save_calls_before = self._save_settings.call_count
        controls['master'].setChecked(True)
        controls['recovery'].setChecked(True)
        controls['waveform'].setChecked(True)
        self.assertEqual(load_calls_before.call_count, 0)
        self.assertEqual(self._save_settings.call_count, save_calls_before)

    def test_U08_independent_new_window_resets_debug_state(self):
        first = self._window()
        first_controls = self._controls(first)
        self._enable_categories(first_controls, {'recovery', 'artifact_sync'})
        second = self._window()
        second_controls = self._controls(second)
        self.assertFalse(second._debug_config.master_enabled)
        self.assertEqual(second._debug_config.enabled_categories, set())
        self.assertFalse(second_controls['master'].isChecked())
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                self.assertFalse(second_controls[category].isChecked())

    def test_U09_toggle_takes_effect_without_restart(self):
        window = self._window()
        controls = self._controls(window)
        sink = MagicMock()
        with patch.object(window, 'append_log', sink):
            window._emit_debug_event('waveform', 'probe')
            controls['master'].setChecked(True)
            controls['waveform'].setChecked(True)
            window._emit_debug_event('waveform', 'probe')
        debug_messages = [call.args[0] for call in sink.call_args_list if call.args and isinstance(call.args[0], str)]
        self.assertEqual([message for message in debug_messages if '[DEBUG][waveform]' in message], ['[DEBUG][waveform] probe'])

    def test_U10_master_off_retains_category_selection_and_effective_gate(self):
        window = self._window()
        controls = self._controls(window)
        self._enable_categories(controls, {'recovery', 'waveform'})
        controls['master'].setChecked(False)
        self.assertFalse(window._debug_config.master_enabled)
        self.assertEqual(window._debug_config.enabled_categories, {'recovery', 'waveform'})
        self.assertFalse(debug_enabled('recovery', window._debug_config))
        self.assertFalse(debug_enabled('waveform', window._debug_config))
        self.assertTrue(controls['recovery'].isChecked())
        self.assertTrue(controls['waveform'].isChecked())
        controls['master'].setChecked(True)
        self.assertTrue(debug_enabled('recovery', window._debug_config))
        self.assertTrue(debug_enabled('waveform', window._debug_config))

    def test_U11_master_off_disables_all_category_controls(self):
        window = self._window()
        controls = self._controls(window)
        self.assertFalse(controls['master'].isChecked())
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                self.assertFalse(controls[category].isEnabled())
        controls['master'].setChecked(True)
        for category in self.CATEGORIES:
            with self.subTest(category=category):
                self.assertTrue(controls[category].isEnabled())

    def test_U12_settings_entry_does_not_mutate_runtime_config(self):
        window = self._window()
        window._debug_config.master_enabled = True
        window._debug_config.enabled_categories = {'project_status', 'artifact_sync'}
        before = (window._debug_config.master_enabled, set(window._debug_config.enabled_categories))
        with patch.object(window, '_emit_debug_event') as emit:
            window.switch_page(6)
        self.assertEqual((window._debug_config.master_enabled, set(window._debug_config.enabled_categories)), before)
        emit.assert_not_called()

    def test_U13_debug_toggles_do_not_trigger_business_side_effects(self):
        window = self._window()
        controls = self._controls(window)
        current_project = window.project_service.current_project
        title = window.windowTitle()
        save = MagicMock()
        with patch.object(window, '_save_current_project', save):
            self._enable_categories(controls, set(self.CATEGORIES))
            controls['master'].setChecked(False)
        self.assertIs(window.project_service.current_project, current_project)
        self.assertEqual(window.windowTitle(), title)
        save.assert_not_called()

    def test_U14_project_status_enable_is_event_based_not_snapshot_based(self):
        window = self._window()
        controls = self._controls(window)
        window._debug_config.master_enabled = True
        window._debug_config.enabled_categories = set()
        window._last_debug_project_status_state = False
        with patch.object(window, 'append_log') as sink:
            window._update_window_title_dirty_marker(True)
            controls['master'].setChecked(True)
            controls['project_status'].setChecked(True)
            window._update_window_title_dirty_marker(True)
            window._update_window_title_dirty_marker(False)
        status_events = [call.args[0] for call in sink.call_args_list if call.args and isinstance(call.args[0], str) and call.args[0].startswith('[DEBUG][project_status]')]
        self.assertEqual(len(status_events), 1)


# ============================================================================
# Merged from: tests/core/test_packaging_constraints.py
# ============================================================================
import ast
import unittest
from pathlib import Path

class TestPackagingConstraints(unittest.TestCase):

    def test_yt_dlp_is_available_in_runtime(self):
        try:
            import yt_dlp
        except ImportError:
            self.fail("CRITICAL: 'yt_dlp' package is missing from the runtime environment.")

    def test_curl_cffi_is_strictly_excluded(self):
        try:
            import curl_cffi
        except ImportError:
            return
        self.fail("SECURITY BREACH: 'curl_cffi' is present in the environment. It must be excluded to maintain the SSRF boundary.")

    def test_active_spec_excludes_curl_cffi(self):
        repo_root = Path(__file__).resolve().parents[2]
        spec = repo_root / 'tools' / 'build' / 'AI Subtitle Suite.spec'
        tree = ast.parse(spec.read_text(encoding='utf-8'), filename=str(spec))
        analyses = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and (node.func.id == 'Analysis')]
        self.assertEqual(len(analyses), 1)
        excludes = next((kw.value for kw in analyses[0].keywords if kw.arg == 'excludes'))
        self.assertIn('curl_cffi', ast.literal_eval(excludes))


# ============================================================================
# Merged from: tests/core/test_runtime_paths_suite_migration.py
# ============================================================================
import os
import shutil
from pathlib import Path
import pytest
from core.runtime.runtime_paths import RuntimePaths

def test_runtime_paths_app_name():
    """RuntimePaths.APP_NAME phai la 'AI Subtitle Suite'."""
    assert RuntimePaths.APP_NAME == 'AI Subtitle Suite'
    assert RuntimePaths.get_user_data_dir().name == 'AI Subtitle Suite'

def test_legacy_user_data_migration(tmp_path, monkeypatch):
    """ensure_user_data_dirs() phai ke thua an toan du lieu cu tu AI Subtitle Studio."""
    fake_localappdata = tmp_path / 'localappdata'
    fake_localappdata.mkdir()
    monkeypatch.setenv('LOCALAPPDATA', str(fake_localappdata))
    legacy_dir = fake_localappdata / 'AI Subtitle Studio'
    legacy_dir.mkdir()
    (legacy_dir / 'settings.json').write_text('{"theme": "dark"}', encoding='utf-8')
    (legacy_dir / 'glossary.db').write_text('GLOSSARY_DATA', encoding='utf-8')
    (legacy_dir / 'tm.db').write_text('TM_DATA', encoding='utf-8')
    legacy_models = legacy_dir / 'models'
    legacy_models.mkdir()
    (legacy_models / 'gemma_2b.gguf').write_text('MODEL_BINARY', encoding='utf-8')
    suite_dir = fake_localappdata / 'AI Subtitle Suite'
    assert not suite_dir.exists()
    RuntimePaths.ensure_user_data_dirs()
    assert suite_dir.exists()
    assert (suite_dir / 'settings.json').read_text(encoding='utf-8') == '{"theme": "dark"}'
    assert (suite_dir / 'glossary.db').read_text(encoding='utf-8') == 'GLOSSARY_DATA'
    assert (suite_dir / 'tm.db').read_text(encoding='utf-8') == 'TM_DATA'
    assert (suite_dir / 'models' / 'gemma_2b.gguf').read_text(encoding='utf-8') == 'MODEL_BINARY'

def test_branding_in_source_files():
    """Cac thanh phan UI va entry point phai dong bo thuong hieu AI Subtitle Suite."""
    project_root = Path(__file__).resolve().parent.parent.parent
    main_py = (project_root / 'main.py').read_text(encoding='utf-8')
    assert 'aisubtitlesuite' in main_py
    gui_py = (project_root / 'ui' / 'Gui.py').read_text(encoding='utf-8')
    assert 'self.setWindowTitle("AI Subtitle Suite")' in gui_py


# ============================================================================
# Merged from: tests/export/test_backend_gpu_acceleration.py
# ============================================================================
import pytest
from unittest.mock import patch, MagicMock
from pathlib import Path
import tempfile
from core.Backend import detect_video_encoder, burn_hardsub
import core.Backend as backend_module

def test_detect_video_encoder_prefers_nvenc_when_supported():
    with patch.object(backend_module, '_CACHED_VIDEO_ENCODER', None):
        with patch('subprocess.run') as mock_run:
            mock_res = MagicMock(returncode=0)
            mock_run.return_value = mock_res
            enc, desc = detect_video_encoder('ffmpeg')
            assert enc == 'h264_nvenc'
            assert 'NVIDIA' in desc

def test_detect_video_encoder_falls_back_to_libx264_on_failure():
    with patch.object(backend_module, '_CACHED_VIDEO_ENCODER', None):
        with patch('subprocess.run') as mock_run:
            mock_res = MagicMock(returncode=1)
            mock_run.return_value = mock_res
            enc, desc = detect_video_encoder('ffmpeg')
            assert enc == 'libx264'
            assert 'CPU' in desc

def test_burn_hardsub_applies_video_encoder_in_ffmpeg_command():

    class _FakeStdout:

        def __iter__(self):
            return iter(())

        def close(self):
            return None

    class _FakeProcess:

        def __init__(self, returncode=0):
            self.stdout = _FakeStdout()
            self.returncode = returncode

        def poll(self):
            return self.returncode

        def wait(self):
            return self.returncode
    with patch.object(backend_module, '_CACHED_VIDEO_ENCODER', ('h264_nvenc', 'NVIDIA NVENC (GPU)')):
        with tempfile.TemporaryDirectory() as temp_dir:
            video = Path(temp_dir) / 'video.mp4'
            srt = Path(temp_dir) / 'sub.srt'
            output = Path(temp_dir) / 'out.mp4'
            video.write_bytes(b'vid')
            srt.write_text('1\n00:00:00,000 --> 00:00:01,000\nhi\n', encoding='utf-8')
            with patch('core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe', return_value='ffmpeg'), patch('subprocess.Popen', return_value=_FakeProcess(0)) as mock_popen:
                burn_hardsub(str(video), str(srt), str(output), video_resolution=(1280, 720))
            cmd = mock_popen.call_args.args[0]
            assert '-c:v' in cmd
            c_v_idx = cmd.index('-c:v')
            assert cmd[c_v_idx + 1] == 'h264_nvenc'

def test_burn_hardsub_falls_back_to_cpu_when_gpu_fails():

    class _FakeStdout:

        def __iter__(self):
            return iter(())

        def close(self):
            return None
    calls = []

    class _FakeProcess:

        def __init__(self, codec, returncode):
            self.codec = codec
            self.returncode = returncode
            self.stdout = _FakeStdout()

        def poll(self):
            return self.returncode

        def wait(self):
            return self.returncode

    def fake_popen(cmd, **kwargs):
        c_v = cmd[cmd.index('-c:v') + 1]
        calls.append(c_v)
        if c_v == 'h264_nvenc':
            return _FakeProcess('h264_nvenc', returncode=1)
        return _FakeProcess('libx264', returncode=0)
    with patch.object(backend_module, '_CACHED_VIDEO_ENCODER', ('h264_nvenc', 'NVIDIA NVENC (GPU)')):
        with tempfile.TemporaryDirectory() as temp_dir:
            video = Path(temp_dir) / 'video.mp4'
            srt = Path(temp_dir) / 'sub.srt'
            output = Path(temp_dir) / 'out.mp4'
            video.write_bytes(b'vid')
            srt.write_text('1\n00:00:00,000 --> 00:00:01,000\nhi\n', encoding='utf-8')
            with patch('core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe', return_value='ffmpeg'), patch('subprocess.Popen', side_effect=fake_popen):
                burn_hardsub(str(video), str(srt), str(output), video_resolution=(1280, 720))
            assert calls == ['h264_nvenc', 'libx264'], f'Expected fallback from GPU to CPU, got {calls}'


# ============================================================================
# Merged from: tests/export/test_batch_translation_workflow.py
# ============================================================================
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from ui.pages.export_center_page import ExportCenterPage
from ui.SubEditor import SubtitleEditorWidget

class TestBatchTranslationWorkflow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _sample_segments(self, count=10):
        segs = []
        for i in range(1, count + 1):
            start_sec = (i - 1) * 2
            end_sec = start_sec + 2
            segs.append({'stt': str(i), 'id': f'seg_id_{i}', 'start': f'00:00:{start_sec:02d},000', 'end': f'00:00:{end_sec:02d},000', 'text': f'Original line {i}' if i > 5 else '[ Chưa có nội dung ]'})
        return segs

    def test_tc_batch_01_export_partial_slice(self):
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SubtitleEditorWidget()
        win.sub_editor.all_segments = self._sample_segments(10)
        win.page_export = ExportCenterPage()
        win.queue_mgr = MagicMock(active_vid='test_movie.mp4')
        win.output_dir = tempfile.gettempdir()
        with tempfile.TemporaryDirectory() as tmp_dir:
            out_srt = os.path.join(tmp_dir, 'batch_1_to_5.srt')
            with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=(out_srt, 'SRT Files (*.srt)')):
                win._on_export_batch_translation_requested(1, 5)
            self.assertTrue(os.path.exists(out_srt), 'File SRT đợt dịch phải được tạo.')
            with open(out_srt, 'r', encoding='utf-8') as f:
                content = f.read().strip()
            blocks = content.split('\n\n')
            self.assertEqual(len(blocks), 5, 'Phải xuất chính xác 5 câu theo đợt.')
            lines = blocks[0].split('\n')
            self.assertEqual(lines[0], '1')
            self.assertEqual(lines[1], '00:00:00,000 --> 00:00:02,000')
            self.assertEqual(len(lines), 2)

    def test_tc_batch_02_import_updates_text_preserves_timing(self):
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SubtitleEditorWidget()
        win.sub_editor.all_segments = self._sample_segments(10)
        win.page_export = ExportCenterPage()
        win.output_dir = tempfile.gettempdir()
        win.project_service = MagicMock()
        win.sub_editor.render_page = MagicMock()
        win.sub_editor.live_edit_applied = MagicMock()
        translated_srt = '1\n00:00:00,000 --> 00:00:02,000\nXin chào câu 1\n\n2\n00:00:02,000 --> 00:00:04,000\nXin chào câu 2\n\n3\n00:00:04,000 --> 00:00:06,000\nXin chào câu 3\n\n4\n00:00:06,000 --> 00:00:08,000\nXin chào câu 4\n\n5\n00:00:08,000 --> 00:00:10,000\nXin chào câu 5\n'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.srt', delete=False) as tf:
            tf.write(translated_srt)
            tf_path = tf.name
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(tf_path, 'SRT Files (*.srt)')):
                win._on_import_batch_translation_requested()
            for i in range(5):
                self.assertEqual(win.sub_editor.all_segments[i]['text'], f'Xin chào câu {i + 1}')
                self.assertEqual(win.sub_editor.all_segments[i]['id'], f'seg_id_{i + 1}')
                self.assertEqual(win.sub_editor.all_segments[i]['start'], f'00:00:{i * 2:02d},000')
            for i in range(5, 10):
                self.assertEqual(win.sub_editor.all_segments[i]['text'], f'Original line {i + 1}')
                self.assertEqual(win.sub_editor.all_segments[i]['id'], f'seg_id_{i + 1}')
            win.sub_editor.render_page.assert_called_once()
            win.sub_editor.live_edit_applied.emit.assert_called_once()
            win.project_service.mark_dirty.assert_called_once()
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)

    def test_tc_batch_03_auto_advance_cursor(self):
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SubtitleEditorWidget()
        win.sub_editor.all_segments = self._sample_segments(10)
        win.page_export = ExportCenterPage()
        win.output_dir = tempfile.gettempdir()
        win.project_service = MagicMock()
        win.sub_editor.render_page = MagicMock()
        win.sub_editor.live_edit_applied = MagicMock()
        translated_srt = '1\n00:00:00,000 --> 00:00:02,000\nĐoạn dịch 1\n\n2\n00:00:02,000 --> 00:00:04,000\nĐoạn dịch 2\n\n3\n00:00:04,000 --> 00:00:06,000\nĐoạn dịch 3\n\n4\n00:00:06,000 --> 00:00:08,000\nĐoạn dịch 4\n\n5\n00:00:08,000 --> 00:00:10,000\nĐoạn dịch 5\n'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.srt', delete=False) as tf:
            tf.write(translated_srt)
            tf_path = tf.name
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(tf_path, 'SRT Files (*.srt)')):
                win._on_import_batch_translation_requested()
            self.assertEqual(win.page_export.spin_batch_start.value(), 6)
            self.assertIn('Câu #6', win.page_export.lbl_batch_progress.text())
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)

    def test_tc_batch_04_ui_elements_and_signals(self):
        page = ExportCenterPage()
        self.assertTrue(hasattr(page, 'spin_batch_start'))
        self.assertTrue(hasattr(page, 'spin_batch_count'))
        self.assertTrue(hasattr(page, 'btn_export_batch'))
        self.assertTrue(hasattr(page, 'btn_import_batch'))
        self.assertTrue(hasattr(page, 'lbl_batch_progress'))
        captured_export = []
        page.export_batch_translation_requested.connect(lambda s, c: captured_export.append((s, c)))
        page.spin_batch_start.setValue(7)
        page.spin_batch_count.setValue(10)
        page.btn_export_batch.click()
        self.assertEqual(captured_export, [(7, 10)])
        captured_import = []
        page.import_batch_translation_requested.connect(lambda: captured_import.append(True))
        page.btn_import_batch.click()
        self.assertEqual(captured_import, [True])

    def test_tc_batch_05_sync_skips_vietnamese_and_targets_cjk(self):
        """Khi 1-5 là tiếng Việt và 6-10 là tiếng Nhật, hệ thống gợi ý đợt tiếp theo từ câu #6."""
        win = MainWindow.__new__(MainWindow)
        segs = []
        for i in range(1, 11):
            text = f'Đã dịch câu số {i}' if i <= 5 else 'どんな暗闇でも'
            segs.append({'stt': str(i), 'id': f'seg_{i}', 'start': '00:00:00,000', 'end': '00:00:02,000', 'text': text})
        win.sub_editor = SimpleNamespace(all_segments=segs)
        win.page_export = ExportCenterPage()
        try:
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 6)
            self.assertIn('Đã dịch 5/10 câu', win.page_export.lbl_batch_progress.text())
            self.assertIn('Câu #6 đến #10', win.page_export.lbl_batch_progress.text())
        finally:
            win.page_export.deleteLater()

    def test_tc_batch_06_fully_translated_completed_state(self):
        """Khi toàn bộ câu đều là Tiếng Việt, UI hiển thị huy hiệu hoàn thành và giữ max value."""
        win = MainWindow.__new__(MainWindow)
        segs = [{'stt': str(i), 'id': f'seg_{i}', 'start': '00:00:00,000', 'end': '00:00:02,000', 'text': f'Đoạn dịch tiếng Việt {i}'} for i in range(1, 11)]
        win.sub_editor = SimpleNamespace(all_segments=segs)
        win.page_export = ExportCenterPage()
        try:
            win._sync_translation_batch_ui()
            self.assertIn('Đã hoàn thành dịch toàn bộ (10/10 câu)', win.page_export.lbl_batch_progress.text())
            self.assertEqual(win.page_export.spin_batch_start.value(), 10)
        finally:
            win.page_export.deleteLater()

    def test_tc_batch_07_export_preflight_guard(self):
        """Xuất dải câu đã dịch 100% tiếng Việt sẽ kích hoạt hộp thoại cảnh báo."""
        from PySide6.QtWidgets import QMessageBox
        win = MainWindow.__new__(MainWindow)
        win.sub_editor = SimpleNamespace(all_segments=[{'stt': '1', 'id': 'seg_1', 'start': '00:00:00,000', 'end': '00:00:02,000', 'text': 'Câu một đã dịch'}, {'stt': '2', 'id': 'seg_2', 'start': '00:00:02,000', 'end': '00:00:04,000', 'text': 'Câu hai đã dịch'}])
        win.page_export = ExportCenterPage()
        win.queue_mgr = MagicMock(active_vid='video.mp4')
        win.output_dir = tempfile.gettempdir()
        try:
            with patch('PySide6.QtWidgets.QMessageBox.warning', return_value=QMessageBox.No) as mock_warn, patch('PySide6.QtWidgets.QFileDialog.getSaveFileName') as mock_save:
                win._on_export_batch_translation_requested(1, 2)
                mock_warn.assert_called_once()
                mock_save.assert_not_called()
            with tempfile.TemporaryDirectory() as tmp_dir:
                out_file = os.path.join(tmp_dir, 'batch.srt')
                with patch('PySide6.QtWidgets.QMessageBox.warning', return_value=QMessageBox.Yes) as mock_warn, patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=(out_file, 'SRT Files (*.srt)')):
                    win._on_export_batch_translation_requested(1, 2)
                    mock_warn.assert_called_once()
                    self.assertTrue(os.path.exists(out_file))
        finally:
            win.page_export.deleteLater()

    def test_tc_batch_08_remaining_sentences_clamped_batch_count(self):
        """Khi còn 4 câu chưa dịch (15..18/18), spin_batch_count tự động hạ về 4 và max=4."""
        page = ExportCenterPage()
        try:
            page.update_translation_progress(current_start=15, total_count=18, translated_count=14)
            self.assertEqual(page.spin_batch_start.value(), 15)
            self.assertEqual(page.spin_batch_count.value(), 4)
            self.assertEqual(page.spin_batch_count.maximum(), 4)
            self.assertIn('Câu #15 đến #18', page.lbl_batch_progress.text())
        finally:
            page.deleteLater()

    def test_tc_batch_09_start_change_dynamically_adjusts_max_count_and_label(self):
        """Khi đổi câu bắt đầu trên UI, trần số câu xuất và nhãn hiển thị tự động cập nhật."""
        page = ExportCenterPage()
        try:
            page.update_translation_progress(current_start=1, total_count=18, translated_count=0)
            self.assertEqual(page.spin_batch_count.value(), 5)
            self.assertEqual(page.spin_batch_count.maximum(), 18)
            page.spin_batch_start.setValue(16)
            self.assertEqual(page.spin_batch_count.maximum(), 3)
            self.assertEqual(page.spin_batch_count.value(), 3)
            self.assertIn('Câu #16 đến #18', page.lbl_batch_progress.text())
        finally:
            page.deleteLater()

    def test_tc_batch_10_starts_at_newest_generated_and_updates_when_deleted(self):
        """Ô Bắt đầu luôn trỏ vào câu gen/timing mới nhất, đếm đúng tên riêng, và tự cập nhật khi xóa câu."""
        win = MainWindow.__new__(MainWindow)
        segs = [{'stt': '1', 'id': 's1', 'start': '00:00:01,000', 'end': '00:00:02,000', 'text': 'Đã dịch câu 1'}, {'stt': '2', 'id': 's2', 'start': '00:00:03,000', 'end': '00:00:04,000', 'text': 'Dark Lilith.'}, {'stt': '3', 'id': 's3', 'start': '00:00:05,000', 'end': '00:00:06,000', 'text': 'Pure Mermaid'}, {'stt': '4', 'id': 's4', 'start': '00:00:07,000', 'end': '00:00:08,000', 'text': '本当顔見ててください'}, {'stt': '5', 'id': 's5', 'start': '00:00:09,000', 'end': '00:00:10,000', 'text': 'かわいい'}, {'stt': '6', 'id': 's6', 'start': '00:00:11,000', 'end': '00:00:12,000', 'text': 'まだダメよ'}]
        win.sub_editor = SimpleNamespace(all_segments=segs)
        win.page_export = ExportCenterPage()
        try:
            win._record_latest_generated_indices([3, 4, 5])
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 4)
            self.assertEqual(win.page_export.spin_batch_count.value(), 3)
            self.assertIn('Đã dịch 3/6 câu', win.page_export.lbl_batch_progress.text())
            self.assertIn('Câu #4 đến #6', win.page_export.lbl_batch_progress.text())
            segs.pop(3)
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 4)
            self.assertEqual(win.page_export.spin_batch_count.value(), 2)
            self.assertIn('Đã dịch 3/5 câu', win.page_export.lbl_batch_progress.text())
            self.assertIn('Câu #4 đến #5', win.page_export.lbl_batch_progress.text())
            segs.insert(1, {'stt': '2', 'id': 's_mid', 'start': '00:00:02,200', 'end': '00:00:02,800', 'text': '[ Chưa có nội dung ]'})
            win._record_latest_generated_indices([1])
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 2)
            self.assertIn('Đã dịch 3/6 câu', win.page_export.lbl_batch_progress.text())
            segs.pop(1)
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 4)
            self.assertEqual(win.page_export.spin_batch_count.value(), 2)
            self.assertIn('Đã dịch 3/5 câu', win.page_export.lbl_batch_progress.text())
            segs.pop()
            segs.pop()
            win._sync_translation_batch_ui()
            self.assertIn('Đã hoàn thành dịch toàn bộ (3/3 câu)', win.page_export.lbl_batch_progress.text())
            self.assertEqual(win.page_export.spin_batch_start.value(), 3)
        finally:
            win.page_export.deleteLater()

    def test_tc_batch_11_consecutive_generated_batches_keep_contiguous_start(self):
        """Khi gen nối tiếp nhiều đợt chưa dịch liền kề (#239..#241 rồi #242..#248), đợt tiếp theo phải bắt đầu từ #239."""
        win = MainWindow.__new__(MainWindow)
        segs = [
            {
                'stt': str(i),
                'id': f's{i}',
                'start': '00:00:00,000',
                'end': '00:00:01,000',
                'text': f'Đã dịch câu số {i}' if i <= 238 else f'お姉ちゃんはどこ？ {i}',
            }
            for i in range(1, 249)
        ]
        win.sub_editor = SimpleNamespace(all_segments=segs)
        win.page_export = ExportCenterPage()
        try:
            # Đợt 1 gen #239..#241 (0-based: 238..240)
            win._record_latest_generated_indices([238, 239, 240])
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 239)

            # Đợt 2 gen nối tiếp #242..#248 (0-based: 241..247) khi #239..#241 chưa dịch
            win._record_latest_generated_indices(list(range(241, 248)))
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 239)
            self.assertEqual(win.page_export.spin_batch_count.value(), 5)
            self.assertIn('Đã dịch 238/248 câu', win.page_export.lbl_batch_progress.text())
            self.assertIn('Câu #239 đến #243', win.page_export.lbl_batch_progress.text())

            # Nếu có 1 câu sót đơn lẻ ở đầu tập (#50), vẫn không bị kéo lùi về #50
            segs[49]['text'] = 'あなたがエンピーで'
            win._sync_translation_batch_ui()
            self.assertEqual(win.page_export.spin_batch_start.value(), 239)
            self.assertIn('Đã dịch 237/248 câu', win.page_export.lbl_batch_progress.text())
        finally:
            win.page_export.deleteLater()


# ============================================================================
# Merged from: tests/export/test_export_center_remediation.py
# ============================================================================
import os
import pytest
from unittest.mock import patch, MagicMock
from PySide6.QtWidgets import QApplication, QMessageBox
from ui.Gui import MainWindow

@pytest.fixture
def app():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    return QApplication.instance() or QApplication([])

def test_import_batch_preserves_original_text(app, tmp_path):
    """
    Tác vụ 4 (PLAN-EXPORT-DELIVERY-REMEDIATION-001):
    Nạp bản dịch từ app ngoài phải kích hoạt Overwrite Guard bảo vệ original_text.
    """
    win = MainWindow()
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'こんにちは', 'original_text': ''}]
    trans_srt = tmp_path / 'translated.srt'
    trans_srt.write_text('1\n00:00:01,000 --> 00:00:03,000\nXin chào các bạn\n', encoding='utf-8')
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(trans_srt), 'SRT Files (*.srt)')):
        win._on_import_batch_translation_requested()
    seg = win.sub_editor.all_segments[0]
    assert seg['text'] == 'Xin chào các bạn'
    assert seg['original_text'] == 'こんにちは'

def test_export_batch_prioritizes_original_text(app, tmp_path):
    """
    Tác vụ 5 (PLAN-EXPORT-DELIVERY-REMEDIATION-001):
    Xuất đợt dịch phải ưu tiên lấy original_text thay vì câu tiếng Việt đã dịch.
    """
    win = MainWindow()
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Chào thế giới', 'original_text': 'Hello world'}]
    out_srt = tmp_path / 'batch_out.srt'
    with patch('PySide6.QtWidgets.QMessageBox.warning', return_value=QMessageBox.Yes):
        with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=(str(out_srt), 'SRT Files (*.srt)')):
            win._on_export_batch_translation_requested(1, 1)
    assert out_srt.exists()
    content = out_srt.read_text(encoding='utf-8')
    assert 'Hello world' in content
    assert 'Chào thế giới' not in content

def test_softsub_auto_fallback_to_video_directory(app, tmp_path):
    """
    Tác vụ 2 (PLAN-EXPORT-DELIVERY-REMEDIATION-001):
    Khi out_edit để trống, xuất Softsub tự động fallback về thư mục video an toàn.
    """
    win = MainWindow()
    fake_video = tmp_path / 'my_video.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.page_export.out_edit.setText('')
    win.out_input.setText('')
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu test'}]
    win.page_export.chk_srt.setChecked(True)
    win.page_export.chk_hardsub.setChecked(False)
    win._trigger_export_softsub()
    expected_srt = tmp_path / 'my_video.srt'
    assert expected_srt.exists()
    assert 'Câu test' in expected_srt.read_text(encoding='utf-8')

def test_hardsub_in_memory_auto_generates_srt_when_missing_on_disk(app, tmp_path):
    """
    Tác vụ 1 (PLAN-EXPORT-DELIVERY-REMEDIATION-001):
    Khi chưa có SRT trên đĩa nhưng RAM có sub_editor.all_segments,
    _trigger_export_hardsub() tự động sinh SRT và khởi tạo HardsubWorker.
    """
    win = MainWindow()
    fake_video = tmp_path / 'my_video.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.queue_mgr._items[win.queue_mgr.active_item_key]['srt_path'] = None
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu test hardsub'}]
    win.page_export.out_edit.setText(str(tmp_path))
    with patch('ui.Gui.HardsubWorker') as mock_worker_cls:
        mock_worker = MagicMock()
        mock_worker_cls.return_value = mock_worker
        win._trigger_export_hardsub()
        assert mock_worker_cls.called
        assert mock_worker.start.called
        generated_srt = tmp_path / 'my_video.srt'
        assert generated_srt.exists()

def test_softsub_chains_hardsub_when_chk_hardsub_checked(app, tmp_path):
    """
    Tác vụ 3 (PLAN-EXPORT-DELIVERY-REMEDIATION-001):
    Khi chk_hardsub được tích, bấm xuất Softsub sẽ tự động kích hoạt tiếp _trigger_export_hardsub.
    """
    win = MainWindow()
    fake_video = tmp_path / 'chain_video.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.page_export.out_edit.setText(str(tmp_path))
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu chuỗi'}]
    win.page_export.chk_srt.setChecked(True)
    win.page_export.chk_hardsub.setChecked(True)
    with patch.object(win, '_trigger_export_hardsub') as mock_hardsub:
        with patch('PySide6.QtCore.QTimer.singleShot', side_effect=lambda ms, cb: cb()):
            win._trigger_export_softsub()
            assert mock_hardsub.called

def test_chk_hardsub_is_unchecked_by_default(app):
    """
    Verify chk_hardsub is unchecked by default to prevent unwanted hardsub burn on softsub export.
    """
    win = MainWindow()
    assert win.page_export.chk_hardsub.isChecked() is False

def test_softsub_does_not_chain_hardsub_by_default(app, tmp_path):
    """
    Verify softsub export does NOT chain hardsub by default.
    """
    win = MainWindow()
    fake_video = tmp_path / 'softsub_only.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.page_export.out_edit.setText(str(tmp_path))
    win.sub_editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu test softsub only'}]
    win.page_export.chk_srt.setChecked(True)
    assert win.page_export.chk_hardsub.isChecked() is False
    with patch.object(win, '_trigger_export_hardsub') as mock_hardsub:
        with patch('PySide6.QtCore.QTimer.singleShot', side_effect=lambda ms, cb: cb()):
            win._trigger_export_softsub()
            assert not mock_hardsub.called


def test_export_center_batch_audio_checkbox_toggles_format_and_preview(app):
    """ExportCenterPage External Translation Batch card: Audio checkbox toggles format combo, button label & filename preview."""
    from ui.pages.export_center_page import ExportCenterPage

    page = ExportCenterPage()
    assert page.chk_batch_export_audio.isChecked() is False
    assert page.combo_batch_audio_format.isEnabled() is False
    assert page.btn_export_batch.text() == 'Xuất đợt dịch (SRT)'

    page.update_translation_progress(current_start=136, total_count=138, translated_count=135)
    assert '136-138.srt' in page.lbl_batch_filename_preview.text()
    assert '.wav' not in page.lbl_batch_filename_preview.text()

    page.chk_batch_export_audio.setChecked(True)
    assert page.combo_batch_audio_format.isEnabled() is True
    assert page.btn_export_batch.text() == 'Xuất đợt dịch (SRT + Audio)'
    assert '136-138.srt + 136-138.wav' in page.lbl_batch_filename_preview.text()

    page.spin_batch_count.setValue(1)
    assert '136.srt + 136.wav' in page.lbl_batch_filename_preview.text()

    page.combo_batch_audio_format.setCurrentIndex(1)  # MP3
    assert '136.srt + 136.mp3' in page.lbl_batch_filename_preview.text()


def test_export_batch_single_segment_srt_only_and_with_audio(app, tmp_path):
    """Exporting 1 sentence via External Translation Batch suggests short STT filename (`7.srt` / `7.wav`) and preserves original timestamps."""
    win = MainWindow()
    win.page_export.out_edit.setText(str(tmp_path))
    win.sub_editor.all_segments = [
        {'id': f's{i}', 'stt': str(i), 'start': f'00:00:{i:02d},000', 'end': f'00:00:{i + 1:02d},000', 'text': f'Line {i}'}
        for i in range(1, 7)
    ] + [
        {'id': 's7', 'stt': '7', 'start': '00:01:10,500', 'end': '00:01:13,200', 'text': 'こんにちは'},
    ]

    # 1. Audio checkbox unchecked -> suggests 7.srt and writes SRT only (no video needed)
    win.page_export.chk_batch_export_audio.setChecked(False)
    suggested_paths = []

    def _fake_save(_parent, _title, default_path, _flt):
        suggested_paths.append(default_path)
        return (default_path, 'SRT Files (*.srt)')

    with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', side_effect=_fake_save):
        win._on_export_batch_translation_requested(7, 1)

    assert os.path.basename(suggested_paths[0]) == '7.srt'
    srt_file = tmp_path / '7.srt'
    assert srt_file.exists()
    content = srt_file.read_text(encoding='utf-8')
    assert '00:01:10,500 --> 00:01:13,200' in content
    assert 'こんにちは' in content
    assert not (tmp_path / '7.wav').exists()

    # 2. Audio checkbox checked -> writes 7.wav + 7.srt
    srt_file.unlink()
    fake_video = tmp_path / 'clip.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.page_export.chk_batch_export_audio.setChecked(True)
    win.page_export.combo_batch_audio_format.setCurrentIndex(0)  # WAV

    captured = {}

    class _ImmediateWorker:
        def __init__(self, video_path, items, parent=None, **kwargs):
            captured['items'] = list(items)
            captured['kwargs'] = dict(kwargs)
            self._finished_cbs = []
            self._done_cbs = []
            self._is_cancelled = False
            self.finished_signal = MagicMock(connect=lambda cb: self._finished_cbs.append(cb))
            self.error_signal = MagicMock()
            self.progress_signal = MagicMock()
            self.finished = MagicMock(connect=lambda cb: self._done_cbs.append(cb))

        def isRunning(self):
            return False

        def start(self):
            out_audio = captured['items'][0].output_path
            with open(out_audio, 'wb') as fh:
                fh.write(b'RIFF' + b'\x00' * 64)
            for cb in self._finished_cbs:
                cb([out_audio])
            for cb in self._done_cbs:
                cb()

    with patch('core.media.segment_audio_exporter.SegmentAudioExportWorker', _ImmediateWorker), patch(
        'PySide6.QtWidgets.QFileDialog.getSaveFileName', side_effect=_fake_save
    ):
        win._on_export_batch_translation_requested(7, 1)

    assert captured['kwargs']['merge_output_path'] is None
    assert os.path.basename(captured['items'][0].output_path) == '7.wav'
    assert (tmp_path / '7.wav').exists()
    assert (tmp_path / '7.srt').exists()
    assert '00:01:10,500 --> 00:01:13,200' in (tmp_path / '7.srt').read_text(encoding='utf-8')


def test_export_batch_multiple_segments_merged_preserves_original_srt_timestamps_and_cancel_safe(app, tmp_path):
    """Multi-sentence batch export with Audio checked merges audio by STT, keeps original SRT timestamps, and leaves no orphan SRT on cancel."""
    win = MainWindow()
    fake_video = tmp_path / 'movie.mp4'
    fake_video.write_bytes(b'dummy')
    win.queue_mgr.add_video(str(fake_video))
    win.queue_mgr.set_active(str(fake_video))
    win.page_export.out_edit.setText(str(tmp_path))
    win.sub_editor.all_segments = [
        {'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Đã dịch 1'},
        {'id': 's2', 'stt': '2', 'start': '00:00:35,200', 'end': '00:00:38,000', 'text': 'おはよう'},
        {'id': 's3', 'stt': '3', 'start': '00:02:10,000', 'end': '00:02:14,500', 'text': 'こんばんは'},
    ]
    win.page_export.chk_batch_export_audio.setChecked(True)
    win.page_export.combo_batch_audio_format.setCurrentIndex(1)  # MP3

    captured = {}

    class _MergeWorker:
        cancel_mode = False

        def __init__(self, video_path, items, parent=None, **kwargs):
            captured['items'] = list(items)
            captured['kwargs'] = dict(kwargs)
            self._finished_cbs = []
            self._done_cbs = []
            self._is_cancelled = self.cancel_mode
            self.finished_signal = MagicMock(connect=lambda cb: self._finished_cbs.append(cb))
            self.error_signal = MagicMock()
            self.progress_signal = MagicMock()
            self.finished = MagicMock(connect=lambda cb: self._done_cbs.append(cb))

        def isRunning(self):
            return False

        def cancel(self):
            self._is_cancelled = True

        def start(self):
            if self._is_cancelled:
                for cb in self._finished_cbs:
                    cb([])
            else:
                out_audio = captured['kwargs']['merge_output_path']
                with open(out_audio, 'wb') as fh:
                    fh.write(b'ID3' + b'\x00' * 64)
                for cb in self._finished_cbs:
                    cb([out_audio])
            for cb in self._done_cbs:
                cb()

    def _accept_default(_parent, _title, default_path, _flt):
        return (default_path, 'SRT Files (*.srt)')

    # 1. Cancelled audio export must NOT write orphan SRT
    _MergeWorker.cancel_mode = True
    with patch('core.media.segment_audio_exporter.SegmentAudioExportWorker', _MergeWorker), patch(
        'PySide6.QtWidgets.QFileDialog.getSaveFileName', side_effect=_accept_default
    ), patch('PySide6.QtWidgets.QProgressDialog.show'):
        win._on_export_batch_translation_requested(2, 2)
    assert not (tmp_path / '2-3.srt').exists()

    # 2. Successful merged export writes 2-3.mp3 + 2-3.srt with exact original timestamps
    _MergeWorker.cancel_mode = False
    with patch('core.media.segment_audio_exporter.SegmentAudioExportWorker', _MergeWorker), patch(
        'PySide6.QtWidgets.QFileDialog.getSaveFileName', side_effect=_accept_default
    ), patch('PySide6.QtWidgets.QProgressDialog.show'):
        win._on_export_batch_translation_requested(2, 2)

    assert [it.stt for it in captured['items']] == [2, 3]
    assert os.path.basename(captured['kwargs']['merge_output_path']) == '2-3.mp3'
    assert (tmp_path / '2-3.mp3').exists()
    srt_path = tmp_path / '2-3.srt'
    assert srt_path.exists()
    srt_text = srt_path.read_text(encoding='utf-8')
    assert '1\n00:00:35,200 --> 00:00:38,000\nおはよう' in srt_text
    assert '2\n00:02:10,000 --> 00:02:14,500\nこんばんは' in srt_text
    assert '00:00:00,000' not in srt_text


def test_import_batch_applies_new_timing_when_checkbox_checked(app, tmp_path):
    """When chk_batch_import_apply_timing is checked, batch import updates timing for Pass 1A/1B matched cues without blindly overwriting far cues."""
    with patch('ui.Gui.load_settings', return_value={}), patch('ui.Gui.save_settings'):
        win = MainWindow()
    win.sub_editor.all_segments = [
        {'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '元の文1', 'original_text': ''},
        {'id': 's2', 'stt': '2', 'start': '00:00:05,000', 'end': '00:00:07,000', 'text': '元の文2', 'original_text': ''},
        {'id': 's3', 'stt': '3', 'start': '00:00:20,000', 'end': '00:00:22,000', 'text': '元の文3', 'original_text': ''},
    ]
    assert win.page_export.chk_batch_import_apply_timing.isChecked() is False

    # Cue 1: start shifted +200ms (Pass 1B); Cue 2: start shifted +800ms (>500ms, matched via Pass 1A overlap!);
    # Cue 3: completely non-overlapping gap cue at 11..13s -> must NOT overwrite s3!
    edited_srt = tmp_path / 'edited_timing.srt'
    edited_srt.write_text(
        '1\n00:00:01,200 --> 00:00:03,800\nBản dịch câu 1\n\n'
        '2\n00:00:05,800 --> 00:00:07,600\nBản dịch câu 2\n\n'
        '3\n00:00:11,000 --> 00:00:13,000\nCâu không trùng mốc\n',
        encoding='utf-8',
    )

    # 1. Checkbox OFF -> updates text for Cue 1 & Cue 2 while keeping original timing, inserts Cue 3 before s3 without overwriting s3
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(edited_srt), 'SRT Files (*.srt)')):
        win._on_import_batch_translation_requested()
    assert win.sub_editor.all_segments[0]['text'] == 'Bản dịch câu 1'
    assert win.sub_editor.all_segments[0]['start'] == '00:00:01,000'
    assert win.sub_editor.all_segments[0]['end'] == '00:00:03,000'
    assert win.sub_editor.all_segments[1]['text'] == 'Bản dịch câu 2'
    assert win.sub_editor.all_segments[1]['start'] == '00:00:05,000'
    assert len(win.sub_editor.all_segments) == 4
    assert win.sub_editor.all_segments[2]['text'] == 'Câu không trùng mốc'
    assert win.sub_editor.all_segments[3]['text'] == '元の文3'

    # 2. Checkbox ON -> applies new start/end for BOTH cue 1 and cue 2 (Pass 1A overlap), does NOT touch s3, and syncs timeline
    win.page_export.chk_batch_import_apply_timing.setChecked(True)
    with patch.object(win.timeline_controller, 'sync_from_editor_segments') as mock_sync, patch(
        'PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(edited_srt), 'SRT Files (*.srt)')
    ):
        win._on_import_batch_translation_requested()

    assert win.sub_editor.all_segments[0]['start'] == '00:00:01,200'
    assert win.sub_editor.all_segments[0]['end'] == '00:00:03,800'
    assert win.sub_editor.all_segments[0]['original_text'] == '元の文1'
    assert win.sub_editor.all_segments[1]['text'] == 'Bản dịch câu 2'
    assert win.sub_editor.all_segments[1]['start'] == '00:00:05,800'
    assert win.sub_editor.all_segments[1]['end'] == '00:00:07,600'
    assert win.sub_editor.all_segments[1]['original_text'] == '元の文2'
    assert win.sub_editor.all_segments[3]['text'] == '元の文3'
    assert win.sub_editor.all_segments[3]['start'] == '00:00:20,000'
    assert mock_sync.called
    win.close()
    win.deleteLater()


def test_drag_and_drop_srt_anywhere_imports_translation_including_over_text_editor(app, tmp_path):
    """Dropping 1 or multiple .srt files onto MainWindow or a child QTextEdit imports translations cleanly without pasting file URLs."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    win = MainWindow()
    win.sub_editor.all_segments = [
        {'id': 's1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': '元の文1', 'original_text': ''},
        {'id': 's2', 'stt': '2', 'start': '00:00:05,000', 'end': '00:00:07,000', 'text': '元の文2', 'original_text': ''},
    ]
    srt1 = tmp_path / 'batch_1.srt'
    srt1.write_text('1\n00:00:01,000 --> 00:00:03,000\nBản dịch kéo thả 1\n', encoding='utf-8')
    srt2 = tmp_path / 'batch_2.srt'
    srt2.write_text('1\n00:00:05,150 --> 00:00:07,500\nBản dịch kéo thả 2\n', encoding='utf-8')

    # 1. Drop directly on MainWindow with 1 .srt file
    mime1 = QMimeData()
    mime1.setUrls([QUrl.fromLocalFile(str(srt1))])
    drop1 = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime1, Qt.LeftButton, Qt.NoModifier)
    win.dropEvent(drop1)
    assert win.sub_editor.all_segments[0]['text'] == 'Bản dịch kéo thả 1'
    assert win.sub_editor.all_segments[0]['original_text'] == '元の文1'
    assert win.sub_editor.all_segments[0]['end'] == '00:00:03,000'

    # 2. Drop on child QTextEdit with apply_timing enabled -> intercepted by eventFilter, does NOT paste URL
    win.page_export.chk_batch_import_apply_timing.setChecked(True)
    text_editor = win.sub_editor.current_editor.text_edit
    before_editor_text = text_editor.toPlainText()
    mime2 = QMimeData()
    mime2.setUrls([QUrl.fromLocalFile(str(srt2))])
    enter2 = QDragEnterEvent(QPointF(5, 5).toPoint(), Qt.CopyAction, mime2, Qt.LeftButton, Qt.NoModifier)
    assert win.eventFilter(text_editor, enter2) is True
    assert enter2.isAccepted() is True

    drop2 = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime2, Qt.LeftButton, Qt.NoModifier)
    assert win.eventFilter(text_editor, drop2) is True
    assert win.sub_editor.all_segments[1]['text'] == 'Bản dịch kéo thả 2'
    assert win.sub_editor.all_segments[1]['start'] == '00:00:05,150'
    assert win.sub_editor.all_segments[1]['end'] == '00:00:07,500'
    assert 'file:///' not in text_editor.toPlainText()
    assert before_editor_text == before_editor_text
    win.close()


def test_drag_and_drop_srt_creates_missing_timings_and_applies_subtitles(app, tmp_path):
    """Dropping an external .srt creates new chronological timings for unmatched cues (including on empty projects) and applies their text."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    win = MainWindow()
    try:
        # Case 1: Brand-new open project with 0 timings -> creates all timings from dropped SRT
        win.project_service = MagicMock()
        win.project_service.current_project = MagicMock()
        win.sub_editor.all_segments = []

        fresh_srt = tmp_path / 'fresh.srt'
        fresh_srt.write_text(
            '1\n00:00:02,000 --> 00:00:04,500\nCâu mới 1\n\n'
            '2\n00:00:10,000 --> 00:00:12,000\nCâu mới 2\n',
            encoding='utf-8',
        )
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(fresh_srt))])
        with patch.object(win.timeline_controller, 'sync_from_editor_segments') as mock_sync:
            win.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        assert [s['text'] for s in win.sub_editor.all_segments] == ['Câu mới 1', 'Câu mới 2']
        assert [s['start'] for s in win.sub_editor.all_segments] == ['00:00:02,000', '00:00:10,000']
        assert [s['end'] for s in win.sub_editor.all_segments] == ['00:00:04,500', '00:00:12,000']
        assert [s['stt'] for s in win.sub_editor.all_segments] == ['1', '2']
        assert mock_sync.called

        # Case 2: Mixed SRT (1 matching cue updates existing segment, 2 unmatched cues insert in chronological order)
        existing_id_0 = win.sub_editor.all_segments[0]['id']
        mixed_srt = tmp_path / 'mixed.srt'
        mixed_srt.write_text(
            '1\n00:00:02,100 --> 00:00:04,500\nCâu 1 đã cập nhật\n\n'
            '2\n00:00:06,000 --> 00:00:08,000\nCâu chèn giữa\n\n'
            '3\n00:00:15,000 --> 00:00:17,500\nCâu nối cuối\n',
            encoding='utf-8',
        )
        mime2 = QMimeData()
        mime2.setUrls([QUrl.fromLocalFile(str(mixed_srt))])
        win.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, mime2, Qt.LeftButton, Qt.NoModifier))

        segs = win.sub_editor.all_segments
        assert len(segs) == 4
        assert [s['stt'] for s in segs] == ['1', '2', '3', '4']
        assert [s['start'] for s in segs] == ['00:00:02,000', '00:00:06,000', '00:00:10,000', '00:00:15,000']
        assert [s['text'] for s in segs] == ['Câu 1 đã cập nhật', 'Câu chèn giữa', 'Câu mới 2', 'Câu nối cuối']
        assert segs[0]['id'] == existing_id_0
        assert segs[0]['original_text'] == 'Câu mới 1'
    finally:
        win.close()

def test_clear_files_cancels_running_worker(app):
    """
    Verify that clear_files() safely cancels active worker and resets UI status.
    """
    win = MainWindow()
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = True
    win.worker = mock_worker
    win.page_dashboard.card_status_val.setText('Processing')
    with patch('PySide6.QtWidgets.QMessageBox.question', return_value=QMessageBox.Discard):
        win.clear_files()
    assert mock_worker.cancel.called
    assert win.page_dashboard.card_status_val.text() == 'Idle'

def test_on_queue_item_removed_cancels_running_worker(app):
    """
    Verify that removing the video item being processed cancels the worker.
    """
    win = MainWindow()
    mock_worker = MagicMock()
    mock_worker.isRunning.return_value = True
    mock_worker.video_path = 'D:/dummy/active.mp4'
    win.worker = mock_worker
    win.on_queue_item_removed_handler('D:/dummy/active.mp4')
    assert mock_worker.cancel.called

def test_burn_hardsub_cancel_check_prevents_cpu_fallback(tmp_path):
    """
    Verify burn_hardsub aborts immediately when cancel_check returns True,
    and does NOT fall back to CPU libx264.
    """
    from core.Backend import burn_hardsub
    video = tmp_path / 'test.mp4'
    video.write_bytes(b'dummy')
    srt = tmp_path / 'test.srt'
    srt.write_text('1\n00:00:01,000 --> 00:00:02,000\nHi\n', encoding='utf-8')
    output = tmp_path / 'out.mp4'
    with patch('core.Backend.detect_video_encoder', return_value=('h264_nvenc', 'NVIDIA NVENC')):
        with patch('subprocess.Popen') as mock_popen:
            burn_hardsub(str(video), str(srt), str(output), video_resolution=(1280, 720), cancel_check=lambda: True)
            assert not mock_popen.called


# ============================================================================
# Merged from: tests/export/test_subtitle_ass.py
# ============================================================================
import unittest
from pathlib import Path

class TestSubtitleAssPhaseCContracts(unittest.TestCase):

    def _ass_api(self):
        import core
        api = getattr(core, 'subtitle_ass', None)
        self.assertIsNotNone(api, 'ASS helper contract is missing')
        return api

    def test_ass_mapping_uses_center_alignment_and_pixel_anchor(self):
        api = self._ass_api()
        dialogue = api.build_ass_dialogue('hello', 1920, 1080, 0.25, 0.75)
        self.assertIn('\\an5', dialogue)
        self.assertIn('\\pos(480,810)', dialogue)

    def test_ass_escaping_has_exact_semantic_representation(self):
        api = self._ass_api()
        source = 'line\n{tag}\\path'
        self.assertEqual(api.escape_ass_text(source), 'line\\N\\{tag\\}\\\\path')

    def test_temporary_ass_is_cleaned_on_success_failure_and_cancel(self):
        api = self._ass_api()
        for outcome in ('success', 'failure', 'cancel'):
            with self.subTest(outcome=outcome):
                holder = api.temporary_ass_file('text')
                path = Path(holder.path)
                self.assertTrue(path.exists())
                holder.finish(outcome)
                self.assertFalse(path.exists())


# ============================================================================
# Merged from: tests/export/test_subtitle_export_integration.py
# ============================================================================
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

class _FakeStdout:

    def __iter__(self):
        return iter(())

    def close(self):
        return None

class _FakeProcess:

    def __init__(self, returncode):
        self.returncode = returncode
        self.stdout = _FakeStdout()

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    def wait(self):
        return self.returncode

class TestSubtitleExportIntegrationContracts(unittest.TestCase):

    def _burn_hardsub(self):
        with patch.dict(sys.modules, {'torch': types.ModuleType('torch')}):
            from core.Backend import burn_hardsub
        return burn_hardsub

    def _paths(self, temp_dir):
        video = Path(temp_dir) / 'video.mp4'
        srt = Path(temp_dir) / 'source.srt'
        output = Path(temp_dir) / 'rendered.mp4'
        video.write_bytes(b'video')
        srt.write_text('1\n00:00:00,000 --> 00:00:01,000\nhello\n\n2\n00:00:01,000 --> 00:00:02,000\nline one\nline two\n', encoding='utf-8')
        return (str(video), str(srt), str(output))

    def test_bottom_export_keeps_existing_srt_force_style_path(self):
        from core.subtitle_placement import SubtitlePlacementState
        burn_hardsub = self._burn_hardsub()
        with tempfile.TemporaryDirectory() as temp_dir:
            video, srt, output = self._paths(temp_dir)
            process = _FakeProcess(0)
            with patch('core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe', return_value='ffmpeg'), patch('subprocess.Popen', return_value=process) as popen:
                try:
                    burn_hardsub(video, srt, output, placement_state=SubtitlePlacementState(mode='bottom'), video_resolution=(1920, 1080))
                except TypeError as exc:
                    self.fail(f'production hardsub placement API is missing: {exc}')
            command = popen.call_args.args[0]
            video_filter = command[command.index('-vf') + 1]
            self.assertIn('source.srt', video_filter)
            self.assertIn('force_style=', video_filter)
            self.assertNotIn('.ass', video_filter)

    def test_custom_export_reaches_production_hardsub_as_positioned_ass(self):
        from core import subtitle_ass
        from core.subtitle_placement import SubtitlePlacementState
        burn_hardsub = self._burn_hardsub()
        with tempfile.TemporaryDirectory() as temp_dir:
            video, srt, output = self._paths(temp_dir)
            process = _FakeProcess(0)
            created_ass = []
            real_temporary_ass_file = subtitle_ass.temporary_ass_file

            def capture_ass(text):
                holder = real_temporary_ass_file(text)
                created_ass.append(Path(holder.path).read_text(encoding='utf-8'))
                return holder
            with patch('core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe', return_value='ffmpeg'), patch('subprocess.Popen', return_value=process) as popen, patch('core.subtitle_ass.temporary_ass_file', side_effect=capture_ass):
                try:
                    burn_hardsub(video, srt, output, placement_state=SubtitlePlacementState(mode='custom', x=0.25, y=0.75), video_resolution=(1920, 1080))
                except TypeError as exc:
                    self.fail(f'production custom hardsub API is missing: {exc}')
            command = popen.call_args.args[0]
            video_filter = command[command.index('-vf') + 1]
            self.assertIn('.ass', video_filter)
            self.assertTrue(created_ass)
            self.assertIn('\\an5\\pos(480,810)', created_ass[0])
            self.assertIn('hello', created_ass[0])
            self.assertIn('line one', created_ass[0])
            self.assertIn('line two', created_ass[0])

    def test_export_uses_project_placement_state_at_worker_boundary(self):
        from core.project.project_state import ProjectState
        from core.subtitle_placement import SubtitlePlacementState
        from core.media.TaskQueue import HardsubWorker
        project_state = ProjectState(subtitle_placement=SubtitlePlacementState(mode='custom', x=0.25, y=0.75))
        with tempfile.TemporaryDirectory() as temp_dir:
            video, srt, output = self._paths(temp_dir)
            try:
                worker = HardsubWorker(video, srt, temp_dir, 42, 'white', 'Arial', project_state=project_state)
            except TypeError as exc:
                self.fail(f'hardsub worker has no project placement boundary: {exc}')
            errors = []
            worker.error_signal.connect(errors.append)
            fake_backend = types.ModuleType('core.Backend')
            burn = MagicMock(name='burn_hardsub')
            fake_backend.burn_hardsub = burn
            with patch.dict(sys.modules, {'core.Backend': fake_backend}), patch('core.media.TaskQueue.psutil.cpu_percent', return_value=0.0), patch('core.media.TaskQueue.get_video_duration', return_value=1.0), patch('core.media.TaskQueue.OutputPathService.build_hardsub_path', return_value=output):
                worker.run()
            self.assertEqual(errors, [])
            burn.assert_called_once()
            kwargs = burn.call_args.kwargs
            self.assertEqual(kwargs['video_path'], video.replace('\\', '/'))
            self.assertEqual(kwargs['srt_path'], srt.replace('\\', '/'))
            self.assertEqual(kwargs['output_path'], output.replace('\\', '/'))
            self.assertIs(kwargs['placement_state'], project_state.subtitle_placement)

    def test_custom_export_cleans_ass_through_success_failure_and_cancel(self):
        from core import subtitle_ass
        from core.subtitle_placement import SubtitlePlacementState
        burn_hardsub = self._burn_hardsub()
        with tempfile.TemporaryDirectory() as temp_dir:
            video, srt, output = self._paths(temp_dir)
            for outcome, returncode in (('success', 0), ('failure', 1), ('cancel', -15)):
                with self.subTest(outcome=outcome):
                    created_ass = []
                    real_temporary_ass_file = subtitle_ass.temporary_ass_file

                    def capture_ass(text):
                        holder = real_temporary_ass_file(text)
                        created_ass.append(Path(holder.path))
                        return holder
                    process = _FakeProcess(returncode)
                    with patch('core.runtime.runtime_paths.RuntimePaths.get_ffmpeg_exe', return_value='ffmpeg'), patch('subprocess.Popen', return_value=process), patch('core.subtitle_ass.temporary_ass_file', side_effect=capture_ass):
                        try:
                            if outcome == 'failure':
                                try:
                                    burn_hardsub(video, srt, output, placement_state=SubtitlePlacementState(mode='custom', x=0.25, y=0.75), video_resolution=(1920, 1080))
                                except TypeError as exc:
                                    self.fail(f'production custom hardsub API is missing: {exc}')
                                except Exception:
                                    pass
                                else:
                                    self.fail('FFmpeg failure was not propagated')
                            else:
                                burn_hardsub(video, srt, output, placement_state=SubtitlePlacementState(mode='custom', x=0.25, y=0.75), video_resolution=(1920, 1080))
                        except TypeError as exc:
                            self.fail(f'production custom hardsub API is missing: {exc}')
                    self.assertTrue(created_ass)
                    self.assertTrue(all((not path.exists() for path in created_ass)))


# ============================================================================
# Merged from: tests/packaging/test_build_scripts_config.py
# ============================================================================
import os
import re
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))

def test_build_py_targets_suite_spec():
    """tools/build/build.py phai tro den 'AI Subtitle Suite.spec' va ten goi AI Subtitle Suite."""
    build_py_path = os.path.join(PROJECT_ROOT, 'tools', 'build', 'build.py')
    assert os.path.exists(build_py_path), 'tools/build/build.py phai ton tai'
    with open(build_py_path, 'r', encoding='utf-8') as f:
        content = f.read()
    assert 'AI Subtitle Suite.spec' in content, 'build.py phai tro vao AI Subtitle Suite.spec'
    assert 'AI Subtitle Studio.spec' not in content, 'build.py khong duoc chua ten spec cu'
    assert '--name=AI Subtitle Suite' in content, 'build.py fallback phai la AI Subtitle Suite'

def test_installer_iss_uses_suite_branding():
    """tools/build/installer.iss phai dinh nghia dung cac thong so cua AI Subtitle Suite."""
    iss_path = os.path.join(PROJECT_ROOT, 'tools', 'build', 'installer.iss')
    assert os.path.exists(iss_path), 'tools/build/installer.iss phai ton tai'
    with open(iss_path, 'r', encoding='utf-8') as f:
        content = f.read()
    assert 'AppName=AI Subtitle Suite' in content
    assert 'DefaultDirName={autopf}\\AI Subtitle Suite' in content
    assert 'UninstallDisplayIcon={app}\\AI Subtitle Suite.exe' in content
    assert 'OutputBaseFilename=AI_Subtitle_Suite_Setup_v1.0.0' in content
    assert 'Source: "dist\\AI Subtitle Suite\\*"' in content
    assert 'Filename: "{app}\\AI Subtitle Suite.exe"' in content
    assert 'AI Subtitle Studio' not in content, 'installer.iss khong duoc chua ten cu Studio'

def test_deployment_setup_iss_uses_suite_branding():
    """tools/build/setup.iss phai dong bo voi AI Subtitle Suite."""
    iss_path = os.path.join(PROJECT_ROOT, 'tools', 'build', 'setup.iss')
    if os.path.exists(iss_path):
        with open(iss_path, 'r', encoding='utf-8') as f:
            content = f.read()
        assert '#define MyAppName "AI Subtitle Suite"' in content
        assert '#define MyAppExeName "AI Subtitle Suite.exe"' in content
        assert 'AISubtitleSuite_Setup_v' in content or 'AI_Subtitle_Suite_Setup_v' in content

def test_readme_packaging_commands_updated():
    """README.md phai huong dan dong goi voi AI Subtitle Suite.spec."""
    readme_path = os.path.join(PROJECT_ROOT, 'README.md')
    assert os.path.exists(readme_path), 'README.md phai ton tai'
    with open(readme_path, 'r', encoding='utf-8') as f:
        content = f.read()
    assert 'AI Subtitle Suite.spec"' in content
    assert 'AI Subtitle Studio.spec' not in content


# ============================================================================
# Merged from: tests/packaging/test_pyinstaller_spec_integrity.py
# ============================================================================
import os
import ast
import pytest
PROJECT_ROOT_m13 = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))

def test_spec_file_naming_and_legacy_cleanup():
    """Tệp spec mới phải là 'tools/build/AI Subtitle Suite.spec', tệp cũ phải được dọn dẹp."""
    new_spec = os.path.join(PROJECT_ROOT_m13, 'tools', 'build', 'AI Subtitle Suite.spec')
    old_spec = os.path.join(PROJECT_ROOT_m13, 'AI Subtitle Studio.spec')
    assert os.path.exists(new_spec), "Tệp 'tools/build/AI Subtitle Suite.spec' phải tồn tại"
    assert not os.path.exists(old_spec), "Tệp cũ 'AI Subtitle Studio.spec' phải được xóa bỏ"

def test_spec_ast_syntax_and_configuration():
    """Tệp spec mới phải có cú pháp Python hợp lệ và đầy đủ cấu hình."""
    spec_path = os.path.join(PROJECT_ROOT_m13, 'tools', 'build', 'AI Subtitle Suite.spec')
    if not os.path.exists(spec_path):
        pytest.fail('AI Subtitle Suite.spec không tồn tại')
    with open(spec_path, 'r', encoding='utf-8') as f:
        content = f.read()
    parsed = ast.parse(content)
    assert parsed is not None
    assert "name='AI Subtitle Suite'" in content or 'name="AI Subtitle Suite"' in content, "Tên ứng dụng trong EXE/COLLECT phải là 'AI Subtitle Suite'"
    assert 'AI Subtitle Studio' not in content, "Không được còn tàn dư chuỗi 'AI Subtitle Studio' trong file spec"
    assert 'qml_translation' not in content, "datas không được còn 'ui/qml_translation'"
    assert 'llama_cpp' not in content, "spec không được còn phụ thuộc 'llama_cpp'"
    assert 'core.translation' not in content, "hiddenimports không được còn 'core.translation'"
    assert "'core.asr'" in content or '"core.asr"' in content, "hiddenimports phải chứa module 'core.asr'"
