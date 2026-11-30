"""Saved geometry sensitivity and local portal/bedside coverage; no physics claims."""
import copy

from PIL import Image
import pytest

import layout_conventions_audit as audit
import passability
import room_audit_rules as rules
import room_plan_render
from test_passability import corridor_home
from test_room_audit_rules import ent


def comparison_home():
    plan, entities = corridor_home()
    entities[0]['visual_footprint_polygon_xy_m'] = [[.9, 0], [1.9, 0], [1.9, 2.3], [.9, 2.3]]
    shell = dict(floor_mesh_bounds={'floor': [[0, 0, -.1], [6.2, 3, 0]]},
                 wall_mesh_bounds={'lower': [[3, 0, 0], [3.2, 1, 3]],
                                   'upper': [[3, 2, 0], [3.2, 3, 3]]})
    return plan, entities, shell


def test_bbox_projection_disagreement_preserves_original_and_never_claims_physics():
    plan, entities, shell = comparison_home()
    original = passability.analyse(plan, entities, audit.footprint, shell, .275)
    assert original['unreachable_rooms'] == ['B']
    result = passability.analyse_with_sensitivity(plan, entities, shell, .275)
    assert result['bbox'] == original
    assert all(result[k] == v for k, v in original.items())
    assert result['saved_projection']['result']['unreachable_rooms'] == []
    assert result['saved_projection']['status'] == 'measured'
    assert result['status'] == 'geometry_proxy_sensitive'
    assert result['physical_passability'] == 'not_verified'
    assert result['comparison']['same_entrance_and_radius'] is True


@pytest.mark.parametrize('projection', [None, [[0, 0], [2, 2], [0, 2], [2, 0]], [[0, 0], [1, 0], [2, 0]], [['bad', 0], [1, 0], [1, 1]], [[0, 0], [float('nan'), 0], [1, 1]]])
def test_missing_or_invalid_projection_is_unknown_and_not_silently_repaired(projection):
    plan, entities, shell = comparison_home()
    entities[0]['visual_footprint_polygon_xy_m'] = projection
    result = passability.analyse_with_sensitivity(plan, entities, shell, .275)
    assert result['status'] == 'not_verified'
    assert result['saved_projection']['status'] == 'not_verified'
    assert result['saved_projection']['result'] is None
    assert result['saved_projection']['fallback_entity_ids'] == ['cabinet']


def test_partial_projection_fallback_and_missing_shell_are_explicit():
    plan, entities, _ = comparison_home()
    entities.append(ent('small', 'cabinet', 'B', (5, .5), (.2, .2, 1)))
    result = passability.analyse_with_sensitivity(plan, entities, None, .275)
    assert result['shell_basis'] == 'plan_approximation'
    assert result['saved_projection']['status'] == 'partial'
    assert result['saved_projection']['fallback_entity_ids'] == ['small']
    assert result['saved_projection']['result'] is not None
    assert result['physical_passability'] == 'not_verified'


def test_no_entrance_cannot_be_proxy_agreement_pass():
    plan, entities, shell = comparison_home()
    plan['doors'] = [d for d in plan['doors'] if len(d['room_ids']) == 2]
    result = passability.analyse_with_sensitivity(plan, entities, shell, .175)
    assert result['status'] == 'not_verified'


def balcony_manifest(blocked=False):
    plan = dict(wall_thickness_m=.2,
                rooms=[dict(room_id='living', room_type='living_room', bounds_m=[0, 0, 4, 4]),
                       dict(room_id='balcony', room_type='balcony', bounds_m=[0, 4, 4, 7])],
                doors=[dict(door_id='entry', room_ids=['living'], wall_orientation='H', wall_line_m=0, door_interval_m=[1, 2])],
                topology_adjacencies=[dict(room_ids=['living', 'balcony'], open_connection=True,
                                          wall_orientation='H', wall_line_m=4, overlap_interval_m=[1, 3])])
    entities = [ent('wall', 'cabinet', 'balcony', (2, 4.55), (4, .8))] if blocked else []
    return dict(floor_plan=plan, entities=entities)


def test_open_connection_provides_local_entry_on_both_sides():
    scene = audit.Scene(balcony_manifest(), config=rules.ROOM_DEFAULTS)
    assert len(rules.door_points(scene, 'living')) == 2
    points = rules.door_points(scene, 'balcony')
    assert len(points) == 1
    assert scene.inner('balcony').contains(points[0])
    assert {p['portal_kind'] for p in scene.portals} == {'door', 'open_connection'}


