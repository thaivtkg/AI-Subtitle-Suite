"""Pure planner/state regression; GUI-specific actions checked via source contracts."""
from pathlib import Path
import ast
import pytest
from core.review.review_state import ReviewSessionState, PersistedReviewSession, GapScopeItem, ReviewStatus
from core.review.review_export_planner import build_audio_audit_scope, plan_smart_review_export

SEGS=[dict(id=str(i),stt=i,start=s,end=e,text=f'sub {i}') for i,s,e in [(1,1000,2000),(2,2290,2600),(3,3100,4100),(4,5000,6000),(5,7000,8000)]]
def scope(ids,kind='both',segments=SEGS):
    return build_audio_audit_scope(segments,ids,duration_ms=9000,source_fingerprint='fp',scope_kind=kind)
def state():
    s=ReviewSessionState(source_fingerprint='fp');s.review_session.scope_ids=['1','2','3','4','5'];return s

def test_real_neighbor_gaps_and_500ms_boundary():
    got=scope(['1','2','3','5'],'gap')
    assert [(g.left_segment_id,g.right_segment_id,g.duration_ms) for g in got]==[('2','3',500),('4','5',1000)]

def test_single_sub_audio_shorter_than_500ms_is_kept():
    got=scope(['2'],'sub_audio');assert len(got)==1 and got[0].duration_ms==310 and got[0].is_auditable

def test_both_exact_source_ranges_no_unselected_sub():
    got=scope(['1','2','3','5']);assert [(g.start_ms,g.end_ms) for g in got if g.region_kind=='sub_audio']==[(1000,2000),(2290,2600),(3100,4100),(7000,8000)]
    assert len(got)==6

def test_gap_only_single_short_gap_empty():
    assert scope(['2'],'gap')==[]

def test_unknown_scope_rejected():
    with pytest.raises(ValueError): scope(['1'],'wrong')

def test_old_sidecar_defaults_gap():
    g=GapScopeItem.from_dict({'gap_id':'G01','start_ms':100,'end_ms':700});assert g.region_kind=='gap' and g.is_auditable
    assert PersistedReviewSession.from_dict({}).c_active_region_ids is None

def test_scope_changes_keep_markers_and_identity():
    s=state(); ids=s.activate_audio_audit_scope(scope(['3'],'gap'));gid=ids[0]
    m=s.add_gap_marker(gid,2600,2900,source_fingerprint='fp');s.set_gap_marker_qc(m.marker_id,'missing_speech')
    s.record_gap_heard_span(gid,2600,3100)
    new=s.activate_audio_audit_scope(scope(['5'],'gap'))
    assert new!=ids and s.get_gap_marker(m.marker_id).is_exportable
    assert s.get_gap_heard_ratio(gid)==1 and s.review_session.c_active_region_ids==new
    assert s.activate_audio_audit_scope(scope(['3'],'gap'))==ids

def test_sub_marker_not_staled_by_own_subtitle_or_creating_missing_issue():
    s=state();gid=s.activate_audio_audit_scope(scope(['2'],'sub_audio'))[0]
    m=s.add_gap_marker(gid,2300,2500,source_fingerprint='fp');s.set_gap_marker_qc(m.marker_id,'missing_speech')
    assert s.reconcile_gap_scope_with_segments(SEGS,duration_ms=9000,source_fingerprint='fp')==[]
    assert m.is_exportable and not s.missing_speech_issues

def test_sub_marker_staled_by_actual_timing_change():
    s=state();gid=s.activate_audio_audit_scope(scope(['2'],'sub_audio'))[0]
    m=s.add_gap_marker(gid,2300,2500,source_fingerprint='fp');s.set_gap_marker_qc(m.marker_id,'needs_check')
    segs=[dict(x,end=2650) if x['id']=='2' else x for x in SEGS]
    assert s.reconcile_gap_scope_with_segments(segs,duration_ms=9000,source_fingerprint='fp')==[m.marker_id]
    assert s.get_gap_item(gid).status=='stale'
    s.revalidate_gap(gid,segs,duration_ms=9000,source_fingerprint='fp')
    assert m.status=='STALE';s.reuse_stale_marker(m.marker_id);assert m.status=='LOCKED'

def test_round_trip_regions_and_active_scope():
    s=state();s.activate_audio_audit_scope(scope(['2','3']));payload=s.review_session.to_dict();loaded=PersistedReviewSession.from_dict(payload)
    assert loaded.to_dict()==payload

