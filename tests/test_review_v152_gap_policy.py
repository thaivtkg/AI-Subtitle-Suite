import pytest
from core.review.review_export_planner import build_gap_audit_scope, plan_smart_review_export
from core.review.review_state import ReviewSessionState, GapScopeItem, GapMarker


def seg(id, s, e):
    return {"id": id, "stt": int(id), "start_ms": s, "end_ms": e, "text": "test"}


@pytest.mark.parametrize("gap, expected", [(0, 0), (1, 0), (290, 0), (499, 0), (500, 1), (501, 1), (1850, 1)])
def test_gap_threshold(gap, expected):
    items = build_gap_audit_scope([seg("1", 0, 1000), seg("2", 1000 + gap, 3000)], ["1", "2"])
    assert len(items) == expected
    if items:
        assert items[0].duration_ms == gap


def test_single_selection_true_neighbor():
    items = build_gap_audit_scope([seg("1", 0, 1000), seg("2", 1499, 2000), seg("3", 2500, 3000)], ["3"])
    assert [(g.left_segment_id, g.right_segment_id, g.duration_ms) for g in items] == [("2", "3", 500)]


def test_first_sub_threshold():
    assert not build_gap_audit_scope([seg("1", 499, 1000)], ["1"])
    assert build_gap_audit_scope([seg("1", 500, 1000)], ["1"])[0].duration_ms == 500


def setup_state():
    segs = [seg("1", 0, 1000), seg("2", 2000, 3000), seg("3", 4000, 5000)]
    state = ReviewSessionState()
    state.review_session.scope_ids = ["1", "2", "3"]
    state.set_gap_scope(build_gap_audit_scope(segs, ["1", "2", "3"]))
    g = state.review_session.gap_scope[1]
    marker = state.add_gap_marker(g.gap_id, 3100, 3300)
    state.set_gap_marker_qc(marker.marker_id, "needs_check")
    return segs, state, marker


def test_no_leak_with_no_error_subs():
    segs, state, marker = setup_state()
    assert not plan_smart_review_export(segs, state, sub_scope_ids=["1"]).marker_items
    p = plan_smart_review_export(segs, state, sub_scope_ids=["2"])
    assert [s.segment_id for s in p.sub_items] == ["2"] and len(p.marker_items) == 1
    assert p.marker_items[0].marker_id == marker.marker_id
    assert len(plan_smart_review_export(segs, state, include_all_session=True).marker_items) == 1


def test_orphan_or_out_of_bounds_rejected():
    segs, state, marker = setup_state()
    marker.gap_id = "G99"
    assert plan_smart_review_export(segs, state, include_all_session=True).is_empty
    marker.gap_id = state.review_session.gap_scope[1].gap_id
    marker.end_ms = 4100
    assert plan_smart_review_export(segs, state, include_all_session=True).is_empty


def test_unheard_is_not_clean():
    segs, state, marker = setup_state()
    p = plan_smart_review_export(segs, state, include_all_session=True)
    assert p.clean_gap_count == 0
    state.mark_gap_heard_or_skipped(state.review_session.gap_scope[0].gap_id)
    assert plan_smart_review_export(segs, state, include_all_session=True).clean_gap_count == 1


def test_short_marker_inside_long_gap_remains_exportable():
    segs, state, marker = setup_state()
    p = plan_smart_review_export(segs, state, include_all_session=True)
    assert p.marker_items[0].duration_ms == 200


@pytest.mark.parametrize('cover_end, expected', [(1700, []), (1500, [(1500, 2000)])])
def test_threshold_after_overlap_subtraction(cover_end, expected):
    segs = [seg('1', 0, cover_end), seg('2', 100, 1000), seg('3', 2000, 3000)]
    gaps = build_gap_audit_scope(segs, ['2', '3'])
    assert [(g.start_ms, g.end_ms) for g in gaps] == expected


def test_legacy_export_keeps_short_gap():
    from core.review.review_export_planner import plan_review_export
    plan = plan_review_export([seg('1', 0, 1000), seg('2', 1290, 2000)], ['1', '2'])
    assert [g.duration_ms for g in plan.gap_items] == [290]


def test_legacy_short_gap_qc_preserved_for_export():
    segs = [seg('1', 0, 1000), seg('2', 1290, 2000)]
    state = ReviewSessionState()
    state.review_session.scope_ids = ['1', '2']
    state.set_gap_scope([GapScopeItem(gap_id='G01', left_segment_id='1', right_segment_id='2', start_ms=1000, end_ms=1290)])
    m = state.add_gap_marker('G01', 1010, 1210)
    state.set_gap_marker_qc(m.marker_id, 'needs_check')
    assert not build_gap_audit_scope(segs, ['1', '2'])
    assert plan_smart_review_export(segs, state, include_all_session=True).marker_items[0].marker_id == m.marker_id


def test_leading_gap_included_when_predecessor_is_approved():
    segs = [seg('1', 0, 1000), seg('2', 2000, 3000), seg('3', 4500, 5500)]
    # Without approved predecessor -> only internal gap #2->#3
    without_approved = build_gap_audit_scope(segs, ['2', '3'], approved_segment_ids=[])
    assert [(g.left_segment_id, g.right_segment_id, g.start_ms, g.end_ms) for g in without_approved] == [
        ('2', '3', 3000, 4500)
    ]
    # With #1 APPROVED -> includes leading gap end(#1)->start(#2) AND #2->#3
    with_approved = build_gap_audit_scope(segs, ['2', '3'], approved_segment_ids=['1'])
    assert [(g.left_segment_id, g.right_segment_id, g.start_ms, g.end_ms) for g in with_approved] == [
        ('1', '2', 1000, 2000),
        ('2', '3', 3000, 4500),
    ]
