from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any


def _copy_canonical_asset_bundle(
    canonical: Path, candidate: dict[str, Any], packaged_dir: Path
) -> Path:
    """Copy one canonical USD and its asset-specific external textures.

    Some converted libraries keep every USD in one aggregate ``usd/`` directory
    while the source textures remain under the individual downloaded asset. A
    recursive copy of the aggregate directory both bloats every entity bundle
    and leaves ``./textures`` unresolved. Prefer the source archive's sibling
    asset tree when it exposes a texture directory; retain the legacy complete
    sibling-directory copy for libraries that are already self-contained.
    """
    source_roots: list[Path] = []
    for record in candidate.get("files") or []:
        if not isinstance(record, dict):
            continue
        declared = Path(str(record.get("relative_path") or ""))
        if declared.is_file():
            source_roots.append(declared.parent)
    texture_roots = [
        root / relative
        for root in source_roots
        for relative in (
            Path("model/materials/textures"),
            Path("materials/textures"),
            Path("textures"),
        )
    ]
    source_textures = next((path for path in texture_roots if path.is_dir()), None)
    if source_textures is None:
        shutil.copytree(canonical.parent, packaged_dir, dirs_exist_ok=True)
    else:
        packaged_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(canonical, packaged_dir / canonical.name)
        shutil.copytree(
            source_textures, packaged_dir / "textures", dirs_exist_ok=True
        )
    return packaged_dir / canonical.name


def validate_articulation_couplings(value: object) -> dict[str, list[dict[str, Any]]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("articulation_couplings must be an object")
    normalized: dict[str, list[dict[str, Any]]] = {}
    for entity_id, couplings in value.items():
        if not isinstance(entity_id, str) or not isinstance(couplings, list) or not couplings:
            raise ValueError("each articulation coupling entry requires an entity and list")
        normalized[entity_id] = []
        for coupling in couplings:
            if not isinstance(coupling, dict):
                raise ValueError(f"invalid articulation coupling for {entity_id}")
            required = {"coupling_id", "input_joint", "output_joint", "gear_ratio"}
            optional = {"implementation"}
            if not required <= set(coupling) or set(coupling) - required - optional:
                raise ValueError(
                    f"articulation coupling {entity_id} requires {sorted(required)} "
                    f"and optional {sorted(optional)}"
                )
            ratio = float(coupling["gear_ratio"])
            if ratio == 0:
                raise ValueError("articulation gear_ratio must be non-zero")
            implementation = str(coupling.get("implementation", "GEAR")).upper()
            if implementation not in {"GEAR", "MIMIC"}:
                raise ValueError("articulation coupling implementation must be GEAR or MIMIC")
            normalized[entity_id].append(
                {
                    "coupling_id": str(coupling["coupling_id"]),
                    "input_joint": str(coupling["input_joint"]).strip("/"),
                    "output_joint": str(coupling["output_joint"]).strip("/"),
                    "gear_ratio": ratio,
                    "implementation": implementation,
                }
            )
    return normalized


def validate_canonical_scale_overrides(
    value: object,
) -> dict[str, tuple[float, float, float]]:
    """Validate per-entity scale corrections applied to canonical USD references."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_scale_overrides must be an object")
    normalized: dict[str, tuple[float, float, float]] = {}
    for entity_id, scale in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical scale override requires a non-empty entity id")
        if not isinstance(scale, (list, tuple)) or len(scale) != 3:
            raise ValueError(
                f"canonical scale override for {entity_id} must contain exactly 3 values"
            )
        vector = tuple(float(item) for item in scale)
        if any(item <= 0 for item in vector):
            raise ValueError(
                f"canonical scale override for {entity_id} must be strictly positive"
            )
        normalized[entity_id] = vector
    return normalized


def validate_canonical_yaw_overrides(value: object) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_yaw_overrides must be an object")
    result: dict[str, float] = {}
    for entity_id, yaw in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical yaw override requires a non-empty entity id")
        angle = float(yaw)
        if not math.isfinite(angle) or abs(angle) > 360:
            raise ValueError(
                f"canonical yaw override for {entity_id} must be finite in [-360, 360]"
            )
        result[entity_id] = angle
    return result


def validate_canonical_rotation_overrides(
    value: object,
) -> dict[str, tuple[float, float, float]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_rotation_overrides must be an object")
    result: dict[str, tuple[float, float, float]] = {}
    for entity_id, rotation in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical rotation override requires a non-empty entity id")
        if not isinstance(rotation, (list, tuple)) or len(rotation) != 3:
            raise ValueError(
                f"canonical rotation override for {entity_id} must contain exactly 3 values"
            )
        vector = tuple(float(item) for item in rotation)
        if any(not math.isfinite(item) or abs(item) > 360 for item in vector):
            raise ValueError(
                f"canonical rotation override for {entity_id} must be finite in [-360, 360]"
            )
        result[entity_id] = vector
    return result


def validate_canonical_ground_alignment_overrides(value: object) -> dict[str, float]:
    """Validate explicit post-orientation ground lifts for canonical assets."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_ground_alignment_overrides must be an object")
    result: dict[str, float] = {}
    for entity_id, offset in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical ground alignment override requires an entity id")
        distance = float(offset)
        if not math.isfinite(distance) or distance < 0 or distance > 2.0:
            raise ValueError(
                f"canonical ground alignment override for {entity_id} must be finite in [0, 2]"
            )
        result[entity_id] = distance
    return result


