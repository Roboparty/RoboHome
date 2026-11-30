"""Bounded static contact readback for imported, derived floor-cover supports.

This is geometric placement reconciliation, not physics. No negative gap is
accepted. Source meshes, materials and rigid dimensions are never rewritten.
The independent saved-scene contact and solid-collision gates remain required.
"""
import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import struct
import sys

import numpy as np

if __package__:
    from .source_support import explicit_wall_mount
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from source_support import explicit_wall_mount


CONTACT_TOLERANCE_M = 1e-5
# Repair (never acceptance) floor. A rug mesh is not exactly planar, so the measured crossing of a
# furniture bottom can exceed a few float32 ULPs. The repair still lifts the subtree until every
# gap is non-negative, and the lift plus the unchanged contact tolerance check stay in force.
REPAIR_BUDGET_FLOOR_M = 5e-6
LEGACY_BUDGET_BASIS = 'both_world_z_extents_and_translation_float32_ulps'
FLOOR_BUDGET_BASIS = 'both_world_z_extents_and_translation_float32_ulps_with_repair_floor'
_BOTTOM_BAND_M = 1e-7


def mesh_identity(obj):
    digest = hashlib.sha256()
    for vertex in obj.data.vertices:
        digest.update(struct.pack('3f', *vertex.co))
    for polygon in obj.data.polygons:
        digest.update(struct.pack('II', len(polygon.vertices), polygon.material_index))
        digest.update(struct.pack('%dI' % len(polygon.vertices), *polygon.vertices))
    return dict(local_mesh_sha256=digest.hexdigest(),
                material_bindings=[s.material.name if s.material else None for s in obj.material_slots])


def float32_step(value):
    value = abs(float(value))
    if not math.isfinite(value):
        raise ValueError('Nonfinite precision scale')
    return max(2. ** -149, 2. ** (math.frexp(value)[1] - 24)) if value else 2. ** -149


def contact_precision_budget(child_vertical_scale, parent_vertical_scale, contact_height, floor_m=0.):
    """Account for both float32 world surfaces and the applied Z translation.

    Four ULPs bound each surface's multiply/add world-coordinate evaluation.
    These are repair limits, never tolerances for accepting a negative gap.
    """
    values = (child_vertical_scale, parent_vertical_scale, abs(contact_height))
    if any(not math.isfinite(v) or v < 0 for v in values):
        raise ValueError('Invalid world contact precision scale')
    budget = (4 * float32_step(child_vertical_scale)
              + 4 * float32_step(parent_vertical_scale) + float32_step(contact_height))
    if budget > CONTACT_TOLERANCE_M:
        raise ValueError('World contact precision budget cannot resolve contact tolerance')
    if not math.isfinite(floor_m) or not 0. <= floor_m <= CONTACT_TOLERANCE_M:
        raise ValueError('Invalid repair budget floor')
    return max(budget, floor_m)


class FloorCoverReconciliationError(ValueError):
    """A support child of a derived rug could not be reconciled; carries the measured evidence."""

    SCHEMA = 'rhg.floor-cover-reconciliation-failure.v1'

    def __init__(self, message, *, entity, parent, gaps_m, repair_budget_m, vertical_scale_m, contact_height_m):
        super().__init__(message)

        def finite(value):
            return float(value) if value is not None and math.isfinite(value) else None
        gaps = [finite(g) for g in (gaps_m or [])]
        known = [g for g in gaps if g is not None]
        self.record = dict(schema=self.SCHEMA, message=message, entity_id=entity, parent_entity_id=parent,
                           contact_count=len(gaps), gap_min_m=min(known) if known else None,
                           gap_max_m=max(known) if known else None, repair_budget_m=finite(repair_budget_m),
                           vertical_scale_m=finite(vertical_scale_m), contact_height_m=finite(contact_height_m),
                           contact_tolerance_m=CONTACT_TOLERANCE_M)


