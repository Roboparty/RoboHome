"""Sufficient static impossibility proof for native axis-aligned floor rugs.

This is continuous rectangle-union coverage, not sampled pose exhaustion.
Unknown/unsupported inputs return None and retain the ordinary solver.
"""
import math

RELAX_M = .005
REASON = 'static_rug_structure_blocked'


def finite(values, size):
    return (isinstance(values, (list, tuple)) and len(values) == size
            and all(type(v) in (int, float) and math.isfinite(v) for v in values))


def rectangle_cover(domain, rectangles):
    """Cover every closed x slab by rectangles spanning the entire slab."""
    if not finite(domain, 4) or domain[0] > domain[2] or domain[1] > domain[3]:
        return None
    if any(not finite(r, 4) or r[0] > r[2] or r[1] > r[3] for r in rectangles):
        return None
    xs = sorted({domain[0], domain[2]} |
                {v for r in rectangles for v in (r[0], r[2]) if domain[0] < v < domain[2]})
    slabs = list(zip(xs, xs[1:])) or [(xs[0], xs[0])]
    certificate = []
    for left, right in slabs:
        intervals = sorted((r[1], r[3], i) for i, r in enumerate(rectangles)
                           if r[0] <= left and r[2] >= right and r[3] >= domain[1] and r[1] <= domain[3])
        top = domain[1]
        used = []
        for low, high, index in intervals:
            if low > top:
                break
            if high >= top:
                used.append(index)
                top = max(top, high)
                if top >= domain[3]:
                    break
        if not used or top < domain[3]:
            return None
        certificate.append({'x_interval': [left, right], 'covering_rectangles': used})
    return certificate


def prove_empty(entity, candidate, room, plan, shell, bounds_fn, opening_boxes_fn, *, floor_plan_sha256):
    """Prove all four native cardinal AABB center domains empty, or abstain."""
    try:
        from functional_layout import requires_wall_back
        if requires_wall_back(entity) or entity.get('_layout_kind') not in (None, 'rug'):
            return None
        dims = candidate.get('dimensions_m')
        if (entity.get('role') != 'rug' or entity.get('base_z_m', 0) != 0
                or entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                or not finite(dims, 3) or min(dims) <= 0 or dims[2] > .10
                or not shell or shell.get('floor_plan_sha256') != floor_plan_sha256
                or not shell.get('floor_mesh_bounds') or not shell.get('wall_mesh_bounds')):
            return None
        # Native positions tries preferred yaw AND the four cardinal yaws.
        axis = {'+X': 0, '+Y': 90, '-X': 180, '-Y': -90}[candidate['canonical_front_axis']]
        preferred = round((float(entity.get('contract_yaw_deg', entity.get('yaw_deg', 0))) + 90 - axis) % 360, 5)
        if preferred not in (0., 90., 180., 270.):
            return None
        room_box = room['bounds_m']
        wall = float(plan.get('wall_thickness_m', .2)) / 2 + .005
        if not finite(room_box, 4) or not math.isfinite(wall) or wall < .005:
            return None
        inner = [room_box[0]+wall, room_box[1]+wall, room_box[2]-wall, room_box[3]-wall]
        # Match measured floor to the authored room without pretending its
        # AABB proves all walls. The native room containment rule is unchanged.
        floor = shell['floor_mesh_bounds'].get('floor__'+entity['room_id'])
        if (not floor or not finite(floor[0], 3) or not finite(floor[1], 3)
                or any(abs(a-b) > .005 for a, b in zip(
                    [floor[0][0], floor[0][1], floor[1][0], floor[1][1]], room_box))):
            return None
        obstacles = [{'kind': 'opening', 'id': name, 'bbox': list(box)}
                     for name, box in opening_boxes_fn(plan, entity['room_id'])]
        for item in shell.get('door_swing_keepouts', []):
            lo, hi = item['bbox_m']
            if not finite(lo, 3) or not finite(hi, 3):
                return None
            overlap = min(dims[2], hi[2]) - max(0., lo[2])
            if overlap > .0051:
                obstacles.append({'kind': 'measured_door_swing', 'id': item.get('door_id'),
                                  'bbox': [lo[0], lo[1], hi[0], hi[1]], 'vertical_overlap_m': overlap})
        if len(obstacles) > 128 or any(not finite(o['bbox'], 4) for o in obstacles):
            return None
        rotations = []
        for yaw in (0., 90., 180., 270.):
            # These are exactly the geometric fields positions() passes to bounds().
            pose = dict(entity, dimensions_m=list(dims), source_dimensions_m=list(dims), uniform_scale=1.,
                        canonical_front_axis=candidate['canonical_front_axis'], yaw_deg=yaw, center_xy_m=[0, 0],
                        source_visual_footprint_polygon_xy_m=candidate.get('source_visual_footprint_polygon_xy_m'),
                        source_support_geometry=candidate.get('source_support_geometry'),
                        source_support_plane_offset_m=candidate.get('source_support_plane_offset_m'))
            local = bounds_fn(pose)
            if not finite(local, 4) or min(local[2]-local[0], local[3]-local[1]) <= 2*RELAX_M:
                return None
            # Expand allowed domain and shrink obstacles: a proof still passing
            # has positive margins over native 1e-6 containment/area tolerances.
            domain = [inner[0]-local[0]-RELAX_M, inner[1]-local[1]-RELAX_M,
                      inner[2]-local[2]+RELAX_M, inner[3]-local[3]+RELAX_M]
            row = {'yaw_deg': yaw, 'local_bbox_m': local, 'relaxed_center_domain_m': domain}
            if domain[0] > domain[2] or domain[1] > domain[3]:
                row['proof'] = 'larger_than_relaxed_room'
            else:
                forbidden = []
                indices = []
                for i, obstacle in enumerate(obstacles):
                    b = obstacle['bbox']
                    if min(b[2]-b[0], b[3]-b[1]) <= 2*RELAX_M:
                        continue
                    forbidden.append([b[0]+RELAX_M-local[2], b[1]+RELAX_M-local[3],
                                      b[2]-RELAX_M-local[0], b[3]-RELAX_M-local[1]])
                    indices.append(i)
                cover = rectangle_cover(domain, forbidden)
                if cover is None:
                    return None
                row.update(proof='all_centers_structurally_blocked', forbidden_center_rectangles_m=forbidden,
                           obstacle_indices=indices, interval_coverage=cover)
            rotations.append(row)
        return {'schema': 'rhg.static_rug_domain_proof.v1', 'asset_id': candidate['asset_id'],
                'record_id': candidate.get('pool_candidate_key'), 'floor_plan_sha256': floor_plan_sha256,
                'room_id': entity['room_id'], 'room_inner_m': inner, 'relaxation_each_edge_m': RELAX_M,
                'native_overlap_area_threshold_m2': 1e-6, 'covered_overlap_area_lower_bound_m2': RELAX_M**2,
                'scope': 'native cardinal AABB; independent of sofa and under-center constraints',
                'obstacles': obstacles, 'rotations': rotations}
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return None


