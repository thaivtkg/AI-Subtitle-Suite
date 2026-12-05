# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_generation_range.py
# ============================================================================
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace

class TestGenerationRangeContract(unittest.TestCase):

    def _api(self):
        import importlib
        import importlib.util
        module_name = 'core.asr.generation_range'
        self.assertIsNotNone(importlib.util.find_spec(module_name), 'range contract module is not implemented')
        generation_range = importlib.import_module(module_name)
        validate = getattr(generation_range, 'validate_generation_range', None)
        parse = getattr(generation_range, 'parse_timecode_ms', None)
        self.assertTrue(callable(validate), 'range validator is not implemented')
        self.assertTrue(callable(parse), 'range time parser is not implemented')
        return (validate, parse)

    def test_generation_request_can_carry_one_uncovered_range(self):
        from dataclasses import fields
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        names = {field.name for field in fields(SubtitleGenerationRequest)}
        self.assertTrue({'range_start_ms', 'range_end_ms'}.issubset(names))

    def test_manual_time_uses_project_millisecond_format(self):
        _validate, parse = self._api()
        self.assertEqual(parse('00:00:10,000'), 10000)
        with self.assertRaises(ValueError):
            parse('10 seconds')
        with self.assertRaises(ValueError):
            parse('00:60:00,000')
        with self.assertRaises(ValueError):
            parse('00:00:60,000')

    def test_uncovered_range_and_touching_edges_are_valid(self):
        validate, _parse = self._api()
        segments = [{'start_ms': 5000, 'end_ms': 10000, 'text': ''}, {'start_ms': 15000, 'end_ms': 20000, 'text': 'spoken'}]
        self.assertEqual(validate(10000, 15000, 30000, segments).status.value, 'VALID')
        self.assertEqual(validate(0, 5000, 30000, segments).status.value, 'VALID')
        self.assertEqual(validate(20000, 21000, 30000, segments).status.value, 'VALID')

    def test_positive_overlap_with_empty_text_still_blocks(self):
        validate, _parse = self._api()
        result = validate(9999, 12000, 20000, [{'start_ms': 5000, 'end_ms': 10000, 'text': ''}])
        self.assertEqual(result.status.value, 'OVERLAPS_SUBTITLE')

    def test_range_crossing_coverage_and_invalid_boundaries_are_rejected(self):
        validate, _parse = self._api()
        coverage = [{'start_ms': 10000, 'end_ms': 12000, 'text': 'x'}]
        self.assertEqual(validate(9000, 13000, 30000, coverage).status.value, 'OVERLAPS_SUBTITLE')
        self.assertEqual(validate(-1, 1000, 30000, []).status.value, 'OUT_OF_BOUNDS')
        self.assertEqual(validate(0, 30001, 30000, []).status.value, 'OUT_OF_BOUNDS')
        self.assertEqual(validate(1000, 1000, 30000, []).status.value, 'EMPTY_OR_REVERSED')
        self.assertEqual(validate(2000, 1000, 30000, []).status.value, 'EMPTY_OR_REVERSED')
        self.assertEqual(validate(0, 1000, 0, []).status.value, 'NO_MEDIA')

    def test_gap_selection_and_manual_time_share_timeline_range(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from ui.player.timeline_widget import TimelineWidget
        self.assertTrue(hasattr(TimelineWidget, 'set_generation_range'))
        app = QApplication.instance() or QApplication([])
        timeline = TimelineWidget()
        timeline.load_project_data(20000, [SimpleNamespace(segment_id='covered', start_ms=0, end_ms=10000, text='')])
        _ = app
        timeline.select_gap(timeline.container.track.gaps[0])
        self.assertEqual((timeline.generation_range.start_ms, timeline.generation_range.end_ms), (10000, 20000))
        self.assertEqual(timeline.container.start_range_edit.text(), '00:00:10,000')
        timeline.container.start_range_edit.setText('00:00:12,000')
        timeline.container.end_range_edit.setText('00:00:16,000')
        timeline._on_manual_range_changed()
        self.assertEqual((timeline.generation_range.start_ms, timeline.generation_range.end_ms), (12000, 16000))
        self.assertEqual(timeline.container.waveform._selected_range_ms, (12000, 16000))
        self.assertTrue(timeline.container.generate_gap_button.isEnabled())
        timeline.load_project_data(30000, [])
        self.assertIsNone(timeline.generation_range)
        self.assertFalse(timeline.container.generate_gap_button.isEnabled())

    def test_manual_range_crossing_timing_only_subtitle_is_blocked(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from ui.player.timeline_widget import TimelineWidget
        app = QApplication.instance() or QApplication([])
        timeline = TimelineWidget()
        timeline.load_project_data(30000, [SimpleNamespace(segment_id='empty', start_ms=5000, end_ms=10000, text='')])
        timeline.container.start_range_edit.setText('00:00:09,999')
        timeline.container.end_range_edit.setText('00:00:12,000')
        timeline._on_manual_range_changed()
        self.assertEqual(timeline.range_validation.status.value, 'OVERLAPS_SUBTITLE')
        self.assertFalse(timeline.container.generate_gap_button.isEnabled())
        self.assertIn('đang chứa phụ đề', timeline.container.range_validation.text())
        _ = app

    def test_generation_busy_state_disables_generate(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from ui.player.timeline_widget import TimelineWidget
        app = QApplication.instance() or QApplication([])
        timeline = TimelineWidget()
        timeline.load_project_data(20000, [])
        timeline.set_generation_range(5000, 10000)
        self.assertTrue(timeline.container.generate_gap_button.isEnabled())
        timeline.set_generation_busy(True)
        self.assertFalse(timeline.container.generate_gap_button.isEnabled())
        timeline.set_generation_busy(False)
        self.assertTrue(timeline.container.generate_gap_button.isEnabled())
        _ = app

    def test_shift_drag_on_waveform_selects_visual_range_without_seeking(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from core.timeline.timeline_controller import TimelineController
        from core.timeline.timeline_data_provider import TimelineDataProvider
        from ui.player.timeline_widget import TimelineWidget
        app = QApplication.instance() or QApplication([])
        timeline = TimelineWidget()
        timeline.resize(700, 240)
        timeline.load_project_data(30000, [])
        provider = TimelineDataProvider()
        provider.load_runtime_data([], 30000)
        controller = TimelineController(SimpleNamespace(), timeline, provider)
        waveform = timeline.container.waveform
        waveform.resize(3000, 100)
        waveform.show()
        seeks = []
        timeline.seek_requested.connect(seeks.append)
        QTest.mousePress(waveform, Qt.LeftButton, Qt.ShiftModifier, QPoint(1200, 50))
        QTest.mouseMove(waveform, QPoint(1600, 50), 10)
        QTest.mouseRelease(waveform, Qt.LeftButton, Qt.ShiftModifier, QPoint(1600, 50))
        self.assertEqual((timeline.generation_range.start_ms, timeline.generation_range.end_ms), (12000, 16000))
        self.assertEqual(waveform._selected_range_ms, (12000, 16000))
        self.assertEqual(seeks, [])
        controller.deleteLater()
        _ = app

class TestRangeGenerationTransaction(unittest.TestCase):

    def setUp(self):
        from tests.asr.test_subtitle_generation_pipeline import MockProjectService, MockWhisperService
        from core.asr.generation_service import SubtitleGenerationService
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
        self.test_dir = tempfile.mkdtemp()
        self.project_service = MockProjectService(self.test_dir)
        self.whisper = MockWhisperService()
        self.service = SubtitleGenerationService(self.whisper, self.project_service)
        self._worker_start = SubtitleGenerationWorker.start
        SubtitleGenerationWorker.start = lambda worker: worker.run()
        self.addCleanup(lambda: setattr(SubtitleGenerationWorker, 'start', self._worker_start))
        self.addCleanup(lambda: shutil.rmtree(self.test_dir, ignore_errors=True))
        self.request = SubtitleGenerationRequest(request_id='range-1', project_id='proj_123', source_fingerprint='video_hash_123', video_path='dummy.mp4', model_size='tiny', compute_type='int8', language=None, use_vad=True, min_silence_ms=500, word_timestamps=False)
        self.request.range_start_ms = 3000
        self.request.range_end_ms = 8000
        self.dirty_calls = []
        self.project_service.mark_dirty = lambda: self.dirty_calls.append(True)

    def test_uncovered_range_generates_one_batch_and_preserves_chronological_subtitles(self):
        from core.asr.subtitle_generation_request import SubtitleGenerationRequest
        self.assertTrue(hasattr(SubtitleGenerationRequest, 'range_start_ms'))
        existing = [{'id': 'before', 'start_ms': 0, 'end_ms': 3000, 'text': 'before', 'metadata': {'style': 'keep'}}, {'id': 'after', 'start_ms': 8000, 'end_ms': 10000, 'text': 'after'}]
        self.service.start_generation(self.request, 10000, existing_segments=existing)
        artifact = self.project_service.artifact_store.get('sub_123')
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual(self.whisper.call_count, 1)
        self.assertEqual((self.service.current_batches[0].start_ms, self.service.current_batches[0].end_ms), (3000, 8000))
        self.assertEqual(rows[0], existing[0])
        self.assertEqual((rows[1]['start_ms'], rows[1]['end_ms']), (3100, 5000))
        self.assertEqual((rows[2]['id'], rows[2]['start_ms'], rows[2]['end_ms']), ('after', 8000, 10000))
        self.assertEqual(len(self.dirty_calls), 1)
        from core.timeline.gaps import find_timeline_gaps
        recomputed = find_timeline_gaps(10000, [SimpleNamespace(segment_id=row['id'], start_ms=row['start_ms'], end_ms=row['end_ms']) for row in rows])
        self.assertEqual([(gap.start_ms, gap.end_ms) for gap in recomputed], [(3000, 3100), (5000, 8000)])

    def test_range_audio_adapter_restores_local_asr_timestamps_once(self):
        from types import SimpleNamespace
        from core.asr.faster_whisper_service import FasterWhisperService
        from core.asr.subtitle_generation_batch import SubtitleGenerationBatch

        class Model:

            def transcribe(self, _path, **_options):
                return ([SimpleNamespace(start=0.25, end=2.0, text='local', words=None)], SimpleNamespace(language='en'))
        service = FasterWhisperService(device='cpu')
        service.model = Model()
        seen = []
        service._extract_batch_audio = lambda _request, batch: seen.append((batch.start_ms, batch.end_ms)) or ('clip.wav', '')
        batch = SubtitleGenerationBatch('range', 12000, 15000, 'PENDING', 0, 'now', 'now')
        result = service.transcribe_batch(self.request, batch, lambda: False)
        self.assertEqual(seen, [(12000, 15000)])
        self.assertEqual((result.segments[0].start_ms, result.segments[0].end_ms), (12250, 14000))

    def test_cancellation_before_worker_result_leaves_no_artifact_or_checkpoint(self):
        from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
        SubtitleGenerationWorker.start = lambda _worker: None
        self.service.start_generation(self.request, 10000, existing_segments=[])
        self.service.cancel_generation()
        self.assertIsNone(self.project_service.artifact_store.get('sub_123'))
        self.assertEqual(self.dirty_calls, [])
        checkpoint = os.path.join(self.test_dir, 'artifacts', 'subtitle_generation', 'checkpoint.json')
        self.assertFalse(os.path.exists(checkpoint))

    def test_asr_failure_leaves_existing_artifact_and_revision_unchanged(self):
        from core.asr.subtitle_generation_result import SubtitleGenerationResult
        self.service.start_generation(__import__('dataclasses').replace(self.request, range_start_ms=None, range_end_ms=None), 3000)
        artifact = self.project_service.artifact_store.get('sub_123')
        before_data = self.service.artifact_service.load_data(artifact.path)
        before_revision = artifact.revision
        before_dirty = len(self.dirty_calls)
        self.whisper.transcribe_batch = lambda _request, batch, _cancel: SubtitleGenerationResult(batch.batch_id, [], 'mock inference failure')
        self.service.start_generation(self.request, 10000, existing_segments=[])
        self.assertEqual(self.service.artifact_service.load_data(artifact.path), before_data)
        self.assertEqual(artifact.revision, before_revision)
        self.assertEqual(len(self.dirty_calls), before_dirty)

    def test_empty_asr_result_does_not_create_artifact(self):
        from core.asr.subtitle_generation_result import SubtitleGenerationResult
        self.whisper.transcribe_batch = lambda _request, batch, _cancel: SubtitleGenerationResult(batch.batch_id, [])
        errors = []
        self.service.on_error = errors.append
        self.service.start_generation(self.request, 10000, existing_segments=[])
        self.assertIsNone(self.project_service.artifact_store.get('sub_123'))
        self.assertEqual(self.dirty_calls, [])
        self.assertTrue(errors)

    def test_overlap_is_rejected_before_model_or_persistence_changes(self):
        import inspect
        existing = [{'id': 'occupied', 'start_ms': 5000, 'end_ms': 7000, 'text': ''}]
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.service.start_generation(self.request, 10000, existing_segments=existing)
        self.assertEqual(self.whisper.call_count, 0)
        self.assertIsNone(self.project_service.artifact_store.get('sub_123'))
        self.assertEqual(self.dirty_calls, [])

    def test_asr_result_outside_range_is_shifted_before_atomic_insertion(self):
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        self.whisper.transcribe_batch = lambda _request, batch, _cancel: SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(7900, 8100, 'boundary')])
        errors = []
        self.service.on_error = errors.append
        self.service.start_generation(self.request, 10000, existing_segments=[])
        artifact = self.project_service.artifact_store.get('sub_123')
        self.assertIsNotNone(artifact)
        self.assertEqual(errors, [])
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual((rows[0]['start_ms'], rows[0]['end_ms']), (7800, 8000))
        self.assertEqual(rows[0]['text'], 'boundary')
        self.assertEqual(len(self.dirty_calls), 1)
        self.assertEqual(self.service.last_range_reconciliation.global_shift_ms, -100)
        self.assertEqual(self.service.last_range_reconciliation.changed_segment_count, 1)

    def test_new_subtitle_coverage_during_asr_blocks_atomic_commit(self):
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        from core.asr.subtitle_generation_worker import SubtitleGenerationWorker
        artifact = self.service.artifact_service.get_or_create_artifact()
        self.dirty_calls.clear()
        SubtitleGenerationWorker.start = lambda _worker: None
        errors = []
        self.service.on_error = errors.append
        self.service.start_generation(self.request, 10000, existing_segments=[])
        current_row = {'id': 'new', 'start_ms': 6000, 'end_ms': 7000, 'text': 'newer edit'}
        self.service.artifact_service._save_atomic(artifact.path, {'version': 1, 'segments': [current_row]})
        artifact.revision += 1
        self.service.range_segments_provider = lambda: [current_row]
        batch = self.service.current_batches[0]
        self.service._commit_range_batch(batch, SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(3100, 5000, 'generated')]))
        self.assertTrue(any((error.startswith('STALE_RANGE_CONFLICT:') for error in errors)))
        self.assertEqual(self.service.artifact_service.load_data(artifact.path)['segments'], [current_row])
        self.assertEqual(self.dirty_calls, [])
        self.assertEqual(batch.status, 'FAILED')

    def test_range_commit_filters_hallucination_before_reconcile_and_keeps_valid_segments(self):
        from core.asr.generation_timing_reconciler import ReconciliationStatus
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        self.whisper.transcribe_batch = lambda _request, batch, _cancel: SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(3100, 4200, 'ご視聴ありがとうございました'), WhisperSegmentResult(4500, 6000, '特にこのピュアマーメイド'), WhisperSegmentResult(6500, 8100, 'この女さえいなければ')])
        errors = []
        self.service.on_error = errors.append
        self.service.start_generation(self.request, 10000, existing_segments=[])
        self.assertEqual(errors, [])
        artifact = self.project_service.artifact_store.get('sub_123')
        self.assertIsNotNone(artifact)
        rows = self.service.artifact_service.load_data(artifact.path)['segments']
        self.assertEqual([row['text'] for row in rows], ['特にこのピュアマーメイド', 'この女さえいなければ'])
        self.assertEqual(self.service.last_range_reconciliation.status, ReconciliationStatus.SUCCESS)
        self.assertEqual(self.service.last_range_reconciliation.global_shift_ms, -100)

    def test_range_commit_all_hallucinations_reports_empty_not_reconciliation_unsafe(self):
        from core.asr.generation_timing_reconciler import ReconciliationStatus
        from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult
        self.whisper.transcribe_batch = lambda _request, batch, _cancel: SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(3100, 4200, 'ご視聴ありがとうございました')])
        errors = []
        self.service.on_error = errors.append
        self.service.start_generation(self.request, 10000, existing_segments=[])
        self.assertEqual(len(errors), 1)
        self.assertNotIn('RECONCILIATION_UNSAFE', errors[0])
        self.assertEqual(self.service.last_range_reconciliation.status, ReconciliationStatus.EMPTY_RESULT)


