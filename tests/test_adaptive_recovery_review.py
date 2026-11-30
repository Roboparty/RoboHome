"""Independent authenticated replay and projection checks for adaptive recovery."""
import copy
from pathlib import Path

import pytest

import layout_recovery as lr
import layout_recovery_evidence as ev
from furnishing_fulfillment import project_available_furnishing
from test_adaptive_recovery import fixture
from test_function_recovery import write_case


def proof_case(root):
    original, selected, report, domains = fixture()
    feedback = write_case(root, original, selected, domains, report)
    plan = lr.plan_recovery(original, selected, feedback['report'], domains, {})
    reference = ev.omission_evidence(root, root, feedback, plan)
    omissions = {eid: reference for eid in plan['layout_omitted_entity_ids']}
    return original, selected, plan, reference, omissions


def test_real_adaptive_proof_roundtrip_and_group_reference_completeness(tmp_path):
    original, selected, plan, reference, omissions = proof_case(tmp_path)
    ev.validate_layout_omissions(original, omissions)
    with pytest.raises(ValueError, match='inconsistent omission evidence'):
        ev.validate_layout_omissions(original, {'desk': reference})
    result, _, _ = project_available_furnishing(selected, {'entities': original['entities']},
                                               original=original, layout_omissions=omissions)
    assert {e['entity_id'] for e in result['entities']} == {'shelf', 'sofa'}
    assert [p['entity_id'] for p in plan['fixed_entities']] == ['sofa']


@pytest.mark.parametrize('field,value', [('infeasibility_proven', True),
    ('replacement_exhausted', True), ('native_failure_status', 'infeasible_on_declared_pose_grid')])
def test_semantic_proof_changes_rejected_even_with_updated_byte_hash(tmp_path, field, value):
    original, _, _, reference, omissions = proof_case(tmp_path)
    proof = lr.read(reference['proof_path'])
    proof[field] = value
    lr.save(reference['proof_path'], proof)
    changed = dict(reference, proof_sha256=lr.sha(reference['proof_path']))
    with pytest.raises(ValueError, match='layout_omission_evidence_invalid'):
        ev.validate_layout_omissions(original, {eid: changed for eid in omissions})


def test_projection_keeps_earlier_living_omission_and_qualified_sources(tmp_path):
    original, goal, report, domains = fixture()
    rug = dict(entity_id='rug', room_id='q', role='rug', category='rug',
               requirements={'best_effort_furnishing': True})
    original['entities'].append(rug); original['furniture'].append({'entity_id': 'rug'})
    goal['entities'].append(copy.deepcopy(rug))
    goal['furniture'].append(dict(entity_id='rug', candidate_asset_ids=['rug_a'], candidate_record_ids=['rug_ref']))
    domains['rug'] = ['rug_a']
    first = dict(status='search_budget_exhausted', passed=False, rooms=[dict(room_id='q',
        passed=False, budget_exhausted=True, conflict_evidence=[dict(entity_ids=['rug'], reason='furniture_collision', count=1)])])
    feedback = write_case(tmp_path, original, goal, domains, first)
    first_plan = lr.plan_recovery(original, goal, feedback['report'], domains, {})
    rug_reference = ev.omission_evidence(tmp_path, tmp_path, feedback, first_plan)
    old_omissions = {'rug': rug_reference}
    spec = {'entities': original['entities']}
    selected, _, ledger = project_available_furnishing(goal, spec, original=original,
        stop_reason='layout_recovery_optional_gap', layout_omissions=old_omissions)
    previous = tmp_path/'second'; previous.mkdir()
    feedback = write_case(previous, original, selected, domains, report)
    lr.save(previous/'qualified_goal_request.json', goal)
    lr.save(previous/'furnishing_fulfillment.json', ledger)
    lr.save(previous/'dynamic_selection.json', dict(passed=True, fulfillment=ledger, excluded_by_need={}))
    plan = lr.plan_recovery(original, selected, feedback['report'], domains, {})
    reference = ev.omission_evidence(tmp_path, previous, feedback, plan)
    plan['layout_omissions'] = dict(old_omissions, **{eid: reference for eid in plan['layout_omitted_entity_ids']})
    destination = tmp_path/'third'; destination.mkdir()
    projected, selection = lr.project_optional_layout(tmp_path, previous, destination, plan, spec)
    assert {e['entity_id'] for e in projected['entities']} == {'shelf', 'sofa'}
    assert selection['rounds'] == [] and selection['activated_asset_count'] == 0
    assert lr.read(destination/'qualified_goal_request.json') == goal
    assert lr.read(destination/'candidate_pool.json') == lr.read(previous/'candidate_pool.json')
