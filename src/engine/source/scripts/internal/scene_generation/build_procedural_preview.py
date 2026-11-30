"""Create a separate Blender preview from an asset-independent placeholder plan."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    if plan.get("schema") != "rhg.procedural-placeholder-plan.v1":
        raise ValueError("Unsupported procedural placeholder plan")
    if not args.baseline.is_file() or not plan.get("rows"):
        raise ValueError("Preview requires a saved shell and nonempty placeholder plan")

    baseline_sha256 = digest(args.baseline)
    bpy.ops.wm.open_mainfile(filepath=str(args.baseline))
    collection = bpy.data.collections.new("Procedural_Placeholders")
    bpy.context.scene.collection.children.link(collection)
    colors = (
        (0.25, 0.62, 0.92, 1.0),
        (0.94, 0.62, 0.19, 1.0),
        (0.36, 0.76, 0.46, 1.0),
        (0.78, 0.43, 0.80, 1.0),
    )
    materials = {}
    for row in plan["rows"]:
        dims = row["dimensions_m"]
        center = row["center_xy_m"]
        if (len(dims) != 3 or any(not math.isfinite(float(value)) or float(value) <= 0 for value in dims)
                or len(center) != 2 or any(not math.isfinite(float(value)) for value in center)):
            raise ValueError("Invalid placeholder geometry: " + row["entity_id"])
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        obj = bpy.context.object
        obj.name = "PLACEHOLDER__" + row["entity_id"]
        obj.dimensions = tuple(float(value) for value in dims)
        obj.location = (float(center[0]), float(center[1]),
                        float(row["base_z_m"]) + float(dims[2]) / 2.0)
        obj.rotation_euler[2] = math.radians(float(row["yaw_deg"]))
        for old_collection in list(obj.users_collection):
            old_collection.objects.unlink(obj)
        collection.objects.link(obj)
        category = str(row.get("category") or "other")
        if category not in materials:
            material = bpy.data.materials.new("Placeholder__" + category)
            material.diffuse_color = colors[len(materials) % len(colors)]
            materials[category] = material
        obj.data.materials.append(materials[category])
        obj["procedural_placeholder"] = True
        obj["entity_id"] = row["entity_id"]
        obj["room_id"] = row["room_id"]
        obj["category"] = category
        obj["placeholder_dimensions_m"] = json.dumps(dims)
        obj["asset_dimension_tolerance_m"] = float(row["tolerance_m"])
        obj["placement_source"] = row["placement_source"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output), check_existing=False)
    report = {
        "schema": "rhg.procedural-placeholder-preview.v1",
        "preview_built": True,
        "layout_qualified": False,
        "baseline_path": str(args.baseline.resolve()),
        "baseline_sha256": baseline_sha256,
        "plan_path": str(args.plan.resolve()),
        "plan_sha256": digest(args.plan),
        "preview_path": str(args.output.resolve()),
        "preview_sha256": digest(args.output),
        "placeholder_count": len(plan["rows"]),
        "dimension_tolerance_m": plan["dimension_tolerance_m"],
        "out_of_bounds_entity_ids": plan["out_of_bounds_entity_ids"],
        "overlap_pairs": plan["overlap_pairs"],
        "scope": plan["scope"],
    }
    report_path = args.output.with_name("procedural_preview_report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                            encoding="utf-8")


if __name__ == "__main__":
    main()
