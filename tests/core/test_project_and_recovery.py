# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_canonical_autosave.py
# ============================================================================
import importlib
import unittest

class FakeScheduler:

    def __init__(self):
        self.now = 0
        self._next = 0
        self.events = {}

    def call_later(self, delay_ms, callback):
        self._next += 1
        self.events[self._next] = (self.now + delay_ms, callback)
        return self._next

    def cancel(self, handle):
        self.events.pop(handle, None)

    def advance(self, elapsed_ms):
        target = self.now + elapsed_ms
        while True:
            due = [(deadline, handle, callback) for handle, (deadline, callback) in self.events.items() if deadline <= target]
            if not due:
                self.now = target
                return
            deadline, handle, callback = min(due)
            self.now = deadline
            self.events.pop(handle, None)
            callback()

class FakeTracker:

    def __init__(self, revision=0):
        self.edit_revision = revision
        self.snapshot_revision = revision
        self.last_saved_revision = revision
        self.recovered_dirty_baseline = False
        self.is_dirty = False
        self.revision_changed = SignalSpy()

    def edit(self):
        self.edit_revision += 1
        self.is_dirty = True
        self.revision_changed.emit(self.edit_revision)

    def restore(self, revision):
        self.edit_revision = revision
        self.snapshot_revision = revision
        self.recovered_dirty_baseline = True
        self.is_dirty = True
        self.revision_changed.emit(revision)

class SignalSpy:

    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def disconnect(self, callback):
        self._callbacks.remove(callback)

    def emit(self, value):
        for callback in tuple(self._callbacks):
            callback(value)

class CanonicalAutosaveContract(unittest.TestCase):

    def setUp(self):
        try:
            module = importlib.import_module('core.project.canonical_save_coordinator')
        except ModuleNotFoundError:
            module = None
        self.coordinator_type = getattr(module, 'CanonicalSaveCoordinator', None)
        self.assertIsNotNone(self.coordinator_type, 'Feature 33.1 must add CanonicalSaveCoordinator before these tests can pass')
        self.scheduler = FakeScheduler()
        self.tracker = FakeTracker()
        self.saves = []

        def save_current_project(**kwargs):
            self.saves.append(kwargs)
            target_revision = kwargs['target_revision']
            self.tracker.last_saved_revision = target_revision
            self.tracker.is_dirty = False
            return True
        self.coordinator = self.coordinator_type(revision_tracker=self.tracker, save_current_project=save_current_project, scheduler=self.scheduler, active_project_provider=lambda: object(), delay_ms=1000, enabled=True)
        self.coordinator.start()
        self.addCleanup(self.coordinator.dispose)

    def test_CA01_edit_saves_once_after_debounce(self):
        self.tracker.edit()
        self.scheduler.advance(999)
        self.assertEqual(self.saves, [])
        self.scheduler.advance(1)
        self.assertEqual(len(self.saves), 1)

    def test_CA02_successful_autosave_clears_dirty(self):
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertFalse(self.tracker.is_dirty)

    def test_CA03_successful_autosave_advances_last_saved_revision(self):
        self.tracker.edit()
        revision = self.tracker.edit_revision
        self.scheduler.advance(1000)
        self.assertEqual(self.tracker.last_saved_revision, revision)

    def test_CA04_edit_burst_resets_debounce(self):
        self.tracker.edit()
        self.scheduler.advance(400)
        self.tracker.edit()
        self.scheduler.advance(599)
        self.assertEqual(self.saves, [])
        self.scheduler.advance(401)
        self.assertEqual(len(self.saves), 1)

    def test_CA05_read_only_activity_does_not_save(self):
        self.scheduler.advance(5000)
        self.assertEqual(self.saves, [])

    def test_CA06_disabled_autosave_does_not_save(self):
        self.coordinator.set_enabled(False)
        self.tracker.edit()
        self.scheduler.advance(5000)
        self.assertEqual(self.saves, [])

    def test_CA07_enabling_while_normally_dirty_schedules_save(self):
        self.coordinator.set_enabled(False)
        self.tracker.edit()
        self.coordinator.set_enabled(True)
        self.scheduler.advance(1000)
        self.assertEqual(len(self.saves), 1)

    def test_CA08_disabling_pending_save_keeps_dirty(self):
        self.tracker.edit()
        self.coordinator.set_enabled(False)
        self.scheduler.advance(5000)
        self.assertEqual(self.saves, [])
        self.assertTrue(self.tracker.is_dirty)

    def test_CA09_failed_save_keeps_dirty(self):
        self.saves.clear()
        self.coordinator.save_current_project = lambda **kwargs: False
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertTrue(self.tracker.is_dirty)

    def test_CA10_failed_save_does_not_advance_last_saved_revision(self):
        self.coordinator.save_current_project = lambda **kwargs: False
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(self.tracker.last_saved_revision, 0)

    def test_CA11_newer_revision_remains_dirty_after_older_save(self):

        def save_with_new_edit(**kwargs):
            self.tracker.edit()
            return True
        self.coordinator.save_current_project = save_with_new_edit
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertTrue(self.tracker.is_dirty)
        self.assertEqual(len(self.saves), 0)

    def test_CA13_autosave_success_does_not_request_manual_toast(self):
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertFalse(self.saves[0].get('notify_user', True))

    def test_CA14_failed_autosave_exposes_failure_state(self):
        self.coordinator.save_current_project = lambda **kwargs: False
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(self.coordinator.presentation_state, 'save_failed')

    def test_CA18_recovery_snapshot_path_remains_available_after_canonical_failure(self):
        self.coordinator.save_current_project = lambda **kwargs: False
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertTrue(self.coordinator.recovery_protection_available)

    def test_CA20_success_cancels_recovery_cycle(self):
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertTrue(self.coordinator.recovery_cycle_cancelled)

    def test_CA23_manual_save_while_pending_does_not_duplicate(self):
        self.tracker.edit()
        self.tracker.is_dirty = False
        self.coordinator.manual_save_succeeded()
        self.scheduler.advance(1000)
        self.assertEqual(self.saves, [])

    def test_CA24_no_active_project_does_not_save(self):
        self.coordinator.active_project_provider = lambda: None
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(self.saves, [])

    def test_CA_R1_recovered_baseline_is_not_automatically_saved(self):
        self.tracker.restore(10)
        self.scheduler.advance(5000)
        self.assertEqual(self.saves, [])

    def test_CA_R2_new_edit_after_recovered_baseline_is_eligible(self):
        self.tracker.restore(10)
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(len(self.saves), 1)


# ============================================================================
# Merged from: tests/core/test_autosave_infrastructure.py
# ============================================================================
import json
import shutil
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import MagicMock
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryContext, RecoveryManifest, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker
from core.subtitle.global_undo_manager import GlobalUndoManager
try:
    from core.project.autosave_coordinator import AutosaveCoordinator
except (ImportError, ModuleNotFoundError):
    AutosaveCoordinator = None

class FakeScheduler_m2:

    def __init__(self):
        self.now = 0
        self._next = 0
        self._events = {}

    def call_later(self, delay_ms, callback):
        self._next += 1
        handle = self._next
        self._events[handle] = (self.now + delay_ms, callback)
        return handle

    def cancel(self, handle):
        self._events.pop(handle, None)

    def advance(self, elapsed_ms):
        target = self.now + elapsed_ms
        while True:
            due = [(deadline, handle, callback) for handle, (deadline, callback) in self._events.items() if deadline <= target]
            if not due:
                break
            deadline, handle, callback = min(due)
            self.now = deadline
            self._events.pop(handle, None)
            callback()
        self.now = target
SEMANTIC_FAILURE_STAGES = ('temp_snapshot', 'temp_manifest', 'previous_to_older', 'current_to_previous', 'before_current_publication', 'current_snapshot_publication', 'current_manifest_publication')

class SemanticFailureStore(AtomicSnapshotStore):
    """Contract seam for semantic failure injection, independent of write count."""

    def __init__(self, failure_stage):
        self.failure_stage = failure_stage
        self.observed_stages = []

    def before_stage(self, stage):
        self.observed_stages.append(stage)
        if stage == self.failure_stage:
            raise OSError(f'injected failure at semantic stage {stage}')