# ============================================================================
# Merged from: tests/core/test_generation_coverage_authority.py
# ============================================================================
import copy
import unittest
from unittest.mock import patch
from core.asr.subtitle_generation_result import SubtitleGenerationResult, WhisperSegmentResult

class TestCoverageAuthority(unittest.TestCase):

    def setUp(self):
        TestRangeGenerationTransaction.setUp(self)
        self.request.range_start_ms = 1000
        self.request.range_end_ms = 1500
        self.artifact = self.service.artifact_service.get_or_create_artifact()
        self.saved = [{'id': 'A', 'start_ms': 1000, 'end_ms': 3000, 'text': 'old'}]
        self.persist(self.saved)
        self.dirty_calls.clear()
        self.errors = []
        self.service.on_error = self.errors.append
        self.asr_calls = []

        def transcribe(request, batch, cancelled):
            self.asr_calls.append((batch.start_ms, batch.end_ms))
            return SubtitleGenerationResult(batch.batch_id, [WhisperSegmentResult(batch.start_ms, batch.end_ms, 'new')])
        self.whisper.transcribe_batch = transcribe

    def persist(self, rows):
        self.service.artifact_service._save_atomic(self.artifact.path, {'version': 1, 'segments': rows})

    def rows(self):
        return self.service.artifact_service.load_data(self.artifact.path)['segments']

    def generate(self, runtime):
        self.service.start_generation(self.request, 10000, existing_segments=runtime)

    def assert_success(self, runtime):
        before = copy.deepcopy(runtime)
        self.generate(runtime)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.asr_calls, [(1000, 1500)])
        self.assertEqual(len(self.dirty_calls), 1)
        self.assertEqual([row for row in self.rows() if row['id'] == 'A'], before)
        self.assertEqual(runtime, before)
        self.assertEqual(len(self.rows()), len(runtime) + 1)

    def test_unsaved_trim_allows_gap_and_preserves_current_metadata(self):
        self.assert_success([dict(self.saved[0], start_ms=1500, text='edited', metadata={'keep': True})])

    def test_real_resize_command_then_generation_without_save(self):
        from core.timeline.timeline_commands import ResizeStartCommand
        from core.timeline.timeline_data_provider import TimelineDataProvider
        from types import SimpleNamespace
        current = copy.deepcopy(self.saved)
        self.project_service.current_project.state.active_artifact_id = None
        editor = SimpleNamespace(all_segments=current)
        provider = TimelineDataProvider()
        provider.load_runtime_data(editor.all_segments, 10000)
        command = ResizeStartCommand(self.project_service, provider, 'A', 500)
        self.assertTrue(command.execute())
        self.assertEqual(current[0]['start_ms'], 1500)
        self.assertEqual(self.rows(), self.saved)
        self.dirty_calls.clear()
        self.service.range_segments_provider = lambda: editor.all_segments
        self.generate(editor.all_segments)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.asr_calls, [(1000, 1500)])
        self.assertEqual(self.rows()[1], current[0])
        self.assertEqual(len(self.dirty_calls), 1)

    def test_unsaved_extend_blocks_gap(self):
        self.persist([dict(self.saved[0], start_ms=1500)])
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.generate(self.saved)
        self.assertEqual(self.asr_calls, [])

    def test_unsaved_move_out_allows_generation(self):
        self.assert_success([dict(self.saved[0], start_ms=3000, end_ms=5000)])

    def test_unsaved_move_in_blocks_generation(self):
        self.persist([dict(self.saved[0], start_ms=3000, end_ms=5000)])
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.generate(self.saved)

    def test_authoritative_empty_does_not_resurrect_deleted_rows(self):
        self.assert_success([])

    def test_new_unsaved_subtitle_blocks_generation(self):
        self.persist([])
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.generate(self.saved)

    def test_unavailable_runtime_falls_back_to_artifact(self):
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.generate(None)
        self.assertEqual(self.asr_calls, [])

    def test_provider_is_authority_at_start_and_commit(self):
        current = [dict(self.saved[0], start_ms=1500)]
        self.service.range_segments_provider = lambda: current
        self.generate(self.saved)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.rows()[1], current[0])

    def test_unavailable_provider_uses_artifact_not_start_snapshot(self):
        self.service.range_segments_provider = lambda: None
        with self.assertRaisesRegex(ValueError, 'OVERLAPS_SUBTITLE'):
            self.generate([])

    def test_runtime_changes_during_asr_rejects_commit_without_disk_change(self):
        current = [dict(self.saved[0], start_ms=1500)]
        self.service.range_segments_provider = lambda: current
        original = self.whisper.transcribe_batch

        def transcribe(*args):
            result = original(*args)
            current[0]['start_ms'] = 1200
            return result
        self.whisper.transcribe_batch = transcribe
        self.generate(current)
        self.assertTrue(any((error.startswith('STALE_RANGE_CONFLICT:') for error in self.errors)))
        self.assertEqual(self.rows(), self.saved)
        self.assertEqual(self.dirty_calls, [])
        self.assertEqual(len(self.asr_calls), 1)

    def test_live_supplied_rows_are_revalidated_without_provider(self):
        current = [dict(self.saved[0], start_ms=1500)]
        original = self.whisper.transcribe_batch

        def transcribe(*args):
            result = original(*args)
            current[0]['start_ms'] = 1200
            return result
        self.whisper.transcribe_batch = transcribe
        self.generate(current)
        self.assertTrue(any((error.startswith('STALE_RANGE_CONFLICT:') for error in self.errors)))
        self.assertEqual(self.rows(), self.saved)

    def test_wrong_project_rejected_before_asr(self):
        self.request.project_id = 'wrong'
        with self.assertRaisesRegex(ValueError, 'Project ID'):
            self.generate([])
        self.assertEqual(self.asr_calls, [])

    def test_wrong_source_rejected_before_asr(self):
        self.request.source_fingerprint = 'wrong'
        with self.assertRaisesRegex(ValueError, 'fingerprint'):
            self.generate([])
        self.assertEqual(self.asr_calls, [])

    def test_external_artifact_change_still_rejects_commit(self):
        current = [dict(self.saved[0], start_ms=1500)]
        original = self.whisper.transcribe_batch

        def transcribe(*args):
            result = original(*args)
            self.persist([dict(self.saved[0], text='external')])
            return result
        self.whisper.transcribe_batch = transcribe
        self.generate(current)
        self.assertTrue(any((error.startswith('STALE_SUBTITLE_FILE:') for error in self.errors)))
        self.assertEqual(self.dirty_calls, [])

    def test_artifact_identity_change_during_asr_rejects_commit(self):
        original = self.whisper.transcribe_batch

        def transcribe(*args):
            result = original(*args)
            self.project_service.current_project.state.subtitle_artifact_id = 'other'
            return result
        self.whisper.transcribe_batch = transcribe
        self.generate([])
        self.assertTrue(any(('identity changed' in error for error in self.errors)))
        self.assertEqual(self.rows(), self.saved)
        self.assertEqual(self.dirty_calls, [])

    def test_artifact_revision_change_during_asr_rejects_commit(self):
        original = self.whisper.transcribe_batch

        def transcribe(*args):
            result = original(*args)
            self.artifact.revision += 1
            return result
        self.whisper.transcribe_batch = transcribe
        self.generate([])
        self.assertTrue(any(('revision changed' in error for error in self.errors)))
        self.assertEqual(self.rows(), self.saved)
        self.assertEqual(self.dirty_calls, [])

    def test_headless_fallback_preserves_existing_artifact_rows_on_success(self):
        self.request.range_start_ms = 3000
        self.request.range_end_ms = 3500
        self.generate(None)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.rows()[0], self.saved[0])
        self.assertEqual(len(self.rows()), 2)

    def test_asr_failure_preserves_runtime_and_artifact(self):
        current = [dict(self.saved[0], start_ms=1500)]
        self.whisper.transcribe_batch = lambda request, batch, cancelled: SubtitleGenerationResult(batch.batch_id, [], 'failure')
        self.generate(current)
        self.assertTrue(self.errors)
        self.assertEqual(self.rows(), self.saved)
        self.assertEqual(current[0]['start_ms'], 1500)
        self.assertEqual(self.dirty_calls, [])

    def test_reconciliation_runs_once_after_one_asr(self):
        from core.asr.generation_timing_reconciler import reconcile_generated_timing
        with patch('core.asr.generation_service.reconcile_generated_timing', wraps=reconcile_generated_timing) as reconcile:
            self.generate([])
        self.assertEqual(len(self.asr_calls), 1)
        self.assertEqual(reconcile.call_count, 1)
        self.assertEqual(self.errors, [])

