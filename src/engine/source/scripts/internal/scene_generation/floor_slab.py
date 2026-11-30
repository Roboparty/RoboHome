"""Build one watertight floor slab with room-aligned top-face material regions."""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path


SLAB_OBJECT_NAME = "floor__whole_house"
SLAB_TOP_Z_M = 0.0
SLAB_THICKNESS_M = 0.032


def compile_floor_cells(plan):
    rooms = plan.get("rooms", [])
    if not rooms:
        raise ValueError("Floor slab requires at least one room")
    room_by_id = {}
    x_values, y_values = set(), set()
    bounds_by_id = {}
    for room in rooms:
        room_id = str(room.get("room_id") or "")
        bounds = room.get("bounds_m")
        if not room_id or room_id in room_by_id or not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
            raise ValueError("Floor slab room identity or bounds are invalid")
        values = tuple(float(value) for value in bounds)
        if not all(math.isfinite(value) for value in values) or values[2] <= values[0] or values[3] <= values[1]:
            raise ValueError("Floor slab room bounds must be finite and positive")
        room_by_id[room_id] = room
        bounds_by_id[room_id] = values
        x_values.update((values[0], values[2]))
        y_values.update((values[1], values[3]))

    adjacency_rows = []
    for adjacency in plan.get("topology_adjacencies", []):
        owners = adjacency.get("room_ids", [])
        if len(owners) != 2 or owners[0] == owners[1] or any(owner not in room_by_id for owner in owners):
            raise ValueError("Floor slab adjacency must reference two distinct rooms")
        orientation = adjacency.get("wall_orientation")
        if orientation not in ("H", "V"):
            raise ValueError("Floor slab adjacency has unsupported wall orientation")
        line = float(adjacency["wall_line_m"])
        low, high = map(float, adjacency["overlap_interval_m"])
        if not all(math.isfinite(value) for value in (line, low, high)) or high <= low:
            raise ValueError("Floor slab adjacency has invalid centerline interval")
        axis = 1 if orientation == "H" else 0
        tangent_axis = 1 - axis
        first, second = (bounds_by_id[owner] for owner in owners)
        centers = [(bounds[axis] + bounds[axis + 2]) / 2.0 for bounds in (first, second)]
        if (centers[0] - line) * (centers[1] - line) >= 0:
            raise ValueError("Floor slab adjacency centerline must separate its two rooms")
        tangent_low = max(first[tangent_axis], second[tangent_axis])
        tangent_high = min(first[tangent_axis + 2], second[tangent_axis + 2])
        if low < tangent_low - 1e-6 or high > tangent_high + 1e-6:
            raise ValueError("Floor slab adjacency interval exceeds its room overlap")
        low_room = owners[0] if centers[0] < line else owners[1]
        high_room = owners[1] if centers[0] < line else owners[0]
        low_bounds, high_bounds = bounds_by_id[low_room], bounds_by_id[high_room]
        low_edge, high_edge = low_bounds[axis + 2], high_bounds[axis]
        corridor_low, corridor_high = min(low_edge, high_edge, line), max(low_edge, high_edge, line)
        (y_values if axis == 1 else x_values).add(line)
        (x_values if tangent_axis == 0 else y_values).update((low, high))
        adjacency_rows.append((axis, tangent_axis, line, low, high, low_room, high_room,
                               corridor_low, corridor_high))

    xs, ys = sorted(x_values), sorted(y_values)
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError("Floor slab grid is degenerate")
    cells = []
    for ix, (x0, x1) in enumerate(zip(xs, xs[1:])):
        for iy, (y0, y1) in enumerate(zip(ys, ys[1:])):
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            contained = [
                room_id for room_id, bounds in bounds_by_id.items()
                if bounds[0] < mx < bounds[2] and bounds[1] < my < bounds[3]
            ]
            point = (mx, my)
            resolved = set()
            for axis, tangent_axis, line, low, high, low_room, high_room, corridor_low, corridor_high in adjacency_rows:
                value, tangent = point[axis], point[tangent_axis]
                if (low < tangent < high and corridor_low < value < corridor_high):
                    resolved.add(low_room if value < line else high_room)
            if len(resolved) > 1:
                raise ValueError("Floor slab cell is claimed by conflicting shared-wall regions")
            room_id = next(iter(resolved), None)
            if room_id is None and len(contained) > 1:
                raise ValueError("Floor slab room interiors overlap without a shared-wall contract")
            if room_id is None:
                room_id = contained[0] if contained else None
            if room_id is not None:
                cells.append((ix, iy, x0, y0, x1, y1, room_id))

    if not cells:
        raise ValueError("Floor slab compiler produced no cells")
    cell_keys = {(ix, iy) for ix, iy, _, _, _, _, _ in cells}
    pending = set(cell_keys)
    components = 0
    while pending:
        components += 1
        stack = [pending.pop()]
        while stack:
            ix, iy = stack.pop()
            for neighbor in ((ix + 1, iy), (ix - 1, iy), (ix, iy + 1), (ix, iy - 1)):
                if neighbor in pending:
                    pending.remove(neighbor)
                    stack.append(neighbor)
    if components != 1:
        raise ValueError("Floor slab regions are disconnected; room adjacency leaves a physical gap")
    return {"x_coordinates": xs, "y_coordinates": ys, "room_ids": list(room_by_id),
            "cells": cells}