def test_balcony_entry_is_checked_and_blocked_result_is_explicitly_a_proxy():
    report = audit.audit(balcony_manifest(blocked=True))
    rows = [f for f in report['findings'] if f['rule'] == 'door_entry_blocked']
    assert len(rows) == 1
    assert rows[0]['measured']['room_id'] == 'balcony'
    assert 'proxy' in rows[0]['message']
    assert report['circulation_diagnostics']['balcony']['status'] == 'measured'


def test_absent_portal_is_unknown_and_unclassified_room_is_not_checked():
    manifest = balcony_manifest()
    manifest['floor_plan']['topology_adjacencies'] = []
    manifest['floor_plan']['rooms'].append(dict(room_id='hall', room_type='hallway', bounds_m=[5, 0, 6, 4]))
    report = audit.audit(manifest)
    assert report['circulation_diagnostics']['balcony']['status'] == 'not_verified'
    assert report['circulation_diagnostics']['balcony']['reason'] == 'no_portal'
    assert report['circulation_diagnostics']['hall']['status'] == 'not_checked'


def test_render_open_connection_replaces_wall_and_shows_reachable_balcony(tmp_path):
    manifest = balcony_manifest()
    paths = room_plan_render.render_room_plans(manifest, tmp_path)
    with Image.open(paths['balcony']) as image:
        # Shared wall line, centre of explicit opening.
        x = int((2 + room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M)
        y = int((7 - 4 + room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M)
        assert image.getpixel((x, y)) == (80, 170, 90)
        # Green flood is seeded by the open connection, despite no physical balcony door.
        r, g, b = image.getpixel((x, int((7 - 5.5 + room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M)))
        assert g > r and g > b


def bedroom_manifest():
    plan = dict(wall_thickness_m=.2,
                rooms=[dict(room_id='bed', room_type='bedroom', bounds_m=[0, 0, 4, 4])],
                doors=[dict(door_id='entry', room_ids=['bed'], wall_orientation='V', wall_line_m=4, door_interval_m=[1, 2])])
    return dict(floor_plan=plan, entities=[
        ent('bed', 'bed', 'bed', (1.75, 2.9), (1.5, 2), front=(0, -1)),
        ent('nightstand', 'side_table', 'bed', (.55, 3.65), (.5, .5), front=(0, -1)),
        ent('desk', 'desk', 'bed', (.6, 1.45), (1, .7), front=(0, -1)),
    ])


def test_sealed_bedside_pocket_warns_per_side_without_failing_the_whole_bed():
    report = audit.audit(bedroom_manifest())
    diagnostic = report['circulation_diagnostics']['bed']
    bed = diagnostic['targets']['bed']
    assert bed['sides']['left']['status'] == 'reachable_proxy'
    assert bed['sides']['right']['status'] == 'unreachable_proxy'
    assert bed['minimum_access_any_side'] is True
    assert diagnostic['targets']['nightstand']['status'] == 'unreachable_proxy'
    findings = report['findings']
    assert not [f for f in findings if f['entity_id'] == 'bed' and f['rule'] == 'unreachable']
    soft = [f for f in findings if f['rule'] in ('bed_side_route', 'nightstand_route')]
    assert {f['rule'] for f in soft} == {'bed_side_route', 'nightstand_route'}
    assert all(f['severity'] == 'warn' for f in soft)


def test_missing_front_and_outside_target_are_recorded_instead_of_silent_skip():
    manifest = bedroom_manifest()
    manifest['entities'][1]['world_front_vector_xy'] = None
    report = audit.audit(manifest)
    assert report['circulation_diagnostics']['bed']['targets']['nightstand']['reason'] == 'missing_front'
    manifest = bedroom_manifest()
    manifest['entities'][0]['center_xy_m'][0] = .5
    report = audit.audit(manifest)
    assert report['circulation_diagnostics']['bed']['targets']['bed']['sides']['right']['status'] == 'outside_room'


def test_legacy_whole_home_alerts_label_the_geometry_proxy():
    plan, entities, shell = comparison_home()
    report = audit.audit(dict(floor_plan=plan, entities=entities), shell)
    row = next(f for f in report['findings'] if f['rule'] == 'home_carry_path_blocked')
    assert 'proxy' in row['message']
    assert row['measured']['geometry_status'] == 'geometry_proxy_sensitive'
    assert row['measured']['physical_passability'] == 'not_verified'


def test_comparison_pins_the_original_selected_entrance_when_multiple_exist():
    plan, entities, shell = comparison_home()
    plan['doors'] = [plan['doors'][0], dict(door_id='second', room_ids=['B'], wall_orientation='V', wall_line_m=6.2, door_interval_m=[1, 2])]
    shell['wall_mesh_bounds'] = {'divider': [[3, 0, 0], [3.2, 3, 3]]}
    entities[0].update(center_xy_m=[.5, 1.5], dimensions_m=[1, 1.4, 1.8],
                       visual_footprint_polygon_xy_m=[[0, .8], [.1, .8], [.1, 2.2], [0, 2.2]])
    result = passability.analyse_with_sensitivity(plan, entities, shell, .175)
    assert result['comparison']['entrance_door_id'] == 'second'
    assert result['bbox']['unreachable_rooms'] == ['A']
    assert result['saved_projection']['result']['unreachable_rooms'] == ['A']


def test_balcony_seating_has_soft_side_entry_targets_even_without_a_door():
    manifest = balcony_manifest()
    manifest['entities'] = [ent('seat', 'dining_chair', 'balcony', (.35, 6.5), (.4, .4), front=(0, -1))]
    report = audit.audit(manifest)
    target = report['circulation_diagnostics']['balcony']['targets']['seat']
    assert target['sides']['left']['status'] == 'reachable_proxy'
    assert target['sides']['right']['status'] == 'outside_room'
    assert target['minimum_access_any_side'] is True
    assert not [f for f in report['findings'] if f['rule'] == 'seat_side_route' and f['severity'] == 'fail']


def test_explicit_open_connection_links_private_rooms_in_topology_audit():
    manifest = balcony_manifest()
    manifest['floor_plan']['rooms'][1]['room_type'] = 'bedroom'
    report = audit.audit(manifest)
    assert not [f for f in report['findings'] if f['rule'] == 'rooms_not_connected']


def test_render_open_connection_clears_the_inner_wall_band(tmp_path):
    paths = room_plan_render.render_room_plans(balcony_manifest(), tmp_path)
    with Image.open(paths['balcony']) as image:
        x = int((2 + room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M)
        y = int((7 - 4.07 + room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M)
        assert image.getpixel((x, y)) != (120, 120, 120)


def test_agreement_is_only_proxy_agreement_with_saved_shell_and_projection():
    plan, entities, shell = comparison_home()
    entities[0]['visual_footprint_polygon_xy_m'] = list(audit.footprint(entities[0]).exterior.coords)
    before = copy.deepcopy((plan, entities, shell))
    result = passability.analyse_with_sensitivity(plan, entities, shell, .175)
    assert result['status'] == 'proxy_agreement'
    assert result['physical_passability'] == 'not_verified'
    assert result['comparison']['changed_fields'] == []
    assert before == (plan, entities, shell)
    fallback = passability.analyse_with_sensitivity(plan, entities, None, .175)
    assert fallback['status'] == 'not_verified'
    assert fallback['shell_basis'] == 'plan_approximation'


def test_projection_coverage_only_counts_actual_walking_obstacles():
    plan, entities, shell = comparison_home()
    entities.append(ent('rug', 'rug', 'A', (1.5, 1.5), (3, 3, .01)))
    entities.append(ent('high', 'cabinet', 'A', (1.5, 1.5), (3, 3, 1), base_z_m=2.0))
    result = passability.analyse_with_sensitivity(plan, entities, shell, .275)
    assert result['saved_projection']['status'] == 'measured'
    assert result['saved_projection']['valid_entity_ids'] == ['cabinet']
    assert result['saved_projection']['fallback_entity_ids'] == []


def test_soft_warning_explains_when_only_the_comfort_width_is_unavailable():
    manifest = balcony_manifest()
    manifest['entities'] = [ent('seat', 'dining_chair', 'balcony', (2, 5.5), (.4, .4), front=(0, -1))]
    report = audit.audit(manifest, config={'path_main_m': 3.5})
    soft = [f for f in report['findings'] if f['rule'] == 'seat_side_route']
    assert soft and all('3.50 m' in f['message'] and 'minimum met' in f['message'] for f in soft)