class TestEditorCoverageBinding(unittest.TestCase):

    def setUp(self):
        from types import SimpleNamespace
        from ui.Gui import MainWindow
        self.resolve = MainWindow._current_range_segments
        self.item = {'project_id': 'P', 'project_root': 'root'}
        self.project = SimpleNamespace(state=SimpleNamespace(subtitle_artifact_id='A'))
        self.window = SimpleNamespace(project_service=SimpleNamespace(current_project=self.project, is_current_project_for_video=lambda path: path == 'media', artifact_store=SimpleNamespace(get=lambda key: SimpleNamespace(path='current.sub.json'))), queue_mgr=SimpleNamespace(active_vid='media', active_item_key='item', get_item=lambda key: self.item, get_active_data=lambda: ('media', 'current_shadow.srt')), _queue_project_identity_matches=lambda project_id, root: project_id == 'P' and root == 'root', sub_editor=SimpleNamespace(all_segments=[], srt_path='current_shadow.srt'))

    def test_loaded_empty_editor_is_authoritative(self):
        self.assertIs(self.resolve(self.window), self.window.sub_editor.all_segments)

    def test_unhydrated_editor_is_unavailable(self):
        self.window.sub_editor.srt_path = None
        self.assertIsNone(self.resolve(self.window))

    def test_wrong_project_binding_is_unavailable(self):
        self.item['project_id'] = 'other'
        self.assertIsNone(self.resolve(self.window))

    def test_wrong_media_is_unavailable(self):
        self.window.queue_mgr.active_vid = 'other'
        self.assertIsNone(self.resolve(self.window))

    def test_other_editor_file_is_unavailable(self):
        self.window.sub_editor.srt_path = 'other.srt'
        self.assertIsNone(self.resolve(self.window))

    def test_unbound_queue_is_unavailable(self):
        self.item.clear()
        self.assertIsNone(self.resolve(self.window))


