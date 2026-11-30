from __future__ import annotations
from pathlib import Path
import json
from itertools import combinations

root = Path(__import__('os').environ.get('RHG_OUT_ROOT', str(Path.home() / '.cache/robohomegen/audit-v14')))
MIN_DESK_FRONT_CLEARANCE_M = float(__import__('os').environ.get('RHG_DESK_FRONT_CLEARANCE_M', '0.72'))
WALL_THICKNESS_M = float(__import__('os').environ.get('RHG_WALL_THICKNESS_M', '0.20'))
WALL_FACE_MIN_GAP_M = float(__import__('os').environ.get('RHG_WALL_FACE_MIN_GAP_M', '-0.010'))
WALL_FACE_MAX_GAP_M = float(__import__('os').environ.get('RHG_WALL_FACE_MAX_GAP_M', '0.025'))
SUPPORT_PAIRS = {('lamp','side_table'),('lamp','desk'),('lamp','cabinet'),('plant','side_table'),('television','cabinet'),('book','coffee_table'),('book','desk'),('cup','coffee_table'),('cup','dining_table'),('cup','side_table'),('vase','dining_table')}
FUNCTIONAL_OVERLAP_PAIRS = {('dining_chair','dining_table'),('dining_table','dining_chair'),('dining_chair','desk'),('desk','dining_chair')}
FLOOR_DECOR = {'rug'}
SMALL_DECOR = {'book','cup','vase','mirror'}
BLOCKING_IGNORE = FLOOR_DECOR | SMALL_DECOR
STRICT_WALL_FACE_KINDS = {'kitchen_counter','refrigerator','toilet','bath_sink','shower_stall','bathtub','media_console','wardrobe','wardrobe_compact','bookcase','bedroom_desk'}
STRICT_WALL_FACE_ROLES = {'wardrobe','desk'}

def _semantic_tokens(item):
    return ' '.join(str(item.get(key) or '').lower() for key in ('role', 'kind', 'slot_id', 'relation', 'entity_id'))

def is_vertical_cooktop_range_hood_pair(a, b):
    ta = _semantic_tokens(a)
    tb = _semantic_tokens(b)
    a_is_cooktop = 'cooktop' in ta or 'oven' in ta
    b_is_cooktop = 'cooktop' in tb or 'oven' in tb
    a_is_hood = 'range_hood' in ta or 'extractor' in ta
    b_is_hood = 'range_hood' in tb or 'extractor' in tb
    return (a_is_cooktop and b_is_hood) or (a_is_hood and b_is_cooktop)

def is_allowed_vertical_kitchen_layer_overlap(a, b):
    def is_upper_wall_cabinet(item):
        tokens = _semantic_tokens(item)
        return (
            item.get('role') == 'cabinet'
            and 'kitchen' in tokens
            and (
                'upper_cabinet' in tokens
                or 'upper_wall_cabinet' in tokens
                or 'wall_mounted_upper' in tokens
            )
        )

    def is_counter_fixture(item):
        tokens = _semantic_tokens(item)
        role = item.get('role')
        return (
            role in {'sink', 'oven', 'range_hood'}
            or 'cooktop' in tokens
            or 'range_hood' in tokens
            or 'extractor' in tokens
        )

    upper, fixture = (a, b) if is_upper_wall_cabinet(a) else (b, a)
    if not is_upper_wall_cabinet(upper) or not is_counter_fixture(fixture):
        return False
    if upper.get('room_id') != fixture.get('room_id') or upper.get('room_id') != 'kitchen':
        return False
    shared_support = (
        upper.get('supported_by')
        and fixture.get('supported_by')
        and upper.get('supported_by') == fixture.get('supported_by')
    )
    relation_text = f"{upper.get('relation') or ''} {fixture.get('relation') or ''}".lower()
    return bool(shared_support or ('above_counter' in relation_text or 'on_counter' in relation_text))

def bounds_for(manifest, room_id):
    for r in manifest['floor_plan']['rooms']:
        if r['room_id'] == room_id:
            return [float(v) for v in r['bounds_m']]
    return None

def aabb(poly):
    xs=[float(p[0]) for p in poly]
    ys=[float(p[1]) for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]

def area(bb):
    return max(0, bb[2]-bb[0]) * max(0, bb[3]-bb[1])

