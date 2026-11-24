# -*- coding: utf-8 -*-


# ============================================================================
# Merged from: tests/core/test_c5_production_action_path.py
# ============================================================================
import sys
import unittest
from unittest.mock import MagicMock
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from core.guidance.models import TourState
from ui.Gui import MainWindow

class TestC5ProductionActionPath(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _wait_until(self, predicate, timeout_ms=1500):
        for _ in range(timeout_ms // 10):
            self.app.processEvents()
            if predicate():
                return
            QTest.qWait(10)
        self.fail('Timed out waiting for production tour state')

    def _advance_info_step(self, step_id):
        self._wait_until(lambda: self.window.tour_engine.current_step() is not None and self.window.tour_engine.current_step().step_id == step_id and (self.window.tour_engine.state() is TourState.SHOWING_INFO))
        self.window.tour_engine.next()
        self.app.processEvents()

    def test_real_click_advances_production_action_and_navigates(self):
        self.assertTrue(self.window.tour_engine.start('getting_started'))
        self._advance_info_step('welcome')
        self._advance_info_step('dashboard_overview')
        self._advance_info_step('create_project_entry')
        self._wait_until(lambda: self.window.tour_engine.current_step() is not None and self.window.tour_engine.current_step().step_id == 'open_video_workspace' and (self.window.tour_engine.state() is TourState.WAITING_ACTION))
        QTest.mouseClick(self.window.nav_btns[1], Qt.MouseButton.LeftButton)
        self._wait_until(lambda: self.window._active_nav_index == 1 and self.window.tour_engine.current_step() is not None and (self.window.tour_engine.current_step().step_id == 'subtitle_editor_overview'))
        self.assertEqual(self.window._active_nav_index, 1)
        self.assertEqual(self.window.tour_engine.current_step().step_id, 'subtitle_editor_overview')


# ============================================================================
# Merged from: tests/core/test_c5_production_anchor_bootstrap.py
# ============================================================================
import sys
import unittest
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication
from core.guidance.models import AnchorStatus
from ui.Gui import MainWindow

class TestC5ProductionAnchorBootstrap(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _assert_anchor_resolves_to(self, anchor_id, widget):
        resolution = self.window.tour_anchor_registry.resolve(anchor_id)
        self.assertEqual(resolution.status, AnchorStatus.RESOLVED, anchor_id)
        self.assertIs(self.window.tour_anchor_registry.get_widget(resolution.handle), widget)

    def test_production_semantic_anchors_resolve_to_live_widgets(self):
        self._assert_anchor_resolves_to('dashboard.root', self.window.page_dashboard)
        self._assert_anchor_resolves_to('dashboard.new_project', self.window.btn_new_project)
        self._assert_anchor_resolves_to('navigation.video_workspace', self.window.nav_btns[1])
        self.window.switch_page(1)
        self.app.processEvents()
        self._assert_anchor_resolves_to('workspace.subtitle_editor', self.window.sub_editor)
        self._assert_anchor_resolves_to('workspace.ai_generation', self.window.generation_panel)
        self.window.switch_page(5)
        self.app.processEvents()
        self._assert_anchor_resolves_to('export_center.root', self.window.page_export)


# ============================================================================
# Merged from: tests/core/test_c5_production_tour_contract.py
# ============================================================================
import json
import unittest
from pathlib import Path
from core.guidance.catalog import TourCatalog
from core.guidance.models import InteractionKind, TargetPolicy, TourStepType

class TestC5ProductionTourContract(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[2] / 'resources' / 'tutorials'
        cls.guide_path = cls.root / 'getting_started.json'

    def _load(self):
        raw = json.loads(self.guide_path.read_text(encoding='utf-8'))
        catalog = TourCatalog(self.root)
        guides = catalog.load_all()
        self.assertEqual(catalog.errors, ())
        self.assertEqual([guide.guide_id for guide in guides], ['getting_started'])
        guide = catalog.get_guide('getting_started')
        self.assertIsNotNone(guide)
        return (raw, guide)

    def test_tc257_identity_order_and_step_types(self):
        raw, guide = self._load()
        expected_ids = ['welcome', 'dashboard_overview', 'create_project_entry', 'open_video_workspace', 'subtitle_editor_overview', 'ai_workspace_overview', 'generation_demo', 'export_center_overview', 'finish']
        expected_types = [TourStepType.INFO, TourStepType.INFO, TourStepType.INFO, TourStepType.ACTION, TourStepType.INFO, TourStepType.INFO, TourStepType.DEMO, TourStepType.INFO, TourStepType.INFO]
        self.assertEqual(raw['guide_id'], 'getting_started')
        self.assertEqual(raw['content_version'], 2)
        self.assertEqual(guide.content_version, 2)
        self.assertEqual([step.step_id for step in guide.steps], expected_ids)
        self.assertEqual([step.step_type for step in guide.steps], expected_types)
        self.assertEqual(len(guide.steps), 9)
        self.assertEqual(guide.preconditions, ())
        self.assertTrue(all((step.preconditions == () for step in guide.steps)))

    def test_tc258_surfaces_anchors_policies_and_action_contract(self):
        _, guide = self._load()
        by_id = {step.step_id: step for step in guide.steps}
        self.assertEqual(by_id['welcome'].surface.route, 'dashboard')
        self.assertEqual(by_id['dashboard_overview'].surface.route, 'dashboard')
        self.assertEqual(by_id['create_project_entry'].surface.route, 'dashboard')
        self.assertEqual(by_id['open_video_workspace'].surface.route, 'dashboard')
        self.assertEqual(by_id['subtitle_editor_overview'].surface.route, 'workspace')
        self.assertIsNone(by_id['subtitle_editor_overview'].surface.subroute)
        self.assertEqual(by_id['ai_workspace_overview'].surface.route, 'workspace')
        self.assertEqual(by_id['ai_workspace_overview'].surface.subroute, 'generate')
        self.assertEqual(by_id['generation_demo'].surface.route, 'workspace')
        self.assertEqual(by_id['generation_demo'].surface.subroute, 'generate')
        self.assertEqual(by_id['export_center_overview'].surface.route, 'export_center')
        self.assertIsNone(by_id['finish'].surface)
        expected_anchors = {'dashboard_overview': 'dashboard.root', 'create_project_entry': 'dashboard.new_project', 'open_video_workspace': 'navigation.video_workspace', 'subtitle_editor_overview': 'workspace.subtitle_editor', 'ai_workspace_overview': 'workspace.ai_generation', 'export_center_overview': 'export_center.root'}
        self.assertEqual({step_id: by_id[step_id].anchor for step_id in expected_anchors}, expected_anchors)
        action = by_id['open_video_workspace']
        self.assertEqual(action.target_policy, TargetPolicy.REQUIRED)
        self.assertEqual(action.interaction.kind, InteractionKind.CLICK)
        self.assertFalse(action.safety.allow_back)
        self.assertFalse(by_id['subtitle_editor_overview'].safety.allow_back)
        for step_id in ('dashboard_overview', 'create_project_entry', 'subtitle_editor_overview', 'ai_workspace_overview', 'export_center_overview'):
            self.assertEqual(by_id[step_id].target_policy, TargetPolicy.FALLBACK_TO_INFO)
        self.assertEqual([step.step_id for step in guide.steps if step.step_type is TourStepType.ACTION], ['open_video_workspace'])

    def test_tc259_demo_source_and_runtime_contract(self):
        raw, guide = self._load()
        raw_demo = next((step['demo'] for step in raw['steps'] if step['step_id'] == 'generation_demo'))
        runtime_demo = next((step.demo for step in guide.steps if step.step_id == 'generation_demo'))
        self.assertEqual(raw_demo['asset'], 'assets/getting_started_generation.gif')
        self.assertEqual(raw_demo['media_type'], 'gif')
        self.assertEqual(raw_demo['fit'], 'contain')
        self.assertEqual(runtime_demo.media_type, 'gif')
        self.assertEqual(runtime_demo.fit, 'contain')
        self.assertEqual(Path(runtime_demo.asset).name, 'getting_started_generation.gif')
        self.assertEqual(Path(runtime_demo.asset).parent, (self.root / 'assets').resolve())


# ============================================================================
# Merged from: tests/core/test_c5_safe_tour_completion.py
# ============================================================================
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from core.runtime.runtime_paths import RuntimePaths
from core.guidance.models import TourState
from core.guidance.progress_store import GuideProgressStatus
from ui.Gui import MainWindow

class TestC5SafeTourCompletion(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.project_service = MagicMock()
        self.media_import_service = MagicMock()
        self.recovery_manager = MagicMock()
        self.soft_export_patch = patch.object(MainWindow, '_trigger_export_softsub', autospec=True)
        self.hard_export_patch = patch.object(MainWindow, '_trigger_export_hardsub', autospec=True)
        self.soft_export = self.soft_export_patch.start()
        self.hard_export = self.hard_export_patch.start()
        progress_path = Path(self.temp_dir.name) / 'tutorial_progress.json'
        with patch.object(RuntimePaths, 'get_tutorial_progress_file', return_value=progress_path):
            self.window = MainWindow(project_service=self.project_service, media_import_service=self.media_import_service, recovery_manager=self.recovery_manager)
        self.window.show()
        self.app.processEvents()
        self.project_service.reset_mock()
        self.media_import_service.reset_mock()
        self.recovery_manager.reset_mock()
        self.window.subtitle_whisper_service.load_model = MagicMock()
        self.window.subtitle_whisper_service.transcribe_batch = MagicMock()
        self.window.subtitle_generation_service.start_generation = MagicMock()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.hard_export_patch.stop()
        self.soft_export_patch.stop()
        self.temp_dir.cleanup()

    def _wait_until(self, predicate, timeout_ms=2000):
        for _ in range(timeout_ms // 10):
            self.app.processEvents()
            if predicate():
                return
            QTest.qWait(10)
        self.fail('Timed out waiting for safe-tour state')

    def _wait_for_step(self, step_id, state):
        self._wait_until(lambda: self.window.tour_engine.current_step() is not None and self.window.tour_engine.current_step().step_id == step_id and (self.window.tour_engine.state() is state))

    def test_tc264_full_production_tour_completes_without_business_mutation(self):
        seen_steps = []
        self.window.tour_engine.step_changed.connect(lambda _session, step_id, _index, _generation: seen_steps.append(step_id))
        self.assertTrue(self.window.tour_engine.start('getting_started'))
        for step_id in ('welcome', 'dashboard_overview', 'create_project_entry'):
            self._wait_for_step(step_id, TourState.SHOWING_INFO)
            self.window.tour_engine.next()
        self._wait_for_step('open_video_workspace', TourState.WAITING_ACTION)
        QTest.mouseClick(self.window.nav_btns[1], Qt.MouseButton.LeftButton)
        self._wait_for_step('subtitle_editor_overview', TourState.SHOWING_INFO)
        self.assertEqual(self.window._active_nav_index, 1)
        self.window.tour_engine.next()
        self._wait_for_step('ai_workspace_overview', TourState.SHOWING_INFO)
        self.assertEqual(self.window.dock_tabs.currentIndex(), 0)
        self.window.tour_engine.next()
        self._wait_for_step('generation_demo', TourState.SHOWING_DEMO)
        self.window.tour_engine.next()
        self._wait_for_step('export_center_overview', TourState.SHOWING_INFO)
        self.assertEqual(self.window._active_nav_index, 5)
        self.assertEqual(self.window.stack.current_index, 4)
        self.window.tour_engine.next()
        self._wait_for_step('finish', TourState.SHOWING_INFO)
        self.assertEqual(self.window.stack.current_index, 4)
        self.window.tour_engine.next()
        self._wait_until(lambda: self.window.tour_engine.state() is TourState.COMPLETED)
        self.assertEqual(seen_steps, ['welcome', 'dashboard_overview', 'create_project_entry', 'open_video_workspace', 'subtitle_editor_overview', 'ai_workspace_overview', 'generation_demo', 'export_center_overview', 'finish'])
        progress = self.window.tour_progress_store.status('getting_started', 2)
        self.assertEqual(progress.status, GuideProgressStatus.COMPLETED)
        self.assertEqual(progress.content_version, 2)
        self.assertEqual(self.project_service.method_calls, [])
        self.assertEqual(self.media_import_service.method_calls, [])
        self.assertEqual(self.recovery_manager.method_calls, [])
        self.window.subtitle_whisper_service.load_model.assert_not_called()
        self.window.subtitle_whisper_service.transcribe_batch.assert_not_called()
        self.window.subtitle_generation_service.start_generation.assert_not_called()
        self.soft_export.assert_not_called()
        self.hard_export.assert_not_called()

    def test_tc265_v1_completion_is_outdated_for_v2(self):
        self.window.tour_progress_store.mark_completed('getting_started', 1)
        progress = self.window.tour_progress_store.status('getting_started', 2)
        self.assertEqual(progress.status.value, 'OUTDATED')
        self.assertFalse(self.window.tour_progress_store.is_completed('getting_started', 2))


# ============================================================================
# Merged from: tests/core/test_first_run_c2.py
# ============================================================================
import unittest
from core.guidance.first_run_policy import FirstRunDecision, complete_first_run, dismiss_first_run, evaluate_startup, start_first_run
from core.guidance.progress_store import GuideProgress, GuideProgressStatus

class FakeProgressStore:

    def __init__(self, status: GuideProgressStatus=GuideProgressStatus.NOT_STARTED):
        self._status = status
        self.events = []

    def status(self, guide_id: str, version: int=1) -> GuideProgress:
        return GuideProgress(self._status)

    def mark_dismissed(self, guide_id: str, content_version: int) -> None:
        self.events.append(('dismissed', guide_id, content_version))
        self._status = GuideProgressStatus.DISMISSED

    def mark_completed(self, guide_id: str, content_version: int) -> None:
        self.events.append(('completed', guide_id, content_version))
        self._status = GuideProgressStatus.COMPLETED

class TestC2FirstRunPolicy(unittest.TestCase):

    def test_tc178_clean_launch_prompts_banner_not_auto_start(self):
        store = FakeProgressStore()
        started = []
        decision = evaluate_startup(store, 'getting_started', content_version=2)
        self.assertEqual(decision, FirstRunDecision.SHOW_BANNER)
        self.assertEqual(started, [])
        self.assertEqual(store.events, [])

    def test_tc179_external_open_suppresses_without_dismissal(self):
        store = FakeProgressStore()
        decision = evaluate_startup(store, 'getting_started', content_version=2, external_open=True)
        self.assertEqual(decision, FirstRunDecision.DO_NOTHING)
        self.assertEqual(store.events, [])

    def test_tc180_recovery_suppresses_without_mutation(self):
        store = FakeProgressStore()
        decision = evaluate_startup(store, 'getting_started', content_version=2, recovery=True)
        self.assertEqual(decision, FirstRunDecision.DO_NOTHING)
        self.assertEqual(store.events, [])

    def test_tc181_explicit_dismiss_persists_dismissed_without_start(self):
        store = FakeProgressStore()
        dismiss_first_run(store, 'getting_started', 2)
        self.assertEqual(store.events, [('dismissed', 'getting_started', 2)])
        self.assertEqual(store.status('getting_started', 2).status, GuideProgressStatus.DISMISSED)

    def test_tc182_start_persists_dismissed_before_tour_and_complete_overwrites(self):
        store = FakeProgressStore()

        def start_tour(_guide_id):
            store.events.append(('start',))
            return True
        self.assertTrue(start_first_run(store, 'getting_started', 2, start_tour))
        self.assertEqual(store.events, [('dismissed', 'getting_started', 2), ('start',)])
        complete_first_run(store, 'getting_started', 2)
        self.assertEqual(store.events[-1], ('completed', 'getting_started', 2))
        self.assertEqual(store.status('getting_started', 2).status, GuideProgressStatus.COMPLETED)

    def test_tc183_workflow_hides_banner_without_progress_mutation(self):
        store = FakeProgressStore()
        decision = evaluate_startup(store, 'getting_started', content_version=2, workflow_started=True)
        self.assertEqual(decision, FirstRunDecision.DO_NOTHING)
        self.assertEqual(store.events, [])

    def test_unknown_progress_suppresses_banner_gracefully(self):
        store = FakeProgressStore(GuideProgressStatus.UNKNOWN)
        decision = evaluate_startup(store, 'getting_started', content_version=2)
        self.assertEqual(decision, FirstRunDecision.DO_NOTHING)


# ============================================================================
# Merged from: tests/core/test_help_center_c1.py
# ============================================================================
import unittest
from core.guidance.models import Precondition, TourDefinition
from core.guidance.progress_store import GuideProgress, GuideProgressStatus
from core.guidance.guide_card_policy import build_guide_card_view_model
from core.guidance.help_center_controller import HelpCenterController
from core.guidance.help_models import GuideStartStatus

def guide():
    return TourDefinition(schema_version=1, guide_id='getting_started', content_version=2, title='Getting Started', category='Basics', estimated_minutes=3, description='Learn the basics.', steps=())

class TestGuideCardPolicy(unittest.TestCase):

    def test_tc174_maps_progress_to_status_and_action(self):
        cases = ((GuideProgressStatus.NOT_STARTED, 'New', 'Start Tour'), (GuideProgressStatus.COMPLETED, 'Completed', 'Replay'), (GuideProgressStatus.DISMISSED, 'Dismissed', 'Start Tour'), (GuideProgressStatus.OUTDATED, 'Updated', 'Start Updated Tour'), (GuideProgressStatus.COMPLETED_NEWER_VERSION, 'Completed', 'Replay'), (GuideProgressStatus.UNKNOWN, 'Progress unavailable', 'Start Tour'))
        for progress_status, expected_status, expected_action in cases:
            with self.subTest(progress_status=progress_status):
                view = build_guide_card_view_model(guide(), GuideProgress(progress_status))
                self.assertEqual(view.badge, expected_status)
                self.assertEqual(view.cta, expected_action)

    def test_tc174_preserves_guide_metadata_and_has_no_mutation(self):
        snapshot = GuideProgress(GuideProgressStatus.COMPLETED)
        view = build_guide_card_view_model(guide(), snapshot)
        self.assertEqual(view.guide_id, 'getting_started')
        self.assertEqual(view.title, 'Getting Started')
        self.assertEqual(view.description, 'Learn the basics.')
        self.assertEqual(view.category, 'Basics')
        self.assertEqual(view.estimated_minutes, 3)
        self.assertEqual(view.badge, 'Completed')
        self.assertEqual(view.cta, 'Replay')
        self.assertTrue(view.enabled)
        self.assertIsNone(view.blocked_reason)
        self.assertEqual(snapshot, GuideProgress(GuideProgressStatus.COMPLETED))

class TestHelpCenterController(unittest.TestCase):

    def test_tc175_missing_precondition_blocks_engine_start(self):
        blocked = TourDefinition(schema_version=1, guide_id='blocked', content_version=1, title='Blocked', category='Basics', estimated_minutes=1, description='', steps=(), preconditions=(Precondition.PROJECT_OPEN,))

        class Catalog:

            def get_guide(self, guide_id):
                return blocked if guide_id == 'blocked' else None

        class Store:

            def status(self, guide_id, version):
                return GuideProgress(GuideProgressStatus.NOT_STARTED)

        class Environment:

            def check(self, key):
                return False
        started = []
        controller = HelpCenterController(Catalog(), Store(), Environment(), start_tour_fn=lambda guide_id: started.append(guide_id))
        result = controller.start_guide('blocked')
        self.assertEqual(result.status, GuideStartStatus.PRECONDITION_FAILED)
        self.assertEqual(started, [])

    def test_tc175_lists_cards_searches_locally_and_starts_selected_guide(self):
        started = []
        other = TourDefinition(schema_version=1, guide_id='export', content_version=1, title='Export subtitles', category='Output', estimated_minutes=2, description='Save your translated subtitles.', steps=())

        class Catalog:

            def __init__(self):
                self.guides = {item.guide_id: item for item in (guide(), other)}

            def all_guides(self):
                return tuple(self.guides.values())

            def get_guide(self, guide_id):
                return self.guides.get(guide_id)

        class Environment:

            def check(self, _key):
                return True

        class ProgressStore:

            def status(self, guide_id, version):
                return GuideProgress(GuideProgressStatus.NOT_STARTED)
        controller = HelpCenterController(Catalog(), ProgressStore(), Environment(), start_tour_fn=lambda guide_id: started.append(guide_id) or True)
        self.assertEqual([card.guide_id for card in controller.build_guide_cards()], ['getting_started', 'export'])
        self.assertEqual(controller.search('TRANSLATED')[0].item_id, 'export')
        self.assertEqual(controller.start_guide('export').status, GuideStartStatus.READY)
        self.assertEqual(started, ['export'])
        self.assertEqual(controller.start_guide('missing').status, GuideStartStatus.START_FAILED)

    def test_tc176_debounces_search_and_publishes_only_latest_query(self):
        scheduled = []
        published = []
        self.skipTest('Debounce is a Qt page concern; covered by C1 UI gate')


# ============================================================================
# Merged from: tests/core/test_help_center_c1_ui.py
# ============================================================================
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
from core.guidance.help_models import GuideCardViewModel, HelpSearchResult, SearchResultType
from core.guidance.progress_store import GuideProgress, GuideProgressStatus
from ui.guidance.shortcut_provider import RuntimeShortcutProvider
from ui.pages.help_center_page import HelpCenterPage
from ui.Gui import MainWindow
from ui.guidance.navigation_adapter import MainWindowRouter, NavigationAdapter

class TestHelpCenterC1RuntimeShortcutProvider(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def _wait_until(self, predicate, timeout_ms=1000):
        for _ in range(timeout_ms // 10):
            self.app.processEvents()
            if predicate():
                return
            QTest.qWait(10)
        self.fail('Timed out waiting for UI state')

    def test_runtime_tour_uses_navigation_adapter_port(self):
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.assertIsInstance(window.tour_router, MainWindowRouter)
        self.assertIsInstance(window.tour_navigation, NavigationAdapter)
        self.assertIs(window.tour_engine._navigation, window.tour_navigation)
        window.deleteLater()
        self.app.processEvents()

    def test_tc177_reads_current_shortcuts_and_reflects_key_changes(self):
        window = QWidget()
        shortcut = QShortcut(QKeySequence('Ctrl+S'), window)
        provider = RuntimeShortcutProvider(window)
        provider.register_shortcut(shortcut, 'save', 'Save', 'Global')
        self.assertEqual(provider.get_shortcuts()[0].sequence, 'Ctrl+S')
        shortcut.setKey(QKeySequence('Ctrl+Shift+S'))
        self.app.processEvents()
        self.assertEqual(provider.get_shortcuts()[0].sequence, 'Ctrl+Shift+S')
        window.deleteLater()
        self.app.processEvents()

    def test_help_page_debounces_and_latest_query_wins(self):
        cards = (GuideCardViewModel('first', 'First', 'First guide', 'Basics', 1, 'New', 'Start Tour'), GuideCardViewModel('second', 'Second', 'Second guide', 'Basics', 1, 'New', 'Start Tour'))

        class Controller:

            def __init__(self):
                self.queries = []

            def build_guide_cards(self):
                return cards

            def search(self, query):
                self.queries.append(query)
                return (HelpSearchResult(SearchResultType.GUIDE, query, query.title(), '', 'Basics'),)

            def start_guide(self, _guide_id):
                return SimpleNamespace(status=SimpleNamespace(value='READY'), reason=None)
        controller = Controller()
        page = HelpCenterPage(controller, None)
        page._search.setText('first')
        page._search.setText('second')
        self._wait_until(lambda: controller.queries == ['second'], timeout_ms=1500)
        self.assertEqual(controller.queries, ['second'])
        self.assertTrue(any((label.text().startswith('Second') for label in page._cards.findChildren(QLabel))))
        page.deleteLater()
        self.app.processEvents()

    def test_help_page_empty_query_renders_card_and_disabled_cta(self):
        card = GuideCardViewModel('blocked', 'Blocked', 'Needs a project', 'Basics', 1, 'New', 'Start Tour', False, 'Precondition failed')

        class Controller:

            def __init__(self):
                self.started = []

            def build_guide_cards(self):
                return (card,)

            def search(self, _query):
                return ()

            def start_guide(self, guide_id):
                self.started.append(guide_id)
                return SimpleNamespace(status=SimpleNamespace(value='READY'), reason=None)
        controller = Controller()
        page = HelpCenterPage(controller, None)
        buttons = page._cards.findChildren(QPushButton)
        self.assertEqual([button.text() for button in buttons], ['Start Tour'])
        self.assertFalse(buttons[0].isEnabled())
        buttons[0].click()
        self.assertEqual(controller.started, [])
        page.deleteLater()
        self.app.processEvents()

    def test_help_page_cta_starts_selected_guide_once(self):
        card = GuideCardViewModel('guide', 'Guide', 'Description', 'Basics', 1, 'New', 'Start Tour')

        class Controller:

            def __init__(self):
                self.started = []

            def build_guide_cards(self):
                return (card,)

            def start_guide(self, guide_id):
                self.started.append(guide_id)
                return SimpleNamespace(status=SimpleNamespace(value='READY'), reason=None)
        controller = Controller()
        page = HelpCenterPage(controller, None)
        requested = []
        page.start_guide_requested.connect(requested.append)
        page._cards.findChildren(QPushButton)[0].click()
        self.assertEqual(controller.started, ['guide'])
        self.assertEqual(requested, ['guide'])
        page.deleteLater()
        self.app.processEvents()

    @patch('ui.Gui.TourProgressStore')
    def test_help_page_refreshes_after_tour_completion(self, mock_store):

        class MutableProgressStore:

            def __init__(self):
                self.status_value = GuideProgressStatus.NOT_STARTED

            def status(self, _guide_id, version):
                return GuideProgress(self.status_value, version)
        store = MutableProgressStore()
        mock_store.return_value = store
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        window.show()
        self.app.processEvents()
        self.assertEqual([button.text() for button in window.page_help._cards.findChildren(QPushButton)], ['Start Tour'])
        store.status_value = GuideProgressStatus.COMPLETED
        window.tour_engine.tour_completed.emit('getting_started')
        self._wait_until(lambda: [button.text() for button in window.page_help._cards.findChildren(QPushButton)] == ['Replay'])
        window.deleteLater()
        self.app.processEvents()

    @patch('ui.Gui.TourProgressStore')
    def test_reopening_help_center_refreshes_progress(self, mock_store):

        class MutableProgressStore:

            def __init__(self):
                self.status_value = GuideProgressStatus.NOT_STARTED

            def status(self, _guide_id, version):
                return GuideProgress(self.status_value, version)
        store = MutableProgressStore()
        mock_store.return_value = store
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        window.show()
        self.app.processEvents()
        self.assertEqual([button.text() for button in window.page_help._cards.findChildren(QPushButton)], ['Start Tour'])
        window.switch_page(0)
        store.status_value = GuideProgressStatus.COMPLETED
        window.switch_page(7)
        self._wait_until(lambda: [button.text() for button in window.page_help._cards.findChildren(QPushButton)] == ['Replay'])
        window.deleteLater()
        self.app.processEvents()

    def test_main_window_help_navigation_f1_and_semantic_shortcuts(self):
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        window.shortcut_help.activated.emit()
        self.assertEqual(window._active_nav_index, 7)
        self._wait_until(lambda: window.stack.current_index == 6)
        self.assertEqual(window.stack.current_index, 6)
        window.tour_engine.start = MagicMock()
        window.shortcut_help.activated.emit()
        window.tour_engine.start.assert_not_called()
        shortcuts = {item.action_id: item for item in window.shortcut_provider.get_shortcuts()}
        self.assertEqual(shortcuts['save_project'].sequence, 'Ctrl+S')
        self.assertEqual(shortcuts['open_project'].sequence, 'Ctrl+O')
        self.assertEqual(shortcuts['help.center'].sequence, 'F1')
        window.shortcut_save.setKey(QKeySequence('Ctrl+Shift+S'))
        self.app.processEvents()
        self.assertEqual({item.action_id: item for item in window.shortcut_provider.get_shortcuts()}['save_project'].sequence, 'Ctrl+Shift+S')
        window.deleteLater()
        self.app.processEvents()

    def test_ctrl_k_shortcut_is_named_not_unnamed(self):
        """Đảm bảo phím tắt Ctrl+K có nhãn định danh và không bị hiển thị thành Unnamed Action."""
        win = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        shortcuts = win.shortcut_provider.get_shortcuts()
        ctrl_k = next((s for s in shortcuts if 'Ctrl+K' in s.sequence or s.action_id == 'split_at_playhead'), None)
        self.assertIsNotNone(ctrl_k, 'Không tìm thấy đăng ký phím tắt Ctrl+K')
        self.assertNotEqual(ctrl_k.label, 'Unnamed Action')
        self.assertEqual(ctrl_k.action_id, 'split_at_playhead')
        win.deleteLater()
        self.app.processEvents()


# ============================================================================
# Merged from: tests/tutorial/test_tour_catalog.py
# ============================================================================
import json
import os
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from core.guidance.catalog import TourCatalog, TourParser, parse_tour_definition
from core.guidance.models import CalloutSpec, Precondition, TourStep, TourStepType

class TestTourDefinitionParsing(unittest.TestCase):

    def _valid_payload(self):
        return {'schema_version': 1, 'guide_id': 'getting_started', 'content_version': 1, 'title': 'Getting Started', 'description': 'Learn the basic workflow.', 'category': 'getting_started', 'estimated_minutes': 3, 'steps': [{'step_id': 'intro', 'type': 'INFO', 'surface': {'route': 'dashboard'}, 'callout': {'title': 'Welcome', 'body': 'This is the dashboard.', 'placement': 'auto'}}]}

    def test_tc132_parse_returns_frozen_definition(self):
        definition = parse_tour_definition(self._valid_payload())
        self.assertEqual(definition.guide_id, 'getting_started')
        self.assertEqual(definition.steps[0].step_type, TourStepType.INFO)
        with self.assertRaises(FrozenInstanceError):
            definition.guide_id = 'mutated'

    def test_tc133_missing_surface_is_none_for_engine_inheritance(self):
        payload = self._valid_payload()
        payload['steps'].append({'step_id': 'same_surface', 'type': 'INFO', 'callout': {'title': 'Continue', 'body': 'Stay on the current surface.', 'placement': 'bottom'}})
        definition = parse_tour_definition(payload)
        self.assertIsNone(definition.steps[1].surface)

    def test_tc134_back_defaults_follow_step_type(self):
        payload = self._valid_payload()
        payload['steps'] = [{'step_id': 'info', 'type': 'INFO', 'callout': {'title': 'I', 'body': 'I', 'placement': 'auto'}}, {'step_id': 'action', 'type': 'ACTION', 'anchor': 'demo.button', 'interaction': {'kind': 'CLICK'}, 'callout': {'title': 'A', 'body': 'A', 'placement': 'auto'}}, {'step_id': 'demo', 'type': 'DEMO', 'demo': {'asset': 'assets/demo.gif', 'media_type': 'ANIMATED_IMAGE', 'fit': 'contain'}, 'callout': {'title': 'D', 'body': 'D', 'placement': 'center'}}]
        definition = parse_tour_definition(payload)
        self.assertTrue(definition.steps[0].safety.allow_back)
        self.assertFalse(definition.steps[1].safety.allow_back)
        self.assertTrue(definition.steps[2].safety.allow_back)

    def test_tc135_unknown_callout_placement_is_rejected(self):
        payload = self._valid_payload()
        payload['steps'][0]['callout']['placement'] = 'floating-anywhere'
        with self.assertRaises(ValueError):
            parse_tour_definition(payload)

    def test_tour_step_requires_explicit_safety(self):
        with self.assertRaises(TypeError):
            TourStep(step_id='open', step_type=TourStepType.ACTION, callout=CalloutSpec('T', 'T'))

    def test_tc136_reject_executable_fields(self):
        for field in ('execute', 'callback', 'signal'):
            payload = self._valid_payload()
            payload['guide_id'] = 'unsafe'
            payload['steps'] = [{'step_id': '1', 'type': 'INFO', field: 'dangerous', 'callout': {}}]
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, 'forbidden executable fields'):
                    TourParser.parse_guide(payload)

    def test_tc137_reject_asset_path_traversal_and_absolute_paths(self):
        for asset in ('../hacked.gif', 'assets/../hacked.gif', '/var/run/secret.gif', 'C:\\secret.gif'):
            payload = self._valid_payload()
            payload['guide_id'] = 'unsafe'
            payload['steps'] = [{'step_id': '1', 'type': 'DEMO', 'demo': {'asset': asset}, 'callout': {}}]
            with self.subTest(asset=asset):
                with self.assertRaisesRegex(ValueError, 'path traversal detected'):
                    TourParser.parse_guide(payload)

    def test_tc136_reject_nested_unknown_fields_and_null_bypass(self):

        def payload(step):
            data = self._valid_payload()
            data['steps'] = [step]
            return data
        with self.assertRaisesRegex(ValueError, 'Unknown keys'):
            TourParser.parse_guide(payload({'step_id': '1', 'type': 'INFO', 'callout': {'page_index': 2}}))
        with self.assertRaisesRegex(ValueError, 'Unknown keys'):
            TourParser.parse_guide(payload({'step_id': '1', 'type': 'ACTION', 'anchor': 'x', 'interaction': {'kind': 'CLICK', 'signal': 'clicked'}}))
        with self.assertRaisesRegex(ValueError, 'valid anchor'):
            TourParser.parse_guide(payload({'step_id': '1', 'type': 'ACTION', 'anchor': None}))
        with self.assertRaisesRegex(ValueError, 'demo definition'):
            TourParser.parse_guide(payload({'step_id': '1', 'type': 'DEMO', 'demo': None}))
        with self.assertRaisesRegex(ValueError, 'valid interaction'):
            TourParser.parse_guide(payload({'step_id': '1', 'type': 'ACTION', 'anchor': 'x', 'interaction': None}))

    def test_preconditions_are_parsed_and_validated(self):
        data = self._valid_payload()
        data['preconditions'] = ['PROJECT_OPEN']
        data['steps'] = [{'step_id': '1', 'type': 'INFO', 'preconditions': ['MEDIA_LOADED']}]
        guide = TourParser.parse_guide(data)
        self.assertEqual(guide.preconditions, (Precondition.PROJECT_OPEN,))
        self.assertEqual(guide.steps[0].preconditions, (Precondition.MEDIA_LOADED,))
        with self.assertRaises(ValueError):
            data = self._valid_payload()
            data['preconditions'] = ['HACK_SYSTEM']
            TourParser.parse_guide(data)

    def test_required_keys_and_route_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = {'schema_version': 1, 'guide_id': 'test', 'content_version': 1, 'title': 'T', 'description': 'D', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': '1', 'type': 'INFO'}]}
            missing = dict(base)
            del missing['title']
            with self.assertRaisesRegex(ValueError, 'Missing required guide keys'):
                TourParser.parse_guide(missing, root)
            base['steps'] = [{'step_id': '1', 'type': 'INFO', 'surface': {'route': 'unknown_page'}}]
            with self.assertRaisesRegex(ValueError, 'Unknown or invalid route'):
                TourParser.parse_guide(base, root)
            base['steps'] = [{'step_id': '1', 'type': 'INFO', 'surface': {'route': 'workspace', 'subroute': 'invalid_sub'}}]
            with self.assertRaisesRegex(ValueError, 'Unknown or invalid subroute'):
                TourParser.parse_guide(base, root)

class TestTourCatalog(unittest.TestCase):

    def test_tc137_filesystem_confinement(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = TourCatalog(Path(directory))
            with self.assertRaisesRegex(ValueError, 'Guide path traversal detected'):
                catalog.load_guide('../outside.json')

    def test_tc137_assets_are_confined_to_assets_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'assets').mkdir()
            valid = {'schema_version': 1, 'guide_id': 'valid', 'content_version': 1, 'title': 'T', 'description': 'D', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': '1', 'type': 'DEMO', 'demo': {'asset': 'assets/test.gif'}}]}
            self.assertEqual(TourParser.parse_guide(valid, root).steps[0].demo.asset, str((root / 'assets' / 'test.gif').resolve()))
            invalid = dict(valid)
            invalid['steps'] = [{'step_id': '1', 'type': 'DEMO', 'demo': {'asset': 'guide.json'}}]
            with self.assertRaisesRegex(ValueError, "strictly confined under 'assets' directory"):
                TourParser.parse_guide(invalid, root)

    def test_tc137_real_symlink_resource_root_escape(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root, outside_path = (Path(directory), Path(outside))
            assets_link = root / 'assets'
            try:
                os.symlink(outside_path, assets_link, target_is_directory=True)
            except OSError:
                self.skipTest('Symlink creation unavailable on this system')
            payload = {'schema_version': 1, 'guide_id': 'test', 'content_version': 1, 'title': 'T', 'description': 'D', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': '1', 'type': 'DEMO', 'demo': {'asset': 'assets/test.gif'}}]}
            with self.assertRaisesRegex(ValueError, 'Tutorial assets directory escapes resource root'):
                TourParser.parse_guide(payload, root)

    def test_production_catalog_loads(self):
        root = Path(__file__).resolve().parents[2] / 'resources' / 'tutorials'
        guides = TourCatalog(root).load_all()
        self.assertEqual([guide.guide_id for guide in guides], ['getting_started'])

    def test_tc138_catalog_fault_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'valid.json').write_text(json.dumps({'schema_version': 1, 'guide_id': 'valid', 'content_version': 1, 'title': 'T', 'description': 'D', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': '1', 'type': 'INFO', 'callout': {}}]}), encoding='utf-8')
            (root / 'invalid.json').write_text(json.dumps({'schema_version': 99, 'guide_id': 'invalid', 'content_version': 1, 'title': 'T', 'description': 'D', 'category': 'test', 'estimated_minutes': 1, 'steps': [{'step_id': '1', 'type': 'INFO'}]}), encoding='utf-8')
            (root / 'catalog.json').write_text(json.dumps({'schema_version': 1, 'guides': ['valid.json', 'invalid.json', 'missing.json']}), encoding='utf-8')
            catalog = TourCatalog(root)
            guides = catalog.load_all()
            self.assertEqual([guide.guide_id for guide in guides], ['valid'])
            self.assertEqual(len(catalog.errors), 2)
            self.assertTrue(any(('Unsupported schema_version' in error for error in catalog.errors)))
            self.assertTrue(any(('Guide file not found' in error for error in catalog.errors)))

    def test_tc138_catalog_schema_is_validated_and_errors_are_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'catalog.json').write_text(json.dumps({'schema_version': 99, 'guides': []}), encoding='utf-8')
            catalog = TourCatalog(root)
            catalog.load_all()
            self.assertTrue(any(('Unsupported catalog schema_version' in error for error in catalog.errors)))
            self.assertIsInstance(catalog.errors, tuple)


# ============================================================================
# Merged from: tests/tutorial/test_tour_engine.py
# ============================================================================
import sys
import unittest
from core.guidance.environment import TourEnvironment
from core.guidance.models import AnchorHandle, AnchorResolution, AnchorStatus, CalloutSpec, DemoSpec, InteractionSpec, SafetySpec, SurfaceSpec, TargetPolicy, TourDefinition, TourStep, TourStepType, TourState as ModelTourState
from core.guidance.ports import AnchorRegistryPort, DialogObserverPort, InteractionObserverPort, NavigationPort, ProgressStorePort, SpotlightPort
from core.guidance.tour_engine import TourEngine, TourState
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

class TestTourEngineCoreContracts(unittest.TestCase):

    def test_anchor_resolution_default(self):
        resolution = AnchorResolution(AnchorStatus.NOT_FOUND)
        self.assertEqual(resolution.status, AnchorStatus.NOT_FOUND)
        self.assertIsNone(resolution.handle)
        self.assertIsNone(resolution.reason)

    def test_anchor_handle_is_opaque(self):
        handle = AnchorHandle('btn', 'main', 1)
        self.assertFalse(hasattr(handle, 'widget'))
        self.assertFalse(hasattr(handle, 'qobject'))

    def test_tour_environment_delegates_to_checker(self):
        seen = []
        env = TourEnvironment(lambda key: seen.append(key) or key == 'PROJECT_OPEN')
        self.assertTrue(env.check('PROJECT_OPEN'))
        self.assertFalse(env.check('NO_BACKGROUND_JOB'))
        self.assertEqual(seen, ['PROJECT_OPEN', 'NO_BACKGROUND_JOB'])

    def test_protocols_interface_present(self):
        for protocol, method in ((NavigationPort, 'navigate'), (AnchorRegistryPort, 'resolve'), (InteractionObserverPort, 'bind'), (SpotlightPort, 'show_target'), (DialogObserverPort, 'start'), (ProgressStorePort, 'is_completed')):
            self.assertTrue(hasattr(protocol, method))

class FakeCatalog:

    def __init__(self, guides):
        self.guides = guides

    def get_guide(self, guide_id):
        return self.guides.get(guide_id)

class FakeAnchorRegistry:

    def __init__(self):
        self.status = AnchorStatus.RESOLVED

    def resolve(self, anchor_id):
        if self.status is AnchorStatus.RESOLVED:
            return AnchorResolution(self.status, AnchorHandle(anchor_id, 'host', 1))
        return AnchorResolution(self.status)

class FakeNavigation:

    def __init__(self):
        self.requests = []
        self.cancel_pending_calls = 0

    def navigate(self, surface, *, session_id, generation, request_id):
        self.requests.append((session_id, generation, request_id))

    def current_surface(self):
        return None

    def cancel_pending(self):
        self.cancel_pending_calls += 1

class FakeObserver:

    def __init__(self):
        self.bound = False
        self.unbind_calls = 0
        self.binding = None

    def bind(self, anchor, interaction, *, session_id, generation):
        self.bound = True
        self.binding = (session_id, generation)

    def unbind(self):
        self.bound = False
        self.unbind_calls += 1

    def is_bound(self):
        return self.bound

class FakeSpotlight:

    def __init__(self):
        self.history = []

    def attach_host(self, host):
        return True

    def detach_host(self):
        self.history.append('DETACH_HOST')

    def hide_step(self):
        self.history.append('HIDE_STEP')

    def show_recovery(self, message, *, retry_enabled, skip_enabled, controls=None):
        self.history.append('RECOVERY')

    def show_info_without_target(self, callout, controls):
        self.history.append('INFO_NO_TARGET')

    def show_target(self, anchor, callout, controls):
        self.history.append('TARGET')
        return True

    def show_demo(self, demo, callout, controls):
        self.history.append('DEMO')
        return True

class FakeDialogObserver:

    def __init__(self):
        self.started = []
        self.stop_calls = 0

    def start(self, session_id):
        self.started.append(session_id)

    def stop(self):
        self.stop_calls += 1

    def active_modal_handle(self):
        return None

class FakeProgressStore_m9:

    def __init__(self):
        self.completed = []

    def is_completed(self, guide_id, content_version):
        return False

    def mark_completed(self, guide_id, content_version):
        self.completed.append((guide_id, content_version))

    def mark_dismissed(self, guide_id, content_version):
        pass

class TestTourEngineA4(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication(sys.argv)

    def setUp(self):
        self.spotlight = FakeSpotlight()
        self.registry = FakeAnchorRegistry()
        self.observer = FakeObserver()
        self.dialog = FakeDialogObserver()
        self.progress = FakeProgressStore_m9()
        self.navigation = FakeNavigation()
        guide = TourDefinition(schema_version=1, guide_id='test_guide', content_version=1, title='Test', category='test', estimated_minutes=1, steps=(TourStep('required', TourStepType.ACTION, CalloutSpec('T1', 'B1'), SafetySpec(True), surface=SurfaceSpec('dash'), anchor='b1', target_policy=TargetPolicy.REQUIRED, interaction=InteractionSpec('CLICK')), TourStep('skip', TourStepType.INFO, CalloutSpec('T2', 'B2'), SafetySpec(True), surface=SurfaceSpec('other'), anchor='b2', target_policy=TargetPolicy.SKIP), TourStep('fallback', TourStepType.ACTION, CalloutSpec('T3', 'B3'), SafetySpec(False), anchor='b3', target_policy=TargetPolicy.FALLBACK_TO_INFO, interaction=InteractionSpec('CLICK')), TourStep('demo', TourStepType.DEMO, CalloutSpec('T4', 'B4'), SafetySpec(True), anchor='b4', target_policy=TargetPolicy.FALLBACK_TO_INFO)))
        self.catalog = FakeCatalog({'test_guide': guide})
        self.engine = self._new_engine(self.catalog, TourEnvironment(lambda _: True))

    def _new_engine(self, catalog, environment):
        return TourEngine(catalog=catalog, anchor_registry=self.registry, navigation=self.navigation, interaction_observer=self.observer, spotlight=self.spotlight, dialog_observer=self.dialog, progress_store=self.progress, environment=environment, target_settle_timeout_ms=0)

    def _ready(self):
        self.engine.on_surface_ready(*self.navigation.requests[-1])

    def _settle(self):
        QCoreApplication.processEvents()

    def test_tc147_missing_anchor_policy(self):
        self.registry.status = AnchorStatus.NOT_FOUND
        self.assertTrue(self.engine.start('test_guide'))
        self.assertEqual(self.engine.state(), TourState.PREPARING_SURFACE)
        self._ready()
        self._settle()
        self.assertEqual(self.engine.state(), TourState.RECOVERING)
        self.engine.skip_step()
        self._ready()
        self._settle()
        self._settle()
        self.assertEqual(self.engine.state(), TourState.SHOWING_INFO)
        self.assertFalse(self.observer.is_bound())
        self.assertIn('INFO_NO_TARGET', self.spotlight.history)

    def test_tour_state_identity(self):
        from core.guidance.tour_engine import TourState as EngineTourState
        self.assertIs(ModelTourState.CANCELLED, EngineTourState.CANCELLED)

    def test_action_and_navigation_cannot_be_bypassed_by_next(self):
        self.assertTrue(self.engine.start('test_guide'))
        self.assertEqual(self.engine.state(), ModelTourState.PREPARING_SURFACE)
        self.engine.next()
        self.assertEqual(self.engine.state(), ModelTourState.PREPARING_SURFACE)
        self._ready()
        self.assertEqual(self.engine.state(), ModelTourState.WAITING_ACTION)
        self.engine.next()
        self.assertEqual(self.engine.state(), ModelTourState.WAITING_ACTION)

    def test_anchorless_demo_displays_demo(self):
        self.catalog.guides['demo_guide'] = TourDefinition(schema_version=1, guide_id='demo_guide', content_version=1, title='Demo', category='test', estimated_minutes=1, steps=(TourStep('demo', TourStepType.DEMO, CalloutSpec('T', 'B'), SafetySpec(True), demo=DemoSpec('asset', 'IMAGE')),))
        self.assertTrue(self.engine.start('demo_guide'))
        self.assertEqual(self.engine.state(), ModelTourState.SHOWING_DEMO)
        self.assertIn('DEMO', self.spotlight.history)

    def test_anchorless_action_enters_recovery(self):
        self.catalog.guides['bad_guide'] = TourDefinition(schema_version=1, guide_id='bad_guide', content_version=1, title='Bad', category='test', estimated_minutes=1, steps=(TourStep('action', TourStepType.ACTION, CalloutSpec('T', 'B'), SafetySpec(True), anchor=None),))
        self.assertTrue(self.engine.start('bad_guide'))
        self.assertEqual(self.engine.state(), ModelTourState.RECOVERING)

    def test_tc155_info_demo_back(self):
        self.assertTrue(self.engine.start('test_guide'))
        self._ready()
        self.engine.skip_step()
        self._ready()
        self.engine.next()
        self.engine.skip_step()
        self.assertEqual(self.engine.current_step().step_id, 'demo')
        self.engine.back()
        self.assertEqual(self.engine.current_step().step_id, 'fallback')
        self.assertIn('HIDE_STEP', self.spotlight.history)

    def test_tc156_action_back_disabled(self):
        self.assertTrue(self.engine.start('test_guide'))
        self._ready()
        self.engine.skip_step()
        self._ready()
        self.engine.next()
        self.assertEqual(self.engine.current_step().step_id, 'fallback')
        self.assertEqual(self.engine.state(), TourState.WAITING_ACTION)
        self.engine.back()
        self.assertEqual(self.engine.current_step().step_id, 'fallback')

    def test_tc157_cancel_cleanup(self):
        self.assertTrue(self.engine.start('test_guide'))
        old_request = self.navigation.requests[-1]
        self.engine.cancel('TEST_REASON')
        self.assertFalse(self.engine.is_running())
        self.assertEqual(self.engine.state(), TourState.CANCELLED)
        self.assertEqual(self.observer.unbind_calls, 1)
        self.assertIn('HIDE_STEP', self.spotlight.history)
        self.engine.cancel('REASON_2')
        self.assertEqual(self.observer.unbind_calls, 1)
        self.engine.on_surface_ready(*old_request)
        self.assertEqual(self.engine.state(), TourState.CANCELLED)

    def test_surface_request_token_rejects_late_signal(self):
        self.assertTrue(self.engine.start('test_guide'))
        old_request = self.navigation.requests[-1]
        self.engine.skip_step()
        self.assertEqual(self.engine.current_step().step_id, 'skip')
        self.assertEqual(self.engine.state(), TourState.PREPARING_SURFACE)
        self.engine.on_surface_ready(*old_request)
        self.assertEqual(self.engine.current_step().step_id, 'skip')
        self.assertEqual(self.engine.state(), TourState.PREPARING_SURFACE)

    def test_surface_failure_recovery_retry_restarts_navigation(self):
        self.assertTrue(self.engine.start('test_guide'))
        failed_request = self.navigation.requests[-1]
        self.engine.on_surface_failed(*failed_request, 'timeout')
        self.assertEqual(self.engine.state(), TourState.RECOVERING)
        self.engine.retry()
        self.assertEqual(self.engine.state(), TourState.PREPARING_SURFACE)
        self.assertNotEqual(self.navigation.requests[-1], failed_request)

    def test_start_rejects_failed_precondition(self):
        guide = self.catalog.get_guide('test_guide')
        blocked = TourDefinition(guide.schema_version, 'blocked', guide.content_version, guide.title, guide.category, guide.estimated_minutes, guide.steps, preconditions=('BLOCKED',))
        blocked_catalog = FakeCatalog({'blocked': blocked})
        blocked_engine = self._new_engine(blocked_catalog, TourEnvironment(lambda _: False))
        self.assertFalse(blocked_engine.start('blocked'))
        self.assertEqual(blocked_engine.state(), TourState.IDLE)

    def test_completion_persists_progress_and_allows_new_session(self):
        self.assertTrue(self.engine.start('test_guide'))
        self._ready()
        self.engine.skip_step()
        self._ready()
        self.engine.next()
        self.engine.skip_step()
        self.engine.next()
        self.assertEqual(self.engine.state(), TourState.COMPLETED)
        self.assertEqual(self.progress.completed, [('test_guide', 1)])
        self.assertTrue(self.engine.start('test_guide'))

class TestTourEngineA5Async(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication(sys.argv)

    def setUp(self):
        self.spotlight = FakeSpotlight()
        self.registry = FakeAnchorRegistry()
        self.observer = FakeObserver()
        self.navigation = FakeNavigation()
        self.dialog = FakeDialogObserver()
        guide = TourDefinition(schema_version=1, guide_id='a5_guide', content_version=1, title='A5', category='test', estimated_minutes=1, steps=(TourStep('action', TourStepType.ACTION, CalloutSpec('T1', 'B1'), SafetySpec(False), surface=SurfaceSpec('dash'), anchor='btn1', target_policy=TargetPolicy.REQUIRED, interaction=InteractionSpec('CLICK')), TourStep('info', TourStepType.INFO, CalloutSpec('T2', 'B2'), SafetySpec(True), anchor='btn2', target_policy=TargetPolicy.SKIP)))
        self.engine = TourEngine(catalog=FakeCatalog({'a5_guide': guide}), anchor_registry=self.registry, navigation=self.navigation, interaction_observer=self.observer, spotlight=self.spotlight, dialog_observer=self.dialog, progress_store=None, environment=TourEnvironment(lambda _: True), navigation_timeout_ms=10, target_settle_timeout_ms=10)

    def _run_loop(self, duration_ms=20):
        loop = QEventLoop()
        QTimer.singleShot(duration_ms, loop.quit)
        loop.exec()

    def test_tc145_stale_navigation_token(self):
        self.assertTrue(self.engine.start('a5_guide'))
        session_id, generation, request_id = self.navigation.requests[-1]
        self.engine.on_surface_ready('wrong_session', generation, request_id)
        self.engine.on_surface_ready(session_id, generation, 'wrong_request')
        self.assertEqual(self.engine.state(), TourState.PREPARING_SURFACE)

    def test_tc146_navigation_watchdog(self):
        self.assertTrue(self.engine.start('a5_guide'))
        self._run_loop()
        self.assertEqual(self.engine.state(), TourState.RECOVERING)
        self.assertEqual(self.navigation.cancel_pending_calls, 1)

    def test_tc152_tc153_queued_action_advance_ordering(self):
        event_log = []
        original_unbind = self.observer.unbind
        original_hide = self.spotlight.hide_step
        self.observer.unbind = lambda: (event_log.append('unbind'), original_unbind())[1]
        self.spotlight.hide_step = lambda: (event_log.append('hide_step'), original_hide())[1]
        self.engine.state_changed.connect(lambda state: event_log.append(f'state:{state}'))
        self.assertTrue(self.engine.start('a5_guide'))
        self.engine.on_surface_ready(*self.navigation.requests[-1])
        event_log.clear()
        action_token = self.observer.binding
        self.engine.on_action_satisfied(*action_token)
        self.assertEqual(event_log[0], 'unbind')
        self.assertEqual(event_log[1], f'state:{TourState.ADVANCING_STEP}')
        self.assertIn('hide_step', event_log)
        self.assertFalse(self.observer.is_bound())
        self.assertEqual(self.engine.current_step().step_id, 'action')
        self.registry.status = AnchorStatus.NOT_FOUND
        loop = QEventLoop()
        self.engine.state_changed.connect(lambda state: loop.quit() if state is TourState.COMPLETED else None)
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
        self.assertEqual(self.engine.state(), TourState.COMPLETED)

    def test_tc154_stale_action_callback(self):
        self.assertTrue(self.engine.start('a5_guide'))
        self.engine.on_surface_ready(*self.navigation.requests[-1])
        old_token = self.observer.binding
        self.engine.cancel()
        self.engine.on_action_satisfied(*old_token)
        self.assertEqual(self.engine.state(), TourState.CANCELLED)

    def test_target_settle_retries_before_missing_policy(self):
        self.registry.status = AnchorStatus.NOT_FOUND
        self.assertTrue(self.engine.start('a5_guide'))
        self.engine.on_surface_ready(*self.navigation.requests[-1])
        self.assertEqual(self.engine.state(), TourState.RESOLVING_TARGET)
        self._run_loop()
        self.assertEqual(self.engine.state(), TourState.RECOVERING)

    def test_target_lost_reuses_missing_target_policy(self):
        self.assertTrue(self.engine.start('a5_guide'))
        self.engine.on_surface_ready(*self.navigation.requests[-1])
        self.assertEqual(self.engine.state(), TourState.WAITING_ACTION)
        self.engine.on_target_lost(*self.observer.binding, 'closed')
        self.assertEqual(self.engine.state(), TourState.RECOVERING)


# ============================================================================
# Merged from: tests/tutorial/test_tour_progress.py
# ============================================================================
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core.guidance.progress_store import GuideProgressStatus, TourProgressStore

class TestTourProgressStore(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / 'tutorial_progress.json'

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_tc166_round_trip_and_statuses(self):
        store = TourProgressStore(self.path)
        self.assertTrue(store.mark_completed('done', 2))
        self.assertTrue(store.mark_dismissed('dismissed', 1))
        self.assertFalse(list(self.path.parent.glob('*.tmp.*')))
        raw = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertIn('updated_at', raw)
        self.assertIn('completed_at', raw['guides']['done'])
        self.assertNotIn('dismissed_at', raw['guides']['done'])
        self.assertIn('dismissed_at', raw['guides']['dismissed'])
        restored = TourProgressStore(self.path)
        self.assertEqual(restored.status('done', 2).status, GuideProgressStatus.COMPLETED)
        self.assertEqual(restored.status('dismissed', 1).status, GuideProgressStatus.DISMISSED)

    def test_tc168_corrupt_json_is_quarantined(self):
        self.path.write_text('{broken', encoding='utf-8')
        store = TourProgressStore(self.path)
        self.assertEqual(store.status('g', 1).status, GuideProgressStatus.NOT_STARTED)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(list(self.path.parent.glob('tutorial_progress.corrupt.*.json'))), 1)
        self.path.write_text('[]', encoding='utf-8')
        store = TourProgressStore(self.path)
        self.assertEqual(store.status('g', 1).status, GuideProgressStatus.NOT_STARTED)
        self.assertFalse(self.path.exists())

    def test_tc167_replace_failure_keeps_snapshot_and_bytes(self):
        store = TourProgressStore(self.path)
        self.assertTrue(store.mark_completed('g', 1))
        old_bytes = self.path.read_bytes()
        with patch('core.guidance.progress_store.os.replace', side_effect=OSError('disk')):
            self.assertFalse(store.mark_completed('g', 2))
        self.assertEqual(store.status('g', 2).status, GuideProgressStatus.OUTDATED)
        self.assertEqual(self.path.read_bytes(), old_bytes)

    def test_tc169_quarantine_failure_is_read_only(self):
        self.path.write_text('{broken', encoding='utf-8')
        original = self.path.read_bytes()
        with patch('core.guidance.progress_store.os.replace', side_effect=OSError('rename')):
            store = TourProgressStore(self.path)
            self.assertEqual(store.status('g', 1).status, GuideProgressStatus.UNKNOWN)
            self.assertFalse(store.mark_completed('g', 1))
        self.assertEqual(self.path.read_bytes(), original)

    def test_tc170_future_schema_is_read_only(self):
        self.path.write_text(json.dumps({'schema_version': 99, 'guides': {}}), encoding='utf-8')
        original = self.path.read_bytes()
        store = TourProgressStore(self.path)
        self.assertEqual(store.status('g', 1).status, GuideProgressStatus.UNKNOWN)
        self.assertFalse(store.mark_completed('g', 1))
        self.assertEqual(self.path.read_bytes(), original)

    def test_tc171_v0_migrates_only_on_explicit_write(self):
        self.path.write_text(json.dumps({'schema_version': 0, 'completed_guides': {'g': 1}}), encoding='utf-8')
        original = self.path.read_bytes()
        store = TourProgressStore(self.path)
        self.assertEqual(store.status('g', 1).status, GuideProgressStatus.COMPLETED)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(store.mark_dismissed('new', 1))
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8'))['schema_version'], 1)

    def test_tc172_older_content_is_outdated(self):
        store = TourProgressStore(self.path)
        self.assertTrue(store.mark_completed('g', 1))
        self.assertEqual(store.status('g', 2).status, GuideProgressStatus.OUTDATED)
        self.assertFalse(store.is_completed('g', 2))

    def test_tc173_newer_stored_content_is_not_downgraded(self):
        store = TourProgressStore(self.path)
        self.assertTrue(store.mark_completed('g', 3))
        before = self.path.read_bytes()
        self.assertEqual(store.status('g', 2).status, GuideProgressStatus.COMPLETED_NEWER_VERSION)
        self.assertEqual(store.status('g', 2).content_version, 3)
        self.assertEqual(self.path.read_bytes(), before)


# ============================================================================
# Merged from: tests/tutorial/test_tutorial_architecture.py
# ============================================================================
import ast
import importlib.util
import os
import unittest
from pathlib import Path
from typing import Protocol

class TestTutorialArchitectureGuards(unittest.TestCase):

    def setUp(self):
        self.project_root = Path(__file__).resolve().parent.parent.parent
        self.core_tutorial_dir = self.project_root / 'core' / 'guidance'
        self.tests_dir = self.project_root / 'tests'
        self.forbidden_imports = {'PySide6.QtWidgets', 'PySide6.QtGui', 'core.project.project_service', 'workers', 'core.media', 'core.asr', 'ui'}

    def _check_source_code_for_violations(self, source_code: str, file_name: str, package: str='core.guidance') -> list[str]:
        try:
            tree = ast.parse(source_code, file_name)
        except SyntaxError as error:
            return [f'{file_name} has syntax error: {error.msg}']
        violations = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ''
                if node.level:
                    relative_base = '.' * node.level + base
                    imported = [importlib.util.resolve_name(f'{relative_base}.{alias.name}' if base else relative_base + alias.name, package) for alias in node.names]
                else:
                    imported = ([base] if base else []) + [f'{base}.{alias.name}' if base else alias.name for alias in node.names]
            else:
                continue
            for path in imported:
                if any((path == forbidden or path.startswith(forbidden + '.') for forbidden in self.forbidden_imports)):
                    violations.append(f"{file_name} imports '{path}'")
        return violations

    def test_architecture_guard_catches_importfrom_bypasses(self):
        snippets = {'from core.project import project_service': 'core.project.project_service', 'from core import media': 'core.media', 'from core import asr, unrelated': 'core.asr', 'from PySide6.QtWidgets import QPushButton': 'PySide6.QtWidgets', 'import workers.foo': 'workers.foo'}
        for source, expected in snippets.items():
            violations = self._check_source_code_for_violations(source, 'dummy.py')
            self.assertTrue(any((expected in violation for violation in violations)), f"Guard failed to catch '{expected}' in snippet: {source}")
        relative_snippets = {'from .. import media': 'core.media', 'from ..project import project_service': 'core.project.project_service'}
        for source, expected in relative_snippets.items():
            violations = self._check_source_code_for_violations(source, 'dummy.py', 'core.guidance')
            self.assertTrue(any((expected in violation for violation in violations)), f"Guard failed to catch '{expected}' in snippet: {source}")

    def test_core_tutorial_has_no_forbidden_dependencies(self):
        violations = []
        for root, _, files in os.walk(self.core_tutorial_dir):
            for filename in files:
                if not filename.endswith('.py'):
                    continue
                file_path = Path(root) / filename
                relative = file_path.relative_to(self.project_root).with_suffix('')
                parts = relative.parts
                package = '.'.join(parts[:-1])
                violations.extend(self._check_source_code_for_violations(file_path.read_text(encoding='utf-8'), file_path.name, package))
        self.assertEqual(violations, [], 'Architecture Violations found:\n' + '\n'.join(violations))

    def test_core_ports_are_protocols_only(self):
        import core.guidance.ports as ports
        core_ports = (ports.NavigationPort, ports.AnchorRegistryPort, ports.InteractionObserverPort, ports.SpotlightPort, ports.DialogObserverPort, ports.ProgressStorePort)
        for port in core_ports:
            self.assertTrue(issubclass(port, Protocol), f'{port.__name__} must be a Protocol')

    def test_acceptance_id_presence_audit(self):
        required_tcs = {'TC132', 'TC133', 'TC134', 'TC135', 'TC136', 'TC137', 'TC138', 'TC145', 'TC146', 'TC147', 'TC152', 'TC153', 'TC154', 'TC155', 'TC156', 'TC157', 'TC166', 'TC167', 'TC168', 'TC169', 'TC170', 'TC171', 'TC172', 'TC173'}
        found_tcs = set()
        for root, _, files in os.walk(self.tests_dir):
            for filename in files:
                if not filename.startswith('test_') or not filename.endswith('.py'):
                    continue
                pass
                content = (Path(root) / filename).read_text(encoding='utf-8')
                normalized = content.upper()
                found_tcs.update((tc for tc in required_tcs if tc in normalized))
        self.assertEqual(required_tcs - found_tcs, set(), f'Missing Acceptance IDs in tests: {required_tcs - found_tcs}')


# ============================================================================
# Merged from: tests/tutorial/test_ui_tutorial_b1.py
# ============================================================================
import weakref
import gc
import sys
import unittest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QVBoxLayout, QWidget
from core.guidance.models import AnchorStatus, SurfaceSpec
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.navigation_adapter import AppRouter, MainWindowRouter, NavigationAdapter

class MockAppRouter(AppRouter):

    def __init__(self):
        super().__init__()
        self._index = 0
        self._subroute = None
        self._operation = 0
        self.drawer_hidden = False
        self.drawer_animating = False
        self.cancelled = 0

    def current_index(self):
        return self._index

    def current_subroute(self):
        if self._index == 1 and (self.drawer_hidden or self.drawer_animating):
            return None
        return self._subroute

    def navigate_to_index(self, index: int, subroute: str=None):
        if index == 1 and subroute:
            self.drawer_hidden = False
            self.drawer_animating = True
        self._operation += 1
        operation_id = f'op-{self._operation}'
        return operation_id

    def finish(self, operation_id: str, index: int, subroute: str=None):
        self._index = index
        self._subroute = subroute
        self.drawer_animating = False
        self.transition_finished.emit(operation_id, index)

    def cancel_operation(self):
        self.cancelled += 1

class TestMilestoneB1AnchorAndNavigation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.registry = AnchorRegistry()
        self.router = MockAppRouter()
        self.nav = NavigationAdapter(self.router)
        self.widgets = []

    def tearDown(self):
        self.nav.cancel_pending()
        self.registry.clear()
        for widget in self.widgets:
            if widget and shiboken6.isValid(widget):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_tc139_static_anchor_resolution(self):
        main_window = QWidget()
        main_window.setObjectName('main_window')
        main_window.resize(800, 600)
        button = QPushButton('Test', main_window)
        button.setObjectName('target_btn')
        button.resize(100, 30)
        self.widgets.append(main_window)
        main_window.show()
        self.registry.register('anchor_tc139', button)
        result = self.registry.resolve('anchor_tc139')
        self.assertEqual(result.status, AnchorStatus.RESOLVED)
        self.assertEqual(result.handle.anchor_id, 'anchor_tc139')
        self.assertEqual(result.handle.host_id, 'main_window')
        self.assertIs(self.registry.get_widget(result.handle), button)

    def test_tc140_dynamic_dialog_anchor(self):
        dialog = QDialog()
        dialog.setObjectName('settings_dialog')
        layout = QVBoxLayout(dialog)
        button = QPushButton('Save')
        button.setObjectName('save_btn')
        layout.addWidget(button)
        self.widgets.append(dialog)
        dialog.show()
        self.registry.register_resolver('anchor_tc140', lambda ref=weakref.ref(dialog): ref().findChild(QPushButton, 'save_btn') if ref() is not None else None)
        result = self.registry.resolve('anchor_tc140')
        self.assertEqual(result.status, AnchorStatus.RESOLVED)
        self.assertEqual(result.handle.host_id, 'settings_dialog')

    def test_tc141_deleted_cpp_object_safe(self):
        window = QWidget()
        button = QPushButton('Delete', window)
        self.widgets.append(window)
        window.show()
        self.registry.register('anchor_tc141', button)
        button.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(shiboken6.isValid(button))
        self.assertEqual(self.registry.resolve('anchor_tc141').status, AnchorStatus.INVALID)

    def test_tc142_hidden_zombie_dialog(self):
        window = QDialog()
        window.resize(800, 600)
        button = QPushButton('Hidden', window)
        button.resize(100, 30)
        self.widgets.append(window)
        window.show()
        window.accept()
        self.registry.register('anchor_tc142', button)
        self.assertEqual(self.registry.resolve('anchor_tc142').status, AnchorStatus.NOT_VISIBLE)

    def test_tc143_same_surface_queued_ready(self):
        emitted = []
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('dashboard'), session_id='s1', generation=1, request_id='r1')
        self.assertEqual(emitted, [])
        loop = QEventLoop()
        QTimer.singleShot(5, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('s1', 1, 'r1')])

    def test_tc144_changed_surface_waits_transition(self):
        emitted = []
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('workspace', 'generate'), session_id='s2', generation=1, request_id='r2')
        self.assertEqual(emitted, [])
        loop = QEventLoop()
        QTimer.singleShot(0, lambda: self.router.finish('op-1', 1, 'generate'))
        QTimer.singleShot(20, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('s2', 1, 'r2')])
        self.assertEqual(self.nav.current_surface(), SurfaceSpec('workspace', 'generate'))

    def test_register_does_not_own_widget(self):
        widget = QWidget()
        ref = weakref.ref(widget)
        self.registry.register('weak', widget)
        del widget
        gc.collect()
        self.assertIsNone(ref())
        self.assertEqual(self.registry.resolve('weak').status, AnchorStatus.NOT_FOUND)

    def test_unregister_and_clear_invalidate_handles(self):
        widget = QWidget()
        self.widgets.append(widget)
        widget.show()
        for clear in (False, True):
            self.registry.register('anchor', widget)
            handle = self.registry.resolve('anchor').handle
            self.assertIsNotNone(handle)
            if clear:
                self.registry.clear()
            else:
                self.registry.unregister('anchor')
            self.assertIsNone(self.registry.get_widget(handle))
            self.assertEqual(self.registry.resolve('anchor').status, AnchorStatus.NOT_FOUND)

    def test_stale_navigation_transition_guarded(self):
        emitted = []
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.surface_failed.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('workspace'), session_id='A', generation=1, request_id='A')
        self.nav.navigate(SurfaceSpec('settings'), session_id='B', generation=1, request_id='B')
        self.router.finish('op-1', 1)
        self.assertEqual(emitted, [])
        self.router.finish('op-2', 5)
        self.assertEqual(emitted, [('B', 1, 'B')])

    def test_same_index_stale_finish_is_ignored(self):
        emitted = []
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('workspace'), session_id='A', generation=1, request_id='A')
        self.nav.navigate(SurfaceSpec('workspace'), session_id='B', generation=1, request_id='B')
        self.router.finish('op-1', 1)
        self.assertEqual(emitted, [])
        self.router.finish('op-2', 1)
        self.assertEqual(emitted, [('B', 1, 'B')])

    def test_route_only_same_surface_ignores_current_subroute(self):
        emitted = []
        self.router._index = 1
        self.router._subroute = 'context'
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('workspace'), session_id='s', generation=1, request_id='r')
        self.assertEqual(self.router._operation, 0)
        self.app.processEvents()
        self.assertEqual(emitted, [('s', 1, 'r')])

    def test_late_failure_is_ignored(self):
        emitted = []
        self.nav.surface_failed.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('workspace'), session_id='A', generation=1, request_id='A')
        self.nav.navigate(SurfaceSpec('settings'), session_id='B', generation=1, request_id='B')
        self.router.transition_failed.emit('op-1', 'old failure')
        self.assertEqual(emitted, [])
        self.router.transition_failed.emit('op-2', 'new failure')
        self.assertEqual(emitted, [('B', 1, 'B', 'new failure')])

    def test_cancel_queued_ready_and_failure(self):
        emitted = []
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.nav.surface_failed.connect(lambda *args: emitted.append(args))
        for route in ('dashboard', 'missing'):
            self.nav.navigate(SurfaceSpec(route), session_id='s', generation=1, request_id='r')
            self.assertEqual(emitted, [])
            self.nav.cancel_pending()
            self.app.processEvents()
            self.assertEqual(emitted, [])

    def test_cancel_pending_stops_router_settling(self):
        self.nav.navigate(SurfaceSpec('workspace'), session_id='s', generation=1, request_id='r')
        self.nav.cancel_pending()
        self.assertEqual(self.router.cancelled, 2)

    def test_unknown_route_queued_failure(self):
        emitted = []
        self.nav.surface_failed.connect(lambda *args: emitted.append(args))
        self.nav.navigate(SurfaceSpec('missing'), session_id='s', generation=1, request_id='r')
        self.assertEqual(emitted, [])
        self.app.processEvents()
        self.assertEqual(emitted, [('s', 1, 'r', 'Unknown route')])

    def test_main_window_router_settles_workspace_subroute(self):
        from unittest.mock import MagicMock
        from ui.Gui import MainWindow
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.widgets.append(window)
        window.show()
        router = MainWindowRouter(window)
        nav = NavigationAdapter(router)
        emitted = []
        nav.surface_ready.connect(lambda *args: emitted.append(args))
        nav.navigate(SurfaceSpec('workspace', 'context'), session_id='real', generation=1, request_id='real-1')
        loop = QEventLoop()
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('real', 1, 'real-1')])
        self.assertEqual(window.stack.current_index, 1)
        self.assertEqual(window.dock_tabs.currentIndex(), 1)

    def test_tc144_c_route_only_workspace_allows_hidden_drawer(self):
        from unittest.mock import MagicMock
        from ui.Gui import MainWindow
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.widgets.append(window)
        window.show()
        window.generation_dock.hide()
        router = MainWindowRouter(window)
        nav = NavigationAdapter(router)
        emitted = []
        nav.surface_ready.connect(lambda *args: emitted.append(args))
        nav.navigate(SurfaceSpec('workspace'), session_id='c', generation=1, request_id='c-1')
        loop = QEventLoop()
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('c', 1, 'c-1')])
        self.assertEqual(window.stack.current_index, 1)
        self.assertFalse(window.generation_dock.isVisible())

    def test_tc144_e_route_only_workspace_keeps_visible_drawer_tab(self):
        from unittest.mock import MagicMock
        from ui.Gui import MainWindow
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.widgets.append(window)
        window.show()
        window.generation_dock.show()
        window.dock_tabs.setCurrentIndex(1)
        router = MainWindowRouter(window)
        nav = NavigationAdapter(router)
        emitted = []
        nav.surface_ready.connect(lambda *args: emitted.append(args))
        nav.navigate(SurfaceSpec('workspace'), session_id='e', generation=1, request_id='e-1')
        loop = QEventLoop()
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('e', 1, 'e-1')])
        self.assertEqual(window.stack.current_index, 1)
        self.assertTrue(window.generation_dock.isVisible())
        self.assertEqual(window.dock_tabs.currentIndex(), 1)

    def test_tc144_d_hidden_real_drawer_opens_and_settles(self):
        from unittest.mock import MagicMock
        from ui.Gui import MainWindow
        window = MainWindow(project_service=MagicMock(), media_import_service=MagicMock())
        self.widgets.append(window)
        window.show()
        self.assertTrue(QTest.qWaitForWindowExposed(window, 2000))
        window.generation_dock.hide()
        self.app.processEvents()
        self.assertFalse(window.generation_dock.isVisible())
        router = MainWindowRouter(window)
        nav = NavigationAdapter(router)
        outcomes = []
        loop = QEventLoop()

        def on_ready(*args):
            outcomes.append(('ready', *args))
            loop.quit()

        def on_failed(*args):
            outcomes.append(('failed', *args))
            loop.quit()
        nav.surface_ready.connect(on_ready)
        nav.surface_failed.connect(on_failed)
        nav.navigate(SurfaceSpec('workspace', 'context'), session_id='d', generation=1, request_id='d-1')
        if not outcomes:
            timeout = QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(loop.quit)
            timeout.start(2000)
            loop.exec()
            timeout.stop()
        self.assertEqual(outcomes, [('ready', 'd', 1, 'd-1')])
        self.assertTrue(window.generation_dock.isVisible())
        self.assertEqual(window.dock_tabs.currentIndex(), 1)

    def test_tc144_a_hidden_drawer_settles_before_ready(self):
        emitted = []
        self.router._index = 1
        self.router._subroute = 'context'
        self.router.drawer_hidden = True
        self.nav.surface_ready.connect(lambda *args: emitted.append(args))
        self.assertIsNone(self.nav.current_surface().subroute)
        self.nav.navigate(SurfaceSpec('workspace', 'context'), session_id='s', generation=1, request_id='r')
        self.assertEqual(emitted, [])
        self.assertTrue(self.router.drawer_animating)
        QTimer.singleShot(20, lambda: self.router.finish('op-1', 1, 'context'))
        loop = QEventLoop()
        QTimer.singleShot(40, loop.quit)
        loop.exec()
        self.assertEqual(emitted, [('s', 1, 'r')])

    def test_tc144_b_animating_drawer_is_not_settled(self):
        self.router._index = 1
        self.router._subroute = 'context'
        self.router.drawer_animating = True
        self.assertIsNone(self.nav.current_surface().subroute)