# ============================================================================
# Merged from: tests/core/test_generation_history_timing.py
# ============================================================================
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMainWindow
from core.project.artifact_store import ArtifactStore
from core.project.project_service import ProjectService
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.asr.generation_service import SubtitleGenerationService
from core.asr.timing_batch_service import TimingBatchService
from ui.SubEditor import SubtitleEditorWidget
from ui.subtitle_generation_panel import SubtitleGenerationPanel

@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])

@pytest.fixture
def project(tmp_path):
    video = tmp_path / 'video.mp4'
    video.write_bytes(b'video')
    service = ProjectService(ArtifactStore())
    service.create_project(str(tmp_path / 'project.ai-subtitle'), 'QA', str(video))
    return service

def panel_for(history, parent=None):
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=False):
        return SubtitleGenerationPanel(history, parent)

def test_timing_commit_publishes_history_and_reopens(app, project):
    history = SubtitleGenerationService(None, project)
    timing = TimingBatchService(project)
    timing.history_service = history
    panel = panel_for(history)
    timing._on_worker_finished([{'start_ms': 1000, 'end_ms': 2000}], False)
    assert history.initial_state is not None
    assert history.initial_state.generated_count == 0
    assert [cp.generated_count for cp in history.checkpoint_history] == [1]
    assert panel.history_list.count() == 2
    timing._execute_run = lambda **kwargs: None
    timing.continue_timing(1, {}, existing_segments=[{'start': 1200, 'end': 2200, 'text': 'edited'}])
    timing._on_worker_finished([{'start_ms': 3000, 'end_ms': 4000}], False)
    assert [cp.generated_count for cp in history.checkpoint_history] == [1, 2]
    assert panel.history_list.count() == 3
    assert history.checkpoint_history[-1].segments_snapshot[0]['text'] == 'edited'
    reopened = ProjectService(ArtifactStore())
    reopened.open_project(project.project_dir)
    restored = panel_for(SubtitleGenerationService(None, reopened))
    assert restored.history_list.count() == 3