def inter(bb1, bb2):
    return [max(bb1[0], bb2[0]), max(bb1[1], bb2[1]), min(bb1[2], bb2[2]), min(bb1[3], bb2[3])]

def wall_face_gap(room_bounds, bb, side, wall_thickness=WALL_THICKNESS_M):
    half = wall_thickness / 2.0
    if side == 'W':
        return bb[0] - (room_bounds[0] + half)
    if side == 'E':
        return (room_bounds[2] - half) - bb[2]
    if side == 'S':
        return bb[1] - (room_bounds[1] + half)
    if side == 'N':
        return (room_bounds[3] - half) - bb[3]
    return None

def needs_strict_wall_face(ent):
    role = ent.get('role')
    kind = ent.get('procedural_kind')
    if ent.get('supported_by_entity_id'):
        return False
    if kind in STRICT_WALL_FACE_KINDS:
        return True
    if role in STRICT_WALL_FACE_ROLES:
        return True
    return False

def desk_front_clearance_box(bb, side, depth=MIN_DESK_FRONT_CLEARANCE_M):
    if side == 'N':
        return [bb[0], bb[1]-depth, bb[2], bb[1]]
    if side == 'S':
        return [bb[0], bb[3], bb[2], bb[3]+depth]
    if side == 'E':
        return [bb[0]-depth, bb[1], bb[0], bb[3]]
    return [bb[2], bb[1], bb[2]+depth, bb[3]]

def door_zones(plan):
    out={}
    for door in plan.get('doors',[]):
        lo,hi=[float(v) for v in door['door_interval_m']]
        line=float(door['wall_line_m'])
        if door['wall_orientation']=='V':
            cy=(lo+hi)/2.0
            z=[line-0.55, cy-0.62, line+0.55, cy+0.62]
        else:
            cx=(lo+hi)/2.0
            z=[cx-0.62, line-0.55, cx+0.62, line+0.55]
        for rid in door.get('room_ids',[]):
            out.setdefault(rid,[]).append({'door_id':door.get('door_id'), 'zone':z})
    return out

