"""Audit actual upward collision triangles, independent of layout navigation bridges."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def physical_floor_support(payload):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    polygons, rows = [], []
    for mesh in payload["meshes"]:
        if mesh.get("entity_id") is not None:
            continue
        tops = []
        for indices in mesh["triangles"]:
            a, b, c = [mesh["vertices"][i] for i in indices]
            if any(abs(point[2]) > .002 for point in [a, b, c]):
                continue
            u, v = [b[i]-a[i] for i in range(3)], [c[i]-a[i] for i in range(3)]
            normal = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
            norm = math.sqrt(sum(x*x for x in normal))
            if norm <= 1e-15 or normal[2]/norm < .999999:
                continue
            polygon = Polygon([a[:2], b[:2], c[:2]])
            if polygon.is_valid and polygon.area > 1e-12:
                tops.append(polygon)
        if tops:
            support = unary_union(tops)
            polygons.extend(tops)
            rows.append({"mesh_name": mesh["name"], "upward_triangle_count": len(tops),
                         "support_area_m2": support.area, "support_bounds_xy_m": list(support.bounds),
                         "source_mesh_bounds_xyz_m": [[min(p[i] for p in mesh["vertices"]) for i in range(3)],
                                                      [max(p[i] for p in mesh["vertices"]) for i in range(3)]]})
    if not polygons:
        raise ValueError("No actual near-ground upward shell triangles")
    return unary_union(polygons), rows


def _lines(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [{"coordinates_xy_m": list(map(list, geometry.coords)), "length_m": geometry.length}]
    return [row for part in getattr(geometry, "geoms", []) for row in _lines(part)]


def _polygons(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [{"bounds_xy_m": list(geometry.bounds), "area_m2": geometry.area,
                 "exterior_xy_m": list(map(list, geometry.exterior.coords))}]
    return [row for part in getattr(geometry, "geoms", []) for row in _polygons(part)]


def audit_route_floor(points, support, *, spacing_m=.01, coordinate_epsilon_m=1e-6):
    from shapely.geometry import LineString
    if not 0 < spacing_m <= .01 or not 0 <= coordinate_epsilon_m <= 1e-6:
        raise ValueError("Require <= 1cm samples and <= 1 micrometer coordinate epsilon")
    robust = support.buffer(coordinate_epsilon_m, join_style=2)
    segments, missing_samples = [], []
    total_samples = 0
    for index, (start, end) in enumerate(zip(points, points[1:])):
        line = LineString([start, end])
        raw_missing, missing = line.difference(support), line.difference(robust)
        count = max(1, math.ceil(line.length/spacing_m))
        for sample_index in range(count+1):
            point = line.interpolate(sample_index/count, normalized=True)
            total_samples += 1
            if not robust.covers(point):
                missing_samples.append({"segment_index": index, "fraction": sample_index/count,
                                        "xy_m": list(point.coords)[0], "distance_to_actual_floor_m": point.distance(support)})
        segments.append({"segment_index": index, "from_xy_m": start, "to_xy_m": end,
                         "raw_unsupported_intervals": _lines(raw_missing), "raw_unsupported_length_m": raw_missing.length,
                         "unsupported_intervals": _lines(missing), "unsupported_length_m": missing.length,
                         "continuous_centerline_supported": missing.is_empty})
    return {"sample_spacing_max_m": spacing_m, "coordinate_epsilon_m": coordinate_epsilon_m,
            "coordinate_epsilon_reason": "Report raw geometry too; 1 micrometer handles float32 room-edge seams only",
            "total_samples": total_samples, "unsupported_samples": missing_samples,
            "continuous_centerline_supported": all(s["continuous_centerline_supported"] for s in segments),
            "raw_unsupported_route_length_m": sum(s["raw_unsupported_length_m"] for s in segments),
            "unsupported_route_length_m": sum(s["unsupported_length_m"] for s in segments),
            "unsupported_segment_indices": [s["segment_index"] for s in segments if not s["continuous_centerline_supported"]],
            "segments": segments, "native_foot_placements_or_support_dynamics_claimed": False}