def test_refresh_history_ui_populates_selectable_list(app, project):
    history = SubtitleGenerationService(None, project)
    history.create_history_checkpoint([], is_initial=True)
    history.create_history_checkpoint([{'start_ms': 1000, 'end_ms': 2000, 'text': 'A'}])
    panel = panel_for(history)
    panel.refresh_history_ui()
    assert panel.history_list.count() == 2
    panel.history_list.setCurrentRow(0)
    assert panel.btn_rollback.isEnabled()
    assert panel.history_list.item(0).data(Qt.UserRole) == history.checkpoint_history[0].checkpoint_id

def test_project_switch_does_not_reuse_other_project_history(app, project, tmp_path):
    history = SubtitleGenerationService(None, project)
    history.create_history_checkpoint([], is_initial=True)
    history.create_history_checkpoint([{'start': 1000, 'end': 2000, 'text': 'A'}])
    other_dir = tmp_path / 'other.ai-subtitle'
    project.create_project(str(other_dir), 'Other', str(tmp_path / 'video.mp4'))
    history._ensure_history_loaded()
    assert history.initial_state is None
    assert history.checkpoint_history == []


def test_clear_generation_history_persists_isolates_sources_and_confirms_ui(app, project):
    from PySide6.QtWidgets import QMessageBox

    history = SubtitleGenerationService(None, project)
    project.current_project.state.active_subtitle_source_id = 'source_a'
    history.create_history_checkpoint([], is_initial=True)
    history.create_history_checkpoint([{'start_ms': 1000, 'end_ms': 2000, 'text': 'A1'}], is_timing=True)

    project.current_project.state.active_subtitle_source_id = 'source_b'
    history.create_history_checkpoint([{'start_ms': 3000, 'end_ms': 4000, 'text': 'B1'}], is_timing=True)

    project.current_project.state.active_subtitle_source_id = 'source_a'
    panel = panel_for(history)
    panel.refresh_history()
    assert panel.history_list.count() == 2
    assert panel.btn_clear_history.isEnabled() is True

    # Cancel confirmation keeps history untouched
    with patch('PySide6.QtWidgets.QMessageBox.question', return_value=QMessageBox.No):
        panel.btn_clear_history.click()
    assert panel.history_list.count() == 2
    assert len(history.checkpoint_history) == 1

    # Confirm clears active source_a history and disables buttons
    with patch('PySide6.QtWidgets.QMessageBox.question', return_value=QMessageBox.Yes):
        panel.btn_clear_history.click()
    assert panel.history_list.count() == 0
    assert panel.btn_clear_history.isEnabled() is False
    assert panel.btn_rollback.isEnabled() is False
    assert history.initial_state is None
    assert history.checkpoint_history == []

    # Persisted on disk & source_b remains intact
    reopened = ProjectService(ArtifactStore())
    reopened.open_project(project.project_dir)
    reopened.current_project.state.active_subtitle_source_id = 'source_a'
    restored_a = SubtitleGenerationService(None, reopened)
    restored_a._ensure_history_loaded()
    assert restored_a.initial_state is None
    assert restored_a.checkpoint_history == []

    reopened.current_project.state.active_subtitle_source_id = 'source_b'
    assert len(restored_a.checkpoint_history) == 1


def test_liquid_overlay_hides_active_blob_when_history_list_is_cleared(app, project):
    from ui.liquid_physics import apply_liquid_overlay

    history = SubtitleGenerationService(None, project)
    history.create_history_checkpoint([], is_initial=True)
    history.create_history_checkpoint([{'start_ms': 1000, 'end_ms': 2000, 'text': 'A1'}], is_timing=True)
    panel = panel_for(history)
    panel.resize(420, 600)
    panel.show()
    app.processEvents()

    overlay = apply_liquid_overlay(panel.history_list)
    panel.history_list.setCurrentRow(0)
    overlay._sync_active_target()
    assert overlay._blob_y >= 0

    history.clear_history()
    panel.refresh_history()
    app.processEvents()
    assert panel.history_list.count() == 0
    assert overlay._blob_y < 0
    assert overlay._target_y < 0
    panel.close()

def test_quick_and_selected_rollback_use_parent_window(app, project):
    history = SubtitleGenerationService(None, project)
    history.create_history_checkpoint([], is_initial=True)
    window = QMainWindow()
    editor = SubtitleEditorWidget()
    editor.all_segments = [{'id': 'old', 'stt': '1', 'start': 1000, 'end': 2000, 'text': 'A'}]
    window.sub_editor = editor
    window.undo_manager = GlobalUndoManager(window)
    panel = panel_for(history, window)
    window.setCentralWidget(panel)
    with patch('ui.dialogs.restore_preview_dialog.RestorePreviewDialog.exec', return_value=1), patch.object(QApplication, 'activeWindow', return_value=None), patch.object(panel, '_on_error') as error:
        panel._on_quick_rollback_clicked('Initial')
    error.assert_not_called()
    assert editor.all_segments == []
    assert window.undo_manager.undo()
    assert len(editor.all_segments) == 1
    assert window.undo_manager.redo()
    assert editor.all_segments == []