def create_floor_slab(bpy, plan, room_floor_material):
    compiled = compile_floor_cells(plan)
    xs, ys, room_ids, cells = (
        compiled["x_coordinates"], compiled["y_coordinates"],
        compiled["room_ids"], compiled["cells"],
    )
    room_index = {room_id: index for index, room_id in enumerate(room_ids)}
    occupied = {(ix, iy): room_id for ix, iy, _, _, _, _, room_id in cells}

    vertices = []
    vertex_indices = {}

    def vertex(ix, iy, z):
        key = (ix, iy, z)
        if key not in vertex_indices:
            vertex_indices[key] = len(vertices)
            vertices.append((xs[ix], ys[iy], z))
        return vertex_indices[key]

    faces, materials = [], []
    for ix, iy, x0, y0, x1, y1, room_id in cells:
        top = (vertex(ix, iy, SLAB_TOP_Z_M), vertex(ix + 1, iy, SLAB_TOP_Z_M),
               vertex(ix + 1, iy + 1, SLAB_TOP_Z_M), vertex(ix, iy + 1, SLAB_TOP_Z_M))
        bottom = (vertex(ix, iy, SLAB_TOP_Z_M - SLAB_THICKNESS_M),
                  vertex(ix + 1, iy, SLAB_TOP_Z_M - SLAB_THICKNESS_M),
                  vertex(ix + 1, iy + 1, SLAB_TOP_Z_M - SLAB_THICKNESS_M),
                  vertex(ix, iy + 1, SLAB_TOP_Z_M - SLAB_THICKNESS_M))
        faces.append(top)
        materials.append(room_index[room_id] + 1)
        faces.append(tuple(reversed(bottom)))
        materials.append(0)
        for edge in range(4):
            nx, ny = ((ix, iy - 1), (ix + 1, iy), (ix, iy + 1), (ix - 1, iy))[edge]
            if (nx, ny) in occupied:
                continue
            next_edge = (edge + 1) % 4
            faces.append((top[edge], bottom[edge], bottom[next_edge], top[next_edge]))
            materials.append(0)

    mesh = bpy.data.meshes.new("mesh__floor__whole_house")
    mesh.from_pydata(vertices, [], faces)
    rooms = {room["room_id"]: room for room in plan["rooms"]}
    mesh.materials.append(room_floor_material(rooms[room_ids[0]]["room_type"]))
    for room_id in room_ids:
        mesh.materials.append(room_floor_material(rooms[room_id]["room_type"]))
    mesh.update()
    for polygon, material_index in zip(mesh.polygons, materials):
        polygon.material_index = material_index

    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    obj = bpy.data.objects.new(SLAB_OBJECT_NAME, mesh)
    bpy.data.collections["01_Floors"].objects.link(obj)
    obj["geometry_role"] = "continuous_house_floor_slab"
    obj["floor_slab_schema"] = "rhg.continuous-room-partitioned-floor.v1"
    obj["floor_region_room_ids"] = json.dumps(room_ids, separators=(",", ":"))
    return obj, {"schema": "rhg.continuous-room-partitioned-floor.v1",
                 "object_name": SLAB_OBJECT_NAME, "room_ids": room_ids,
                 "top_face_count": len(cells), "cell_count": len(cells),
                 "top_z_m": SLAB_TOP_Z_M, "thickness_m": SLAB_THICKNESS_M,
                 "partition_policy": "shared_wall_centerline",
                 "room_top_face_area_m2": {
                     room_id: round(sum((cell[4] - cell[2]) * (cell[5] - cell[3])
                                        for cell in cells if cell[6] == room_id), 9)
                     for room_id in room_ids
                 }}