# ============================================================================
# Merged from: tests/tutorial/test_ui_tutorial_b2.py
# ============================================================================
import gc
import sys
import unittest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QTextEdit, QWidget
from core.guidance.environment import TourEnvironment
from core.guidance.models import CalloutSpec, InteractionKind, InteractionSpec, SafetySpec, TargetPolicy, TourDefinition, TourState, TourStep, TourStepType
from core.guidance.tour_engine import TourEngine
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.interaction_observer import InteractionObserverAdapter

class TrackingObserver(InteractionObserverAdapter):

    def __init__(self, registry):
        super().__init__(registry)
        self.call_count = 0

    def eventFilter(self, obj, event):
        self.call_count += 1
        return super().eventFilter(obj, event)

class FakeCatalog_m13:

    def __init__(self, guide):
        self.guide = guide

    def get_guide(self, guide_id):
        return self.guide if self.guide.guide_id == guide_id else None

class FakeNavigation_m13:

    def navigate(self, *args, **kwargs):
        pass

    def cancel_pending(self):
        pass

class FakeSpotlight_m13:

    def show_target(self, *args, **kwargs):
        return True

    def show_recovery(self, *args, **kwargs):
        pass

    def hide_step(self):
        pass

    def detach_host(self):
        pass

class FakeDialogObserver_m13:

    def start(self, session_id):
        pass

    def stop(self):
        pass

