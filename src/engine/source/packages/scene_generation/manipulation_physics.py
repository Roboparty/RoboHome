from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from packages.core.files import atomic_write_text


def author_manipulation_physics(
    root_usd: Path,
    task_manifest: Path,
    scene_manifest: Path,
    report_path: Path,
) -> dict[str, Any]:
    """Author rigid-body and collision APIs for every manipulated task entity."""

    try:
        from pxr import (  # type: ignore[import-not-found]
            Gf,
            Sdf,
            Usd,
            UsdGeom,
            UsdPhysics,
            UsdShade,
        )
    except ImportError as error:
        raise RuntimeError("pxr is required to author manipulation physics") from error

    root_usd = root_usd.resolve()
    task = json.loads(task_manifest.read_text(encoding="utf-8"))
    scene = json.loads(scene_manifest.read_text(encoding="utf-8"))
    manipulated = [
        entity
        for entity in task.get("entities", [])
        if isinstance(entity, dict) and entity.get("role") == "MANIPULATED"
    ]
    if not manipulated:
        report = {"schema_version": "1.0", "passed": True, "entities": {}}
        atomic_write_text(report_path, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    stage = Usd.Stage.Open(str(root_usd))
    if stage is None:
        raise RuntimeError(f"could not open composed stage: {root_usd}")
    physics_layer = root_usd.parent / "layers" / "physics_overrides.usda"
    layer = next(
        (
            item
            for item in stage.GetLayerStack()
            if item.realPath and Path(item.realPath).resolve() == physics_layer.resolve()
        ),
        None,
    )
    if layer is None:
        raise RuntimeError(f"physics override layer is not in the stage stack: {physics_layer}")
    stage.SetEditTarget(layer)
    bindings = scene.get("entity_prim_paths") or {}
    materials: dict[str, Any] = {}

    def appearance_material(entity: dict[str, Any]) -> Any | None:
        entity_id = str(entity["entity_id"])
        appearance = (entity.get("attributes") or {}).get("appearance") or {}
        if not appearance:
            return None
        if entity_id in materials:
            return materials[entity_id]
        color = appearance.get("base_color_rgb", [0.5, 0.5, 0.5])
        if not isinstance(color, list) or len(color) != 3:
            raise ValueError(f"invalid base_color_rgb for {entity_id}: {color}")
        looks = UsdGeom.Scope.Define(stage, "/World/RoboHouseGenLooks")
        material = UsdShade.Material.Define(stage, looks.GetPath().AppendChild(entity_id))
        shader = UsdShade.Shader.Define(
            stage, material.GetPath().AppendChild("PreviewSurface")
        )
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
            Gf.Vec3f(*(float(value) for value in color))
        )
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(
            float(appearance.get("roughness", 0.25))
        )
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(
            float(appearance.get("metallic", 0.0))
        )
        shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(
            float(appearance.get("opacity", 1.0))
        )
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        materials[entity_id] = material
        return material

    results: dict[str, Any] = {}
    manipulated_ids = {str(entity["entity_id"]) for entity in manipulated}
    support_pairs = {
        (str(predicate.get("subject")), str(predicate.get("object")))
        for section in ("initial_predicates", "goal_predicates")
        for predicate in task.get(section, [])
        if isinstance(predicate, dict)
        and predicate.get("name") == "supported_by"
        and str(predicate.get("subject")) in manipulated_ids
        and isinstance(predicate.get("object"), str)
        and predicate.get("object") in bindings
    }
    support_ids = {
        str(dependency)
        for entity in manipulated
        for dependency in (entity.get("attributes") or {}).get("depends_on", [])
        if isinstance(dependency, str) and dependency in bindings
    } | {support_id for _, support_id in support_pairs}
    support_collisions: dict[str, list[str]] = {}
    for support_id in sorted(support_ids):
        support_path = bindings[support_id]
        support_prim = stage.GetPrimAtPath(support_path)
        if not support_prim:
            raise RuntimeError(
                f"manipulation support prim is missing: {support_id} -> {support_path}"
            )
        collision_paths: list[str] = []
        for descendant in Usd.PrimRange(support_prim):
            if descendant.IsInstanceProxy() or not descendant.IsA(UsdGeom.Gprim):
                continue
            collision = UsdPhysics.CollisionAPI.Apply(descendant)
            collision.CreateCollisionEnabledAttr(True)
            if descendant.IsA(UsdGeom.Mesh):
                mesh_collision = UsdPhysics.MeshCollisionAPI.Apply(descendant)
                # Static support meshes may be concave (for example a curved bar).
                # Isaac/PhysX supports triangle-mesh collision for static bodies and
                # it preserves the visible support surface much better than wrapping
                # the whole piece in a convex hull.
                mesh_collision.CreateApproximationAttr("none")
            collision_paths.append(str(descendant.GetPath()))
        if not collision_paths:
            raise RuntimeError(f"manipulation support has no collision geometry: {support_id}")
        support_collisions[support_id] = collision_paths

    # A generated support can have a visually correct top whose coarse source mesh is
    # locally lower than its world AABB (curved counters are a common example).  Add a
    # small invisible static contact patch exactly below each initial manipulated object.
    # This preserves the visible placement while giving PhysX a deterministic local
    # support surface; target supports still receive their full static collision mesh.
    bbox_cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(),
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy],
    )
    support_contacts: dict[str, str] = {}
    initial_pairs = {
        (str(predicate.get("subject")), str(predicate.get("object")))
        for predicate in task.get("initial_predicates", [])
        if isinstance(predicate, dict)
        and predicate.get("name") == "supported_by"
        and str(predicate.get("subject")) in manipulated_ids
        and isinstance(predicate.get("object"), str)
        and predicate.get("object") in bindings
    }
    contacts_scope = UsdGeom.Scope.Define(stage, "/World/RoboHouseGenPhysics/SupportContacts")
    for object_id, support_id in sorted(initial_pairs):
        object_prim = stage.GetPrimAtPath(bindings[object_id])
        support_prim = stage.GetPrimAtPath(bindings[support_id])
        object_box = bbox_cache.ComputeWorldBound(object_prim).ComputeAlignedBox()
        support_box = bbox_cache.ComputeWorldBound(support_prim).ComputeAlignedBox()
        object_min, object_max = object_box.GetMin(), object_box.GetMax()
        support_max = support_box.GetMax()
        size_x = min(0.30, max(0.12, float(object_max[0] - object_min[0]) + 0.08))
        size_y = min(0.30, max(0.12, float(object_max[1] - object_min[1]) + 0.08))
        thickness = 0.02
        contact_name = f"{object_id}_on_{support_id}"
        cube = UsdGeom.Cube.Define(stage, contacts_scope.GetPath().AppendChild(contact_name))
        cube.CreateSizeAttr(1.0)
        UsdGeom.XformCommonAPI(cube).SetTranslate(
            Gf.Vec3d(
                float((object_min[0] + object_max[0]) / 2),
                float((object_min[1] + object_max[1]) / 2),
                float(support_max[2]) - thickness / 2,
            )
        )
        UsdGeom.XformCommonAPI(cube).SetScale(Gf.Vec3f(size_x, size_y, thickness))
        cube.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
        UsdPhysics.CollisionAPI.Apply(cube.GetPrim()).CreateCollisionEnabledAttr(True)
        support_contacts[object_id] = str(cube.GetPath())
    for entity in manipulated:
        entity_id = str(entity["entity_id"])
        prim_path = bindings.get(entity_id)
        if not isinstance(prim_path, str):
            raise RuntimeError(f"manipulated entity has no prim binding: {entity_id}")
        prim = stage.GetPrimAtPath(prim_path)
        if not prim:
            raise RuntimeError(f"manipulated entity prim is missing: {entity_id} -> {prim_path}")
        attributes = entity.get("attributes") or {}
        if bool(attributes.get("kinematic_on_support")):
            raise ValueError(
                f"manipulated entity cannot be kinematic_on_support: {entity_id}"
            )
        rigid = UsdPhysics.RigidBodyAPI.Apply(prim)
        rigid.CreateRigidBodyEnabledAttr(True)
        rigid.CreateKinematicEnabledAttr(False)
        mass_kg = float((entity.get("attributes") or {}).get("mass_kg", 0.5))
        UsdPhysics.MassAPI.Apply(prim).CreateMassAttr(mass_kg)
        material = appearance_material(entity)
        collision_paths: list[str] = []
        for descendant in Usd.PrimRange(prim):
            if descendant == prim or descendant.IsInstanceProxy():
                continue
            if not descendant.IsA(UsdGeom.Gprim):
                continue
            collision = UsdPhysics.CollisionAPI.Apply(descendant)
            collision.CreateCollisionEnabledAttr(True)
            if descendant.IsA(UsdGeom.Mesh):
                mesh_collision = UsdPhysics.MeshCollisionAPI.Apply(descendant)
                mesh_collision.CreateApproximationAttr("convexHull")
            if material is not None:
                UsdShade.MaterialBindingAPI.Apply(descendant).Bind(
                    material,
                    bindingStrength=UsdShade.Tokens.strongerThanDescendants,
                )
            collision_paths.append(str(descendant.GetPath()))
        if not collision_paths:
            raise RuntimeError(f"manipulated entity has no collision geometry: {entity_id}")
        results[entity_id] = {
            "prim_path": prim_path,
            "mass_kg": mass_kg,
            "rigid_body_api": True,
            "kinematic": False,
            "collision_prim_paths": collision_paths,
            "appearance_material": str(material.GetPath()) if material is not None else None,
        }

    # Context and target finishes are also task configuration.  Binding them here keeps
    # the generated Python reusable while YAML controls domain randomization and style.
    for entity in task.get("entities", []):
        if not isinstance(entity, dict) or entity.get("entity_id") not in bindings:
            continue
        attributes = entity.get("attributes") or {}
        configured_scale = attributes.get("scale_xyz")
        if configured_scale is not None:
            if not isinstance(configured_scale, list) or len(configured_scale) != 3:
                raise ValueError(
                    f"invalid scale_xyz for {entity['entity_id']}: {configured_scale}"
                )
            prim = stage.GetPrimAtPath(bindings[str(entity["entity_id"])])
            xformable = UsdGeom.Xformable(prim)
            scale_op = next(
                (
                    op
                    for op in xformable.GetOrderedXformOps()
                    if op.GetOpName() == "xformOp:scale:rhgConfig"
                ),
                None,
            )
            if scale_op is None:
                scale_op = xformable.AddScaleOp(opSuffix="rhgConfig")
            scale_op.Set(Gf.Vec3f(*(float(value) for value in configured_scale)))
        material = appearance_material(entity)
        if material is None:
            continue
        prim = stage.GetPrimAtPath(bindings[str(entity["entity_id"])])
        for descendant in Usd.PrimRange(prim):
            if descendant.IsInstanceProxy() or not descendant.IsA(UsdGeom.Gprim):
                continue
            UsdShade.MaterialBindingAPI.Apply(descendant).Bind(
                material,
                bindingStrength=UsdShade.Tokens.strongerThanDescendants,
            )
    layer.Save()
    report = {
        "schema_version": "1.0",
        "passed": True,
        "physics_layer": physics_layer.relative_to(root_usd.parent).as_posix(),
        "entities": results,
        "support_collisions": support_collisions,
        "support_contacts": support_contacts,
    }
    atomic_write_text(report_path, json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report