def test_export_only_flagged_regions_and_respects_scope():
    s=state();ids=s.activate_audio_audit_scope(scope(['2','3']));
    for gid in ids:
        g=s.get_gap_item(gid);m=s.add_gap_marker(gid,g.start_ms,g.end_ms,source_fingerprint='fp')
        if g.region_kind=='sub_audio': s.set_gap_marker_qc(m.marker_id,'needs_check')
    p=plan_smart_review_export(SEGS,s,sub_scope_ids=['2'],duration_ms=9000)
    assert len(p.marker_items)==1 and p.marker_items[0].region_kind=='sub_audio' and p.recommend_map
    assert len(p.sub_items)==1

def test_approved_sub_excluded_but_explicit_flagged_excerpt_still_exportable():
    s=state();gid=s.activate_audio_audit_scope(scope(['2'],'sub_audio'))[0];m=s.add_gap_marker(gid,2300,2500);s.set_gap_marker_qc(m.marker_id,'needs_check');s.get_record('2').status=ReviewStatus.APPROVED
    p=plan_smart_review_export(SEGS,s,sub_scope_ids=['2'],duration_ms=9000)
    assert not p.sub_items and len(p.marker_items)==1

def test_discard_stale_requires_stale_and_removes_only_target():
    s=state();ids=s.activate_audio_audit_scope(scope(['2','3'],'sub_audio'));gid=ids[0];g=s.get_gap_item(gid);m=s.add_gap_marker(gid,g.start_ms,g.end_ms)
    with pytest.raises(ValueError):s.discard_stale_audio_region(gid)
    g.status='stale';s.discard_stale_audio_region(gid)
    assert s.get_gap_item(gid) is None and s.get_gap_marker(m.marker_id) is None and s.get_gap_item(ids[1]) is not None

ROOT=Path(__file__).resolve().parents[1]
def method(name):
    t=ast.parse((ROOT/'ui/pages/subtitle_review_page.py').read_text(encoding='utf8'));c=next(x for x in t.body if isinstance(x,ast.ClassDef) and x.name=='SubtitleReviewPage');return ast.unparse(next(x for x in c.body if isinstance(x,ast.FunctionDef) and x.name==name))
def test_context_menu_only_single_row_actions_for_one_row():
    s=method('_show_table_context_menu');assert 'if count == 1:' in s and 'scope_kind=\'gap\', selected_ids=selected_ids' in s and '_choose_audio_audit_scope(selected_ids=selected_ids)' in s

def test_c_does_not_create_extra_range_via_a_controls():
    for n in ('_on_gap_selected','_on_expand_context_clicked','_on_confirm_turn_range_clicked'):
        assert "if self._mode == 'gap_audit':\n        return" in method(n)

def test_publish_rollback_restores_old_outputs(tmp_path, monkeypatch):
    import os, tempfile
    tree=ast.parse((ROOT/'core/review/review_export_worker.py').read_text(encoding='utf8'))
    f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_publish_smart_review_files')
    env={'os':os,'tempfile':tempfile};exec(compile(ast.Module(body=[f],type_ignores=[]),'worker-method','exec'),env)
    publish=env[f.name]
    out=tmp_path/'out';out.mkdir();a=out/'a.wav';b=out/'b.srt';a.write_bytes(b'old a');b.write_bytes(b'old b')
    src_a=tmp_path/'a';src_b=tmp_path/'b';src_a.write_bytes(b'new a');src_b.write_bytes(b'new b')
    actual=os.replace
    def fail_second(src,dst):
        if str(src).endswith('new_1'):raise OSError('injected publish failure')
        return actual(src,dst)
    monkeypatch.setattr(os,'replace',fail_second)
    with pytest.raises(OSError):publish([('sub_audio',str(src_a),str(a)),('srt',str(src_b),str(b))],str(out))
    assert a.read_bytes()==b'old a' and b.read_bytes()==b'old b' and len(list(out.iterdir()))==2
    monkeypatch.setattr(os,'replace',actual)
    publish([('sub_audio',str(src_a),str(a)),('srt',str(src_b),str(b))],str(out))
    assert a.read_bytes()==b'new a' and b.read_bytes()==b'new b'

def test_worker_map_required_when_exporting_marked_audio(tmp_path):
    import os
    from types import SimpleNamespace
    tree=ast.parse((ROOT/'core/review/review_export_worker.py').read_text(encoding='utf8'))
    f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='list_planned_smart_review_output_paths')
    env={'os':os,'SmartReviewExportPlan':object,'normalize_audio_format':lambda x:x};exec(compile(ast.Module(body=[f],type_ignores=[]),'worker-method','exec'),env)
    files=env[f.name](SimpleNamespace(file_tag='x',sub_items=[],marker_items=[1]),str(tmp_path),include_map=False)
    assert [Path(x).name for x in files]==['gap_review_x.wav','review_x_map.txt']