def _reconciliation_step(gaps, vertical_scale, contact_height, budget, entity, parent):
    try:
        return correction_step(gaps, vertical_scale, contact_height, repair_budget_m=budget)
    except FloorCoverReconciliationError:
        raise
    except ValueError as error:
        raise FloorCoverReconciliationError(str(error), entity=entity, parent=parent, gaps_m=gaps,
                                            repair_budget_m=budget, vertical_scale_m=vertical_scale,
                                            contact_height_m=contact_height) from error


def correction_step(gaps, vertical_scale, contact_height=0., *, repair_budget_m=None):
    if not gaps or any(g is None or not math.isfinite(g) for g in gaps):
        raise ValueError('Actual support contact missing or nonfinite')
    low, high = min(gaps), max(gaps)
    if high > CONTACT_TOLERANCE_M:
        raise ValueError('Actual support gap exceeds unchanged contact tolerance')
    if low >= 0.:
        return 0.
    # One contact-height ULP makes the correction representable at the saved
    # contact plane. Four full-height ULPs bound the *repair*, not acceptance.
    delta = -low + float32_step(contact_height)
    budget = 4 * float32_step(vertical_scale) if repair_budget_m is None else repair_budget_m
    if not math.isfinite(budget) or not 0 < budget <= CONTACT_TOLERANCE_M or delta > budget:
        raise ValueError('Actual penetration exceeds float32 precision budget')
    if high + delta > CONTACT_TOLERANCE_M:
        raise ValueError('No upward correction fits unchanged contact tolerance')
    return delta


def _objects(bpy, measurement):
    names = measurement.get('mesh_object_names', [])
    if not names or len(set(names)) != len(names):
        raise ValueError('Missing or ambiguous actual support meshes')
    objects = [bpy.data.objects.get(name) for name in names]
    if any(obj is None or obj.type != 'MESH' for obj in objects):
        raise ValueError('Actual support mesh missing')
    if any(obj.modifiers or obj.constraints or obj.animation_data for obj in objects):
        raise ValueError('Unsupported evaluated or animated support mesh')
    return objects


def saved_meshes(bpy, measurement):
    """Read actual float32 world coordinates as float64 for plane arithmetic."""
    meshes = []
    for obj in _objects(bpy, measurement):
        obj.data.calc_loop_triangles()
        vertices = np.asarray([tuple(obj.matrix_world @ v.co) for v in obj.data.vertices], dtype=np.float64)
        faces = np.asarray([tuple(t.vertices) for t in obj.data.loop_triangles], dtype=np.int64)
        if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(faces)
                or not np.isfinite(vertices).all()):
            raise ValueError('Actual support mesh is empty or nonfinite')
        meshes.append(dict(name=obj.name, vertices=vertices, triangles=faces))
    return meshes


def measure_contact(bpy, child, parent):
    """Downward rays at actual extreme vertices and bottom-face centroids.

    Float64 barycentric interpolation avoids BVH's float32 hit-height rounding.
    The lateral arithmetic guard is only 32 double epsilons in barycentric
    coordinates; it never modifies a signed gap. Holes and ray misses fail.
    Scope matches sampled contact, not a proof of full surface separation.
    """
    sources, targets = saved_meshes(bpy, child), saved_meshes(bpy, parent)
    points = np.concatenate([m['vertices'] for m in sources])
    low = float(points[:, 2].min())
    samples = [points[np.abs(points[:, 2] - low) <= _BOTTOM_BAND_M]]
    for mesh in sources:
        triangles = mesh['vertices'][mesh['triangles']]
        selected = np.max(np.abs(triangles[:, :, 2] - low), axis=1) <= _BOTTOM_BAND_M
        samples.append(triangles[selected].mean(axis=1))
    samples = np.unique(np.concatenate(samples), axis=0)
    triangles = np.concatenate([m['vertices'][m['triangles']] for m in targets])
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    triangles = triangles[normal[:, 2] > .5 * np.linalg.norm(normal, axis=1)]
    if not len(triangles) or len(triangles) > 50000:
        raise ValueError('Unsupported or missing upward support triangles')
    a = triangles[:, 0]
    u, v = triangles[:, 1] - a, triangles[:, 2] - a
    denominator = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    gaps = []
    epsilon = 32 * np.finfo(np.float64).eps
    for point in samples:
        xy = point[:2] - a[:, :2]
        s = (xy[:, 0] * v[:, 1] - xy[:, 1] * v[:, 0]) / denominator
        t = (u[:, 0] * xy[:, 1] - u[:, 1] * xy[:, 0]) / denominator
        inside = (s >= -epsilon) & (t >= -epsilon) & (s + t <= 1. + epsilon)
        height = a[:, 2] + s * u[:, 2] + t * v[:, 2]
        gaps.append(float(point[2] - height[inside].max()) if inside.any() else None)
    return dict(gaps_m=gaps, sample_count=len(gaps),
                passed=bool(gaps) and all(g is not None and 0. <= g <= CONTACT_TOLERANCE_M for g in gaps),
                accepted_gap_range_m=[0., CONTACT_TOLERANCE_M],
                method='actual_world_triangles_float64_vertical_barycentric_readback',
                evidence_scope='sampled_surface_contact_only', physical_qualified=False)


