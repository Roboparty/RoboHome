"""Export a horizontal task candidate from strictly synchronized saved geometry.

This module uses only the formal generator and local scene artifacts. A passed
candidate never asserts native IK, contact, grasp, or whole-task acceptance.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape
from shapely.ops import unary_union

from stage_checkpoint import HashMemo, atomic_json, fingerprint


INPUTS = ('composition_manifest.runtime.json', 'SceneManifest.v16.json',
          'BenchmarkEpisode.v16.json', 'task_entity_contract.json', 'task_binding_sync_report.json')
# Existing static planning assumptions, not a calibrated robot workspace.
PROFILE = dict(robot_id='unitree_g1_43dof', base_radius_m=.24, base_clearance_m=.06,
               gripper_reach_m=.62, ee_clearance_m=.04, maximum_manipulation_height_m=1.55,
               parameter_status='configured_unvalidated_static_proxy')
FLOOR_COVERING_POLICY = 'residential-floor-covering-trial/1.1'
PLACEMENT_POLICY = 'measured-support-grid/1.0'
PLACEMENT_GRID_SHAPE = (15, 15)
SOFA_START_POLICY = 'sofa-area-start/1.0'
SOFA_START_GRID_SHAPE = (21, 21)
SOFA_START_MAX_DISTANCE_M = 1.20
SOFA_START_MAX_CANDIDATES = 64


def trial_surface_ids(entities, protected_ids=()):
    protected = set(protected_ids)
    output = set()
    for row in entities:
        if (row['entity_id'] in protected or row.get('category') not in {'rug', 'carpet'}
                or row.get('parent_entity_id')):
            continue
        dimensions = row.get('dimensions_m', [])
        base = row.get('base_z_m')
        if (len(dimensions) != 3 or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                      or not math.isfinite(v) or v <= 0 for v in dimensions)
                or isinstance(base, bool) or not isinstance(base, (int, float))
                or not math.isfinite(base)):
            continue
        if abs(base) <= .001 and .005 - 1.e-6 <= dimensions[2] <= .014 + 1.e-6:
            output.add(row['entity_id'])
    return frozenset(output)


def floor_covering_trial(entities, episode):
    bindings = episode['bindings']
    object_id = bindings['pickup_object']['entity_id']
    source_id = next(e['parent_entity_id'] for e in entities if e['entity_id'] == object_id)
    target_id = bindings['placement_target']['entity_id']
    return dict(policy=FLOOR_COVERING_POLICY,
                surface_entity_ids=sorted(trial_surface_ids(entities, (object_id, source_id, target_id))),
                scope='temporary_horizontal_planner_view_only', traversability_verified=False,
                physical_execution='not_run')


def load(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected regular scene input: ' + str(path))

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result

    def reject(value):
        raise ValueError('Nonfinite JSON value: ' + value)

    return json.loads(path.read_text(), object_pairs_hook=unique, parse_constant=reject)


def normalize_entities(rows):
    result = copy.deepcopy(rows)
    identifiers = [row['entity_id'] for row in result]
    if not identifiers or len(identifiers) != len(set(identifiers)):
        raise ValueError('Empty or duplicate entity identities')
    for row in result:
        parents = {row[key] for key in ('parent_entity_id', 'supported_by_entity_id', 'support_entity_id')
                   if row.get(key)}
        if len(parents) > 1 or any(parent not in identifiers or parent == row['entity_id'] for parent in parents):
            raise ValueError('Invalid support identity: ' + row['entity_id'])
        row['parent_entity_id'] = next(iter(parents), None)
        for key, count in (('center_xy_m', 2), ('dimensions_m', 3)):
            values = row.get(key, [])
            if len(values) != count or any(isinstance(v, bool) or not isinstance(v, (float, int))
                                            or not math.isfinite(v) for v in values):
                raise ValueError('Invalid measured geometry: ' + row['entity_id'] + '.' + key)
        if any(v <= 0 for v in row['dimensions_m']):
            raise ValueError('Invalid measured dimensions')
        for key in ('base_z_m', 'yaw_deg'):
            value = row.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError('Invalid measured pose: ' + row['entity_id'])
    return result


def read_scene(scene):
    runtime, manifest, episode, contract, sync = [load(scene / name) for name in INPUTS]
    scene_id = runtime.get('scene_id')
    if not scene_id or any(doc.get('scene_id') != scene_id for doc in (manifest, episode)):
        raise ValueError('Scene identity mismatch')
    if (sync.get('schema') != 'rhg.task_binding_geometry_sync.v2' or sync.get('passed') is not True
            or sync.get('failures') or sync.get('task_spec_preserved') is not True
            or contract.get('schema') != 'rhg.task_entity_contract.v1' or contract.get('passed') is not True
            or contract.get('failures') or episode.get('task_binding_ready') is not True
            or episode.get('task_binding_status') != 'consistent'):
        raise ValueError('Task planning requires passed strict task binding synchronization')
    memo = HashMemo()
    for key, filename in (('scene_manifest_sha256', 'SceneManifest.v16.json'),
                          ('task_contract_sha256', 'task_entity_contract.json')):
        if sync.get(key) != memo.digest(scene / filename):
            raise ValueError('Stale strict synchronization hash: ' + filename)
    task_spec = episode.get('task_spec')
    if (not task_spec or task_spec != contract.get('task_spec')
            or fingerprint(task_spec) != contract.get('task_spec_sha256')):
        raise ValueError('Original task_spec changed')
    bindings = episode.get('bindings')
    if (not isinstance(bindings, dict)
            or (not bindings and task_spec.get('task_kind') != 'scene_generation')
            or bindings != sync.get('updated_bindings')
            or fingerprint(bindings) != sync.get('bindings_sha256')):
        raise ValueError('Episode bindings differ from strict synchronization')
    entities = normalize_entities(runtime['entities'])
    measured = {e['entity_id']:e for e in normalize_entities(manifest['entities'])}
    if sorted(measured) != contract.get('entity_ids') or set(measured) != {e['entity_id'] for e in entities}:
        raise ValueError('Measured entity identity scope mismatch')
    fields = ('asset_id', 'center_xy_m', 'dimensions_m', 'base_z_m', 'parent_entity_id', 'room_id',
              'canonical_path', 'runtime_path', 'asset_sha256', 'runtime_sha256', 'source_dimensions_m',
              'canonical_transform', 'source_geometry_probe_key', 'actual_center_xy_m',
              'visual_footprint_polygon_xy_m', 'support_footprint_xy_m')
    for row in entities:
        other = measured[row['entity_id']]
        if any(row.get(key) != other.get(key) for key in fields):
            raise ValueError('Runtime/measured geometry mismatch: ' + row['entity_id'])
        if abs((row['yaw_deg'] - other['yaw_deg'] + 180) % 360 - 180) > 1.e-6:
            raise ValueError('Runtime/measured geometry yaw mismatch: ' + row['entity_id'])
        if row.get('actual_center_xy_m') is not None:
            row['center_xy_m'] = list(row['actual_center_xy_m'])
        if row.get('visual_footprint_polygon_xy_m'):
            row['visual_footprint_xy_m'] = copy.deepcopy(row['visual_footprint_polygon_xy_m'])
    if task_spec.get('task_kind') == 'scene_generation':
        if bindings or contract.get('bindings'):
            raise ValueError('Scene generation unexpectedly contains robot task bindings')
        return runtime, manifest, episode, entities
    for name in ('pickup_object', 'placement_target'):
        binding, rule = bindings.get(name), contract.get('bindings', {}).get(name)
        if (not binding or not rule or binding.get('entity_id') != rule.get('entity_id')
                or binding.get('room_id') != rule.get('room_id') or binding.get('kind') != rule.get('anchor_kind')
                or [a for a in manifest.get('interaction_anchors', [])
                    if a.get('anchor_id') == binding.get('anchor_id')] != [binding]):
            raise ValueError('Measured task anchor mismatch: ' + name)
    return runtime, manifest, episode, entities


def navigation_region(runtime, manifest):
    floor = runtime['floor_plan']
    thickness = float(floor['wall_thickness_m'])
    if not math.isfinite(thickness) or not 0 < thickness < 1:
        raise ValueError('Invalid shell wall thickness')
    rooms = {row['room_id']:box(*row['bounds_m']) for row in floor['rooms']}
    measured = {row['room_id']:box(*row['bounds_m']) for row in manifest['rooms']}
    if not rooms or rooms != measured:
        raise ValueError('Runtime/measured room geometry mismatch')
    pieces = [polygon.buffer(-thickness / 2, join_style=2) for polygon in rooms.values()]
    for portal in manifest['portals']:
        owners = portal['room_ids']
        if len(owners) == 1:
            continue
        if len(owners) != 2 or len(set(owners)) != 2 or any(owner not in rooms for owner in owners):
            raise ValueError('Invalid portal room ownership')
        opening = LineString(portal['opening_segment_xy_m'])
        if opening.length <= 0 or abs(opening.length - float(portal['clear_width_m'])) > .02:
            raise ValueError('Portal geometry differs from clear width')
        gap = rooms[owners[0]].distance(rooms[owners[1]])
        if gap > .6:
            raise ValueError('Portal bridges an unsupported room gap')
        bridge = opening.buffer(gap / 2 + thickness + .02, cap_style=2)
        if any(not bridge.intersects(rooms[owner].buffer(-thickness / 2)) for owner in owners):
            raise ValueError('Portal does not meet its declared rooms')
        pieces.append(bridge)
    region = unary_union(pieces)
    if not region.is_valid or region.is_empty or region.geom_type != 'Polygon':
        raise ValueError('Scene shell has invalid or disconnected navigation regions')
    return mapping(region)


def footprint(entity, key='visual_footprint_xy_m'):
    points = entity.get(key)
    if points:
        polygon = Polygon(points)
    else:
        x, y = entity['center_xy_m']
        w, d = entity['dimensions_m'][:2]
        polygon = affinity.translate(affinity.rotate(box(-w/2, -d/2, w/2, d/2), entity['yaw_deg']), x, y)
    if not polygon.is_valid or polygon.is_empty or polygon.area <= 0:
        raise ValueError('Invalid measured entity footprint: ' + entity['entity_id'])
    return polygon


def placement_candidates(target, anchor):
    reference = anchor['position_xyz_m']
    if (len(reference) != 3 or any(isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not math.isfinite(value) for value in reference)):
        raise ValueError('Placement reference requires three finite coordinates')
    center = target['center_xy_m']
    offsets = [[reference[i] - center[i] for i in range(2)]]
    if (anchor.get('kind') != 'place_on_top'
            or anchor.get('geometry_source') != 'actual_imported_mesh_center_and_top'):
        return offsets, None
    support = footprint(target, 'support_footprint_xy_m') if target.get('support_footprint_xy_m') else footprint(target)
    minx, miny, maxx, maxy = support.bounds
    nx, ny = PLACEMENT_GRID_SHAPE
    samples = set()
    for ix in range(nx):
        for iy in range(ny):
            xy = (minx + (ix + .5) * (maxx - minx) / nx,
                  miny + (iy + .5) * (maxy - miny) / ny)
            if all(math.isfinite(value) for value in xy) and support.contains(Point(xy)):
                samples.add(xy)
    seen = {tuple(offsets[0])}
    for xy in sorted(samples, key=lambda point: (math.dist(point, reference[:2]), *point)):
        offset = tuple(xy[i] - center[i] for i in range(2))
        if offset not in seen:
            offsets.append(list(offset))
            seen.add(offset)
    return offsets, dict(policy=PLACEMENT_POLICY, grid_shape=list(PLACEMENT_GRID_SHAPE),
                         candidate_count=len(offsets), measured_support_bounds_xy_m=list(support.bounds),
                         original_reference_anchor=copy.deepcopy(anchor))


def sofa_start_candidates(spec, entities, episode, runtime, planner_config):
    reference = list(episode['robot']['start_pose_xyyaw_m_rad'][:2])
    task_spec, robot = episode['task_spec'], episode['robot']
    if (episode.get('schema') != 'robohousegen.BenchmarkEpisode.v16'
            or task_spec.get('robot_task') != 'fetch_and_place_cup_from_kitchen_to_dining_table'
            or task_spec.get('robot_start_region') != 'living' or robot.get('start_room_id') != 'living'):
        return [reference], None
    sofas = [row for row in entities if row.get('room_id') == 'living' and row.get('category') == 'sofa']
    rooms = [row for row in runtime['floor_plan']['rooms'] if row.get('room_id') == 'living']
    if len(sofas) != 1 or len(rooms) != 1:
        raise ValueError('Sofa-area start requires one measured living sofa and room')
    sofa = sofas[0]
    facing_slot = sofa.get('face_target_slot_id')
    targets = [row for row in entities if row.get('layout_slot_id') == facing_slot
               and row.get('room_id') == 'living'] if facing_slot else []
    if len(targets) != 1 or targets[0]['entity_id'] == sofa['entity_id']:
        raise ValueError('Sofa-area facing reference is missing or ambiguous')
    target = targets[0]
    center = sofa['center_xy_m']
    direction = [target['center_xy_m'][i] - center[i] for i in range(2)]
    if not all(math.isfinite(value) for value in direction) or math.hypot(*direction) <= 1.e-9:
        raise ValueError('Sofa-area facing reference has no measured direction')
    radius = planner_config['robot_radius_m']
    living = box(*rooms[0]['bounds_m']).buffer(
        -runtime['floor_plan']['wall_thickness_m'] / 2 - radius).buffer(1.e-8)
    room = Polygon(spec.room_polygon_xy_m).buffer(-radius).buffer(1.e-8)
    obstacles = unary_union([
        Polygon(row.collision_footprint_xy_m).buffer(radius + .02)
        for row in spec.entities if row.parent_entity_id is None and row.support_type == 'floor'
    ] + [Polygon(points).buffer(radius + .02, join_style='mitre')
         for points in planner_config['navigation_keepout_polygons_xy_m']]).buffer(1.e-8)
    sofa_polygon = footprint(sofa)

    def allowed(xy):
        point = Point(xy)
        return (living.covers(point) and room.covers(point)
                and not obstacles.covers(point) and sofa_polygon.distance(point) <= SOFA_START_MAX_DISTANCE_M
                and sum((xy[i] - center[i]) * direction[i] for i in range(2)) >= 0)

    minx, miny, maxx, maxy = sofa_polygon.bounds
    distance = SOFA_START_MAX_DISTANCE_M
    minx, miny, maxx, maxy = minx - distance, miny - distance, maxx + distance, maxy + distance
    nx, ny = SOFA_START_GRID_SHAPE
    samples = set()
    for ix in range(nx):
        for iy in range(ny):
            xy = (round(minx + (ix + .5) * (maxx - minx) / nx, 6),
                  round(miny + (iy + .5) * (maxy - miny) / ny, 6))
            if allowed(xy):
                samples.add(xy)
    starts = [reference] if allowed(reference) else []
    samples.discard(tuple(reference))
    pickup = spec.entity_by_id[planner_config['movable_object_entity_id']].center_xy_m
    starts.extend(list(xy) for xy in sorted(samples, key=lambda xy: (
        math.dist(xy, reference), math.dist(xy, pickup), *xy)))
    starts = starts[:SOFA_START_MAX_CANDIDATES]
    selection = dict(policy=SOFA_START_POLICY, room_id='living', sofa_entity_id=sofa['entity_id'],
        sofa_slot_id=sofa.get('layout_slot_id'), facing_reference_entity_id=target['entity_id'],
        facing_reference_slot_id=facing_slot, original_robot=copy.deepcopy(robot),
        original_reference_pose_xyyaw_m_rad=copy.deepcopy(robot['start_pose_xyyaw_m_rad']),
        grid_shape=list(SOFA_START_GRID_SHAPE), maximum_sofa_distance_m=distance,
        candidate_count=len(starts), source_episode_reference_preserved=True)
    return starts, selection


def plan_task(runtime, manifest, episode, entities, *, maximum_horizontal_reach_m, task_seed=None):
    from packages.scene_generation.metric_layout import MetricLayoutSpec
    from packages.scene_generation.pick_move_place import PickMovePlaceTask, build_pick_move_place_task

    boundary = navigation_region(runtime, manifest)
    region = shape(boundary)
    outline = list(region.exterior.coords)
    by_id = {e['entity_id']:e for e in entities}
    object_id = episode['bindings']['pickup_object']['entity_id']
    anchor = episode['bindings']['placement_target']
    target_id = anchor['entity_id']
    movable, target = by_id[object_id], by_id[target_id]
    source_id = movable['parent_entity_id']
    if source_id is None:
        raise ValueError('Original pickup object has no measured source support')
    trial_ids = trial_surface_ids(entities, (object_id, source_id, target_id))
    rows, descriptors = [], {}
    for entity in entities:
        # Trial coverings stay in the exported composition and downstream
        # physical geometry. Their supported furniture remains an obstacle.
        if entity['entity_id'] in trial_ids:
            continue
        polygon = footprint(entity)
        support = footprint(entity, 'support_footprint_xy_m') if entity.get('support_footprint_xy_m') else polygon
        x, y = entity['center_xy_m']
        local = affinity.rotate(affinity.translate(polygon, -x, -y), -entity['yaw_deg'], origin=(0, 0))
        key = 'measured:' + entity['entity_id']
        descriptors[key] = SimpleNamespace(height_m=entity['dimensions_m'][2])
        over_trial_surface = entity['parent_entity_id'] in trial_ids
        parent = None if over_trial_surface else entity['parent_entity_id']
        rows.append(dict(entity_id=entity['entity_id'], room_id=entity['room_id'], asset_id=key,
            center_xy_m=entity['center_xy_m'], yaw_deg=entity['yaw_deg'], footprint_m=entity['dimensions_m'][:2],
            dimensions_m=entity['dimensions_m'], zone_id='whole_scene', zone_polygon_xy_m=outline,
            parent_entity_id=parent, base_elevation_m=entity['base_z_m'],
            support_type='floor' if over_trial_surface else ('surface' if parent else ('wall' if entity['base_z_m'] > .4 else 'floor')),
            visual_footprint_local_m=list(local.exterior.coords), visual_footprint_xy_m=list(polygon.exterior.coords),
            collision_footprint_xy_m=list(polygon.exterior.coords), support_footprint_xy_m=list(support.exterior.coords)))
    bounds = region.bounds
    spec = MetricLayoutSpec.model_validate(dict(source_blueprint='saved:' + runtime['scene_id'],
        source_blueprint_sha256=fingerprint(runtime['floor_plan']), source_hints_sha256=fingerprint(entities),
        room_dimensions_m=[bounds[2]-bounds[0], bounds[3]-bounds[1], runtime['floor_plan']['wall_height_m']],
        room_polygon_xy_m=outline, route_polygon_xy_m=outline,
        robot_start_xy_m=episode['robot']['start_pose_xyyaw_m_rad'][:2],
        zones=[dict(zone_id='whole_scene',polygon_xy_m=outline)], entities=rows))
    task_spec = episode['task_spec']
    offsets, selection = placement_candidates(target, anchor)
    planner_config = dict(task_id=episode['episode_id'],
        description_zh=task_spec.get('natural_language_task') or task_spec['robot_task'],
        description_en=task_spec.get('goal') or task_spec['robot_task'],
        movable_object_entity_id=object_id, source_support_entity_id=source_id, target_support_entity_id=target_id,
        place_offset_xy_m=offsets[0], place_offset_candidates_xy_m=offsets,
        maximum_horizontal_reach_m=maximum_horizontal_reach_m,
        use_measured_base_elevations=True,
        robot_radius_m=PROFILE['base_radius_m'] + PROFILE['base_clearance_m'], planning_grid_m=.1,
        maximum_manipulation_height_m=PROFILE['maximum_manipulation_height_m'],
        navigation_keepout_polygons_xy_m=[list(ring.coords) for ring in region.interiors])
    starts, start_selection = sofa_start_candidates(spec, entities, episode, runtime, planner_config)
    sampling=None
    if task_seed is not None:
        if selection is None:
            raise ValueError('Seeded task requires measured placement candidate policy')
        from packages.scene_generation.task_sampling import candidate_pairs,MAX_TASK_CANDIDATE_ATTEMPTS
        trials=candidate_pairs(starts,offsets,task_seed)
        sampling=dict(policy='seeded_measured_start_goal_pairs_v1',task_seed=task_seed,
                      maximum_attempts=MAX_TASK_CANDIDATE_ATTEMPTS,total_pair_count=len(starts)*len(offsets),attempts=[])
        for rank,trial in enumerate(trials):
            candidate_copy=spec.model_copy(update={'robot_start_xy_m':tuple(trial['start_xy'])},deep=True)
            candidate_spec=MetricLayoutSpec.model_validate(candidate_copy.model_dump(mode='python'))
            candidate_config=dict(planner_config,place_offset_xy_m=trial['goal_offset_xy'],
                                  place_offset_candidates_xy_m=[trial['goal_offset_xy']])
            record=dict(rank=rank,**trial)
            try:
                candidate=build_pick_move_place_task(candidate_spec,descriptors,candidate_config)
            except ValueError as error:
                record.update(passed=False,reason=str(error));sampling['attempts'].append(record)
                continue
            record['passed']=True;sampling['attempts'].append(record)
            task=candidate.model_dump(mode='json');sampling['selected_rank']=rank
            if start_selection is not None:
                start_selection.update(selected_robot_start_pose=copy.deepcopy(task['robot_start_pose']),
                    selected_candidate_rank=trial['original_start_rank'],attempted_count=rank+1,
                    selected_xy_matches_reference=(trial['start_xy']==list(spec.robot_start_xy_m)))
            break
        else:
            raise ValueError('Seeded task candidate search exhausted: '+json.dumps(sampling,sort_keys=True))
    elif start_selection is None:
        task = build_pick_move_place_task(spec, descriptors, planner_config).model_dump(mode='json')
    else:
        last_failure = 'no collision-free sampled candidate centers'
        for rank, xy in enumerate(starts):
            candidate_copy = spec.model_copy(update={'robot_start_xy_m': tuple(xy)}, deep=True)
            candidate_spec = MetricLayoutSpec.model_validate(candidate_copy.model_dump(mode='python'))
            try:
                candidate = build_pick_move_place_task(candidate_spec, descriptors, planner_config)
            except ValueError as error:
                last_failure = str(error)
                continue
            task = candidate.model_dump(mode='json')
            start_selection.update(selected_robot_start_pose=copy.deepcopy(task['robot_start_pose']),
                attempted_count=rank + 1, selected_candidate_rank=rank,
                selected_xy_matches_reference=(list(xy) == list(spec.robot_start_xy_m)))
            break
        else:
            raise ValueError('No complete task route from sampled sofa-area starts: '
                f'candidate_count={len(starts)}; attempted_count={len(starts)}; last_failure={last_failure}')
    # Endpoint height is measured; recursive descriptor heights are only a
    # historical planner approximation. Recheck the final measured endpoints.
    task['pick']['position_xyz_m'] = [*movable['center_xy_m'], movable['base_z_m'] + movable['dimensions_m'][2]/2]
    if selection is None:
        task['place']['position_xyz_m'] = [*anchor['position_xyz_m'][:2],
            anchor['position_xyz_m'][2] + movable['dimensions_m'][2]/2]
    else:
        task['place']['position_xyz_m'] = [*task['place']['position_xyz_m'][:2],
            target['base_z_m'] + target['dimensions_m'][2] + movable['dimensions_m'][2]/2]
    for check in task['validation_checks']:
        if check['check_id'] == 'pick_and_place_height_reachable':
            heights = [task[end]['position_xyz_m'][2] for end in ('pick','place')]
            check.update(passed=all(0 <= z <= PROFILE['maximum_manipulation_height_m'] for z in heights),
                         details=f'measured_endpoint_z_m={heights}; maximum_z_m={PROFILE["maximum_manipulation_height_m"]}')
    task['passed'] = all(check['passed'] for check in task['validation_checks'])
    if not task['passed']:
        raise ValueError('Measured task endpoint height is outside the configured workspace')
    if selection is not None:
        selection.update(selected_position_xyz_m=list(task['place']['position_xyz_m']),
                         selected_xy_matches_reference_anchor=(
                             task['place']['position_xyz_m'][:2] == anchor['position_xyz_m'][:2]))
        task['generation_task_provenance'] = dict(placement_selection=selection)
    if start_selection is not None:
        if task.get('generation_task_provenance') is None:
            task['generation_task_provenance'] = {}
        task['generation_task_provenance']['robot_start_selection'] = start_selection
    if sampling is not None:
        task.setdefault('generation_task_provenance',{})['task_sampling']=sampling
    return PickMovePlaceTask.model_validate(task).model_dump(mode='json'), boundary


def plan_scene(scene, *, maximum_horizontal_reach_m=None, task_seed=None):
    scene = Path(scene).resolve(strict=True)
    reach = PROFILE['gripper_reach_m'] + PROFILE['ee_clearance_m'] if maximum_horizontal_reach_m is None else maximum_horizontal_reach_m
    report = dict(schema='rhg.generation-task-plan.v1', passed=False,
        scope='horizontal_reach_and_navigation_candidate_not_native_ik_or_task_execution',
        whole_task_acceptance=False, native_ik_status='not_run', physical_execution='not_run',
        task_spec_preserved=True, placement_anchor_modified=False, scene_geometry_modified=False,
        robot_profile=copy.deepcopy(PROFILE), maximum_horizontal_reach_m=reach,task_seed=task_seed)
    try:
        if isinstance(reach, bool) or not isinstance(reach, (int,float)) or not math.isfinite(reach) or reach <= 0:
            raise ValueError('Maximum horizontal reach must be finite and positive')
        if task_seed is not None and (type(task_seed) is not int or not 0<=task_seed<2**31):
            raise ValueError('Task seed must be an integer in [0, 2**31)')
        memo = HashMemo()
        hashes = {name:memo.digest(scene/name) for name in INPUTS}
        runtime_header = load(scene/'composition_manifest.runtime.json')
        scene_id = runtime_header['scene_id']
        if not isinstance(scene_id,str) or Path(scene_id).name != scene_id or scene_id in {'.','..'}:
            raise ValueError('Invalid saved scene identifier')
        blend = scene/(scene_id+'.blend')
        if blend.is_symlink() or not blend.is_file():
            raise ValueError('Missing regular saved scene blend')
        hashes[blend.name] = memo.digest(blend)
        implementation = [Path(__file__), Path(__file__).resolve().parents[4]/'packages/scene_generation/pick_move_place.py',
                          Path(__file__).resolve().parents[4]/'packages/scene_generation/metric_layout.py',
                          Path(__file__).resolve().parents[4]/'packages/scene_generation/task_sampling.py']
        code_hashes = {str(path.resolve()):memo.digest(path) for path in implementation}
        report['source_files_sha256'] = hashes
        report['implementation_sha256'] = code_hashes
        previous = scene/'generation_task_plan.json'
        outputs = (scene/'trial_task.json', scene/'trial_composition.json')
        if any(path.exists() for path in outputs):
            old = load(previous) if previous.is_file() else {}
            if (old.get('passed') is True and old.get('source_files_sha256') == hashes
                    and old.get('maximum_horizontal_reach_m') == reach
                    and old.get('task_seed') == task_seed
                    and old.get('robot_profile') == PROFILE and old.get('implementation_sha256') == code_hashes
                    and old.get('output_sha256') == {path.name:memo.digest(path) for path in outputs}):
                return old
            raise ValueError('Existing task exports differ from current inputs; use a new scene output')
        runtime, manifest, episode, entities = read_scene(scene)
        if episode['task_spec'].get('task_kind') == 'scene_generation':
            report.update(passed=True,status='not_applicable',scope='no_robot_task_requested')
            atomic_json(scene/'generation_task_plan.json',report)
            return report
        task, boundary = plan_task(runtime, manifest, episode, entities, maximum_horizontal_reach_m=reach,task_seed=task_seed)
        provenance = task.get('generation_task_provenance') or {}
        task['generation_task_provenance'] = dict(schema='rhg.generated-task-source.v1',
                                                 source_files_sha256=copy.deepcopy(hashes))
        for key in ('placement_selection', 'robot_start_selection','task_sampling'):
            if key in provenance:
                task['generation_task_provenance'][key] = copy.deepcopy(provenance[key])
        surface_trial = floor_covering_trial(entities, episode)
        composition = dict(schema_version='2.0', scene_id=runtime['scene_id'], seed=runtime.get('seed',0),
            entities=entities, task=task, navigation_free_space=boundary,
            generation_task_provenance=dict(source_files_sha256=hashes,task_spec=copy.deepcopy(episode['task_spec']),
                original_episode_id=episode['episode_id'], planning_source='formal_pick_move_place_planner',
                placement_anchor_preserved=True, physical_execution='not_run', floor_covering_trial=surface_trial))
        for key in ('placement_selection', 'robot_start_selection','task_sampling'):
            if key in provenance:
                composition['generation_task_provenance'][key] = copy.deepcopy(provenance[key])
                report[key] = copy.deepcopy(provenance[key])
        if hashes != {name:HashMemo().digest(scene/name) for name in hashes}:
            raise ValueError('Source scene changed during task planning')
        atomic_json(outputs[0],task)
        atomic_json(outputs[1],composition)
        report.update(passed=True, task_path=str(outputs[0]), composition_path=str(outputs[1]),
            output_sha256={path.name:HashMemo().digest(path) for path in outputs}, task_id=task['task_id'],
            validation_checks=task['validation_checks'], floor_covering_trial=surface_trial)
    except (ValueError, KeyError, TypeError, OSError) as error:
        report['failure'] = str(error)
        if not isinstance(reach, (float,int)) or isinstance(reach,bool) or not math.isfinite(reach):
            report['maximum_horizontal_reach_m'] = None
    atomic_json(scene/'generation_task_plan.json',report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene',type=Path,required=True)
    arguments = parser.parse_args()
    result = plan_scene(arguments.scene)
    print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
    raise SystemExit(0 if result['passed'] else 1)
