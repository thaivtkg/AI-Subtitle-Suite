from pathlib import Path
import wave
import pytest
from core.review.review_export_planner import build_gap_audit_scope, plan_smart_review_export
from core.review.review_state import ReviewSessionState, ReviewStatus


def fixture_data():
    segs = [dict(id=str(i), stt=i, start_ms=(i-1)*3000, end_ms=(i-1)*3000+1000, text=f'Test {i}') for i in range(1,5)]
    state = ReviewSessionState(source_fingerprint='source-A')
    state.review_session.scope_ids = ['1','2','3','4']
    state.set_gap_scope(build_gap_audit_scope(segs, ['1','2','3','4'], source_fingerprint='source-A'))
    state.set_segment_status('2', ReviewStatus.PREVIEWED)
    state.set_segment_status('4', ReviewStatus.NEEDS_FIX, issue_tags=['wrong_text'])
    state.get_record('1').status = ReviewStatus.APPROVED
    g1,g2,g3 = state.review_session.gap_scope
    m1 = state.add_gap_marker(g1.gap_id, 1200, 1500)
    m2 = state.add_gap_marker(g2.gap_id, 4200, 4500)
    state.set_gap_marker_qc(m1.marker_id, 'needs_check')
    state.set_gap_marker_qc(m2.marker_id, 'missing_speech')
    return segs,state,g1,g2,m1,m2

@pytest.mark.parametrize('stale_parent,stale_marker', [(False,False),(True,False),(False,True),(True,True)])
def test_explicit_selection_with_stale(stale_parent,stale_marker):
    segs,s,g1,g2,m1,m2=fixture_data()
    if stale_parent: g1.status='stale'
    if stale_marker: m1.status='STALE'
    before=s.to_dict()
    p=plan_smart_review_export(segs,s,sub_scope_ids=['2','3'])
    assert [x.stt for x in p.sub_items]==[2,3]
    assert [x.status for x in p.sub_items]==[ReviewStatus.PREVIEWED, ReviewStatus.PENDING]
    assert [x.marker_id for x in p.marker_items]==([m2.marker_id] if stale_parent or stale_marker else [m1.marker_id,m2.marker_id])
    assert s.to_dict()==before


def test_whole_session_stays_error_only():
    segs,s,*_=fixture_data()
    p=plan_smart_review_export(segs,s,include_all_session=True)
    assert [x.stt for x in p.sub_items]==[4]
    assert len(p.marker_items)==2


def test_approved_excluded_even_when_explicit():
    segs,s,*_=fixture_data()
    p=plan_smart_review_export(segs,s,sub_scope_ids=['1','2'])
    assert [x.stt for x in p.sub_items]==[2]


def test_empty_selection_not_whole_session():
    segs,s,*_=fixture_data()
    assert plan_smart_review_export(segs,s,sub_scope_ids=[]).is_empty


def test_stale_only_still_export_sub_bundle():
    segs,s,g1,g2,m1,m2=fixture_data()
    g1.status=g2.status='stale'; m1.status=m2.status='STALE'
    p=plan_smart_review_export(segs,s,sub_scope_ids=['2','3'])
    assert len(p.sub_items)==2 and not p.marker_items and not p.is_empty


def test_export_worker_creates_bundle_and_correct_labels(tmp_path,monkeypatch):
    pytest.importorskip('PySide6')
    from core.review import review_export_worker as worker
    segs,s,g1,g2,m1,m2=fixture_data();g1.status='stale';m1.status='STALE'
    p=plan_smart_review_export(segs,s,sub_scope_ids=['2','3'])
    calls=[]
    def cut(src,a,b,out,**kwargs):
        calls.append((a,b))
        with wave.open(str(out),'wb') as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(8000); f.writeframes(b'\x00\x00' * (8*(b-a)))
        return out
    monkeypatch.setattr(worker,'export_segment_audio',cut)
    source=tmp_path/'source.mp4';source.touch()
    r=worker.execute_smart_review_export(str(source),p,str(tmp_path),ffmpeg_exe='unused',include_map=True,sub_separator_ms=0,gap_separator_ms=0)
    assert r.sub_audio_path and r.srt_path and r.gap_audio_path and r.map_path
    assert len(r.exported_files)==4
    text=Path(r.srt_path).read_text(encoding='utf-8-sig')
    assert '[QC: ĐÃ XEM THỬ]' in text and '[QC: CHƯA DUYỆT]' in text
    assert '00:00:03,000 --> 00:00:04,000' in text
    assert calls==[(3000,4000),(6000,7000),(4200,4500)]
    with wave.open(r.sub_audio_path,'rb') as f: assert f.getnframes()==16000
    with wave.open(r.gap_audio_path,'rb') as f: assert f.getnframes()==2400
