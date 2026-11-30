"""Bind route-required rugs to exact projected saved collision triangles."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def projected_mesh_footprint(meshes):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    triangles = []
    for mesh in meshes:
        for indices in mesh["triangles"]:
            polygon = Polygon([mesh["vertices"][index][:2] for index in indices])
            if not polygon.is_valid:
                if polygon.area > 0:
                    raise ValueError("Invalid projected triangle: "+mesh["name"])
                continue
            if polygon.area > 0:
                triangles.append(polygon)
    if not triangles:
        raise ValueError("Missing actual mesh footprint")
    footprint = unary_union(triangles)
    if footprint.is_empty or not footprint.is_valid:
        raise ValueError("Invalid actual mesh footprint")
    return footprint


def analyze_rugs(payload, task, *, base_radius_m=.3):
    from shapely.geometry import LineString, mapping
    route = LineString(task["route_waypoints_xy_m"])
    sweep = route.buffer(base_radius_m)
    observed = []
    for entity in sorted(payload["entities"], key=lambda row: row["entity_id"]):
        if entity.get("category") not in {"rug", "carpet"}:
            continue
        identifier = entity["entity_id"]
        meshes = [row for row in payload["meshes"] if row.get("entity_id")==identifier]
        if not meshes:
            raise ValueError("Missing actual mesh for observed rug: "+identifier)
        footprint = projected_mesh_footprint(meshes)
        crossed = route.intersects(footprint)
        observed.append({"entity_id": identifier, "category": entity["category"],
            "mesh_names": [row["name"] for row in meshes],
            "actual_projected_footprint_geojson": mapping(footprint),
            "actual_footprint_bounds_xy_m": list(footprint.bounds),
            "actual_footprint_area_m2": footprint.area,
            "actual_footprint_centroid_xy_m": list(footprint.centroid.coords)[0],
            "centerline_intersects": crossed,
            "route_centerline_distance_m": route.distance(footprint),
            "centerline_intersection_length_m": route.intersection(footprint).length,
            "centerline_intersection_geojson": mapping(route.intersection(footprint)),
            "centerline_intersection_segment_indices": [index
                for index, (a,b) in enumerate(zip(task["route_waypoints_xy_m"], task["route_waypoints_xy_m"][1:]))
                if LineString([a,b]).intersects(footprint)],
            "route_contact_required": crossed,
            "requirement_reason": "Route centerline intersects actual footprint" if crossed else "Observed rug; route centerline does not intersect actual footprint",
            "base_sweep_intersects": sweep.intersects(footprint),
            "base_sweep_overlap_area_m2": sweep.intersection(footprint).area,
            "base_sweep_defines_required_contact": False,
            "native_foot_contact_proven": False})
    return {"observed_rug_count": len(observed), "observed_rugs": observed,
            "required_rug_entity_ids": [row["entity_id"] for row in observed if row["route_contact_required"]],
            "observed_not_route_required_rug_entity_ids": [row["entity_id"] for row in observed if not row["route_contact_required"]],
            "requirement_geometry": "Exact route centerline intersects actual saved triangle XY projection; boundary tangencies are included",
            "base_radius_m_for_separate_sweep_only": base_radius_m,
            "base_sweep_or_centerline_is_not_native_foot_contact_evidence": True}