def validate_canonical_visibility_hides(value: object) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_visibility_hides must be an object")
    result: dict[str, list[str]] = {}
    for entity_id, patterns in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical visibility hides require an entity id")
        if not isinstance(patterns, list) or not patterns or any(
            not isinstance(pattern, str) or not pattern for pattern in patterns
        ):
            raise ValueError(
                f"canonical visibility hides for {entity_id} must be non-empty strings"
            )
        result[entity_id] = list(dict.fromkeys(patterns))
    return result


def validate_canonical_material_overrides(value: object) -> dict[str, dict[str, Any]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_material_overrides must be an object")
    result: dict[str, dict[str, Any]] = {}
    for entity_id, adjustment in value.items():
        if not isinstance(entity_id, str) or not entity_id or not isinstance(adjustment, dict):
            raise ValueError("canonical material overrides require entity objects")
        unknown = set(adjustment) - {"base_color_rgb", "roughness", "metallic"}
        if unknown:
            raise ValueError(f"unknown canonical material channels for {entity_id}: {sorted(unknown)}")
        normalized: dict[str, Any] = {}
        if "base_color_rgb" in adjustment:
            color = adjustment["base_color_rgb"]
            if not isinstance(color, (list, tuple)) or len(color) != 3:
                raise ValueError(f"canonical material color for {entity_id} needs 3 values")
            color_value = tuple(float(item) for item in color)
            if any(not math.isfinite(item) or not 0 <= item <= 1 for item in color_value):
                raise ValueError(f"canonical material color for {entity_id} must be in [0, 1]")
            normalized["base_color_rgb"] = color_value
        for channel in ("roughness", "metallic"):
            if channel in adjustment:
                scalar = float(adjustment[channel])
                if not math.isfinite(scalar) or not 0 <= scalar <= 1:
                    raise ValueError(f"canonical material {channel} for {entity_id} must be in [0, 1]")
                normalized[channel] = scalar
        if not normalized:
            raise ValueError(f"canonical material override for {entity_id} is empty")
        result[entity_id] = normalized
    return result


def validate_canonical_descendant_material_overrides(
    value: object,
) -> dict[str, list[dict[str, Any]]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("canonical_descendant_material_overrides must be an object")
    result: dict[str, list[dict[str, Any]]] = {}
    for entity_id, entries in value.items():
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError("canonical descendant material overrides require an entity id")
        if not isinstance(entries, list) or not entries:
            raise ValueError(f"canonical descendant materials for {entity_id} need entries")
        normalized_entries: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("pattern"), str) or not entry["pattern"]:
                raise ValueError(f"canonical descendant material for {entity_id} needs pattern")
            adjustment = {key: value for key, value in entry.items() if key != "pattern"}
            if not adjustment:
                raise ValueError(
                    f"canonical descendant material for {entity_id} needs material channels"
                )
            normalized = validate_canonical_material_overrides({entity_id: adjustment})[entity_id]
            normalized_entries.append({"pattern": entry["pattern"], **normalized})
        result[entity_id] = normalized_entries
    return result


def validate_canonical_static_entities(value: object) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list) or any(
        not isinstance(entity_id, str) or not entity_id for entity_id in value
    ):
        raise ValueError("canonical_static_entities must be a list of non-empty entity IDs")
    if len(value) != len(set(value)):
        raise ValueError("canonical_static_entities must not contain duplicates")
    return set(value)