def reconcile_floor_cover_supports(bpy, entities, measurements):
    """Repair only sub-ULP-scale crossings of declared derived rug supports.

    Call after native mesh imports and before feedback/support auditing. All
    imported mesh objects in the declared support subtree move by the same
    world Z translation. Blender parenting/constraints/animation are rejected;
    source articulation is not reinterpreted as a support hierarchy. On any
    failure every changed matrix is restored and metadata remains untouched.
    Saved/reopened independent strict contact and collision remain mandatory.
    """
    rows = {row['entity_id']: row for row in entities}
    measured = {row['entity_id']: row for row in measurements}
    if len(rows) != len(entities) or len(measured) != len(measurements):
        raise ValueError('Ambiguous support entity inventory')
    parents = {}
    for entity, row in rows.items():
        declarations = [row[k] for k in ('support_entity_id', 'supported_by_entity_id', 'parent_entity_id')
                        if row.get(k) is not None]
        if (any(not isinstance(p, str) or p not in rows for p in declarations)
                or len(set(declarations)) > 1):
            raise ValueError('Missing or conflicting support parent: ' + entity)
        parents[entity] = declarations[0] if declarations else None
    candidates = []
    for row in entities:
        relation = row.get('derived_support_relation') or {}
        if relation.get('source') != 'actual_floor_cover_mesh_and_furniture_bottom_contacts':
            continue
        parent = parents[row['entity_id']]
        if (parent not in rows or rows[parent].get('role') not in ('rug', 'carpet')
                or relation.get('added_support_parent_entity_id') != parent):
            raise ValueError('Unsupported or unbound floor-cover support relation')
        candidates.append(row['entity_id'])
    report = dict(schema='finite_precision_support_reconciliation.v1', corrections=[],
                  contact_tolerance_m=CONTACT_TOLERANCE_M,
                  repair_budget_basis=FLOOR_BUDGET_BASIS,
                  physical_qualified=False, saved_scene_verification_required=True)
    if not candidates:
        return report
    depths = {}

    def depth(entity, visiting):
        if entity in visiting:
            raise ValueError('Declared support cycle')
        if entity in depths:
            return depths[entity]
        parent = parents[entity]
        result = 1 + depth(parent, visiting | {entity}) if parent in rows else 0
        depths[entity] = result
        return result

    for entity in rows:
        depth(entity, set())
    snapshots, movements = {}, {}
    try:
        for entity in sorted(candidates, key=lambda e: (depths[e], e)):
            parent = parents[entity]
            if entity not in measured or parent not in measured:
                raise ValueError('Actual support measurement missing')
            bpy.context.view_layer.update()
            before = measure_contact(bpy, measured[entity], measured[parent])
            meshes = saved_meshes(bpy, measured[entity])
            points = np.concatenate([m['vertices'] for m in meshes])
            scale = float(np.abs(points[:, 2]).max())
            contact_height = float(points[:, 2].min())
            parent_points = np.concatenate([m['vertices'] for m in saved_meshes(bpy, measured[parent])])
            budget = contact_precision_budget(scale, float(np.abs(parent_points[:, 2]).max()), contact_height,
                                              floor_m=REPAIR_BUDGET_FLOOR_M)
            delta = _reconciliation_step(before['gaps_m'], scale, contact_height, budget, entity, parent)
            if not delta:
                continue
            subtree = {entity}
            for child in sorted(rows, key=lambda e: depths[e]):
                if parents[child] in subtree:
                    subtree.add(child)
            objects = []
            for child in sorted(subtree):
                row = rows[child]
                if (explicit_wall_mount(row) or row.get('support_mode') in ('wall', 'wall_fixed', 'inset_sink')
                        or row.get('support_type') in ('wall', 'inset', 'suspended', 'multi_support')
                        or row.get('mount_on_entity_id') or row.get('source_articulation')):
                    raise ValueError('Unsupported fixed or articulated support descendant')
                if child not in measured:
                    raise ValueError('Actual support descendant measurement missing')
                child_objects = _objects(bpy, measured[child])
                if any(obj.parent is not None for obj in child_objects):
                    raise ValueError('Unsupported Blender parent on support descendant')
                objects.extend(child_objects)
            if len({obj.name for obj in objects}) != len(objects):
                raise ValueError('Shared object in declared support subtree')
            if len({float(obj.matrix_world[2][3]) for obj in objects}) != 1:
                raise ValueError('Unsupported unequal subtree translation quantization')
            originals = {obj.name: obj.matrix_world.copy() for obj in objects}
            identities = {obj.name: mesh_identity(obj) for obj in objects}
            snapshots.update({name: matrix for name, matrix in originals.items() if name not in snapshots})
            total, realized = 0., 0.
            after = before
            for _ in range(4):
                total += delta
                if total > budget:
                    raise ValueError('Correction cannot converge within float32 precision budget')
                for obj in objects:
                    matrix = originals[obj.name].copy()
                    matrix[2][3] += total
                    obj.matrix_world = matrix
                bpy.context.view_layer.update()
                shifts = {float(obj.matrix_world[2][3] - originals[obj.name][2][3]) for obj in objects}
                if len(shifts) != 1:
                    raise ValueError('Support subtree did not receive identical Z translation')
                realized = shifts.pop()
                if not 0. < realized <= budget:
                    raise ValueError('Realized translation exceeds float32 precision budget')
                after = measure_contact(bpy, measured[entity], measured[parent])
                if after['passed']:
                    break
                delta = _reconciliation_step(after['gaps_m'], scale, contact_height, budget, entity, parent)
            if not after['passed']:
                raise ValueError('Actual support reconciliation failed to converge')
            for child in subtree:
                movements[child] = movements.get(child, 0.) + realized
            report['corrections'].append(dict(entity_id=entity, parent_entity_id=parent,
                moved_entity_ids=sorted(subtree), before=before, after=after,
                before_world_bbox_m=[points.min(axis=0).tolist(), points.max(axis=0).tolist()],
                before_parent_world_bbox_m=[parent_points.min(axis=0).tolist(), parent_points.max(axis=0).tolist()],
                object_readbacks={obj.name: dict(entity_id=obj.get('entity_id'),
                    before_matrix=[list(row) for row in originals[obj.name]],
                    after_matrix=[list(row) for row in obj.matrix_world], **identities[obj.name]) for obj in objects},
                applied_world_z_translation_m=realized, repair_budget_m=budget,
                mesh_local_coordinates_modified=False, native_dimensions_modified=False,
                independent_saved_collision_check_required=True))
        # Prepare every metadata update before committing any, so errors above
        # cannot leave a partially translated support graph or stale bounds.
        updates = []
        for entity, delta in movements.items():
            item, measurement = rows[entity], measured[entity]
            meshes = saved_meshes(bpy, measurement)
            points = np.concatenate([m['vertices'] for m in meshes])
            low, high = points.min(axis=0).tolist(), points.max(axis=0).tolist()
            receipt = dict(applied_world_z_translation_m=delta,
                original_base_z_m=item['base_z_m'],
                basis='actual_imported_mesh_contact_precision_reconciliation',
                physical_qualified=False)
            base = float(item['base_z_m']) + delta
            fields = dict(base_z_m=base, world_bbox_m=[low, high], support_reconciliation=receipt)
            selected = item.get('selected_support_surface')
            parent_delta = movements.get(parents[entity], 0.)
            if selected and parent_delta and 'surface_z_world_m' in selected:
                selected = copy.deepcopy(selected)
                selected['surface_z_world_m'] += parent_delta
                fields['selected_support_surface'] = selected
            update = dict(fields, world_min_z_m=low[2], world_max_z_m=high[2],
                          support_contact_error_m=abs(low[2] - base))
            if 'support_plane_world_z_m' in measurement:
                if __package__:
                    from .asset_import import upward_planes
                else:
                    from asset_import import upward_planes
                planes = upward_planes(_objects(bpy, measurement))
                if not planes:
                    raise ValueError('Actual translated support plane missing')
                expected = measurement['support_plane_world_z_m'] + delta
                actual = min(planes, key=lambda plane: abs(plane['height_m'] - expected))
                if abs(actual['height_m'] - expected) > 4 * float32_step(max(abs(low[2]), abs(high[2]))):
                    raise ValueError('Actual translated support plane exceeds precision budget')
                update['support_plane_world_z_m'] = actual['height_m']
                update['support_plane_evidence'] = actual
            updates.append((item, fields, measurement, update))
    except Exception:
        for name, matrix in snapshots.items():
            bpy.data.objects[name].matrix_world = matrix
        bpy.context.view_layer.update()
        raise
    for item, fields, measurement, update in updates:
        item.update(fields)
        measurement.update(update)
    return report