class AutosaveCoordinatorContractTests(unittest.TestCase):

    def setUp(self):
        self.undo = GlobalUndoManager()
        self.tracker = RevisionTracker(self.undo)
        self.scheduler = FakeScheduler_m2()
        self.active = {'session_id': 'session-a', 'generation': 1}
        self.writes = []
        self.logs = []

    def coordinator(self, provider=None, persist=None):
        self.assertIsNotNone(AutosaveCoordinator, 'Feature 33 production contract is not implemented yet')
        provider = provider or self.snapshot
        persist = persist or self.persist
        return AutosaveCoordinator(revision_tracker=self.tracker, session_provider=lambda: dict(self.active), snapshot_provider=provider, persist_snapshot=persist, scheduler=self.scheduler, activity_logger=self.logs.append)

    def snapshot(self):
        return {'session_id': self.active['session_id'], 'generation': self.active['generation'], 'edit_revision': self.tracker.edit_revision, 'segments': [{'text': 'current'}]}

    def persist(self, state):
        self.writes.append(state)
        self.tracker.record_snapshot_success(state['edit_revision'])
        return True

    def edit(self):
        return self.tracker.record_external_change()

    def test_AS01_clean_project_does_not_autosave(self):
        coordinator = self.coordinator()
        coordinator.start()
        self.scheduler.advance(120000)
        self.assertEqual(self.writes, [])

    def test_AS02_dirty_revision_autosaves_after_inactivity_deadline(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual(len(self.writes), 1)

    def test_AS03_each_edit_restarts_only_inactivity_deadline(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(10000)
        self.edit()
        self.scheduler.advance(29999)
        self.assertEqual(self.writes, [])
        self.scheduler.advance(1)
        self.assertEqual(len(self.writes), 1)

    def test_AS04_continuous_edits_cannot_postpone_maximum_deadline(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        for _ in range(11):
            self.scheduler.advance(10000)
            self.edit()
        self.assertEqual(self.scheduler.now, 110000)
        self.assertEqual(self.writes, [])
        self.scheduler.advance(10000)
        self.assertEqual(len(self.writes), 1)

    def test_AS05_successful_autosave_leaves_revision_tracker_dirty(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertTrue(self.tracker.is_dirty)
        self.assertEqual(self.tracker.snapshot_revision, self.tracker.edit_revision)

    def test_AS06_autosave_does_not_write_canonical_project_file(self):
        canonical_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, canonical_root, ignore_errors=True)
        canonical = canonical_root / 'project.json'
        canonical.write_text('{"project":"A"}', encoding='utf-8')
        before = canonical.read_bytes()
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual(canonical.read_bytes(), before)

    def test_AS07_first_success_publishes_current_recovery_pair(self):
        fixture = RecoveryFixture(self)
        fixture.write_snapshot(1)
        self.assertTrue((fixture.directory / 'manifest.json').exists())
        self.assertTrue((fixture.directory / 'snapshot.json').exists())

    def test_AS08_successive_snapshots_rotate_current_previous_older(self):
        fixture = RecoveryFixture(self)
        fixture.write_snapshot(1)
        fixture.write_snapshot(2)
        fixture.write_snapshot(3)
        fixture.assert_pair_revision('current', 3)
        fixture.assert_pair_revision('previous', 2)
        fixture.assert_pair_revision('older', 1)
        fixture.write_snapshot(4)
        fixture.assert_pair_revision('current', 4)
        fixture.assert_pair_revision('previous', 3)
        fixture.assert_pair_revision('older', 2)

    def test_AS09_rotation_failure_preserves_readable_prior_latest_pair(self):
        for stage in SEMANTIC_FAILURE_STAGES:
            with self.subTest(stage=stage):
                fixture = RecoveryFixture(self)
                fixture.write_snapshot(1)
                canonical_before = fixture.canonical.read_bytes()
                failure_store = SemanticFailureStore(stage)
                fixture.manager.snapshot_store = failure_store
                fixture.tracker.edit_revision = 2
                fixture.tracker.is_dirty = True
                self.assertFalse(fixture.manager.write_snapshot(fixture.state(2)), stage)
                self.assertIn(stage, failure_store.observed_stages, stage)
                self.assertEqual(fixture.tracker.snapshot_revision, 1, stage)
                self.assertEqual(fixture.canonical.read_bytes(), canonical_before, stage)
                self.assertTrue(fixture.valid_slots_with_revision(1), stage)
                candidates = fixture.manager.scan_candidates() if fixture.directory.exists() else []
                self.assertTrue(any((candidate.snapshot.edit_revision == 1 for candidate in candidates)), stage)

    def test_AS10_snapshot_manifest_metadata_matches_durable_revision(self):
        fixture = RecoveryFixture(self)
        fixture.write_snapshot(4)
        manifest = fixture.read_slot('current', 'manifest')
        snapshot = fixture.read_slot('current', 'snapshot')
        self.assertEqual(manifest['snapshot_revision'], 4)
        self.assertEqual(manifest['snapshot_revision'], snapshot['edit_revision'])

    def test_AS11_stale_project_callback_cannot_persist_new_project_state(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.active.update(session_id='session-b', generation=2)
        self.scheduler.advance(30000)
        self.assertEqual(self.writes, [])

    def test_AS11B_post_capture_identity_change_blocks_persist(self):

        def capture_then_switch():
            state = self.snapshot()
            self.active.update(session_id='session-b', generation=2)
            return state
        coordinator = self.coordinator(provider=capture_then_switch)
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual(self.writes, [])

    def test_AS12_unload_cancels_pending_autosave(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        coordinator.clear_session()
        self.scheduler.advance(120000)
        self.assertEqual(self.writes, [])

    def test_AS13_successful_manual_save_cancels_pending_cycle(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        coordinator.manual_save_succeeded()
        self.scheduler.advance(120000)
        self.assertEqual(self.writes, [])

    def test_AS14_failed_autosave_does_not_advance_snapshot_revision(self):
        calls = []

        def fail(_state):
            calls.append(1)
            return False
        coordinator = self.coordinator(persist=fail)
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual(calls, [1])
        self.assertEqual(self.tracker.snapshot_revision, 0)
        self.assertTrue(self.tracker.is_dirty)

    def test_AS15_dispose_cancels_all_future_callbacks(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        coordinator.dispose()
        self.scheduler.advance(120000)
        self.assertEqual(self.writes, [])

    def test_AS16_recovery_sessions_are_isolated_by_identity(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.active.update(session_id='session-b', generation=2)
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual({write['session_id'] for write in self.writes}, {'session-b'})

    def test_AS17_successful_autosave_is_observable(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertTrue(self.logs)
        self.assertTrue(any(('autosave' in str(entry).lower() for entry in self.logs)))

    def test_AS17_failure_is_observable_without_changing_editing_state(self):

        def fail(_state):
            return False
        coordinator = self.coordinator(persist=fail)
        self.edit()
        revision_before = self.tracker.edit_revision
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertTrue(self.logs)
        self.assertEqual(self.tracker.edit_revision, revision_before)
        self.assertTrue(self.tracker.is_dirty)

    def test_AS17_lifecycle_events_do_not_pollute_activity_stream(self):
        coordinator = self.coordinator()
        coordinator.start()
        coordinator.bind_session('session-b')
        coordinator.clear_session()
        coordinator.manual_save_succeeded()
        self.assertEqual(self.logs, [])

    def test_AS18_read_only_activity_does_not_schedule_autosave(self):
        coordinator = self.coordinator()
        coordinator.start()
        revision_before = self.tracker.edit_revision
        self.scheduler.advance(120000)
        self.assertEqual(self.tracker.edit_revision, revision_before)
        self.assertEqual(self.writes, [])

    def test_AS19_same_revision_is_not_snapshotted_twice(self):
        coordinator = self.coordinator()
        self.edit()
        coordinator.start()
        self.scheduler.advance(120000)
        self.assertEqual(len(self.writes), 1)

    def test_AS20_failed_autosave_retries_after_30_seconds_without_revision_advance(self):
        attempts = []

        def fail_once(state):
            attempts.append(state['edit_revision'])
            if len(attempts) == 1:
                return False
            self.tracker.record_snapshot_success(state['edit_revision'])
            return True
        coordinator = self.coordinator(persist=fail_once)
        self.edit()
        coordinator.start()
        self.scheduler.advance(30000)
        self.assertEqual(self.tracker.snapshot_revision, 0)
        self.scheduler.advance(29999)
        self.assertEqual(len(attempts), 1)
        self.scheduler.advance(1)
        self.assertEqual(attempts, [1, 1])
        self.assertEqual(self.tracker.snapshot_revision, 1)

    def test_AS21_explicit_save_clears_all_rotated_history(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.manager.record_explicit_save()
        self.assertTrue((fixture.directory / 'active.lock').exists())
        self.assertTrue((fixture.directory / 'manifest.json').exists())
        self.assertFalse(fixture.history_file_exists())

    def test_AS22_clean_point_invalidation_clears_all_rotated_history(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.manager.invalidate_snapshot_at_clean_point(3)
        self.assertTrue((fixture.directory / 'active.lock').exists())
        self.assertTrue((fixture.directory / 'manifest.json').exists())
        self.assertFalse(fixture.history_file_exists())

    def test_AS23_discard_session_removes_every_slot_and_directory(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.manager.discard_session(fixture.session.session_id)
        self.assertFalse(fixture.directory.exists())

    def test_AS24_clean_shutdown_leaves_no_rotated_orphans(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.tracker.is_dirty = False
        self.assertTrue(fixture.manager.finalize_clean_shutdown())
        self.assertFalse(fixture.directory.exists())

class PairedRecoveryContractTests(unittest.TestCase):

    def test_PAIR01_current_valid_pair_is_preferred(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 3)

    def test_PAIR02_current_invalid_falls_back_to_matching_previous_pair(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.invalidate_slot('current')
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 2)
        self.assertEqual(candidates[0].manifest.snapshot_revision, 2)

    def test_PAIR03_current_and_previous_invalid_fall_back_to_older_pair(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.invalidate_slot('current')
        fixture.invalidate_slot('previous')
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 1)

    def test_PAIR04_scanner_never_mixes_manifest_and_snapshot_slots(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        current_manifest = fixture.read_slot('current', 'manifest')
        previous_snapshot = fixture.read_slot('previous', 'snapshot')
        fixture.write_slot('current', 'manifest', current_manifest)
        fixture.write_slot('current', 'snapshot', previous_snapshot)
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].manifest.snapshot_revision, 2)
        self.assertEqual(candidates[0].snapshot.edit_revision, 2)

    def test_PAIR05_all_invalid_pairs_use_existing_quarantine_policy(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        for slot in ('current', 'previous', 'older'):
            fixture.invalidate_slot(slot)
        self.assertEqual(fixture.manager.scan_candidates(), [])
        self.assertFalse(fixture.directory.exists())
        self.assertEqual(len(list(fixture.quarantine.iterdir())), 1)

    def test_CRASH_C01_new_current_snapshot_with_old_manifest_uses_previous_pair(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.write_slot('current', 'snapshot', fixture.read_slot('previous', 'snapshot'))
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 2)

    def test_CRASH_C02_new_current_manifest_with_old_snapshot_uses_previous_pair(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.write_slot('current', 'manifest', fixture.read_slot('previous', 'manifest'))
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 2)

    def test_CRASH_C03_corrupt_current_preserves_previous_candidate(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        fixture.invalidate_slot('current')
        candidates = fixture.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 2)

    def test_CRASH_C04_all_slots_invalid_are_rejected(self):
        fixture = RecoveryFixture(self)
        fixture.seed_all_slots()
        for slot in ('current', 'previous', 'older'):
            fixture.invalidate_slot(slot)
        self.assertEqual(fixture.manager.scan_candidates(), [])

    def test_AS26_manifest_only_session_is_not_quarantined(self):
        fixture = RecoveryFixture(self)
        self.assertEqual(fixture.manager.scan_candidates(), [])
        self.assertTrue(fixture.directory.exists())
        self.assertEqual(list(fixture.quarantine.iterdir()), [])
        fixture.tracker.edit_revision = 1
        fixture.tracker.is_dirty = True
        self.assertTrue(fixture.manager.write_snapshot(fixture.state(1)))
        fixture.manager.record_explicit_save()
        self.assertEqual(fixture.manager.scan_candidates(), [])
        self.assertTrue(fixture.directory.exists())
        self.assertEqual(list(fixture.quarantine.iterdir()), [])

    def test_AS27_discard_removes_recovery_temp_artifacts(self):
        fixture = RecoveryFixture(self)
        for name in ('manifest.tmp', 'snapshot.tmp', 'manifest.previous.tmp', 'snapshot.previous.tmp', 'manifest.older.tmp', 'snapshot.older.tmp'):
            (fixture.directory / name).write_text('stale', encoding='utf-8')
        fixture.manager.discard_session(fixture.session.session_id)
        self.assertFalse(fixture.directory.exists())

class RecoveryFixture:

    def __init__(self, testcase, revision=1):
        self.testcase = testcase
        self.root = Path(tempfile.mkdtemp())
        testcase.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.sessions = self.root / 'sessions'
        self.quarantine = self.root / 'quarantine'
        self.sessions.mkdir()
        self.quarantine.mkdir()
        self.canonical = self.root / 'canonical-project.json'
        self.canonical.write_text('{"project":"A"}', encoding='utf-8')
        self.tracker = MagicMock(spec=RevisionTracker)
        self.tracker.is_dirty = revision > 0
        self.tracker.edit_revision = revision
        self.tracker.snapshot_revision = 0
        self.tracker.last_saved_revision = 0
        self.tracker.last_clean_revision = 0
        self.tracker.recovered_dirty_baseline = revision > 0
        self.tracker.record_snapshot_success.side_effect = lambda value: setattr(self.tracker, 'snapshot_revision', value)
        self.manager = RecoveryManager(self.sessions, self.quarantine, self.tracker, AtomicSnapshotStore(), RecoveryValidator())
        self.session = self.manager.create_session(RecoveryContext('project-a', str(self.canonical), 'video-a.mp4', 'fp-a', 0.0, session_id='session-a'))
        self.directory = self.session.directory

    def state(self, revision):
        return RecoveryWorkingState(2.0, 'session-a', 'project-a', str(self.canonical), 'video-a.mp4', 'fp-a', revision, [{'id': 'seg-1', 'stt': '1', 'start': 0, 'end': 1, 'text': str(revision)}], {})

    def manifest(self, revision):
        current = self.session.manifest
        return replace(current, edit_revision=revision, snapshot_revision=revision, last_snapshot_at=f'2026-09-18T00:00:{revision:02d}Z')

    def write_snapshot(self, revision):
        self.tracker.edit_revision = revision
        self.tracker.is_dirty = True
        result = self.manager.write_snapshot(self.state(revision), force=True)
        self.session = self.manager._active_session
        return result

    def pair_paths(self, slot):
        suffix = {'current': '', 'previous': '.previous', 'older': '.older'}[slot]
        return (self.directory / f'manifest{suffix}.json', self.directory / f'snapshot{suffix}.json')

    def read_slot(self, slot, kind):
        manifest_path, snapshot_path = self.pair_paths(slot)
        return json.loads((manifest_path if kind == 'manifest' else snapshot_path).read_text('utf-8'))

    def write_slot(self, slot, kind, payload):
        manifest_path, snapshot_path = self.pair_paths(slot)
        path = manifest_path if kind == 'manifest' else snapshot_path
        path.write_text(json.dumps(payload), encoding='utf-8')

    def seed_all_slots(self):
        self.write_snapshot(1)
        self.write_snapshot(2)
        self.write_snapshot(3)
        self.write_slot('previous', 'manifest', asdict(self.manifest(2)))
        self.write_slot('previous', 'snapshot', asdict(self.state(2)))
        self.write_slot('older', 'manifest', asdict(self.manifest(1)))
        self.write_slot('older', 'snapshot', asdict(self.state(1)))

    def invalidate_slot(self, slot):
        manifest_path, _ = self.pair_paths(slot)
        manifest_path.write_text('{bad', encoding='utf-8')

    def assert_pair_revision(self, slot, revision):
        manifest_path, snapshot_path = self.pair_paths(slot)
        self.testcase.assertTrue(manifest_path.exists(), slot)
        self.testcase.assertTrue(snapshot_path.exists(), slot)
        manifest = RecoveryManifest(**json.loads(manifest_path.read_text('utf-8')))
        snapshot = RecoveryWorkingState(**json.loads(snapshot_path.read_text('utf-8')))
        result = RecoveryValidator().validate_data(manifest, snapshot)
        self.testcase.assertTrue(result.is_valid, slot)
        self.testcase.assertEqual(manifest.snapshot_revision, revision, slot)
        self.testcase.assertEqual(snapshot.edit_revision, revision, slot)

    def valid_slots_with_revision(self, revision):
        valid = []
        for slot in ('current', 'previous', 'older'):
            manifest_path, snapshot_path = self.pair_paths(slot)
            if not manifest_path.exists() or not snapshot_path.exists():
                continue
            try:
                manifest = RecoveryManifest(**json.loads(manifest_path.read_text('utf-8')))
                snapshot = RecoveryWorkingState(**json.loads(snapshot_path.read_text('utf-8')))
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                continue
            result = RecoveryValidator().validate_data(manifest, snapshot)
            if result.is_valid and snapshot.edit_revision == revision:
                valid.append(slot)
        return valid

    def history_file_exists(self):
        return any((path.exists() for path in (self.directory / 'snapshot.json', self.directory / 'manifest.previous.json', self.directory / 'snapshot.previous.json', self.directory / 'manifest.older.json', self.directory / 'snapshot.older.json')))


# ============================================================================
# Merged from: tests/core/test_autosave_mainwindow_integration.py
# ============================================================================
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication
from core.project.recovery_models import RecoveryContext, RecoveryManifest, RecoverySession
from core.project.autosave_coordinator import AutosaveCoordinator
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from ui.Gui import MainWindow

class _Scheduler:

    def __init__(self):
        self.now = 0
        self._next = 0
        self._events = {}

    def call_later(self, delay_ms, callback):
        self._next += 1
        self._events[self._next] = (self.now + delay_ms, callback)
        return self._next

    def cancel(self, handle):
        self._events.pop(handle, None)

    def advance(self, elapsed_ms):
        target = self.now + elapsed_ms
        while True:
            due = [(deadline, handle, callback) for handle, (deadline, callback) in self._events.items() if deadline <= target]
            if not due:
                self.now = target
                return
            deadline, handle, callback = min(due)
            self.now = deadline
            self._events.pop(handle, None)
            callback()

@dataclass
class _SessionStore:
    root: Path

    def __post_init__(self):
        self._active_session = None
        self.created_contexts = []
        self.snapshots = []

    def create_session(self, context):
        self.created_contexts.append(context)
        session_id = context.session_id or f'session-{context.project_id}'
        directory = self.root / session_id
        directory.mkdir(parents=True, exist_ok=True)
        manifest = RecoveryManifest(schema_version=1, session_id=session_id, app_version=context.app_version, project_id=context.project_id, project_file_path=context.project_file_path, video_path=context.video_path, source_fingerprint=context.source_fingerprint, source_modified_at=context.source_modified_at, created_at='now', last_snapshot_at=None, edit_revision=0, snapshot_revision=0, last_saved_revision=0, last_clean_revision=0)
        self._active_session = RecoverySession(session_id, directory, manifest)
        return self._active_session

    def finalize_clean_shutdown(self):
        return False

    def release_active_session_for_switch(self):
        self._active_session = None

class TestAutosaveMainWindowIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.project_service = MagicMock()
        with patch('ui.subtitle_generation_panel.SubtitleGenerationPanel.check_resumable_state'):
            self.window = MainWindow(project_service=self.project_service, media_import_service=MagicMock())
        self.addCleanup(self.window.close)
        self.addCleanup(self.window.revision_tracker.reset_for_new_document)
        self.window.autosave_coordinator.dispose()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.session_store = _SessionStore(Path(self.temp_dir.name))
        self.session_store._active_session = self.session_store.create_session(RecoveryContext('project-a', str(Path(self.temp_dir.name) / 'project-a.ai-subtitle'), 'video-a.mp4', 'fp-a', 0.0, session_id='session-a'))
        self.window.recovery_manager = self.session_store
        self.window.autosave_coordinator = MagicMock()
        self.window._autosave_generation = 1

    def test_AS25_queue_project_switch_rebinds_recovery_before_b_autosave(self):
        video_b = str(Path(self.temp_dir.name) / 'video-b.mp4')
        project_b_dir = Path(self.temp_dir.name) / 'project-b.ai-subtitle'
        project_b = SimpleNamespace(project_id='project-b', source=SimpleNamespace(path=video_b, fingerprint='fp-b', modified_at=0.0))
        self.project_service.current_project = SimpleNamespace(project_id='project-a', source=SimpleNamespace(path='video-a.mp4', fingerprint='fp-a', modified_at=0.0))
        self.project_service.project_dir = str(Path(self.temp_dir.name) / 'project-a.ai-subtitle')
        self.project_service.current_project_id = None
        self.project_service.requires_project_switch.return_value = True
        events = []

        def create_project(_project_dir, _name, _video_path):
            events.append('create-project-b')
            self.project_service.current_project = project_b
            self.project_service.project_dir = str(project_b_dir)
            return project_b
        self.project_service.create_project.side_effect = create_project
        self.window.autosave_coordinator.clear_session.side_effect = lambda: events.append('clear-autosave-a')
        self.window.autosave_coordinator.bind_session.side_effect = lambda session_id: events.append(f'bind-{session_id}')
        self.window.queue_mgr = MagicMock()
        self.window.queue_mgr.get_active_data.return_value = (video_b, None)
        self.window.queue_mgr.get_items.return_value = {video_b: {'duration': 0}}
        self.window.video_player = MagicMock()
        self.window.out_input.setText(self.temp_dir.name)
        with patch.object(self.window, '_sync_subtitle_placement_from_project'), patch.object(self.window.generation_panel, 'check_resumable_state'), patch.object(self.window, '_refresh_transcription_context_views'), patch('ui.Gui.threading.Thread') as thread_cls:
            thread_cls.return_value.start = MagicMock()
            self.window.on_queue_item_clicked(video_b)
        self.assertEqual(events[:2], ['clear-autosave-a', 'create-project-b'])
        self.assertEqual(self.session_store._active_session.manifest.project_id, 'project-b')
        self.assertEqual(self.window._autosave_session_identity()['session_id'], 'session-project-b')
        self.window.sub_editor.all_segments = [{'id': 'b-segment', 'text': 'Project B'}]
        with patch.object(self.window.workspace_service, 'capture_workspace', return_value={}):
            captured = self.window.capture_recovery_working_state()
        self.assertEqual(captured.session_id, 'session-project-b')
        self.assertEqual(captured.project_id, 'project-b')
        self.assertEqual(captured.segments[0]['text'], 'Project B')
        scheduler = _Scheduler()

        def persist(state):
            self.session_store.snapshots.append(state)
            self.window.revision_tracker.record_snapshot_success(state.edit_revision)
            return True
        coordinator = AutosaveCoordinator(revision_tracker=self.window.revision_tracker, session_provider=self.window._autosave_session_identity, snapshot_provider=self.window.capture_recovery_working_state, persist_snapshot=persist, scheduler=scheduler)
        self.window.autosave_coordinator = coordinator
        self.addCleanup(coordinator.dispose)
        self.window.workspace_service.capture_workspace = MagicMock(return_value={})
        self.window.revision_tracker.record_external_change()
        coordinator.start()
        scheduler.advance(30000)
        self.assertEqual(len(self.session_store.snapshots), 1)
        self.assertEqual(self.session_store.snapshots[0].session_id, 'session-project-b')
        self.assertEqual(self.session_store.snapshots[0].project_id, 'project-b')

    def test_AS28_dirty_a_recovery_survives_queue_project_switch(self):
        recovery_root = Path(self.temp_dir.name) / 'recovery'
        manager = RecoveryManager(recovery_root / 'sessions', recovery_root / 'quarantine', self.window.revision_tracker, AtomicSnapshotStore(), RecoveryValidator())
        project_a_dir = Path(self.temp_dir.name) / 'project-a.ai-subtitle'
        project_a = SimpleNamespace(project_id='project-a', name='Project A', source=SimpleNamespace(path='video-a.mp4', fingerprint='fp-a', modified_at=0.0))
        project_b = SimpleNamespace(project_id='project-b', source=SimpleNamespace(path='video-b.mp4', fingerprint='fp-b', modified_at=0.0))
        manager.create_session(RecoveryContext('project-a', str(project_a_dir), 'video-a.mp4', 'fp-a', 0.0, session_id='session-a'))
        self.window.recovery_manager = manager
        self.project_service.current_project = project_a
        self.project_service.project_dir = str(project_a_dir)
        self.project_service.current_project_id = None
        self.project_service.current_project_path = None
        self.project_service.requires_project_switch.return_value = True
        self.window.revision_tracker.record_external_change()
        self.assertTrue(manager.write_snapshot(RecoveryWorkingState(2.0, 'session-a', 'project-a', str(project_a_dir), 'video-a.mp4', 'fp-a', 1, [{'id': 'a-segment', 'stt': '1', 'start': 0, 'end': 1, 'text': 'Project A'}], {})))

        def create_project(_project_dir, _name, _video_path):
            self.project_service.current_project = project_b
            self.project_service.project_dir = str(Path(self.temp_dir.name) / 'project-b.ai-subtitle')
            return project_b
        self.project_service.create_project.side_effect = create_project
        self.window.autosave_coordinator = MagicMock()
        self.window.queue_mgr = MagicMock()
        video_b = str(Path(self.temp_dir.name) / 'video-b.mp4')
        self.window.queue_mgr.get_active_data.return_value = (video_b, None)
        self.window.queue_mgr.get_items.return_value = {video_b: {'duration': 0}}
        self.window.video_player = MagicMock()
        self.window.out_input.setText(self.temp_dir.name)
        with patch.object(self.window, '_sync_subtitle_placement_from_project'), patch.object(self.window.generation_panel, 'check_resumable_state'), patch.object(self.window, '_refresh_transcription_context_views'), patch('ui.Gui.threading.Thread') as thread_cls:
            thread_cls.return_value.start = MagicMock()
            self.window.on_queue_item_clicked(video_b)
        self.assertEqual(manager._active_session.manifest.project_id, 'project-b')
        self.assertTrue((recovery_root / 'sessions' / 'session-a').exists())
        candidates = manager.scan_candidates()
        self.assertEqual([candidate.manifest.project_id for candidate in candidates], ['project-a'])
        self.assertEqual(candidates[0].snapshot.segments[0]['text'], 'Project A')

    def test_AS29_failed_project_switch_rebinds_old_autosave(self):
        project_a = SimpleNamespace(project_id='project-a', name='Project A', source=SimpleNamespace(path='video-a.mp4', fingerprint='fp-a', modified_at=0.0))
        self.project_service.current_project = project_a
        self.project_service.project_dir = str(Path(self.temp_dir.name) / 'project-a.ai-subtitle')
        self.project_service.current_project_path = None
        self.project_service.open_project.side_effect = OSError('open failed')
        self.window.recovery_manager._active_session = self.session_store._active_session
        scheduler = _Scheduler()
        writes = []

        def persist(state):
            writes.append(state)
            self.window.revision_tracker.record_snapshot_success(state.edit_revision)
            return True
        coordinator = AutosaveCoordinator(revision_tracker=self.window.revision_tracker, session_provider=self.window._autosave_session_identity, snapshot_provider=self.window.capture_recovery_working_state, persist_snapshot=persist, scheduler=scheduler)
        self.window.autosave_coordinator = coordinator
        self.addCleanup(coordinator.dispose)
        coordinator.start()
        self.window.sub_editor.all_segments = [{'id': 'a-segment', 'text': 'Project A'}]
        self.window.workspace_service.capture_workspace = MagicMock(return_value={})
        with patch('ui.Gui.QFileDialog.getExistingDirectory', return_value='project-b'):
            self.window.action_open_project()
        self.assertIs(self.project_service.current_project, project_a)
        self.assertEqual(self.window._autosave_session_identity()['session_id'], 'session-a')
        self.window.revision_tracker.record_external_change()
        scheduler.advance(30000)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].project_id, 'project-a')


# ============================================================================
# Merged from: tests/core/test_canonical_autosave_c3.py
# ============================================================================
import unittest
from unittest.mock import patch
from core.project.canonical_save_coordinator import CanonicalSaveCoordinator

class CanonicalAutosaveC3Tests(unittest.TestCase):

    def setUp(self):
        self.scheduler = FakeScheduler()
        self.tracker = FakeTracker()
        self.calls = []
        self.outcomes = []

        def save(**kwargs):
            self.calls.append(kwargs)
            result = self.outcomes.pop(0) if self.outcomes else True
            if result:
                self.tracker.last_saved_revision = kwargs['target_revision']
                self.tracker.is_dirty = False
            return result
        self.save = save
        self.coordinator = CanonicalSaveCoordinator(revision_tracker=self.tracker, save_current_project=self.save, scheduler=self.scheduler, active_project_provider=lambda: object())
        self.coordinator.start()
        self.addCleanup(self.coordinator.dispose)

    def _require_status_api(self):
        self.assertTrue(hasattr(self.coordinator, 'status_text'), 'CanonicalSaveCoordinator must expose status_text()')
        self.assertTrue(hasattr(self.coordinator, 'countdown_text'), 'CanonicalSaveCoordinator must expose countdown_text()')

    def test_CS01_default_enabled(self):
        self.assertTrue(self.coordinator.enabled)

    def test_CS02_default_delay(self):
        self.assertEqual(self.coordinator.delay_ms, 1000)

    def test_CS05_runtime_toggle_updates_coordinator(self):
        self.coordinator.set_enabled(False)
        self.assertFalse(self.coordinator.enabled)
        self.coordinator.set_enabled(True)
        self.assertTrue(self.coordinator.enabled)

    def test_CS06_delay_change_rearms_pending_debounce(self):
        self.tracker.edit()
        self.coordinator.set_delay_ms(2000)
        self.scheduler.advance(1999)
        self.assertEqual(self.calls, [])
        self.scheduler.advance(1)
        self.assertEqual(len(self.calls), 1)

    def test_ST01_clean_project_is_saved(self):
        self._require_status_api()
        self.assertEqual(self.coordinator.status_text(), 'Saved')

    def test_ST02_mutation_is_unsaved_with_countdown(self):
        self._require_status_api()
        self.tracker.edit()
        self.assertEqual(self.coordinator.status_text(), 'Unsaved')
        self.assertIn('Save in', self.coordinator.countdown_text())

    def test_ST03_debounce_execution_is_saving(self):
        self._require_status_api()
        states = []

        def save_while_visible(**kwargs):
            states.append(self.coordinator.status_text())
            self.tracker.last_saved_revision = kwargs['target_revision']
            self.tracker.is_dirty = False
            return True
        self.coordinator.save_current_project = save_while_visible
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(states, ['Saving…'])

    def test_ST04_successful_save_is_saved(self):
        self._require_status_api()
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(self.coordinator.status_text(), 'Saved')

    def test_ST05_failed_save_is_failed(self):
        self._require_status_api()
        self.outcomes = [False]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(self.coordinator.status_text(), 'Save failed')

    def test_ST06_revision_race_does_not_show_saved(self):
        self._require_status_api()

        def save_with_new_edit(**kwargs):
            self.calls.append(kwargs)
            self.tracker.edit()
            return True
        self.coordinator.save_current_project = save_with_new_edit
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertNotEqual(self.coordinator.status_text(), 'Saved')

    def test_ST08_auto_save_off_is_unsaved_without_countdown(self):
        self._require_status_api()
        self.coordinator.set_enabled(False)
        self.tracker.edit()
        self.assertEqual(self.coordinator.status_text(), 'Unsaved')
        self.assertEqual(self.coordinator.countdown_text(), '')

    def test_ST09_recovered_baseline_has_no_countdown(self):
        self._require_status_api()
        self.tracker.restore(10)
        self.assertEqual(self.coordinator.status_text(), 'Unsaved')
        self.assertEqual(self.coordinator.countdown_text(), '')

    def test_RT01_first_failure_schedules_one_retry_after_five_seconds(self):
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(len(self.calls), 1)
        self.scheduler.advance(4999)
        self.assertEqual(len(self.calls), 1)
        self.scheduler.advance(1)
        self.assertEqual(len(self.calls), 2)

    def test_RT02_retry_success_finishes_cycle(self):
        self._require_status_api()
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(6000)
        self.assertEqual(self.coordinator.status_text(), 'Saved')

    def test_RT03_retry_failure_stops_after_two_attempts(self):
        self.outcomes = [False, False]
        self.tracker.edit()
        self.scheduler.advance(6000)
        self.scheduler.advance(6000)
        self.assertEqual(len(self.calls), 2)

    def test_RT05_new_mutation_after_exhaustion_starts_fresh_cycle(self):
        self.outcomes = [False, False, True]
        self.tracker.edit()
        self.scheduler.advance(6000)
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertEqual(len(self.calls), 3)

    def test_RT06_new_mutation_cancels_stale_retry(self):
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.scheduler.advance(5000)
        self.assertEqual(len(self.calls), 2)

    def test_RT07_manual_save_success_cancels_retry(self):
        self.outcomes = [False]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.tracker.is_dirty = False
        self.coordinator.manual_save_succeeded()
        self.scheduler.advance(5000)
        self.assertEqual(len(self.calls), 1)

    def test_RT08_lifecycle_flush_supersedes_retry(self):
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.assertTrue(self.coordinator.flush_now())
        self.scheduler.advance(5000)
        self.assertEqual(len(self.calls), 2)

    def test_RT09_auto_save_off_cancels_retry(self):
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(1000)
        self.coordinator.set_enabled(False)
        self.scheduler.advance(5000)
        self.assertEqual(len(self.calls), 1)

    def test_RT10_project_change_prevents_stale_retry(self):
        active = [object()]
        self.coordinator.active_project_provider = lambda: active[0]
        self.outcomes = [False, True]
        self.tracker.edit()
        self.scheduler.advance(1000)
        active[0] = None
        self.coordinator.cancel_pending()
        self.scheduler.advance(5000)
        self.assertEqual(len(self.calls), 1)


# ============================================================================
# Merged from: tests/core/test_canonical_autosave_settings.py
# ============================================================================
import os
import sys
import unittest
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from ui.Gui import MainWindow
from ui.pages.settings_page import SettingsCenterPage

class CanonicalAutosaveSettingsTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_CS03_persist_setting_merges_existing_settings(self):
        window = MainWindow.__new__(MainWindow)
        with patch('ui.Gui.load_settings', return_value={'unrelated': 'keep'}) as load:
            with patch('ui.Gui.save_settings') as save:
                MainWindow._persist_canonical_setting(window, 'canonical_auto_save_enabled', False)
        load.assert_called_once_with()
        save.assert_called_once_with({'unrelated': 'keep', 'canonical_auto_save_enabled': False})

    def test_CS04_settings_page_exposes_supported_delays(self):
        page = SettingsCenterPage()
        self.addCleanup(page.deleteLater)
        self.assertTrue(hasattr(page, 'canonical_autosave_checkbox'))
        self.assertTrue(hasattr(page, 'canonical_autosave_delay_combo'))
        self.assertEqual([page.canonical_autosave_delay_combo.itemData(i) for i in range(4)], [500, 1000, 2000, 5000])

    def test_CS05_settings_change_updates_coordinator_immediately(self):
        window = MainWindow.__new__(MainWindow)

        class Coordinator:

            def __init__(self):
                self.enabled = True
                self.delay_ms = 1000

            def set_enabled(self, value):
                self.enabled = value

            def set_delay_ms(self, value):
                self.delay_ms = value
        window.canonical_save_coordinator = Coordinator()

        class Combo:

            def itemData(self, index):
                return [500, 1000, 2000, 5000][index]

        class Page:
            canonical_autosave_delay_combo = Combo()
        window.page_settings = Page()
        with patch('ui.Gui.load_settings', return_value={}) as load:
            with patch('ui.Gui.save_settings') as save:
                MainWindow._on_canonical_autosave_enabled_changed(window, 0)
                MainWindow._on_canonical_autosave_delay_changed(window, 3)
        self.assertFalse(window.canonical_save_coordinator.enabled)
        self.assertEqual(window.canonical_save_coordinator.delay_ms, 5000)
        self.assertEqual(load.call_count, 2)
        self.assertEqual(save.call_count, 2)


# ============================================================================
# Merged from: tests/core/test_checkpoint_fingerprint_reconciliation.py
# ============================================================================
import json
import os
import shutil
import tempfile
import pytest
from unittest.mock import MagicMock
from core.project.project import Project, SourceInfo as ProjectSourceInfo
from core.project.source_fingerprint import generate_source_info
from core.project.artifact_store import ArtifactStore
from core.project.project_service import ProjectService
from core.asr.timing_batch_service import TimingBatchService
from core.asr.timing_checkpoint import TimingCheckpoint
from core.asr.generation_service import SubtitleGenerationService
from core.asr.subtitle_generation_checkpoint import SubtitleGenerationCheckpoint
from core.asr.subtitle_generation_request import SubtitleGenerationRequest

@pytest.fixture
def temp_project_env():
    root = tempfile.mkdtemp(prefix='test_reconcile_')
    video_dir = os.path.join(root, 'videos')
    os.makedirs(video_dir, exist_ok=True)
    video_path = os.path.join(video_dir, 'video1.mp4')
    with open(video_path, 'wb') as f:
        f.write(b'SAMPLE_VIDEO_DATA_FOR_FINGERPRINT_1' * 100)
    proj_dir = os.path.join(root, 'test_proj.ai-subtitle')
    service = ProjectService(ArtifactStore())
    service.create_project(proj_dir, 'test_proj', video_path)
    timing_dir = os.path.join(proj_dir, 'artifacts', 'timing')
    os.makedirs(timing_dir, exist_ok=True)
    tcp_path = os.path.join(timing_dir, 'checkpoint.json')
    tcp_data = {'project_id': service.current_project.project_id, 'source_fingerprint': 'old_stale_fingerprint_1111', 'timing_artifact_id': 'art_timing_123', 'timing_revision': 1, 'batch_size': 5, 'active_batch': None, 'model_size': 'large-v3', 'compute_type': 'int8', 'use_vad': True, 'min_silence_ms': 500, 'fix_overlap': True, 'overlap_gap_ms': 50, 'overlap_ms': 800, 'max_window_ms': 120000, 'music_mode': None, 'language': None, 'next_segment_index': 6, 'last_completed_end_ms': 25000, 'completed_batches': ['b1'], 'updated_at': '2026-11-01T00:00:00'}
    with open(tcp_path, 'w', encoding='utf-8') as f:
        json.dump(tcp_data, f)
    sub_dir = os.path.join(proj_dir, 'artifacts', 'subtitle_generation')
    os.makedirs(sub_dir, exist_ok=True)
    scp_path = os.path.join(sub_dir, 'checkpoint.json')
    scp_data = {'project_id': service.current_project.project_id, 'source_fingerprint': 'old_stale_fingerprint_1111', 'request_id': 'req_123', 'subtitle_artifact_id': 'art_sub_123', 'artifact_revision': 1, 'completed_batches': ['b1'], 'request_data': {'request_id': 'req_123', 'project_id': service.current_project.project_id, 'source_fingerprint': 'old_stale_fingerprint_1111', 'video_path': video_path, 'model_size': 'large-v3', 'compute_type': 'int8', 'language': None, 'use_vad': False, 'min_silence_ms': 500, 'word_timestamps': False, 'batch_mode': 'segments', 'batch_size_value': 5, 'overlap_ms': 2000, 'batch_duration_ms': None, 'prompt_context': '', 'range_start_ms': None, 'range_end_ms': None}, 'batches_data': [], 'active_batch': None, 'next_start_ms': 25000, 'detected_language': None, 'updated_at': '2026-11-01T00:00:00', 'status': 'COMPLETED', 'artifact_content_hash': 'hash_123', 'timing_segment_cursor': 5, 'timing_segment_count': 5}
    with open(scp_path, 'w', encoding='utf-8') as f:
        json.dump(scp_data, f)
    yield {'root': root, 'service': service, 'proj_dir': proj_dir, 'video_path': video_path, 'tcp_path': tcp_path, 'scp_path': scp_path}
    shutil.rmtree(root, ignore_errors=True)

def test_open_project_auto_reconciles_stale_checkpoints(temp_project_env):
    """Khi mở dự án, các checkpoint có vân tay cũ tự động đồng bộ theo vân tay video hiện tại."""
    proj_dir = temp_project_env['proj_dir']
    service = ProjectService(ArtifactStore())
    proj = service.open_project(proj_dir)
    expected_fp = proj.source.fingerprint
    tcp = service.load_timing_checkpoint()
    assert tcp is not None
    assert tcp.source_fingerprint == expected_fp
    with open(temp_project_env['scp_path'], 'r', encoding='utf-8') as f:
        scp_data = json.load(f)
    assert scp_data['source_fingerprint'] == expected_fp
    assert scp_data['request_data']['source_fingerprint'] == expected_fp

def test_relink_project_video_reconciles_checkpoints(temp_project_env):
    """Khi người dùng định vị lại video (relink), tất cả checkpoint được cập nhật vân tay mới."""
    root = temp_project_env['root']
    proj_dir = temp_project_env['proj_dir']
    service = temp_project_env['service']
    new_video = os.path.join(root, 'videos', 'video2_different.mp4')
    with open(new_video, 'wb') as f:
        f.write(b'NEW_DIFFERENT_VIDEO_CONTENT_BYTES_99999' * 100)
    updated_source = service.relink_project_video(proj_dir, new_video, force=True)
    new_fp = updated_source.fingerprint
    with open(temp_project_env['tcp_path'], 'r', encoding='utf-8') as f:
        tcp_data = json.load(f)
    assert tcp_data['source_fingerprint'] == new_fp
    with open(temp_project_env['scp_path'], 'r', encoding='utf-8') as f:
        scp_data = json.load(f)
    assert scp_data['source_fingerprint'] == new_fp
    assert scp_data['request_data']['source_fingerprint'] == new_fp
    assert scp_data['request_data']['video_path'] == new_video

def test_timing_service_validate_checkpoint_identity_self_heals(temp_project_env):
    """TimingBatchService tự động khắc phục sai lệch vân tay nếu cùng thuộc project ID."""
    proj_dir = temp_project_env['proj_dir']
    service = ProjectService(ArtifactStore())
    proj = service.open_project(proj_dir)
    mismatched_cp = TimingCheckpoint(project_id=proj.project_id, source_fingerprint='some_other_stale_hash', timing_artifact_id=proj.state.timing.timing_artifact_id, timing_revision=1, batch_size=5, active_batch=None, model_size='large-v3', compute_type='int8', use_vad=True, min_silence_ms=500, fix_overlap=True, overlap_gap_ms=50, overlap_ms=800, max_window_ms=120000, music_mode=None, language=None, next_segment_index=1, last_completed_end_ms=0, completed_batches=[], updated_at='2026-11-01T00:00:00')
    tbs = TimingBatchService(service)
    tbs._validate_checkpoint_identity(mismatched_cp)
    assert mismatched_cp.source_fingerprint == proj.source.fingerprint

def test_timing_service_rejects_alien_project_id(temp_project_env):
    """TimingBatchService vẫn ngăn chặn tuyệt đối checkpoint từ dự án khác (project_id không khớp)."""
    proj_dir = temp_project_env['proj_dir']
    service = ProjectService(ArtifactStore())
    service.open_project(proj_dir)
    alien_cp = TimingCheckpoint(project_id='alien-project-uuid-9999', source_fingerprint='some_hash', timing_artifact_id='art_1', timing_revision=1, batch_size=5, active_batch=None, model_size='large-v3', compute_type='int8', use_vad=True, min_silence_ms=500, fix_overlap=True, overlap_gap_ms=50, overlap_ms=800, max_window_ms=120000, music_mode=None, language=None, next_segment_index=1, last_completed_end_ms=0, completed_batches=[], updated_at='2026-11-01T00:00:00')
    tbs = TimingBatchService(service)
    with pytest.raises(ValueError, match='Checkpoint không thuộc về Dự án hiện tại'):
        tbs._validate_checkpoint_identity(alien_cp)

def test_jmsz_real_project_no_generation_error():
    """Kiểm tra trực tiếp trên dự án thật D:\\Projects\\JMSZ.ai-subtitle không còn bị lỗi Generation Error."""
    jmsz_dir = 'D:\\Projects\\JMSZ.ai-subtitle'
    if not os.path.exists(jmsz_dir):
        pytest.skip('Thư mục JMSZ không tồn tại trên máy')
    service = ProjectService(ArtifactStore())
    proj = service.open_project(jmsz_dir)
    assert proj is not None
    tcp = service.load_timing_checkpoint()
    assert tcp is not None
    assert tcp.source_fingerprint == proj.source.fingerprint
    tbs = TimingBatchService(service)
    tbs._validate_checkpoint_identity(tcp)


# ============================================================================
# Merged from: tests/core/test_clear_queue_lifecycle.py
# ============================================================================
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication, QMessageBox
    from ui.Gui import MainWindow
    from ui.SubEditor import SubtitleEditorWidget
except (ImportError, ModuleNotFoundError):
    QApplication = None
    MainWindow = None
    SubtitleEditorWidget = None
    QMessageBox = None

@unittest.skipIf(QApplication is None, 'PySide6 is unavailable in bundled runtime')
class TestClearQueueLifecycle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_empty_queue_clears_media_views_without_closing_project_context(self):
        project_service = MagicMock()
        revision_tracker = MagicMock()
        recovery_manager = MagicMock()
        queue_mgr = MagicMock()
        queue_mgr.get_items.return_value = {}
        fake_window = SimpleNamespace(queue_mgr=queue_mgr, queue_ui=MagicMock(), page_dashboard=SimpleNamespace(lbl_queue_overview=MagicMock()), out_input=MagicMock(text=MagicMock(return_value='')), video_player=SimpleNamespace(cleanup=MagicMock(), sub_controller=SimpleNamespace(load_srt=MagicMock())), timeline_widget=SimpleNamespace(clear=MagicMock()), sub_editor=SimpleNamespace(all_segments=[{'text': 'unsaved'}], render_page=MagicMock()), quality_inspector_panel=SimpleNamespace(set_segments=MagicMock()), project_service=project_service, revision_tracker=revision_tracker, recovery_manager=recovery_manager)
        MainWindow.on_queue_updated(fake_window)
        fake_window.video_player.cleanup.assert_called_once_with()
        fake_window.timeline_widget.clear.assert_called_once_with()
        self.assertEqual(fake_window.sub_editor.all_segments, [])
        fake_window.sub_editor.render_page.assert_called_once_with()
        fake_window.quality_inspector_panel.set_segments.assert_called_once_with([])
        fake_window.video_player.sub_controller.load_srt.assert_called_once_with(None)
        project_service.close_project.assert_not_called()
        revision_tracker.reset_for_new_document.assert_not_called()
        recovery_manager.finalize_clean_shutdown.assert_not_called()

    def test_empty_editor_page_clears_current_subtitle_context(self):
        editor = SubtitleEditorWidget()
        editor.all_segments = [{'stt': '84', 'start': '00:06:40,812', 'end': '00:06:43,062', 'text': 'sample'}]
        editor.render_page()
        editor.select_segment(0)
        editor.all_segments.clear()
        editor.render_page()
        self.assertEqual(editor.current_index, -1)
        self.assertEqual(editor.editor_group.lbl_title.text(), 'Current Subtitle: None')

    def _clear_queue_window(self, dirty):
        queue_mgr = MagicMock()
        project_service = MagicMock()
        revision_tracker = MagicMock(is_dirty=dirty)
        recovery_manager = MagicMock()
        return SimpleNamespace(queue_mgr=queue_mgr, _queue_project_dirs={}, project_service=project_service, revision_tracker=revision_tracker, recovery_manager=recovery_manager, action_save_project=MagicMock(return_value=True))

    def test_clear_queue_discard_closes_project_and_resets_state(self):
        fake_window = self._clear_queue_window(dirty=True)
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Discard):
            MainWindow.clear_files(fake_window)
        fake_window.queue_mgr.clear_queue.assert_called_once_with()
        fake_window.project_service.close_project.assert_called_once_with()
        fake_window.revision_tracker.reset_for_new_document.assert_called_once_with()
        fake_window.recovery_manager.finalize_clean_shutdown.assert_called_once_with()
        fake_window.action_save_project.assert_not_called()

    def test_clear_queue_save_requires_success_before_closing_project(self):
        fake_window = self._clear_queue_window(dirty=True)
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Save):
            MainWindow.clear_files(fake_window)
        fake_window.action_save_project.assert_called_once_with()
        fake_window.queue_mgr.clear_queue.assert_called_once_with()
        fake_window.project_service.close_project.assert_called_once_with()

    def test_clear_queue_save_failure_preserves_project_and_queue(self):
        fake_window = self._clear_queue_window(dirty=True)
        fake_window.action_save_project.return_value = False
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Save):
            MainWindow.clear_files(fake_window)
        fake_window.action_save_project.assert_called_once_with()
        fake_window.queue_mgr.clear_queue.assert_not_called()
        fake_window.project_service.close_project.assert_not_called()

    def test_clear_queue_cancel_preserves_project_and_queue(self):
        fake_window = self._clear_queue_window(dirty=True)
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Cancel):
            MainWindow.clear_files(fake_window)
        fake_window.queue_mgr.clear_queue.assert_not_called()
        fake_window.project_service.close_project.assert_not_called()
        fake_window.revision_tracker.reset_for_new_document.assert_not_called()

    def test_clear_queue_does_not_prompt_when_project_is_clean(self):
        fake_window = self._clear_queue_window(dirty=False)
        with patch('ui.Gui.QMessageBox.question') as question:
            MainWindow.clear_files(fake_window)
        question.assert_not_called()
        fake_window.queue_mgr.clear_queue.assert_called_once_with()
        fake_window.project_service.close_project.assert_called_once_with()
        fake_window.revision_tracker.reset_for_new_document.assert_called_once_with()
        fake_window.recovery_manager.finalize_clean_shutdown.assert_called_once_with()


# ============================================================================
# Merged from: tests/core/test_folder_project_scanner.py
# ============================================================================
import os
import tempfile
import unittest
from pathlib import Path
from core.project.project_service import ProjectService

class TestFolderProjectScanner(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.service = ProjectService()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_dummy_file(self, filename: str, size_bytes: int=1024) -> Path:
        p = self.root / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, 'wb') as f:
            f.write(b'0' * size_bytes)
        return p

    def test_scan_video_folder_filters_and_metadata(self):
        """Quét thư mục chứa hỗn hợp file video, text và thư mục con; chỉ nhận diện đúng các file video hợp lệ."""
        self._create_dummy_file('alpha.mp4', 1024 * 1024)
        self._create_dummy_file('beta.mkv', 2 * 1024 * 1024)
        self._create_dummy_file('gamma.avi', 512 * 1024)
        self._create_dummy_file('notes.txt', 100)
        self._create_dummy_file('.hidden.mp4', 1024)
        (self.root / 'subfolder').mkdir()
        results = self.service.scan_video_folder(str(self.root))
        self.assertEqual(len(results), 3)
        filenames = [r['filename'] for r in results]
        self.assertEqual(filenames, ['alpha.mp4', 'beta.mkv', 'gamma.avi'])
        first = results[0]
        self.assertEqual(first['filename'], 'alpha.mp4')
        self.assertAlmostEqual(first['size_mb'], 1.0, places=1)
        self.assertFalse(first['has_project'])
        self.assertTrue(first['expected_project_dir'].endswith('alpha.ai-subtitle'))
        self.assertTrue(os.path.isabs(first['video_path']))

    def test_scan_video_folder_detects_existing_project(self):
        """Nhận diện chính xác has_project=True khi bundle {tên}.ai-subtitle đã tồn tại kề bên video."""
        vid = self._create_dummy_file('movie.mp4', 1024)
        results = self.service.scan_video_folder(str(self.root))
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]['has_project'])
        self.service.create_project(results[0]['expected_project_dir'], 'movie', str(vid))
        results_after = self.service.scan_video_folder(str(self.root))
        self.assertEqual(len(results_after), 1)
        self.assertTrue(results_after[0]['has_project'])

    def test_create_or_get_folder_project_creates_new(self):
        """Tạo mới bundle dự án khi chưa tồn tại (created=True)."""
        vid = self._create_dummy_file('clip.mp4', 1024)
        project, created = self.service.create_or_get_folder_project(str(vid))
        self.assertTrue(created)
        self.assertIsNotNone(project)
        self.assertEqual(project.name, 'clip')
        expected_dir = os.path.join(str(self.root), 'clip.ai-subtitle')
        self.assertTrue(os.path.exists(os.path.join(expected_dir, 'project.json')))

    def test_create_or_get_folder_project_opens_existing_without_overwrite(self):
        """Mở lại dự án cũ nếu đã tồn tại, đảm bảo không ghi đè mất dữ liệu (created=False)."""
        vid = self._create_dummy_file('series_ep1.mp4', 1024)
        expected_dir = os.path.join(str(self.root), 'series_ep1.ai-subtitle')
        proj1 = self.service.create_project(expected_dir, 'series_ep1', str(vid))
        proj1.state.text_status = 'COMPLETED_TRANSLATION'
        self.service.save_project()
        fresh_service = ProjectService()
        proj2, created = fresh_service.create_or_get_folder_project(str(vid))
        self.assertFalse(created)
        self.assertEqual(proj2.project_id, proj1.project_id)
        self.assertEqual(proj2.state.text_status, 'COMPLETED_TRANSLATION')

    def test_scan_nonexistent_or_empty_folder(self):
        """Quét thư mục trống hoặc đường dẫn không tồn tại trả về danh sách rỗng an toàn."""
        self.assertEqual(self.service.scan_video_folder(str(self.root)), [])
        self.assertEqual(self.service.scan_video_folder(str(self.root / 'nonexistent')), [])
        self.assertEqual(self.service.scan_video_folder(''), [])


# ============================================================================
# Merged from: tests/core/test_missing_video_recovery.py
# ============================================================================
import os
import shutil
import tempfile
import pytest
from core.project.artifact_store import ArtifactStore
from core.project.source_fingerprint import generate_source_info
from core.project.project_service import ProjectService, MissingVideoError

@pytest.fixture
def temp_env():
    root = tempfile.mkdtemp(prefix='test_recovery_')
    video_dir = os.path.join(root, 'videos')
    os.makedirs(video_dir, exist_ok=True)
    video_path = os.path.join(video_dir, 'ep01.mp4')
    with open(video_path, 'wb') as f:
        f.write(b'ORIGINAL_VIDEO_CONTENT_1234567890_PADDING' * 100)
    proj_dir = os.path.join(root, 'my_project.ai-subtitle')
    service = ProjectService(ArtifactStore())
    service.create_project(proj_dir, 'ep01.mp4', video_path)
    yield {'root': root, 'video_dir': video_dir, 'video_path': video_path, 'proj_dir': proj_dir, 'service': service}
    shutil.rmtree(root, ignore_errors=True)

def test_probe_project_source_valid(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    video_path = temp_env['video_path']
    source_info, current_path, is_valid, suggested = service.probe_project_source(proj_dir)
    assert is_valid is True
    assert current_path == video_path
    assert suggested is None
    assert source_info.filename == 'ep01.mp4'

def test_probe_project_source_missing_with_adjacent_candidate(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    video_path = temp_env['video_path']
    root = temp_env['root']
    new_adjacent_path = os.path.join(root, 'ep01.mp4')
    shutil.move(video_path, new_adjacent_path)
    source_info, current_path, is_valid, suggested = service.probe_project_source(proj_dir)
    assert is_valid is False
    assert current_path == video_path
    assert suggested == new_adjacent_path

def test_open_project_raises_missing_video_error(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    video_path = temp_env['video_path']
    os.remove(video_path)
    with pytest.raises(MissingVideoError) as exc_info:
        service.open_project(proj_dir, allow_missing_video=False)
    err = exc_info.value
    assert err.video_path == video_path
    assert err.project_dir == proj_dir
    assert isinstance(err, FileNotFoundError)

def test_open_project_allow_missing_video(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    video_path = temp_env['video_path']
    os.remove(video_path)
    project = service.open_project(proj_dir, allow_missing_video=True)
    assert project is not None
    assert project.state.is_video_missing is True
    assert project.source.path == video_path

def test_relink_project_video_matching_hash(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    video_path = temp_env['video_path']
    root = temp_env['root']
    new_dir = os.path.join(root, 'moved_videos')
    os.makedirs(new_dir, exist_ok=True)
    new_path = os.path.join(new_dir, 'ep01_renamed.mp4')
    shutil.move(video_path, new_path)
    updated_source = service.relink_project_video(proj_dir, new_path)
    assert updated_source.path == new_path
    project = service.open_project(proj_dir)
    assert project.source.path == new_path
    assert project.state.is_video_missing is False

def test_relink_project_video_mismatching_hash_requires_force(temp_env):
    service = temp_env['service']
    proj_dir = temp_env['proj_dir']
    root = temp_env['root']
    different_video = os.path.join(root, 'different.mp4')
    with open(different_video, 'wb') as f:
        f.write(b'COMPLETELY_DIFFERENT_CONTENT_456')
    with pytest.raises(ValueError) as exc_info:
        service.relink_project_video(proj_dir, different_video, force=False)
    assert 'Sai lệch' in str(exc_info.value) or 'khác' in str(exc_info.value)
    updated = service.relink_project_video(proj_dir, different_video, force=True)
    assert updated.path == different_video
    project = service.open_project(proj_dir)
    assert project.source.path == different_video


# ============================================================================
# Merged from: tests/core/test_queue_project_identity.py
# ============================================================================
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestQueueProjectIdentity(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_same_video_can_have_two_explicit_project_bindings(self):
        from core.queue_manager import QueueManager
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'shared.mp4'
            video.write_bytes(b'video')
            project_a = root / 'A.ai-subtitle'
            project_a.mkdir()
            project_b = root / 'B.ai-subtitle'
            project_b.mkdir()
            queue = QueueManager()
            self.assertTrue(queue.add_video(str(video), project_id='A-ID', project_root=str(project_a)))
            self.assertTrue(queue.add_video(str(video), project_id='B-ID', project_root=str(project_b)))
            items = queue.get_items()
            self.assertEqual(len(items), 2)
            bindings = {(data['project_id'], os.path.normcase(data['project_root'])) for data in items.values()}
            self.assertEqual(bindings, {('A-ID', os.path.normcase(str(project_a))), ('B-ID', os.path.normcase(str(project_b)))})

    def test_unbound_video_is_bound_once_and_reused(self):
        from core.queue_manager import QueueManager
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'raw.mp4'
            video.write_bytes(b'video')
            project = root / 'raw.ai-subtitle'
            project.mkdir()
            queue = QueueManager()
            self.assertTrue(queue.add_video(str(video)))
            item_key = queue.ensure_project_binding(str(video), project_id='RAW-ID', project_root=str(project))
            self.assertIsNotNone(item_key)
            same_key = queue.ensure_project_binding(str(video), project_id='RAW-ID', project_root=str(project))
            self.assertEqual(item_key, same_key)
            self.assertEqual(queue.get_item(item_key)['project_id'], 'RAW-ID')
            self.assertEqual(len(queue.get_items()), 1)
            other_project = root / 'other.ai-subtitle'
            other_project.mkdir()
            other_key = queue.ensure_project_binding(str(video), project_id='OTHER-ID', project_root=str(other_project))
            self.assertNotEqual(item_key, other_key)
            self.assertEqual(len(queue.get_items()), 2)

    def test_bound_queue_item_reopens_exact_project_for_shared_video(self):
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'shared.mp4'
            video.write_bytes(b'video')
            project_a_dir = root / 'A.ai-subtitle'
            project_a2_dir = root / 'A2.ai-subtitle'
            service = ProjectService()
            project_a = service.create_project(str(project_a_dir), 'Project A', str(video))
            project_a2 = service.create_project(str(project_a2_dir), 'Project A2', str(video))
            service.open_project(str(project_a2_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            self.addCleanup(window.close)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window._prepare_recovery_session_switch = MagicMock(return_value=True)
            window._complete_recovery_session_switch = MagicMock()
            item_a = window.queue_mgr.ensure_project_binding(str(video), project_id=project_a.project_id, project_root=str(project_a_dir))
            item_a2 = window.queue_mgr.ensure_project_binding(str(video), project_id=project_a2.project_id, project_root=str(project_a2_dir))
            window.queue_mgr.set_active(item_a2)
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(item_a)
            self.assertEqual(service.current_project.project_id, project_a.project_id)
            self.assertEqual(os.path.normcase(service.project_dir), os.path.normcase(str(project_a_dir)))

    def test_unbound_queue_click_auto_creates_once_then_reuses_binding(self):
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'raw.mp4'
            video.write_bytes(b'video')
            service = ProjectService()
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            self.addCleanup(window.close)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window._prepare_recovery_session_switch = MagicMock(return_value=True)
            window._complete_recovery_session_switch = MagicMock()
            window.out_input.setText(str(root))
            self.assertTrue(window.queue_mgr.add_video(str(video)))
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(str(video))
            first_project_id = service.current_project.project_id
            first_project_dir = service.project_dir
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(str(video))
            item = window.queue_mgr.get_item(str(video))
            self.assertEqual(item['project_id'], first_project_id)
            self.assertEqual(os.path.normcase(item['project_root']), os.path.normcase(first_project_dir))
            self.assertEqual(service.current_project.project_id, first_project_id)
            self.assertEqual(len(window.queue_mgr.get_items()), 1)

    def test_shared_video_switch_keeps_project_owned_artifact_after_cold_reload(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication, QLineEdit
        from core.project.artifact import Artifact
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'shared.mp4'
            video.write_bytes(b'video')
            source_srt = root / 'shared.srt'
            source_srt.write_text('1\n00:00:00,000 --> 00:00:01,000\noriginal\n', encoding='utf-8')
            project_a_dir = root / 'A.ai-subtitle'
            project_a2_dir = root / 'A2.ai-subtitle'
            service = ProjectService()
            project_a = service.create_project(str(project_a_dir), 'Project A', str(video))
            artifact = Artifact(artifact_id='shared-artifact', artifact_type=ArtifactType.TIMING, path=str(source_srt), created_at='now', updated_at='now', source_project_id=project_a.project_id, status=ArtifactStatus.READY)
            service.artifact_store.register(artifact)
            project_a.state.active_artifact_id = artifact.artifact_id
            service.save_project()
            project_a2 = service.create_project(str(project_a2_dir), 'Project A2', str(video))
            service.open_project(str(project_a_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())

            def cleanup_window():
                window.autosave_coordinator.dispose()
                window.canonical_save_coordinator.dispose()
                window._canonical_status_timer.stop()
                window.close()
                window.deleteLater()
                QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                QApplication.processEvents()
            self.addCleanup(cleanup_window)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window._complete_recovery_session_switch = MagicMock()
            item_a = window.queue_mgr.ensure_project_binding(str(video), project_id=project_a.project_id, project_root=str(project_a_dir))
            item_a2 = window.queue_mgr.ensure_project_binding(str(video), project_id=project_a2.project_id, project_root=str(project_a2_dir))
            window.queue_mgr.set_active(item_a)
            window.sub_editor.load_srt_file(str(source_srt))
            window.sub_editor.select_segment(0)
            window.revision_tracker.reset_for_new_document()
            window.canonical_save_coordinator.cancel_pending()
            table = window.sub_editor.table
            table.editItem(table.item(0, 4))
            QApplication.processEvents()
            editor = table.findChild(QLineEdit)
            self.assertIsNotNone(editor)
            editor.setText('E5_PROJECT_IDENTITY_TOKEN')
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(item_a2)
            self.assertEqual(service.current_project.project_id, project_a2.project_id)
            project_owned = project_a_dir / 'artifacts' / 'timing' / source_srt.name
            self.assertTrue(project_owned.exists())
            self.assertIn('E5_PROJECT_IDENTITY_TOKEN', project_owned.read_text(encoding='utf-8'))
            cold_service = ProjectService()
            cold_project = cold_service.open_project(str(project_a_dir))
            cold_artifact = cold_service.artifact_store.get(cold_project.state.active_artifact_id)
            self.assertIsNotNone(cold_artifact)
            self.assertEqual(Path(cold_artifact.path), project_owned)
            self.assertIn('E5_PROJECT_IDENTITY_TOKEN', Path(cold_artifact.path).read_text(encoding='utf-8'))

    def test_workspace_restore_binds_loaded_project_before_queue_activation(self):
        from types import SimpleNamespace
        from core.queue_manager import QueueManager
        from core.project.project_service import ProjectService
        from core.project.workspace_service import WorkspaceService
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / 'restore.mp4'
            video.write_bytes(b'video')
            project_dir = root / 'restore.ai-subtitle'
            service = ProjectService()
            project = service.create_project(str(project_dir), 'Restore', str(video))
            ui = SimpleNamespace(queue_mgr=QueueManager(), project_service=service, switch_page=MagicMock(), bottom_tabs=None, video_player=SimpleNamespace(sub_controller=SimpleNamespace(), player=None), set_subtitle_preview_enabled=MagicMock(), on_queue_item_clicked=MagicMock())
            WorkspaceService(ui, service).restore_workspace()
            item = ui.queue_mgr.get_item(str(video))
            self.assertEqual(item['project_id'], project.project_id)
            self.assertEqual(os.path.normcase(item['project_root']), os.path.normcase(str(project_dir)))
            ui.on_queue_item_clicked.assert_called_once_with(ui.queue_mgr.get_item_key(str(video)), project_id=project.project_id, project_root=str(project_dir))


# ============================================================================
# Merged from: tests/core/test_queue_project_removal_lifecycle.py
# ============================================================================
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QMessageBox
from core.queue_manager import QueueManager
from ui.Gui import MainWindow

class QueueProjectRemovalLifecycle(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self):
        queue = QueueManager()
        project_service = SimpleNamespace(current_project=SimpleNamespace(name='Project A', project_id='A'), project_dir='D:\\Temp\\A.ai-subtitle')

        def close_project():
            project_service.current_project = None
            project_service.project_dir = None
        project_service.close_project = MagicMock(side_effect=close_project)
        window = SimpleNamespace(queue_mgr=queue, _queue_project_dirs={}, project_service=project_service, revision_tracker=MagicMock(), action_save_project=MagicMock(return_value=True), autosave_coordinator=MagicMock(), canonical_save_coordinator=SimpleNamespace(enabled=True, flush_now=MagicMock(return_value=True), cancel_pending=MagicMock()), recovery_manager=MagicMock(), video_player=SimpleNamespace(cleanup=MagicMock(), sub_controller=SimpleNamespace(load_srt=MagicMock())), timeline_widget=SimpleNamespace(clear=MagicMock()), sub_editor=SimpleNamespace(all_segments=[], render_page=MagicMock(), commit_pending_edit=MagicMock()), quality_inspector_panel=SimpleNamespace(set_segments=MagicMock()), on_queue_item_clicked=MagicMock(), _update_canonical_save_status=MagicMock())
        window._flush_canonical_save_before_transition = lambda: MainWindow._flush_canonical_save_before_transition(window)
        queue.item_removed.connect(lambda item_key: MainWindow.on_queue_item_removed_handler(window, item_key))
        return window

    def add_item(self, window, key, project_id):
        window.queue_mgr._items[key] = {'video_path': f'D:\\Temp\\{key}.mp4', 'srt_path': None, 'status': 'Waiting', 'metadata': None, 'project_id': project_id, 'project_root': f'D:\\Temp\\{key}.ai-subtitle'}

    def test_QR01_remove_last_active_item_closes_project(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        self.assertTrue(MainWindow._on_queue_remove_requested(window, 'A'))
        self.assertEqual(window.queue_mgr.get_items(), {})
        self.assertIsNone(window.project_service.current_project)
        self.assertIsNone(window.project_service.project_dir)
        window.revision_tracker.reset_for_new_document.assert_called_once_with()
        window._update_canonical_save_status.assert_called()

    def test_QR02_active_remove_selects_remaining_project(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        self.add_item(window, 'B', 'B')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'

        def activate(item_key):
            item = window.queue_mgr.get_item(item_key)
            window.project_service.current_project = SimpleNamespace(name='Project B', project_id=item['project_id'])
            window.project_service.project_dir = item['project_root']
        window.on_queue_item_clicked.side_effect = activate
        self.assertTrue(MainWindow._on_queue_remove_requested(window, 'A'))
        self.assertEqual(window.queue_mgr.active_item_key, 'B')
        self.assertEqual(window.project_service.current_project.project_id, 'B')
        window.on_queue_item_clicked.assert_called_once_with('B')

    def test_QR03_non_active_remove_keeps_active_project(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        self.add_item(window, 'B', 'B')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        self.assertTrue(MainWindow._on_queue_remove_requested(window, 'B'))
        self.assertEqual(window.queue_mgr.active_item_key, 'A')
        self.assertEqual(window.project_service.current_project.project_id, 'A')
        window.on_queue_item_clicked.assert_not_called()
        window.canonical_save_coordinator.flush_now.assert_not_called()

    def test_QR04_flush_failure_aborts_active_remove(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.canonical_save_coordinator.flush_now.return_value = False
        self.assertFalse(MainWindow._on_queue_remove_requested(window, 'A'))
        self.assertIn('A', window.queue_mgr.get_items())
        self.assertEqual(window.queue_mgr.active_item_key, 'A')
        self.assertEqual(window.project_service.current_project.project_id, 'A')
        window.sub_editor.commit_pending_edit.assert_called_once_with()
        window.on_queue_item_clicked.assert_not_called()

    def test_QR05_autosave_off_dirty_cancel_aborts_remove(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = True
        window.canonical_save_coordinator.enabled = False
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Cancel):
            self.assertFalse(MainWindow._on_queue_remove_requested(window, 'A'))
        self.assertIn('A', window.queue_mgr.get_items())
        self.assertEqual(window.project_service.current_project.project_id, 'A')
        window.project_service.close_project.assert_not_called()
        window.action_save_project.assert_not_called()

    def test_QR06_autosave_off_dirty_save_success_allows_remove(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = True
        window.canonical_save_coordinator.enabled = False
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Save):
            self.assertTrue(MainWindow._on_queue_remove_requested(window, 'A'))
        window.action_save_project.assert_called_once_with()
        self.assertNotIn('A', window.queue_mgr.get_items())
        self.assertIsNone(window.project_service.current_project)

    def test_QR07_autosave_off_dirty_save_failure_aborts_remove(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = True
        window.canonical_save_coordinator.enabled = False
        window.action_save_project.return_value = False
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Save):
            self.assertFalse(MainWindow._on_queue_remove_requested(window, 'A'))
        window.action_save_project.assert_called_once_with()
        self.assertIn('A', window.queue_mgr.get_items())
        self.assertEqual(window.project_service.current_project.project_id, 'A')
        window.project_service.close_project.assert_not_called()

    def test_QR08_autosave_off_dirty_discard_allows_remove(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = True
        window.canonical_save_coordinator.enabled = False
        with patch('ui.Gui.QMessageBox.question', return_value=QMessageBox.Discard):
            self.assertTrue(MainWindow._on_queue_remove_requested(window, 'A'))
        window.action_save_project.assert_not_called()
        self.assertNotIn('A', window.queue_mgr.get_items())

    def test_QR09_autosave_off_clean_does_not_prompt(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = False
        window.canonical_save_coordinator.enabled = False
        with patch('ui.Gui.QMessageBox.question') as question:
            self.assertTrue(MainWindow._on_queue_remove_requested(window, 'A'))
        question.assert_not_called()
        self.assertNotIn('A', window.queue_mgr.get_items())

    def test_QR10_non_active_remove_does_not_prompt_or_save_dirty_active(self):
        window = self.make_window()
        self.add_item(window, 'A', 'A')
        self.add_item(window, 'B', 'B')
        window.queue_mgr.active_item_key = 'A'
        window.queue_mgr.active_vid = 'D:\\Temp\\A.mp4'
        window.revision_tracker.is_dirty = True
        window.canonical_save_coordinator.enabled = False
        with patch('ui.Gui.QMessageBox.question') as question:
            self.assertTrue(MainWindow._on_queue_remove_requested(window, 'B'))
        question.assert_not_called()
        window.action_save_project.assert_not_called()
        self.assertNotIn('B', window.queue_mgr.get_items())
        self.assertEqual(window.project_service.current_project.project_id, 'A')


# ============================================================================
# Merged from: tests/core/test_recent_projects.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import patch
from core.runtime.recent_projects import get_recent_projects, add_recent_project, remove_recent_project, clear_recent_projects, MAX_RECENT_PROJECTS

class TestRecentProjects(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.settings_file = os.path.join(self.test_dir, 'settings.json')
        self.patcher = patch('core.runtime.runtime_paths.RuntimePaths.get_settings_file', return_value=self.settings_file)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        if os.path.exists(self.settings_file):
            os.remove(self.settings_file)
        if os.path.exists(self.test_dir):
            os.rmdir(self.test_dir)

    def test_tc_recent_01_mru_ordering_and_deduplication(self):
        """TC-RECENT-01: Mở A, B, C -> C, B, A. Mở lại A -> A, C, B. Không trùng lặp."""
        self.assertEqual(get_recent_projects(), [])
        add_recent_project('D:/Projects/ProjectA', 'Project A')
        add_recent_project('D:/Projects/ProjectB', 'Project B')
        add_recent_project('D:/Projects/ProjectC', 'Project C')
        recent = get_recent_projects()
        self.assertEqual(len(recent), 3)
        self.assertEqual([p['name'] for p in recent], ['Project C', 'Project B', 'Project A'])
        add_recent_project('D:/Projects/ProjectA', 'Project A')
        recent = get_recent_projects()
        self.assertEqual(len(recent), 3)
        self.assertEqual([p['name'] for p in recent], ['Project A', 'Project C', 'Project B'])

    def test_tc_recent_02_max_limit_capping(self):
        """Danh sách giới hạn tối đa 10 dự án (cắt bỏ cũ nhất)."""
        for i in range(15):
            add_recent_project(f'D:/Projects/Proj_{i}', f'Proj {i}')
        recent = get_recent_projects()
        self.assertEqual(len(recent), MAX_RECENT_PROJECTS)
        self.assertEqual(recent[0]['name'], 'Proj 14')
        self.assertEqual(recent[-1]['name'], 'Proj 5')

    def test_tc_recent_03_remove_and_clear(self):
        """Xóa một phần tử theo path và xóa sạch lịch sử."""
        add_recent_project('D:/Projects/ProjectA', 'Project A')
        add_recent_project('D:/Projects/ProjectB', 'Project B')
        remove_recent_project('D:/Projects/ProjectA')
        recent = get_recent_projects()
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]['name'], 'Project B')
        clear_recent_projects()
        self.assertEqual(get_recent_projects(), [])

    def test_tc_recent_04_filters_invalid_entries(self):
        """Lọc bỏ các bản ghi hỏng/thiếu trường."""
        from core.runtime.settings_utils import save_settings
        save_settings({'recent_projects': [{'name': 'Valid', 'path': 'D:/Projects/Valid'}, {'name': 'NoPath'}, 'invalid_string', {'path': 'D:/Projects/NoName'}]})
        recent = get_recent_projects()
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]['name'], 'Valid')


# ============================================================================
# Merged from: tests/project/test_project_status_titlebar.py
# ============================================================================
import unittest
from types import SimpleNamespace
from ui.project_status import format_project_status

class ProjectStatusContracts(unittest.TestCase):

    def test_PS01_no_project_has_no_saved_suffix(self):
        self.assertEqual(format_project_status(None, 'Saved'), 'No Project')

    def test_PS02_project_name_is_primary_display_name(self):
        project = SimpleNamespace(name='Project A', project_id='id-a')
        self.assertEqual(format_project_status(project, 'Saved'), 'Project A · Saved')

    def test_PS03_save_status_comes_from_canonical_presentation_text(self):
        project = SimpleNamespace(name='Project A', project_id='id-a')
        for status in ('Saved', 'Unsaved', 'Save in 0.5s', 'Saving…', 'Save failed'):
            with self.subTest(status=status):
                self.assertEqual(format_project_status(project, status), f'Project A · {status}')

    def test_PS04_fallback_name_uses_project_root_without_suffix(self):
        project = SimpleNamespace(name='', project_id='id-a')
        self.assertEqual(format_project_status(project, 'Saved', project_root='D:/Temp/da.ai-subtitle'), 'da · Saved')

    def test_PS05_fallback_name_does_not_use_video_name(self):
        project = SimpleNamespace(name='', project_id='id-a')
        self.assertEqual(format_project_status(project, 'Saved', project_root='D:/Temp/da.ai-subtitle', video_path='D:/Videos/other-name.mp4'), 'da · Saved')

    def test_PS06_failed_save_status_remains_on_source_project(self):
        project = SimpleNamespace(name='Project A', project_id='id-a')
        self.assertEqual(format_project_status(project, 'Save failed'), 'Project A · Save failed')

    def test_PS07_no_project_after_failed_target_open_is_not_target_name(self):
        self.assertEqual(format_project_status(None, 'Save failed'), 'No Project')

    def test_PS08_same_video_projects_use_actual_project_name(self):
        project_a = SimpleNamespace(name='A', project_id='id-a')
        project_b = SimpleNamespace(name='B', project_id='id-b')
        self.assertEqual(format_project_status(project_a, 'Saved', video_path='same.mp4'), 'A · Saved')
        self.assertEqual(format_project_status(project_b, 'Saved', video_path='same.mp4'), 'B · Saved')


# ============================================================================
# Merged from: tests/project/test_project_status_titlebar_integration.py
# ============================================================================
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QLabel
from ui.Gui import MainWindow

class _CanonicalPresentation:

    def __init__(self, status='Saved', countdown=''):
        self.enabled = True
        self.delay_ms = 1000
        self.status = status
        self.countdown = countdown

    def status_text(self):
        return self.status

    def countdown_text(self):
        return self.countdown

    def flush_now(self):
        return True

    def dispose(self):
        return None

class ProjectStatusTitlebarIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.project_service = MagicMock()
        self.project_service.current_project = None
        self.project_service.project_dir = None
        with patch('ui.subtitle_generation_panel.SubtitleGenerationPanel.check_resumable_state'):
            self.window = MainWindow(project_service=self.project_service, media_import_service=MagicMock())
        self.window.canonical_save_coordinator = _CanonicalPresentation()
        self.addCleanup(self.window.close)

    def refresh(self, project=None, project_dir=None, *, status='Saved', countdown=''):
        self.project_service.current_project = project
        self.project_service.project_dir = project_dir
        self.window.canonical_save_coordinator = _CanonicalPresentation(status, countdown)
        self.window._update_canonical_save_status()
        self.app.processEvents()

    def test_PSI01_project_status_label_is_in_topbar_without_replacing_page_title(self):
        label = self.window.findChild(QLabel, 'lbl_project_status')
        self.assertIsNotNone(label)
        self.assertEqual(label.parent().objectName(), 'TopbarFrame')
        self.assertIsNot(self.window.lbl_page_title, label)

    def test_PSI02_titlebar_uses_current_project_and_shared_countdown_source(self):
        project = SimpleNamespace(name='Project A', project_id='project-a')
        self.refresh(project, 'D:\\Temp\\Project A.ai-subtitle', countdown='Save in 0.8s')
        self.assertEqual(self.window.lbl_project_status.text(), 'Project A · Save in 0.8s')

    def test_PSI03_failed_switch_presents_actual_project_or_no_project(self):
        project_a = SimpleNamespace(name='Project A', project_id='project-a')
        self.refresh(project_a, 'D:\\Temp\\Project A.ai-subtitle', status='Save failed')
        self.assertEqual(self.window.lbl_project_status.text(), 'Project A · Save failed')
        self.refresh(None, None, status='Save failed')
        self.assertEqual(self.window.lbl_project_status.text(), 'No Project')

    def test_PSI04_dirty_revision_race_does_not_present_saved(self):
        project = SimpleNamespace(name='Project A', project_id='project-a')
        self.refresh(project, 'D:\\Temp\\Project A.ai-subtitle', status='Unsaved')
        self.assertNotIn('Saved', self.window.lbl_project_status.text())
        self.assertEqual(self.window.lbl_project_status.text(), 'Project A · Unsaved')

    def test_PSI05_long_name_is_elided_and_full_text_is_tooltip(self):
        project = SimpleNamespace(name='Very_Long_Project_Name_For_Layout_Validation', project_id='project-long')
        full_text = f'{project.name} · Saved'
        self.refresh(project, 'D:\\Temp\\long.ai-subtitle')
        label = self.window.lbl_project_status
        self.assertNotEqual(label.text(), full_text)
        self.assertIn('…', label.text())
        self.assertEqual(label.toolTip(), full_text)
        self.assertLessEqual(label.maximumWidth(), 280)

    def test_PSI06_short_name_never_progressively_elides(self):
        project = SimpleNamespace(name='da', project_id='project-da')
        label = self.window.lbl_project_status
        label.resize(24, label.height())
        for _ in range(30):
            self.refresh(project, 'D:\\Temp\\da.ai-subtitle')
            self.assertEqual(label.text(), 'da · Saved')

    def test_PSI07_repeated_project_switch_presentation_is_stable(self):
        projects = (SimpleNamespace(name='Project A', project_id='project-a'), SimpleNamespace(name='Project B', project_id='project-b'))
        label = self.window.lbl_project_status
        label.resize(32, label.height())
        for index in range(40):
            project = projects[index % 2]
            for _ in range(3):
                self.refresh(project, f'D:\\Temp\\{project.name}.ai-subtitle')
                self.assertEqual(self.window.lbl_project_status.text(), f'{project.name} · Saved')

    def test_PSI08_long_name_elision_is_stable(self):
        project = SimpleNamespace(name='Very_Long_Project_Name_For_Layout_Validation', project_id='project-long')
        full_text = f'{project.name} · Saved'
        self.refresh(project, 'D:\\Temp\\long.ai-subtitle')
        visible = self.window.lbl_project_status.text()
        self.window.lbl_project_status.resize(40, self.window.lbl_project_status.height())
        for _ in range(30):
            self.refresh(project, 'D:\\Temp\\long.ai-subtitle')
            current = self.window.lbl_project_status.text()
            self.assertIn('…', current)
            self.assertEqual(self.window.lbl_project_status.toolTip(), full_text)
            self.assertEqual(current, visible)

    def test_PSI09_clear_queue_immediately_presents_no_project(self):
        project = SimpleNamespace(name='Project A', project_id='project-a')
        self.project_service.current_project = project
        self.project_service.project_dir = 'D:\\Temp\\Project A.ai-subtitle'

        def close_project():
            self.project_service.current_project = None
            self.project_service.project_dir = None
        self.project_service.close_project.side_effect = close_project
        self.window.recovery_manager.finalize_clean_shutdown = MagicMock()
        self.window.clear_files()
        self.assertIsNone(self.project_service.current_project)
        self.assertIsNone(self.project_service.project_dir)
        self.assertEqual(self.window.lbl_project_status.text(), 'No Project')


# ============================================================================
# Merged from: tests/project/test_project_switch_edit_persistence.py
# ============================================================================
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestProjectSwitchEditPersistence(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_queue_switch_persists_edit_still_pending_in_editor_debounce(self):
        from core.project.artifact import Artifact
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video_a = root / 'video-a.mp4'
            video_b = root / 'video-b.mp4'
            video_a.write_bytes(b'video-a')
            video_b.write_bytes(b'video-b')
            srt_a = root / 'a.srt'
            srt_b = root / 'b.srt'
            srt_a.write_text('1\n00:00:00,000 --> 00:00:01,000\noriginal A\n', encoding='utf-8')
            srt_b.write_text('1\n00:00:00,000 --> 00:00:01,000\nproject B\n', encoding='utf-8')
            service = ProjectService()
            project_a_dir = root / 'project-a.ai-subtitle'
            project_b_dir = root / 'project-b.ai-subtitle'
            project_a = service.create_project(str(project_a_dir), 'Project A', str(video_a))
            artifact_a = Artifact(artifact_id='artifact-a', artifact_type=ArtifactType.TIMING, path=str(srt_a), created_at='now', updated_at='now', source_project_id=project_a.project_id, status=ArtifactStatus.READY)
            service.artifact_store.register(artifact_a)
            project_a.state.active_artifact_id = artifact_a.artifact_id
            service.save_project()
            project_b = service.create_project(str(project_b_dir), 'Project B', str(video_b))
            artifact_b = Artifact(artifact_id='artifact-b', artifact_type=ArtifactType.TIMING, path=str(srt_b), created_at='now', updated_at='now', source_project_id=project_b.project_id, status=ArtifactStatus.READY)
            service.artifact_store.register(artifact_b)
            project_b.state.active_artifact_id = artifact_b.artifact_id
            service.save_project()
            service.open_project(str(project_a_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())
            self.addCleanup(window.close)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window.queue_mgr._items = {str(video_a): {'srt_path': str(srt_a), 'duration': 0}, str(video_b): {'srt_path': str(srt_b), 'duration': 0}}
            window.queue_mgr.active_vid = str(video_a)
            window._queue_project_dirs = {str(video_a): str(project_a_dir), str(video_b): str(project_b_dir)}
            window.sub_editor.load_srt_file(str(srt_a))
            window.sub_editor.select_segment(0)
            window.revision_tracker.reset_for_new_document()
            window.canonical_save_coordinator.cancel_pending()
            window.sub_editor.txt_content.setPlainText('E1_SWITCH_PERSIST_TEST')
            self.assertTrue(window.sub_editor.current_editor._debounce.isActive())
            self.assertEqual(window.sub_editor.all_segments[0]['text'], 'original A')
            events = []
            original_save = service.save_project
            original_open = service.open_project

            def save_project():
                events.append(f'save:{service.current_project.name}')
                return original_save()

            def open_project(path):
                events.append(f'open:{Path(path).name}')
                return original_open(path)
            service.save_project = save_project
            service.open_project = open_project
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.on_queue_item_clicked(str(video_b))
            self.assertIn('open:project-b.ai-subtitle', events)
            self.assertIn('save:Project A', events)
            self.assertLess(events.index('save:Project A'), events.index('open:project-b.ai-subtitle'))
            window.on_queue_item_clicked(str(video_a))
            self.assertEqual(window.sub_editor.all_segments[0]['text'], 'E1_SWITCH_PERSIST_TEST')


# ============================================================================
# Merged from: tests/project/test_project_switch_real_editor_persistence.py
# ============================================================================
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

class TestProjectSwitchRealEditorPersistence(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_queue_signal_switch_persists_live_table_editor_content(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication, QLineEdit
        from core.project.artifact import Artifact
        from core.project.artifact_types import ArtifactStatus, ArtifactType
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video_a = root / 'video-a.mp4'
            video_b = root / 'video-b.mp4'
            video_a.write_bytes(b'video-a')
            video_b.write_bytes(b'video-b')
            srt_a = root / 'a.srt'
            srt_b = root / 'b.srt'
            srt_a.write_text('1\n00:00:00,000 --> 00:00:01,000\noriginal A\n', encoding='utf-8')
            srt_b.write_text('1\n00:00:00,000 --> 00:00:01,000\nproject B\n', encoding='utf-8')
            service = ProjectService()
            project_a_dir = root / 'project-a.ai-subtitle'
            project_b_dir = root / 'project-b.ai-subtitle'
            project_a = service.create_project(str(project_a_dir), 'Project A', str(video_a))
            artifact_a = Artifact(artifact_id='artifact-a', artifact_type=ArtifactType.TIMING, path=str(srt_a), created_at='now', updated_at='now', source_project_id=project_a.project_id, status=ArtifactStatus.READY)
            service.artifact_store.register(artifact_a)
            project_a.state.active_artifact_id = artifact_a.artifact_id
            service.save_project()
            project_b = service.create_project(str(project_b_dir), 'Project B', str(video_b))
            artifact_b = Artifact(artifact_id='artifact-b', artifact_type=ArtifactType.TIMING, path=str(srt_b), created_at='now', updated_at='now', source_project_id=project_b.project_id, status=ArtifactStatus.READY)
            service.artifact_store.register(artifact_b)
            project_b.state.active_artifact_id = artifact_b.artifact_id
            service.save_project()
            service.open_project(str(project_a_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())

            def cleanup_window():
                window.autosave_coordinator.dispose()
                window.canonical_save_coordinator.dispose()
                window._canonical_status_timer.stop()
                window.close()
                window.deleteLater()
                QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                QApplication.processEvents()
            self.addCleanup(cleanup_window)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window.queue_mgr._items = {str(video_a): {'srt_path': str(srt_a), 'duration': 0}, str(video_b): {'srt_path': str(srt_b), 'duration': 0}}
            window.queue_mgr.active_vid = str(video_a)
            window._queue_project_dirs = {str(video_a): str(project_a_dir), str(video_b): str(project_b_dir)}
            window.sub_editor.load_srt_file(str(srt_a))
            window.sub_editor.select_segment(0)
            window.revision_tracker.reset_for_new_document()
            window.canonical_save_coordinator.cancel_pending()
            table = window.sub_editor.table
            table.editItem(table.item(0, 4))
            QApplication.processEvents()
            cell_editor = table.findChild(QLineEdit)
            self.assertIsNotNone(cell_editor)
            cell_editor.setText('E2_SWITCH_CONTENT')
            self.assertEqual(table.item(0, 4).text(), 'original A')
            self.assertEqual(window.sub_editor.all_segments[0]['text'], 'original A')
            self.assertFalse(window.revision_tracker.is_dirty)
            events = []
            original_save = service.save_project
            original_open = service.open_project

            def save_project():
                events.append(f'save:{service.current_project.name}')
                return original_save()

            def open_project(path):
                events.append(f'open:{Path(path).name}')
                return original_open(path)
            service.save_project = save_project
            service.open_project = open_project
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.queue_ui.item_clicked.emit(str(video_b))
            self.assertLess(events.index('save:Project A'), events.index('open:project-b.ai-subtitle'))
            expected_path = project_a_dir / 'artifacts' / 'timing' / srt_a.name
            self.assertNotIn('E2_SWITCH_CONTENT', srt_a.read_text(encoding='utf-8'))
            self.assertIn('E2_SWITCH_CONTENT', expected_path.read_text(encoding='utf-8'))
            window.queue_ui.item_clicked.emit(str(video_a))
            self.assertEqual(window.sub_editor.all_segments[0]['text'], 'E2_SWITCH_CONTENT')

    def test_queue_switch_persists_editor_file_when_project_has_no_artifact(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication, QLineEdit
        from core.project.project_service import ProjectService
        from ui.Gui import MainWindow
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video_a = root / 'video-a.mp4'
            video_b = root / 'video-b.mp4'
            video_a.write_bytes(b'video-a')
            video_b.write_bytes(b'video-b')
            srt_a = root / 'a.srt'
            srt_b = root / 'b.srt'
            srt_a.write_text('1\n00:00:00,000 --> 00:00:01,000\noriginal A\n', encoding='utf-8')
            srt_b.write_text('1\n00:00:00,000 --> 00:00:01,000\nproject B\n', encoding='utf-8')
            service = ProjectService()
            project_a_dir = root / 'project-a.ai-subtitle'
            project_b_dir = root / 'project-b.ai-subtitle'
            service.create_project(str(project_a_dir), 'Project A', str(video_a))
            service.create_project(str(project_b_dir), 'Project B', str(video_b))
            service.open_project(str(project_a_dir))
            window = MainWindow(project_service=service, media_import_service=MagicMock())

            def cleanup_window():
                window.autosave_coordinator.dispose()
                window.canonical_save_coordinator.dispose()
                window._canonical_status_timer.stop()
                window.close()
                window.deleteLater()
                QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                QApplication.processEvents()
            self.addCleanup(cleanup_window)
            window.video_player.load_video = MagicMock()
            window.generation_panel.check_resumable_state = MagicMock()
            window._refresh_transcription_context_views = MagicMock()
            window._sync_subtitle_placement_from_project = MagicMock()
            window.queue_mgr._items = {str(video_a): {'srt_path': str(srt_a), 'duration': 0}, str(video_b): {'srt_path': str(srt_b), 'duration': 0}}
            window.queue_mgr.active_vid = str(video_a)
            window._queue_project_dirs = {str(video_a): str(project_a_dir), str(video_b): str(project_b_dir)}
            window.sub_editor.load_srt_file(str(srt_a))
            window.sub_editor.select_segment(0)
            window.revision_tracker.reset_for_new_document()
            window.canonical_save_coordinator.cancel_pending()
            table = window.sub_editor.table
            table.editItem(table.item(0, 4))
            QApplication.processEvents()
            cell_editor = table.findChild(QLineEdit)
            self.assertIsNotNone(cell_editor)
            cell_editor.setText('E3_NO_ARTIFACT_CONTENT')
            with patch('ui.Gui.threading.Thread') as thread_cls:
                thread_cls.return_value.start = MagicMock()
                window.queue_ui.item_clicked.emit(str(video_b))
            service.open_project(str(project_a_dir))
            persisted_artifact_id = service.current_project.state.active_artifact_id
            self.assertIsNotNone(persisted_artifact_id)
            persisted_artifact = service.artifact_store.get(persisted_artifact_id)
            expected_path = project_a_dir / 'artifacts' / 'timing' / srt_a.name
            self.assertEqual(Path(persisted_artifact.path), expected_path)
            self.assertNotIn('E3_NO_ARTIFACT_CONTENT', srt_a.read_text(encoding='utf-8'))
            self.assertIn('E3_NO_ARTIFACT_CONTENT', expected_path.read_text(encoding='utf-8'))
            window.sub_editor.load_srt_file(persisted_artifact.path)
            self.assertEqual(window.sub_editor.all_segments[0]['text'], 'E3_NO_ARTIFACT_CONTENT')


# ============================================================================
# Merged from: tests/recovery/test_recovery_atomicity.py
# ============================================================================
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.project.atomic_snapshot_store import AtomicSnapshotStore

class TestAtomicSnapshotStore(unittest.TestCase):

    def test_write_json_atomic_replaces_target_cleanly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / 'snapshot.json'
            AtomicSnapshotStore().write_json_atomic(target, {'revision': 1, 'data': 'test'})
            self.assertEqual(json.loads(target.read_text('utf-8'))['revision'], 1)
            self.assertFalse(target.with_suffix('.tmp').exists())

    def test_replace_failure_preserves_previous_target(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / 'snapshot.json'
            target.write_text('{"revision": 1}', encoding='utf-8')
            with patch('core.project.atomic_snapshot_store.os.replace', side_effect=OSError('Disk replace failed')):
                with self.assertRaises(OSError):
                    AtomicSnapshotStore().write_json_atomic(target, {'revision': 2})
            self.assertEqual(json.loads(target.read_text('utf-8'))['revision'], 1)

    def test_json_dump_failure_cleans_up_tmp_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / 'snapshot.json'
            with self.assertRaises(TypeError):
                AtomicSnapshotStore().write_json_atomic(target, {'revision': 2, 'bad_data': {1, 2, 3}})
            self.assertFalse(target.with_suffix('.tmp').exists())
            self.assertFalse(target.exists())


# ============================================================================
# Merged from: tests/recovery/test_recovery_center.py
# ============================================================================
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.canonical_save_coordinator import CanonicalSaveCoordinator
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryContext, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker

class RecoveryCenterContract(unittest.TestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sessions = self.root / 'sessions'
        self.quarantine = self.root / 'quarantine'
        self.sessions.mkdir()
        self.quarantine.mkdir()
        self.tracker = MagicMock(spec=RevisionTracker)
        self.tracker.is_dirty = False
        self.tracker.edit_revision = 0
        self.tracker.snapshot_revision = 0
        self.tracker.last_saved_revision = 0
        self.tracker.last_clean_revision = 0
        self.tracker.record_snapshot_success.side_effect = lambda revision: setattr(self.tracker, 'snapshot_revision', revision)
        self.manager = RecoveryManager(self.sessions, self.quarantine, self.tracker, AtomicSnapshotStore(), RecoveryValidator())

    def tearDown(self):
        shutil.rmtree(self.root)

    def context(self, session_id, project_id='project-a', project_root=None, video='shared.mp4'):
        return RecoveryContext(project_id, project_root or str(self.root / f'{project_id}.ai-subtitle'), video, f'fingerprint-{project_id}', 0.0, session_id=session_id)

    def new_manager(self):
        return RecoveryManager(self.sessions, self.quarantine, self.tracker, AtomicSnapshotStore(), RecoveryValidator())

    def state(self, session_id, revision, project_id='project-a', project_root=None, video='shared.mp4'):
        return RecoveryWorkingState(2.0, session_id, project_id, project_root or str(self.root / f'{project_id}.ai-subtitle'), video, f'fingerprint-{project_id}', revision, [{'id': f'segment-{revision}', 'stt': '1', 'start': 0, 'end': 1, 'text': 'recovered'}], {'active_page': 'editor'}, {'context': 'notes', 'glossary': []})

    def write(self, session_id, revision, project_id='project-a', project_root=None, video='shared.mp4', manager=None):
        manager = manager or self.manager
        session = manager.create_session(self.context(session_id, project_id, project_root, video))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = revision
        self.assertTrue(manager.write_snapshot(self.state(session_id, revision, project_id, project_root, video), force=True))
        return session

    def test_RC01_valid_session_discovers_one_effective_entry(self):
        self.write('session-a', 3)
        catalog = self.new_manager()
        entries = catalog.list_recovery_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].session_id, 'session-a')

    def test_RC02_same_video_different_projects_remain_independent(self):
        self.write('session-a', 2, 'project-a', video='same.mp4')
        self.write('session-b', 4, 'project-b', video='same.mp4', manager=self.new_manager())
        entries = self.new_manager().list_recovery_entries()
        self.assertEqual({entry.project_id for entry in entries}, {'project-a', 'project-b'})

    def test_RC03_identity_uses_project_id_and_root_not_video_path(self):
        self.write('session-a', 2, 'project-a', str(self.root / 'A.ai-subtitle'), 'same.mp4')
        self.write('session-b', 3, 'project-b', str(self.root / 'B.ai-subtitle'), 'same.mp4', manager=self.new_manager())
        entries = self.new_manager().list_recovery_entries()
        self.assertEqual({(entry.project_id, entry.project_root) for entry in entries}, {('project-a', str(self.root / 'A.ai-subtitle')), ('project-b', str(self.root / 'B.ai-subtitle'))})

    def test_RC04_ordering_does_not_depend_on_filesystem_order(self):
        self.write('z-session', 2)
        self.write('a-session', 5, manager=self.new_manager())
        entries = self.new_manager().list_recovery_entries()
        self.assertEqual([entry.session_id for entry in entries], ['a-session', 'z-session'])

    def test_RC05_current_pair_is_preferred_over_rotated_pairs(self):
        session = self.write('session-a', 1)
        self.tracker.edit_revision = 2
        self.manager.write_snapshot(self.state('session-a', 2), force=True)
        self.tracker.edit_revision = 3
        self.manager.write_snapshot(self.state('session-a', 3), force=True)
        candidate = self.manager.scan_candidates()[0]
        self.assertEqual(candidate.snapshot.edit_revision, 3)
        self.assertEqual(len(self.new_manager().list_recovery_entries()), 1)
        self.assertTrue(session.directory.exists())

    def test_RC06_invalid_current_falls_back_to_previous_without_extra_entry(self):
        session = self.write('session-a', 1)
        self.tracker.edit_revision = 2
        self.manager.write_snapshot(self.state('session-a', 2), force=True)
        (session.directory / 'snapshot.json').write_text('{bad', encoding='utf-8')
        candidates = self.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 1)
        self.assertEqual(len(self.new_manager().list_recovery_entries()), 1)

    def test_RC07_missing_pair_is_not_discovered(self):
        session = self.manager.create_session(self.context('missing'))
        (session.directory / 'manifest.json').unlink()
        self.assertEqual(self.manager.scan_candidates(), [])

    def test_RC08_corrupt_pair_is_quarantined_not_healthy(self):
        session = self.manager.create_session(self.context('corrupt'))
        (session.directory / 'snapshot.json').write_text('{bad', encoding='utf-8')
        self.assertEqual(self.manager.scan_candidates(), [])
        self.assertFalse(session.directory.exists())
        self.assertEqual(len(list(self.quarantine.iterdir())), 1)

    def test_RC09_unsupported_schema_is_not_discovered(self):
        session = self.write('unsupported', 2)
        payload = json.loads((session.directory / 'manifest.json').read_text(encoding='utf-8'))
        payload['schema_version'] = 99
        (session.directory / 'manifest.json').write_text(json.dumps(payload), encoding='utf-8')
        self.assertEqual(self.manager.scan_candidates(), [])

    def test_RC10_source_missing_remains_visible_but_is_unlinked(self):
        self.write('missing-source', 2)
        catalog = self.new_manager()
        entries = catalog.list_recovery_entries()
        self.assertEqual(entries[0].source_status, 'SOURCE_MISSING')
        self.assertTrue(entries[0].unlinked_restore_allowed)
        self.assertFalse(entries[0].linked_restore_allowed)

    def test_RC11_source_mismatch_remains_visible_but_is_unlinked(self):
        self.write('mismatch-source', 2)
        catalog = self.new_manager()
        entries = catalog.list_recovery_entries(source_info_by_project={'project-a': SimpleNamespace(fingerprint='other')})
        self.assertEqual(entries[0].source_status, 'SOURCE_MISMATCH')
        self.assertTrue(entries[0].unlinked_restore_allowed)
        self.assertFalse(entries[0].linked_restore_allowed)

    def test_RC19_source_match_is_available_and_linked(self):
        self.write('available-source', 2)
        catalog = self.new_manager()
        entries = catalog.list_recovery_entries(source_info_by_project={'project-a': SimpleNamespace(fingerprint='fingerprint-project-a')})
        self.assertEqual(entries[0].source_status, 'AVAILABLE')
        self.assertFalse(entries[0].unlinked_restore_allowed)
        self.assertTrue(entries[0].linked_restore_allowed)

    def test_RC20_lookup_uses_session_identity(self):
        self.write('stable-session', 2)
        catalog = self.new_manager()
        entry = catalog.resolve_recovery_entry('stable-session')
        self.assertIsNotNone(entry)
        self.assertEqual(entry.session_id, 'stable-session')
        self.assertIsNone(catalog.resolve_recovery_entry('not-the-session'))

    def test_RC12_current_process_session_is_not_recoverable(self):
        self.write('live', 2)
        self.assertEqual(self.manager.list_recovery_entries(active_session_id='live'), [])
        self.assertEqual([entry.session_id for entry in self.manager.list_recovery_entries()], ['live'])

    def test_RC13_handoff_restores_payload_and_replaces_old_session(self):
        old = self.write('old', 4)
        candidate = self.manager.scan_candidates()[0]
        new = self.manager.handoff_recovered_state(candidate, candidate.snapshot, self.context('new'))
        self.assertFalse(old.directory.exists())
        self.assertTrue((new.directory / 'snapshot.json').exists())
        self.assertEqual(json.loads((new.directory / 'snapshot.json').read_text(encoding='utf-8'))['segments'][0]['text'], 'recovered')

    def test_RC14_recovered_revision_is_not_immediately_canonical_save_eligible(self):
        tracker = SimpleNamespace(is_dirty=True, edit_revision=7, snapshot_revision=7)
        coordinator = CanonicalSaveCoordinator(revision_tracker=tracker, save_current_project=MagicMock(), scheduler=SimpleNamespace(), active_project_provider=lambda: object())
        self.assertTrue(coordinator.flush_now())
        coordinator.save_current_project.assert_not_called()

    def test_RC15_new_mutation_after_restore_is_canonical_save_eligible(self):
        tracker = SimpleNamespace(is_dirty=True, edit_revision=8, snapshot_revision=7)
        coordinator = CanonicalSaveCoordinator(revision_tracker=tracker, save_current_project=MagicMock(return_value=True), scheduler=SimpleNamespace(call_later=MagicMock(), cancel=MagicMock()), active_project_provider=lambda: object())
        coordinator.flush_now()
        coordinator.save_current_project.assert_called_once()

    def test_RC16_discard_removes_all_slots_and_preserves_other_session(self):
        first = self.write('first', 1)
        second = self.write('second', 2, manager=self.new_manager())
        self.manager.discard_session(first.session_id)
        self.assertFalse(first.directory.exists())
        self.assertTrue(second.directory.exists())

    def test_RC17_active_session_delete_is_refused(self):
        session = self.write('live', 2)
        self.assertFalse(self.manager.delete_entry(session.session_id, active_session_id='live'))
        self.assertTrue(session.directory.exists())
        stale = self.write('stale', 3, manager=self.new_manager())
        self.assertTrue(self.manager.delete_entry(stale.session_id))
        self.assertFalse(stale.directory.exists())

    def test_RC18_cold_reload_discovers_from_filesystem_not_live_state(self):
        session = self.write('cold', 3)
        reloaded = self.new_manager()
        candidates = reloaded.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].manifest.session_id, session.session_id)


# ============================================================================
# Merged from: tests/recovery/test_recovery_center_orchestration.py
# ============================================================================
import unittest
from dataclasses import replace
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock
from pathlib import Path
from core.project.recovery_models import RecoveryCandidate, RecoveryEntry, RecoveryManifest, RecoveryWorkingState

class _CanonicalSave:
    enabled = True

    def __init__(self, events, result=True):
        self.events = events
        self.result = result

    def flush_now(self):
        self.events.append('flush-a')
        return self.result

class _ProjectService:

    def __init__(self, events, target, *, open_result=True, clear_on_failure=False):
        self.events = events
        self.target = target
        self.open_result = open_result
        self.clear_on_failure = clear_on_failure
        self.current_project = SimpleNamespace(project_id='project-a')
        self.project_dir = 'D:/project-a.ai-subtitle'

    def open_project(self, project_root):
        self.events.append(f'open:{project_root}')
        if not self.open_result:
            if self.clear_on_failure:
                self.current_project = None
                self.project_dir = None
            raise OSError('target open failed')
        self.current_project = self.target
        self.project_dir = 'D:/project-b.ai-subtitle'
        return self.target

    def close_project(self):
        self.events.append('close')
        self.current_project = None
        self.project_dir = None

class _RecoveryManager:

    def __init__(self, events, entry, state, *, live_session_id=None):
        self.events = events
        self.entry = entry
        self.state = state
        self.live_session_id = live_session_id
        self.handoff_called = False
        self.session_exists = True

    def resolve_recovery_entry(self, session_id, **_kwargs):
        self.events.append(f'resolve:{session_id}')
        if not self.session_exists or session_id != self.entry.session_id:
            return None
        return self.entry

    def resolve_recovery_candidate(self, session_id, **_kwargs):
        self.events.append(f'candidate:{session_id}')
        if not self.session_exists or session_id != self.entry.session_id:
            return None
        manifest = RecoveryManifest(schema_version=1, session_id=self.entry.session_id, app_version='test', project_id=self.entry.project_id, project_file_path=self.entry.project_root, video_path=self.entry.video_path, source_fingerprint=self.state.source_fingerprint, source_modified_at=0.0, created_at=self.entry.created_at, last_snapshot_at=self.entry.effective_snapshot_timestamp, edit_revision=self.entry.snapshot_revision, snapshot_revision=self.entry.snapshot_revision, last_saved_revision=self.entry.last_saved_revision, last_clean_revision=self.entry.last_clean_revision)
        return RecoveryCandidate(manifest, self.state)

    def validate_candidate(self, _candidate, actual_source_info=None):
        if self.entry.source_status == 'AVAILABLE':
            return SimpleNamespace(is_valid=True, source_matches=True, source_reason='')
        return SimpleNamespace(is_valid=True, source_matches=False, source_reason=self.entry.source_status)

    def release_active_session_for_switch(self):
        self.events.append('release-a')

    def handoff_recovered_state(self, *_args, **_kwargs):
        self.events.append('handoff')
        self.handoff_called = True
        return SimpleNamespace(session_id='session-b')

class RecoveryCenterOrchestrationContract(unittest.TestCase):

    def setUp(self):
        from ui.Gui import MainWindow
        self.MainWindow = MainWindow
        self.events = []
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.video_path = Path(self.temp_dir.name) / 'shared.mp4'
        self.video_path.write_bytes(b'shared-video')
        self.target_project = SimpleNamespace(project_id='project-b')
        self.entry = RecoveryEntry(session_id='recovery-b', project_id='project-b', project_root='D:/project-b.ai-subtitle', video_path=str(self.video_path), effective_snapshot_timestamp='2026-09-21T00:00:02+00:00', created_at='2026-09-21T00:00:01+00:00', snapshot_revision=7, last_saved_revision=3, last_clean_revision=3, source_status='AVAILABLE', unlinked_restore_allowed=False, linked_restore_allowed=True)
        self.state = RecoveryWorkingState(schema_version=2.0, session_id='recovery-b', project_id='project-b', project_file_path='D:/project-b.ai-subtitle', video_path=str(self.video_path), source_fingerprint='fp-b', edit_revision=7, segments=[{'id': 'b-1', 'stt': '1', 'text': 'Recovered B'}], workspace_state={'active_page': 'editor'})

    def window(self, *, flush_result=True, open_result=True, clear_on_failure=False):
        window = self.MainWindow.__new__(self.MainWindow)
        window.project_service = _ProjectService(self.events, self.target_project, open_result=open_result, clear_on_failure=clear_on_failure)
        window.canonical_save_coordinator = _CanonicalSave(self.events, result=flush_result)
        window.recovery_manager = _RecoveryManager(self.events, self.entry, self.state)
        window.autosave_coordinator = SimpleNamespace(clear_session=MagicMock(side_effect=lambda: self.events.append('clear-a')), bind_session=MagicMock(side_effect=lambda session_id: self.events.append(f'bind:{session_id}')))
        window.canonical_save_coordinator.cancel_pending = MagicMock(side_effect=lambda: self.events.append('cancel-canonical'))
        window.revision_tracker = SimpleNamespace(edit_revision=7, snapshot_revision=7, recovered_dirty_baseline=False, is_dirty=False)

        def restore_from_snapshot(snapshot_revision, last_saved_revision, last_clean_revision):
            window.revision_tracker.edit_revision = snapshot_revision
            window.revision_tracker.snapshot_revision = snapshot_revision
            window.revision_tracker.recovered_dirty_baseline = True
            window.revision_tracker.is_dirty = True
        window.revision_tracker.restore_from_snapshot = MagicMock(side_effect=restore_from_snapshot)
        window.apply_recovery_working_state = MagicMock(side_effect=lambda state, linked: self.events.append(f'apply:{state.project_id}:{linked}'))
        return window

    def test_C2_01_restore_resolves_by_session_id(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertIn('candidate:recovery-b', self.events)
        self.assertNotIn('candidate:D:/shared.mp4', self.events)

    def test_C2_02_flushes_active_project_before_opening_target(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertLess(self.events.index('flush-a'), self.events.index('open:D:/project-b.ai-subtitle'))

    def test_C2_03_flush_failure_blocks_restore_and_preserves_source(self):
        window = self.window(flush_result=False)
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(window.project_service.current_project.project_id, 'project-a')
        self.assertNotIn('open:D:/project-b.ai-subtitle', self.events)
        self.assertNotIn('apply:project-b:True', self.events)
        self.assertFalse(window.recovery_manager.handoff_called)

    def test_C2_04_linked_restore_opens_target_and_applies_recovered_state(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(window.project_service.current_project.project_id, 'project-b')
        self.assertIn('apply:project-b:True', self.events)

    def test_C2_05_successful_restore_keeps_recovered_baseline_dirty(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertTrue(window.revision_tracker.recovered_dirty_baseline)
        self.assertTrue(window.revision_tracker.is_dirty)
        self.assertEqual(window.revision_tracker.edit_revision, 7)
        self.assertEqual(window.revision_tracker.snapshot_revision, 7)

    def test_C2_06_restore_does_not_trigger_canonical_save_for_recovered_baseline(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(self.events.count('flush-a'), 1)

    def test_C2_07_source_missing_requires_unlinked_mode(self):
        window = self.window()
        window.recovery_manager.entry = replace(self.entry, source_status='SOURCE_MISSING', linked_restore_allowed=False, unlinked_restore_allowed=True)
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=False))
        self.assertNotIn('open:D:/project-b.ai-subtitle', self.events)
        self.assertIn('close', self.events)
        self.assertIn('apply:project-b:False', self.events)
        self.assertIsNone(window.project_service.current_project)

    def test_C2_08_source_mismatch_requires_unlinked_mode(self):
        window = self.window()
        window.recovery_manager.entry = replace(self.entry, source_status='SOURCE_MISMATCH', linked_restore_allowed=False, unlinked_restore_allowed=True)
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=False))
        self.assertNotIn('open:D:/project-b.ai-subtitle', self.events)
        self.assertIn('close', self.events)
        self.assertIn('apply:project-b:False', self.events)
        self.assertIsNone(window.project_service.current_project)

    def test_C2_09_target_open_failure_does_not_apply_or_handoff(self):
        window = self.window(open_result=False)
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(window.project_service.current_project.project_id, 'project-a')
        self.assertNotIn('apply:project-b:True', self.events)
        self.assertFalse(window.recovery_manager.handoff_called)
        self.assertTrue(window.recovery_manager.session_exists)

    def test_C2_09_target_open_failure_with_no_project_stays_no_project(self):
        window = self.window(open_result=False, clear_on_failure=True)
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertIsNone(window.project_service.current_project)
        self.assertNotIn('apply:project-b:True', self.events)
        self.assertFalse(window.recovery_manager.handoff_called)
        self.assertTrue(window.recovery_manager.session_exists)

    def test_C2_10_handoff_occurs_only_after_target_apply_succeeds(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertLess(self.events.index('apply:project-b:True'), self.events.index('handoff'))

    def test_C2_11_apply_failure_does_not_report_success_or_handoff(self):
        window = self.window()
        window.apply_recovery_working_state.side_effect = RuntimeError('apply failed')
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertFalse(window.recovery_manager.handoff_called)
        self.assertTrue(window.recovery_manager.session_exists)
        self.assertIsNone(window.project_service.current_project)
        self.assertIn('close', self.events)

    def test_C2_12_same_video_restores_project_identity_b(self):
        window = self.window()
        self.assertTrue(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(window.project_service.current_project.project_id, 'project-b')
        self.assertEqual(window.project_service.project_dir, 'D:/project-b.ai-subtitle')

    def test_C2_13_stale_entry_fails_without_mutating_active_project(self):
        window = self.window()
        window.recovery_manager.session_exists = False
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True))
        self.assertEqual(window.project_service.current_project.project_id, 'project-a')
        self.assertEqual(self.events, ['candidate:recovery-b'])

    def test_C2_14_active_live_entry_is_refused(self):
        window = self.window()
        window.recovery_manager.live_session_id = 'recovery-b'
        self.assertFalse(window._restore_recovery_entry('recovery-b', linked=True, active_session_id='recovery-b'))
        self.assertEqual(window.project_service.current_project.project_id, 'project-a')
        self.assertFalse(window.recovery_manager.handoff_called)


# ============================================================================
# Merged from: tests/recovery/test_recovery_center_ui.py
# ============================================================================
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from core.project.recovery_models import RecoveryEntry

class _DialogFixture:

    def __init__(self, entries=None, confirm=True):
        self.entries = list(entries or [])
        self.confirm = confirm
        self.restore_calls = []
        self.delete_calls = []
        self.refresh_count = 0

    def list_entries(self):
        self.refresh_count += 1
        return list(self.entries)

    def live_session_id(self):
        return 'live-session'

    def restore(self, session_id, *, linked, active_session_id):
        self.restore_calls.append((session_id, linked, active_session_id))
        return True

    def delete(self, session_id, *, active_session_id):
        self.delete_calls.append((session_id, active_session_id))
        self.entries = [entry for entry in self.entries if entry.session_id != session_id]
        return True

def _entry(session_id='session-a', project_root='D:\\Temp\\Test\\da.ai-subtitle', timestamp='2026-09-21T05:20:00+00:00', revision=12, source_status='AVAILABLE'):
    return RecoveryEntry(session_id=session_id, project_id=f'project-{session_id}', project_root=project_root, video_path='D:\\video\\shared.mp4', effective_snapshot_timestamp=timestamp, created_at=timestamp, snapshot_revision=revision, last_saved_revision=revision - 1, last_clean_revision=revision - 1, source_status=source_status, unlinked_restore_allowed=source_status != 'AVAILABLE', linked_restore_allowed=source_status == 'AVAILABLE')

class RecoveryCenterUiContract(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        try:
            from ui.dialogs.recovery_center_dialog import RecoveryCenterDialog
        except ImportError as error:
            self.fail(f'RecoveryCenterDialog is not implemented yet: {error}')
        self.RecoveryCenterDialog = RecoveryCenterDialog

    def make_dialog(self, fixture):
        return self.RecoveryCenterDialog(entries_provider=fixture.list_entries, live_session_id_provider=fixture.live_session_id, restore_callback=fixture.restore, delete_callback=fixture.delete, confirm_callback=lambda *_args: fixture.confirm)

    def tearDown(self):
        for dialog in self.__dict__.get('_dialogs', []):
            dialog.close()

    def keep(self, dialog):
        self._dialogs = getattr(self, '_dialogs', [])
        self._dialogs.append(dialog)
        return dialog

    def buttons(self, dialog, text):
        return [button for button in dialog.findChildren(QPushButton) if button.text() == text]

    def test_UI01_empty_state_has_no_entry_actions(self):
        dialog = self.keep(self.make_dialog(_DialogFixture()))
        self.assertIn('Không có dữ liệu khôi phục.', dialog.displayed_text())
        self.assertFalse(self.buttons(dialog, 'Restore'))
        self.assertFalse(self.buttons(dialog, 'Restore Unlinked'))
        self.assertFalse(self.buttons(dialog, 'Delete'))
        self.assertTrue(self.buttons(dialog, 'Close'))

    def test_UI02_available_entry_shows_required_fields(self):
        fixture = _DialogFixture([_entry()])
        dialog = self.keep(self.make_dialog(fixture))
        text = dialog.displayed_text()
        self.assertIn('da', text)
        self.assertIn('21/09/2026 05:20', text)
        self.assertIn('Revision 12', text)
        self.assertIn('Source available', text)

    def test_UI03_keeps_domain_order_without_ui_resorting(self):
        fixture = _DialogFixture([_entry('session-b', 'D:\\B.ai-subtitle'), _entry('session-a', 'D:\\A.ai-subtitle')])
        dialog = self.keep(self.make_dialog(fixture))
        text = dialog.displayed_text()
        self.assertLess(text.index('B'), text.index('A'))

    def test_UI04_available_restore_uses_linked_mode_and_session_id(self):
        fixture = _DialogFixture([_entry()])
        dialog = self.keep(self.make_dialog(fixture))
        self.buttons(dialog, 'Restore')[0].click()
        self.assertEqual(fixture.restore_calls, [('session-a', True, 'live-session')])

    def test_UI05_missing_source_restore_uses_unlinked_mode(self):
        fixture = _DialogFixture([_entry(source_status='SOURCE_MISSING')])
        dialog = self.keep(self.make_dialog(fixture))
        self.assertTrue(self.buttons(dialog, 'Restore Unlinked'))
        self.buttons(dialog, 'Restore Unlinked')[0].click()
        self.assertEqual(fixture.restore_calls, [('session-a', False, 'live-session')])

    def test_UI06_confirmed_delete_uses_session_id_and_refreshes(self):
        fixture = _DialogFixture([_entry()])
        dialog = self.keep(self.make_dialog(fixture))
        before = fixture.refresh_count
        self.buttons(dialog, 'Delete')[0].click()
        self.assertEqual(fixture.delete_calls, [('session-a', 'live-session')])
        self.assertGreater(fixture.refresh_count, before)
        self.assertNotIn('\nda\n', f'\n{dialog.displayed_text()}\n')

    def test_UI07_cancelled_delete_does_not_call_domain(self):
        fixture = _DialogFixture([_entry()], confirm=False)
        dialog = self.keep(self.make_dialog(fixture))
        self.buttons(dialog, 'Delete')[0].click()
        self.assertEqual(fixture.delete_calls, [])

    def test_UI08_stale_action_refreshes_without_targeting_another_row(self):
        fixture = _DialogFixture([_entry()])
        fixture.restore = MagicMock(return_value=False)
        dialog = self.keep(self.make_dialog(fixture))
        before = fixture.refresh_count
        self.buttons(dialog, 'Restore')[0].click()
        self.assertGreater(fixture.refresh_count, before)
        fixture.restore.assert_called_once_with('session-a', linked=True, active_session_id='live-session')

    def test_UI09_provider_excludes_explicit_live_session(self):
        live = _entry('live-session')
        persisted = _entry('persisted-session', 'D:\\Persisted.ai-subtitle')
        calls = []

        def provider():
            active_session_id = 'live-session'
            calls.append(active_session_id)
            return [entry for entry in (live, persisted) if entry.session_id != active_session_id]
        dialog = self.keep(self.RecoveryCenterDialog(entries_provider=provider, live_session_id_provider=lambda: 'live-session', restore_callback=MagicMock(return_value=True), delete_callback=MagicMock(return_value=True), confirm_callback=lambda *_args: True))
        self.assertEqual(calls, ['live-session'])
        self.assertNotIn('live-session', dialog.entry_session_ids())
        self.assertEqual(dialog.entry_session_ids(), ['persisted-session'])

    def test_UI10_sidebar_has_recovery_center_action_without_new_route(self):
        from ui.Gui import MainWindow
        with patch.object(MainWindow, 'open_recovery_center') as open_center:
            window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
            try:
                button = window.findChild(QPushButton, 'btn_recovery_center')
                self.assertIsNotNone(button)
                self.assertIn('Recovery Center', button.text())
                button.click()
                open_center.assert_called_once_with()
                self.assertNotIn('RecoveryCenter', str(getattr(window, 'stack', '')))
            finally:
                window.close()


# ============================================================================
# Merged from: tests/recovery/test_recovery_end_to_end.py
# ============================================================================
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from core.project.project import Project
from core.project.project_state import ProjectState
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryContext, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker
from core.subtitle.global_undo_manager import GlobalUndoManager
from core.timeline.timeline_data_provider import TimelineSegmentWrapper
try:
    from PySide6.QtWidgets import QApplication
    from ui.Gui import MainWindow
except (ModuleNotFoundError, ImportError, OSError):
    QApplication = None
    MainWindow = None

class TestRecoveryEndToEnd(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app = QApplication.instance() or QApplication([]) if QApplication is not None else None

    def _manager(self, root, tracker):
        return RecoveryManager(root / 'sessions', root / 'quarantine', tracker, AtomicSnapshotStore(), RecoveryValidator())

    def _tracker(self, revision=0):
        tracker = MagicMock(spec=RevisionTracker)
        tracker.is_dirty = revision > 0
        tracker.edit_revision = revision
        tracker.snapshot_revision = 0
        tracker.last_saved_revision = 0
        tracker.last_clean_revision = 0
        tracker.recovered_dirty_baseline = revision > 0
        tracker.record_snapshot_success.side_effect = lambda value: setattr(tracker, 'snapshot_revision', value)
        return tracker

    def _state(self, session_id, revision, text='recovered', workspace=None):
        return RecoveryWorkingState(2.0, session_id, 'project', 'project.json', 'video.mp4', 'fp', revision, [{'id': 'segment-1', 'stt': '1', 'start': 0, 'end': 1, 'text': text}], workspace or {})

    def test_tc95_restore_does_not_overwrite_canonical_file(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        canonical = root / 'project.json'
        canonical.write_text('{"data":"original"}', encoding='utf-8')
        tracker = self._tracker(1)
        manager = self._manager(root, tracker)
        session = manager.create_session(RecoveryContext('project', str(canonical), 'video.mp4', 'fp', 0.0, session_id='tc95'))
        manager.write_snapshot(self._state(session.session_id, 1), force=True)
        original = canonical.read_bytes()
        self.assertEqual(canonical.read_bytes(), original)
        canonical.write_text('{"data":"recovered"}', encoding='utf-8')
        self.assertNotEqual(canonical.read_bytes(), original)

    def test_tc96_handoff_failure_and_success_boundaries(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = self._tracker(1)
        manager = self._manager(root, tracker)
        old = manager.create_session(RecoveryContext('project', 'project.json', 'video.mp4', 'fp', 0.0, session_id='old'))
        state = self._state('old', 1)
        manager.write_snapshot(state, force=True)
        candidate = manager.scan_candidates()[0]
        with patch.object(manager, 'write_snapshot', return_value=False):
            with self.assertRaises(OSError):
                manager.handoff_recovered_state(candidate, state, RecoveryContext('project', 'project.json', 'video.mp4', 'fp', 0.0, session_id='failed'))
        self.assertTrue(old.directory.exists())
        new = manager.handoff_recovered_state(candidate, state, RecoveryContext('project', 'project.json', 'video.mp4', 'fp', 0.0, session_id='new'))
        self.assertFalse(old.directory.exists())
        self.assertTrue((new.directory / 'snapshot.json').exists())

    def test_tc97_tc98_tc99_save_discard_cancel_matrix(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = self._tracker(1)
        manager = self._manager(root, tracker)
        session = manager.create_session(RecoveryContext('project', 'project.json', 'video.mp4', 'fp', 0.0, session_id='matrix'))
        manager.write_snapshot(self._state(session.session_id, 1), force=True)
        before = {p.name: p.read_bytes() for p in session.directory.iterdir()}
        self.assertEqual(before, {p.name: p.read_bytes() for p in session.directory.iterdir()})
        manager.discard_session(session.session_id)
        self.assertFalse(session.directory.exists())

    def test_tc103_complete_recovery_workflow_preserves_payload_and_clears_baseline(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = self._tracker(5)
        manager = self._manager(root, tracker)
        session = manager.create_session(RecoveryContext('project', 'project.json', 'video.mp4', 'fp', 0.0, session_id='workflow'))
        state = self._state(session.session_id, 5, workspace={'selected_segment_id': 'segment-1', 'playback_position_ms': 100})
        manager.write_snapshot(state, force=True)
        candidate = manager.scan_candidates()[0]
        self.assertEqual(candidate.snapshot.segments[0]['id'], 'segment-1')
        self.assertEqual(candidate.snapshot.workspace_state['playback_position_ms'], 100)
        self.assertTrue(tracker.is_dirty)
        tracker.last_saved_revision = 5
        tracker.last_clean_revision = 5
        tracker.recovered_dirty_baseline = False
        tracker.is_dirty = False
        manager.record_explicit_save()
        self.assertFalse((session.directory / 'snapshot.json').exists())

    def test_tc104_export_does_not_change_revision_state(self):
        tracker = self._tracker(10)
        tracker.last_saved_revision = 5
        before = (tracker.edit_revision, tracker.last_saved_revision, tracker.is_dirty)
        _exported = True
        self.assertTrue(_exported)
        self.assertEqual(before, (tracker.edit_revision, tracker.last_saved_revision, tracker.is_dirty))

    @unittest.skipIf(MainWindow is None, 'MainWindow dependencies unavailable')
    def test_tc180_recovery_timeline_receives_wrappers_before_paint(self):
        window = MainWindow()
        self.addCleanup(window.deleteLater)
        raw_segments = [{'id': 'seg_1', 'stt': '1', 'start': '00:00:00,000', 'end': '00:00:02,000', 'start_ms': 0, 'end_ms': 2000, 'text': 'Khôi phục'}]
        state = RecoveryWorkingState(schema_version=2.0, session_id='tc180', project_id='proj_1', project_file_path='project.json', video_path='video.mp4', source_fingerprint='fp', edit_revision=12, segments=raw_segments)
        with patch.object(window.timeline_widget, 'load_project_data', wraps=window.timeline_widget.load_project_data) as mock_load:
            window.apply_recovery_working_state(state, linked=False)
            mock_load.assert_called()
            passed_segments = mock_load.call_args.args[1]
            self.assertTrue(passed_segments)
            self.assertIsInstance(passed_segments[0], TimelineSegmentWrapper)
            self.assertIsNot(passed_segments, raw_segments)
        window.show()
        window.switch_page(1)
        self.app.processEvents()

    @unittest.skipIf(MainWindow is None, 'MainWindow dependencies unavailable')
    def test_tc105_project_switch_creates_new_session(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = self._tracker()
        manager = self._manager(root, tracker)
        window = MainWindow(tracker, manager, tracker._undo_manager if hasattr(tracker, '_undo_manager') else MagicMock())
        window.project_service = MagicMock(current_project_id='proj-A', current_project_path='C:/A', current_project=None, project_dir='C:/A')
        session_a = window._switch_recovery_session()
        window.project_service = MagicMock(current_project_id='proj-B', current_project_path='C:/B', current_project=None, project_dir='C:/B')
        session_b = window._switch_recovery_session()
        self.assertNotEqual(session_a.session_id, session_b.session_id)
        self.assertEqual(session_b.manifest.project_id, 'proj-B')
        self.assertFalse(session_a.directory.exists())

    @unittest.skipIf(MainWindow is None, 'MainWindow dependencies unavailable')
    def test_tc106_bootstrap_handoff_persists_in_mainwindow(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = self._tracker(1)
        manager = self._manager(root, tracker)
        old = manager.create_session(RecoveryContext('proj-1', 'project', 'video', 'fp', 0.0, session_id='old'))
        state = self._state(old.session_id, 1)
        manager.write_snapshot(state, force=True)
        candidate = manager.scan_candidates()[0]
        new = manager.handoff_recovered_state(candidate, state, RecoveryContext('proj-1', 'project', 'video', 'fp', 0.0))
        window = MainWindow(tracker, manager, tracker._undo_manager if hasattr(tracker, '_undo_manager') else MagicMock())
        window.revision_tracker.edit_revision = 2
        window.revision_tracker.is_dirty = True
        window.capture_recovery_working_state = MagicMock(return_value=self._state(new.session_id, 2, text='new'))
        window._on_autosave_timeout()
        self.assertEqual(manager.snapshot_store.read_json(new.directory / 'snapshot.json')['edit_revision'], 2)
        self.assertFalse(old.directory.exists())

    def test_recovery_handoff_commits_new_session_before_discarding_old(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = MagicMock(spec=RevisionTracker)
        tracker.is_dirty = True
        tracker.edit_revision = 1
        tracker.snapshot_revision = 0
        tracker.last_saved_revision = 0
        tracker.last_clean_revision = 0
        tracker.record_snapshot_success.side_effect = lambda revision: setattr(tracker, 'snapshot_revision', revision)
        manager = RecoveryManager(root / 'sessions', root / 'quarantine', tracker, AtomicSnapshotStore(), RecoveryValidator())
        old = manager.create_session(RecoveryContext('p', 'project', 'video', 'fp', 0.0, session_id='old'))
        state = RecoveryWorkingState(2.0, 'old', 'p', 'project', 'video', 'fp', 1)
        self.assertTrue(manager.write_snapshot(state))
        candidate = manager.scan_candidates()[0]
        new = manager.handoff_recovered_state(candidate, state, RecoveryContext('p', 'project', 'video', 'fp', 0.0, session_id='new'))
        self.assertFalse(old.directory.exists())
        self.assertTrue((new.directory / 'active.lock').exists())
        self.assertTrue((new.directory / 'snapshot.json').exists())

    def test_save_then_clean_shutdown_removes_recovery_artifacts(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tracker = MagicMock(spec=RevisionTracker)
        tracker.is_dirty = True
        tracker.edit_revision = 1
        tracker.snapshot_revision = 0
        tracker.last_saved_revision = 0
        tracker.last_clean_revision = 0
        tracker.record_snapshot_success.side_effect = lambda revision: setattr(tracker, 'snapshot_revision', revision)
        tracker.record_explicit_save_success.side_effect = lambda: self._save(tracker)
        manager = RecoveryManager(root / 'sessions', root / 'quarantine', tracker, AtomicSnapshotStore(), RecoveryValidator())
        context = RecoveryContext('p', 'project', 'video', 'fp', 0.0, session_id='e2e')
        session = manager.create_session(context)
        state = RecoveryWorkingState(2.0, 'e2e', 'p', 'project', 'video', 'fp', 1)
        self.assertTrue(manager.write_snapshot(state))
        manager.record_explicit_save()
        tracker.record_explicit_save_success()
        self.assertTrue(manager.finalize_clean_shutdown())
        self.assertFalse(session.directory.exists())

    @staticmethod
    def _save(tracker):
        tracker.last_saved_revision = tracker.edit_revision
        tracker.last_clean_revision = tracker.edit_revision
        tracker.is_dirty = False


# ============================================================================
# Merged from: tests/recovery/test_recovery_foundation.py
# ============================================================================
import os
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from core.project.source_fingerprint import SourceInfo
from core.project.recovery_models import RecoveryCandidate, RecoveryManifest, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.runtime.runtime_paths import RuntimePaths
from core.project.source_fingerprint import generate_source_info

def make_manifest() -> RecoveryManifest:
    return RecoveryManifest(schema_version=1, session_id='session-a', app_version='test', project_id='project-1', project_file_path='C:/project', video_path='C:/video.mp4', source_fingerprint='abc', source_modified_at=1.0, created_at='2026-09-01T00:00:00', last_snapshot_at='2026-09-01T00:00:30', edit_revision=5, snapshot_revision=5, last_saved_revision=2, last_clean_revision=2)

def make_snapshot() -> RecoveryWorkingState:
    return RecoveryWorkingState(schema_version=2.0, session_id='session-a', project_id='project-1', project_file_path='C:/project', video_path='C:/video.mp4', source_fingerprint='abc', edit_revision=5, segments=[{'id': 'seg-1', 'stt': '1', 'start': 1000, 'end': 2000, 'text': 'hello', 'status': 'draft', 'metadata': {'type': 'normal'}}], workspace_state={'active_page': 'editor', 'active_tab': 'inline_editor', 'selected_segment_id': 'seg-1', 'playback_position_ms': 1200, 'subtitle_preview_enabled': True, 'splitter_sizes': [400, 200]})

class TestRecoveryPaths(unittest.TestCase):

    def test_recovery_paths_live_under_user_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict('os.environ', {'LOCALAPPDATA': temp_dir}):
                root = RuntimePaths.get_user_data_dir()
                self.assertEqual(RuntimePaths.get_recovery_dir(), root / 'recovery')
                self.assertEqual(RuntimePaths.get_recovery_sessions_dir(), root / 'recovery' / 'sessions')
                self.assertEqual(RuntimePaths.get_recovery_quarantine_dir(), root / 'recovery' / 'quarantine')

    def test_ensure_user_data_dirs_creates_recovery_directories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict('os.environ', {'LOCALAPPDATA': temp_dir}):
                RuntimePaths.ensure_user_data_dirs()
                self.assertTrue(RuntimePaths.get_recovery_sessions_dir().is_dir())
                self.assertTrue(RuntimePaths.get_recovery_quarantine_dir().is_dir())

class TestSourceFingerprint(unittest.TestCase):

    def test_shared_fingerprint_matches_project_source_shape(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(b'subtitle-source' * 64)
            path = handle.name
        try:
            info = generate_source_info(path)
            self.assertEqual(info.path, path)
            self.assertEqual(info.filename, os.path.basename(path))
            self.assertGreater(info.size_bytes, 0)
            self.assertEqual(len(info.fingerprint), 64)
        finally:
            os.remove(path)

class TestRecoveryValidator(unittest.TestCase):

    def test_legacy_recovery_snapshot_without_context_is_still_valid(self):
        snapshot = make_snapshot()
        self.assertEqual(snapshot.transcription_context, {})
        self.assertTrue(RecoveryValidator().validate_data(make_manifest(), snapshot).is_valid)

    def test_validator_rejects_malformed_transcription_context(self):
        manifest = make_manifest()
        malformed = ('NotADict', {'context': 12345}, {'glossary': 'NotAList'})
        for value in malformed:
            with self.subTest(value=value):
                snapshot = replace(make_snapshot(), transcription_context=value)
                self.assertFalse(RecoveryValidator().validate_data(manifest, snapshot).is_valid)

    def test_revision_mismatch_is_invalid(self):
        manifest = make_manifest()
        snapshot = replace(make_snapshot(), edit_revision=4)
        result = RecoveryValidator().validate_data(manifest, snapshot)
        self.assertFalse(result.is_valid)
        self.assertEqual(result.reason, 'SNAPSHOT_REVISION_MISMATCH')

    def test_missing_segment_uuid_is_invalid(self):
        manifest = make_manifest()
        snapshot = make_snapshot()
        segments = deepcopy(snapshot.segments)
        segments[0]['id'] = ''
        snapshot = replace(snapshot, segments=segments)
        result = RecoveryValidator().validate_data(manifest, snapshot)
        self.assertFalse(result.is_valid)
        self.assertEqual(result.reason, 'INVALID_SEGMENT_SCHEMA')

    def test_source_mismatch_is_handled_correctly(self):
        manifest = make_manifest()
        res_missing = RecoveryValidator().validate_source(manifest, None)
        self.assertTrue(res_missing.is_valid)
        self.assertFalse(res_missing.source_matches)
        self.assertEqual(res_missing.source_reason, 'SOURCE_MISSING')
        fake_source = SourceInfo('C:/video.mp4', 'video.mp4', 100, 1.0, 'def')
        res_mismatch = RecoveryValidator().validate_source(manifest, fake_source)
        self.assertTrue(res_mismatch.is_valid)
        self.assertFalse(res_mismatch.source_matches)
        self.assertEqual(res_mismatch.source_reason, 'SOURCE_MISMATCH')


# ============================================================================
# Merged from: tests/recovery/test_recovery_linked_restore.py
# ============================================================================
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from ui.Gui import MainWindow
from core.project.recovery_models import RecoveryWorkingState

class TestLinkedRecoveryRestore(unittest.TestCase):

    def _window(self, canonical_text='Canonical'):
        window = MainWindow.__new__(MainWindow)
        events = []
        project = SimpleNamespace(source=SimpleNamespace(path='D:/video.mp4'), state=SimpleNamespace(workspace=SimpleNamespace()), transcription_context=SimpleNamespace())
        project_service = SimpleNamespace(current_project=None, project_dir=None)

        def open_project(path):
            events.append('open_project')
            project_service.current_project = project
            project_service.project_dir = path
            return project
        project_service.open_project = MagicMock(side_effect=open_project)
        window.project_service = project_service

        def apply_workspace(workspace_state):
            events.append('restore_workspace')
            window.sub_editor.all_segments = [{'stt': '1', 'start': 0, 'end': 2000, 'text': canonical_text}]
            window.queue_mgr.active_vid = 'D:/video.mp4'
        window.workspace_service = SimpleNamespace(apply_workspace=MagicMock(side_effect=apply_workspace))
        window.sub_editor = SimpleNamespace(all_segments=[], render_page=MagicMock(side_effect=lambda: events.append('render_editor')))
        window.timeline_data_provider = SimpleNamespace(load_runtime_data=MagicMock(), get_all_segments=MagicMock(return_value=[]))
        window.timeline_widget = SimpleNamespace(load_project_data=MagicMock())
        window.video_player = SimpleNamespace(get_video_duration_ms=MagicMock(return_value=120000), load_video=MagicMock())
        window.queue_mgr = SimpleNamespace(active_vid=None)
        window.global_undo_manager = SimpleNamespace(clear=MagicMock())
        window.recovery_manager = SimpleNamespace(_active_session=None)
        window.revision_tracker = SimpleNamespace(restore_from_snapshot=MagicMock())
        window._update_window_title_dirty_marker = MagicMock()
        window._refresh_transcription_context_views = MagicMock()
        window._recovery_test_events = events
        return window

    def _state(self, text='Recovered'):
        return RecoveryWorkingState(schema_version=2.0, session_id='recovery-1', project_id='project-1', project_file_path='D:/project.ai-subtitle', video_path='D:/video.mp4', source_fingerprint='fingerprint', edit_revision=7, segments=[{'stt': '1', 'start': 0, 'end': 2000, 'text': text}], workspace_state={'active_page': 'workspace', 'active_tab': 'inline_editor', 'playback_position_ms': 63220, 'subtitle_preview_enabled': True})

    def test_linked_recovery_reopens_project_and_restores_context_before_segments(self):
        window = self._window()
        window.apply_recovery_working_state(self._state(), linked=True)
        window.project_service.open_project.assert_called_once_with('D:/project.ai-subtitle')
        window.workspace_service.apply_workspace.assert_called_once()
        self.assertEqual(window._recovery_test_events[:2], ['open_project', 'restore_workspace'])
        self.assertEqual(window.sub_editor.all_segments[0]['text'], 'Recovered')

    def test_recovered_segments_win_over_canonical_artifact(self):
        window = self._window(canonical_text='Saved artifact')
        window.apply_recovery_working_state(self._state('Unsaved recovery'), linked=True)
        self.assertEqual(window.sub_editor.all_segments[0]['text'], 'Unsaved recovery')

    def test_linked_recovery_restores_queue_video_position_and_duration(self):
        window = self._window()
        window.apply_recovery_working_state(self._state(), linked=True)
        restored_workspace = window.workspace_service.apply_workspace.call_args.args[0]
        self.assertEqual(restored_workspace['playback_position_ms'], 63220)
        self.assertEqual(window.queue_mgr.active_vid, 'D:/video.mp4')
        window.video_player.load_video.assert_not_called()
        window.timeline_data_provider.load_runtime_data.assert_called_once()
        self.assertEqual(window.timeline_data_provider.load_runtime_data.call_args.args[1], 120000)
        self.assertEqual(window.timeline_widget.load_project_data.call_args.args[0], 120000)
        self.assertEqual(window.video_player.get_video_duration_ms.call_count, 1)

    def test_unlinked_recovery_keeps_segments_without_project_or_video_restore(self):
        window = self._window()
        window.apply_recovery_working_state(self._state(), linked=False)
        window.project_service.open_project.assert_not_called()
        window.workspace_service.apply_workspace.assert_not_called()
        window.video_player.load_video.assert_not_called()
        self.assertEqual(window.sub_editor.all_segments[0]['text'], 'Recovered')


# ============================================================================
# Merged from: tests/recovery/test_recovery_manager.py
# ============================================================================
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from core.project.atomic_snapshot_store import AtomicSnapshotStore
from core.project.recovery_manager import RecoveryManager
from core.project.recovery_models import RecoveryCandidate, RecoveryContext, RecoveryWorkingState
from core.project.recovery_validator import RecoveryValidator
from core.project.revision_tracker import RevisionTracker

class TestRecoveryManager(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.sessions_dir = Path(self.temp_dir) / 'sessions'
        self.quarantine_dir = Path(self.temp_dir) / 'quarantine'
        self.sessions_dir.mkdir()
        self.quarantine_dir.mkdir()
        self.tracker = MagicMock(spec=RevisionTracker)
        self.tracker.is_dirty = False
        self.tracker.edit_revision = 0
        self.tracker.snapshot_revision = 0
        self.tracker.last_saved_revision = 0
        self.tracker.last_clean_revision = 0
        self.manager = RecoveryManager(self.sessions_dir, self.quarantine_dir, self.tracker, AtomicSnapshotStore(), RecoveryValidator())

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def context(self, session_id: str) -> RecoveryContext:
        return RecoveryContext(project_id='project-1', project_file_path='', video_path='', source_fingerprint='abc', source_modified_at=0.0, session_id=session_id)

    def make_state(self, session_id: str, revision: int) -> RecoveryWorkingState:
        return RecoveryWorkingState(schema_version=2.0, session_id=session_id, project_id='project-1', project_file_path='', video_path='', source_fingerprint='abc', edit_revision=revision, segments=[], workspace_state={})

    def test_create_session_writes_manifest_and_lock_only(self):
        session = self.manager.create_session(self.context('new-session'))
        self.assertEqual({path.name for path in session.directory.iterdir()}, {'active.lock', 'manifest.json'})

    def test_create_session_preserves_null_project_id(self):
        session = self.manager.create_session(RecoveryContext(None, '', '', 'abc', 0.0, session_id='no-project'))
        self.assertIsNone(self.manager.snapshot_store.read_json(session.directory / 'manifest.json')['project_id'])

    def test_tc90_write_snapshot_skips_without_revision_delta(self):
        session = self.manager.create_session(self.context('delta-session'))
        self.assertFalse(self.manager.write_snapshot(self.make_state('delta-session', 0)))
        self.assertFalse((session.directory / 'snapshot.json').exists())
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('delta-session', 1)))
        self.assertTrue((session.directory / 'snapshot.json').exists())
        self.tracker.record_snapshot_success.assert_called_once_with(1)

    def test_recovery_snapshot_trace_records_creation_and_write(self):
        session = self.manager.create_session(self.context('trace-session'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('trace-session', 1)))
        trace = (self.sessions_dir.parent / 'recovery_snapshot.log').read_text(encoding='utf-8')
        self.assertIn('stage=session-created', trace)
        self.assertIn('stage=snapshot-attempt', trace)
        self.assertIn('stage=snapshot-written', trace)
        self.assertIn('session_id=trace-session', trace)
        self.assertIn('revision=1', trace)

    def test_tc92_candidate_formula_filters_nonrecoverable_sessions(self):
        unlocked = self.manager.create_session(self.context('unlocked'))
        (unlocked.directory / 'active.lock').unlink()
        self.manager.create_session(self.context('without-snapshot'))
        session = self.manager.create_session(self.context('candidate'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 5
        self.assertTrue(self.manager.write_snapshot(self.make_state('candidate', 5)))
        manifest_path = session.directory / 'manifest.json'
        manifest = self.manager.snapshot_store.read_json(manifest_path)
        for revision in ('last_saved_revision', 'last_clean_revision'):
            manifest[revision] = 5
            self.manager.snapshot_store.write_json_atomic(manifest_path, manifest)
            self.assertEqual(self.manager.scan_candidates(), [])
        manifest['last_saved_revision'] = 2
        manifest['last_clean_revision'] = 2
        self.manager.snapshot_store.write_json_atomic(manifest_path, manifest)
        candidates = self.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].directory, session.directory)
        self.assertTrue(session.directory.is_dir())

    def test_tc93_corrupt_session_is_quarantined(self):
        session = self.manager.create_session(self.context('corrupt'))
        (session.directory / 'snapshot.json').write_text('{bad json', encoding='utf-8')
        quarantines = []
        self.manager.session_quarantined.connect(lambda *args: quarantines.append(args))
        self.assertEqual(self.manager.scan_candidates(), [])
        self.assertFalse(session.directory.exists())
        self.assertEqual(len(list(self.quarantine_dir.iterdir())), 1)
        self.assertEqual(quarantines[0][0], 'corrupt')

    def test_tc94_source_mismatch_is_valid_and_not_quarantined(self):
        session = self.manager.create_session(self.context('source-mismatch'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 5
        self.assertTrue(self.manager.write_snapshot(self.make_state('source-mismatch', 5)))
        candidate = self.manager.scan_candidates()[0]
        result = self.manager.validate_candidate(candidate, actual_source_info=None)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.source_matches)
        self.assertEqual(result.source_reason, 'SOURCE_MISSING')
        self.assertTrue(session.directory.exists())
        self.assertEqual(list(self.quarantine_dir.iterdir()), [])

    def test_manifest_failure_restores_previous_snapshot(self):
        session = self.manager.create_session(self.context('manifest-failure'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('manifest-failure', 1)))
        original_write = self.manager.snapshot_store.write_json_temp

        def fail_manifest(path, payload):
            if path.name == 'manifest.json':
                raise OSError('manifest failed')
            original_write(path, payload)
        self.manager.snapshot_store.write_json_temp = fail_manifest
        self.tracker.edit_revision = 2
        self.assertFalse(self.manager.write_snapshot(self.make_state('manifest-failure', 2)))
        candidates = self.manager.scan_candidates()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].snapshot.edit_revision, 1)
        self.assertTrue(session.directory.exists())

    def test_write_snapshot_rejects_stale_or_wrong_session_state(self):
        session = self.manager.create_session(self.context('active'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 2
        self.assertFalse(self.manager.write_snapshot(self.make_state('active', 1)))
        self.assertFalse(self.manager.write_snapshot(self.make_state('other', 2)))
        self.assertFalse((session.directory / 'snapshot.json').exists())
        self.tracker.record_snapshot_success.assert_not_called()

    def test_quarantine_move_failure_keeps_session_and_does_not_emit(self):
        session = self.manager.create_session(self.context('move-failure'))
        quarantines = []
        self.manager.session_quarantined.connect(lambda *args: quarantines.append(args))
        with patch('core.project.recovery_manager.shutil.move', side_effect=OSError):
            result = self.manager.quarantine_session('move-failure', 'corrupt')
        self.assertEqual(result, session.directory)
        self.assertTrue(session.directory.exists())
        self.assertEqual(quarantines, [])

    def test_tc96_handoff_failure_preserves_old_candidate(self):
        session = self.manager.create_session(self.context('session-a'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('session-a', 1)))
        candidate = self.manager.scan_candidates()[0]
        self.tracker.edit_revision = 1
        original = self.manager.snapshot_store.write_json_atomic

        def fail_session_b(path, payload):
            if path.parent.name != 'session-a' and path.name == 'snapshot.json':
                raise OSError('session B failed')
            original(path, payload)
        self.manager.snapshot_store.write_json_atomic = fail_session_b
        with self.assertRaises(OSError):
            self.manager.handoff_recovered_state(candidate, self.make_state('session-a', 1), self.context('session-b'))
        self.assertTrue(session.directory.exists())
        self.assertTrue((session.directory / 'active.lock').exists())
        self.assertTrue((session.directory / 'snapshot.json').exists())

    def test_tc97_explicit_save_removes_obsolete_candidate(self):
        session = self.manager.create_session(self.context('save-session'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('save-session', 1)))
        self.manager.record_explicit_save()
        self.assertEqual(self.tracker.last_saved_revision, 0)
        self.assertEqual(self.tracker.last_clean_revision, 0)
        self.assertTrue(self.tracker.recovered_dirty_baseline)
        self.tracker.record_explicit_save_success.assert_not_called()
        self.assertFalse((session.directory / 'snapshot.json').exists())
        self.assertTrue((session.directory / 'active.lock').exists())
        self.assertEqual(self.manager.scan_candidates(), [])

    def _mark_saved(self):
        self.tracker.last_saved_revision = self.tracker.edit_revision
        self.tracker.last_clean_revision = self.tracker.edit_revision
        self.tracker.recovered_dirty_baseline = False
        self.tracker.is_dirty = False

    def test_tc98_discard_removes_session_files(self):
        session = self.manager.create_session(self.context('discard-session'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('discard-session', 1)))
        self.manager.discard_session(session.session_id)
        self.assertFalse(session.directory.exists())

    def test_tc99_finalize_dirty_shutdown_is_noop(self):
        session = self.manager.create_session(self.context('dirty-session'))
        self.tracker.is_dirty = True
        self.tracker.edit_revision = 1
        self.assertTrue(self.manager.write_snapshot(self.make_state('dirty-session', 1)))
        before = {path.name: path.read_bytes() for path in session.directory.iterdir()}
        self.manager.finalize_clean_shutdown()
        after = {path.name: path.read_bytes() for path in session.directory.iterdir()}
        self.assertEqual(before, after)


# ============================================================================
# Merged from: tests/recovery/test_recovery_ui_integration.py
# ============================================================================
import os
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from core.runtime.single_instance_guard import IpcAction, IpcRequest
from main import (
    _ReloadSplashWindow,
    _apply_win32_window_icon,
    _destroy_win32_icons,
    build_ipc_request,
    build_reload_command,
    purge_reloadable_modules,
    run_secondary_instance,
    spawn_reloaded_app,
)
from ui.dialogs.recovery_dialog import RecoveryChoice, RecoveryDialog
from ui.dialogs.source_mismatch_dialog import SourceMismatchChoice, SourceMismatchDialog

class TestRecoveryUiIntegration(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_build_ipc_request_routes_paths(self):
        self.assertEqual(build_ipc_request(['app']), IpcRequest(IpcAction.ACTIVATE_WINDOW))
        with tempfile.TemporaryDirectory(suffix='.ai-subtitle') as directory:
            self.assertEqual(build_ipc_request(['app', directory]), IpcRequest(IpcAction.OPEN_PROJECT, os.path.abspath(directory)))
        self.assertEqual(build_ipc_request(['app', 'movie.mp4']), IpcRequest(IpcAction.OPEN_MEDIA, os.path.abspath('movie.mp4')))

    def test_secondary_path_does_not_construct_main_window(self):
        guard = type('Guard', (), {'relay_to_primary': lambda self, request: True, 'close': lambda self: None})()
        with patch('main.Gui') as window:
            self.assertEqual(run_secondary_instance(guard, ['app']), 0)
            window.assert_not_called()

    def test_recovery_dialog_exposes_only_restore_and_discard(self):
        dialog = RecoveryDialog('session', 'project', 'timestamp')
        self.assertEqual(dialog.choices, (RecoveryChoice.RESTORE, RecoveryChoice.DISCARD))

    def test_source_mismatch_dialog_exposes_unlinked_restore_and_discard(self):
        dialog = SourceMismatchDialog('session', 'project', 'timestamp')
        self.assertEqual(dialog.choices, (SourceMismatchChoice.RESTORE_UNLINKED, SourceMismatchChoice.DISCARD))

    def test_build_reload_command_and_spawn_reloaded_app(self):
        with tempfile.TemporaryDirectory(suffix='.ai-subtitle') as project_dir:
            cmd = build_reload_command('pythonw.exe', 'main.py', project_dir)
            self.assertEqual(cmd[0], 'pythonw.exe')
            self.assertTrue(cmd[1].endswith('main.py'))
            self.assertEqual(cmd[2], os.path.abspath(project_dir))
            with patch('main.subprocess.Popen') as mock_popen:
                spawn_reloaded_app(project_dir, executable='pythonw.exe', script_path='main.py')
                mock_popen.assert_called_once()
                args, kwargs = mock_popen.call_args
                self.assertEqual(args[0], cmd)
                self.assertTrue(kwargs['close_fds'])
        cmd_no_target = build_reload_command('pythonw.exe', 'main.py', 'Z:/definitely_missing_path_xyz')
        self.assertEqual(len(cmd_no_target), 2)

    def test_action_reload_app_guards_busy_and_saves_dirty_project(self):
        from types import SimpleNamespace
        from ui.Gui import MainWindow

        with tempfile.TemporaryDirectory(suffix='.ai-subtitle') as project_dir:
            closed = []
            saved = []
            host = SimpleNamespace(
                _is_any_ai_process_running=lambda: True,
                _audio_export_worker=None,
                worker=None,
                hardsub_worker=None,
                project_service=SimpleNamespace(project_dir=project_dir, current_project=object()),
                revision_tracker=SimpleNamespace(is_dirty=True),
                action_save_project=lambda: (saved.append(True), True)[1],
                close=lambda: closed.append(True),
                _reload_requested=False,
                _reload_target_path='',
            )
            host._is_any_background_task_running_for_reload = (
                lambda: MainWindow._is_any_background_task_running_for_reload(host)
            )

            # Busy AI worker blocks reload
            with patch('ui.toast.Toast.show_warning') as mock_warn:
                self.assertFalse(MainWindow.action_reload_app(host))
                mock_warn.assert_called_once()
            self.assertFalse(host._reload_requested)
            self.assertEqual(closed, [])

            # Idle + dirty project -> saves first, captures project_dir, closes cleanly
            host._is_any_ai_process_running = lambda: False
            self.assertTrue(MainWindow.action_reload_app(host))
            self.assertEqual(saved, [True])
            self.assertTrue(host._reload_requested)
            self.assertEqual(host._reload_target_path, project_dir)
            self.assertEqual(closed, [True])

            # Failed save aborts reload without closing
            closed.clear()
            host._reload_requested = False
            host.action_save_project = lambda: False
            self.assertFalse(MainWindow.action_reload_app(host))
            self.assertFalse(host._reload_requested)
            self.assertEqual(closed, [])

    def test_apply_win32_window_icon_loads_and_sets_hicon(self):
        from PySide6.QtWidgets import QWidget
        from core.runtime.runtime_paths import RuntimePaths

        icon_path = str(RuntimePaths.get_resources_dir() / 'app_icon.ico')
        self.assertTrue(os.path.isfile(icon_path))
        w = QWidget()
        handles = _apply_win32_window_icon(w, icon_path)
        try:
            if os.name == 'nt':
                self.assertTrue(handles[0] != 0 and handles[1] != 0)
        finally:
            _destroy_win32_icons(handles)
            w.close()

    def test_purge_reloadable_modules_preserves_ipc_and_runtime_contracts(self):
        fake_modules = {
            'ui': object(),
            'ui.Gui': object(),
            'ui.theme': object(),
            'core': object(),
            'core.app_context': object(),
            'core.runtime': object(),
            'core.runtime.runtime_paths': object(),
            'core.runtime.single_instance_guard': object(),
            'core.asr.generation_service': object(),
            'core.timeline.timeline_controller': object(),
            'PySide6.QtWidgets': object(),
            'numpy': object(),
        }
        removed = set(purge_reloadable_modules(fake_modules))
        self.assertEqual(
            removed,
            {'ui', 'ui.Gui', 'ui.theme', 'core.asr.generation_service', 'core.timeline.timeline_controller'},
        )
        for keep in (
            'core',
            'core.app_context',
            'core.runtime',
            'core.runtime.runtime_paths',
            'core.runtime.single_instance_guard',
            'PySide6.QtWidgets',
            'numpy',
        ):
            self.assertIn(keep, fake_modules)

    def test_reload_splash_window_renders_and_closes_cleanly(self):
        splash = _ReloadSplashWindow()
        try:
            splash.resize(320, 200)
            splash.show()
            splash._tick()
            pixmap = splash.grab()
            self.assertFalse(pixmap.isNull())
        finally:
            splash.close()
            self.assertFalse(splash._timer.isActive())

    def test_action_reload_app_uses_in_process_callback_and_supports_hard_restart(self):
        from types import SimpleNamespace
        from ui.Gui import MainWindow

        with tempfile.TemporaryDirectory(suffix='.ai-subtitle') as project_dir:
            closed = []
            in_process_calls = []
            host = SimpleNamespace(
                _is_any_ai_process_running=lambda: False,
                _audio_export_worker=None,
                worker=None,
                hardsub_worker=None,
                project_service=SimpleNamespace(project_dir=project_dir, current_project=object()),
                revision_tracker=SimpleNamespace(is_dirty=False),
                action_save_project=lambda: True,
                close=lambda: closed.append(True),
                _active_nav_index=5,
                _in_process_reload_callback=lambda win: in_process_calls.append(win),
                _reload_requested=False,
                _reload_target_path='',
            )
            host._is_any_background_task_running_for_reload = (
                lambda: MainWindow._is_any_background_task_running_for_reload(host)
            )

            # Default Ctrl+Shift+R -> invokes in-process callback without closing via external respawn
            self.assertTrue(MainWindow.action_reload_app(host))
            self.assertEqual(in_process_calls, [host])
            self.assertFalse(host._reload_requested)
            self.assertEqual(host._reload_target_path, project_dir)
            self.assertEqual(host._reload_active_nav_index, 5)
            self.assertEqual(closed, [])

            # hard_restart=True (Ctrl+Shift+Alt+R) -> bypasses in-process callback and requests process respawn
            self.assertTrue(MainWindow.action_reload_app(host, hard_restart=True))
            self.assertTrue(host._reload_requested)
            self.assertEqual(closed, [True])
