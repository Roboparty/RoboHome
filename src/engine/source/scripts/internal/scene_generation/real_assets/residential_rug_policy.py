"""Residential source selection limits, independent of robot traversability."""
import math

POLICY = 'residential_rug_thickness.v1'
MIN_THICKNESS_M = .005
MAX_THICKNESS_M = .014
TOLERANCE_M = 1e-6
ROLES = frozenset({'rug', 'carpet'})


def valid_dimensions(values):
    return (isinstance(values, (list, tuple)) and len(values) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(v) and v > 0 for v in values))


def check(role, dimensions_m, *, measured, require_measured):
    if role not in ROLES:
        return None
    result = {'policy': POLICY, 'range_m': [MIN_THICKNESS_M, MAX_THICKNESS_M],
              'tolerance_m': TOLERANCE_M, 'dimensions_authority': 'current_prepared_geometry' if measured else 'unmeasured',
              'robot_traversability_verified': False, 'passed': False, 'reason': None}
    if not valid_dimensions(dimensions_m):
        result['reason'] = 'residential_rug_dimensions_invalid'
        return result
    result['thickness_m'] = float(dimensions_m[2])
    if not measured:
        result['passed'] = False if require_measured else None
        result['reason'] = 'residential_rug_current_geometry_required' if require_measured else None
    elif not MIN_THICKNESS_M - TOLERANCE_M <= result['thickness_m'] <= MAX_THICKNESS_M + TOLERANCE_M:
        result['reason'] = 'residential_rug_thickness_outside_range'
    else:
        result['passed'] = True
    return result
