"""Review regression: a floor plant must participate in adaptive room scoring.

Run: .venv/bin/python -m pytest -q test_living_side_review.py
External source qualification is stubbed; native plant poses, placement gates,
room scoring and solver recursion run unchanged. Anchor domains have one pose.
"""
from test_residential_group_search import joint, piece, plan
import residential_soft_layout as soft


def test_adaptive_floor_plant_preserves_armchair_front_clearance(monkeypatch, tmp_path):
    sofa = piece('sofa', 'sofa', (3, 3), (2.6, 1, .9))
    chair = piece('armchair', 'armchair', (.6, 3), (.6, .8, .8))
    chair['canonical_front_axis'] = '+X'
    plant = piece('plant', 'plant', (1.35, 3), (.4, .4, .6), furnishing_function='greenery')
    entities = [sofa, chair, plant]
    floor_plan = plan((6, 6))
    request = dict(mode='pool', _sha256='review', task_text='review fixture',
        furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=[e['asset_id']]) for e in entities],
        search=dict(max_nodes_per_room=500, max_seconds_per_room=30,
                    residential_soft_layout={'adaptive_relations': True}),
        support_region_policy='legacy_vertex', floor_cover_policy='legacy')
    candidates = [dict(e, category=e['role'], asset_sha256='a'*64, runtime_sha256='b'*64) for e in entities]
    original_positions = joint.positions

    def domains(entity, candidate, room, plan, assigned, request, **kwargs):
        poses = original_positions(entity, candidate, room, plan, assigned, request, **kwargs)
        if entity['role'] == 'plant':
            return poses
        return [p for p in poses if p['yaw_deg'] == entity['yaw_deg'] and
                all(abs(p['center_xy_m'][i] - entity['center_xy_m'][i]) < 1e-8 for i in (0, 1))][:1]

    monkeypatch.delenv('RHG_WINDOW_GEOMETRY', raising=False)
    monkeypatch.setattr('bind_fixed_layout.prepared_candidate', lambda c: True)
    monkeypatch.setattr('bind_fixed_layout.semantic_match', lambda *args: True)
    monkeypatch.setattr(joint, 'candidate_suitability', lambda *args: None)
    monkeypatch.setattr(joint, 'dimension_reason', lambda *args: None)
    monkeypatch.setattr(joint, 'requires_qualified_front', lambda *args: False)
    monkeypatch.setattr(joint, 'positions', domains)
    chosen, report = joint.solve(dict(entities=entities, floor_plan=floor_plan), candidates, request, tmp_path)
    assigned = {eid: entry[1] for eid, entry in chosen.items()}
    picked = assigned.pop('plant')
    config = soft.validate_config({'adaptive_relations': True})

    def score(pose):
        return soft.room_penalty(dict(assigned, plant=pose), 'r', floor_plan, config,
                                 joint.bounds, joint.front_vector)['weighted']

    viable = [p for p in original_positions(plant, plant, floor_plan['rooms'][0], floor_plan,
                                           assigned, request)
              if not joint.placement_errors(p, assigned, floor_plan, report['relations'])]
    best = min(viable, key=score)
    assert score(best) == 0., 'Fixture requires an admitted zero-penalty alternative'
    assert picked['center_xy_m'][0] > 4.3, 'Keep the plant at the opposite sofa side, clear of the armchair'
    assert score(picked) == 0., dict(chosen=picked['center_xy_m'], chosen_score=score(picked),
                                   alternate=best['center_xy_m'], alternate_score=score(best),
                                   improvement=report['rooms'][0]['residential_soft_layout'])