def _canonical_ground_alignment_m(candidate: dict[str, Any]) -> float:
    """Lift centered canonical geometry so its measured lower bound meets its anchor."""
    geometry = candidate.get("geometry_metadata") or {}
    value = geometry.get("ground_offset_m")
    if not isinstance(value, (int, float)):
        return 0.0
    offset = float(value)
    return offset if math.isfinite(offset) and offset > 0.0 else 0.0


def _align_world_fixed_joints(stage: Any, root_prim: Any, gf: Any, usd_geom: Any) -> int:
    """Keep fixed-base articulations anchored after their referenced asset is placed."""
    from packages.asset_registry.articulation import rebase_world_fixed_joints
    return len(rebase_world_fixed_joints(stage, root_prim))


def bind_canonical_usd_assets(
    root_usd: Path,
    entity_prim_paths: dict[str, str],
    selections: dict[str, list[dict[str, Any]]],
    articulation_couplings: object = None,
    canonical_scale_overrides: object = None,
    canonical_static_entities: object = None,
    embedded_entities: set[str] | None = None,
    embedded_vertical_offsets: dict[str, float] | None = None,
    canonical_yaw_overrides: object = None,
    canonical_rotation_overrides: object = None,
    canonical_ground_alignment_overrides: object = None,
    canonical_visibility_hides: object = None,
    canonical_material_overrides: object = None,
    canonical_descendant_material_overrides: object = None,
) -> dict[str, dict[str, str]]:
    try:
        from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade  # type: ignore[import-not-found]
    except ImportError as error:
        raise RuntimeError("pxr is required to bind canonical USD assets") from error
    stage = Usd.Stage.Open(str(root_usd))
    if stage is None:
        raise RuntimeError(f"could not open exported USD: {root_usd}")
    bindings: dict[str, dict[str, str]] = {}
    coupling_specs = validate_articulation_couplings(articulation_couplings)
    scale_overrides = validate_canonical_scale_overrides(canonical_scale_overrides)
    yaw_overrides = validate_canonical_yaw_overrides(canonical_yaw_overrides)
    rotation_overrides = validate_canonical_rotation_overrides(
        canonical_rotation_overrides
    )
    ground_alignment_overrides = validate_canonical_ground_alignment_overrides(
        canonical_ground_alignment_overrides
    )
    visibility_hides = validate_canonical_visibility_hides(canonical_visibility_hides)
    material_overrides = validate_canonical_material_overrides(canonical_material_overrides)
    descendant_material_overrides = validate_canonical_descendant_material_overrides(
        canonical_descendant_material_overrides
    )
    conflicting_rotations = set(yaw_overrides) & set(rotation_overrides)
    if conflicting_rotations:
        raise ValueError(
            "canonical yaw and XYZ rotation overrides are mutually exclusive for "
            f"entities: {sorted(conflicting_rotations)}"
        )
    static_entities = validate_canonical_static_entities(canonical_static_entities)
    embedded_entities = embedded_entities or set()
    embedded_vertical_offsets = embedded_vertical_offsets or {}
    packaged_root = root_usd.parent / "canonical_assets"
    unknown_entities = (
        set(coupling_specs)
        | set(scale_overrides)
        | set(yaw_overrides)
        | set(rotation_overrides)
        | set(ground_alignment_overrides)
        | set(visibility_hides)
        | set(material_overrides)
        | set(descendant_material_overrides)
        | static_entities
    ) - set(entity_prim_paths)
    if unknown_entities:
        raise ValueError(
            "canonical asset configuration references unknown entities: "
            f"{sorted(unknown_entities)}"
        )
    for entity_id, prim_path in entity_prim_paths.items():
        candidates = selections.get(entity_id, [])
        if not candidates:
            raise RuntimeError(f"robothousegen has no selected asset for {entity_id}")
        candidate = candidates[0]
        runtime = candidate.get("runtime_compatibility") or {}
        canonical = Path(str(runtime.get("canonical_usd_path") or ""))
        if not canonical.is_file():
            raise RuntimeError(f"canonical USD is missing for {entity_id}: {canonical}")
        if (
            canonical.suffix.lower() not in {".usd", ".usda", ".usdc", ".usdz"}
            and entity_id not in embedded_entities
        ):
            raise RuntimeError(
                f"non-USD canonical asset must be converted or embedded before binding: "
                f"{entity_id}: {canonical}"
            )
        parent = stage.GetPrimAtPath(prim_path)
        if not parent:
            raise RuntimeError(f"bound prim is missing for {entity_id}: {prim_path}")
        child_path = Sdf.Path(prim_path).AppendChild("RoboHouseGenCanonical")
        canonical_prim = stage.DefinePrim(child_path, "Xform")
        if entity_id in embedded_entities:
            canonical_prim.GetReferences().ClearReferences()
            UsdGeom.Xformable(canonical_prim).ClearXformOpOrder()
            for child in list(canonical_prim.GetChildren()):
                if child.GetName().startswith("Component_"):
                    stage.RemovePrim(child.GetPath())
            proxy_paths = json.loads(
                str(parent.GetCustomDataByKey("robothousegen:proxy_components_json") or "[]")
            )
            if not proxy_paths:
                raise RuntimeError(f"embedded canonical proxy is missing for {entity_id}")
            for index, proxy_path in enumerate(proxy_paths):
                adjustment = stage.DefinePrim(
                    child_path.AppendChild(f"Component_{index:02d}"), "Xform"
                )
                adjustment_xform = UsdGeom.Xformable(adjustment)
                adjustment_xform.ClearXformOpOrder()
                reference_parent = adjustment
                vertical_offset = float(embedded_vertical_offsets.get(entity_id, 0.0))
                if vertical_offset:
                    reference_parent = stage.DefinePrim(
                        adjustment.GetPath().AppendChild("SupportClearance"), "Xform"
                    )
                    lift = UsdGeom.Xformable(reference_parent)
                    lift.ClearXformOpOrder()
                    lift.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble).Set(
                        Gf.Vec3d(0.0, 0.0, vertical_offset)
                    )
                embedded = stage.DefinePrim(
                    reference_parent.GetPath().AppendChild("EmbeddedProxy"), "Xform"
                )
                embedded.GetReferences().AddInternalReference(Sdf.Path(str(proxy_path)))
                UsdGeom.Imageable(embedded).GetVisibilityAttr().Set(UsdGeom.Tokens.inherited)
            object_id = parent.GetCustomDataByKey("robothousegen:scenesmith_object_id")
            bindings[entity_id] = {
                "asset_id": f"scenesmith:{object_id}",
                "source_asset_id": str(candidate["asset_id"]),
                "canonical_usd": str(root_usd.resolve()),
                "binding_mode": "embedded_generated",
                "vertical_offset_m": str(embedded_vertical_offsets.get(entity_id, 0.0)),
                "prim_path": str(child_path),
            }
            continue
        # Canonical references are part of the benchmark contract, so they must
        # remain resolvable when the version directory is moved or mounted in an
        # isolated validator. Materialize an asset-specific portable bundle.
        packaged_dir = packaged_root / entity_id
        if packaged_root.resolve().is_relative_to(canonical.parent.resolve()):
            # Primarily protects synthetic tests where the source asset and
            # output scene share one temporary directory.
            packaged_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(canonical, packaged_dir / canonical.name)
            packaged_canonical = packaged_dir / canonical.name
        else:
            # Rebinding a resumed attempt must not retain candidates copied by
            # an older materialization policy.
            if packaged_dir.exists():
                shutil.rmtree(packaged_dir)
            packaged_canonical = _copy_canonical_asset_bundle(
                canonical, candidate, packaged_dir
            )
        reference_path = packaged_canonical.relative_to(root_usd.parent).as_posix()
        canonical_prim.GetReferences().ClearReferences()
        canonical_prim.GetReferences().AddReference(reference_path)
        xform = UsdGeom.Xformable(canonical_prim)
        xform.ClearXformOpOrder()
        matrix_values = runtime.get("proxy_to_canonical") or [
            1, 0, 0, 0,
            0, 1, 0, 0,
            0, 0, 1, 0,
            0, 0, 0, 1,
        ]
        matrix = Gf.Matrix4d(*[float(value) for value in matrix_values])
        xform.AddTransformOp().Set(matrix)
        ground_alignment_m = ground_alignment_overrides.get(
            entity_id, _canonical_ground_alignment_m(candidate)
        )
        if ground_alignment_m:
            xform.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble).Set(
                Gf.Vec3d(0.0, 0.0, ground_alignment_m)
            )
            canonical_prim.SetCustomDataByKey(
                "robothousegen:canonical_ground_alignment_m", ground_alignment_m
            )
        scale = scale_overrides.get(entity_id)
        if scale is not None:
            xform.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*scale))
            canonical_prim.SetCustomDataByKey(
                "robothousegen:canonical_scale_override", Gf.Vec3d(*scale)
            )
        yaw = yaw_overrides.get(entity_id)
        if yaw is not None:
            xform.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(yaw)
            canonical_prim.SetCustomDataByKey(
                "robothousegen:canonical_yaw_override_deg", yaw
            )
        rotation = rotation_overrides.get(entity_id)
        if rotation is not None:
            xform.AddRotateXYZOp(UsdGeom.XformOp.PrecisionDouble).Set(
                Gf.Vec3d(*rotation)
            )
            canonical_prim.SetCustomDataByKey(
                "robothousegen:canonical_rotation_override_deg", Gf.Vec3d(*rotation)
            )
        canonical_prim.SetCustomDataByKey("robothousegen:asset_id", candidate["asset_id"])
        canonical_prim.SetCustomDataByKey("robothousegen:source", candidate["source"])
        hidden_paths: list[str] = []
        for descendant in Usd.PrimRange(canonical_prim):
            descendant_path = str(descendant.GetPath())
            if any(pattern in descendant_path for pattern in visibility_hides.get(entity_id, [])):
                if descendant.IsA(UsdGeom.Imageable):
                    UsdGeom.Imageable(descendant).GetVisibilityAttr().Set(UsdGeom.Tokens.invisible)
                    hidden_paths.append(descendant_path)
        material_adjustment = material_overrides.get(entity_id)
        material_path = ""
        looks = None
        if material_adjustment or descendant_material_overrides.get(entity_id):
            looks = UsdGeom.Scope.Define(stage, "/World/RoboHouseGenCanonicalLooks")
        if material_adjustment:
            assert looks is not None
            material = UsdShade.Material.Define(
                stage, looks.GetPath().AppendChild(entity_id)
            )
            shader = UsdShade.Shader.Define(
                stage, material.GetPath().AppendChild("PreviewSurface")
            )
            shader.CreateIdAttr("UsdPreviewSurface")
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(*material_adjustment.get("base_color_rgb", (0.5, 0.5, 0.5)))
            )
            shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(
                material_adjustment.get("roughness", 0.45)
            )
            shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(
                material_adjustment.get("metallic", 0.0)
            )
            material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
            for descendant in Usd.PrimRange(canonical_prim):
                if descendant.IsA(UsdGeom.Gprim) and str(descendant.GetPath()) not in hidden_paths:
                    UsdShade.MaterialBindingAPI.Apply(descendant).Bind(
                        material,
                        bindingStrength=UsdShade.Tokens.strongerThanDescendants,
                    )
            material_path = str(material.GetPath())
        descendant_material_paths: list[str] = []
        for index, detail in enumerate(descendant_material_overrides.get(entity_id, [])):
            assert looks is not None
            material = UsdShade.Material.Define(
                stage, looks.GetPath().AppendChild(f"{entity_id}_detail_{index:02d}")
            )
            shader = UsdShade.Shader.Define(
                stage, material.GetPath().AppendChild("PreviewSurface")
            )
            shader.CreateIdAttr("UsdPreviewSurface")
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(*detail.get("base_color_rgb", (0.5, 0.5, 0.5)))
            )
            shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(
                detail.get("roughness", 0.45)
            )
            shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(
                detail.get("metallic", 0.0)
            )
            material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
            matched = 0
            for descendant in Usd.PrimRange(canonical_prim):
                if descendant.IsA(UsdGeom.Gprim) and detail["pattern"] in str(descendant.GetPath()):
                    UsdGeom.Imageable(descendant).GetVisibilityAttr().Set(UsdGeom.Tokens.inherited)
                    UsdShade.MaterialBindingAPI.Apply(descendant).Bind(
                        material,
                        bindingStrength=UsdShade.Tokens.strongerThanDescendants,
                    )
                    matched += 1
            if not matched:
                raise ValueError(
                    f"canonical descendant material pattern matched no geometry: "
                    f"{entity_id}:{detail['pattern']}"
                )
            descendant_material_paths.append(str(material.GetPath()))
        if entity_id in static_entities:
            for descendant in Usd.PrimRange(canonical_prim):
                if descendant.GetTypeName().endswith("Joint"):
                    descendant.SetActive(False)
                if descendant.HasAPI(UsdPhysics.RigidBodyAPI):
                    descendant.RemoveAPI(UsdPhysics.RigidBodyAPI)
                if descendant.HasAPI(UsdPhysics.ArticulationRootAPI):
                    descendant.RemoveAPI(UsdPhysics.ArticulationRootAPI)
            canonical_prim.SetCustomDataByKey("robothousegen:physics_mode", "STATIC")
        for coupling in coupling_specs.get(entity_id, []):
            input_path = child_path.AppendPath(coupling["input_joint"])
            output_path = child_path.AppendPath(coupling["output_joint"])
            input_joint = stage.GetPrimAtPath(input_path)
            output_joint = stage.GetPrimAtPath(output_path)
            if not input_joint or not output_joint:
                raise ValueError(
                    f"coupling {coupling['coupling_id']} references missing joints: "
                    f"{input_path}, {output_path}"
                )
            if coupling["implementation"] == "MIMIC":
                if "PhysicsDriveAPI:angular" in output_joint.GetAppliedSchemas():
                    output_joint.RemoveAppliedSchema("PhysicsDriveAPI:angular")
                    for attribute in output_joint.GetAttributes():
                        if attribute.GetName().startswith("drive:angular:"):
                            attribute.Block()
                schema_name = "PhysxMimicJointAPI:rotX"
                if schema_name not in output_joint.GetAppliedSchemas():
                    output_joint.AddAppliedSchema(schema_name)
                prefix = "physxMimicJoint:rotX"
                output_joint.CreateRelationship(f"{prefix}:referenceJoint").SetTargets(
                    [input_path]
                )
                output_joint.CreateAttribute(
                    f"{prefix}:referenceJointAxis", Sdf.ValueTypeNames.Token
                ).Set("rotX")
                output_joint.CreateAttribute(
                    f"{prefix}:gearing", Sdf.ValueTypeNames.Float
                ).Set(-coupling["gear_ratio"])
                output_joint.CreateAttribute(
                    f"{prefix}:offset", Sdf.ValueTypeNames.Float
                ).Set(0.0)
                output_joint.SetCustomDataByKey(
                    "robothousegen:physical_coupling", coupling["coupling_id"]
                )
            else:
                input_bodies = input_joint.GetRelationship("physics:body1").GetTargets()
                output_bodies = output_joint.GetRelationship("physics:body1").GetTargets()
                if len(input_bodies) != 1 or len(output_bodies) != 1:
                    raise ValueError(
                        f"coupling {coupling['coupling_id']} requires each hinge to have "
                        "exactly one physics:body1 target"
                    )
                coupling_path = child_path.AppendChild("RoboHouseGenCouplings").AppendChild(
                    coupling["coupling_id"]
                )
                gear = stage.DefinePrim(coupling_path, "PhysxPhysicsGearJoint")
                gear.CreateRelationship("physics:body0").SetTargets(input_bodies)
                gear.CreateRelationship("physics:body1").SetTargets(output_bodies)
                gear.CreateRelationship("physics:hinge0").SetTargets([input_path])
                gear.CreateRelationship("physics:hinge1").SetTargets([output_path])
                gear.CreateAttribute("physics:gearRatio", Sdf.ValueTypeNames.Float).Set(
                    coupling["gear_ratio"]
                )
                gear.CreateAttribute(
                    "physics:excludeFromArticulation", Sdf.ValueTypeNames.Bool
                ).Set(True)
                gear.SetCustomDataByKey("robothousegen:physical_coupling", True)
        # Every native fixed base needs rebasing, including ordinary cupboards
        # without an explicitly configured gear/mimic coupling.
        if entity_id not in static_entities:
            aligned_fixed_joints = _align_world_fixed_joints(
                stage, canonical_prim, Gf, UsdGeom
            )
            canonical_prim.SetCustomDataByKey(
                "robothousegen:aligned_world_fixed_joints", aligned_fixed_joints
            )
        bindings[entity_id] = {
            "asset_id": str(candidate["asset_id"]),
            "canonical_usd": str(packaged_canonical.resolve()),
            "source_canonical_usd": str(canonical.resolve()),
            "prim_path": str(child_path),
            "ground_alignment_m": str(ground_alignment_m),
        }
        native_joints = [prim for prim in Usd.PrimRange(canonical_prim)
                         if prim.IsA(UsdPhysics.RevoluteJoint) or prim.IsA(UsdPhysics.PrismaticJoint)]
        bindings[entity_id]['native_movable_joint_count'] = str(len(native_joints))
        bindings[entity_id]['native_joint_paths'] = json.dumps([str(p.GetPath()) for p in native_joints])
        if entity_id not in static_entities:
            bindings[entity_id]['aligned_world_fixed_joints'] = str(aligned_fixed_joints)
        if entity_id in coupling_specs:
            bindings[entity_id]["couplings"] = str(len(coupling_specs[entity_id]))
            bindings[entity_id]["coupling_implementations"] = ",".join(
                coupling["implementation"] for coupling in coupling_specs[entity_id]
            )
            bindings[entity_id]["aligned_world_fixed_joints"] = str(
                aligned_fixed_joints
            )
        if scale is not None:
            bindings[entity_id]["canonical_scale"] = ",".join(
                f"{item:g}" for item in scale
            )
        if yaw is not None:
            bindings[entity_id]["canonical_yaw_deg"] = f"{yaw:g}"
        if rotation is not None:
            bindings[entity_id]["canonical_rotation_deg"] = ",".join(
                f"{item:g}" for item in rotation
            )
        if entity_id in ground_alignment_overrides:
            bindings[entity_id]["canonical_ground_alignment_override_m"] = (
                f"{ground_alignment_m:g}"
            )
        if hidden_paths:
            bindings[entity_id]["hidden_canonical_prim_paths"] = json.dumps(hidden_paths)
        if material_path:
            bindings[entity_id]["canonical_material_override"] = material_path
        if descendant_material_paths:
            bindings[entity_id]["canonical_descendant_material_overrides"] = json.dumps(
                descendant_material_paths
            )
        if entity_id in static_entities:
            bindings[entity_id]["physics_mode"] = "STATIC"
    stage.GetRootLayer().Save()
    return bindings