class TestMilestoneB2InteractionObserver(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.registry = AnchorRegistry()
        self.observer = InteractionObserverAdapter(self.registry)
        self.widgets = []

    def tearDown(self):
        self.observer.unbind()
        self.registry.clear()
        for widget in self.widgets:
            if shiboken6.isValid(widget):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()

    def _bind(self, widget, kind, anchor_id='anchor'):
        self.widgets.append(widget)
        widget.show()
        self.registry.register(anchor_id, widget)
        resolution = self.registry.resolve(anchor_id)
        self.assertIsNotNone(resolution.handle)
        self.observer.bind(resolution.handle, InteractionSpec(kind), session_id='session', generation=7)

    def test_tc148_enum_interactions_emit_action(self):
        button = QPushButton('Click')
        emitted = []
        self.observer.action_satisfied.connect(lambda *args: emitted.append(args))
        self._bind(button, InteractionKind.CLICK)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(5, 5), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(self.observer.eventFilter(button, release))
        self.assertEqual(emitted, [('session', 7)])
        self.observer.unbind()
        line_edit = QLineEdit()
        self._bind(line_edit, InteractionKind.TEXT_COMMITTED, 'input')
        line_edit.editingFinished.emit()
        self.assertEqual(len(emitted), 2)
        self.observer.unbind()
        combo = QComboBox()
        combo.addItems(['A', 'B'])
        self._bind(combo, InteractionKind.SELECTION_CHANGED, 'selection')
        combo.setCurrentIndex(1)
        self.assertEqual(len(emitted), 3)

    def test_tc149_event_filter_does_not_swallow_business_click(self):
        button = QPushButton('Business')
        clicked = []
        button.clicked.connect(lambda: clicked.append(True))
        self._bind(button, InteractionKind.CLICK)
        self.app.sendEvent(button, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.app.sendEvent(button, QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(5, 5), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(clicked, [True])

    def test_tc150_unbind_is_idempotent_and_removes_filter(self):
        button = QPushButton('Unbind')
        emitted = []
        tracking = TrackingObserver(self.registry)
        self.widgets.append(button)
        button.show()
        self.registry.register('tracking', button)
        handle = self.registry.resolve('tracking').handle
        tracking.bind(handle, InteractionSpec(InteractionKind.CLICK), session_id='s', generation=1)
        self.app.sendEvent(button, QEvent(QEvent.Type.Enter))
        count_before = tracking.call_count
        self.assertGreater(count_before, 0)
        tracking.unbind()
        tracking.unbind()
        self.app.sendEvent(button, QEvent(QEvent.Type.Enter))
        self.assertEqual(tracking.call_count, count_before)
        tracking.bind(handle, InteractionSpec(InteractionKind.CLICK), session_id='s2', generation=2)
        self.app.sendEvent(button, QEvent(QEvent.Type.Enter))
        self.assertEqual(tracking.call_count, count_before + 1)

    def test_tc151_deleted_cpp_target_emits_target_lost(self):
        window = QWidget()
        button = QPushButton('Delete', window)
        self.widgets.append(window)
        window.show()
        self.registry.register('deleted', button)
        resolution = self.registry.resolve('deleted')
        lost = []
        self.observer.target_lost.connect(lambda *args: lost.append(args))
        self.observer.bind(resolution.handle, InteractionSpec(InteractionKind.CLICK), session_id='session', generation=9)
        button.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(shiboken6.isValid(button))
        self.assertFalse(self.observer.is_bound())
        self.assertEqual(lost, [('session', 9, 'Target widget destroyed by application')])

    def test_tc151_target_destroyed_during_waiting_action_recovers_engine(self):
        button = QPushButton('Doomed')
        self.widgets.append(button)
        button.show()
        self.registry.register('engine_target', button)
        guide = TourDefinition(schema_version=1, guide_id='guide', content_version=1, title='Test', category='test', estimated_minutes=1, steps=(TourStep('action', TourStepType.ACTION, CalloutSpec('Title', 'Body'), SafetySpec(False), anchor='engine_target', target_policy=TargetPolicy.REQUIRED, interaction=InteractionSpec(InteractionKind.CLICK)),))
        engine = TourEngine(FakeCatalog_m13(guide), self.registry, FakeNavigation_m13(), self.observer, FakeSpotlight_m13(), FakeDialogObserver_m13(), None, TourEnvironment(lambda _: True))
        self.assertTrue(engine.start('guide'))
        self.assertEqual(engine.state(), TourState.WAITING_ACTION)
        button.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(self.observer.is_bound())
        self.assertEqual(engine.state(), TourState.RECOVERING)

    def test_dialog_accepted_is_supported_by_b3_observer(self):
        from PySide6.QtWidgets import QDialog
        button = QDialog()
        self.widgets.append(button)
        button.show()
        self.app.processEvents()
        self.registry.register('dialog', button)
        handle = self.registry.resolve('dialog').handle
        emitted = []
        self.observer.action_satisfied.connect(lambda *args: emitted.append(args))
        self.observer.bind(handle, InteractionSpec(InteractionKind.DIALOG_ACCEPTED), session_id='s', generation=1)
        button.accept()
        self.assertEqual(emitted, [('s', 1)])

    def test_text_commit_without_semantic_signal_fails_safe(self):
        text_edit = QTextEdit()
        self.widgets.append(text_edit)
        text_edit.show()
        self.registry.register('text_edit', text_edit)
        handle = self.registry.resolve('text_edit').handle
        lost = []
        self.observer.target_lost.connect(lambda *args: lost.append(args))
        self.observer.bind(handle, InteractionSpec(InteractionKind.TEXT_COMMITTED), session_id='s', generation=1)
        self.assertFalse(self.observer.is_bound())
        self.assertIn('INTERACTION_BIND_FAILED', lost[0][2])

    def test_selection_without_semantic_signal_fails_safe(self):
        button = QPushButton('No selection')
        self.widgets.append(button)
        button.show()
        self.registry.register('no_selection', button)
        handle = self.registry.resolve('no_selection').handle
        lost = []
        self.observer.target_lost.connect(lambda *args: lost.append(args))
        self.observer.bind(handle, InteractionSpec(InteractionKind.SELECTION_CHANGED), session_id='s', generation=1)
        self.assertFalse(self.observer.is_bound())
        self.assertIn('INTERACTION_BIND_FAILED', lost[0][2])

    def test_non_schema_interaction_alias_is_rejected(self):
        button = QPushButton('Alias')
        self.widgets.append(button)
        button.show()
        self.registry.register('alias', button)
        handle = self.registry.resolve('alias').handle
        with self.assertRaises(ValueError):
            self.observer.bind(handle, InteractionSpec('hover'), session_id='s', generation=1)


# ============================================================================
# Merged from: tests/tutorial/test_ui_tutorial_b3.py
# ============================================================================
import gc
import sys
import unittest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QPushButton
from core.guidance.environment import TourEnvironment
from core.guidance.models import CalloutSpec, InteractionKind, InteractionSpec, SafetySpec, TargetPolicy, TourDefinition, TourState, TourStep, TourStepType
from core.guidance.tour_engine import TourEngine
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.dialog_observer import DialogLifecycleObserver
from ui.guidance.interaction_observer import InteractionObserverAdapter

class FakeCatalog_m14:

    def __init__(self, guide):
        self.guide = guide

    def get_guide(self, guide_id):
        return self.guide if self.guide.guide_id == guide_id else None

class FakeNavigation_m14:

    def navigate(self, surface, *, session_id, generation, request_id):
        return None

    def cancel_pending(self):
        return None

class FakeSpotlight_m14:

    def show_target(self, handle, callout, controls):
        return None

    def show_recovery(self, message, retry_enabled, skip_enabled, controls=None):
        return None

    def hide_step(self):
        return None

    def detach_host(self):
        return None

class FakeDialogObserver_m14:

    def start(self, session_id):
        return None

    def stop(self):
        return None

    def active_modal_handle(self):
        return None

def make_action_step(step_id, anchor, interaction):
    return TourStep(step_id=step_id, step_type=TourStepType.ACTION, callout=CalloutSpec('Title', 'Body'), safety=SafetySpec(allow_back=False), anchor=anchor, target_policy=TargetPolicy.REQUIRED, interaction=interaction)

class TestMilestoneB3DialogLifecycleObserver(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.dialog_observer = DialogLifecycleObserver()
        self.registry = AnchorRegistry()
        self.interaction_observer = InteractionObserverAdapter(self.registry, dialog_observer=self.dialog_observer)
        self.widgets = []

    def tearDown(self):
        self.interaction_observer.unbind()
        self.dialog_observer.stop()
        for widget in self.widgets:
            if shiboken6.isValid(widget):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()

    def test_tc158_show_event_tracks_dialog_without_polling(self):
        self.dialog_observer.start('s158')
        dialog = QDialog()
        self.widgets.append(dialog)
        opened = []
        self.dialog_observer.dialog_shown.connect(opened.append)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].startswith('dlg-'))
        self.assertIs(self.dialog_observer.active_dialog(), dialog)
        self.assertEqual(self.dialog_observer.active_modal_handle(), opened[0])

    def test_tc158_tour_advances_inside_real_dialog_exec(self):
        self.dialog_observer.start('s158-e2e')
        open_button = QPushButton('Open')
        self.widgets.append(open_button)
        open_button.show()
        dialog = QDialog()
        confirm_button = QPushButton('Confirm', dialog)
        confirm_button.setObjectName('confirm')
        self.widgets.append(dialog)
        open_button.clicked.connect(dialog.exec)
        confirm_button.clicked.connect(dialog.accept)
        self.registry.register('open', open_button)
        self.registry.register_resolver('confirm', lambda: self.dialog_observer.active_dialog().findChild(QPushButton, 'confirm') if self.dialog_observer.active_dialog() else None)
        guide = TourDefinition(schema_version=1, guide_id='g158-e2e', content_version=1, title='E2E', category='test', estimated_minutes=1, steps=(make_action_step('open', 'open', InteractionSpec(InteractionKind.CLICK)), make_action_step('confirm', 'confirm', InteractionSpec(InteractionKind.CLICK))))
        engine = TourEngine(catalog=FakeCatalog_m14(guide), anchor_registry=self.registry, navigation=FakeNavigation_m14(), interaction_observer=self.interaction_observer, spotlight=FakeSpotlight_m14(), dialog_observer=self.dialog_observer, progress_store=None, environment=TourEnvironment(lambda _: True))
        engine.start('g158-e2e')
        callback_errors = []

        def click_confirm_inside_modal(attempt=0):
            try:
                step = engine.current_step()
                if step is not None and step.step_id == 'confirm' and (engine.state() == TourState.WAITING_ACTION):
                    event_args = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
                    for event_type in event_args:
                        self.app.sendEvent(confirm_button, QMouseEvent(event_type, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
                    return
                if attempt >= 100:
                    raise AssertionError(f"confirm step never became ready; step={getattr(step, 'step_id', None)}, state={engine.state()}")
                QTimer.singleShot(0, lambda: click_confirm_inside_modal(attempt + 1))
                return
            except Exception as exc:
                callback_errors.append(exc)
                dialog.reject()
        QTimer.singleShot(0, click_confirm_inside_modal)
        QTimer.singleShot(2000, dialog.reject)
        self.app.processEvents()
        for event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            self.app.sendEvent(open_button, QMouseEvent(event_type, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        self.assertEqual(callback_errors, [])
        self.assertEqual(engine.state(), TourState.COMPLETED)

    def test_tc159_reject_removes_dialog_immediately(self):
        self.dialog_observer.start('s159')
        dialog = QDialog()
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        handle = self.dialog_observer.active_modal_handle()
        closed = []
        rejected = []
        self.dialog_observer.dialog_finished.connect(lambda d_id, r: closed.append((d_id, r)))
        self.dialog_observer.dialog_rejected.connect(rejected.append)
        dialog.reject()
        self.assertFalse(self.dialog_observer.has_active_dialog())
        self.assertEqual(rejected, [handle])
        self.assertEqual(closed, [(handle, QDialog.DialogCode.Rejected)])

    def test_dialog_handle_stays_unique_and_destroyed_is_not_duplicated_on_reshow(self):
        self.dialog_observer.start('s-reshow')
        dialog = QDialog()
        self.widgets.append(dialog)
        destroyed = []
        self.dialog_observer.dialog_destroyed.connect(destroyed.append)
        dialog.show()
        self.app.processEvents()
        handle = self.dialog_observer.active_modal_handle()
        dialog.reject()
        self.assertIsNone(self.dialog_observer.dialog_for_handle(handle))
        dialog.show()
        self.app.processEvents()
        self.assertEqual(self.dialog_observer.active_modal_handle(), handle)
        dialog.reject()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(destroyed, [handle])

    def test_tc160_dialog_accepted_satisfies_interaction(self):
        dialog = QDialog()
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        self.registry.register('dialog', dialog)
        handle = self.registry.resolve('dialog').handle
        emitted = []
        self.interaction_observer.action_satisfied.connect(lambda *args: emitted.append(args))
        self.interaction_observer.bind(handle, InteractionSpec(InteractionKind.DIALOG_ACCEPTED), session_id='s160', generation=1)
        dialog.accept()
        self.assertEqual(emitted, [('s160', 1)])

    def test_tc160_reject_emits_target_lost(self):
        dialog = QDialog()
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        self.registry.register('reject_dialog', dialog)
        handle = self.registry.resolve('reject_dialog').handle
        lost = []
        self.interaction_observer.target_lost.connect(lambda *args: lost.append(args))
        self.interaction_observer.bind(handle, InteractionSpec(InteractionKind.DIALOG_ACCEPTED), session_id='s160-reject', generation=2)
        dialog.reject()
        self.assertFalse(self.interaction_observer.is_bound())
        self.assertEqual(lost[0][:2], ('s160-reject', 2))
        self.assertIn('DIALOG_CLOSED_WITHOUT_ACCEPT', lost[0][2])

    def test_tc161_real_escape_rejects_modal_and_recovers(self):
        dialog = QDialog()
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        self.registry.register('esc_dialog', dialog)
        handle = self.registry.resolve('esc_dialog').handle
        guide = TourDefinition(schema_version=1, guide_id='g161-esc', content_version=1, title='Escape', category='test', estimated_minutes=1, steps=(make_action_step('esc', 'esc_dialog', InteractionSpec(InteractionKind.DIALOG_ACCEPTED)),))
        engine = TourEngine(catalog=FakeCatalog_m14(guide), anchor_registry=self.registry, navigation=FakeNavigation_m14(), interaction_observer=self.interaction_observer, spotlight=FakeSpotlight_m14(), dialog_observer=self.dialog_observer, progress_store=None, environment=TourEnvironment(lambda _: True))
        engine.start('g161-esc')
        self.assertEqual(engine.state(), TourState.WAITING_ACTION)
        QTimer.singleShot(0, lambda: self.app.sendEvent(dialog, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)))
        self.assertEqual(dialog.exec(), QDialog.DialogCode.Rejected)
        self.assertEqual(engine.state(), TourState.RECOVERING)

    def test_tc161_nested_dialogs_unwind_lifo_and_destroy_safely(self):
        self.dialog_observer.start('s161')
        parent = QDialog()
        child = QDialog(parent)
        self.widgets.extend([parent, child])
        parent.show()
        self.app.processEvents()
        child.show()
        self.app.processEvents()
        self.assertIs(self.dialog_observer.active_dialog(), child)
        child.accept()
        self.assertIs(self.dialog_observer.active_dialog(), parent)
        parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(self.dialog_observer.active_dialog())

    def test_real_qdialog_exec_closes_and_untracks(self):
        self.dialog_observer.start('s-exec')
        dialog = QDialog()
        self.widgets.append(dialog)
        QTimer.singleShot(0, dialog.accept)
        self.assertEqual(dialog.exec(), QDialog.DialogCode.Accepted)
        self.assertFalse(self.dialog_observer.has_active_dialog())


# ============================================================================
# Merged from: tests/tutorial/test_ui_tutorial_b4.py
# ============================================================================
import sys
import unittest
from unittest.mock import patch
import shiboken6
from PySide6.QtCore import QPointF, QRect, QEvent, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget
from core.guidance.models import CalloutPlacement, CalloutSpec, SafetySpec, TourState
from core.guidance.tour_engine import TourControlsFacade
from ui.guidance.anchor_registry import AnchorRegistry
from ui.guidance.spotlight_layer import DimWidget, SpotlightLayerAdapter

class MockStepControls:

    def next(self):
        pass

    def back(self):
        pass

    def skip_step(self):
        pass

    def retry(self):
        pass

    def cancel(self):
        pass

class StubEngine:

    def __init__(self):
        self._current_step_index = 1
        self._state = TourState.WAITING_ACTION
        self._step = type('Step', (), {'safety': SafetySpec(allow_back=True, allow_skip_step=False)})()

    def state(self):
        return self._state

    def current_step(self):
        return self._step

    def next(self):
        pass

    def back(self):
        pass

    def skip_step(self):
        pass

    def cancel(self, reason):
        pass

    def retry(self):
        pass

class TestMilestoneB4SpotlightLayer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.registry = AnchorRegistry()
        self.spotlight = SpotlightLayerAdapter(self.registry)
        self.host = QWidget()
        self.host.resize(800, 600)
        self.target = QPushButton('Target', self.host)
        self.target.setGeometry(100, 100, 200, 50)
        self.host.show()
        self.registry.register('target_btn', self.target)
        self.app.processEvents()

    def tearDown(self):
        self.spotlight.detach_host()
        if shiboken6.isValid(self.host):
            self.host.deleteLater()
        self.app.processEvents()

    def test_tc163_physical_hole_and_dim_widgets_geometry(self):
        result = self.registry.resolve('target_btn')
        self.assertTrue(self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls()))
        self.app.processEvents()
        self.assertEqual(self.spotlight._top_dim.geometry(), QRect(0, 0, 800, 100))
        self.assertEqual(self.spotlight._bottom_dim.geometry(), QRect(0, 150, 800, 450))
        self.assertEqual(self.spotlight._left_dim.geometry(), QRect(0, 100, 100, 50))
        self.assertEqual(self.spotlight._right_dim.geometry(), QRect(300, 100, 500, 50))

    def test_tc162_dim_widgets_are_mouse_blocking(self):
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls())
        self.assertFalse(self.spotlight._top_dim.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    def test_tc162_host_switch_hides_old_mask_immediately(self):
        first = self.registry.resolve('target_btn')
        self.spotlight.show_target(first.handle, CalloutSpec('T1', 'B1'), MockStepControls())
        self.app.processEvents()
        old_top = self.spotlight._top_dim
        dialog = QDialog(self.host)
        dialog.resize(400, 300)
        dialog_target = QPushButton('Dialog target', dialog)
        dialog_target.setGeometry(50, 50, 100, 30)
        dialog.show()
        self.registry.register('dialog_target', dialog_target)
        second = self.registry.resolve('dialog_target')
        self.spotlight.show_target(second.handle, CalloutSpec('T2', 'B2'), MockStepControls())
        self.assertFalse(old_top.isVisible())
        self.assertIs(self.spotlight._top_dim.parent(), dialog)
        dialog.deleteLater()

    def test_tc163_and_tc164_real_hit_testing(self):
        outside = QPushButton('Outside', self.host)
        outside.setGeometry(400, 400, 100, 50)
        outside.show()
        target_clicks = []
        outside_clicks = []
        self.target.clicked.connect(lambda: target_clicks.append(True))
        outside.clicked.connect(lambda: outside_clicks.append(True))
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls())
        self.app.processEvents()
        target_point = self.target.mapTo(self.host, self.target.rect().center())
        outside_point = outside.mapTo(self.host, outside.rect().center())
        target_hit = self.host.childAt(target_point)
        outside_hit = self.host.childAt(outside_point)
        self.assertIs(target_hit, self.target)
        self.assertIsInstance(outside_hit, DimWidget)
        for hit in (target_hit, outside_hit):
            self.app.sendEvent(hit, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            self.app.sendEvent(hit, QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(len(target_clicks), 1)
        self.assertEqual(outside_clicks, [])

    def test_tc164_callout_positions_correctly(self):
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('Title', 'Body'), MockStepControls())
        self.app.processEvents()
        self.assertTrue(self.spotlight._callout_widget.isVisible())
        self.assertEqual(self.spotlight._callout_widget.title_label.text(), 'Title')
        self.assertEqual(self.spotlight._callout_widget.y(), 160)

    def test_targetless_info_uses_parent_when_active_window_is_missing(self):
        adapter = SpotlightLayerAdapter(self.registry, self.host)
        with patch.object(QApplication, 'activeWindow', return_value=None):
            adapter.show_info_without_target(CalloutSpec('Info', 'Body'), MockStepControls())
        self.app.processEvents()
        self.assertIs(adapter._host_window_ref(), self.host)
        self.assertTrue(adapter._callout_widget.isVisible())
        self.assertEqual(adapter._callout_widget.title_label.text(), 'Info')
        adapter.detach_host()

    def test_recovery_uses_parent_when_active_window_is_missing(self):
        adapter = SpotlightLayerAdapter(self.registry, self.host)
        with patch.object(QApplication, 'activeWindow', return_value=None):
            adapter.show_recovery('Recovery', True, False, MockStepControls())
        self.app.processEvents()
        self.assertIs(adapter._host_window_ref(), self.host)
        self.assertTrue(adapter._callout_widget.isVisible())
        adapter.detach_host()

    def test_tc165_dim_widgets_update_on_resize_or_move(self):
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls())
        self.target.setGeometry(200, 200, 200, 50)
        self.app.processEvents()
        self.assertEqual(self.spotlight._top_dim.geometry(), QRect(0, 0, 800, 200))

    def test_tc165_ancestor_move_updates_hole(self):
        container = QWidget(self.host)
        container.setGeometry(50, 50, 250, 200)
        target = QPushButton('Nested target', container)
        target.setGeometry(20, 20, 100, 40)
        container.show()
        self.registry.register('nested_target', target)
        result = self.registry.resolve('nested_target')
        self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls())
        self.app.processEvents()
        self.assertEqual(self.spotlight._top_dim.geometry(), QRect(0, 0, 800, 70))
        target_local_geometry = target.geometry()
        container.move(50, 150)
        self.app.processEvents()
        self.assertEqual(target.geometry(), target_local_geometry)
        self.assertEqual(self.spotlight._top_dim.geometry(), QRect(0, 0, 800, 170))

    def test_callout_placement_and_cancel_control(self):
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('Title', 'Body', placement=CalloutPlacement.TOP), MockStepControls())
        self.assertLess(self.spotlight._callout_widget.y(), 100)
        self.assertEqual(self.spotlight._callout_widget.buttons['cancel'].text(), 'End Tour')

    def test_hide_step_hides_border_and_mask(self):
        result = self.registry.resolve('target_btn')
        self.spotlight.show_target(result.handle, CalloutSpec('T', 'B'), MockStepControls())
        self.spotlight.hide_step()
        self.assertFalse(self.spotlight._border_widget.isVisible())
        self.assertFalse(self.spotlight._top_dim.isVisible())
        self.assertFalse(self.spotlight._callout_widget.isVisible())

    def test_controls_facade_respects_safety_capabilities(self):
        facade = TourControlsFacade(StubEngine())
        self.assertTrue(facade.can_back)
        self.assertFalse(facade.can_skip)
        self.assertFalse(facade.can_next)