def audit_floor_slab(bpy, plan):
    obj = bpy.data.objects.get(SLAB_OBJECT_NAME)
    if obj is None or obj.type != "MESH" or obj.get("floor_slab_schema") != "rhg.continuous-room-partitioned-floor.v1":
        raise ValueError("Continuous room-partitioned floor slab is missing")
    compiled = compile_floor_cells(plan)
    room_ids = compiled["room_ids"]
    if json_room_ids(obj) != room_ids or len(obj.material_slots) != len(room_ids) + 1:
        raise ValueError("Floor slab room material-region mapping differs from the floor plan")
    # Blender stores mesh vertices as float32. Compare against the exact
    # representable authored coordinates; retain every cell and manifold gate.
    def saved_coordinate(value):
        return round(struct.unpack("f", struct.pack("f", value))[0], 7)
    expected = {(room_id, *(saved_coordinate(v) for v in (x0, y0, x1, y1)))
                for _, _, x0, y0, x1, y1, room_id in compiled["cells"]}
    observed = set()
    for polygon in obj.data.polygons:
        if polygon.normal.z < 0.999999:
            continue
        material_index = polygon.material_index
        if material_index < 1 or material_index > len(room_ids):
            raise ValueError("Floor slab top face has no room material region")
        points = [obj.matrix_world @ obj.data.vertices[index].co for index in polygon.vertices]
        if len(points) != 4 or any(abs(point.z - SLAB_TOP_Z_M) > 1e-6 for point in points):
            raise ValueError("Floor slab top face differs from the authored plane")
        key = (room_ids[material_index - 1],
               round(min(point.x for point in points), 7), round(min(point.y for point in points), 7),
               round(max(point.x for point in points), 7), round(max(point.y for point in points), 7))
        corners = {(key[1], key[2]), (key[3], key[2]),
                   (key[3], key[4]), (key[1], key[4])}
        if {(round(point.x, 7), round(point.y, 7)) for point in points} != corners:
            raise ValueError("Floor slab top face is not the authored rectangular cell")
        if key in observed:
            raise ValueError("Floor slab contains duplicate room top faces")
        observed.add(key)
    if observed != expected:
        raise ValueError("Saved floor slab cells differ from the room and wall-centerline contract")
    edge_face_counts = {}
    for polygon in obj.data.polygons:
        indices = list(polygon.vertices)
        for first, second in zip(indices, indices[1:] + indices[:1]):
            key = tuple(sorted((first, second)))
            edge_face_counts[key] = edge_face_counts.get(key, 0) + 1
    if not edge_face_counts or any(count != 2 for count in edge_face_counts.values()):
        raise ValueError("Floor slab mesh is not a closed manifold")
    return {"passed": True, "object_name": SLAB_OBJECT_NAME, "room_ids": room_ids,
            "top_face_count": len(observed), "room_top_face_area_m2": {
                room_id: round(sum((x1-x0)*(y1-y0) for owner, x0, y0, x1, y1 in observed
                                   if owner == room_id), 9)
                for room_id in room_ids
            }}


def json_room_ids(obj):
    try:
        value = json.loads(obj.get("floor_region_room_ids", "[]"))
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError("Floor slab region mapping is invalid") from error
    if not isinstance(value, list) or any(not isinstance(room_id, str) or not room_id for room_id in value):
        raise ValueError("Floor slab region mapping is invalid")
    return value


def write_floor_slab_evidence(scene_dir, report):
    for name in ("composition_manifest.runtime.json", "SceneManifest.v16.json"):
        path = Path(scene_dir) / name
        document = json.loads(path.read_text(encoding="utf-8"))
        document["floor_slab"] = report
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