def test_asr_checkpoint_rollback_has_editor_times_and_preserves_metadata(app, project):
    history = SubtitleGenerationService(None, project)
    snapshot = [{'id': 'stable', 'start_ms': 1500, 'end_ms': 2500, 'text': 'A', 'translation': 'B', 'metadata': {'approved': True}}]
    history.create_history_checkpoint(snapshot)
    rows = []
    manager = GlobalUndoManager()
    history.execute_rollback(1, rows, manager)
    assert rows[0]['start'] == 1500
    assert rows[0]['end'] == 2500
    assert rows[0]['stt'] == '1'
    assert rows[0]['metadata'] == {'approved': True}
    assert rows[0]['translation'] == 'B'
    rows[0]['metadata']['approved'] = False
    assert history.checkpoint_history[0].segments_snapshot == snapshot
    assert manager.undo()
    assert rows == []
    assert manager.redo()
    assert rows[0]['metadata']['approved'] is True

def test_rollback_rebuilds_timeline_even_when_editor_becomes_empty(app):
    from ui.Gui import MainWindow
    from unittest.mock import MagicMock
    window = MainWindow.__new__(MainWindow)
    window.sub_editor = SimpleNamespace(all_segments=[])
    window.timeline_controller = MagicMock()
    window.video_player = MagicMock()
    MainWindow._sync_live_subtitle_on_undo_redo(window)
    window.timeline_controller.sync_from_editor_segments.assert_called_once_with([])

@pytest.fixture
def window(app, project):
    from ui.Gui import MainWindow
    from unittest.mock import MagicMock
    from PySide6.QtCore import QEvent
    from PySide6.QtTest import QTest
    with patch('core.project.model_manager.ModelManager.is_installed', return_value=False):
        win = MainWindow(project_service=project, media_import_service=MagicMock())
    video_path = project.current_project.source.path
    item = win.queue_mgr.ensure_project_binding(video_path, project_id=project.current_project.project_id, project_root=project.project_dir)
    win.queue_mgr.active_vid = video_path
    win.queue_mgr.active_item_key = item
    win.generation_panel.video_duration_ms = 60000
    win.timeline_data_provider.load_runtime_data([], 60000)
    win.timeline_widget.load_project_data(60000, [])
    win.timing_service._execute_run = MagicMock()
    win.autosave_coordinator.dispose()
    win.canonical_save_coordinator.dispose()
    yield win
    QTest.qWait(850)
    win._canonical_status_timer.stop()
    project.close_project()
    win.undo_manager.clear()
    win.revision_tracker.reset_for_new_document()
    if hasattr(win, 'tm_manager') and win.tm_manager is not None:
        win.tm_manager.close()
    win.close()
    win.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    QApplication.processEvents()

@pytest.mark.parametrize('target_count', [0, 2])
def test_window_rollback_undo_redo_continue_and_save(window, project, target_count):
    win = window
    win._start_timing_draft(2, {})
    win.timing_service._on_worker_finished([{'start_ms': 1000, 'end_ms': 2000}, {'start_ms': 3000, 'end_ms': 4000}], False)
    win._resume_timing_draft(1, {})
    win.timing_service._on_worker_finished([{'start_ms': 5000, 'end_ms': 6000}], False)
    panel = win.generation_panel
    assert len(win.sub_editor.all_segments) == 3
    assert panel.history_list.count() == 3
    cp = win.subtitle_generation_service.get_rollback_checkpoint(target_count=target_count)
    for index in range(panel.history_list.count()):
        if panel.history_list.item(index).data(Qt.UserRole) == cp.checkpoint_id:
            panel.history_list.setCurrentRow(index)
            break
    with patch('ui.dialogs.restore_preview_dialog.RestorePreviewDialog.exec', return_value=1):
        panel.btn_rollback.click()
    assert len(win.sub_editor.all_segments) == target_count
    assert len(win.timeline_data_provider.get_all_segments()) == target_count
    assert len(win.timeline_widget.container.track.segments) == target_count
    assert win.undo_manager.undo()
    assert len(win.sub_editor.all_segments) == 3
    assert len(win.timeline_widget.container.track.segments) == 3
    assert win.undo_manager.redo()
    assert len(win.sub_editor.all_segments) == target_count
    assert len(win.timeline_widget.container.track.segments) == target_count
    assert project.current_project.state.dirty
    assert win._save_current_project()
    reopened = ProjectService(ArtifactStore())
    reopened.open_project(project.project_dir)
    from core.asr.timing_batch_service import TimingBatchService
    timing_id = reopened.current_project.state.timing.timing_artifact_id
    path = reopened.artifact_store.get(timing_id).path
    assert len(TimingBatchService(reopened)._parse_draft_segments(path)) == target_count
    win._resume_timing_draft(1, {})
    run = win.timing_service._execute_run.call_args.kwargs
    assert run['start_ms'] == (4000 if target_count else 0)
    assert project.load_timing_checkpoint().next_segment_index == target_count + 1

def test_failed_timing_write_does_not_add_history(app, project):
    history = SubtitleGenerationService(None, project)
    timing = TimingBatchService(project)
    timing.history_service = history
    with patch.object(timing, '_commit_transaction', side_effect=OSError('disk full')):
        timing._on_worker_finished([{'start_ms': 1000, 'end_ms': 2000}], False)
    assert history.checkpoint_history == []
    assert history.initial_state is None


# ============================================================================
# Merged from: tests/core/test_generation_panel_layout.py
# ============================================================================
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtWidgets import QApplication, QScrollArea, QWidget, QVBoxLayout
except (ModuleNotFoundError, ImportError, OSError):
    QApplication = None
    QScrollArea = None
    QWidget = None
    QVBoxLayout = None
    Qt = None
    QPoint = None
if QApplication is not None:
    from ui.subtitle_generation_panel import SubtitleGenerationPanel
else:
    SubtitleGenerationPanel = None

class _CheckpointManager:

    def load_checkpoint(self):
        return None

class _GenerationService:

    def __init__(self):
        self.checkpoint_manager = _CheckpointManager()
        self.project_service = None
        self.is_running = False
        self.on_progress = None
        self.on_error = None
        self.on_finish = None