def first_proven_rug_failure(entities, candidates, request, plan, shell, bounds_fn, opening_boxes_fn,
                             *, floor_plan_sha256, fixed_entity_ids=()):
    # No reconstructed passed-room snapshots: fixed-context repairs retain the
    # established per-room solver and its validation of all frozen assignments.
    if fixed_entity_ids or request.get('search_constraints'):
        return None
    requirements = {r['entity_id']: r for r in request['furniture']}
    rooms = {r['room_id']: r for r in plan['rooms']}
    for entity in entities:
        if entity.get('role') != 'rug':
            continue
        req = requirements[entity['entity_id']]
        allowed = ({req['asset_id']} if request['mode'] == 'locked' else set(req['candidate_asset_ids']))
        rows = [c for c in candidates if c.get('asset_id') in allowed
                and (not req.get('record_id') or c.get('pool_candidate_key') == req['record_id'])
                and (not req.get('candidate_record_ids') or c.get('pool_candidate_key') in req['candidate_record_ids'])]
        # Missing allowed assets/records are unknown, not proof of geometry.
        if (not rows or {c['asset_id'] for c in rows} != allowed
                or req.get('candidate_record_ids') and
                set(req['candidate_record_ids']) != {c.get('pool_candidate_key') for c in rows}):
            continue
        proofs = [prove_empty(entity, c, rooms[entity['room_id']], plan, shell, bounds_fn, opening_boxes_fn,
                              floor_plan_sha256=floor_plan_sha256) for c in rows]
        if all(proofs):
            return {'entity_id': entity['entity_id'], 'room_id': entity['room_id'],
                    'reason': REASON, 'candidate_proofs': proofs}
    return None
