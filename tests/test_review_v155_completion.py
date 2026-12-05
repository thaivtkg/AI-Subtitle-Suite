"""Isolated regression tests for exact Review methods (no Qt/native playback required)."""
import ast
import copy
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Optional, Sequence
import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ast.parse((ROOT / 'ui/pages/subtitle_review_page.py').read_text(encoding='utf-8'))
GUI = ast.parse((ROOT / 'ui/Gui.py').read_text(encoding='utf-8'))
STATE = ast.parse((ROOT / 'core/review/review_state.py').read_text(encoding='utf-8'))

class Status:
    APPROVED='APPROVED'; RECHECK='RECHECK'; PENDING='PENDING'; PREVIEWED='PREVIEWED'
    MISSING_SPEECH='MISSING_SPEECH'; NEEDS_FIX='NEEDS_FIX'

class Blocker:
    def __init__(self, obj): pass
    def __enter__(self): return self
    def __exit__(self,*args): pass

class Button:
    def setChecked(self,v): self.checked=v
    def hide(self): self.hidden=True

class Dialog:
    calls=[]
    @classmethod
    def information(cls,*args): cls.calls.append(args)

def method(tree, klass, name):
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==klass)
    return next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==name)

def compile_method(tree,klass,name):
    node=method(tree,klass,name)
    env=dict(ReviewStatus=Status, MIN_GAP_AUDIT_MS=500, Sequence=Sequence, Optional=Optional,
             QSignalBlocker=Blocker, QMessageBox=Dialog, copy=copy, parse_time_to_ms=int,
             _utc_now_iso=lambda:'now')
    exec(compile(ast.Module(body=[node],type_ignores=[]),'<actual source method>','exec'),env)
    return env[name]

complete=compile_method(PAGE,'SubtitleReviewPage','is_mode_a_queue_completed')
requeue=compile_method(PAGE,'SubtitleReviewPage','_show_requeued_targets')
apply=compile_method(PAGE,'SubtitleReviewPage','_apply_batch_qc_action')
finish=compile_method(GUI,'MainWindow','_on_review_completion_requested')

class Page:
    is_mode_a_queue_completed=complete
    _show_requeued_targets=requeue
    _apply_batch_qc_action=apply
    def __init__(self,statuses):
        self._session_active=True; self._mode='selected'; self._queue_view='pending'; self._active_filter='ALL'
        self._selected_snapshot_ids=list(statuses); self._seg_by_id={k:(i,{'start':i*1000,'end':i*1000+800}) for i,k in enumerate(statuses)}
        self._review_state=NS(records={k:NS(status=v) for k,v in statuses.items()},review_session=NS(gap_scope=[],gap_markers=[]),missing_speech_issues=[],updated_at='old')
        self._review_state.set_segment_status=lambda sid,status,**kw: setattr(self._review_state.records[sid],'status',status)
        self._review_state.approve_segment=lambda sid,**kw: setattr(self._review_state.records[sid],'status',Status.APPROVED)
        self._batch_selected_ids=list(statuses); self._active_segment_id=next(iter(statuses),None)
        self._filtered_ids=list(statuses); self._current_page_ids=list(statuses);self._page_size=2;self._current_page=0
        self._cursor_save_timer=NS(stop=lambda:None);self.edit_note=NS(text=lambda:'');self._loaded_focus_note='';self._note_dirty_by_user=False
        self.btn_queue_pending=Button();self.btn_queue_approved=Button();self.btn_requeue_approved=Button();self._filter_buttons={'ALL':Button(),'RECHECK':Button()}
        self.table=NS(verticalScrollBar=lambda:None);self.events=[];self.unsaved=False
        self.review_state_changed=NS(emit=lambda:self.events.append('save'))
        self.review_completion_requested=NS(emit=lambda:self.events.append('finish'))
    def _resolve_qc_targets(self): return self._batch_selected_ids,True
    def _ordered_session_ids(self): return list(self._selected_snapshot_ids)
    def _matches_filter(self,sid):
        st=self._review_state.records[sid].status
        return st==Status.APPROVED if self._queue_view=='approved' else st!=Status.APPROVED and (self._active_filter=='ALL' or st==self._active_filter)
    def _refresh_table_and_metrics(self): self._filtered_ids=[sid for sid in self._ordered_session_ids() if self._matches_filter(sid)]
    def _compute_hashes_for_segment(self,seg): return ('full','audio','visual')
    def has_unsaved_quick_edit(self): return self.unsaved
    def capture_session_snapshot(self): self.events.append('snapshot')
    def _show_notice(self,msg): self.events.append(msg)

