"""Saved entity pose verification, with compositor-compatible convex geometry."""
import math


def validate_saved_pose(entity, measured, tolerance=.001):
    identifier = entity['entity_id']
    if (abs(measured['base_z_m']-entity['base_z_m']) > tolerance
            or any(abs(a-b) > tolerance for a, b in zip(measured['dimensions_m'], entity['dimensions_m']))):
        raise ValueError('Saved mesh dimensions or height mismatch: '+identifier)
    expected_center = entity.get('actual_center_xy_m') or entity['center_xy_m']
    center_error = math.dist(measured['center_xy_m'], expected_center)
    if not math.isfinite(center_error) or center_error > tolerance:
        raise ValueError('Saved mesh XY mismatch: '+identifier)
    expected = entity.get('visual_footprint_polygon_xy_m')
    actual = measured['footprint_xy_m']
    if not expected or not actual:
        raise ValueError('Missing saved mesh footprint: '+identifier)
    # Both sides are convex hulls from the same compositor; accept ring reordering.
    hull_error = max(max(min(math.dist(p, q) for q in other) for p in points)
                     for points, other in ((expected, actual), (actual, expected)))
    if not math.isfinite(hull_error) or hull_error > tolerance:
        raise ValueError('Saved mesh footprint mismatch: '+identifier)
    return dict(center_error_m=center_error, hull_vertex_error_m=hull_error)



def polygon_hull(points):
    points = sorted(set((round(x, 8), round(y, 8)) for x, y in points))
    if len(points) < 3:
        raise ValueError('Degenerate entity footprint')
    def cross(o, a, b):
        return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def polygon_centroid(points):
    area2 = x = y = 0.
    for a, b in zip(points, points[1:] + points[:1]):
        cross = a[0]*b[1]-b[0]*a[1]
        area2 += cross
        x += (a[0]+b[0])*cross
        y += (a[1]+b[1])*cross
    if abs(area2) < 1e-12:
        raise ValueError('Degenerate entity footprint')
    return [x/(3*area2), y/(3*area2)]

