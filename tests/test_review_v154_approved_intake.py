"""QC intake regression; test actual MainWindow route without importing the full Qt app."""
import ast
from pathlib import Path
from types import SimpleNamespace
import uuid
from core.review.review_state import (ReviewSessionState, ReviewStatus, ReviewActivation,
    compute_segment_audio_hash, compute_segment_visual_hash, compute_segment_content_hash)


def test_partition_nonmutating():
    s = ReviewSessionState()
    s.get_record('a').status = ReviewStatus.APPROVED
    s.get_record('c').status = ReviewStatus.RECHECK
    before = s.to_dict()
    assert s.partition_review_intake(['a','b','c','b']) == (['b','c'], ['a'])
    assert s.to_dict() == before


def handler():
    p = Path(__file__).resolve().parents[1] / 'ui/Gui.py'
    tree = ast.parse(p.read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MainWindow')
    f = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_on_send_to_review_requested')
    calls = []
    ns = {'uuid':uuid,'ReviewActivation':ReviewActivation,
          'Toast':SimpleNamespace(show_info=lambda _, msg: calls.append(('notice',msg)),
                                  show_warning=lambda _, msg: calls.append(('warning',msg)))}
    exec(compile(ast.Module(body=[f], type_ignores=[]), str(p), 'exec'), ns)
    return ns[f.name], calls


def fake_window(calls):
    segs = [dict(id=str(i), stt=i,start_ms=i*3000,end_ms=i*3000+1000,text=f'line {i}') for i in range(1,4)]
    s = ReviewSessionState(source_fingerprint='fp')
    for seg in segs[:2]:
        s.approve_segment(seg['id'], content_hash=compute_segment_content_hash(seg,source_fingerprint='fp'),
                          audio_hash=compute_segment_audio_hash(seg,source_fingerprint='fp'),
                          visual_hash=compute_segment_visual_hash(seg), start_ms=seg['start_ms'], end_ms=seg['end_ms'])
    identity = ('p','fp','video','default')
    page = SimpleNamespace(review_state=s,activate_selection=lambda ids,*a,**kw: calls.append(('activate',ids)) or True)
    obj = SimpleNamespace(page_subtitle_review=page,sub_editor=SimpleNamespace(all_segments=segs),
        _review_bound_identity=identity,_review_activation_epoch=7,_review_activation=None,
        _has_valid_review_activation=lambda:False,
        _current_review_identity=lambda:identity,_resolve_review_media_path=lambda:'video',
        _reconcile_review_qc_state=lambda **kw:s.reconcile_with_segments(segs),
        playback_coordinator=SimpleNamespace(reset_review_context=lambda:calls.append(('reset',)),
                                               acquire_review_lease=lambda **kw:calls.append(('lease',))),
        switch_page=lambda *a,**kw:calls.append(('switch',)),stack=SimpleNamespace(currentIndex=lambda:6),
        _persist_review_sidecar_if_possible=lambda **kw:calls.append(('save',)),
        _sync_workspace_player_lock_ui=lambda:None)
    return obj,s,segs


def test_all_approved_can_still_be_sent_for_re_review():
    run, calls = handler()
    w, s, _ = fake_window(calls)
    before = s.to_dict()
    run(w, ['1', '2'])
    assert w._review_activation is not None and w._review_activation.selected_ids == ['1', '2']
    assert ('activate', ['1', '2']) in calls
    assert s.to_dict() == before


def test_mixed_includes_both_approved_and_pending_without_blocking():
    run, calls = handler()
    w, s, _ = fake_window(calls)
    run(w, ['1', '2', '3'])
    assert w._review_activation.selected_ids == ['1', '2', '3']
    assert ('activate', ['1', '2', '3']) in calls
    assert s.records['1'].status == s.records['2'].status == ReviewStatus.APPROVED


def test_changed_approved_rechecked_before_activation():
    run, calls = handler()
    w, s, segs = fake_window(calls)
    segs[0]['text'] = 'edited'
    run(w, ['1', '2'])
    assert s.records['1'].status == ReviewStatus.RECHECK
    assert ('activate', ['1', '2']) in calls
    assert s.records['2'].status == ReviewStatus.APPROVED
