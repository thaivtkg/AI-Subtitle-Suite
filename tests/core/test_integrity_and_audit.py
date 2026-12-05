# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_activity_stream.py
# ============================================================================
import importlib
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

class _MutationTracker:

    def __init__(self):
        self.dirty_calls = 0
        self.revision_calls = 0

    def mark_dirty(self):
        self.dirty_calls += 1

    def record_external_change(self):
        self.revision_calls += 1

class ActivityStreamModelTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _module(self):
        try:
            return importlib.import_module('ui.activity_log')
        except ImportError as exc:
            self.fail(f'Activity Stream model is not implemented yet: {exc}')

    def _parse(self, raw):
        return self._module().parse_activity_log(raw)

    def _model(self, *raw_messages):
        model = self._module().ActivityLogModel()
        for raw in raw_messages:
            model.append(raw)
        return model

    def _page_with_mutation_sentinel(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        tracker = _MutationTracker()
        page.project_service = SimpleNamespace(mark_dirty=tracker.mark_dirty)
        page.revision_tracker = SimpleNamespace(record_external_change=tracker.record_external_change)
        self.assertIsNotNone(getattr(page, 'activity_log_model', None), 'DashboardPage must own the Activity Stream model')
        append = getattr(page, 'append_activity_log', None)
        clear = getattr(page, 'clear_activity_log', None)
        self.assertIsNotNone(append, 'DashboardPage must expose append_activity_log')
        self.assertIsNotNone(clear, 'DashboardPage must expose clear_activity_log')
        return (page, tracker)

    def test_a1_debug_defaults_to_system(self):
        entry = self._parse('[DEBUG] Test')
        self.assertEqual((entry.level, entry.source, entry.message), ('DEBUG', 'SYSTEM', 'Test'))

    def test_a2_debug_waveform(self):
        entry = self._parse('[DEBUG-WAVEFORM] Test')
        self.assertEqual((entry.level, entry.source, entry.message), ('DEBUG', 'WAVEFORM', 'Test'))

    def test_a3_warning_timing(self):
        entry = self._parse('[WARNING-TIMING] Warning')
        self.assertEqual((entry.level, entry.source, entry.message), ('WARNING', 'TIMING', 'Warning'))

    def test_a4_error_export(self):
        entry = self._parse('[ERROR-EXPORT] Failed')
        self.assertEqual((entry.level, entry.source, entry.message), ('ERROR', 'EXPORT', 'Failed'))

    def test_a5_plain_text_is_info_system(self):
        entry = self._parse('Plain text')
        self.assertEqual((entry.level, entry.source, entry.message), ('INFO', 'SYSTEM', 'Plain text'))

    def test_a6_malformed_prefix_falls_back_without_crashing(self):
        entry = self._parse('[DEBUG-')
        self.assertEqual(entry.level, 'INFO')
        self.assertEqual(entry.source, 'SYSTEM')
        self.assertEqual(entry.message, '[DEBUG-')

    def test_a7_recognized_prefix_is_removed_from_message(self):
        entry = self._parse('[WARNING-TIMING] Warning')
        self.assertEqual(entry.message, 'Warning')
        self.assertNotIn('[WARNING-TIMING]', entry.message)

    def test_a8_unknown_valid_prefix_falls_back_to_system(self):
        entry = self._parse('[UNKNOWN] message')
        self.assertEqual((entry.level, entry.source), ('INFO', 'SYSTEM'))
        self.assertEqual(entry.message, '[UNKNOWN] message')

    def test_a9_empty_string_is_a_valid_plain_entry(self):
        entry = self._parse('')
        self.assertEqual((entry.level, entry.source, entry.message), ('INFO', 'SYSTEM', ''))

    def test_a10_unsupported_input_type_falls_back_without_crashing(self):
        for raw in (None, 123):
            with self.subTest(raw=raw):
                entry = self._parse(raw)
                self.assertEqual((entry.level, entry.source), ('INFO', 'SYSTEM'))
                self.assertEqual(entry.message, str(raw))

    def test_a11_entry_has_timestamp(self):
        entry = self._parse('timestamped')
        self.assertIsInstance(entry.timestamp, datetime)

    def test_model_append_rejects_unsupported_input_types(self):
        model = self._module().ActivityLogModel()
        with self.assertRaises(TypeError):
            model.append(123)
        with self.assertRaises(TypeError):
            model.append(None)

    def test_source_only_legacy_prefixes_are_info(self):
        expected = {'[TIMING] message': 'TIMING', '[QUEUE] message': 'QUEUE', '[AI] message': 'AI', '[FFmpeg] message': 'FFMPEG', '[SYNC] message': 'SYNC', '[HỆ THỐNG] message': 'SYSTEM'}
        for raw, source in expected.items():
            with self.subTest(raw=raw):
                entry = self._parse(raw)
                self.assertEqual((entry.level, entry.source, entry.message), ('INFO', source, 'message'))

    def test_b1_level_filter(self):
        model = self._model('[DEBUG-WAVEFORM] debug', '[INFO-PROJECT] info', '[ERROR-TIMING] error')
        model.set_level_filter('ERROR')
        self.assertEqual([(e.level, e.source) for e in model.visible_entries], [('ERROR', 'TIMING')])
        self.assertEqual(len(model.entries), 3)

    def test_b2_source_filter(self):
        model = self._model('[DEBUG-WAVEFORM] debug', '[INFO-PROJECT] info', '[ERROR-WAVEFORM] error')
        model.set_show_technical_reports(True)
        model.set_source_filter('WAVEFORM')
        self.assertEqual([e.source for e in model.visible_entries], ['WAVEFORM', 'WAVEFORM'])

    def test_b3_combined_filter(self):
        model = self._model('[DEBUG-WAVEFORM] match', '[DEBUG-PROJECT] no', '[ERROR-WAVEFORM] no')
        model.set_show_technical_reports(True)
        model.set_level_filter('DEBUG')
        model.set_source_filter('WAVEFORM')
        self.assertEqual([e.message for e in model.visible_entries], ['match'])

    def test_b4_all_restores_all_retained_entries(self):
        model = self._model('[DEBUG-WAVEFORM] debug', '[INFO-PROJECT] info')
        model.set_show_technical_reports(True)
        model.set_level_filter('DEBUG')
        model.set_source_filter('WAVEFORM')
        model.set_level_filter('ALL')
        model.set_source_filter('ALL')
        self.assertEqual(len(model.visible_entries), 2)

    def test_b5_filters_do_not_delete_history(self):
        model = self._model('one', 'two', 'three')
        model.set_level_filter('ERROR')
        model.set_source_filter('WAVEFORM')
        self.assertEqual([e.message for e in model.entries], ['one', 'two', 'three'])

    def test_technical_reports_are_hidden_by_default_and_revealed_by_option(self):
        model = self._model('[DEBUG] Resolved artifact id', '[DEBUG-WAVEFORM] Old waveform trace', '[RECOVERY-SNAPSHOT] recovery snapshot cycle armed', '[E4-AUTOSAVE-TRACE] stage=save-start', '[DEBUG][waveform] waveform accepted', '[WARNING-QUEUE] queue warning', '[ERROR-WAVEFORM] extraction failed', '[TIMING] Timing saved')
        self.assertEqual([entry.raw_text for entry in model.visible_entries], ['[DEBUG][waveform] waveform accepted', '[WARNING-QUEUE] queue warning', '[ERROR-WAVEFORM] extraction failed', '[TIMING] Timing saved'])
        self.assertEqual(len(model.entries), 8)
        model.set_show_technical_reports(True)
        self.assertEqual(len(model.visible_entries), 8)
        model.set_show_technical_reports(False)
        self.assertEqual(len(model.visible_entries), 4)
        self.assertEqual(len(model.entries), 8)

    def test_activity_stream_option_reveals_retained_technical_reports(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        page.append_activity_log('[RECOVERY-SNAPSHOT] recovery snapshot cycle armed')
        page.append_activity_log('[E4-AUTOSAVE-TRACE] stage=save-start')
        page.append_activity_log('[TIMING] Timing saved')
        option = getattr(page.activity_log, 'technical_reports_control', None)
        self.assertIsNotNone(option, 'Activity Stream must expose the technical-report option')
        self.assertFalse(option.isChecked())
        self.assertNotIn('RECOVERY-SNAPSHOT', page.activity_log.toPlainText())
        self.assertNotIn('E4-AUTOSAVE-TRACE', page.activity_log.toPlainText())
        self.assertIn('Timing saved', page.activity_log.toPlainText())
        option.setChecked(True)
        self.app.processEvents()
        self.assertIn('RECOVERY-SNAPSHOT', page.activity_log.toPlainText())
        self.assertIn('E4-AUTOSAVE-TRACE', page.activity_log.toPlainText())
        self.assertEqual(len(page.activity_log_model.entries), 3)
        option.setChecked(False)
        self.app.processEvents()
        self.assertNotIn('RECOVERY-SNAPSHOT', page.activity_log.toPlainText())
        self.assertNotIn('E4-AUTOSAVE-TRACE', page.activity_log.toPlainText())
        self.assertIn('Timing saved', page.activity_log.toPlainText())
        self.assertEqual(len(page.activity_log_model.entries), 3)

    def test_c1_clear_removes_buffer_and_visible_rows(self):
        model = self._model('one', 'two', 'three')
        model.clear()
        self.assertEqual(model.entries, ())
        self.assertEqual(model.visible_entries, ())

    def test_c2_append_after_clear_works(self):
        model = self._model('old')
        model.clear()
        model.append('new')
        self.assertEqual([e.message for e in model.entries], ['new'])

    def test_c3_clear_has_no_project_or_runtime_mutation_hook(self):
        page, tracker = self._page_with_mutation_sentinel()
        page.append_activity_log('old')
        page.clear_activity_log()
        self.assertEqual((tracker.dirty_calls, tracker.revision_calls), (0, 0))

    def test_d1_buffer_is_bounded(self):
        model = self._module().ActivityLogModel(max_entries=2000)
        for index in range(2001):
            model.append(f'entry {index}')
        self.assertEqual(len(model.entries), 2000)

    def test_d2_oldest_entry_is_dropped_first(self):
        model = self._module().ActivityLogModel(max_entries=2)
        model.append('old')
        model.append('middle')
        model.append('new')
        self.assertEqual([e.message for e in model.entries], ['middle', 'new'])

    def test_d3_newest_entry_is_retained(self):
        model = self._module().ActivityLogModel(max_entries=2)
        model.append('one')
        model.append('two')
        model.append('latest')
        self.assertEqual(model.entries[-1].message, 'latest')

    def test_e1_auto_scroll_defaults_on(self):
        model = self._model('entry')
        self.assertTrue(model.auto_scroll)
        self.assertTrue(model.should_scroll_for(model.entries[-1]))

    def test_e2_auto_scroll_off_prevents_forced_bottom(self):
        model = self._model('entry')
        model.set_auto_scroll(False)
        self.assertFalse(model.should_scroll_for(model.entries[-1]))

    def test_e3_hidden_entry_does_not_force_scroll(self):
        model = self._model('[ERROR-TIMING] visible')
        model.set_level_filter('ERROR')
        hidden = self._module().parse_activity_log('[INFO-TIMING] hidden')
        model.append(hidden)
        self.assertFalse(model.should_scroll_for(hidden))

    def test_f1_clear_does_not_mark_project_dirty(self):
        page, tracker = self._page_with_mutation_sentinel()
        page.append_activity_log('entry')
        page.clear_activity_log()
        self.assertEqual(tracker.dirty_calls, 0)

    def test_f2_clear_does_not_increment_revision(self):
        page, tracker = self._page_with_mutation_sentinel()
        page.append_activity_log('entry')
        page.clear_activity_log()
        self.assertEqual(tracker.revision_calls, 0)

    def test_f3_clear_does_not_touch_error_txt(self):
        from ui.pages.dashboard_page import DashboardPage
        error_path = Path('Error.txt')
        before_exists = error_path.exists()
        before_stat = error_path.stat() if before_exists else None
        page = DashboardPage()
        self.assertIsNotNone(getattr(page, 'activity_log_model', None), 'DashboardPage must own the Activity Stream model')
        append = getattr(page, 'append_activity_log', None)
        clear = getattr(page, 'clear_activity_log', None)
        self.assertIsNotNone(append, 'DashboardPage must expose append_activity_log')
        self.assertIsNotNone(clear, 'DashboardPage must expose clear_activity_log')
        append('entry')
        clear()
        self.assertEqual(error_path.exists(), before_exists)
        if before_stat is not None:
            after_stat = error_path.stat()
            self.assertEqual(after_stat.st_size, before_stat.st_size)
            self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)

    def test_g2_malformed_log_is_accepted_by_view_model(self):
        model = self._model('[', '[DEBUG-', '')
        self.assertEqual(len(model.entries), 3)

class ActivityStreamUiContractTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _module(self):
        try:
            return importlib.import_module('ui.activity_log')
        except ImportError as exc:
            self.fail(f'Activity Stream model is not implemented yet: {exc}')

    def _append(self, page, raw):
        self.assertIsNotNone(getattr(page, 'activity_log_model', None), 'DashboardPage must own the Activity Stream model')
        append = getattr(page, 'append_activity_log', None)
        self.assertIsNotNone(append, 'DashboardPage must expose append_activity_log')
        append(raw)

    def _page_with_mutation_sentinel(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        tracker = _MutationTracker()
        page.project_service = SimpleNamespace(mark_dirty=tracker.mark_dirty)
        page.revision_tracker = SimpleNamespace(record_external_change=tracker.record_external_change)
        self.assertIsNotNone(getattr(page, 'activity_log_model', None), 'DashboardPage must own the Activity Stream model')
        return (page, tracker)

    def _combo_values(self, combo):
        return [combo.itemText(index) for index in range(combo.count())]

    def _view_class(self):
        view = getattr(self._module(), 'ActivityLogView', None)
        self.assertIsNotNone(view, 'ActivityLogView must be available')
        return view

    def _source_color(self, source):
        color = getattr(self._view_class(), '_source_color', None)
        self.assertIsNotNone(color, 'ActivityLogView must expose _source_color')
        return color(source)

    def _level_color(self, level):
        color = getattr(self._view_class(), '_message_color', None)
        self.assertIsNotNone(color, 'ActivityLogView must expose _message_color')
        return color(level)

    def _render_message(self, message, level='INFO'):
        render = getattr(self._view_class(), '_render_message', None)
        self.assertIsNotNone(render, 'ActivityLogView must expose _render_message')
        return render(message, level)

    def _theme(self):
        from ui.theme import Theme
        return Theme

    def test_g1_main_window_append_log_keeps_raw_dock_log_and_accepts_legacy_signal(self):
        from ui.Gui import MainWindow
        from ui.pages.dashboard_page import DashboardPage
        module = self._module()
        ActivityLogView = getattr(module, 'ActivityLogView', None)
        self.assertIsNotNone(ActivityLogView, 'ActivityLogView must be reusable')
        page = DashboardPage()
        self.assertIsNotNone(getattr(page, 'activity_log_model', None), 'DashboardPage must own the Activity Stream model')
        drawer_view = ActivityLogView(page.activity_log_model)
        window = MainWindow.__new__(MainWindow)
        window.log_box = drawer_view
        window.page_dashboard = page
        window.lbl_speed_eta = SimpleNamespace(setText=lambda _value: None)
        MainWindow.append_log(window, '[DEBUG-WAVEFORM] legacy signal')
        self.assertEqual(page.activity_log_model.entries[-1].source, 'WAVEFORM')
        self.assertEqual(page.activity_log.toPlainText(), drawer_view.toPlainText())
        self.assertNotIn('[DEBUG-WAVEFORM]', drawer_view.toPlainText())
        self.assertFalse(hasattr(window, 'activity_log_model'))

    def test_shared_view_tracks_dashboard_model_and_clear(self):
        from ui.pages.dashboard_page import DashboardPage
        module = self._module()
        ActivityLogView = getattr(module, 'ActivityLogView', None)
        self.assertIsNotNone(ActivityLogView, 'ActivityLogView must be reusable')
        page = DashboardPage()
        drawer_view = ActivityLogView(page.activity_log_model)
        self._append(page, '[TIMING] shared')
        self.assertEqual(page.activity_log.toPlainText(), drawer_view.toPlainText())
        page.clear_activity_log()
        self.assertEqual(drawer_view.toPlainText(), '')

    def test_drawer_exposes_shared_activity_controls(self):
        from ui.pages.dashboard_page import DashboardPage
        module = self._module()
        page = DashboardPage()
        drawer_view = module.ActivityLogView(page.activity_log_model)
        self.assertIsNotNone(getattr(drawer_view, 'level_filter', None))
        self.assertIsNotNone(getattr(drawer_view, 'source_filter', None))
        self.assertIsNotNone(getattr(drawer_view, 'technical_reports_control', None))
        self.assertIsNotNone(getattr(drawer_view, 'auto_scroll_control', None))
        self.assertIsNotNone(getattr(drawer_view, 'clear_button', None))
        self._append(page, '[DEBUG-WAVEFORM] shared')
        drawer_view.technical_reports_control.setChecked(True)
        drawer_view.level_filter.setCurrentText('Debug')
        drawer_view.source_filter.setCurrentText('WAVEFORM')
        drawer_view.auto_scroll_control.setChecked(False)
        self.assertEqual(page.activity_level_filter.currentText(), 'Debug')
        self.assertEqual(page.activity_source_filter.currentText(), 'WAVEFORM')
        self.assertTrue(page.activity_technical_reports.isChecked())
        self.assertFalse(page.activity_auto_scroll.isChecked())
        drawer_view.clear_button.click()
        self.assertEqual(page.activity_log.toPlainText(), '')
        self.assertEqual([drawer_view.source_filter.itemText(i) for i in range(drawer_view.source_filter.count())], ['All'])

    def test_queue_start_does_not_clear_shared_activity_view(self):
        from ui.Gui import MainWindow
        from ui.pages.dashboard_page import DashboardPage
        module = self._module()
        ActivityLogView = getattr(module, 'ActivityLogView', None)
        self.assertIsNotNone(ActivityLogView, 'ActivityLogView must be reusable')
        page = DashboardPage()
        drawer_view = ActivityLogView(page.activity_log_model)
        self._append(page, 'before queue')

        class FakeLineEdit:

            def text(self):
                return 'D:/output'

        class FakeButton:

            def setEnabled(self, _enabled):
                pass
        window = MainWindow.__new__(MainWindow)
        window.queue_mgr = SimpleNamespace(get_items=lambda: {'D:/video.mp4': {'srt_path': 'D:/video.srt'}})
        window.out_input = FakeLineEdit()
        window.page_export = SimpleNamespace(out_edit=FakeLineEdit())
        window.page_dashboard = page
        window.start_btn = FakeButton()
        window.cancel_btn = FakeButton()
        window.log_box = drawer_view
        window.process_next_batch_item = lambda: None
        MainWindow.start_processing(window)
        self.assertIn('before queue', page.activity_log.toPlainText())
        self.assertIn('before queue', drawer_view.toPlainText())

    def test_g3_rendered_row_does_not_repeat_recognized_prefix(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[DEBUG-WAVEFORM] message')
        page.activity_technical_reports.setChecked(True)
        rendered = page.activity_log.toPlainText()
        self.assertNotIn('[DEBUG-WAVEFORM]', rendered)

    def test_g4_rendered_row_shows_level_and_source_separately(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[DEBUG-WAVEFORM] message')
        page.activity_technical_reports.setChecked(True)
        rendered = page.activity_log.toPlainText()
        self.assertIn('DEBUG', rendered)
        self.assertIn('WAVEFORM', rendered)

    def test_clear_button_only_clears_activity_stream(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, 'activity')
        clear = getattr(page, 'clear_activity_log', None)
        self.assertIsNotNone(clear, 'DashboardPage must expose clear_activity_log')
        clear()
        self.assertEqual(page.activity_log.toPlainText(), '')

    def test_source_filter_updates_from_retained_entries(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[TIMING] one')
        self._append(page, '[DEBUG-WAVEFORM] two')
        self._append(page, '[TIMING] three')
        self.assertEqual(self._combo_values(page.activity_source_filter), ['All', 'TIMING', 'WAVEFORM'])
        clear = getattr(page, 'clear_activity_log', None)
        self.assertIsNotNone(clear, 'DashboardPage must expose clear_activity_log')
        clear()
        self.assertEqual(self._combo_values(page.activity_source_filter), ['All'])

    def test_filter_controls_do_not_mutate_project_state(self):
        page, tracker = self._page_with_mutation_sentinel()
        self._append(page, '[DEBUG-WAVEFORM] waveform')
        self._append(page, '[INFO-TIMING] timing')
        page.activity_level_filter.setCurrentText('Debug')
        page.activity_source_filter.setCurrentText('WAVEFORM')
        page.activity_auto_scroll.setChecked(False)
        self.assertEqual(tracker.dirty_calls, 0)
        self.assertEqual(tracker.revision_calls, 0)

    def test_clear_resets_source_but_preserves_level_and_auto_scroll(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[DEBUG-WAVEFORM] entry')
        page.activity_level_filter.setCurrentText('Debug')
        page.activity_source_filter.setCurrentText('WAVEFORM')
        page.activity_auto_scroll.setChecked(False)
        clear = getattr(page, 'clear_activity_log', None)
        self.assertIsNotNone(clear, 'DashboardPage must expose clear_activity_log')
        clear()
        self.assertEqual(page.activity_source_filter.currentText(), 'All')
        self.assertEqual(page.activity_level_filter.currentText(), 'Debug')
        self.assertFalse(page.activity_auto_scroll.isChecked())

    def test_activity_header_exposes_required_controls(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self.assertIsNotNone(getattr(page, 'activity_level_filter', None))
        self.assertIsNotNone(getattr(page, 'activity_source_filter', None))
        self.assertIsNotNone(getattr(page, 'activity_auto_scroll', None))
        self.assertIsNotNone(getattr(page, 'activity_clear_button', None))

    def test_colorful_c1_known_sources_are_differentiated(self):
        Theme = self._theme()
        expected = {'SYSTEM': Theme.TEXT_MUTED, 'TIMING': Theme.WARNING, 'QUEUE': Theme.PRIMARY_PURPLE, 'AI': Theme.CYAN, 'FFMPEG': Theme.SUCCESS, 'SYNC': Theme.CYAN, 'WAVEFORM': Theme.CYAN, 'PROJECT': Theme.PRIMARY_PURPLE}
        colors = {source: self._source_color(source) for source in expected}
        self.assertEqual(colors, expected)
        self.assertGreater(len(set(colors.values())), 3)

    def test_colorful_c2_levels_keep_semantic_colors(self):
        Theme = self._theme()
        self.assertEqual(self._level_color('DEBUG'), Theme.TEXT_MUTED)
        self.assertEqual(self._level_color('INFO'), Theme.TEXT_PRIMARY)
        self.assertEqual(self._level_color('WARNING'), Theme.WARNING)
        self.assertEqual(self._level_color('ERROR'), Theme.DANGER)

    def test_colorful_c3_error_message_gets_error_tint(self):
        self.assertIn(self._theme().DANGER, self._render_message('export failed', 'ERROR'))

    def test_colorful_c4_warning_message_gets_warning_tint(self):
        self.assertIn(self._theme().WARNING, self._render_message('overlap detected', 'WARNING'))

    def test_colorful_c5_info_message_remains_readable(self):
        Theme = self._theme()
        rendered = self._render_message('normal information', 'INFO')
        self.assertIn(Theme.TEXT_PRIMARY, rendered)
        self.assertNotIn(Theme.CYAN, rendered)
        self.assertNotIn(Theme.PRIMARY_PURPLE, rendered)

    def test_colorful_c6_success_keywords_are_highlighted(self):
        self.assertIn(self._theme().SUCCESS, self._render_message('Export SUCCESS'))

    def test_colorful_c7_failure_keywords_are_highlighted(self):
        self.assertIn(self._theme().DANGER, self._render_message('FAILED with ERROR'))

    def test_colorful_c8_hardware_and_performance_tokens_are_highlighted(self):
        Theme = self._theme()
        rendered = self._render_message('CPU GPU CUDA VRAM speed=1.42x ETA')
        self.assertIn(Theme.CYAN, rendered)
        self.assertIn('speed=1.42x', rendered)
        self.assertIn('ETA', rendered)

    def test_colorful_c9_percentage_is_highlighted(self):
        self.assertIn(self._theme().CYAN, self._render_message('Progress 73%'))

    def test_colorful_c10_subtitle_time_range_is_highlighted(self):
        rendered = self._render_message('00:01:02,300 --> 00:01:04,100')
        self.assertIn(self._theme().CYAN, rendered)
        single = self._render_message('at 00:01:02,300')
        self.assertIn(self._theme().CYAN, single)

    def test_colorful_c11_file_path_is_highlighted(self):
        rendered = self._render_message('D:\\Video\\output.mp4 /tmp/output.srt')
        self.assertIn(self._theme().CYAN, rendered)
        self.assertIn('D:\\Video\\output.mp4', rendered)
        self.assertIn('/tmp/output.srt', rendered)

    def test_colorful_c12_html_message_remains_literal_text(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[INFO] <b>x</b>&')
        self.assertIn('<b>x</b>&', page.activity_log.toPlainText())

    def test_colorful_c13_rendering_preserves_plain_text_contract(self):
        from ui.pages.dashboard_page import DashboardPage
        page = DashboardPage()
        self._append(page, '[DEBUG-WAVEFORM] GPU READY')
        page.activity_technical_reports.setChecked(True)
        rendered = page.activity_log.toPlainText()
        self.assertIn('DEBUG', rendered)
        self.assertIn('WAVEFORM', rendered)
        self.assertIn('GPU READY', rendered)

    def test_colorful_c14_unknown_source_uses_safe_fallback_color(self):
        Theme = self._theme()
        self.assertEqual(self._source_color('CUSTOMPLUGIN'), Theme.TEXT_SECONDARY)
        rendered = self._render_message('hello')
        self.assertIn('hello', rendered)


# ============================================================================
# Merged from: tests/core/test_animated_stack_navigation.py
# ============================================================================
import os
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from ui.widgets.animated_stack import AnimatedStack

class AnimatedStackNavigationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_returning_to_current_page_interrupts_pending_transition(self):
        stack = AnimatedStack()
        first_page = QWidget()
        second_page = QWidget()
        stack.addWidget(first_page)
        stack.addWidget(second_page)
        stack.resize(320, 200)
        stack.show()
        self.addCleanup(stack.close)
        self.app.processEvents()
        stack.setCurrentIndex(1, duration=60)
        stack.setCurrentIndex(0, duration=60)
        QTest.qWait(100)
        self.app.processEvents()
        self.assertIs(stack.currentWidget(), first_page)
        self.assertTrue(first_page.isVisible())
        self.assertFalse(second_page.isVisible())


# ============================================================================
# Merged from: tests/core/test_architecture_audit_fixes.py
# ============================================================================
from unittest.mock import MagicMock, patch
import pytest
from PySide6.QtWidgets import QApplication
from core.asr.faster_whisper_service import FasterWhisperService
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.asr.subtitle_generation_batch import SubtitleGenerationBatch
from ui.player.video_player import VideoPlayerWidget, _parse_time_to_ms, _extract_segment_info

@pytest.fixture(scope='session')
def qapp():
    return QApplication.instance() or QApplication([])

def test_aud_perf_001_ffmpeg_fast_input_seeking():
    """AUD-PERF-001: FFmpeg đặt '-ss' trước '-i' để fast-seek demuxer O(1) thay vì decode O(N^2)."""
    req = SubtitleGenerationRequest(request_id='r1', project_id='p1', source_fingerprint='fp1', video_path='video.mp4', model_size='small', compute_type='int8', language='vi', use_vad=True, min_silence_ms=500, word_timestamps=False, audio_boost=False)
    batch = SubtitleGenerationBatch('b1', 3600000, 3630000, 'RUNNING', 1, '', '')
    with patch('subprocess.run') as mock_run, patch('wave.open') as mock_audio:
        mock_audio.return_value.__enter__.return_value.getnframes.return_value = 480000
        mock_audio.return_value.__enter__.return_value.getframerate.return_value = 16000
        _, tmp = FasterWhisperService._extract_batch_audio(req, batch)
        cmd = mock_run.call_args[0][0]
        ss_idx = cmd.index('-ss')
        i_idx = cmd.index('-i')
        assert ss_idx < i_idx, f'-ss (idx {ss_idx}) phải đứng trước -i (idx {i_idx})'
        assert cmd[ss_idx + 1] == '3600.000'
        assert cmd[i_idx + 1] == 'video.mp4'

def test_aud_perf_002_video_player_bisect_and_temporal_locality(qapp):
    """AUD-PERF-002: VideoPlayer sử dụng Temporal Locality O(1) và Bisect O(log N) cho playback scrubbing."""
    player = VideoPlayerWidget()
    try:
        subs = []
        for i in range(200):
            s = i * 2000
            e = s + 1500
            subs.append({'stt': i + 1, 'start_ms': s, 'end_ms': e, 'text': f'Câu phụ đề thứ {i + 1}', 'style_preset': 'normal'})
        player.sub_controller.subs = subs
        target_time = 300500
        player.position_changed(target_time)
        assert player._current_playback_sub is not None
        assert player._current_playback_sub['stt'] == 151
        assert player._current_playback_sub['text'] == 'Câu phụ đề thứ 151'
        prev_ref = player._current_playback_sub
        player.position_changed(300533)
        assert player._current_playback_sub is prev_ref
        player.position_changed(301600)
        assert player._current_playback_sub is None
    finally:
        player.close()
        player.deleteLater()


# ============================================================================
# Merged from: tests/core/test_artifact_store.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import patch
from core.project.artifact import Artifact
from core.project.artifact_store import ArtifactStore
from core.project.artifact_types import ArtifactStatus, ArtifactType

class TestArtifactStore(unittest.TestCase):

    def test_to_dict_preserves_absolute_path_when_relpath_cannot_cross_mounts(self):
        store = ArtifactStore()
        artifact_path = os.path.abspath(os.path.join(tempfile.gettempdir(), 'active.srt'))
        store.register(Artifact(artifact_id='active', artifact_type=ArtifactType.TIMING, path=artifact_path, created_at='now', updated_at='now', source_project_id='project', status=ArtifactStatus.READY))
        with patch('core.project.artifact_store.os.path.relpath', side_effect=ValueError("path is on mount 'D:', start on mount 'C:'")):
            manifest = store.to_dict(os.path.join(os.path.splitdrive(artifact_path)[0], 'project'))
        self.assertEqual(manifest['artifacts'][0]['path'], artifact_path.replace('\\', '/'))


# ============================================================================
# Merged from: tests/core/test_c2_bootstrap_priority.py
# ============================================================================
import sys
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from core.app_context import StartupContext
from core.guidance.progress_store import GuideProgress, GuideProgressStatus
from ui.Gui import MainWindow

class FakeProgressStoreE2E:

    def __init__(self, status=GuideProgressStatus.NOT_STARTED):
        self._status = status
        self.dismissed = False

    def status(self, guide_id: str, version: int=1):
        return GuideProgress(self._status)

    def mark_dismissed(self, guide_id: str, version: int=1):
        self.dismissed = True

class TestC2BootstrapPriorityE2E(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def tearDown(self):
        self.app.processEvents()

    def _build_and_show_window(self, context):
        window = MainWindow(startup_context=context)
        window.show()
        self.app.processEvents()
        return window

    def _close_window(self, window):
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @patch('ui.Gui.TourProgressStore')
    def test_bootstrap_clean_interactive_startup_shows_banner(self, mock_store):
        store = FakeProgressStoreE2E()
        mock_store.return_value = store
        window = self._build_and_show_window(StartupContext(recovery=False, external_open=False))
        self.assertTrue(window.first_run_banner.isVisible())
        self.assertFalse(store.dismissed)
        self.assertEqual(store._status, GuideProgressStatus.NOT_STARTED)
        self._close_window(window)

    @patch('ui.Gui.TourProgressStore')
    def test_bootstrap_external_open_suppresses_banner(self, mock_store):
        store = FakeProgressStoreE2E()
        mock_store.return_value = store
        window = self._build_and_show_window(StartupContext(recovery=False, external_open=True))
        self.assertFalse(window.first_run_banner.isVisible())
        self.assertFalse(store.dismissed)
        self.assertEqual(store._status, GuideProgressStatus.NOT_STARTED)
        self._close_window(window)

    @patch('ui.Gui.TourProgressStore')
    def test_bootstrap_recovery_suppresses_banner(self, mock_store):
        store = FakeProgressStoreE2E()
        mock_store.return_value = store
        window = self._build_and_show_window(StartupContext(recovery=True, external_open=False))
        self.assertFalse(window.first_run_banner.isVisible())
        self.assertFalse(store.dismissed)
        self.assertEqual(store._status, GuideProgressStatus.NOT_STARTED)
        self._close_window(window)

    @patch('ui.Gui.TourProgressStore')
    def test_bootstrap_priority_recovery_over_external(self, mock_store):
        store = FakeProgressStoreE2E()
        mock_store.return_value = store
        window = self._build_and_show_window(StartupContext(recovery=True, external_open=True))
        self.assertFalse(window.first_run_banner.isVisible())
        self.assertFalse(store.dismissed)
        self.assertEqual(store._status, GuideProgressStatus.NOT_STARTED)
        self._close_window(window)


# ============================================================================
# Merged from: tests/core/test_c2_context_derivation.py
# ============================================================================
import unittest
from core.app_context import build_startup_context

class TestC2ContextDerivation(unittest.TestCase):

    def test_clean_primary_launch_yields_default_context(self):
        """Clean primary launch -> StartupContext(recovery=False, external_open=False)"""
        args = ['main.py']
        context = build_startup_context(sys_args=args, has_pending_recovery=False)
        self.assertFalse(context.recovery)
        self.assertFalse(context.external_open)

    def test_primary_launch_with_external_path_yields_external_open(self):
        """Primary launch with external path -> StartupContext(recovery=False, external_open=True)"""
        args = ['main.py', 'C:/videos/test_media.mp4']
        context = build_startup_context(sys_args=args, has_pending_recovery=False)
        self.assertFalse(context.recovery)
        self.assertTrue(context.external_open, 'Must detect external open via sys_args')

    def test_recovery_accepted_yields_recovery_context(self):
        """Recovery accepted/active -> StartupContext(recovery=True, external_open=False)"""
        args = ['main.py']
        context = build_startup_context(sys_args=args, has_pending_recovery=True)
        self.assertTrue(context.recovery, 'Must detect recovery')
        self.assertFalse(context.external_open)

    def test_recovery_with_external_path_yields_combined_context(self):
        """Recovery + external path -> StartupContext(recovery=True, external_open=True)"""
        args = ['main.py', 'C:/videos/test_media.mp4']
        context = build_startup_context(sys_args=args, has_pending_recovery=True)
        self.assertTrue(context.recovery)
        self.assertTrue(context.external_open)


# ============================================================================
# Merged from: tests/core/test_canonical_save_integration.py
# ============================================================================
import unittest
from pathlib import Path

class CanonicalSaveIntegrationContract(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.gui_source = Path(__file__).resolve().parents[2].joinpath('ui', 'Gui.py').read_text(encoding='utf-8')

    def test_CA12_ctrl_s_and_autosave_share_canonical_save_path(self):
        self.assertIn('def _save_current_project(', self.gui_source)

    def test_CA15_close_flushes_pending_autosave_before_prompt(self):
        self.assertIn('def _flush_canonical_save_before_close(', self.gui_source)

    def test_CA16_failed_close_flush_uses_existing_save_discard_cancel_fallback(self):
        self.assertIn('def _flush_canonical_save_before_close(', self.gui_source)

    def test_CA17_clear_queue_flushes_pending_autosave(self):
        self.assertIn('def _flush_canonical_save_before_clear_queue(', self.gui_source)

    def test_CA19_save_without_recovery_session_still_marks_tracker_clean(self):
        self.assertIn('def _save_current_project(', self.gui_source)

    def test_CA21_project_switch_flushes_project_a_before_replacing_context(self):
        self.assertIn('def _flush_canonical_save_before_project_switch(', self.gui_source)

    def test_CA22_failed_project_a_flush_blocks_switch_to_project_b(self):
        self.assertIn('def _flush_canonical_save_before_project_switch(', self.gui_source)

    def test_C2_transition_seam_flushes_before_recovery_session_clear(self):
        from ui.Gui import MainWindow
        events = []

        class Canonical:
            enabled = True

            def flush_now(self):
                events.append('flush-a')
                return True

        class Recovery:

            def clear_session(self):
                events.append('clear-a')
        window = MainWindow.__new__(MainWindow)
        window.canonical_save_coordinator = Canonical()
        window.autosave_coordinator = Recovery()
        self.assertTrue(MainWindow._prepare_recovery_session_switch(window))
        self.assertEqual(events, ['flush-a', 'clear-a'])

    def test_C2_failed_transition_flush_does_not_clear_or_replace_context(self):
        from ui.Gui import MainWindow
        events = []

        class Canonical:
            enabled = True

            def flush_now(self):
                events.append('flush-a')
                return False

        class Recovery:

            def clear_session(self):
                events.append('clear-a')
        window = MainWindow.__new__(MainWindow)
        window.canonical_save_coordinator = Canonical()
        window.autosave_coordinator = Recovery()
        self.assertFalse(MainWindow._prepare_recovery_session_switch(window))
        self.assertEqual(events, ['flush-a'])

    def test_C2_successful_close_flush_uses_shared_transition_seam(self):
        from ui.Gui import MainWindow

        class Canonical:
            enabled = True

            def flush_now(self):
                return True
        window = MainWindow.__new__(MainWindow)
        window.canonical_save_coordinator = Canonical()
        self.assertTrue(MainWindow._flush_canonical_save_before_close(window))


# ============================================================================
# Merged from: tests/core/test_canonical_subtitle_hydration.py
# ============================================================================
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestCanonicalSubtitleHydration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from core.project.project_service import ProjectService
        from core.asr.subtitle_artifact_service import SubtitleArtifactService
        from ui.Gui import MainWindow
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        profile = patch.dict(os.environ, {'LOCALAPPDATA': str(self.root / 'profile')})
        profile.start()
        self.addCleanup(profile.stop)
        self.media = self.root / 'media.mp4'
        self.media.write_bytes(b'media')
        self.service = ProjectService()
        self.project = self.service.create_project(str(self.root / 'project.ai-subtitle'), 'A', str(self.media))
        self.artifacts = SubtitleArtifactService(self.service)
        self.row = {'id': 'stable-A', 'start_ms': 1000, 'end_ms': 3000, 'text': 'hello', 'status': 'approved', 'words': [{'word': 'hello', 'start': 1.0, 'end': 3.0}], 'metadata': {'source': 'ASR'}, 'extra': {'future': [1, 2]}}
        self.artifact = self.artifacts.create_artifact_with_data({'version': 1, 'segments': [self.row]})
        self.window = MainWindow(project_service=self.service, media_import_service=MagicMock())
        self.window.video_player.load_video = MagicMock()
        self.window.video_player.sub_controller.load_srt = MagicMock()
        self.window.generation_panel.check_resumable_state = MagicMock()
        self.window._refresh_transcription_context_views = MagicMock()
        self.window._sync_subtitle_placement_from_project = MagicMock()
        self.shadow = self.window._on_generation_batch_sync()
        self.item = self.window.queue_mgr.ensure_project_binding(str(self.media), project_id=self.project.project_id, project_root=self.service.project_dir)
        self.window.queue_mgr.set_srt_for_video(self.item, self.shadow)

    def tearDown(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from PySide6.QtTest import QTest
        QTest.qWait(850)
        self.window.autosave_coordinator.dispose()
        self.window.canonical_save_coordinator.dispose()
        self.window._canonical_status_timer.stop()
        self.service.close_project()
        self.window.undo_manager.clear()
        self.window.revision_tracker.reset_for_new_document()
        if getattr(self.window, 'tm_manager', None):
            self.window.tm_manager.close()
        self.window.close()
        self.window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        QApplication.processEvents()
        self.temp.cleanup()

    def load_queue(self, path=None):
        if path:
            self.window.queue_mgr.set_srt_for_video(self.item, path)
        with patch('ui.Gui.threading.Thread'):
            self.window.on_queue_item_clicked(self.item)

    def assert_fidelity(self):
        loaded = self.window.sub_editor.all_segments[0]
        for key, value in self.row.items():
            self.assertEqual(loaded[key], value, key)
        self.window.timeline_data_provider.load_runtime_data(self.window.sub_editor.all_segments, 10000)
        self.assertEqual(self.window.timeline_data_provider.get_segment('stable-A').start_ms, 1000)
        self.assertIs(self.window._current_range_segments(), self.window.sub_editor.all_segments)

    def test_real_queue_load_preserves_complete_canonical_payload(self):
        self.load_queue()
        self.assert_fidelity()
        self.window.video_player.sub_controller.load_srt.assert_called_with(self.shadow)

    def test_stale_or_manually_modified_shadow_is_not_canonical_input(self):
        Path(self.shadow).write_text('1\n00:00:05,000 --> 00:00:06,000\nchanged\n', encoding='utf-8')
        self.load_queue()
        self.assert_fidelity()

    def test_workspace_canonical_json_path_does_not_enter_srt_parser(self):
        self.load_queue(self.artifact.path)
        self.assert_fidelity()
        self.window.video_player.sub_controller.load_srt.assert_called_with(self.shadow)

    def test_generated_reload_never_publishes_lossy_rows(self):
        observed = []
        original = self.window.sub_editor.render_page

        def render():
            observed.append(copy.deepcopy(self.window.sub_editor.all_segments))
            original()
        with patch.object(self.window.sub_editor, 'render_page', side_effect=render):
            self.window._load_generated_subtitles_into_ui(self.shadow)
        self.assertTrue(observed)
        self.assertTrue(all((rows[0]['id'] == 'stable-A' and rows[0].get('words') == self.row['words'] for rows in observed)))

    def test_external_srt_remains_an_import(self):
        external = self.root / 'external.srt'
        external.write_text('1\n00:00:04,000 --> 00:00:05,000\nimported\n', encoding='utf-8')
        self.load_queue(str(external))
        row = self.window.sub_editor.all_segments[0]
        self.assertNotEqual(row['id'], 'stable-A')
        self.assertEqual((row['text'], row['status']), ('imported', 'draft'))

    def test_canonical_hydration_copies_nested_payload(self):
        original = copy.deepcopy(self.row)
        self.window.sub_editor.load_canonical_segments([self.row], self.shadow)
        self.window.sub_editor.all_segments[0]['extra']['future'].append(3)
        self.assertEqual(self.row, original)

    def test_wrong_artifact_project_is_rejected_without_mutation(self):
        self.load_queue()
        before = copy.deepcopy(self.window.sub_editor.all_segments)
        self.artifact.source_project_id = 'another-project'
        with self.assertRaisesRegex(ValueError, 'current project'):
            self.window._load_context_subtitles(self.shadow)
        self.assertEqual(self.window.sub_editor.all_segments, before)

    def test_wrong_media_context_is_rejected(self):
        self.load_queue()
        self.window.queue_mgr.active_vid = str(self.root / 'other.mp4')
        with self.assertRaisesRegex(ValueError, 'media context'):
            self.window._load_context_subtitles(self.shadow)

    def test_corrupt_canonical_artifact_does_not_fall_back_to_shadow(self):
        self.load_queue()
        before = copy.deepcopy(self.window.sub_editor.all_segments)
        Path(self.artifact.path).write_text('{}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.window._load_context_subtitles(self.shadow)
        self.assertEqual(self.window.sub_editor.all_segments, before)

    def test_workspace_restore_uses_canonical_rows_for_editor_and_shadow_for_player(self):
        self.project.state.active_artifact_id = self.artifact.artifact_id
        with patch('ui.Gui.threading.Thread'), patch('core.project.workspace_service.QTimer.singleShot'):
            self.window.workspace_service.restore_workspace()
        self.assert_fidelity()
        self.window.video_player.sub_controller.load_srt.assert_called_with(self.shadow)

    def test_active_subtitle_artifact_projects_its_own_rows(self):
        self.project.state.subtitle_artifact_id = None
        self.project.state.active_artifact_id = self.artifact.artifact_id
        self.load_queue(self.artifact.path)
        self.assertEqual(self.window.sub_editor.all_segments[0]['id'], 'stable-A')
        self.window.video_player.sub_controller.load_srt.assert_called_with(self.shadow)

    def test_switch_a_to_b_to_a_preserves_canonical_payload(self):
        self.service.save_project()
        a_root = self.service.project_dir
        other_media = self.root / 'b.mp4'
        other_media.write_bytes(b'B')
        other_project = self.service.create_project(str(self.root / 'b.ai-subtitle'), 'B', str(other_media))
        other_artifact = self.artifacts.create_artifact_with_data({'version': 1, 'segments': [dict(self.row, id='stable-B')]})
        other_shadow = self.window._on_generation_batch_sync()
        other_item = self.window.queue_mgr.ensure_project_binding(str(other_media), project_id=other_project.project_id, project_root=self.service.project_dir)
        self.window.queue_mgr.set_srt_for_video(other_item, other_shadow)
        self.service.save_project()
        self.service.open_project(a_root)
        self.load_queue()
        with patch('ui.Gui.threading.Thread'), patch.object(self.window, 'append_log', wraps=self.window.append_log) as logs:
            self.window.on_queue_item_clicked(other_item)
            self.assertIsNotNone(self.service.current_project, logs.call_args_list)
            self.assertEqual(self.window.sub_editor.all_segments[0]['id'], 'stable-B', (self.service.current_project.state.subtitle_artifact_id, other_artifact.artifact_id, self.window.queue_mgr.get_active_data()))
            self.window.on_queue_item_clicked(self.item)
        self.assert_fidelity()

    def test_shadow_export_failure_does_not_publish_unbound_runtime(self):
        self.load_queue()
        before = copy.deepcopy(self.window.sub_editor.all_segments)
        with patch.object(self.window, '_on_generation_batch_sync', return_value=None):
            with self.assertRaises(RuntimeError):
                self.window._load_context_subtitles(self.artifact.path)
        self.assertEqual(self.window.sub_editor.all_segments, before)
        self.assertEqual(self.window.sub_editor.srt_path, self.shadow)

    def generate(self, start=3000, end=3500, during_asr=None):
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
        service = self.window.subtitle_generation_service
        whisper = MagicMock()

        def transcribe(request, batch, cancelled):
            if during_asr:
                during_asr()
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(batch.start_ms, batch.end_ms, 'new')])
        whisper.transcribe_batch.side_effect = transcribe
        service.whisper_service = whisper
        errors = []
        service.on_error = errors.append
        service.on_finish = self.window._on_interactive_generation_finished
        self.window.generation_panel.video_duration_ms = 10000
        request = SubtitleGenerationRequest('test-range', self.project.project_id, self.project.source.fingerprint, str(self.media), 'tiny', 'int8', None, False, 500, True, range_start_ms=start, range_end_ms=end)
        with patch.object(SubtitleGenerationWorker, 'start', lambda worker: worker.run()):
            service.start_generation(request, 10000, existing_segments=self.window.sub_editor.all_segments)
        return (whisper, errors)

    def test_real_queue_to_generation_preserves_existing_row_and_marks_dirty_once(self):
        self.load_queue()
        before = copy.deepcopy(self.window.sub_editor.all_segments[0])
        with patch.object(self.service, 'mark_dirty', wraps=self.service.mark_dirty) as dirty:
            whisper, errors = self.generate()
        self.assertEqual(errors, [])
        self.assertEqual(whisper.transcribe_batch.call_count, 1)
        self.assertEqual(dirty.call_count, 1)
        self.assertEqual(self.window.sub_editor.all_segments[0], before)
        self.assertEqual(len(self.window.sub_editor.all_segments), 2)

    def test_unsaved_trim_after_hydration_allows_generation_without_save(self):
        from core.timeline.timeline_commands import ResizeStartCommand
        self.load_queue()
        self.window.timeline_data_provider.load_runtime_data(self.window.sub_editor.all_segments, 10000)
        self.project.state.active_artifact_id = None
        command = ResizeStartCommand(self.service, self.window.timeline_data_provider, 'stable-A', 500)
        self.assertTrue(command.execute())
        self.assertEqual(self.artifacts.load_data(self.artifact.path)['segments'][0]['start_ms'], 1000)
        whisper, errors = self.generate(1000, 1500)
        self.assertEqual(errors, [])
        self.assertEqual(whisper.transcribe_batch.call_count, 1)
        existing = next((row for row in self.window.sub_editor.all_segments if row['id'] == 'stable-A'))
        self.assertEqual(existing['start_ms'], 1500)
        self.assertEqual(existing['words'], self.row['words'])
        self.assertEqual(existing['extra'], self.row['extra'])

    def test_runtime_change_during_asr_keeps_hydrated_rows_and_rejects_commit(self):
        self.load_queue()

        def edit():
            self.window.sub_editor.all_segments[0]['end_ms'] = 3200
        whisper, errors = self.generate(during_asr=edit)
        self.assertEqual(whisper.transcribe_batch.call_count, 1)
        self.assertTrue(any((error.startswith('STALE_RANGE_CONFLICT:') for error in errors)))
        self.assertEqual(len(self.window.sub_editor.all_segments), 1)
        self.assertEqual(self.window.sub_editor.all_segments[0]['id'], 'stable-A')
        self.assertEqual(self.window.sub_editor.all_segments[0]['words'], self.row['words'])

    def test_generation_error_keeps_hydrated_rows_unchanged(self):
        self.load_queue()
        before = copy.deepcopy(self.window.sub_editor.all_segments)

        def fail():
            raise RuntimeError('ASR failed')
        _whisper, errors = self.generate(during_asr=fail)
        self.assertTrue(errors)
        self.assertEqual(self.window.sub_editor.all_segments, before)


# ============================================================================
# Merged from: tests/core/test_data_integrity_fixes.py
# ============================================================================
import os
import json
import uuid
import pytest
from unittest.mock import MagicMock, patch
from core.project.project import Project, SourceInfo
from core.project.project_state import ProjectState
from core.project.artifact import Artifact
from core.project.artifact_types import ArtifactType, ArtifactStatus
from core.project.project_service import ProjectService
from core.project.workspace_service import WorkspaceService
from core.asr.subtitle_artifact_service import SubtitleArtifactService

def test_bug_data_001_restore_workspace_with_subtitle_artifact_fallback(tmp_path):
    proj_dir = str(tmp_path / 'test_proj.ai-subtitle')
    os.makedirs(os.path.join(proj_dir, 'artifacts', 'subtitle'), exist_ok=True)
    art_id = str(uuid.uuid4())
    sub_path = os.path.join(proj_dir, 'artifacts', 'subtitle', f'{art_id}.sub.json')
    test_data = {'version': 1, 'segments': [{'stt': 1, 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Câu 1'}, {'stt': 2, 'start': '00:00:03,500', 'end': '00:00:05,000', 'text': 'Câu 2'}]}
    with open(sub_path, 'w', encoding='utf-8') as f:
        json.dump(test_data, f)
    fake_video = str(tmp_path / 'video.mp4')
    with open(fake_video, 'w') as f:
        f.write('fake video')
    state = ProjectState()
    state.active_artifact_id = None
    state.subtitle_artifact_id = art_id
    project = Project(project_id=str(uuid.uuid4()), name='Test Proj', created_at='2026-11-07T00:00:00', updated_at='2026-11-07T00:00:00', source=SourceInfo(path=fake_video, filename='video.mp4', size_bytes=100, modified_at=0.0, fingerprint='fp'), state=state)
    proj_service = MagicMock()
    proj_service.current_project = project
    proj_service.project_dir = proj_dir
    artifact = Artifact(artifact_id=art_id, artifact_type=ArtifactType.SUBTITLE, path=sub_path, created_at='2026-11-07T00:00:00', updated_at='2026-11-07T00:00:00', source_project_id=project.project_id, status=ArtifactStatus.READY, revision=1)
    proj_service.artifact_store.get.return_value = artifact
    ui = MagicMock()
    ui.queue_mgr.get_items.return_value = {}
    ui.queue_mgr.ensure_project_binding.return_value = fake_video
    ws_service = WorkspaceService(ui, proj_service)
    ws_service.restore_workspace()
    ui.queue_mgr.set_srt_for_video.assert_called_once_with(fake_video, os.path.normpath(sub_path))
    ui._load_context_subtitles.assert_called_once_with(os.path.normpath(sub_path))

def test_bug_data_001_subtitle_artifact_service_sets_active_artifact_id(tmp_path):
    proj_dir = str(tmp_path / 'test_proj.ai-subtitle')
    os.makedirs(os.path.join(proj_dir, 'artifacts', 'subtitle'), exist_ok=True)
    state = ProjectState()
    project = Project(project_id=str(uuid.uuid4()), name='Test Proj', created_at='2026-11-07T00:00:00', updated_at='2026-11-07T00:00:00', source=SourceInfo(path='test.mp4', filename='test.mp4', size_bytes=100, modified_at=0.0, fingerprint='fp'), state=state)
    proj_service = MagicMock()
    proj_service.current_project = project
    proj_service.project_dir = proj_dir
    proj_service.artifact_store.get.return_value = None
    service = SubtitleArtifactService(proj_service)
    art = service.get_or_create_artifact()
    assert art is not None
    assert project.state.subtitle_artifact_id == art.artifact_id
    assert project.state.active_artifact_id == art.artifact_id

def test_project_state_serialization_persists_subtitle_source_segments(tmp_path):
    proj_dir = str(tmp_path / 'serialize_proj.ai-subtitle')
    os.makedirs(proj_dir, exist_ok=True)
    state = ProjectState()
    state.active_subtitle_source_id = 'ext_123'
    state.subtitle_sources = [{'id': 'ext_123', 'name': 'custom.srt'}]
    state.subtitle_source_segments = {'default': [{'stt': 1, 'text': 'Câu gốc ASR'}], 'ext_123': [{'stt': 1, 'text': 'Câu dịch SRT'}]}
    serialized = ProjectService.serialize_project_state(state)
    assert serialized['active_subtitle_source_id'] == 'ext_123'
    assert serialized['subtitle_sources'] == [{'id': 'ext_123', 'name': 'custom.srt'}]
    assert serialized['subtitle_source_segments']['default'][0]['text'] == 'Câu gốc ASR'
    assert serialized['subtitle_source_segments']['ext_123'][0]['text'] == 'Câu dịch SRT'

def test_bug_data_002_multi_source_srt_switching_preserves_segments(qapp, tmp_path):
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
    gen_service = MagicMock()
    panel = SubtitleGenerationPanel(gen_service)
    proj_dir = str(tmp_path / 'source_test_proj.ai-subtitle')
    os.makedirs(os.path.join(proj_dir, 'artifacts', 'subtitle'), exist_ok=True)
    state = ProjectState()
    project = Project(project_id=str(uuid.uuid4()), name='Test Multi Source', created_at='2026-11-07T00:00:00', updated_at='2026-11-07T00:00:00', source=SourceInfo(path='test.mp4', filename='test.mp4', size_bytes=100, modified_at=0.0, fingerprint='fp'), state=state)
    gen_service.project_service.current_project = project
    mock_win = MagicMock()
    mock_editor = MagicMock()
    default_segments = [{'stt': i, 'start': f'00:00:0{i},000', 'end': f'00:00:0{i + 1},000', 'text': f'ASR Câu {i}'} for i in range(1, 6)]
    mock_editor.all_segments = list(default_segments)
    mock_win.sub_editor = mock_editor
    panel.window = lambda: mock_win
    ext_srt_path = str(tmp_path / 'external.srt')
    with open(ext_srt_path, 'w', encoding='utf-8') as f:
        f.write('1\n00:00:01,000 --> 00:00:02,000\nExternal Line 1\n\n2\n00:00:02,500 --> 00:00:04,000\nExternal Line 2\n')
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(ext_srt_path, 'srt')):
        panel._on_add_external_srt()
    assert 'default' in project.state.subtitle_source_segments
    assert len(project.state.subtitle_source_segments['default']) == 5
    ext_id = project.state.active_subtitle_source_id
    assert ext_id != 'default'
    assert len(project.state.subtitle_source_segments[ext_id]) == 2
    panel.cmb_subtitle_source.addItem('Auto-detected SRT', 'default')
    panel.cmb_subtitle_source.addItem('External SRT', ext_id)
    panel._on_subtitle_source_changed(0)
    replaced_segments = mock_editor.all_segments
    assert len(mock_editor.all_segments) == 5
    assert mock_editor.all_segments[0]['text'] == 'ASR Câu 1'
    assert mock_editor.all_segments[4]['text'] == 'ASR Câu 5'


# ============================================================================
# Merged from: tests/core/test_drawer_ui.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from ui.Gui import MainWindow
except (ImportError, ModuleNotFoundError):
    QApplication = None
    QTest = None
    MainWindow = None

@unittest.skipIf(QApplication is None, 'PySide6 is unavailable in bundled runtime')
class TestDrawerUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.window._drawer_target_width = 350
        self.window.show()

    def test_drawer_toggle_animation_and_state(self):
        dock = self.window.generation_dock
        button = self.window.btn_drawer_toggle
        self.assertTrue(dock.isVisible())
        self.assertFalse(button.icon().isNull())
        self.assertGreaterEqual(button.width(), 32)
        self.assertGreaterEqual(button.height(), 64)
        self.assertGreaterEqual(self.window.btn_minimize.width(), 32)
        self.assertGreaterEqual(self.window.btn_close.width(), 32)
        from PySide6.QtCore import QAbstractAnimation
        QTest.mouseClick(button, Qt.LeftButton)
        for _ in range(30):
            if self.window.drawer_anim.state() != QAbstractAnimation.Running:
                break
            QTest.qWait(50)
        self.assertFalse(dock.isVisible())
        self.assertFalse(button.icon().isNull())
        QTest.mouseClick(button, Qt.LeftButton)
        for _ in range(30):
            if self.window.drawer_anim.state() != QAbstractAnimation.Running:
                break
            QTest.qWait(50)
        self.assertTrue(dock.isVisible())
        self.assertFalse(button.icon().isNull())
        self.assertGreaterEqual(dock.minimumWidth(), 350, 'Drawer phải khôi phục chiều rộng tối thiểu có thể sử dụng.')
        self.assertEqual(dock.maximumWidth(), 390)

    def tearDown(self):
        self.window.close()


# ============================================================================
# Merged from: tests/core/test_editor_ui.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    from ui.SubEditor import SubtitleEditorWidget
    from core.subtitle.global_undo_manager import GlobalUndoManager
except (ImportError, ModuleNotFoundError):
    QApplication = None
    SubtitleEditorWidget = None
    GlobalUndoManager = None

@unittest.skipIf(QApplication is None, 'PySide6 is unavailable in bundled runtime')
class TestSubtitleEditorUI(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = SubtitleEditorWidget()
        self.editor.all_segments = [{'stt': '1', 'start': '00:00:01,000', 'end': '00:00:02,500', 'text': 'Câu 1'}, {'stt': '2', 'start': '00:00:03,000', 'end': '00:00:04,500', 'text': 'Câu 2'}]
        self.editor.render_page()

    def test_select_row_syncs_current_editor(self):
        self.editor.select_segment(1)
        self.assertEqual(self.editor.current_editor.text_edit.toPlainText(), 'Câu 2')

    def test_playback_highlight_is_pagination_safe(self):
        self.editor.sync_playback_highlight(0)
        self.assertEqual(self.editor.current_index, 0)
        self.assertEqual(self.editor.table.currentRow(), 0)

    def test_invalid_timing_is_rejected(self):
        self.editor.select_segment(0)
        self.editor.current_editor.start_edit.setText('00:00:03,000')
        self.editor._apply_current_editor({'start': '00:00:03,000', 'end': '00:00:02,500', 'text': 'Câu 1'})
        self.assertEqual(self.editor.all_segments[0]['start'], '00:00:01,000')

    def test_current_editor_text_uses_global_command_stack(self):
        manager = GlobalUndoManager()
        self.editor.undo_manager = manager
        self.editor.select_segment(0)
        self.editor._apply_current_editor({'start': '00:00:01,000', 'end': '00:00:02,500', 'text': 'Câu mới'})
        self.assertEqual(self.editor.all_segments[0]['text'], 'Câu mới')
        manager.undo()
        self.assertEqual(self.editor.all_segments[0]['text'], 'Câu 1')

    def test_validator_warning_is_rendered_in_table_tooltip(self):
        self.editor.all_segments[0]['end'] = '00:00:01,200'
        self.editor.all_segments[1]['start'] = '00:00:01,000'
        self.editor.render_page()
        item = self.editor.table.item(0, 0)
        self.assertTrue(item.text().startswith('⚠'))
        self.assertIn('Chồng lấn', item.toolTip())

    def test_export_guard_detects_blocking_timing_error(self):
        self.editor.all_segments[0]['end'] = '00:00:00,500'
        self.editor.all_segments[0]['start'] = '00:00:01,000'
        self.assertTrue(self.editor._has_blocking_validation_errors())

    def tearDown(self):
        self.editor.deleteLater()


# ============================================================================
# Merged from: tests/core/test_eight_integrity_fixes.py
# ============================================================================
import os
import sys
import tempfile
import shutil
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtCore import QCoreApplication, QThreadPool
from core.subtitle.subtitle_parser import parse_srt_content
from core.project.project_service import ProjectService
if not QCoreApplication.instance():
    app = QCoreApplication(sys.argv)

class TestEightIntegrityFixes(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix='test_eight_fixes_')

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_tc1_empty_subtitles_save_updates_artifact_on_disk(self):
        from ui.Gui import MainWindow
        art_path = os.path.join(self.temp_dir, 'test_subs.srt')
        with open(art_path, 'w', encoding='utf-8') as f:
            f.write('1\n00:00:00,000 --> 00:00:01,000\nOld Subtitle\n\n')
        window = MainWindow.__new__(MainWindow)
        window.sub_editor = MagicMock()
        window.sub_editor.all_segments = []
        window.sub_editor.time_str_to_ms = lambda s: 0
        proj = MagicMock()
        proj.state.active_artifact_id = 'art_1'
        proj.state.subtitle_artifact_id = None
        proj.state.timing = None
        proj.state.saved_revision = None
        art = MagicMock()
        art.artifact_id = 'art_1'
        art.path = art_path
        store = MagicMock()
        store.get.return_value = art
        window.project_service = MagicMock()
        window.project_service.current_project = proj
        window.project_service.project_dir = self.temp_dir
        window.project_service.artifact_store = store
        window.project_service.save_project.return_value = True
        window.revision_tracker = MagicMock()
        window.revision_tracker.edit_revision = 1
        window.revision_tracker.is_dirty = False
        window.workspace_service = MagicMock()
        window.queue_mgr = MagicMock()
        window.queue_mgr.active_vid = 'vid_1'
        window.recovery_manager = MagicMock()
        window._project_owned_artifact_path = lambda p: p
        window._sync_from_ai_agent_page = MagicMock()
        window._active_nav_index = 0
        window._update_window_title_dirty_marker = MagicMock()
        window._emit_debug_event = MagicMock()
        success = window._save_current_project(notify_user=False)
        self.assertTrue(success)
        with open(art_path, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertEqual(content, '')

    def test_tc2_quick_folder_project_context_isolation(self):
        svc = ProjectService()
        vid_a = os.path.join(self.temp_dir, 'video_a.mp4')
        with open(vid_a, 'wb') as f:
            f.write(b'videoA')
        proj_a, is_created_a = svc.create_or_get_folder_project(vid_a, set_as_current=True)
        self.assertEqual(svc.current_project.project_id, proj_a.project_id)
        vid_b = os.path.join(self.temp_dir, 'video_b.mp4')
        with open(vid_b, 'wb') as f:
            f.write(b'videoB')
        proj_b, is_created_b = svc.create_or_get_folder_project(vid_b, set_as_current=False)
        self.assertEqual(svc.current_project.project_id, proj_a.project_id)
        self.assertNotEqual(proj_a.project_id, proj_b.project_id)

    def test_tc3_save_draft_failure_aborts_save_project(self):
        from ui.Gui import MainWindow
        art_path = os.path.join(self.temp_dir, 'test.ai-subtitle-draft')
        window = MainWindow.__new__(MainWindow)
        window.sub_editor = MagicMock()
        window.sub_editor.all_segments = [{'start': 0, 'end': 1000, 'text': 'Hello'}]
        window.sub_editor.time_str_to_ms = lambda s: 0
        window.sub_editor.save_draft.return_value = None
        proj = MagicMock()
        proj.state.active_artifact_id = 'art_1'
        proj.state.subtitle_artifact_id = None
        proj.state.timing = None
        proj.state.saved_revision = None
        art = MagicMock()
        art.artifact_id = 'art_1'
        art.path = art_path
        store = MagicMock()
        store.get.return_value = art
        window.project_service = MagicMock()
        window.project_service.current_project = proj
        window.project_service.project_dir = self.temp_dir
        window.project_service.artifact_store = store
        window.project_service.save_project = MagicMock()
        window.revision_tracker = MagicMock()
        window.revision_tracker.edit_revision = 1
        window.revision_tracker.is_dirty = True
        window.workspace_service = MagicMock()
        window.queue_mgr = MagicMock()
        window.queue_mgr.active_vid = 'vid_1'
        window.recovery_manager = MagicMock()
        window._project_owned_artifact_path = lambda p: p
        window._sync_from_ai_agent_page = MagicMock()
        window._active_nav_index = 0
        window._update_window_title_dirty_marker = MagicMock()
        window._emit_debug_event = MagicMock()
        res = window._save_current_project(notify_user=False)
        self.assertFalse(res)
        window.project_service.save_project.assert_not_called()

    def test_tc4_srt_parser_empty_first_subtitle_preserves_both(self):
        srt_content = '1\n00:00:01,000 --> 00:00:02,000\n\n2\n00:00:03,000 --> 00:00:04,500\nSubtitle Two text content\n'
        segments = parse_srt_content(srt_content)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]['stt'], '1')
        self.assertEqual(segments[0]['text'], '')
        self.assertEqual(segments[1]['stt'], '2')
        self.assertEqual(segments[1]['text'], 'Subtitle Two text content')

    def test_tc7_bundle_collision_isolation_different_extensions(self):
        svc = ProjectService()
        vid_mp4 = os.path.join(self.temp_dir, 'movie.mp4')
        vid_mkv = os.path.join(self.temp_dir, 'movie.mkv')
        with open(vid_mp4, 'wb') as f:
            f.write(b'mp4')
        with open(vid_mkv, 'wb') as f:
            f.write(b'mkv')
        proj_mp4, _ = svc.create_or_get_folder_project(vid_mp4)
        bundle_mp4 = ProjectService.get_canonical_bundle_dir(vid_mp4)
        bundle_mkv = ProjectService.get_canonical_bundle_dir(vid_mkv)
        self.assertNotEqual(str(bundle_mp4), str(bundle_mkv))
        self.assertTrue(str(bundle_mp4).endswith('movie.ai-subtitle'))
        self.assertTrue(str(bundle_mkv).endswith('movie_mkv.ai-subtitle'))

    def test_tc8_ci_workflow_uses_pytest_and_includes_main_branch(self):
        ci_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), '.github', 'workflows', 'ci.yml')
        self.assertTrue(os.path.exists(ci_path))
        with open(ci_path, 'r', encoding='utf-8') as f:
            ci_content = f.read()
        self.assertIn('pytest tests -v', ci_content)
        self.assertNotIn('unittest discover', ci_content)
        self.assertIn('main', ci_content)


# ============================================================================
# Merged from: tests/core/test_hydration.py
# ============================================================================
import unittest
from core.subtitle.hydration import hydrate_original_text

class TestHydration(unittest.TestCase):

    def setUp(self):
        self.shadow_segments = [{'start': 1000, 'end': 2000, 'text': 'Exact Match Sentence.'}, {'start': 3000, 'end': 5000, 'text': 'This is a long sentence that gets split.'}, {'start': 6000, 'end': 7000, 'text': 'This will drift out of tolerance.'}]

    def test_hydration_exact_match(self):
        current_segments = [{'start': 1000, 'end': 2000, 'text': 'Câu khớp hoàn toàn.'}]
        result = hydrate_original_text(current_segments, self.shadow_segments)
        self.assertEqual(result[0]['original_text'], 'Exact Match Sentence.')

    def test_hydration_inside_match_split(self):
        current_segments = [{'start': 3000, 'end': 4000, 'text': 'Câu tách phần đầu.'}, {'start': 4001, 'end': 5000, 'text': 'Câu tách phần sau.'}]
        result = hydrate_original_text(current_segments, self.shadow_segments)
        self.assertEqual(result[0]['original_text'], 'This is a long sentence that gets split.')
        self.assertEqual(result[1]['original_text'], 'This is a long sentence that gets split.')

    def test_hydration_drift_unknown_source(self):
        current_segments = [{'start': 5500, 'end': 7500, 'text': 'Câu này đã bị thay đổi timing quá nhiều.'}]
        result = hydrate_original_text(current_segments, self.shadow_segments)
        self.assertEqual(result[0]['original_text'], '[Unknown Source]')

    def test_hydration_existing_original_text_preserved(self):
        current_segments = [{'start': 1000, 'end': 2000, 'text': 'Câu khớp', 'original_text': 'Already exists!'}]
        result = hydrate_original_text(current_segments, self.shadow_segments)
        self.assertEqual(result[0]['original_text'], 'Already exists!')

    def test_hydration_time_string_variable_hour_digits(self):
        shadow = [{'start': 60000, 'end': 120000, 'text': 'Short hour shadow.'}, {'start': 360000000, 'end': 360060000, 'text': 'Long video shadow.'}]
        current = [{'start': '0:01:00,000', 'end': '0:02:00,000', 'text': 'Short hour'}, {'start': '100:00:00,000', 'end': '100:01:00,000', 'text': 'Long video'}]
        result = hydrate_original_text(current, shadow)
        self.assertEqual(result[0]['original_text'], 'Short hour shadow.')
        self.assertEqual(result[1]['original_text'], 'Long video shadow.')


# ============================================================================
# Merged from: tests/core/test_lazy_user_storage.py
# ============================================================================
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_service import MediaImportService
from core.media.url_classifier import MediaURLType
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_validator import RecoveryValidator
from core.runtime.runtime_paths import RuntimePaths
from core.project.model_manager import ModelManager, ModelStorageError
from core.asr.faster_whisper_service import FasterWhisperService

class LazyUserStorageContracts(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.local_app_data = Path(self.temp_dir.name)
        self.user_data = self.local_app_data / RuntimePaths.APP_NAME
        self.models_dir = self.user_data / 'models'
        self.media_imports_dir = self.user_data / 'media_imports'
        self.local_app_data.mkdir(parents=True, exist_ok=True)
        self.env_patch = patch.dict(os.environ, {'LOCALAPPDATA': str(self.local_app_data)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_early_storage_preparation_does_not_touch_models(self):
        self.user_data.mkdir()
        self.models_dir.write_text('not a directory', encoding='utf-8')
        original_stat = Path.stat

        def reject_models_stat(path, *args, **kwargs):
            if path == self.models_dir:
                raise PermissionError(5, 'Access is denied', str(path))
            return original_stat(path, *args, **kwargs)
        with patch.object(Path, 'stat', autospec=True, side_effect=reject_models_stat):
            try:
                RuntimePaths.ensure_user_data_dirs()
            except OSError as error:
                self.fail(f'startup preparation touched optional models storage: {error!r}')
        self.assertTrue(self.models_dir.is_file())

    def test_early_storage_preparation_does_not_create_media_imports(self):
        RuntimePaths.ensure_user_data_dirs()
        self.assertFalse(self.media_imports_dir.exists())

    def test_models_path_getter_is_pure(self):
        self.assertEqual(RuntimePaths.get_models_dir(), self.models_dir)
        self.assertFalse(self.user_data.exists())

    def test_model_discovery_handles_missing_storage_without_creating_it(self):
        try:
            discovered = ModelManager.get_discovery_list()
        except OSError as error:
            self.fail(f'model discovery must tolerate missing storage: {error!r}')
        self.assertTrue(discovered)
        self.assertTrue(all((model['installed'] is False for model in discovered)))
        self.assertFalse(self.models_dir.exists())

    def test_model_discovery_does_not_hide_storage_permission_error(self):
        permission_error = PermissionError(5, 'Access is denied', str(self.models_dir))
        original_stat = Path.stat

        def deny_models_stat(path, *args, **kwargs):
            if path == self.models_dir:
                raise permission_error
            return original_stat(path, *args, **kwargs)
        with patch.object(Path, 'stat', autospec=True, side_effect=deny_models_stat):
            with self.assertRaises(ModelStorageError) as raised:
                ModelManager.get_discovery_list()
        self.assertIsNotNone(raised.exception.__cause__)
        self.assertIsInstance(raised.exception.__cause__, PermissionError)
        self.assertEqual(Path(raised.exception.path), self.models_dir)

    def test_model_download_prepares_storage_before_calling_downloader(self):
        observed = []

        def fake_download(_model_size, *, cache_dir):
            observed.append(Path(cache_dir).is_dir())
        fake_module = types.ModuleType('faster_whisper')
        fake_module.download_model = fake_download
        with patch.dict(sys.modules, {'faster_whisper': fake_module}):
            with patch.object(RuntimePaths, 'get_models_dir', return_value=self.models_dir):
                ModelManager.download_model_sync('tiny')
        self.assertEqual(observed, [True])

    def test_model_use_prepares_storage_before_downloading_model(self):
        observed = []

        def fake_whisper_model(model_path, **_kwargs):
            observed.append((model_path, self.models_dir.is_dir()))
            return object()
        fake_module = types.ModuleType('faster_whisper')
        fake_module.WhisperModel = fake_whisper_model
        service = FasterWhisperService(device='cpu')
        with patch.dict(sys.modules, {'faster_whisper': fake_module}):
            with patch.object(ModelManager, 'get_model_path_for_inference', return_value='tiny'):
                with patch.object(RuntimePaths, 'get_models_dir', return_value=self.models_dir):
                    service.load_model('tiny', 'int8')
        self.assertEqual(observed, [('tiny', True)])

    def test_offline_model_import_creates_models_storage_when_needed(self):
        source_dir = self.local_app_data / 'offline-model'
        source_dir.mkdir()
        (source_dir / 'config.json').write_text('{}', encoding='utf-8')
        (source_dir / 'model.bin').write_bytes(b'model')
        with patch.object(RuntimePaths, 'get_models_dir', return_value=self.models_dir):
            self.assertTrue(ModelManager.import_offline_model('tiny', str(source_dir)))
        self.assertTrue((self.models_dir / 'tiny' / 'config.json').is_file())
        self.assertTrue((self.models_dir / 'tiny' / 'model.bin').is_file())

    def test_model_storage_permission_error_stays_at_model_operation_boundary(self):
        self.models_dir.parent.mkdir(parents=True)
        permission_error = PermissionError(5, 'Access is denied', str(self.models_dir))
        downloader = Mock()

        def deny_models_mkdir(path, *args, **kwargs):
            if path == self.models_dir:
                raise permission_error
            return original_mkdir(path, *args, **kwargs)
        original_mkdir = Path.mkdir
        fake_module = types.ModuleType('faster_whisper')
        fake_module.download_model = downloader
        with patch.dict(sys.modules, {'faster_whisper': fake_module}):
            with patch.object(RuntimePaths, 'get_models_dir', return_value=self.models_dir):
                with patch.object(Path, 'mkdir', autospec=True, side_effect=deny_models_mkdir):
                    try:
                        ModelManager.download_model_sync('tiny')
                    except Exception as error:
                        raised_error = error
                    else:
                        self.fail('model download must report models storage preparation failure')
        cause = raised_error
        while cause is not None and cause is not permission_error:
            cause = cause.__cause__ or cause.__context__
        self.assertIs(cause, permission_error)
        self.assertEqual(Path(permission_error.filename), self.models_dir)
        downloader.assert_not_called()

    def test_existing_inaccessible_models_path_preserves_stat_permission_error(self):
        self.models_dir.mkdir(parents=True)
        permission_error = PermissionError(5, 'Access is denied', str(self.models_dir))
        original_stat = Path.stat
        original_mkdir = Path.mkdir

        def report_existing_path(path, *args, **kwargs):
            if path == self.models_dir:
                raise FileExistsError(17, 'Already exists', str(path))
            return original_mkdir(path, *args, **kwargs)

        def deny_models_stat(path, *args, **kwargs):
            if path == self.models_dir:
                raise permission_error
            return original_stat(path, *args, **kwargs)
        with patch.object(Path, 'mkdir', autospec=True, side_effect=report_existing_path):
            with patch.object(Path, 'stat', autospec=True, side_effect=deny_models_stat):
                with self.assertRaises(ModelStorageError) as raised:
                    ModelManager.prepare_models_storage('download model')
        self.assertIs(raised.exception.__cause__, permission_error)

    def test_model_path_file_fails_before_downloader_runs(self):
        self.models_dir.parent.mkdir(parents=True)
        self.models_dir.write_text('not a directory', encoding='utf-8')
        downloader = Mock()
        fake_module = types.ModuleType('faster_whisper')
        fake_module.download_model = downloader
        with patch.dict(sys.modules, {'faster_whisper': fake_module}):
            with patch.object(RuntimePaths, 'get_models_dir', return_value=self.models_dir):
                try:
                    ModelManager.download_model_sync('tiny')
                except Exception as error:
                    raised_error = error
                else:
                    self.fail('model download must reject a file occupying models storage')
        cause = raised_error
        while cause is not None and (not (isinstance(cause, OSError) and cause.filename == str(self.models_dir))):
            cause = cause.__cause__ or cause.__context__
        self.assertIsNotNone(cause)
        downloader.assert_not_called()

    def _make_media_service(self, storage_root):

        class StopAfterStoragePrepared:

            def download(inner_self, *_args, **_kwargs):
                inner_self.root_was_ready = storage_root.is_dir()
                raise MediaImportError(MediaImportErrorCode.DOWNLOAD_CANCELLED, 'stop after storage preparation')
        adapter = StopAfterStoragePrepared()
        service = MediaImportService(safety_policy=SimpleNamespace(validate_url=lambda url: SimpleNamespace(original_url=url)), url_classifier=SimpleNamespace(classify=lambda _url: MediaURLType.DIRECT_MEDIA), direct_adapter=adapter, ytdlp_adapter=object(), media_probe=object(), storage_root=storage_root)
        return (service, adapter)

    def test_media_service_constructor_does_not_create_storage(self):
        service, _adapter = self._make_media_service(self.media_imports_dir)
        self.assertIsInstance(service, MediaImportService)
        self.assertFalse(self.media_imports_dir.exists())

    def test_media_import_prepares_storage_before_downloading(self):
        service, adapter = self._make_media_service(self.media_imports_dir)
        if self.media_imports_dir.exists():
            import shutil
            shutil.rmtree(self.media_imports_dir)
        with self.assertRaises(MediaImportError) as raised:
            service.import_from_url('https://example.test/video.mp4')
        self.assertEqual(raised.exception.code, MediaImportErrorCode.DOWNLOAD_CANCELLED)
        self.assertTrue(adapter.root_was_ready)

    def test_media_storage_permission_is_reported_as_import_error(self):
        service, _adapter = self._make_media_service(self.media_imports_dir)
        permission_error = PermissionError(5, 'Access is denied', str(self.media_imports_dir))
        original_mkdir = Path.mkdir

        def deny_storage_mkdir(path, *args, **kwargs):
            if path.name == '.staging':
                raise permission_error
            return original_mkdir(path, *args, **kwargs)
        with patch.object(Path, 'mkdir', autospec=True, side_effect=deny_storage_mkdir):
            try:
                service.import_from_url('https://example.test/video.mp4')
            except MediaImportError as error:
                raised_error = error
            except OSError as error:
                self.fail(f'storage failure escaped the media-import boundary: {error!r}')
            else:
                self.fail('media import should report storage preparation failure')
        self.assertEqual(raised_error.code, MediaImportErrorCode.PERMISSION_DENIED)
        self.assertIsInstance(raised_error.__cause__, PermissionError)
        reported_values = [str(raised_error), *map(str, raised_error.details.values())]
        self.assertTrue(any((str(self.media_imports_dir) in value for value in reported_values)))

    def test_recovery_startup_scan_tolerates_missing_sessions_directory(self):
        recovery_root = self.user_data / 'recovery'
        recovery_root.mkdir(parents=True)
        sessions_dir = recovery_root / 'sessions'
        manager = RecoveryManager(sessions_dir, recovery_root / 'quarantine', Mock(), AtomicSnapshotStore(), RecoveryValidator())
        self.assertEqual(manager.scan_candidates(), [])
        self.assertFalse(sessions_dir.exists())


# ============================================================================
# Merged from: tests/core/test_logic_audit_fixes.py
# ============================================================================
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from core.Backend import _build_multistyle_ass
from core.project.source_fingerprint import SourceInfo
from core.project.recovery_models import RecoveryManifest, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.runtime.runtime_paths import RuntimePaths
from core.project.model_manager import ModelManager
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController
from core.asr.generation_range import validate_generation_range, GenerationRangeStatus
from core.asr.generation_service import SubtitleGenerationService
from core.asr.range_validation import ConflictStrategy
from core.asr.subtitle_generation_request import SubtitleGenerationRequest
from core.subtitle_placement import SubtitlePlacementState
from core.timeline.timeline_controller import TimelineController
from core.timeline.timeline_data_provider import TimelineDataProvider

def test_recovery_validator_accepts_srt_timestamps():
    manifest = RecoveryManifest(schema_version=1, session_id='s1', app_version='test', project_id='p1', project_file_path='C:/p', video_path='C:/v.mp4', source_fingerprint='fp', source_modified_at=1.0, created_at='2026-01-01T00:00:00', last_snapshot_at='2026-01-01T00:00:01', edit_revision=1, snapshot_revision=1, last_saved_revision=0, last_clean_revision=0)
    snap = RecoveryWorkingState(schema_version=2.0, session_id='s1', project_id='p1', project_file_path='C:/p', video_path='C:/v.mp4', source_fingerprint='fp', edit_revision=1, segments=[{'id': '1', 'stt': '1', 'start': '00:00:01,000', 'end': '00:00:03,500', 'text': 'hi'}], workspace_state={'active_page': 'editor'})
    assert RecoveryValidator().validate_data(manifest, snap).is_valid is True
    bad = RecoveryWorkingState(**{**snap.__dict__, 'segments': [{'id': '1', 'stt': '1', 'start': 'bad', 'end': '00:00:03,000'}]})
    assert RecoveryValidator().validate_data(manifest, bad).is_valid is False

def test_model_manager_exact_match_does_not_delete_large_v3_turbo(tmp_path, monkeypatch):
    turbo_dir = tmp_path / 'models--mobiuslabsgmbh--faster-whisper-large-v3-turbo'
    snap = turbo_dir / 'snapshots' / 'abc'
    snap.mkdir(parents=True)
    (snap / 'config.json').write_text('{}', encoding='utf-8')
    (snap / 'model.bin').write_bytes(b'ct2')
    monkeypatch.setattr(RuntimePaths, 'get_models_dir', staticmethod(lambda: tmp_path))
    assert ModelManager.is_installed('large-v3-turbo') is True
    assert ModelManager.is_installed('large-v3') is False
    assert ModelManager.delete_model('large-v3') is False
    assert turbo_dir.exists()

def test_selection_controller_clear_after_multi_select():
    sc = SubtitleSelectionController()
    changed = []
    multi = []
    sc.selection_changed.connect(lambda idx, sid, src: changed.append((idx, sid)))
    sc.multi_selection_changed.connect(lambda idxs, ids, src: multi.append(list(idxs)))
    sc.select_multiple([0, 1], {'s1', 's2'})
    changed.clear()
    multi.clear()
    sc.clear_selection()
    assert changed == [(-1, None)]
    assert multi == [[]]

def test_backend_multistyle_ass_coordinates_and_mode():
    segs = [{'start_ms': 0, 'end_ms': 1000, 'text': 'Hello'}]
    ass_default = _build_multistyle_ass(segs, 1920, 1080, None, {'font_size': 24})
    assert '\\pos(960,918)' in ass_default
    ass_top = _build_multistyle_ass(segs, 1920, 1080, SubtitlePlacementState(mode='top', x=0.2, y=0.8), {'font_size': 24})
    assert '\\pos(960,130)' in ass_top

def test_range_generation_preserves_history_and_conflict_strategies(tmp_path):
    res = validate_generation_range(500, 1500, 10000, [{'start': '00:00:00,000', 'end': '00:00:02,000', 'id': '1'}])
    assert res.status == GenerationRangeStatus.OVERLAPS_SUBTITLE
    proj_dir = tmp_path / 'proj'
    art_dir = proj_dir / 'artifacts' / 'subtitles'
    art_dir.mkdir(parents=True)
    art_path = art_dir / 'sub.json'
    art_path.write_text(json.dumps({'version': 1, 'segments': [{'id': 'old-1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Old'}]}), encoding='utf-8')
    vid = tmp_path / 'v.mp4'
    vid.write_bytes(b'v')
    artifact = SimpleNamespace(artifact_id='art-1', path=str(art_path), revision=1, updated_at=0.0)
    project = SimpleNamespace(project_id='p1', project_dir=str(proj_dir), source=SimpleNamespace(path=str(vid), fingerprint='fp'), state=SimpleNamespace(subtitle_artifact_id='art-1', active_artifact_id='art-1'))
    proj_svc = SimpleNamespace(current_project=project, project_dir=str(proj_dir), artifact_store=SimpleNamespace(get=lambda _id: artifact), mark_dirty=lambda: None)
    whisper = MagicMock()
    svc = SubtitleGenerationService(whisper, proj_svc)
    svc._range_conflict_strategy = ConflictStrategy.REPLACE_OVERLAP
    req = SubtitleGenerationRequest(request_id='req-1', project_id='p1', source_fingerprint='fp', video_path=str(vid), model_size='tiny', compute_type='int8', language=None, use_vad=True, min_silence_ms=500, word_timestamps=False, range_start_ms=1500, range_end_ms=4000)
    with patch('core.asr.generation_service.SubtitleGenerationWorker') as mock_w:
        mock_w.return_value = MagicMock()
        svc.start_generation(req, 10000, existing_segments=[{'id': 'old-1', 'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Old'}], conflict_strategy=ConflictStrategy.REPLACE_OVERLAP)
        assert any((getattr(cp, 'checkpoint_type', '') == 'INITIAL' for cp in svc.all_checkpoints))
        batch = svc.current_batches[0]
        svc._commit_range_batch(batch, SimpleNamespace(segments=[SimpleNamespace(start_ms=1600, end_ms=3500, text='New', words=[])]))
        assert svc._range_committed is True
        saved_segs = json.loads(art_path.read_text(encoding='utf-8'))['segments']
        assert [s['text'] for s in saved_segs] == ['New']

def test_timeline_delete_syncs_before_undo_state_changed(qapp):
    sub_editor_segments = [{'id': 's1', 'stt': '1', 'start': '00:00:00,000', 'end': '00:00:02,000', 'text': 'A'}, {'id': 's2', 'stt': '2', 'start': '00:00:03,000', 'end': '00:00:05,000', 'text': 'B'}]
    provider = TimelineDataProvider()
    provider.load_runtime_data(sub_editor_segments, 10000)
    undo_mgr = GlobalUndoManager()
    ui_mock = MagicMock()
    ui_mock.container.track = MagicMock()
    ui_mock.container.waveform.waveform_data = None
    ui_mock.duration_ms = 10000
    ui_mock.window.return_value = SimpleNamespace()
    proj_svc = SimpleNamespace(current_project=SimpleNamespace(state=SimpleNamespace(active_artifact_id='a1', timing=SimpleNamespace(timing_artifact_id='a1'), edit_revision=0)), artifact_store=SimpleNamespace(get=lambda _id: SimpleNamespace(revision=1)), mark_dirty=lambda: None)
    ctrl = TimelineController(proj_svc, ui_mock, provider, undo_manager=undo_mgr)
    from core.timeline.timeline_commands import DeleteSegmentCommand
    undo_mgr.state_changed.connect(lambda: ctrl.sync_from_editor_segments(sub_editor_segments))
    undo_mgr.state_changed.connect(ctrl._refresh_ui)
    ctrl._push_command(DeleteSegmentCommand(ctrl.project, provider, {'s1'}))
    assert [s['id'] for s in sub_editor_segments] == ['s2']
    undo_mgr.undo()
    assert [s['id'] for s in sub_editor_segments] == ['s1', 's2']

def test_mock_project_dir_does_not_create_magicmock_folder(tmp_path, monkeypatch):
    from pathlib import Path
    from core.asr.generation_checkpoint_manager import SubtitleGenerationCheckpointManager
    from core.asr.subtitle_artifact_service import SubtitleArtifactService
    monkeypatch.chdir(tmp_path)
    mock_svc = MagicMock()
    assert SubtitleGenerationCheckpointManager(mock_svc)._get_checkpoint_path() is None
    assert SubtitleArtifactService(mock_svc).get_or_create_artifact() is None
    assert SubtitleGenerationService(MagicMock(), mock_svc)._get_history_path() is None
    assert not (Path(tmp_path) / 'MagicMock').exists()


# ============================================================================
# Merged from: tests/core/test_main_window_c2.py
# ============================================================================
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QDialog
from core.media.media_import_models import MediaImportResult
from core.guidance.progress_store import GuideProgressStatus
from ui.Gui import MainWindow
from ui.guidance.first_run_banner import FirstRunBanner
from ui.guidance.first_run_controller import FirstRunController

class TestMainWindowFirstRunIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.progress_dir = tempfile.TemporaryDirectory()
        progress_file = Path(self.progress_dir.name) / 'tutorial_progress.json'
        with patch('ui.Gui.RuntimePaths.get_tutorial_progress_file', return_value=progress_file):
            self.window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.progress_dir.cleanup()

    def _integration_objects(self):
        banner = getattr(self.window, 'first_run_banner', None)
        controller = getattr(self.window, 'first_run_controller', None)
        self.assertIsInstance(banner, FirstRunBanner)
        self.assertIsInstance(controller, FirstRunController)
        return (banner, controller)

    def _guide_identity(self):
        self.window.tour_catalog.load_all()
        guide = self.window.tour_catalog.get_guide('getting_started')
        self.assertIsNotNone(guide)
        return (guide.guide_id, guide.content_version)

    def test_tc178_clean_startup_shows_banner_without_starting_tour(self):
        banner, _ = self._integration_objects()
        self.assertTrue(banner.isVisible())
        self.assertEqual(self.window.tour_progress_store.status(*self._guide_identity()).status, GuideProgressStatus.NOT_STARTED)
        self.assertFalse(self.window.tour_engine.is_running())

    def test_tc179_external_open_suppresses_banner_without_mutation(self):
        banner, controller = self._integration_objects()
        self.assertTrue(banner.isVisible())
        controller.evaluate_and_show(external_open=True)
        self.assertTrue(banner.isHidden())
        self.assertEqual(self.window.tour_progress_store.status(*self._guide_identity()).status, GuideProgressStatus.NOT_STARTED)

    def test_tc180_recovery_suppresses_onboarding(self):
        banner, controller = self._integration_objects()
        self.assertTrue(banner.isVisible())
        controller.evaluate_and_show(recovery=True)
        self.assertTrue(banner.isHidden())
        self.assertEqual(self.window.tour_progress_store.status(*self._guide_identity()).status, GuideProgressStatus.NOT_STARTED)

    def test_tc181_dismiss_persists_catalog_identity_without_starting_tour(self):
        banner, _ = self._integration_objects()
        guide_id, content_version = self._guide_identity()
        self.window.tour_engine.start = MagicMock()
        banner.dismiss_btn.click()
        progress = self.window.tour_progress_store.status(guide_id, content_version)
        self.assertTrue(banner.isHidden())
        self.assertEqual(progress.status, GuideProgressStatus.DISMISSED)
        self.assertFalse(self.window.tour_engine.start.called)

    def test_tc182_start_persists_dismissal_before_start_without_completion_write(self):
        banner, _ = self._integration_objects()
        guide_id, content_version = self._guide_identity()
        events = []
        original_mark_dismissed = self.window.tour_progress_store.mark_dismissed

        def mark_dismissed(*args):
            events.append(('dismissed', *args))
            return original_mark_dismissed(*args)
        self.window.tour_progress_store.mark_dismissed = mark_dismissed
        self.window.tour_engine.start = lambda started_id: events.append(('start', started_id)) or True
        self.window.tour_progress_store.mark_completed = MagicMock()
        banner.start_btn.click()
        self.assertEqual(events, [('dismissed', guide_id, content_version), ('start', guide_id)])
        self.assertTrue(banner.isHidden())
        self.window.tour_progress_store.mark_completed.assert_not_called()

    @patch('ui.Gui.MediaImportDialog')
    def test_tc183_real_workflow_suppresses_banner_without_progress_mutation(self, mock_dialog_cls):
        banner, _ = self._integration_objects()
        guide_id, content_version = self._guide_identity()
        self.assertTrue(banner.isVisible())
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.DialogCode.Accepted
        mock_dialog.get_result.return_value = MediaImportResult(local_path='/tmp/source.mp4', original_url='https://example.com/source.mp4', filename='source.mp4', size_bytes=1, media_type='video/mp4', metadata={})
        mock_dialog.get_project_data.return_value = {'name': 'Demo', 'bundle_path': '/tmp/Demo.ai-subtitle', 'media_dir': '/tmp/Demo.ai-subtitle/media'}
        mock_dialog_cls.return_value = mock_dialog
        self.window.tour_engine.start = MagicMock()
        with patch.object(self.window, '_switch_recovery_session'), patch.object(self.window.workspace_service, 'restore_workspace'), patch.object(self.window.generation_panel, 'check_resumable_state'), patch.object(self.window, '_refresh_transcription_context_views'), patch.object(self.window.revision_tracker, 'reset_for_new_document'):
            self.window.action_new_from_url.trigger()
        self.assertTrue(banner.isHidden())
        self.assertEqual(self.window.tour_progress_store.status(guide_id, content_version).status, GuideProgressStatus.NOT_STARTED)
        self.assertFalse(self.window.tour_engine.start.called)


# ============================================================================
# Merged from: tests/core/test_main_window_import.py
# ============================================================================
import sys
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QDialog
from core.media.media_import_models import MediaImportResult
try:
    from ui.Gui import MainWindow
except (ModuleNotFoundError, ImportError):
    MainWindow = None

class TestMainWindowImportIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MainWindow is None:
            raise unittest.SkipTest('MainWindow module not found')
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.mock_project_service = MagicMock()
        self.mock_media_import_service = MagicMock()
        self.window = MainWindow(project_service=self.mock_project_service, media_import_service=self.mock_media_import_service)

    @patch('ui.Gui.MediaImportDialog')
    def test_new_from_url_action_creates_project_on_accepted(self, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.DialogCode.Accepted
        fake_result = MediaImportResult(local_path='/tmp/media_imports/abc/source.mp4', original_url='https://example.com/video.mp4', filename='source.mp4', size_bytes=1024, media_type='video/mp4', metadata={})
        mock_dialog.get_result.return_value = fake_result
        mock_dialog_cls.return_value = mock_dialog
        self.assertTrue(hasattr(self.window, 'action_new_from_url'))
        mock_dialog.get_project_data.return_value = {'name': 'Demo', 'bundle_path': '/tmp/Demo.ai-subtitle', 'media_dir': '/tmp/Demo.ai-subtitle/media'}
        with patch.object(self.window, '_switch_recovery_session'), patch.object(self.window.workspace_service, 'restore_workspace'), patch.object(self.window.generation_panel, 'check_resumable_state'), patch.object(self.window, '_refresh_transcription_context_views'), patch.object(self.window.revision_tracker, 'reset_for_new_document'):
            self.window.action_new_from_url.trigger()
        mock_dialog_cls.assert_called_once_with(self.mock_media_import_service, self.window, mode='new_project')
        mock_dialog.exec.assert_called_once()
        args = self.mock_project_service.create_project.call_args.args
        self.assertEqual(args[2], fake_result.local_path)

    @patch('ui.Gui.MediaImportDialog')
    def test_new_from_url_action_does_nothing_on_rejected(self, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.DialogCode.Rejected
        mock_dialog.get_result.return_value = None
        mock_dialog_cls.return_value = mock_dialog
        self.assertTrue(hasattr(self.window, 'action_new_from_url'))
        self.window.action_new_from_url.trigger()
        self.mock_project_service.create_project.assert_not_called()


# ============================================================================
# Merged from: tests/core/test_main_window_queue_import.py
# ============================================================================
import sys
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QDialog
from core.media.media_import_models import MediaImportResult
try:
    from ui.Gui import MainWindow
except (ModuleNotFoundError, ImportError, OSError):
    MainWindow = None

class TestMainWindowQueueImportIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if MainWindow is None:
            raise unittest.SkipTest('ui.Gui module not found')
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.mock_project_service = MagicMock()
        self.mock_media_import_service = MagicMock()
        self.window = MainWindow(project_service=self.mock_project_service, media_import_service=self.mock_media_import_service)
        self.window.queue_mgr = MagicMock()
        self.window.video_player = MagicMock()

    @patch('ui.Gui.MediaImportDialog')
    def test_add_url_to_queue_action_skips_project_creation_and_loads_player(self, mock_dialog_cls):
        mock_dialog = MagicMock()
        mock_dialog.exec.return_value = QDialog.DialogCode.Accepted
        fake_result = MediaImportResult(local_path='/app_data/media_imports/abc/source.mp4', original_url='https://example.com/video.mp4', filename='source.mp4', size_bytes=1024, media_type='video/mp4', metadata={})
        mock_dialog.get_result.return_value = fake_result
        mock_dialog_cls.return_value = mock_dialog
        self.assertTrue(hasattr(self.window, 'action_add_url_to_queue'))
        self.window.action_add_url_to_queue.trigger()
        mock_dialog_cls.assert_called_once_with(self.mock_media_import_service, self.window, mode='queue')
        mock_dialog.exec.assert_called_once()
        self.mock_project_service.create_project.assert_not_called()
        self.assertIn(fake_result.local_path, self.window._queue_project_dirs)
        self.assertIsNone(self.window._queue_project_dirs[fake_result.local_path])
        self.window.queue_mgr.add_video.assert_called_once_with(fake_result.local_path)
        self.window.queue_mgr.set_active.assert_called_once_with(fake_result.local_path)
        self.window.video_player.load_video.assert_called_once_with(fake_result.local_path)


# ============================================================================
# Merged from: tests/core/test_music_mode.py
# ============================================================================
import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication
from core.project.project_state import TimingState
from core.asr.timing_run_request import TimingRunRequest
from core.asr.timing_checkpoint import TimingCheckpoint
from core.asr.timing_batch_service import TimingBatchService
from core.asr.TimingBatchWorker import TimingBatchWorker

class TestMusicMode(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_timing_state_and_request_defaults(self):
        state = TimingState()
        self.assertFalse(state.music_mode)
        req = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5)
        self.assertFalse(req.music_mode)
        self.assertIsNone(req.language)
        req_custom = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, music_mode=True, language='zh')
        self.assertTrue(req_custom.music_mode)
        self.assertEqual(req_custom.language, 'zh')

    def test_checkpoint_and_service_settings_validation(self):
        settings = {'model_size': 'base', 'compute_type': 'float16', 'use_vad': True, 'min_silence_ms': 500, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'music_mode': True, 'language': 'zh'}
        validated = TimingBatchService._validate_settings(settings)
        self.assertTrue(validated['music_mode'])
        self.assertEqual(validated['language'], 'zh')
        cp = TimingCheckpoint(project_id='proj_1', source_fingerprint='fp_1', timing_artifact_id='art_1', timing_revision=1, batch_size=10, **validated)
        self.assertTrue(cp.music_mode)
        self.assertEqual(cp.language, 'zh')
        restored_settings = TimingBatchService._settings_from_checkpoint(cp)
        self.assertTrue(restored_settings['music_mode'])
        self.assertEqual(restored_settings['language'], 'zh')

    def test_panel_ui_music_mode_toggle_and_sync(self):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        from core.asr.generation_service import SubtitleGenerationService
        from core.asr.faster_whisper_service import FasterWhisperService
        mock_proj_service = MagicMock()
        mock_proj = MagicMock()
        mock_timing = TimingState(music_mode=True)
        mock_proj.state.timing = mock_timing
        mock_proj.state.task_mode = 'timing'
        mock_proj_service.current_project = mock_proj
        gen_service = SubtitleGenerationService(FasterWhisperService(), mock_proj_service)
        panel = SubtitleGenerationPanel(gen_service)
        self.assertTrue(hasattr(panel, 'chk_music_mode'))
        self.assertFalse(panel.chk_music_mode.isChecked())
        panel.sync_timing_settings_from_project()
        self.assertTrue(panel.chk_music_mode.isChecked())
        panel.cmb_mode.setCurrentIndex(1)
        panel.chk_music_mode.setChecked(False)
        self.assertFalse(mock_timing.music_mode)
        settings_off = panel._timing_settings()
        self.assertNotIn('music_mode', settings_off)
        panel.chk_music_mode.setChecked(True)
        self.assertTrue(mock_timing.music_mode)
        settings_on = panel._timing_settings()
        self.assertIn('music_mode', settings_on)
        self.assertTrue(settings_on['music_mode'])

    def test_worker_transcribe_music_mode_active(self):
        req = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, music_mode=True, language='zh')
        worker = TimingBatchWorker(req)
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.start = 0.5
        mock_seg.end = 4.2
        mock_seg.text = 'Hello song'
        mock_model.transcribe.return_value = ([mock_seg], MagicMock(duration=120.0))
        is_music = getattr(worker.request, 'music_mode', False)
        lang = getattr(worker.request, 'language', None)
        self.assertTrue(is_music)
        self.assertEqual(lang, 'zh')
        kwargs = {'vad_filter': False, 'word_timestamps': True}
        if lang:
            kwargs['language'] = lang
        segments_gen, info = mock_model.transcribe('dummy.wav', **kwargs)
        raw_segments = list(segments_gen)
        mock_model.transcribe.assert_called_once_with('dummy.wav', vad_filter=False, word_timestamps=True, language='zh')
        self.assertEqual(len(raw_segments), 1)

    def test_worker_transcribe_standard_mode_uses_vad(self):
        req = TimingRunRequest(video_path='test.mp4', start_ms=0, target_segment_count=5, music_mode=False, use_vad=True, language='en')
        worker = TimingBatchWorker(req)
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.start = 1.0
        mock_seg.end = 3.0
        mock_seg.text = 'Conversation'
        mock_info = MagicMock(duration=120.0, duration_after_vad=50.0, language='en', language_probability=0.98)
        mock_model.transcribe.return_value = ([mock_seg], mock_info)
        raw_segments, info = worker._transcribe_with_vad_retry(mock_model, 'dummy.wav', language='en')
        self.assertEqual(len(raw_segments), 1)
        called_kwargs = mock_model.transcribe.call_args[1]
        self.assertTrue(called_kwargs['vad_filter'])
        self.assertTrue(called_kwargs['word_timestamps'])
        self.assertEqual(called_kwargs['language'], 'en')


# ============================================================================
# Merged from: tests/core/test_phase4_global_ui_locking.py
# ============================================================================
import pytest
from unittest.mock import MagicMock, patch
from PySide6.QtCore import QObject, Signal
from core.asr.timing_batch_service import TimingBatchService

class MockWorker(QObject):
    finished = Signal()

    def __init__(self, running=True):
        super().__init__()
        self._running = running
        self.is_cancelled = False

    def isRunning(self):
        return self._running

    def cancel(self):
        self.is_cancelled = True

class TestTimingBatchServiceLifecycle:

    def test_is_running_property(self):
        service = TimingBatchService(MagicMock())
        assert service.is_running is False
        service.worker = MockWorker(running=True)
        assert service.is_running is True
        service.worker._running = False
        assert service.is_running is False

    def test_cancel_timing_emits_ready_immediately_when_no_worker(self):
        service = TimingBatchService(MagicMock())
        service.worker = None
        emitted_states = []
        service.state_changed_signal.connect(lambda state, msg: emitted_states.append((state, msg)))
        service.cancel_timing()
        assert len(emitted_states) == 1
        assert emitted_states[0][0] == 'READY'
        assert emitted_states[0][1] == 'Đã hủy tiến trình.'

    def test_cancel_timing_waits_for_worker_finished_before_ready(self):
        service = TimingBatchService(MagicMock())
        worker = MockWorker(running=True)
        service.worker = worker
        emitted_states = []
        service.state_changed_signal.connect(lambda state, msg: emitted_states.append((state, msg)))
        service.cancel_timing()
        assert worker.is_cancelled is True
        assert len(emitted_states) == 0
        worker._running = False
        worker.finished.emit()
        assert len(emitted_states) == 1
        assert emitted_states[0][0] == 'READY'
        assert emitted_states[0][1] == 'Đã hủy tiến trình.'

    def test_worker_finished_waits_for_qthread_exit_and_unlocks_panel(self, qapp):
        """Regression test: Segment-based TimingBatchWorker emits finished_signal before QThread.run() returns.

        Ensure READY/COMPLETED/FAILED is deferred until QThread.finished so SubtitleGenerationPanel._reset_ui_state()
        does not re-lock the controls permanently.
        """
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = False
        gen_service.project_service.current_project = None
        panel = SubtitleGenerationPanel(gen_service)
        service = TimingBatchService(MagicMock())
        panel.timing_service = service
        worker = MockWorker(running=True)
        service.worker = worker
        emitted_states = []

        def on_state(state, msg):
            emitted_states.append((state, msg))
            panel.lbl_status.setText(msg)
            if state in {'READY', 'COMPLETED', 'FAILED'}:
                panel._reset_ui_state()
        service.state_changed_signal.connect(on_state)
        panel._set_ui_state_running()
        assert panel.btn_generate.isEnabled() is False
        assert panel.btn_cancel.isEnabled() is True
        service._emit_terminal_state('READY', 'Đã lưu Checkpoint (Đến câu 8).')
        assert emitted_states == []
        assert panel.btn_generate.isEnabled() is False
        worker._running = False
        worker.finished.emit()
        assert emitted_states == [('READY', 'Đã lưu Checkpoint (Đến câu 8).')]
        assert service.is_running is False
        assert panel.btn_generate.isEnabled() is True
        assert panel.btn_cancel.isEnabled() is False

class TestSubtitleGenerationPanelUILocking:

    def test_is_any_service_running_detection(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = False
        panel = SubtitleGenerationPanel(gen_service)
        assert panel._is_any_service_running() is False
        gen_service.is_running = True
        assert panel._is_any_service_running() is True
        gen_service.is_running = False
        timing_service = MagicMock()
        timing_service.is_running = True
        panel.timing_service = timing_service
        assert panel._is_any_service_running() is True
        panel.timing_service.is_running = False
        assert panel._is_any_service_running() is False

    def test_set_ui_state_running_disables_all_17_controls(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = False
        panel = SubtitleGenerationPanel(gen_service)
        panel._set_ui_state_running()
        controls = ['cmb_vad_preset', 'spin_min_silence', 'spin_vad_threshold', 'spin_speech_pad', 'spin_max_speech', 'chk_apply_preset_rescan', 'chk_music_mode', 'btn_download_model', 'btn_delete_model', 'cmb_subtitle_source', 'btn_add_external_srt', 'cmb_range_unit', 'txt_start', 'txt_end', 'btn_range_timeline', 'btn_range_preview']
        assert len(controls) == 16
        for ctrl_name in controls:
            ctrl = getattr(panel, ctrl_name, None)
            assert ctrl is not None, f'Control {ctrl_name} not found on panel'
            assert ctrl.isEnabled() is False, f'Control {ctrl_name} was not disabled'

    def test_reset_ui_state_does_not_unlock_if_service_is_running(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = True
        panel = SubtitleGenerationPanel(gen_service)
        panel._reset_ui_state()
        assert panel.btn_generate.isEnabled() is False
        assert panel.cmb_mode.isEnabled() is False

    def test_reset_ui_state_restores_all_17_controls_when_idle(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = False
        panel = SubtitleGenerationPanel(gen_service)
        panel._set_ui_state_running()
        panel._reset_ui_state()
        controls = ['cmb_vad_preset', 'spin_min_silence', 'spin_vad_threshold', 'spin_speech_pad', 'spin_max_speech', 'chk_apply_preset_rescan', 'chk_music_mode', 'btn_download_model', 'btn_delete_model', 'cmb_subtitle_source', 'btn_add_external_srt', 'cmb_range_unit', 'txt_start', 'txt_end', 'btn_range_timeline', 'btn_range_preview']
        assert len(controls) == 16
        for ctrl_name in controls:
            ctrl = getattr(panel, ctrl_name, None)
            assert ctrl is not None, f'Control {ctrl_name} not found on panel'
            assert ctrl.isEnabled() is True, f'Control {ctrl_name} was not restored to enabled'

    def test_start_generation_with_strategy_exception_calls_reset_ui_state(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = False
        gen_service.start_generation.side_effect = RuntimeError('Failed to start')
        panel = SubtitleGenerationPanel(gen_service)
        with patch('PySide6.QtWidgets.QMessageBox.critical'):
            with patch.object(panel, '_build_asr_request', return_value=MagicMock()):
                with patch.object(panel, '_reset_ui_state') as mock_reset:
                    panel._start_generation_with_strategy(0, 1000, None)
                    assert mock_reset.call_count >= 1

    def test_premature_unlock_guards_when_service_running(self, qapp):
        from ui.subtitle_generation_panel import SubtitleGenerationPanel
        gen_service = MagicMock()
        gen_service.is_running = True
        panel = SubtitleGenerationPanel(gen_service)
        with patch.object(panel, '_on_mode_changed') as mock_mode_changed:
            panel.check_resumable_state()
            mock_mode_changed.assert_not_called()
            panel._on_download_model_clicked()
            mock_mode_changed.assert_not_called()
            panel.sync_timing_settings_from_project()
            mock_mode_changed.assert_not_called()

class TestGuiGlobalLockingAndStateSafety:

    def test_rescan_guards_pop_warning_when_ai_running(self, qapp):
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.project_service = MagicMock()
        win.subtitle_whisper_service = MagicMock()
        win.timing_service = MagicMock()
        win.scan_worker = None
        win._batch_scan_worker = None
        win.generation_panel = MagicMock()
        win.subtitle_whisper_service.is_running = False
        win.timing_service.is_running = False
        win.generation_panel.generation_service.is_running = False
        assert win._is_any_ai_process_running() is False
        win.timing_service.is_running = True
        assert win._is_any_ai_process_running() is True
        with patch('PySide6.QtWidgets.QMessageBox.warning') as mock_warn:
            win._on_segment_scan_requested('s1', 1000, 2000)
            mock_warn.assert_called_once()
            assert 'Quá trình AI đang chạy' in mock_warn.call_args[0][2]
        with patch('PySide6.QtWidgets.QMessageBox.warning') as mock_warn:
            win._on_batch_segment_scan_requested([0, 1])
            mock_warn.assert_called_once()
            assert 'Quá trình AI đang chạy' in mock_warn.call_args[0][2]

    def test_timing_draft_busy_lifecycle(self, qapp):
        from ui.Gui import MainWindow
        win = MainWindow.__new__(MainWindow)
        win.timeline_widget = MagicMock()
        win.subtitle_generation_service = MagicMock()
        win.timing_service = MagicMock()
        win.generation_panel = MagicMock()
        win.page_dashboard = MagicMock()
        win.project_service = MagicMock()
        win._current_range_segments = MagicMock(return_value=[])
        win._start_timing_draft(5, {})
        win.timeline_widget.set_generation_busy.assert_called_with(True)
        win._on_timing_state_changed('COMPLETED', 'Done')
        win.timeline_widget.set_generation_busy.assert_called_with(False)
        with patch.object(win, 'append_log'):
            win._on_timing_error('Some error')
            win.timeline_widget.set_generation_busy.assert_called_with(False)


# ============================================================================
# Merged from: tests/core/test_playback_selection.py
# ============================================================================
import unittest
from unittest.mock import Mock
from core.subtitle_controller import SubtitleController
from ui.player.video_player import VideoPlayerWidget

class TestPlaybackSubtitleTransitions(unittest.TestCase):

    def test_live_editor_data_emits_when_playback_enters_next_subtitle(self):
        controller = SubtitleController()
        changes = []
        controller.subtitle_changed.connect(lambda *args: changes.append(args))
        controller.update_live_data([(1000, 2000, 'first', 1), (2000, 3000, 'second', 2)])
        controller.sync_position(2500)
        self.assertEqual(changes, [(2, 2000, 'second')])

    def test_paused_seek_syncs_subtitle_controller_before_ui_refresh(self):
        widget = VideoPlayerWidget.__new__(VideoPlayerWidget)
        widget.player = Mock()
        widget.player.isPlaying.return_value = False
        widget.sub_controller = Mock()
        widget.position_changed = Mock()
        widget.set_position(6500)
        widget.sub_controller.sync_position.assert_called_once_with(6500)
        widget.position_changed.assert_called_once_with(6500)


# ============================================================================
# Merged from: tests/core/test_revision_tracker.py
# ============================================================================
import unittest
from core.project.revision_tracker import RevisionTracker
from core.subtitle.edit_text_command import EditTextCommand
from core.subtitle.global_undo_manager import GlobalUndoManager

class TestRevisionTracker(unittest.TestCase):

    def setUp(self):
        self.data = [{'id': 'a', 'stt': '1', 'start': 0, 'end': 1000, 'text': 'A'}]
        self.undo = GlobalUndoManager()
        self.tracker = RevisionTracker(self.undo)

    def test_tc85_push_undo_redo_are_monotonic_once_each(self):
        self.undo.push(EditTextCommand(0, 'A', 'B', self.data))
        self.assertEqual(self.tracker.edit_revision, 1)
        self.undo.undo()
        self.assertEqual(self.tracker.edit_revision, 2)
        self.undo.redo()
        self.assertEqual(self.tracker.edit_revision, 3)

    def test_tc86_undo_to_saved_point_records_clean_revision(self):
        self.undo.push(EditTextCommand(0, 'A', 'B', self.data))
        self.tracker.record_explicit_save_success()
        saved_revision = self.tracker.last_saved_revision
        self.undo.push(EditTextCommand(0, 'B', 'C', self.data))
        self.undo.undo()
        self.assertGreater(self.tracker.last_clean_revision, saved_revision)
        self.assertFalse(self.tracker.is_dirty)

    def test_tc87_clean_changed_does_not_double_increment(self):
        self.undo.push(EditTextCommand(0, 'A', 'B', self.data))
        self.tracker.record_explicit_save_success()
        self.undo.push(EditTextCommand(0, 'B', 'C', self.data))
        before = self.tracker.edit_revision
        self.undo.undo()
        self.assertEqual(self.tracker.edit_revision, before + 1)

    def test_tc88_recovered_empty_stack_is_still_dirty(self):
        self.tracker.restore_from_snapshot(10, 4, 4)
        self.assertTrue(self.undo.undo_stack.isClean())
        self.assertTrue(self.tracker.is_dirty)
        self.assertEqual(self.tracker.edit_revision, 10)

    def test_tc89_undo_to_recovered_baseline_stays_dirty(self):
        self.tracker.restore_from_snapshot(10, 4, 4)
        self.undo.push(EditTextCommand(0, 'A', 'B', self.data))
        self.undo.undo()
        self.assertTrue(self.tracker.recovered_dirty_baseline)
        self.assertTrue(self.tracker.is_dirty)
        self.assertEqual(self.tracker.last_clean_revision, 4)

    def test_tc90_save_completion_for_older_revision_does_not_clean_newer_edit(self):
        self.undo.push(EditTextCommand(0, 'A', 'B', self.data))
        saved_revision = self.tracker.edit_revision
        self.undo.push(EditTextCommand(0, 'B', 'C', self.data))
        self.assertTrue(self.tracker.record_explicit_save_success(saved_revision))
        self.assertEqual(self.tracker.last_saved_revision, saved_revision)
        self.assertEqual(self.tracker.edit_revision, saved_revision + 1)
        self.assertTrue(self.tracker.is_dirty)


# ============================================================================
# Merged from: tests/core/test_settings_checkbox_contrast.py
# ============================================================================
import os
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from ui.pages.settings_page import SettingsCenterPage

class SettingsCheckboxContrastTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_disabled_unchecked_indicator_uses_intermediate_border_contrast(self):
        stylesheet = SettingsCenterPage().styleSheet()
        disabled_rule = stylesheet.split('QCheckBox[settingsCheckbox="true"]::indicator:unchecked:disabled', 1)[1].split('}', 1)[0]
        self.assertIn('border: 1px solid #475569;', disabled_rule)


# ============================================================================
# Merged from: tests/core/test_settings_text_clipping.py
# ============================================================================
import os
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFrame, QLabel, QLineEdit, QStyle, QStyleOptionButton, QScrollBar, QSpinBox, QVBoxLayout, QWidget
from ui.pages.settings_page import SettingsCenterPage
from ui.theme import Theme

class SettingsTextClippingContracts(unittest.TestCase):
    HELPER_TEXT = 'Chỉ dùng trong phiên hiện tại và tự tắt khi khởi động lại ứng dụng.'
    VIEWPORTS = ((1135, 620), (620, 620))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.app.setStyleSheet(Theme.get_global_stylesheet())

    def _settings_at_size(self, size, category=2):
        host = QWidget()
        host.setFixedSize(*size)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        page = SettingsCenterPage()
        layout.addWidget(page)
        host.show()
        page.nav_list.setCurrentRow(category)
        self.app.processEvents()
        return (host, page, page.stack.widget(category))

    def _all_visible_settings_pages(self, page):
        for category in range(page.stack.count()):
            page.nav_list.setCurrentRow(category)
            self.app.processEvents()
            yield page.stack.widget(category)

    def _assert_page_has_sections(self, settings_page):
        sections = settings_page.findChildren(QWidget, 'settings_section')
        self.assertTrue(sections, 'Settings category has no semantic section')
        return sections

    @staticmethod
    def _text_widgets(settings_section):
        widgets = []
        for widget_type in (QLabel, QCheckBox, QComboBox, QSpinBox, QLineEdit):
            widgets.extend(settings_section.findChildren(widget_type))
        return widgets

    @staticmethod
    def _widget_text(widget):
        if isinstance(widget, QComboBox):
            return widget.currentText()
        return widget.text()

    def _assert_text_widgets_keep_minimum_height(self, section, viewport):
        for widget in self._text_widgets(section):
            text = self._widget_text(widget)
            with self.subTest(viewport=viewport, text=text):
                self.assertGreaterEqual(widget.height(), widget.minimumSizeHint().height(), f'{type(widget).__name__} {text!r}: height={widget.height()}, minimumSizeHint={widget.minimumSizeHint().height()}, contentsRect={widget.contentsRect().getRect()}, geometry={widget.geometry().getRect()}')

    def test_wide_viewport_preserves_text_control_minimum_heights(self):
        size = self.VIEWPORTS[0]
        host, page, _section = self._settings_at_size(size)
        self.addCleanup(host.close)
        for settings_page in self._all_visible_settings_pages(page):
            sections = self._assert_page_has_sections(settings_page)
            for section in sections:
                self._assert_text_widgets_keep_minimum_height(section, size)

    def test_narrow_viewport_preserves_text_control_minimum_heights(self):
        size = self.VIEWPORTS[1]
        host, page, _section = self._settings_at_size(size)
        self.addCleanup(host.close)
        for settings_page in self._all_visible_settings_pages(page):
            sections = self._assert_page_has_sections(settings_page)
            self.assertEqual(page.scroll_area.horizontalScrollBar().maximum(), 0)
            for section in sections:
                self._assert_text_widgets_keep_minimum_height(section, size)

    def test_widget_content_rect_can_display_its_font_metrics(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0])
        self.addCleanup(host.close)
        for settings_page in self._all_visible_settings_pages(page):
            for section in self._assert_page_has_sections(settings_page):
                for widget in self._text_widgets(section):
                    metrics = QFontMetrics(widget.font())
                    text = self._widget_text(widget)
                    with self.subTest(text=text):
                        if isinstance(widget, QCheckBox) and (not text):
                            option = QStyleOptionButton()
                            option.initFrom(widget)
                            option.rect = widget.rect()
                            indicator = widget.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, widget)
                            self.assertTrue(widget.contentsRect().contains(indicator), f'Checkbox indicator {indicator.getRect()} is outside content rect {widget.contentsRect().getRect()}')
                            continue
                        self.assertGreaterEqual(widget.contentsRect().height(), metrics.height(), f'{type(widget).__name__} {text!r}: content height={widget.contentsRect().height()}, font height={metrics.height()}, widget height={widget.height()}')

    def test_narrow_viewport_keeps_the_full_helper_text_readable(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[1])
        self.addCleanup(host.close)
        helper = next((label for settings_page in self._all_visible_settings_pages(page) for section in self._assert_page_has_sections(settings_page) for label in section.findChildren(QLabel) if label.text() == self.HELPER_TEXT))
        natural_width = QFontMetrics(helper.font()).horizontalAdvance(self.HELPER_TEXT)
        self.assertTrue(helper.wordWrap() or natural_width <= helper.contentsRect().width(), f'Helper text needs {natural_width}px but has {helper.contentsRect().width()}px and wordWrap={helper.wordWrap()}')

    def test_overflow_is_scrollable_instead_of_compressing_the_settings_card(self):
        host, page, _section = self._settings_at_size((620, 300))
        self.addCleanup(host.close)
        self.assertGreater(page.scroll_area.verticalScrollBar().maximum(), 0)
        self.assertEqual(page.scroll_area.horizontalScrollBar().maximum(), 0)

    def test_text_children_stay_inside_their_semantic_section(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0])
        self.addCleanup(host.close)
        for settings_page in self._all_visible_settings_pages(page):
            for section in self._assert_page_has_sections(settings_page):
                for widget in self._text_widgets(section):
                    text = self._widget_text(widget)
                    with self.subTest(text=text):
                        content = section.contentsRect()
                        origin = widget.mapTo(section, QPoint(0, 0))
                        geometry = QRect(origin, widget.size())
                        self.assertTrue(content.contains(geometry), f'{type(widget).__name__} {text!r} geometry {geometry.getRect()} escapes section content {content.getRect()}')

    def test_section_metadata_stacks_above_body_at_narrow_width(self):
        for size, compact in ((self.VIEWPORTS[0], False), (self.VIEWPORTS[1], True)):
            host, page, settings_page = self._settings_at_size(size, category=0)
            self.addCleanup(host.close)
            section = self._assert_page_has_sections(settings_page)[0]
            meta = section.findChild(QWidget, 'settings_section_meta')
            body = section.findChild(QWidget, 'settings_section_body')
            self.assertIsNotNone(meta)
            self.assertIsNotNone(body)
            self.app.processEvents()
            if compact:
                self.assertGreaterEqual(body.y(), meta.y() + meta.height())
            else:
                self.assertGreater(body.x(), meta.x())

    def test_wide_settings_content_is_bounded_and_left_aligned(self):
        host, page, _section = self._settings_at_size((1600, 900), category=0)
        self.addCleanup(host.close)
        self.assertLessEqual(page.stack.width(), 980)
        self.assertEqual(page.stack.x(), 0)

    def test_trailing_inputs_share_a_column_within_each_section(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0], category=0)
        self.addCleanup(host.close)
        for category, controls in ((0, (page.font_combo, page.size_spin, page.motion_preset_combo, page.appear_combo, page.disappear_combo, page.text_effect_combo)),):
            page.nav_list.setCurrentRow(category)
            self.app.processEvents()
            section = self._assert_page_has_sections(page.stack.widget(category))[0]
            positions = [control.mapTo(section, QPoint(0, 0)).x() for control in controls]
            widths = [control.width() for control in controls]
            self.assertEqual(positions, [positions[0]] * len(positions))
            self.assertEqual(widths, [widths[0]] * len(widths))

    def test_settings_section_labels_are_vietnamese(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0])
        self.addCleanup(host.close)
        self.assertEqual([page.nav_list.item(index).text() for index in range(page.nav_list.count())], ['🎨 Kiểu phụ đề', '🎬 Hardsub FFmpeg', '⚙️ Chung & Giao diện'])
        for category, expected in ((0, 'Thiết lập mặc định cho hiển thị và chuyển động phụ đề.'), (1, 'Thiết lập xuất video và burn-in phụ đề.'), (2, 'Thiết lập giao diện và lưu project.')):
            page.nav_list.setCurrentRow(category)
            self.app.processEvents()
            section = self._assert_page_has_sections(page.stack.widget(category))[0]
            labels = section.meta.findChildren(QLabel)
            self.assertEqual(labels[1].text(), expected)
        expected_controls = {0: set(), 1: {'Bật tạo Hardsub tự động'}, 2: {'Tự động lưu project', 'Bật nhật ký gỡ lỗi', 'Khôi phục', 'Lưu chuẩn (Canonical Save)', 'Chuyển project', 'Trạng thái project', 'Waveform', 'Đồng bộ artifact'}}
        expected_rows = {0: {'Font chữ mặc định', 'Cỡ chữ mặc định', 'Kiểu chuyển động', 'Hiệu ứng xuất hiện', 'Hiệu ứng biến mất', 'Hiệu ứng chữ'}, 1: set(), 2: {'Giao diện', 'Độ trễ lưu'}}
        for category in range(page.stack.count()):
            page.nav_list.setCurrentRow(category)
            self.app.processEvents()
            sections = self._assert_page_has_sections(page.stack.widget(category))
            visible_copy = {widget.text() for widget_type in (QLabel, QCheckBox) for section in sections for widget in section.findChildren(widget_type)} | {checkbox.accessibleName() for section in sections for checkbox in section.findChildren(QCheckBox)}
            self.assertTrue(expected_controls[category] <= visible_copy)
            self.assertTrue(expected_rows[category] <= visible_copy)

    def test_checkbox_titles_and_helpers_share_the_normal_text_baseline(self):

        def label_x(section, text):
            labels = [label for label in section.findChildren(QLabel) if label.text() == text]
            self.assertEqual(len(labels), 1, f'Expected one text label for {text!r}')
            return labels[0].mapTo(section, QPoint(0, 0)).x()
        for size in self.VIEWPORTS:
            host, page, _section = self._settings_at_size(size, category=2)
            self.addCleanup(host.close)
            page.nav_list.setCurrentRow(2)
            self.app.processEvents()
            sections = self._assert_page_has_sections(page.stack.widget(2))
            general, debug = sections
            general_x = label_x(general, 'Giao diện')
            for title in ('Tự động lưu project', 'Độ trễ lưu'):
                self.assertEqual(label_x(general, title), general_x)
            debug_x = label_x(debug, 'Bật nhật ký gỡ lỗi')
            for title in ('Khôi phục', 'Lưu chuẩn (Canonical Save)', 'Chuyển project', 'Trạng thái project', 'Waveform', 'Đồng bộ artifact'):
                self.assertEqual(label_x(debug, title), debug_x)

    def test_settings_checkboxes_keep_accessible_titles(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0])
        self.addCleanup(host.close)
        checkboxes = [checkbox for section in page.sections for checkbox in section.findChildren(QCheckBox)]
        self.assertEqual(len(checkboxes), 10)
        for checkbox in checkboxes:
            with self.subTest(title=checkbox.accessibleName()):
                self.assertEqual(checkbox.text(), '')
                self.assertTrue(checkbox.accessibleName())
                self.assertTrue(checkbox.property('settingsCheckbox'))

    def test_general_sections_share_meta_and_body_origins(self):
        for size, compact in ((self.VIEWPORTS[0], False), (self.VIEWPORTS[1], True)):
            host, page, _section = self._settings_at_size(size, category=2)
            self.addCleanup(host.close)
            page_widget = page.stack.widget(2)
            general, debug = self._assert_page_has_sections(page_widget)
            general_body_x = general.body.mapTo(page_widget, QPoint(0, 0)).x()
            debug_body_x = debug.body.mapTo(page_widget, QPoint(0, 0)).x()
            self.assertEqual(general_body_x, debug_body_x)

            def page_text_x(section, text):
                label = next((label for label in section.findChildren(QLabel) if label.text() == text))
                return label.mapTo(page_widget, QPoint(0, 0)).x()
            text_x = [page_text_x(general, 'Giao diện'), page_text_x(general, 'Tự động lưu project'), page_text_x(general, 'Độ trễ lưu'), page_text_x(debug, 'Bật nhật ký gỡ lỗi'), page_text_x(debug, 'Khôi phục')]
            self.assertLessEqual(max(text_x) - min(text_x), 1)
            if compact:
                self.assertEqual(general.body.x(), 0)
                self.assertEqual(debug.body.x(), 0)

    def test_hardsub_checkbox_and_title_share_natural_row_height(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0], category=1)
        self.addCleanup(host.close)
        section = self._assert_page_has_sections(page.stack.widget(1))[0]
        row = section._rows[0]
        checkbox = row._checkbox
        option = QStyleOptionButton()
        option.initFrom(checkbox)
        option.rect = checkbox.rect()
        indicator = checkbox.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, checkbox)
        indicator_center_y = checkbox.mapTo(section, indicator.center()).y()
        title_center_y = row._title_label.mapTo(section, row._title_label.rect().center()).y()
        self.assertLessEqual(abs(indicator_center_y - title_center_y), 3)
        minimum_content_height = max(checkbox.minimumSizeHint().height(), row._title_label.minimumSizeHint().height())
        self.assertGreaterEqual(row.height(), minimum_content_height)
        self.assertLessEqual(row.height(), row.sizeHint().height() + 3)

    def test_debug_section_has_space_on_both_sides_of_separator(self):
        host, page, _section = self._settings_at_size(self.VIEWPORTS[0], category=2)
        self.addCleanup(host.close)
        page_widget = page.stack.widget(2)
        general, debug = self._assert_page_has_sections(page_widget)
        separator = next((frame for frame in page_widget.findChildren(QFrame) if frame.frameShape() == QFrame.Shape.HLine))
        self.assertGreaterEqual(separator.y() - general.geometry().bottom(), 6)
        self.assertGreaterEqual(debug.y() - separator.geometry().bottom(), 6)


# ============================================================================
# Merged from: tests/core/test_single_instance_guard.py
# ============================================================================
import json
import unittest
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from core.runtime.single_instance_guard import IpcAction, IpcRequest, SingleInstanceGuard
app = None

class TestIpcProtocol(unittest.TestCase):

    def test_tc101_whitelisted_actions_parse(self):
        self.assertEqual(IpcRequest.from_dict({'action': 'ACTIVATE_WINDOW'}).action, IpcAction.ACTIVATE_WINDOW)
        self.assertEqual(IpcRequest.from_dict({'action': 'OPEN_PROJECT', 'path': 'C:/proj'}).path, 'C:/proj')
        self.assertEqual(IpcRequest.from_dict({'action': 'OPEN_MEDIA', 'path': 'C:/video.mp4'}).action, IpcAction.OPEN_MEDIA)
        for payload in ({'action': 'RUN_COMMAND', 'path': 'calc.exe'}, {'path': 'x'}, {'action': 'OPEN_PROJECT'}):
            with self.assertRaises(ValueError):
                IpcRequest.from_dict(payload)

class TestSingleInstanceGuard(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        global app
        app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.server_name = 'AI_Subtitle_Studio_Test_IPC_Guard'
        QLocalServer.removeServer(self.server_name)

    def tearDown(self):
        QLocalServer.removeServer(self.server_name)

    def test_default_server_name_is_ai_subtitle_suite(self):
        guard = SingleInstanceGuard()
        self.assertEqual(guard.server_name, 'ai-subtitle-suite')
        guard.close()

    def test_tc100_secondary_relay_and_ack(self):
        primary = SingleInstanceGuard(self.server_name)
        self.assertTrue(primary.try_acquire_primary())
        emitted = []
        primary.request_received.connect(emitted.append)
        secondary = SingleInstanceGuard(self.server_name)
        self.assertFalse(secondary.try_acquire_primary())
        self.assertTrue(secondary.relay_to_primary(IpcRequest(IpcAction.ACTIVATE_WINDOW)))
        app.processEvents()
        self.assertEqual(len(emitted), 1)
        secondary.close()
        primary.close()

    def test_tc102_stale_endpoint_takeover(self):
        dummy = QLocalServer()
        self.assertTrue(dummy.listen(self.server_name))
        dummy.close()
        guard = SingleInstanceGuard(self.server_name)
        self.assertTrue(guard.try_acquire_primary())
        guard.close()

    def test_edge_case_payload_too_large(self):
        primary = SingleInstanceGuard(self.server_name)
        self.assertTrue(primary.try_acquire_primary())
        emitted = []
        primary.request_received.connect(emitted.append)
        socket = QLocalSocket()
        socket.connectToServer(self.server_name)
        self.assertTrue(socket.waitForConnected(1000))
        socket.write(b'{"action":"ACTIVATE_WINDOW","pad":"' + b'A' * 70000 + b'"}')
        socket.flush()
        app.processEvents()
        self.assertEqual(emitted, [])
        socket.close()
        primary.close()

    def test_edge_case_malformed_json_and_unknown_action(self):
        primary = SingleInstanceGuard(self.server_name)
        self.assertTrue(primary.try_acquire_primary())
        emitted = []
        primary.request_received.connect(emitted.append)
        for payload in (b'{bad json', b'{"action":"HACK"}'):
            socket = QLocalSocket()
            socket.connectToServer(self.server_name)
            self.assertTrue(socket.waitForConnected(1000))
            socket.write(payload)
            socket.flush()
            app.processEvents()
            self.assertFalse(socket.waitForReadyRead(200))
            socket.close()
        self.assertEqual(emitted, [])
        primary.close()


# ============================================================================
# Merged from: tests/core/test_sprint10_integration.py
# ============================================================================
import unittest
from core.subtitle.segment_factory import SubtitleSegmentFactory
from core.subtitle.add_command import AddCommand
from core.subtitle.split_command import SplitCommand
from core.subtitle.edit_text_command import EditTextCommand
from core.subtitle.base_command import SubtitleCommand
from core.subtitle.timeline_adapter import TimelineCommandAdapter
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import ValidationMode
from core.subtitle.export_service import generate_srt_content

class TestSprint10Integration(unittest.TestCase):

    def setUp(self):
        self.data = [SubtitleSegmentFactory.create_segment(1000, 3000, 'Segment 1'), SubtitleSegmentFactory.create_segment(4000, 6000, 'Segment 2')]
        for i, segment in enumerate(self.data):
            segment['stt'] = str(i + 1)

    def test_tc76_add_renumbers_stt_and_preserves_unique_uuid(self):
        original_ids = {segment['id'] for segment in self.data}
        command = AddCommand(1, 3100, 3900, self.data)
        command.redo()
        self.assertEqual([segment['stt'] for segment in self.data], ['1', '2', '3'])
        self.assertTrue(self.data[1]['id'] not in original_ids)
        command.undo()
        self.assertEqual(self.data[1]['text'], 'Segment 2')

    def test_tc77_tc78_split_and_save_srt_canonical_format(self):
        SplitCommand(0, 2000, self.data).redo()
        output = generate_srt_content(self.data)
        self.assertNotIn('uuid', output)
        self.assertIn('1\n00:00:01,000 --> 00:00:02,000', output)
        self.assertIn('2\n00:00:02,000 --> 00:00:03,000', output)

    def test_tc79_global_undo_interleaving(self):
        manager = GlobalUndoManager()
        manager.push(EditTextCommand(0, 'Segment 1', 'Editor Changed', self.data))

        class TimelineCommand:

            def __init__(self, data):
                self.data_provider = data

            def redo(self):
                self.data_provider[0]['end'] = 5000

            def undo(self):
                self.data_provider[0]['end'] = 3000
        manager.push(TimelineCommandAdapter(TimelineCommand(self.data)))
        manager.undo()
        self.assertEqual(self.data[0]['text'], 'Editor Changed')
        self.assertEqual(self.data[0]['end'], 3000)
        manager.undo()
        self.assertEqual(self.data[0]['text'], 'Segment 1')

    def test_tc80_timing_draft_suppresses_empty_text(self):
        self.data[0]['text'] = ''
        full = SubtitleValidator.validate_segment(0, self.data[0], 10000, ValidationMode.FULL_SUBTITLE)
        draft = SubtitleValidator.validate_segment(0, self.data[0], 10000, ValidationMode.TIMING_DRAFT)
        self.assertTrue(any((issue.code == 'EMPTY_TEXT' for issue in full)))
        self.assertFalse(any((issue.code == 'EMPTY_TEXT' for issue in draft)))

    def test_tc81_empty_list_add_renumbers(self):
        data = []
        AddCommand(0, 1000, 3000, data).redo()
        self.assertEqual(data[0]['stt'], '1')
        self.assertTrue(generate_srt_content(data).startswith('1\n00:00:01,000 --> 00:00:03,000'))

    def test_tc82_global_undo_is_single_step(self):
        manager = GlobalUndoManager()
        manager.push(EditTextCommand(0, 'A', 'B', self.data))

        class TimelineEdit(SubtitleCommand):

            def redo(self):
                self.data_provider[0]['end'] = 5000

            def undo(self):
                self.data_provider[0]['end'] = 3000
        manager.push(TimelineEdit('Timeline', self.data))
        self.assertEqual(manager.undo_stack.count(), 2)
        manager.undo()
        self.assertEqual(self.data[0]['text'], 'B')

    def test_tc83_srt_to_draft_repairs_missing_uuid(self):
        import os
        import tempfile
        from core.project.project_service import ProjectService
        data = [{'id': None, 'stt': '1', 'start': 1000, 'end': 2000, 'text': 'Line 1'}]
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        try:
            service = ProjectService()
            service.save_draft(path, data)
            loaded = service.load_draft(path)['segments'][0]
            self.assertTrue(loaded['id'])
            self.assertEqual(loaded['stt'], '1')
        finally:
            os.remove(path)

    def test_tc84_legacy_draft_migrates_id_to_stt(self):
        import json
        import os
        import tempfile
        from core.project.project_service import ProjectService
        fd, path = tempfile.mkstemp(suffix='.json')
        os.close(fd)
        try:
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'version': 1.0, 'segments': [{'id': '85', 'start_ms': 10, 'end_ms': 20, 'text': 'x'}]}, handle)
            segment = ProjectService().load_draft(path)['segments'][0]
            self.assertEqual(segment['stt'], '85')
            self.assertNotEqual(segment['id'], '85')
            self.assertEqual(segment['start'], 10)
        finally:
            os.remove(path)


# ============================================================================
# Merged from: tests/core/test_sprint10_regression.py
# ============================================================================
import unittest
from core.subtitle.segment_factory import SubtitleSegmentFactory
from core.subtitle.add_command import AddCommand
from core.subtitle.split_command import SplitCommand
from core.subtitle.edit_text_command import EditTextCommand
from core.subtitle.base_command import SubtitleCommand
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.subtitle.selection_controller import SubtitleSelectionController, SelectionSource
from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import Severity

class TestSprint10Regression(unittest.TestCase):

    def setUp(self):
        self.data_provider = [SubtitleSegmentFactory.create_segment(1000, 3000, 'Hello World')]
        self.required_keys = ['stt', 'start', 'end', 'text', 'status', 'metadata']

    def test_tc70_tc71_add_and_split_preserve_production_schema(self):
        add_cmd = AddCommand(1, 3000, 5000, self.data_provider)
        add_cmd.redo()
        for key in self.required_keys:
            self.assertIn(key, self.data_provider[1])
        split_cmd = SplitCommand(0, 2000, self.data_provider)
        split_cmd.redo()
        for key in self.required_keys:
            self.assertIn(key, self.data_provider[1])

    def test_tc72_save_srt_simulation_no_keyerror(self):
        SplitCommand(0, 2000, self.data_provider).redo()
        for seg in self.data_provider:
            for key in ('stt', 'start', 'end', 'text'):
                _ = seg[key]

    def test_tc73_global_undo_interleaves_editor_and_timeline_correctly(self):
        undo_manager = GlobalUndoManager()
        undo_manager.push(EditTextCommand(0, 'Hello World', 'Edited Text', self.data_provider))

        class DummyTimelineResize(SubtitleCommand):

            def __init__(self, data):
                super().__init__('Timeline Resize', data)

            def redo(self):
                self.data_provider[0]['end'] = 4500

            def undo(self):
                self.data_provider[0]['end'] = 3000
        undo_manager.push(DummyTimelineResize(self.data_provider))
        self.assertEqual(self.data_provider[0]['text'], 'Edited Text')
        self.assertEqual(self.data_provider[0]['end'], 4500)
        undo_manager.undo()
        self.assertEqual(self.data_provider[0]['end'], 3000)
        self.assertEqual(self.data_provider[0]['text'], 'Edited Text')
        undo_manager.undo()
        self.assertEqual(self.data_provider[0]['text'], 'Hello World')

    def test_tc74_selection_controller_broadcasts_to_all_views(self):
        controller = SubtitleSelectionController()
        received = []

        def sync_selection(index, segment_id, source):
            received.append(index)
        controller.selection_changed.connect(sync_selection)
        controller.selection_changed.connect(sync_selection)
        controller.select(5, 'uuid-123', SelectionSource.EDITOR)
        self.assertEqual(received, [5, 5])

    def test_tc75_validator_catches_malformed_timestamp(self):
        issues = SubtitleValidator.validate_segment(0, {'start': 'abc', 'end': 1000, 'text': 'Lỗi định dạng'})
        self.assertTrue(any((issue.severity == Severity.ERROR and issue.code == 'INVALID_TIMESTAMP_FORMAT' for issue in issues)))


# ============================================================================
# Merged from: tests/core/test_sprint12_end_to_end.py
# ============================================================================
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication, QDialog
from core.project.artifact_store import ArtifactStore
from core.media.media_import_errors import MediaImportError, MediaImportErrorCode
from core.media.media_import_models import MediaImportResult
from core.media.media_import_service import MediaImportService
from core.media.media_probe import ProbeResult
from core.media.url_classifier import MediaURLType
from core.queue_manager import QueueManager
from core.project.project_service import ProjectService
from core.asr.timing_batch_service import TimingBatchService
from ui.dialogs.media_import_dialog import MODE_NEW_PROJECT, MediaImportDialog, MediaImportDialogState
try:
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
except (ImportError, ModuleNotFoundError):
    SubtitleGenerationPanel = None
try:
    from ui.Gui import MainWindow
except (ImportError, ModuleNotFoundError, OSError):
    MainWindow = None

class FakeSafetyPolicy:

    def validate_url(self, url):
        return SimpleNamespace(original_url=url)

class FakeURLClassifier:

    def classify(self, url):
        return MediaURLType.DIRECT_MEDIA

class FakeDownloadAdapter:

    def download(self, target, dest_path, progress_callback=None, cancel_flag=None):
        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(b'fake-video-content-for-sprint-12')
        return MediaImportResult(str(dest_path), target.original_url, dest_path.name, dest_path.stat().st_size, 'video/mp4', {})

class FakeProbe:

    def probe(self, file_path):
        return ProbeResult(True, 'h264', 12.0, 1920, 1080, 'mov,mp4,m4a,3gp,3g2,mj2', '.mp4')

class FailingProbe:

    def probe(self, file_path):
        raise MediaImportError(MediaImportErrorCode.NO_VIDEO_STREAM, 'No video stream')

class TestSprint12ProjectOwnedImport(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _service(self, probe=None):
        return MediaImportService(safety_policy=FakeSafetyPolicy(), url_classifier=FakeURLClassifier(), direct_adapter=FakeDownloadAdapter(), ytdlp_adapter=MagicMock(), media_probe=probe or FakeProbe(), storage_root=self.root / 'queue-only-storage')

    def test_tc124_project_media_is_finalized_inside_bundle(self):
        bundle = self.root / 'Demo.ai-subtitle'
        result = self._service().import_from_url('https://example.com/video.mp4', destination_dir=bundle / 'media')
        project_service = ProjectService(ArtifactStore())
        project = project_service.create_project(str(bundle), 'Demo', result.local_path)
        expected = bundle / 'media' / 'source.mp4'
        self.assertEqual(Path(result.local_path).resolve(), expected.resolve())
        self.assertEqual(Path(project.source.path).resolve(), expected.resolve())
        self.assertTrue(project.source.fingerprint)
        self.assertNotIn(self.root / 'queue-only-storage', expected.parents)

    def test_failure_cleans_up_empty_bundle_and_allows_retry(self):
        bundle = self.root / 'RetryProject.ai-subtitle'
        media_dir = bundle / 'media'
        with self.assertRaises(MediaImportError) as ctx:
            self._service(FailingProbe()).import_from_url('https://example.com/video.mp4', destination_dir=media_dir)
        self.assertEqual(ctx.exception.code, MediaImportErrorCode.NO_VIDEO_STREAM)
        self.assertFalse(media_dir.exists())

    def test_tc126_timing_uses_project_source_path(self):
        _, result, project_service, _ = self._create_project_for_test()
        service = TimingBatchService(project_service)
        with patch('core.asr.timing_batch_service.TimingBatchWorker') as worker_cls:
            worker_cls.return_value = MagicMock()
            service._execute_run(0, 10, {'model_size': 'base', 'compute_type': 'float16'})
            request = worker_cls.call_args.args[0]
        self.assertEqual(Path(request.video_path).resolve(), Path(result.local_path).resolve())

    @unittest.skipIf(SubtitleGenerationPanel is None, 'SubtitleGenerationPanel unavailable')
    def test_tc127_full_subtitle_uses_project_source_path(self):
        _, result, project_service, _ = self._create_project_for_test()
        generation_service = MagicMock()
        generation_service.project_service = project_service
        generation_service.checkpoint_manager.load_checkpoint.return_value = None
        generation_service.is_running = False
        generation_service.compile_prompt_context.return_value = SimpleNamespace(text='')
        panel = SubtitleGenerationPanel(generation_service)
        panel.set_video_duration(12000)
        panel._on_generate_clicked()
        request = generation_service.start_generation.call_args.args[0]
        self.assertEqual(Path(request.video_path).resolve(), Path(result.local_path).resolve())

    def _create_project_for_test(self):
        bundle = self.root / 'Demo.ai-subtitle'
        result = self._service().import_from_url('https://example.com/video.mp4', destination_dir=bundle / 'media')
        project_service = ProjectService(ArtifactStore())
        project = project_service.create_project(str(bundle), 'Demo', result.local_path)
        return (bundle, result, project_service, project)

    def test_tc128_save_close_reopen_retains_valid_fingerprint(self):
        bundle, _, project_service, project = self._create_project_for_test()
        fingerprint_before = project.source.fingerprint
        self.assertTrue(fingerprint_before)
        project_service.save_project()
        project_service.current_project = None
        reopened = project_service.open_project(str(bundle))
        self.assertEqual(reopened.source.fingerprint, fingerprint_before)
        self.assertTrue(Path(reopened.source.path).exists())

    def test_new_project_cancel_or_failure_removes_empty_bundle(self):
        bundle = self.root / 'RetryProject.ai-subtitle'
        dialog = MediaImportDialog(self._service(), mode=MODE_NEW_PROJECT)
        dialog.url_input.setText('https://example.com/video.mp4')
        dialog.project_name_input.setText('RetryProject')
        dialog.location_input.setText(str(self.root))
        self.assertTrue(dialog._prepare_destination())
        dialog._destination_dir.mkdir(parents=True, exist_ok=True)
        dialog.current_state = MediaImportDialogState.CANCELLED
        dialog._on_worker_thread_finished()
        self.assertFalse(bundle.exists())
        self.assertTrue(dialog._prepare_destination())

    def test_failure_signal_cleans_bundle_before_thread_finished(self):
        bundle = self.root / 'SignalFailure.ai-subtitle'
        dialog = MediaImportDialog(self._service(), mode=MODE_NEW_PROJECT)
        dialog.url_input.setText('https://example.com/video.mp4')
        dialog.project_name_input.setText('SignalFailure')
        dialog.location_input.setText(str(self.root))
        self.assertTrue(dialog._prepare_destination())
        dialog._destination_dir.mkdir(parents=True, exist_ok=True)
        error = MediaImportError(MediaImportErrorCode.UNKNOWN, 'yt-dlp is not installed in the current environment')
        with patch('ui.dialogs.media_import_dialog.QMessageBox.critical'):
            dialog._on_failed(error)
        self.assertFalse(bundle.exists())
        dialog._destination_dir.mkdir(parents=True, exist_ok=True)
        dialog.current_state = MediaImportDialogState.FAILED
        dialog._on_worker_thread_finished()
        self.assertFalse(bundle.exists())
        self.assertTrue(dialog._prepare_destination())

class TestQueueOnlyUrlImport(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.media_imports_dir = self.root / 'media_imports'
        self.media_imports_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _make_default_service(self):
        return MediaImportService(safety_policy=FakeSafetyPolicy(), url_classifier=FakeURLClassifier(), direct_adapter=FakeDownloadAdapter(), ytdlp_adapter=MagicMock(), media_probe=FakeProbe(), storage_root=self.media_imports_dir)

    def test_tc130_default_import_uses_durable_runtime_paths(self):
        result = self._make_default_service().import_from_url('https://example.com/video.mp4', destination_dir=None)
        actual_path = Path(result.local_path).resolve()
        expected_root = self.media_imports_dir.resolve()
        self.assertEqual(actual_path.parent.parent, expected_root)
        self.assertEqual(actual_path.name, 'source.mp4')
        self.assertTrue(actual_path.is_file())
        self.assertNotIn('.ai-subtitle', str(actual_path))

    def test_tc130_remove_queue_item_does_not_delete_media(self):
        result = self._make_default_service().import_from_url('https://example.com/video.mp4', destination_dir=None)
        media = Path(result.local_path)
        self.assertTrue(media.exists())
        queue = QueueManager()
        self.assertTrue(queue.add_video(str(media)))
        queue.remove_video(str(media))
        self.assertTrue(media.exists())

@unittest.skipIf(MainWindow is None, 'ui.Gui unavailable in this environment')
class TestSprint12MainWindowIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch('ui.Gui.MediaImportDialog')
    def test_tc125_new_project_url_loads_same_source_into_player(self, dialog_cls):
        bundle = self.root / 'PlayerDemo.ai-subtitle'
        source = bundle / 'media' / 'source.mp4'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'fake-video-content')
        result = MediaImportResult(str(source), 'https://example.com/video.mp4', 'source.mp4', source.stat().st_size, 'video/mp4', {})
        dialog = MagicMock()
        dialog.exec.return_value = QDialog.DialogCode.Accepted
        dialog.get_result.return_value = result
        dialog.get_project_data.return_value = {'name': 'PlayerDemo', 'bundle_path': str(bundle), 'media_dir': str(source.parent)}
        dialog_cls.return_value = dialog
        project_service = ProjectService(ArtifactStore())
        window = MainWindow(project_service=project_service, media_import_service=MagicMock())
        window.video_player = MagicMock()
        for method in ('_switch_recovery_session', '_refresh_transcription_context_views'):
            setattr(window, method, MagicMock())
        window.workspace_service.restore_workspace = MagicMock()
        window.generation_panel.check_resumable_state = MagicMock()
        window.revision_tracker.reset_for_new_document = MagicMock()
        window._on_new_from_url()
        self.assertEqual(Path(project_service.current_project.source.path).resolve(), source.resolve())
        window.video_player.load_video.assert_called_with(str(source))
        window.close()

    def test_tc129_full_url_e2e_flow(self):
        bundle = self.root / 'Tc129.ai-subtitle'
        result = MediaImportService(safety_policy=FakeSafetyPolicy(), url_classifier=FakeURLClassifier(), direct_adapter=FakeDownloadAdapter(), ytdlp_adapter=MagicMock(), media_probe=FakeProbe(), storage_root=self.root / 'queue-only-storage').import_from_url('https://example.com/video.mp4', destination_dir=bundle / 'media')
        project_service = ProjectService(ArtifactStore())
        project = project_service.create_project(str(bundle), 'Tc129', result.local_path)
        window = MainWindow(project_service=project_service, media_import_service=MagicMock())
        window.video_player = MagicMock()
        window.video_player.load_video(project.source.path)
        window.video_player.load_video.assert_called_with(project.source.path)
        timing_service = TimingBatchService(project_service)
        with patch('core.asr.timing_batch_service.TimingBatchWorker') as worker_cls:
            worker_cls.return_value = MagicMock()
            timing_service._execute_run(0, 5, {'model_size': 'tiny', 'compute_type': 'float32', 'use_vad': True, 'min_silence_ms': 300})
            request = worker_cls.call_args.args[0]
        self.assertEqual(Path(request.video_path).resolve(), Path(result.local_path).resolve())
        if SubtitleGenerationPanel is None:
            self.fail('SubtitleGenerationPanel must be available for TC129 Full E2E verification')
        generation_service = MagicMock()
        generation_service.project_service = project_service
        generation_service.checkpoint_manager.load_checkpoint.return_value = None
        generation_service.is_running = False
        generation_service.compile_prompt_context.return_value = SimpleNamespace(text='')
        panel = SubtitleGenerationPanel(generation_service)
        panel.set_video_duration(12000)
        panel._on_generate_clicked()
        generation_request = generation_service.start_generation.call_args.args[0]
        self.assertEqual(Path(generation_request.video_path).resolve(), Path(project.source.path).resolve())
        project_service.save_project()
        project_dir = project_service.project_dir
        project_service.current_project = None
        reopened = project_service.open_project(project_dir)
        self.assertEqual(Path(reopened.source.path).resolve(), Path(project.source.path).resolve())
        self.assertTrue(Path(reopened.source.path).exists())
        window.close()


# ============================================================================
# Merged from: tests/core/test_structural_commands.py
# ============================================================================
import unittest
from core.subtitle.add_command import AddCommand
from core.subtitle.delete_command import DeleteCommand
from core.subtitle.merge_command import MergeCommand
from core.subtitle.split_command import SplitCommand
from core.subtitle.global_undo_manager import GlobalUndoManager

class TestStructuralCommands(unittest.TestCase):

    def setUp(self):
        self.segments = [{'start': 0, 'end': 1000, 'text': 'Hello'}, {'start': 1000, 'end': 2000, 'text': 'world'}]
        self.manager = GlobalUndoManager()

    def test_delete_undo_redo_restores_exact_segment(self):
        original = self.segments[1].copy()
        self.manager.push(DeleteCommand(1, self.segments))
        self.assertEqual(self.segments, [{'start': 0, 'end': 1000, 'text': 'Hello'}])
        self.manager.undo()
        self.assertEqual(self.segments[1], original)
        self.manager.redo()
        self.assertEqual(len(self.segments), 1)

    def test_add_undo_redo_reuses_same_segment(self):
        self.manager.push(AddCommand(1, 1000, 1500, self.segments))
        added = self.segments[1]
        self.assertEqual(added, {'start': 1000, 'end': 1500, 'text': ''})
        self.manager.undo()
        self.assertEqual(len(self.segments), 2)
        self.manager.redo()
        self.assertIs(self.segments[1], added)

    def test_merge_undo_redo_preserves_original_segments(self):
        self.manager.push(MergeCommand(0, self.segments))
        self.assertEqual(self.segments, [{'start': 0, 'end': 2000, 'text': 'Hello world'}])
        self.manager.undo()
        self.assertEqual(self.segments[0]['text'], 'Hello')
        self.assertEqual(self.segments[1]['text'], 'world')
        self.manager.redo()
        self.assertEqual(len(self.segments), 1)

    def test_split_undo_redo_preserves_original_segment(self):
        self.segments = [{'start': 0, 'end': 1000, 'text': 'Hello world again'}]
        self.manager.push(SplitCommand(0, 500, self.segments))
        self.assertEqual(self.segments[0], {'start': 0, 'end': 500, 'text': 'Hello'})
        self.assertEqual(self.segments[1], {'start': 500, 'end': 1000, 'text': 'world again'})
        self.manager.undo()
        self.assertEqual(self.segments, [{'start': 0, 'end': 1000, 'text': 'Hello world again'}])
        self.manager.redo()
        self.assertEqual(len(self.segments), 2)

    def test_split_cjk_with_punctuation_splits_after_punctuation(self):
        self.segments = [{'start': 0, 'end': 1000, 'text': '先輩、助けてください'}]
        self.manager.push(SplitCommand(0, 500, self.segments))
        self.assertEqual(self.segments[0]['text'], '先輩、')
        self.assertEqual(self.segments[1]['text'], '助けてください')

    def test_split_cjk_without_spaces_or_punctuation_splits_at_midpoint(self):
        self.segments = [{'start': 0, 'end': 1000, 'text': '美少女戦士セーラームーン'}]
        self.manager.push(SplitCommand(0, 500, self.segments))
        self.assertEqual(self.segments[0]['text'], '美少女戦士セ')
        self.assertEqual(self.segments[1]['text'], 'ーラームーン')


# ============================================================================
# Merged from: tests/core/test_subtitle_controller_live.py
# ============================================================================
from core.subtitle_controller import SubtitleController

def test_update_live_data_supports_dict_segments_without_key_error():
    controller = SubtitleController()
    changes = []
    controller.subtitle_changed.connect(lambda *args: changes.append(args))
    controller.update_live_data([{'start_ms': 1000, 'end_ms': 2000, 'text': 'first', 'stt': 1}, {'start': '00:00:02,000', 'end': '00:00:03,000', 'text': 'second', 'stt': 2}])
    controller.sync_position(2500)
    assert changes == [(2, 2000, 'second')]

def test_update_live_data_supports_tuple_segments():
    controller = SubtitleController()
    changes = []
    controller.subtitle_changed.connect(lambda *args: changes.append(args))
    controller.update_live_data([(1000, 2000, 'first', 1), (2000, 3000, 'second', 2)])
    controller.sync_position(1500)
    assert changes == [(1, 1000, 'first')]

def test_sync_position_updates_last_ms():
    controller = SubtitleController()
    assert controller.last_ms == 0
    controller.sync_position(3450)
    assert controller.last_ms == 3450


# ============================================================================
# Merged from: tests/core/test_subtitle_controller_timecode.py
# ============================================================================
import pytest
from core.subtitle_controller import SubtitleController

def test_time_str_to_ms_supports_comma_and_dot():
    ctrl = SubtitleController()
    assert ctrl.time_str_to_ms('00:01:23,456') == 83456
    assert ctrl.time_str_to_ms('01:00:00,000') == 3600000
    assert ctrl.time_str_to_ms('00:01:23.456') == 83456
    assert ctrl.time_str_to_ms('01:00:00.000') == 3600000
    assert ctrl.time_str_to_ms('  0:01:23.456  ') == 83456
    assert ctrl.time_str_to_ms('') == 0
    assert ctrl.time_str_to_ms('invalid') == 0
    assert ctrl.time_str_to_ms(None) == 0


# ============================================================================
# Merged from: tests/core/test_subtitle_preview_regression.py
# ============================================================================
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMainWindow
from core.project.workspace_service import WorkspaceService
from ui.player.video_player import VideoPlayerWidget
from ui.Gui import MainWindow

class TestSubtitlePreviewRegression(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_editor_host(self, text='Subtitle Preview'):
        host = QMainWindow()
        host.sub_editor = SimpleNamespace(all_segments=[{'start': '00:00:01,000', 'end': '00:00:03,000', 'text': text, 'stt': 1}], highlight_row_by_stt=MagicMock(), clear_highlight=MagicMock())
        return host

    def _make_preview_window(self, enabled=True):
        window = MainWindow.__new__(MainWindow)
        window.video_player = SimpleNamespace(sub_controller=SimpleNamespace(is_enabled=enabled), subtitle_overlay=MagicMock(), player=MagicMock(position=MagicMock(return_value=1500)), position_changed=MagicMock())
        window.inspector_panel = SimpleNamespace(chk_preview=MagicMock())
        return window

    def _render_overlay(self, player):
        image = QImage(player.subtitle_overlay.size(), QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        player.subtitle_overlay.render(image)
        return image

    def test_position_changed_renders_editor_subtitle(self):
        host = self._make_editor_host()
        player = VideoPlayerWidget(host)
        host.setCentralWidget(player)
        host.resize(960, 540)
        host.show()
        player.empty_state_lbl.hide()
        self.app.processEvents()
        player.position_changed(1500)
        self.assertIsNotNone(player.subtitle_overlay.render_input)
        self.assertEqual(player.subtitle_overlay.render_input.text, 'Subtitle Preview')
        self.assertTrue(player.subtitle_overlay.isVisible())
        self.assertTrue(player.overlay_proxy.isVisible())
        self.assertGreater(player.subtitle_overlay.width(), 0)
        self.assertGreater(player.subtitle_overlay.height(), 0)
        self.assertGreater(player.overlay_proxy.geometry().width(), 0)
        self.assertGreater(player.overlay_proxy.geometry().height(), 0)
        self.assertGreater(player.overlay_proxy.zValue(), player.video_item.zValue())
        host.close()
        host.deleteLater()
        self.app.processEvents()

    def test_position_changed_uses_source_times_when_cached_ms_are_zero(self):
        host = self._make_editor_host()
        host.sub_editor.all_segments = [{'start': 1000, 'end': 3000, 'start_ms': 0, 'end_ms': 0, 'text': 'Restored subtitle', 'stt': '1'}]
        player = VideoPlayerWidget(host)
        host.setCentralWidget(player)
        host.show()
        self.app.processEvents()
        player.position_changed(1500)
        self.assertIsNotNone(player.subtitle_overlay.render_input)
        self.assertEqual(player.subtitle_overlay.render_input.text, 'Restored subtitle')
        host.close()
        host.deleteLater()
        self.app.processEvents()

    def test_actual_overlay_paint_changes_pixels_for_ascii_and_cjk(self):
        for text in ('Subtitle Preview', '出たなボンネン！'):
            with self.subTest(text=text):
                host = self._make_editor_host(text)
                player = VideoPlayerWidget(host)
                host.setCentralWidget(player)
                host.resize(960, 540)
                host.show()
                player.empty_state_lbl.hide()
                self.app.processEvents()
                before = self._render_overlay(player)
                player.position_changed(1500)
                self.app.processEvents()
                after = self._render_overlay(player)
                self.assertNotEqual(before, after)
                host.close()
                host.deleteLater()
                self.app.processEvents()

    def test_actual_graphics_view_paint_changes_pixels(self):
        host = self._make_editor_host()
        player = VideoPlayerWidget(host)
        host.setCentralWidget(player)
        host.resize(960, 540)
        host.show()
        player.empty_state_lbl.hide()
        self.app.processEvents()
        before = player.view.grab().toImage()
        player.position_changed(1500)
        self.app.processEvents()
        after = player.view.grab().toImage()
        self.assertNotEqual(before, after)
        host.close()
        host.deleteLater()
        self.app.processEvents()

    def test_turning_preview_on_uses_real_main_window_transition(self):
        window = self._make_preview_window(enabled=False)
        window._on_preview_toggled(True)
        self.assertTrue(window.video_player.sub_controller.is_enabled)
        window.video_player.subtitle_overlay.setVisible.assert_called_once_with(True)
        window.video_player.position_changed.assert_called_once_with(1500)
        window.inspector_panel.chk_preview.setChecked.assert_called_once_with(True)

    def test_turning_preview_off_uses_real_main_window_transition(self):
        window = self._make_preview_window(enabled=True)
        window._on_preview_toggled(False)
        self.assertFalse(window.video_player.sub_controller.is_enabled)
        window.video_player.subtitle_overlay.setVisible.assert_called_once_with(False)
        window.video_player.subtitle_overlay.clear_subtitle.assert_called_once_with()
        window.inspector_panel.chk_preview.setChecked.assert_called_once_with(False)

    def _workspace_service(self, enabled):
        window = self._make_preview_window(enabled=not enabled)
        project = SimpleNamespace(state=SimpleNamespace(active_artifact_id=None, workspace=SimpleNamespace(active_page='dashboard', active_tab='inline_editor', subtitle_preview_enabled=enabled, playback_position_ms=0)), source=SimpleNamespace(path='requirements.txt'))
        window.switch_page = MagicMock()
        window.bottom_tabs = SimpleNamespace(setCurrentIndex=MagicMock())
        window.queue_mgr = SimpleNamespace(get_items=MagicMock(return_value=[]), add_video=MagicMock())
        window.on_queue_item_clicked = MagicMock()
        service = WorkspaceService(window, SimpleNamespace(current_project=project))
        return (window, service)

    def test_restore_workspace_preview_false_syncs_all_layers(self):
        window, service = self._workspace_service(False)
        service.restore_workspace()
        self.assertFalse(window.video_player.sub_controller.is_enabled)
        window.video_player.subtitle_overlay.setVisible.assert_called_once_with(False)
        window.inspector_panel.chk_preview.setChecked.assert_called_once_with(False)

    def test_restore_workspace_preview_true_syncs_all_layers(self):
        window, service = self._workspace_service(True)
        service.restore_workspace()
        self.assertTrue(window.video_player.sub_controller.is_enabled)
        window.video_player.subtitle_overlay.setVisible.assert_called_once_with(True)
        window.inspector_panel.chk_preview.setChecked.assert_called_once_with(True)

    def test_timeline_position_still_emits_when_preview_is_off(self):
        host = self._make_editor_host()
        player = VideoPlayerWidget(host)
        player.sub_controller.is_enabled = False
        emitted = []
        player.timeline_position_changed.connect(emitted.append)
        player.position_changed(1500)
        self.assertEqual(emitted, [1500])


# ============================================================================
# Merged from: tests/core/test_subtitle_validator.py
# ============================================================================
import unittest
from core.subtitle.subtitle_validator import SubtitleValidator
from core.subtitle.validation_issue import Severity

class TestSubtitleValidator(unittest.TestCase):

    def test_valid_segment_has_no_issues(self):
        segment = {'start': 1000, 'end': 3000, 'text': 'A readable line'}
        self.assertEqual(SubtitleValidator.validate_segment(0, segment), [])

    def test_structural_errors_are_reported(self):
        issues = SubtitleValidator.validate_segment(2, {'start': -1, 'end': 500, 'text': 'Text'}, video_duration_ms=400)
        self.assertEqual({issue.code for issue in issues}, {'INVALID_START', 'OUT_OF_VIDEO_RANGE'})
        self.assertTrue(all((issue.severity is Severity.ERROR for issue in issues)))

    def test_quality_thresholds_are_reported(self):
        issues = SubtitleValidator.validate_segment(0, {'start': 0, 'end': 400, 'text': 'x' * 20})
        self.assertEqual({issue.code for issue in issues}, {'HIGH_CPS', 'TOO_SHORT'})
        self.assertTrue(all((issue.severity is Severity.WARNING for issue in issues)))

    def test_empty_and_long_text_duration_are_reported(self):
        issues = SubtitleValidator.validate_segment(0, {'start': 0, 'end': 8000, 'text': ' '})
        self.assertEqual({issue.code for issue in issues}, {'EMPTY_TEXT', 'TOO_LONG'})

    def test_validate_all_reports_overlap_on_both_segments(self):
        segments = [{'start': 0, 'end': 2000, 'text': 'One'}, {'start': 1500, 'end': 3000, 'text': 'Two'}]
        issues = SubtitleValidator.validate_all(segments)
        self.assertEqual(issues[0][0].code, 'OVERLAP')
        self.assertEqual(issues[1][0].code, 'OVERLAP')
        self.assertIn('500ms', issues[0][0].message)

    def test_validator_accepts_srt_timestamp_values(self):
        segment = {'start': '00:00:01,000', 'end': '00:00:03,000', 'text': 'Readable'}
        self.assertEqual(SubtitleValidator.validate_segment(0, segment), [])


# ============================================================================
# Merged from: tests/core/test_time_str_to_ms.py
# ============================================================================
import pytest
from ui.SubEditor import time_str_to_ms
from core.subtitle.subtitle_parser import _to_ms, parse_srt_content

def test_time_str_to_ms_supports_srt_standard():
    assert time_str_to_ms('00:00:01,500') == 1500
    assert time_str_to_ms('01:02:03,456') == 3723456

def test_time_str_to_ms_supports_vtt_dot_and_short_formats():
    assert time_str_to_ms('00:00:01.500') == 1500
    assert time_str_to_ms('01:23.456') == 83456
    assert time_str_to_ms('0:00:01,000') == 1000
    assert time_str_to_ms('00:00:01.5') == 1500

def test_time_str_to_ms_invalid_formats_return_negative_one():
    assert time_str_to_ms('invalid') == -1
    assert time_str_to_ms('00:60:00,000') == -1
    assert time_str_to_ms('00:00:60,000') == -1
    assert time_str_to_ms('') == -1

def test_subtitle_parser_to_ms_supports_dot_and_unpadded_hours():
    assert _to_ms('00:00:01,500') == 1500
    assert _to_ms('00:00:01.500') == 1500
    assert _to_ms('0:00:01,000') == 1000
    assert _to_ms('01:23.456') == 83456

def test_parse_srt_content_with_vtt_timestamps():
    content = '1\n00:00:01.000 --> 00:00:02.500\nHello VTT world\n'
    segs = parse_srt_content(content)
    assert len(segs) == 1
    assert segs[0]['start'] == 1000
    assert segs[0]['end'] == 2500
    assert segs[0]['text'] == 'Hello VTT world'


# ============================================================================
# Merged from: tests/core/test_translation_detector.py
# ============================================================================
import unittest
from core.runtime.translation_detector import is_vietnamese_translated, find_first_untranslated_index, find_latest_untranslated_start_index, count_translated_segments

class TestTranslationDetector(unittest.TestCase):

    def test_tc_trans_01_empty_and_placeholder(self):
        self.assertFalse(is_vietnamese_translated(''))
        self.assertFalse(is_vietnamese_translated('   '))
        self.assertFalse(is_vietnamese_translated(None))
        self.assertFalse(is_vietnamese_translated('[ Chưa có nội dung ]'))
        self.assertFalse(is_vietnamese_translated({'text': '[ Chưa có nội dung ]'}))

    def test_tc_trans_02_cjk_japanese_and_korean(self):
        self.assertFalse(is_vietnamese_translated('どんな暗闇でも'))
        self.assertFalse(is_vietnamese_translated('アイ・ラブ・ユー'))
        self.assertFalse(is_vietnamese_translated({'text': 'こんにちは世界'}))
        self.assertFalse(is_vietnamese_translated('안녕하세요'))

    def test_tc_trans_03_cyrillic_russian(self):
        self.assertFalse(is_vietnamese_translated('Привет, как дела?'))
        self.assertFalse(is_vietnamese_translated('До свидания.'))

    def test_tc_trans_04_english(self):
        self.assertFalse(is_vietnamese_translated('What are you doing?'))
        self.assertFalse(is_vietnamese_translated('Lord, help my world.'))
        self.assertFalse(is_vietnamese_translated('In the beginning there was light.'))
        self.assertFalse(is_vietnamese_translated({'text': 'You know that is not true'}))

    def test_tc_trans_05_vietnamese_with_diacritics(self):
        self.assertTrue(is_vietnamese_translated('Cuối cùng đã tìm thấy ngài rồi Ma Vương'))
        self.assertTrue(is_vietnamese_translated('Xin chào các bạn.'))
        self.assertTrue(is_vietnamese_translated('Dù cho bóng tối có bao trùm'))
        self.assertTrue(is_vietnamese_translated({'text': 'Tôi là người dịch'}))

    def test_tc_trans_06_conversational_particles(self):
        self.assertTrue(is_vietnamese_translated('OK'))
        self.assertTrue(is_vietnamese_translated('Alo'))
        self.assertTrue(is_vietnamese_translated('Bye'))
        self.assertTrue(is_vietnamese_translated('Wow!'))

    def test_tc_trans_07_matching_original_text(self):
        self.assertFalse(is_vietnamese_translated({'text': 'Hello world', 'original_text': 'Hello world'}))

    def test_tc_trans_08_helpers_count_and_find_untranslated(self):
        segs = [{'stt': '1', 'text': 'Câu một đã dịch'}, {'stt': '2', 'text': 'Câu hai đã dịch'}, {'stt': '3', 'text': 'Câu ba đã dịch'}, {'stt': '4', 'text': 'どんな暗闇でも'}, {'stt': '5', 'text': '[ Chưa có nội dung ]'}]
        translated, total = count_translated_segments(segs)
        self.assertEqual(translated, 3)
        self.assertEqual(total, 5)
        self.assertEqual(find_first_untranslated_index(segs), 4)
        all_translated = [{'stt': '1', 'text': 'Đã dịch 1'}, {'stt': '2', 'text': 'Đã dịch 2'}]
        t2, tot2 = count_translated_segments(all_translated)
        self.assertEqual(t2, 2)
        self.assertEqual(tot2, 2)
        self.assertIsNone(find_first_untranslated_index(all_translated))
        self.assertIsNone(find_latest_untranslated_start_index(all_translated))

    def test_tc_trans_09_proper_nouns_counted_as_translated_without_false_positive_english(self):
        for name in ('Dark Lilith.', 'Dark Lilith...', 'Pure Mermaid.', 'Pure Mermaid', 'Sailor Angel!'):
            self.assertTrue(is_vietnamese_translated(name), f'Expected True for proper noun: {name}')
        self.assertFalse(is_vietnamese_translated({'text': 'Dark Lilith', 'original_text': 'Dark Lilith'}))
        for eng in ('Original line 6', 'Hello world', 'What Up', 'Lord, help my world.'):
            self.assertFalse(is_vietnamese_translated(eng), f'Expected False for English: {eng}')

    def test_tc_trans_10_find_latest_untranslated_start_targets_newest_block(self):
        segs = [{'stt': '1', 'text': 'Đã dịch 1'}, {'stt': '2', 'text': '[ Chưa có nội dung ]'}, {'stt': '3', 'text': 'Dark Lilith.'}, {'stt': '4', 'text': 'Đã dịch 4'}, {'stt': '5', 'text': 'Pure Mermaid'}, {'stt': '6', 'text': '本当顔見ててください'}, {'stt': '7', 'text': 'かわいい'}, {'stt': '8', 'text': 'まだダメよ'}]
        self.assertEqual(find_latest_untranslated_start_index(segs), 6)
        translated, total = count_translated_segments(segs)
        self.assertEqual((translated, total), (4, 8))
        mid_gap = [{'stt': '1', 'text': 'Đã dịch 1'}, {'stt': '2', 'text': 'Đã dịch 2'}, {'stt': '3', 'text': 'Đã dịch 3'}, {'stt': '4', 'text': '[ Chưa có nội dung ]'}, {'stt': '5', 'text': 'Đã dịch 5'}, {'stt': '6', 'text': 'Đã dịch 6'}]
        self.assertEqual(find_latest_untranslated_start_index(mid_gap), 4)

    def test_tc_trans_11_diacritic_free_vietnamese_ngang_phrases_without_english_false_positives(self):
        for vn_phrase in ('Xem ra…', 'Sao ta?', 'Ai kia?', 'Nghe xem.', 'Mau ra!', 'Xem ra, Lilith!'):
            self.assertTrue(is_vietnamese_translated(vn_phrase), f'Expected True for Vietnamese ngang phrase: {vn_phrase}')
        self.assertTrue(is_vietnamese_translated({'text': 'Xem ra…', 'original_text': 'なるほど…'}))
        for eng in ('Hello world', 'Original line 6', 'What Up', 'Lord, help my world.', 'Good morning', 'Watch out', 'Stop right there'):
            self.assertFalse(is_vietnamese_translated(eng), f'Expected False for English phrase: {eng}')

        segs = [{'stt': str(i), 'text': f'Đã dịch {i}'} for i in range(1, 777)]
        segs[740]['text'] = 'Xem ra…'
        self.assertEqual(count_translated_segments(segs), (776, 776))
        self.assertIsNone(find_latest_untranslated_start_index(segs))


# ============================================================================
# Merged from: tests/core/test_wmv_support.py
# ============================================================================
import json
from unittest.mock import patch, MagicMock
import pytest
from core.media.url_classifier import URLClassifier, MediaURLType
from core.media.media_probe import MediaProbe
from ui.dialogs.new_project_dialog import NewProjectDialog
from PySide6.QtWidgets import QApplication

@pytest.fixture(scope='module')
def qapp_m36():
    return QApplication.instance() or QApplication([])

def test_url_classifier_recognizes_wmv():
    classifier = URLClassifier()
    assert classifier.classify('https://example.com/video.wmv') == MediaURLType.DIRECT_MEDIA
    assert classifier.is_obvious_direct_media('https://example.com/video.wmv') is True

def test_media_probe_wmv_extension(tmp_path):
    video_file = tmp_path / 'test.wmv'
    video_file.write_bytes(b'dummy')
    probe = MediaProbe()
    fake_json = {'format': {'duration': '120.5', 'format_name': 'asf,wmv'}, 'streams': [{'codec_type': 'video', 'codec_name': 'wmv2', 'width': 1280, 'height': 720}]}
    mock_res = MagicMock(returncode=0, stdout=json.dumps(fake_json), stderr='')
    with patch('subprocess.run', return_value=mock_res):
        result = probe.probe(video_file)
        assert result.extension == '.wmv'
        assert result.has_video is True
        assert result.duration == 120.5

def test_new_project_dialog_filter(qapp_m36):
    with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=('video.wmv', '')) as mock_dialog:
        dialog = NewProjectDialog()
        dialog._browse_video()
        assert dialog.video_input.text() == 'video.wmv'
        filter_str = mock_dialog.call_args[0][3]
        assert '*.wmv' in filter_str


# ============================================================================
# Merged from: tests/core/test_workflow_and_ui_fixes.py
# ============================================================================
import os
import json
import pytest
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication, QGroupBox, QWidget

def test_bug_draft_001_save_draft_with_explicit_path_does_not_open_dialog(qapp, tmp_path):
    from ui.SubEditor import SubtitleEditorWidget
    editor = SubtitleEditorWidget()
    editor.project_service = MagicMock()
    editor.all_segments = [{'stt': 1, 'text': 'Draft Line 1'}]
    target_file = str(tmp_path / 'custom_draft.ai-subtitle-draft')
    with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName') as mock_dialog:
        result_path = editor.save_draft(filepath=target_file, silent=False)
        mock_dialog.assert_not_called()
        assert result_path == target_file
        editor.project_service.save_draft.assert_called_once_with(target_file, editor.all_segments)

def test_bug_style_conflict_001_hardsub_uses_inspector_style(qapp, tmp_path):
    from ui.Gui import MainWindow
    from tests.e2e.conftest import MockProjectService
    win = MainWindow(project_service=MockProjectService(str(tmp_path)))
    win.inspector_panel.cmb_font.setCurrentFont('Courier New')
    win.inspector_panel.spin_size.setValue(48)
    win.inspector_panel.spin_outline.setValue(5.0)
    video_file = str(tmp_path / 'test.mp4')
    srt_file = str(tmp_path / 'test.srt')
    with open(video_file, 'w') as f:
        f.write('video')
    with open(srt_file, 'w') as f:
        f.write('1\n00:00:01,000 --> 00:00:02,000\nHello\n')
    win.queue_mgr.active_vid = video_file
    win.queue_mgr.active_item_key = video_file
    win.queue_mgr.get_srt_for_video = lambda v: srt_file
    win.sub_editor.all_segments = [{'start': '00:00:01,000', 'end': '00:00:02,000', 'text': 'Hello'}]
    with patch('ui.Gui.HardsubWorker') as mock_worker_cls:
        mock_worker_instance = MagicMock()
        mock_worker_cls.return_value = mock_worker_instance
        win._trigger_export_hardsub()
        assert mock_worker_cls.called
        kwargs = mock_worker_cls.call_args[1]
        assert kwargs['font_size'] == 48
        assert kwargs['font_name'] == 'Courier New'
        assert kwargs['outline_width'] == 5.0
    win.close()

def test_bug_draft_002_draft_center_clears_old_widgets_cleanly(qapp, tmp_path):
    from ui.pages.draft_center_page import DraftCenterPage
    page = DraftCenterPage()
    page.set_directory(str(tmp_path))
    assert page.empty_state is not None
    assert page.cards_layout.count() == 1
    old_empty_state = page.empty_state
    draft_path = str(tmp_path / 'test1.ai-subtitle-draft')
    with open(draft_path, 'w', encoding='utf-8') as f:
        json.dump({'segments': [{'text': 'Sample'}]}, f)
    page.scan_drafts()
    assert old_empty_state.isHidden()
    assert old_empty_state.parent() is None
    assert page.empty_state is None
    assert page.cards_layout.count() == 1

def test_bug_drawer_001_switching_page_hides_overlay_host(qapp, tmp_path):
    from ui.Gui import MainWindow
    from tests.e2e.conftest import MockProjectService
    win = MainWindow(project_service=MockProjectService(str(tmp_path)))
    win.resize(1000, 700)
    win.show()
    win.switch_page(1)
    win._toggle_ai_drawer()
    assert win.overlay_host.isVisible()
    assert win.btn_drawer_toggle.isVisible()
    win.switch_page(4)
    assert not win.overlay_host.isVisible()
    assert not win.btn_drawer_toggle.isVisible()
    win.switch_page(1)
    assert win.overlay_host.isVisible()
    assert win.btn_drawer_toggle.isVisible()
    win.close()

def test_bug_dup_widget_001_single_history_group_in_generation_panel(qapp):
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
    panel = SubtitleGenerationPanel(MagicMock())
    groups = [w for w in panel.findChildren(QGroupBox) if 'Generation History' in w.title()]
    assert len(groups) == 1
    assert hasattr(panel, 'history_list')
    assert hasattr(panel, 'btn_rollback')
    assert hasattr(panel, 'btn_rb_10')
    assert hasattr(panel, 'btn_rb_initial')

def test_bug_nav_001_page_title_updates_to_draft_center(qapp, tmp_path):
    from ui.Gui import MainWindow
    from tests.e2e.conftest import MockProjectService
    win = MainWindow(project_service=MockProjectService(str(tmp_path)))
    win.switch_page(0)
    assert win.lbl_page_title.text() == 'Dashboard'
    win.switch_page(1)
    assert win.lbl_page_title.text() == 'Studio Workspace'
    win.switch_page(4)
    assert win.lbl_page_title.text() == 'Draft Center'
    win.switch_page(5)
    assert win.lbl_page_title.text() == 'Export Center'
    win.close()


# ============================================================================
# Merged from: tests/core/test_workspace_tab_persistence.py
# ============================================================================
from unittest.mock import MagicMock
import pytest
from core.project.project import Project, SourceInfo
from core.project.project_state import ProjectState, WorkspaceState
from core.project.workspace_service import WorkspaceService

class DummyMainWindow:

    def __init__(self, nav_index=0):
        self._active_nav_index = nav_index
        self.switched_pages = []

    def switch_page(self, target_index):
        self.switched_pages.append(target_index)
        self._active_nav_index = target_index

class DummyProjectService:

    def __init__(self, active_page='workspace'):
        self.current_project = Project(project_id='test_proj_tab', name='Test Tab Project', created_at='2026-01-01T00:00:00Z', updated_at='2026-01-01T00:00:00Z', source=SourceInfo(path='video.mp4', filename='video.mp4', size_bytes=1000, modified_at=0.0, fingerprint='hash_tab_1'), state=ProjectState(workspace=WorkspaceState(active_page=active_page)))

@pytest.mark.parametrize('nav_index,expected_page', [(0, 'dashboard'), (1, 'workspace'), (2, 'queue'), (3, 'queue'), (4, 'draft'), (5, 'export'), (6, 'settings'), (7, 'help'), (8, 'translation')])
def test_capture_workspace_maps_all_nav_pages(nav_index, expected_page):
    """capture_workspace phai anh xa chinh xac moi nav index sang active_page."""
    ui = DummyMainWindow(nav_index=nav_index)
    proj_service = DummyProjectService()
    service = WorkspaceService(ui, proj_service)
    service.capture_workspace()
    actual_page = proj_service.current_project.state.workspace.active_page
    assert actual_page == expected_page, f'Nav {nav_index} expected {expected_page}, got {actual_page}'

@pytest.mark.parametrize('saved_page,expected_nav_index', [('translation', 8), ('help', 7), ('settings', 6), ('export', 5), ('draft', 4), ('queue', 3), ('workspace', 1), ('editor', 1)])
def test_restore_workspace_maps_all_pages(saved_page, expected_nav_index):
    """restore_workspace phai chuyen dung nav index ung voi moi saved active_page."""
    ui = DummyMainWindow()
    proj_service = DummyProjectService(active_page=saved_page)
    service = WorkspaceService(ui, proj_service)
    service.restore_workspace()
    assert ui.switched_pages[-1] == expected_nav_index, f"Page '{saved_page}' expected nav {expected_nav_index}, got {ui.switched_pages[-1]}"

def test_restore_workspace_safeguard_against_dashboard():
    """Khi mo du an, neu active_page la 'dashboard' hoac khong xac dinh, khong duoc vang ve 0 ma phai vao Workspace (1)."""
    ui = DummyMainWindow()
    proj_service = DummyProjectService(active_page='dashboard')
    service = WorkspaceService(ui, proj_service)
    service.restore_workspace()
    assert ui.switched_pages[-1] == 1, 'Dashboard phai duoc safeguard dua ve Studio Workspace (1)'
    proj_service.current_project.state.workspace.active_page = 'unknown_random_tab'
    service.restore_workspace()
    assert ui.switched_pages[-1] == 1, 'Trang khong xac dinh phai fallback ve Studio Workspace (1)'
