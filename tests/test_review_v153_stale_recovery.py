import pytest
from core.review.review_state import ReviewSessionState
from core.review.review_export_planner import build_gap_audit_scope, plan_smart_review_export


def seg(i, a, b):
    return dict(id=str(i), stt=i, start_ms=a, end_ms=b, text='test')


def setup_gap():
    segs = [seg(1, 0, 1000), seg(2, 4000, 5000)]
    state = ReviewSessionState(source_fingerprint='source-A')
    state.review_session.scope_ids = ['1', '2']
    state.set_gap_scope(build_gap_audit_scope(segs, ['1', '2'], source_fingerprint='source-A'))
    gap = state.review_session.gap_scope[0]
    marker = state.add_gap_marker(gap.gap_id, 2000, 2200)
    return segs, state, gap, marker


def stale(g, m):
    g.status = 'stale'
    m.status = 'STALE'


def test_recovery_keeps_old_marker_unexportable_until_explicit_qc():
    segs, state, g, m = setup_gap()
    state.set_gap_marker_qc(m.marker_id, 'missing_speech')
    stale(g, m)
    state.record_gap_heard_span(g.gap_id, 1000, 4000)
    fresh = state.revalidate_gap(g.gap_id, segs)
    assert fresh.status == 'unheard'
    assert not state.missing_speech_issues
    assert plan_smart_review_export(segs, state, include_all_session=True).is_empty
    state.reuse_stale_marker(m.marker_id)
    assert m.status == 'LOCKED' and not m.qc_tag and not m.exported_at
    assert plan_smart_review_export(segs, state, include_all_session=True).is_empty
    state.set_gap_marker_qc(m.marker_id, 'needs_check')
    assert fresh.status == 'has_error'
    assert len(plan_smart_review_export(segs, state, include_all_session=True).marker_items) == 1


def test_delete_stale_and_revalidate_then_mark_again():
    segs, state, g, m = setup_gap()
    stale(g, m)
    assert state.delete_gap_marker(m.marker_id)
    assert g.status == 'stale'  # must not clear without checking live source
    fresh = state.revalidate_gap(g.gap_id, segs)
    new = state.add_gap_marker(fresh.gap_id, 2100, 2400)
    state.set_gap_marker_qc(new.marker_id, 'needs_check')
    assert fresh.status == 'has_error'


def test_stale_history_does_not_poison_fresh_gap():
    segs, state, g, m = setup_gap()
    stale(g, m)
    state.set_gap_scope(build_gap_audit_scope(segs, ['1','2'], source_fingerprint='source-A'))
    assert state.get_gap_item(g.gap_id).status == 'unheard'
    assert m.status == 'STALE'
    state.add_gap_marker(g.gap_id, 2500, 2700)


@pytest.mark.parametrize('segs', [
    [seg(1, 0, 3601), seg(2, 4000, 5000)],
    [seg(1, 0, 1000), seg(3, 1500, 2500), seg(2, 4000, 5000)],
    [seg(1, 0, 1000)],
])
def test_real_invalid_gap_stays_locked(segs):
    _, state, g, m = setup_gap()
    stale(g, m)
    with pytest.raises(ValueError): state.revalidate_gap(g.gap_id, segs)
    assert g.status == 'stale'
    with pytest.raises(ValueError): state.add_gap_marker(g.gap_id, 2000, 2200)


def test_changed_source_does_not_unlock():
    segs, state, g, m = setup_gap(); stale(g,m)
    with pytest.raises(ValueError): state.revalidate_gap(g.gap_id, segs, source_fingerprint='source-B')


def test_shrunk_gap_accepts_new_marker_but_not_old_outside():
    _, state, g, m = setup_gap(); stale(g,m)
    segs = [seg(1, 0, 2300), seg(2, 4000, 5000)]
    fresh = state.revalidate_gap(g.gap_id, segs)
    assert fresh.start_ms == 2300
    with pytest.raises(ValueError): state.reuse_stale_marker(m.marker_id)
    state.add_gap_marker(g.gap_id, 2500, 2800)


def test_reuse_rejects_unverified_source_or_overlap():
    segs, state, g, m = setup_gap(); stale(g,m)
    state.revalidate_gap(g.gap_id, segs)
    m.source_fingerprint = ''
    with pytest.raises(ValueError): state.reuse_stale_marker(m.marker_id)
    m.source_fingerprint = 'source-A'
    state.add_gap_marker(g.gap_id, 2000, 2250)
    with pytest.raises(ValueError): state.reuse_stale_marker(m.marker_id)


def test_reused_display_id_does_not_transfer_qc_or_coverage():
    segs, state, g, m = setup_gap()
    state.set_gap_marker_qc(m.marker_id, 'missing_speech')
    state.record_gap_heard_span(g.gap_id, 1000, 4000)
    new_segs = [seg(3, 0, 1000), seg(4, 4000, 5000)]
    state.set_gap_scope(build_gap_audit_scope(new_segs, ['3','4'], source_fingerprint='source-A'))
    assert m.status == 'STALE' and not state.missing_speech_issues
    assert state.get_gap_heard_ratio(g.gap_id) == 0
    assert state.get_gap_item(g.gap_id).status == 'unheard'


def test_roundtrip_does_not_reapprove_marker():
    segs, state, g, m = setup_gap(); stale(g,m)
    state.revalidate_gap(g.gap_id, segs)
    restored = ReviewSessionState.from_dict(state.to_dict())
    assert restored.get_gap_item(g.gap_id).status == 'unheard'
    assert restored.get_gap_marker(m.marker_id).status == 'STALE'
    restored.reconcile_gap_scope_with_segments(segs, source_fingerprint='source-A')
    assert restored.get_gap_item(g.gap_id).status == 'unheard'
    restored.reuse_stale_marker(m.marker_id)
    assert restored.get_gap_marker(m.marker_id).status == 'LOCKED'


def test_qc_rejects_orphan_marker():
    _, state, g, m = setup_gap()
    m.gap_id = 'absent'
    with pytest.raises(ValueError): state.set_gap_marker_qc(m.marker_id, 'needs_check')
