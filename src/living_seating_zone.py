"""Declare room space for seating without inventing sizes, capacity, or poses."""
from __future__ import annotations

import copy
import math


def declare_seating_zone(request, spec):
    result = copy.deepcopy(request)
    room = next((r for r in spec.get('rooms', []) if r.get('room_id') == 'living'), None)
    if room is None:
        return result
    rows = result.get('furnishing_zones', [])
    if any(z.get('zone_id') == 'living_seating' or
           (z.get('room_id') == 'living' and z.get('entity_ids')) for z in rows):
        return result
    members = [e['entity_id'] for e in result.get('entities', [])
               if e.get('room_id') == 'living' and
               (e.get('category') in {'sofa', 'coffee_table', 'armchair'} or
                e.get('furnishing_function') == 'occasional_surface')]
    if not members:
        return result
    bounds = room.get('bounds_m')
    if (not isinstance(bounds, (list, tuple)) or len(bounds) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds) or
            bounds[2] <= bounds[0] or bounds[3] <= bounds[1]):
        raise ValueError('Seating space requires valid actual room bounds')
    result['furnishing_zones'] = [*rows, dict(
        zone_id='living_seating', room_id='living', bounds_xy_m=list(bounds),
        entity_ids=members, purpose='room_space_for_seating',
        authority='actual_room_bounds_not_fixed_furniture_dimensions',
        room_area_m2=(bounds[2]-bounds[0])*(bounds[3]-bounds[1]))]
    return result
