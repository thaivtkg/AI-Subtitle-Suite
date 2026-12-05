"""V1.5.8 recovery and explicit C entry. Pure state + extracted UI methods (no Qt needed)."""
from pathlib import Path
import ast
from types import SimpleNamespace
import pytest
from core.review.review_state import ReviewSessionState, PersistedReviewSession
from core.review.review_export_planner import build_audio_audit_scope, plan_smart_review_export

SEGS = [dict(id=str(i), stt=i, start=s, end=e, text=f'sub {i}') for i,s,e in [(1,1000,2000),(2,3000,4000),(3,5000,6000),(4,7000,8000)]]
def scope(ids, kind='gap', segs=SEGS):
    return build_audio_audit_scope(segs,ids,duration_ms=9000,source_fingerprint='fp',scope_kind=kind)
def state():
    s=ReviewSessionState(source_fingerprint='fp');s.review_session.scope_ids=['1','2','3','4'];return s

def recover(s, segs=SEGS, fp='fp'):
    return s.recover_unreviewed_markers(segs,duration_ms=9000,source_fingerprint=fp)

def marked(s, target='2', start=2100, end=2500):
    gid=s.activate_audio_audit_scope(scope([target]))[0]
    return s.add_gap_marker(gid,start,end,source_fingerprint='fp')

def test_unreviewed_marker_survives_scope_switch_and_sidecar():
    s=state();m=marked(s);gid=m.gap_id
    s.activate_audio_audit_scope(scope(['4']))
    s.review_session=PersistedReviewSession.from_dict(s.review_session.to_dict())
    assert s.get_gap_marker(m.marker_id).status=='LOCKED'
    assert s.activate_audio_audit_scope(scope(['2']))==[gid]
    s.reconcile_gap_scope_with_segments(SEGS,source_fingerprint='fp')
    s.set_gap_marker_qc(m.marker_id,'needs_check')
    assert s.get_gap_marker(m.marker_id).is_exportable

def test_legacy_stale_pending_recovers_without_auto_qc():
    s=state();m=marked(s);m.status='STALE';s.get_gap_item(m.gap_id).status='stale'
    assert recover(s)==[m.marker_id]
    assert m.status=='LOCKED' and not m.is_exportable
    assert s.get_gap_item(m.gap_id).status=='unheard'
    s.set_gap_marker_qc(m.marker_id,'missing_speech')
    assert m.is_exportable

def test_legacy_id_reused_recover_unique_real_gap():
    s=state();m=marked(s);m.status='STALE'
    # Old scope replacement kept marker but reused its display ID for unrelated gap.
    s.review_session.gap_scope=scope(['4'])
    assert s.review_session.gap_scope[0].gap_id==m.gap_id
    new_id=s.activate_audio_audit_scope(scope(['2']))[0]
    assert new_id!=m.gap_id
    assert recover(s)==[m.marker_id] and m.gap_id==new_id

def test_orphan_recovery_after_reselect():
    s=state();m=marked(s);m.status='STALE';s.review_session.gap_scope=[]
    assert recover(s)==[]
    gid=s.activate_audio_audit_scope(scope(['2']))[0]
    assert recover(s)==[m.marker_id] and m.gap_id==gid

@pytest.mark.parametrize('reason',['source','fingerprint_missing','qc','exported','changed_timing','overlap','empty'])
def test_never_unsafe_recovery(reason):
    s=state();m=marked(s);m.status='STALE';g=s.get_gap_item(m.gap_id)
    segs=SEGS;fp='fp'
    if reason=='source': fp='other'
    if reason=='fingerprint_missing': m.source_fingerprint=''
    if reason=='qc': m.qc_tag='needs_check'
    if reason=='exported': m.exported_at='yesterday'
    if reason=='changed_timing': segs=[dict(x,end=2150) if x['id']=='1' else x for x in SEGS]
    if reason=='overlap': segs=SEGS+[dict(id='x',stt=5,start=2200,end=2400,text='new')]
    if reason=='empty': s.review_session.c_active_region_ids=[]
    assert recover(s,segs,fp)==[] and m.status=='STALE'

def test_empty_c_scope_preserves_history_and_export():
    s=state();m=marked(s);s.set_gap_marker_qc(m.marker_id,'needs_check')
    s.review_session.c_active_region_ids=[]
    s.review_session=PersistedReviewSession.from_dict(s.review_session.to_dict())
    assert s.review_session.c_active_region_ids==[]
    assert s.get_gap_marker(m.marker_id).is_exportable
    p=plan_smart_review_export(SEGS,s,sub_scope_ids=['2'],duration_ms=9000)
    assert len(p.marker_items)==1

ROOT=Path(__file__).resolve().parents[1]
TREE=ast.parse((ROOT/'ui/pages/subtitle_review_page.py').read_text(encoding='utf8'))
CLASS=next(x for x in TREE.body if isinstance(x,ast.ClassDef) and x.name=='SubtitleReviewPage')
def node(name):return next(x for x in CLASS.body if isinstance(x,ast.FunctionDef) and x.name==name)
def source(name):return ast.unparse(node(name))
def run_method(name,self,*args,**kwargs):
    env={'__builtins__':__builtins__};exec('from __future__ import annotations',env)
    mod=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),node(name)],type_ignores=[])
    exec(compile(ast.fix_missing_locations(mod),'ui-extracted','exec'),env)
    return env[name](self,*args,**kwargs)

def test_c_empty_scope_never_falls_back_to_all():
    s=state();m=marked(s);s.review_session.c_active_region_ids=[]
    obj=SimpleNamespace(_review_state=s,_active_gap_id=m.gap_id,_active_marker_id=m.marker_id)
    obj._mode_c_gaps=lambda:run_method('_mode_c_gaps',obj)
    assert obj._mode_c_gaps()==[]
    assert run_method('_ensure_active_gap_selected',obj) is None
    assert obj._active_gap_id is None and obj._active_marker_id is None
    assert run_method('_build_mode_c_playlist',obj,None) is None
    s.review_session.c_active_region_ids=None
    assert len(obj._mode_c_gaps())==1

def test_dropdown_and_button_use_scope_dialog():
    assert 'self._choose_audio_audit_scope()' in source('_on_mode_changed')
    assert 'self.btn_open_mode_c.clicked.connect(self._choose_audio_audit_scope)' in (ROOT/'ui/pages/subtitle_review_page.py').read_text()
    s=source('_choose_audio_audit_scope')
    assert 'QRadioButton' in s and 'QDialog.DialogCode.Accepted' in s and "scope_kind='empty'" in s
    assert 'self.combo_mode.setCurrentIndex(self.combo_mode.findData(self._mode))' in s

def test_menu_scope_and_single_only_actions():
    s=source('_show_table_context_menu')
    assert 'Nghiệm thu audio C' in s and 'Nghiệm thu gap' in s and 'if count == 1:' in s
    assert '_choose_audio_audit_scope(selected_ids=selected_ids)' in s

def test_empty_entry_preserves_saved_scope_and_clears_player():
    s=source('enter_mode_c')
    assert "if scope_kind == 'empty':\n        rs.c_active_region_ids = []" in s
    assert 'self._select_gap(self._active_gap_id' in s
    assert 'self._playlist_controller.load_playlist' in source('_select_gap')
    assert 'self.sync_player_surface_state()' in source('_select_gap')
