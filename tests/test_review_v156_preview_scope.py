"""Exercise real Mode A projection and range planner, without native Qt/video."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Optional, Iterable, Sequence
import pytest
from core.review.preview_range_planner import build_selected_mode_playlists, build_timeline_audit_turns, parse_time_to_ms, segment_stable_id
from core.review.preview_playlist import VirtualPreviewPlaylist

ROOT=Path(__file__).resolve().parents[1]
PAGE=ast.parse((ROOT/'ui/pages/subtitle_review_page.py').read_text(encoding='utf-8'))
STATE=ast.parse((ROOT/'core/review/review_state.py').read_text(encoding='utf-8'))
class Status:
    APPROVED='APPROVED'; PENDING='PENDING'; RECHECK='RECHECK'
env=dict(Optional=Optional, Iterable=Iterable, Sequence=Sequence, ReviewStatus=Status,
         VirtualPreviewPlaylist=VirtualPreviewPlaylist, build_selected_mode_playlists=build_selected_mode_playlists,
         build_timeline_audit_turns=build_timeline_audit_turns, parse_time_to_ms=parse_time_to_ms,
         segment_stable_id=segment_stable_id)
for name in ('merge_intervals','subtract_interval','_subtract_many','uncovered_subranges'):
    node=next(n for n in STATE.body if isinstance(n,ast.FunctionDef) and n.name==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'state-method','exec'),env)
cls=next(n for n in PAGE.body if isinstance(n,ast.ClassDef) and n.name=='SubtitleReviewPage')
methods=['_mode_a_preview_ids','review_overlay_segments','_build_mode_a_turns','_clear_mode_a_overlay','_rebuild_playlist','_find_segment_id_at_source_ms']
for name in methods:
    node=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==name)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'page-method','exec'),env)
class Page:
    def __init__(self, approved=(), queue='pending'):
        self._segments=[{'id':k,'start':s,'end':s+1000,'text':k} for k,s in [('a',2000),('b',8000),('c',14000),('d',20000)]]
        self._seg_by_id={s['id']:(i,s) for i,s in enumerate(self._segments)}
        self._selected_snapshot_ids=['a','b','c']; self._current_page_ids=[]
        self._queue_view=queue; self._mode='selected'; self._session_active=True
        self._review_state=NS(records={k:NS(status=Status.APPROVED) for k in approved},review_position_ms=2000)
        self._duration_ms=30000; self._extra_ranges=[];self._turn_index=0;self._turns=[]
        self._mode_a_preview_segments=[];self._mode_a_preview_key=None
        self.loads=[]; self.calls=[]; self._playlist_controller=NS(current_source_ms=2000,load_playlist=lambda *a,**kw:self.loads.append((a,kw)))
        self.spin_padding_ms=NS(value=lambda:1000)
    @property
    def current_playlist(self):
        return self._turns[self._turn_index] if 0<=self._turn_index<len(self._turns) else None
    def _update_turn_controls(self,p): self.calls.append(('controls',p))
    def _sync_mini_timeline(self): self.calls.append(('timeline',self.current_playlist))
    def sync_player_surface_state(self): self.calls.append(('surface',self.current_playlist))
    def _set_playing_segment_highlight(self,s): self.calls.append(('highlight',s))
for name in methods: setattr(Page,name,env[name])

def blocks(p): return [b for turn in p._turns for b in turn.blocks]
def ids(p): return {sid for b in blocks(p) for sid in b.selected_ids}

@pytest.mark.parametrize('approved,expected',[((),{'a','b','c'}),(('a',),{'b','c'}),(('a','b'),{'c'}),(('a','b','c'),set())])
def test_playback_scope_matches_pending_queue(approved,expected):
    p=Page(approved);p._rebuild_playlist()
    assert ids(p)==expected
    assert {s['id'] for s in p.review_overlay_segments()}==expected
    assert p._selected_snapshot_ids==['a','b','c'] and len(p._segments)==4
    if not expected: assert p.loads[-1]==((None,),{}) and p.calls[-1]==('surface',None)

def test_approval_reseeks_next_pending_and_removes_old_audio():
    p=Page();p._rebuild_playlist();p._review_state.records['a']=NS(status='APPROVED')
    p._rebuild_playlist(target_segment_id='b')
    assert p.loads[-1][1]['initial_source_ms']==8000 and p.loads[-1][1]['seek_now']
    assert all(not (b.source_start_ms<3000 and b.source_end_ms>2000) for b in blocks(p))
    assert p._find_segment_id_at_source_ms(2500) is None

def test_approved_only_rereview_can_play_then_requeue():
    p=Page(('a','b','c'),'approved');p._rebuild_playlist();assert ids(p)=={'a','b','c'}
    p._review_state.records['b'].status='RECHECK';p._queue_view='pending';p._rebuild_playlist(target_segment_id='b')
    assert ids(p)=={'b'}

def test_expanded_context_does_not_restore_approved_audio():
    p=Page(('a',));p._extra_ranges=[(1000,11000)];p._rebuild_playlist()
    assert all(not (b.source_start_ms<3000 and b.source_end_ms>2000) for b in blocks(p))
    assert p._extra_ranges==[(1000,11000)]

def test_all_approved_empty_even_with_old_context_and_gap_state():
    p=Page(('a','b','c'));p._extra_ranges=[(1000,30000)];p._review_state.review_session=NS(gap_markers=['preserve'])
    p._rebuild_playlist();assert not blocks(p) and p.review_overlay_segments()==[]
    assert p._review_state.review_session.gap_markers==['preserve']

@pytest.mark.parametrize('mode',['timeline_audit','gap_audit'])
def test_other_modes_preserve_source_overlay(mode):
    p=Page(('a',));p._mode=mode;assert p.review_overlay_segments() is None

def test_inactive_review_has_no_overlay():
    p=Page();p._session_active=False;assert p.review_overlay_segments()==[]

def test_legacy_ids_stay_canonical():
    p=Page();del p._segments[0]['id'];p._seg_by_id={'idx:0':(0,p._segments[0])};p._selected_snapshot_ids=['idx:0'];p._rebuild_playlist()
    assert p.review_overlay_segments()[0]['id']=='idx:0' and 'id' not in p._segments[0]

def test_restore_and_qc_share_planner():
    src=ast.unparse(cls)
    assert 'self._turns = self._build_mode_a_turns(budget)' in src
    assert 'if key != self._mode_a_preview_key' in src
    assert 'segments=self._mode_a_preview_segments if self._mode' in src or 'segments=self._mode_a_preview_segments' in src