summary=[]
for scene in sorted(root.glob('fullhome_asset_v*_*')):
    mp=scene/'composition_manifest.runtime.json'
    rp=scene/'blender_report.json'
    if not mp.exists() or not rp.exists():
        continue
    manifest=json.loads(mp.read_text())
    report=json.loads(rp.read_text())
    by_id={m['entity_id']:m for m in report.get('measurements', [])}
    center_out=[]; footprint_out=[]; boxes=[]; door_blockers=[]; wall_relation=[]; wall_face_failures=[]; wall_face_checks=[]; desk_clearance=[]; wall_opening_warnings=[]; door_hinge_warnings=[]; chair_visual_warnings=[]
    wall_report = report.get('wall_report', {}) or {}
    portal_detail_report = report.get('portal_detail_report', {}) or {}
    plan = manifest.get('floor_plan', {})
    expected_door_count = len(plan.get('doors', []))
    expected_leaf_count=expected_door_count
    if manifest.get('door_leaf_fallback') is not None:
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parent/'real_assets'))
        from door_leaf_fallback import retained_doors
        expected_leaf_count=len(retained_doors(plan,manifest['door_leaf_fallback']))
        if report.get('door_leaf_fallback')!=manifest['door_leaf_fallback']:
            door_hinge_warnings.append({'kind':'door_fallback_report_mismatch'})
    expected_window_count = len(plan.get('windows', []))
    expected_open_connection_count = sum(1 for a in plan.get('topology_adjacencies', []) if a.get('open_connection'))
    if int(wall_report.get('door_frame_count', 0) or 0) != 0 or wall_report.get('door_frames_enabled') is True:
        wall_opening_warnings.append({'kind':'door_frames_should_be_disabled_no_jamb_header_intersections','door_frame_count':wall_report.get('door_frame_count'),'door_frames_enabled':wall_report.get('door_frames_enabled')})
    if int(wall_report.get('door_threshold_count', -1) or -1) != expected_door_count:
        wall_opening_warnings.append({'kind':'door_opening_count_mismatch','expected_doors':expected_door_count,'door_threshold_count':wall_report.get('door_threshold_count')})
    if int(wall_report.get('window_opening_count', -1) or -1) != expected_window_count:
        wall_opening_warnings.append({'kind':'window_opening_count_mismatch','expected_windows':expected_window_count,'window_opening_count':wall_report.get('window_opening_count')})
    if int(wall_report.get('open_connection_count', -1) or -1) != expected_open_connection_count:
        wall_opening_warnings.append({'kind':'open_connection_count_mismatch','expected_open_connections':expected_open_connection_count,'open_connection_count':wall_report.get('open_connection_count')})
    if int(portal_detail_report.get('door_leaf_count', -1)) != expected_leaf_count:
        door_hinge_warnings.append({'kind':'door_leaf_count_mismatch','expected_doors':expected_leaf_count,'door_leaf_count':portal_detail_report.get('door_leaf_count')})
    if int(portal_detail_report.get('door_hinge_count', -1)) != expected_leaf_count:
        door_hinge_warnings.append({'kind':'door_hinge_count_mismatch','expected_doors':expected_leaf_count,'door_hinge_count':portal_detail_report.get('door_hinge_count')})
    if int(portal_detail_report.get('door_handle_count', -1)) != expected_leaf_count:
        door_hinge_warnings.append({'kind':'door_handle_count_mismatch','expected_doors':expected_leaf_count,'door_handle_count':portal_detail_report.get('door_handle_count')})
    for ent in manifest.get('entities', []):
        if ent.get('role') == 'dining_chair' and ent.get('procedural_kind') in {'dining_chair', 'desk_chair'}:
            m = by_id.get(ent.get('entity_id'), {})
            if m.get('chair_front_local_axis') != '+Y' or m.get('chair_back_local_axis') != '-Y':
                chair_visual_warnings.append({'kind':'chair_back_axis_not_away_from_table_contract','entity_id':ent.get('entity_id'),'procedural_kind':ent.get('procedural_kind'),'front_axis':m.get('chair_front_local_axis'),'back_axis':m.get('chair_back_local_axis')})
    zones=door_zones(manifest['floor_plan'])
    for ent in manifest.get('entities', []):
        m=by_id.get(ent['entity_id'])
        rb=bounds_for(manifest, ent['room_id'])
        if not m or not rb:
            continue
        role=ent.get('role')
        cx,cy=m['center_xy_m']
        if not (rb[0]-0.18 <= cx <= rb[2]+0.18 and rb[1]-0.18 <= cy <= rb[3]+0.18):
            center_out.append({'entity_id':ent['entity_id'],'role':role,'room_id':ent['room_id'],'center':m['center_xy_m'],'room_bounds':rb})
        bb=aabb(m['visual_footprint_polygon_xy_m'])
        expand=0.35 if role not in FLOOR_DECOR else 0.55
        room_expand=[rb[0]-expand, rb[1]-expand, rb[2]+expand, rb[3]+expand]
        if bb[0] < room_expand[0] or bb[1] < room_expand[1] or bb[2] > room_expand[2] or bb[3] > room_expand[3]:
            footprint_out.append({'entity_id':ent['entity_id'],'role':role,'room_id':ent['room_id'],'bbox':bb,'room_bounds':rb})
        if role not in BLOCKING_IGNORE:
            for dz in zones.get(ent['room_id'],[]):
                ia=area(inter(bb,dz['zone']))
                if ia > 0.045:
                    door_blockers.append({'entity_id':ent['entity_id'], 'role':role, 'room_id':ent['room_id'], 'door_id':dz['door_id'], 'overlap_area_m2':round(ia,3)})
        if role in {'bed','wardrobe','sofa','cabinet','desk'}:
            # Sofas can be intentionally freestanding in open-plan living rooms
            # when they face a wall-backed TV/media console. Audit wall distance
            # for storage/desks/beds, but do not flag this deliberate sofa layout.
            if role == 'sofa' and str(ent.get('layout_relation') or '').startswith('sofa_faces_solid_wall_media_console'):
                pass
            else:
                dist=min(abs(bb[0]-rb[0]),abs(bb[2]-rb[2]),abs(bb[1]-rb[1]),abs(bb[3]-rb[3]))
                if dist > 0.65:
                    wall_relation.append({'entity_id':ent['entity_id'], 'role':role, 'room_id':ent['room_id'], 'nearest_wall_distance_m':round(dist,3)})
        side=str(ent.get('wall_anchor') or ent.get('placement_side') or '')
        if side in {'N','S','E','W'} and needs_strict_wall_face(ent):
            gap=wall_face_gap(rb, bb, side)
            check={
                'entity_id':ent['entity_id'],
                'role':role,
                'room_id':ent['room_id'],
                'procedural_kind':ent.get('procedural_kind'),
                'wall_anchor':side,
                'inner_wall_face_gap_m':round(gap,4) if gap is not None else None,
                'allowed_gap_range_m':[WALL_FACE_MIN_GAP_M, WALL_FACE_MAX_GAP_M],
                'bbox':[round(v,4) for v in bb],
                'room_bounds':rb,
            }
            wall_face_checks.append(check)
            if gap is None or gap < WALL_FACE_MIN_GAP_M or gap > WALL_FACE_MAX_GAP_M:
                check['kind'] = 'wall_back_not_on_inner_wall_face'
                if gap is not None and gap < WALL_FACE_MIN_GAP_M:
                    check['failure_mode'] = 'penetrates_wall'
                elif gap is not None and gap > WALL_FACE_MAX_GAP_M:
                    check['failure_mode'] = 'detached_from_wall'
                wall_face_failures.append(check)
        if role == 'desk':
            side=str(ent.get('wall_anchor') or ent.get('placement_side') or '')
            if side in {'N','S','E','W'}:
                clear=desk_front_clearance_box(bb, side)
                if clear[0] < rb[0]-0.02 or clear[1] < rb[1]-0.02 or clear[2] > rb[2]+0.02 or clear[3] > rb[3]+0.02:
                    desk_clearance.append({'entity_id':ent['entity_id'],'role':role,'room_id':ent['room_id'],'kind':'desk_front_clearance_outside_room','clearance_box':[round(v,3) for v in clear]})
                for other in manifest.get('entities', []):
                    if other.get('room_id') != ent.get('room_id') or other.get('entity_id') == ent.get('entity_id') or other.get('role') in {'dining_chair','book','cup','vase','lamp','rug'}:
                        continue
                    om=by_id.get(other['entity_id'])
                    if not om:
                        continue
                    obb=aabb(om['visual_footprint_polygon_xy_m'])
                    ia=area(inter(clear, obb))
                    if ia > 0.025:
                        desk_clearance.append({'entity_id':ent['entity_id'],'room_id':ent['room_id'],'kind':'desk_front_clearance_blocked','blocked_by':other['entity_id'],'blocked_role':other.get('role'),'overlap_area_m2':round(ia,3)})
        boxes.append({'entity_id':ent['entity_id'],'role':role,'room_id':ent['room_id'],'bb':bb,'supported_by':ent.get('supported_by_entity_id'),'kind':ent.get('procedural_kind') or ent.get('replaces_procedural_kind') or ent.get('layout_slot_id'),'slot_id':ent.get('layout_slot_id'),'relation':ent.get('layout_relation'),'base_z_m':ent.get('base_z_m'),'dimensions_m':ent.get('dimensions_m')})
    overlaps=[]; blocking=[]; decor=[]; functional=[]; support_ignored=[]; floor_ignored=[]
    for a,b in combinations(boxes,2):
        if a['room_id'] != b['room_id']:
            continue
        roles=(a['role'], b['role'])
        if a['role'] in FLOOR_DECOR or b['role'] in FLOOR_DECOR:
            floor_ignored.append({'a':a['entity_id'],'b':b['entity_id'],'roles':roles})
            continue
        if a.get('supported_by') == b['entity_id'] or b.get('supported_by') == a['entity_id']:
            support_ignored.append({'a':a['entity_id'],'b':b['entity_id'],'roles':roles,'reason':'manifest_supported_by'})
            continue
        if is_vertical_cooktop_range_hood_pair(a, b):
            support_ignored.append({'a':a['entity_id'],'b':b['entity_id'],'roles':roles,'reason':'vertical_range_hood_over_cooktop'})
            continue
        if is_allowed_vertical_kitchen_layer_overlap(a, b):
            support_ignored.append({'a':a['entity_id'],'b':b['entity_id'],'roles':roles,'reason':'vertical_kitchen_upper_cabinet_layer'})
            continue
        if roles in SUPPORT_PAIRS or (roles[1],roles[0]) in SUPPORT_PAIRS:
            support_ignored.append({'a':a['entity_id'],'b':b['entity_id'],'roles':roles,'reason':'role_support_pair'})
            continue
        ia=area(inter(a['bb'],b['bb']))
        if ia <= 0:
            continue
        ratio=ia/max(1e-6, min(area(a['bb']), area(b['bb'])))
        if ratio > 0.12 and ia > 0.035:
            item={'a':a['entity_id'],'b':b['entity_id'],'roles':roles,'room_id':a['room_id'],'overlap_ratio_min_area':round(ratio,3),'overlap_area_m2':round(ia,3)}
            overlaps.append(item)
            if roles in FUNCTIONAL_OVERLAP_PAIRS:
                functional.append(item)
            elif a['role'] in BLOCKING_IGNORE or b['role'] in BLOCKING_IGNORE:
                decor.append(item)
            else:
                blocking.append(item)
    scene_summary={
        'scene_id':manifest['scene_id'],
        'center_out_count':len(center_out),
        'footprint_out_count':len(footprint_out),
        'raw_overlap_count':len(overlaps),
        'blocking_overlap_count':len(blocking),
        'functional_overlap_count':len(functional),
        'decor_overlap_count':len(decor),
        'door_blocker_count':len(door_blockers),
        'wall_relation_warning_count':len(wall_relation),
        'wall_face_failure_count':len(wall_face_failures),
        'wall_face_check_count':len(wall_face_checks),
        'desk_front_clearance_warning_count':len(desk_clearance),
        'wall_opening_warning_count':len(wall_opening_warnings),
        'door_hinge_warning_count':len(door_hinge_warnings),
        'chair_visual_warning_count':len(chair_visual_warnings),
        'door_count':len(manifest['floor_plan'].get('doors',[])),
        'door_leaf_fallback':manifest.get('door_leaf_fallback'),
        'adjacency_count':len(manifest['floor_plan'].get('topology_adjacencies',[])),
        'wall_report':report.get('wall_report',{}),
        'portal_detail_report':portal_detail_report,
        'center_out':center_out,
        'footprint_out':footprint_out,
        'blocking_overlaps':blocking,
        'functional_overlaps':functional,
        'decor_overlaps':decor,
        'door_blockers':door_blockers,
        'wall_relation_warnings':wall_relation,
        'wall_face_failures':wall_face_failures,
        'wall_face_checks':wall_face_checks,
        'desk_front_clearance_warnings':desk_clearance,
        'wall_opening_warnings':wall_opening_warnings,
        'door_hinge_warnings':door_hinge_warnings,
        'chair_visual_warnings':chair_visual_warnings,
    }
    (scene/'geometry_audit.json').write_text(json.dumps(scene_summary, ensure_ascii=False, indent=2)+'\n')
    summary.append(scene_summary)