def seal_artifacts(scene):
    """Bind final durable bytes externally, avoiding any self-referential hash."""
    if __package__:
        from .stage_checkpoint import HashMemo, atomic_json, fingerprint
    else:
        from stage_checkpoint import HashMemo, atomic_json, fingerprint
    scene = Path(scene)
    report = json.loads((scene/'support_reconciliation.json').read_text())
    memo = HashMemo()
    names = ['support_reconciliation.json', 'support_reconciliation_input.json',
             'composition_manifest.runtime.json', 'SceneManifest.v16.json',
             'asset_binding_report.json', 'real_asset_import_audit.json', 'blender_report.json']
    manifest = json.loads((scene/'composition_manifest.runtime.json').read_text())
    spec_path = scene/'metric_layout_spec.json'
    frozen_hash = None
    if spec_path.is_file():
        spec = json.loads(spec_path.read_text())
        receipt = json.loads((scene/'metric_freeze_receipt.json').read_text())
        frozen_hash = fingerprint(spec)
        if frozen_hash != receipt['metric_layout_sha256']:
            raise ValueError('Original frozen metric hash changed')
        names += ['metric_layout_spec.json', 'metric_freeze_receipt.json', 'assembly_numeric_source.json']
    elif report['corrections']:
        raise ValueError('Derived contact correction requires original frozen metric layout')
    blend = scene/(manifest['scene_id']+'.blend')
    seal = dict(schema='rhg.support_reconciliation_seal.v1',
        metric_layout_sha256=frozen_hash, scene_sha256=memo.digest(blend),
        files={name:memo.digest(scene/name) for name in names},
        producer_code={name:memo.digest(Path(__file__).with_name(name)) for name in
            ('support_reconciliation.py', 'blender_replace_render.py', 'metric_layout_freeze.py')},
        acceptance_scope='bound_static_derivation_only', physical_qualified=False)
    atomic_json(scene/'support_reconciliation_seal.json', seal)
    return seal