@unittest.skipIf(SubtitleGenerationPanel is None, 'PySide6 or generation panel dependencies unavailable')
class TestGenerationPanelLayout(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self):
        return SubtitleGenerationPanel(_GenerationService())

    def test_settings_use_a_resizable_vertical_scroll_area(self):
        panel = self._panel()
        scroll_area = getattr(panel, 'settings_scroll_area', None)
        content = getattr(panel, 'settings_scroll_content', None)
        self.assertIsInstance(scroll_area, QScrollArea)
        self.assertTrue(scroll_area.widgetResizable())
        self.assertEqual(scroll_area.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
        self.assertIs(content, scroll_area.widget())

    def test_settings_controls_live_inside_scroll_content(self):
        panel = self._panel()
        content = getattr(panel, 'settings_scroll_content', None)
        self.assertIsNotNone(content)
        for name in ('cmb_mode', 'model_group', 'cmb_model', 'cmb_compute', 'cmb_language', 'chk_vad', 'chk_fix_overlap', 'spin_overlap_gap', 'chk_word_timestamps', 'cmb_batch_mode', 'spin_batch_val'):
            with self.subTest(control=name):
                self.assertTrue(content.isAncestorOf(getattr(panel, name)))

    def test_action_footer_contains_actions_outside_scroll_area(self):
        panel = self._panel()
        footer = getattr(panel, 'action_footer', None)
        scroll_area = getattr(panel, 'settings_scroll_area', None)
        self.assertIsNotNone(footer)
        self.assertIsNotNone(scroll_area)
        for name in ('lbl_status', 'progress_bar', 'btn_generate', 'btn_resume', 'btn_cancel'):
            with self.subTest(control=name):
                control = getattr(panel, name)
                self.assertTrue(footer.isAncestorOf(control))
        for name in ('btn_generate', 'btn_resume', 'btn_cancel'):
            with self.subTest(control=name):
                self.assertFalse(scroll_area.isAncestorOf(getattr(panel, name)))

    def test_constrained_height_keeps_action_footer_visible_and_settings_scrollable(self):
        for width, height in ((350, 500), (350, 600), (390, 500), (390, 600)):
            with self.subTest(width=width, height=height):
                host = QWidget()
                host.resize(width, height)
                host_layout = QVBoxLayout(host)
                panel = self._panel()
                host_layout.addWidget(panel)
                host.show()
                self.app.processEvents()
                footer = getattr(panel, 'action_footer', None)
                scroll_area = getattr(panel, 'settings_scroll_area', None)
                self.assertIsNotNone(footer)
                self.assertIsNotNone(scroll_area)
                footer_top = footer.mapTo(panel, QPoint(0, 0)).y()
                footer_bottom = footer_top + footer.height()
                self.assertLessEqual(footer_bottom, panel.contentsRect().bottom() + 4)
                self.assertTrue(panel.btn_generate.isVisible())
                self.assertGreater(scroll_area.verticalScrollBar().maximum(), 0)
                host.close()

    def test_generate_button_label_switches_with_task_mode(self):
        """Xác thực nhãn nút Generate tự động chuyển đổi giữa 'Generate Subtitle' và 'Generate Timing' theo Task Mode."""
        panel = self._panel()
        self.assertEqual(panel.btn_generate.text(), 'Generate Subtitle')
        idx_timing = panel.cmb_mode.findData('timing')
        panel.cmb_mode.setCurrentIndex(idx_timing)
        self.assertEqual(panel.btn_generate.text(), 'Generate Timing')
        idx_asr = panel.cmb_mode.findData('asr')
        panel.cmb_mode.setCurrentIndex(idx_asr)
        self.assertEqual(panel.btn_generate.text(), 'Generate Subtitle')


# ============================================================================
# Merged from: tests/core/test_generation_timing_reconciler.py
# ============================================================================
import importlib
import unittest

def segment(start, end, text='speech', **metadata):
    return {'start_ms': start, 'end_ms': end, 'text': text, 'words': [{'word': text, 'start_ms': start, 'end_ms': end}], **metadata}

class TestGenerationTimingReconciler(unittest.TestCase):

    def _api(self):
        return importlib.import_module('core.asr.generation_timing_reconciler')

    def test_exact_and_inside_batches_preserve_timing_and_content(self):
        api = self._api()
        for rows in ([segment(1000, 2000), segment(2500, 3500)], [segment(1200, 2200), segment(2700, 3700)]):
            result = api.reconcile_generated_timing(api.GenerationRange(1000, 5000), rows, 6000)
            self.assertEqual(result.status, api.ReconciliationStatus.SUCCESS)
            self.assertEqual(list(result.segments), rows)
            self.assertEqual(result.global_shift_ms, 0)
            self.assertEqual(result.overlap_repairs, 0)
            self.assertEqual(result.changed_segment_count, 0)

    def test_left_overflow_uses_one_global_shift_and_preserves_gap(self):
        api = self._api()
        raw = [segment(900, 1900), segment(2000, 3000)]
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 5000), raw, 6000)
        self.assertEqual(result.status, api.ReconciliationStatus.SUCCESS)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(1000, 2000), (2100, 3100)])
        self.assertEqual(result.global_shift_ms, 100)
        self.assertEqual(result.changed_segment_count, 2)
        self.assertEqual(result.segments[0]['words'][0]['start_ms'], 1000)
        self.assertEqual(result.segments[0]['words'][0]['end_ms'], 2000)
        self.assertEqual(result.segments[0]['words'][0]['word'], 'speech')
        self.assertEqual((raw[0]['start_ms'], raw[0]['end_ms']), (900, 1900))

    def test_right_overflow_uses_one_global_shift_and_preserves_gap(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 5000), [segment(2000, 4000), segment(4500, 5100)], 6000)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(1900, 3900), (4400, 5000)])
        self.assertEqual(result.global_shift_ms, -100)
        self.assertEqual(result.segments[1]['start_ms'] - result.segments[0]['end_ms'], 500)

    def test_global_shift_preserves_durations_and_all_internal_gaps(self):
        api = self._api()
        raw = [segment(900, 1400), segment(1600, 2200), segment(2400, 3000)]
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 4000), raw, 5000)
        self.assertEqual(result.global_shift_ms, 100)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(1000, 1500), (1700, 2300), (2500, 3100)])
        self.assertEqual([row['end_ms'] - row['start_ms'] for row in result.segments], [500, 600, 600])

    def test_crossing_outer_boundaries_is_clamped_when_global_shift_cannot_fit(self):
        api = self._api()
        raw = [segment(9800, 10800), segment(14200, 15300)]
        result = api.reconcile_generated_timing(api.GenerationRange(10000, 15000), raw, 20000)
        self.assertEqual(result.status, api.ReconciliationStatus.SUCCESS)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(10000, 10800), (14200, 15000)])
        self.assertEqual(result.global_shift_ms, 0)
        self.assertEqual(result.boundary_clamps, 2)
        self.assertEqual(result.changed_segment_count, 2)

    def test_boundary_clamp_preserves_generated_gap(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(10000, 15000), [segment(9800, 10800), segment(12000, 13000), segment(14200, 15300)], 20000)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(10000, 10800), (12000, 13000), (14200, 15000)])
        self.assertEqual(result.segments[1]['start_ms'] - result.segments[0]['end_ms'], 1200)
        self.assertEqual(result.segments[2]['start_ms'] - result.segments[1]['end_ms'], 1200)

    def test_wholly_outside_segment_is_not_pulled_into_range_when_clamping(self):
        api = self._api()
        for rows in ([segment(9000, 11000), segment(16000, 17000)], [segment(9000, 10000), segment(14000, 16000)]):
            result = api.reconcile_generated_timing(api.GenerationRange(10000, 15000), rows, 20000)
            self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)
            self.assertEqual(rows[0]['start_ms'], 9000)

    def test_clamp_that_breaks_minimum_duration_is_rejected(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 1500), [segment(900, 1050), segment(1400, 1550)], 3000)
        self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)
        self.assertIn('minimum', result.reason.casefold())

    def test_one_internal_overlap_is_split_at_midpoint(self):
        api = self._api()
        raw = [segment(1000, 3500), segment(3000, 5000)]
        result = api.reconcile_generated_timing(api.GenerationRange(0, 6000), raw, 7000)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(1000, 3250), (3250, 5000)])
        self.assertEqual(result.overlap_repairs, 1)
        self.assertEqual(result.segments[0]['text'], 'speech')
        self.assertEqual(result.segments[1]['text'], 'speech')
        self.assertEqual(raw[0]['end_ms'], 3500)
        self.assertEqual(raw[1]['start_ms'], 3000)

    def test_chained_overlaps_are_repaired_in_original_order(self):
        api = self._api()
        rows = [segment(1000, 3000), segment(2500, 5000), segment(4500, 6500)]
        result = api.reconcile_generated_timing(api.GenerationRange(0, 8000), rows, 9000)
        self.assertEqual([(row['start_ms'], row['end_ms']) for row in result.segments], [(1000, 2750), (2750, 4750), (4750, 6500)])
        self.assertEqual(result.overlap_repairs, 2)
        self.assertEqual([row['text'] for row in result.segments], ['speech'] * 3)

    def test_overlap_requiring_sub_minimum_segments_is_unsafe(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(0, 2000), [segment(1000, 1100), segment(1050, 1150)], 3000)
        self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)
        self.assertIn('minimum', result.reason.casefold())

    def test_valid_gaps_are_never_closed(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(0, 5000), [segment(1000, 2000), segment(2500, 3500)], 6000)
        self.assertEqual(result.segments[1]['start_ms'] - result.segments[0]['end_ms'], 500)
        self.assertEqual(result.overlap_repairs, 0)

    def test_current_subtitle_intersection_is_reported_as_stale_range_conflict(self):
        api = self._api()
        rows = [segment(1200, 1800, id='new-current')]
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 2000), [segment(1000, 1400)], 5000, current_subtitles=rows)
        self.assertEqual(result.status, api.ReconciliationStatus.STALE_RANGE_CONFLICT)
        self.assertEqual(rows, [segment(1200, 1800, id='new-current')])

    def test_uncovered_range_uses_neighbor_safe_window_and_keeps_neighbors_unchanged(self):
        api = self._api()
        before = segment(0, 1000, id='before', extra={'stable': True})
        after = segment(3000, 4000, id='after', extra={'stable': True})
        current = [before, after]
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 3000), [segment(900, 2600)], 5000, current_subtitles=current)
        self.assertEqual(result.status, api.ReconciliationStatus.SUCCESS)
        self.assertEqual((result.segments[0]['start_ms'], result.segments[0]['end_ms']), (1000, 2700))
        self.assertEqual(current, [before, after])
        self.assertEqual(before, segment(0, 1000, id='before', extra={'stable': True}))
        self.assertEqual(after, segment(3000, 4000, id='after', extra={'stable': True}))

    def test_invalid_structure_empty_and_unsorted_batches_fail_without_mutation(self):
        api = self._api()
        empty = api.reconcile_generated_timing(api.GenerationRange(0, 1000), [], 1000)
        self.assertEqual(empty.status, api.ReconciliationStatus.EMPTY_RESULT)
        for rows in ([segment(500, 500)], [segment(500, 400)], [segment(float('inf'), 700)], [segment(600, 800), segment(100, 300)]):
            original = [dict(row) for row in rows]
            result = api.reconcile_generated_timing(api.GenerationRange(0, 1000), rows, 1000)
            self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)
            self.assertEqual(rows, original)

    def test_invalid_safe_window_outside_media_is_rejected(self):
        api = self._api()
        result = api.reconcile_generated_timing(api.GenerationRange(1000, 3000), [segment(1000, 2000)], 2500)
        self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)

    def test_zero_duration_word_token_is_preserved_without_conflict(self):
        api = self._api()
        seg_with_zero_word = {'start_ms': 331500, 'end_ms': 335000, 'text': '特にこのピュアマーメイド', 'words': [{'word': '特に', 'start_ms': 331500, 'end_ms': 332200}, {'word': 'ピュ', 'start_ms': 332600, 'end_ms': 332980}, {'word': 'ア', 'start_ms': 332980, 'end_ms': 332980}, {'word': 'マーメイド', 'start_ms': 332980, 'end_ms': 335000}]}
        result = api.reconcile_generated_timing(api.GenerationRange(331000, 345000), [seg_with_zero_word], 600000)
        self.assertEqual(result.status, api.ReconciliationStatus.SUCCESS)
        self.assertEqual(result.global_shift_ms, 0)
        self.assertEqual(len(result.segments[0]['words']), 4)
        self.assertEqual(result.segments[0]['words'][2], {'word': 'ア', 'start_ms': 332980, 'end_ms': 332980})
        clamped_segs = [{'start_ms': 9800, 'end_ms': 10800, 'text': 'a', 'words': [{'word': '、', 'start_ms': 9850, 'end_ms': 9850}, {'word': 'a', 'start_ms': 10050, 'end_ms': 10800}]}, segment(14200, 15300, text='b')]
        clamped_res = api.reconcile_generated_timing(api.GenerationRange(10000, 15000), clamped_segs, 20000)
        self.assertEqual(clamped_res.status, api.ReconciliationStatus.SUCCESS)
        self.assertEqual(clamped_res.segments[0]['words'][0]['start_ms'], 10000)
        self.assertEqual(clamped_res.segments[0]['words'][0]['end_ms'], 10000)

    def test_positive_duration_word_collapsed_by_boundary_clamp_still_conflicts(self):
        api = self._api()
        rows = [{'start_ms': 9800, 'end_ms': 10800, 'text': 'ab', 'words': [{'word': 'a', 'start_ms': 9800, 'end_ms': 9950}, {'word': 'b', 'start_ms': 10100, 'end_ms': 10800}]}, segment(14200, 15300, text='c')]
        result = api.reconcile_generated_timing(api.GenerationRange(10000, 15000), rows, 20000)
        self.assertEqual(result.status, api.ReconciliationStatus.CONFLICT)
        self.assertEqual(result.reason, 'Boundary adjustment would invalidate word timing.')
        neg_row = {'start_ms': 1000, 'end_ms': 2000, 'text': 'bad', 'words': [{'word': 'bad', 'start_ms': 1500, 'end_ms': 1400}]}
        neg_result = api.reconcile_generated_timing(api.GenerationRange(1000, 3000), [neg_row], 5000)
        self.assertEqual(neg_result.status, api.ReconciliationStatus.CONFLICT)
        self.assertEqual(neg_result.reason, 'Generated word timing is invalid.')