@pytest.mark.parametrize('mode,queue,expected',[('selected','pending',True),('selected','approved',False),('timeline_audit','pending',False),('gap_audit','pending',False)])
def test_mode_and_rereview(mode,queue,expected):
    p=Page({'a':Status.APPROVED});p._mode=mode;p._queue_view=queue
    assert p.is_mode_a_queue_completed()==expected

@pytest.mark.parametrize('st',[Status.PENDING,Status.RECHECK,Status.PREVIEWED,Status.NEEDS_FIX,Status.MISSING_SPEECH])
def test_hidden_pending_prevents_finish(st):
    p=Page({'a':Status.APPROVED,'b':st});p._filtered_ids=[]
    assert not p.is_mode_a_queue_completed()

@pytest.mark.parametrize('st,dur,expected',[('unheard',500,False),('unheard',499,True),('stale',2000,False),('heard',2000,True),('skipped',2000,True)])
def test_gap_blocks_completion(st,dur,expected):
    p=Page({'a':Status.APPROVED});p._review_state.review_session.gap_scope=[NS(duration_ms=dur,status=st)]
    assert p.is_mode_a_queue_completed()==expected

@pytest.mark.parametrize('st,exportable,stamp,expected',[('LOCKED',False,'',False),('STALE',False,'',False),('DRAFT',False,'',False),('FLAGGED',True,'',False),('FLAGGED',True,'exported',True),('DISMISSED',False,'',True)])
def test_marker_blocks_completion(st,exportable,stamp,expected):
    p=Page({'a':Status.APPROVED});p._review_state.review_session.gap_markers=[NS(status=st,is_exportable=exportable,exported_at=stamp)]
    assert p.is_mode_a_queue_completed()==expected

def test_recheck_from_approved_moves_to_pending_without_finish():
    p=Page({'a':Status.APPROVED,'b':Status.APPROVED});p._queue_view='approved'
    assert p._apply_batch_qc_action(Status.RECHECK,None,'Cần duyệt lại')
    assert p._queue_view=='pending' and p._filtered_ids==['a','b'] and p._batch_selected_ids==['a','b']
    assert p.events[-2:]==['snapshot','save'] and 'finish' not in p.events

def test_approve_last_emits_after_save():
    p=Page({'a':Status.RECHECK});assert p._apply_batch_qc_action(Status.APPROVED,None,'Đạt')
    assert p.events[-3:]==['snapshot','save','finish']

def test_approve_last_visible_not_last_in_scope():
    p=Page({'a':Status.RECHECK,'b':Status.PENDING});p._batch_selected_ids=['a'];p._active_filter='RECHECK';p._filtered_ids=['a']
    assert p._apply_batch_qc_action(Status.APPROVED,None,'Đạt')
    assert p._filtered_ids==[] and 'finish' not in p.events

def test_unsaved_quick_edit_is_not_lost():
    p=Page({'a':Status.RECHECK});p.unsaved=True
    assert not p._apply_batch_qc_action(Status.APPROVED,None,'Đạt')
    assert p._review_state.records['a'].status==Status.RECHECK

@pytest.mark.parametrize('valid,index,busy,success,expected',[(True,6,False,True,1),(True,6,False,False,0),(False,6,False,True,0),(True,1,False,True,0),(True,6,True,True,0)])
def test_gui_completion_save_and_lease_gate(valid,index,busy,success,expected):
    Dialog.calls.clear(); ended=[]
    win=NS(page_subtitle_review=Page({'a':Status.APPROVED}),stack=NS(currentIndex=lambda:index),_has_valid_review_activation=lambda:valid,
           _review_export_worker=object() if busy else None,_end_review_session_and_release_player=lambda **kw:ended.append(kw) or success)
    finish(win)
    assert len(Dialog.calls)==expected
    if ended: assert ended==[{'return_to_workspace':True}]

def test_navigation_does_not_end_review():
    assert '_end_review_session_and_release_player' not in ast.unparse(method(GUI,'MainWindow','switch_page'))

def test_notice_uses_fixed_slot_and_elides():
    s=ast.unparse(PAGE)
    assert 'notice_slot.setFixedHeight(28)' in s and 'TextElideMode.ElideRight' in s
    assert 'self.main_splitter.setSizes(splitter_sizes)' in s

def test_export_guard_and_reqc_reset_are_present():
    s=ast.unparse(method(GUI,'MainWindow','_on_review_export_selected_requested'))
    assert '== export_session_id and do_gap_audio' in s and 'gm.is_exportable and key in exported_mids' in s
    for name in ['set_gap_marker_qc','update_gap_marker_timing']:
        assert "marker.exported_at = ''" in ast.unparse(method(STATE,'ReviewSessionState',name))