def verify_object_inventory(bpy,measured,correction):
    """Every mesh of the moved support subtree must have its own pose proof."""
    closure=set(correction['moved_entity_ids'])
    actual={obj.name for obj in bpy.context.scene.objects
            if obj.type=='MESH' and obj.get('entity_id') in closure}
    declared={name for identifier in closure for name in measured[identifier]['mesh_object_names']}
    proofs=correction['object_readbacks']
    if set(proofs)!=actual or declared!=actual or any(
            bpy.data.objects[name].get('entity_id')!=proof['entity_id'] for name,proof in proofs.items()):
        raise ValueError('derived_actual_object_inventory')


def verify_reopened_derivation(scene):
    """Fresh Blender readback plus reimport of each changed native source.

    Expected meshes are imported in memory from the immutable frozen pose;
    neither the delivered blend nor any original asset is saved or modified.
    """
    import bpy
    from mathutils import Matrix
    from asset_import import correct_verified_reflection_winding
    from stage_checkpoint import HashMemo
    scene = Path(scene)
    spec = json.loads((scene/'metric_layout_spec.json').read_text())
    frozen = {r['entity_id']:r for r in spec['entities']}
    report = json.loads((scene/'support_reconciliation.json').read_text())
    manifest = json.loads((scene/'composition_manifest.runtime.json').read_text())
    measurements = json.loads((scene/'real_asset_import_audit.json').read_text())['measurements']
    measured = {r['entity_id']:r for r in measurements}
    current = {r['entity_id']:r for r in manifest['entities']}
    external = {r['entity_id']:r for r in json.loads((scene/'SceneManifest.v16.json').read_text())['entities']}
    binding = json.loads((scene/'asset_binding_report.json').read_text())['actual_geometry']
    blend = scene/(manifest['scene_id']+'.blend')
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False)
    bpy.context.view_layer.update()
    for correction in report['corrections']:
        verify_object_inventory(bpy,measured,correction)
    original_names = set(bpy.data.objects.keys())
    expected_ids = {e for c in report['corrections'] for e in c['moved_entity_ids']}
    expected_ids.update(c['parent_entity_id'] for c in report['corrections'])
    moved_ids = {e for c in report['corrections'] for e in c['moved_entity_ids']}
    for identifier in moved_ids:
        points = np.concatenate([m['vertices'] for m in saved_meshes(bpy, measured[identifier])])
        bounds = [points.min(axis=0).tolist(), points.max(axis=0).tolist()]
        for row in (current[identifier], external[identifier], measured[identifier], binding[identifier]):
            if row.get('world_bbox_m') != bounds or row.get('base_z_m') != current[identifier]['base_z_m']:
                raise ValueError('Actual saved pose metadata stale: '+identifier)
        if (measured[identifier].get('world_min_z_m') != bounds[0][2]
                or measured[identifier].get('world_max_z_m') != bounds[1][2]):
            raise ValueError('Actual saved vertical bounds stale: '+identifier)
    compositor_path = Path(__file__).parent.parent/'base/blender_compose_asset_first_scene.py'
    loader = importlib.util.spec_from_file_location('derived_native_source_readback', compositor_path)
    compositor = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(compositor)
    records = []
    for entity in sorted(expected_ids):
        item = dict(frozen[entity], entity_id='reconciliation_expected_'+entity)
        imported = compositor._import_entity(item)
        expected = [bpy.data.objects[n] for n in imported['mesh_object_names']]
        correct_verified_reflection_winding(item, expected)
        actual = _objects(bpy, measured[entity])
        if sorted(mesh_identity(o)['local_mesh_sha256'] for o in expected) != sorted(
                mesh_identity(o)['local_mesh_sha256'] for o in actual):
            raise ValueError('Actual local mesh differs from frozen native source: '+entity)
        if any(o.name not in original_names for o in actual):
            raise ValueError('Missing original delivered mesh')
        records.append(dict(entity_id=entity, native_source_geometry_verified=True))
    # Undo the recorded transforms for measurement only. Every expected input
    # transform must be the native importer's identity transform, never supplied
    # by a receipt author to manufacture a different before pose.
    originals = {name:bpy.data.objects[name].matrix_world.copy() for name in original_names}
    for correction in reversed(report['corrections']):
        for name, proof in correction['object_readbacks'].items():
            obj = bpy.data.objects.get(name)
            if obj is None or obj.get('entity_id') != proof['entity_id'] or mesh_identity(obj) != {
                    k:proof[k] for k in ('local_mesh_sha256','material_bindings')}:
                raise ValueError('Actual saved mesh identity differs from receipt')
            if [list(row) for row in obj.matrix_world] != proof['after_matrix']:
                raise ValueError('Actual saved matrix differs from claimed delta')
            obj.matrix_world = Matrix(proof['before_matrix'])
    if any(bpy.data.objects[n].matrix_world != Matrix.Identity(4)
           for n in original_names if bpy.data.objects[n].get('entity_id') in expected_ids):
        raise ValueError('Before matrix differs from frozen native importer pose')
    bpy.context.view_layer.update()
    readbacks = []
    for correction in report['corrections']:
        child, parent = measured[correction['entity_id']], measured[correction['parent_entity_id']]
        before = measure_contact(bpy, child, parent)
        points = np.concatenate([m['vertices'] for m in saved_meshes(bpy, child)])
        if correction['before_world_bbox_m'] != [points.min(axis=0).tolist(),points.max(axis=0).tolist()]:
            raise ValueError('Actual before bounds differ from receipt')
        parent_points = np.concatenate([m['vertices'] for m in saved_meshes(bpy, parent)])
        if report.get('repair_budget_basis') in (LEGACY_BUDGET_BASIS, FLOOR_BUDGET_BASIS):
            if correction.get('before_parent_world_bbox_m') != [parent_points.min(axis=0).tolist(), parent_points.max(axis=0).tolist()]:
                raise ValueError('Actual parent bounds differ from precision receipt')
            budget = contact_precision_budget(float(np.abs(points[:,2]).max()),
                float(np.abs(parent_points[:,2]).max()), float(points[:,2].min()),
                floor_m=REPAIR_BUDGET_FLOOR_M if report.get('repair_budget_basis') == FLOOR_BUDGET_BASIS else 0.)
        else:
            budget = 4 * float32_step(float(np.abs(points[:,2]).max()))
        if correction['repair_budget_m'] != budget:
            raise ValueError('Actual precision budget differs from receipt')
        readbacks.append(dict(entity_id=child['entity_id'], before=before, actual_repair_budget_m=budget))
    for name, matrix in originals.items():
        bpy.data.objects[name].matrix_world = matrix
    bpy.context.view_layer.update()
    for correction, readback in zip(report['corrections'], readbacks):
        after = measure_contact(bpy, measured[correction['entity_id']], measured[correction['parent_entity_id']])
        if after != correction['after'] or readback['before'] != correction['before']:
            raise ValueError('Actual reopened contact differs from receipt')
        delta = correction['applied_world_z_translation_m']
        if not 0. < delta <= readback['actual_repair_budget_m'] or not after['passed']:
            raise ValueError('Actual precision budget or contact failed')
        readback['after'] = after
    return dict(passed=True, scene_sha256=HashMemo().digest(blend),
        source='fresh_readonly_blender_native_source_reimport_and_saved_mesh_readback',
        native_sources=records, corrections=readbacks, physical_qualified=False)


if __name__ == '__main__':
    try:
        from stage_checkpoint import atomic_json
        arguments = sys.argv[sys.argv.index('--')+1:]
        scene = Path(arguments[0])
        result = verify_reopened_derivation(scene)
        atomic_json(scene/'support_reconciliation_reopen.json', result)
    except Exception as error:
        if 'scene' in globals():
            atomic_json(scene/'support_reconciliation_reopen.json',
                        dict(passed=False, error=str(error), physical_qualified=False))
        raise
