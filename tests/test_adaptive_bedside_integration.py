"""Production relation compilation through measured bedside pose generation."""
import sys
from pathlib import Path

import pytest

NATIVE = (Path(__file__).resolve().parents[1] / 'src') / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(NATIVE))
import joint_layout as joint
from repair_constraints import RepairConstraints


@pytest.mark.parametrize('side', ['N', 'S', 'E', 'W'])
def test_unanchored_bed_compiles_and_places_two_bedsides_with_fixed_pose_preserved(side):
    bed = dict(entity_id='bed', role='bed', room_id='r', center_xy_m=[2.5, 2.5],
               yaw_deg=0., base_z_m=0., layout_relation='headboard_against_wall_not_access_side',
               _adaptive_relations=True)
    nights = [dict(entity_id='night'+str(i), role='side_table', room_id='r',
                   center_xy_m=[2.5, 2.5], yaw_deg=0., base_z_m=0.,
                   front_target_entity_id='bed',
                   layout_relation='nightstand_back_flush_with_bed_head_wall',
                   requirements={'best_effort_furnishing': True,
                                 'automatic_front_target_entity_id': 'bed'}) for i in range(2)]
    plan = dict(rooms=[dict(room_id='r', bounds_m=[0, 0, 5, 5])], wall_height_m=3.,
                wall_thickness_m=.2, doors=[], windows=[])
    request = dict(search={'grid_step_m': .4, 'residential_soft_layout': {'adaptive_relations': True}},
                   support_region_policy='legacy_vertex', floor_cover_policy='legacy',
                   furniture=[{'entity_id': e['entity_id']} for e in [bed, *nights]])
    relations = joint.compile_relations([bed, *nights], request)
    assert [n['_bedside_sign'] for n in nights] == [1, -1]
    assert 'wall_anchor' not in bed
    beds = joint.positions(bed, dict(asset_id='bed-source', dimensions_m=[2, 2, 1],
                           canonical_front_axis='+Y'), plan['rooms'][0], plan, {}, request)
    tangent = 0 if side in ('N', 'S') else 1
    parent = min((p for p in beds if p['wall_anchor'] == side),
                 key=lambda p: abs(p['center_xy_m'][tangent]-2.5))
    assigned = {'bed': parent}
    candidate = dict(asset_id='night-source', dimensions_m=[.4, .5, .5], canonical_front_axis='+Y')
    for night in nights:
        poses = joint.positions(night, candidate, plan['rooms'][0], plan, assigned, request)
        valid = [p for p in poses if not joint.placement_errors(p, assigned, plan, relations)]
        assert valid
        assigned[night['entity_id']] = valid[0]
    offsets = [assigned[n['entity_id']]['center_xy_m'][tangent]-parent['center_xy_m'][tangent]
               for n in nights]
    assert offsets[0]*offsets[1] < 0
    assert joint.relation_errors(assigned, relations) == []
    fixed = assigned['night0']
    request['search_constraints'] = dict(schema='rhg.search-constraints.v1', fixed_entities=[fixed])
    constraints = RepairConstraints(request)
    poses = joint.positions(nights[0], candidate, plan['rooms'][0], plan,
                            {'bed': parent}, request, constraints)
    assert len(poses) == 1
    assert poses[0]['center_xy_m'] == fixed['center_xy_m']
    assert poses[0]['yaw_deg'] == fixed['yaw_deg']
    assert constraints.assignment_errors({'night0': poses[0]}) == []