out={
    'root':str(root),
    'scene_count':len(summary),
    'totals':{
        'center_out':sum(s['center_out_count'] for s in summary),
        'footprint_out':sum(s['footprint_out_count'] for s in summary),
        'raw_overlap':sum(s['raw_overlap_count'] for s in summary),
        'blocking_overlap':sum(s['blocking_overlap_count'] for s in summary),
        'functional_overlap':sum(s['functional_overlap_count'] for s in summary),
        'decor_overlap':sum(s['decor_overlap_count'] for s in summary),
        'door_blockers':sum(s['door_blocker_count'] for s in summary),
        'wall_relation_warnings':sum(s['wall_relation_warning_count'] for s in summary),
        'wall_face_failures':sum(s.get('wall_face_failure_count',0) for s in summary),
        'wall_face_checks':sum(s.get('wall_face_check_count',0) for s in summary),
        'desk_front_clearance_warnings':sum(s.get('desk_front_clearance_warning_count',0) for s in summary),
        'wall_opening_warnings':sum(s.get('wall_opening_warning_count',0) for s in summary),
        'door_hinge_warnings':sum(s.get('door_hinge_warning_count',0) for s in summary),
        'chair_visual_warnings':sum(s.get('chair_visual_warning_count',0) for s in summary),
        'doors':sum(s['door_count'] for s in summary),
        'adjacencies':sum(s['adjacency_count'] for s in summary),
    },
    'scenes':summary,
}
(root/'geometry_audit_summary.json').write_text(json.dumps(out, ensure_ascii=False, indent=2)+'\n')
print(json.dumps(out, ensure_ascii=False, indent=2))
if out['totals'].get('wall_face_failures', 0):
    raise SystemExit(2)
