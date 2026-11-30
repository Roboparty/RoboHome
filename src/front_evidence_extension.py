"""Native source views followed by explicit, source-bound front review publication.

Rendering only creates REVIEW-PENDING evidence. This module never prepares an
asset, changes an admission flag, or infers an axis from an old annotation.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

FRAME = 'labelled_canonical_camera_frame'
VIEWS = (('+X', (1, 0, .4), '+Y'), ('+Y', (0, 1, .4), '-X'),
         ('-X', (-1, 0, .4), '-Y'), ('-Y', (0, -1, .4), '+X'))


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _read(path):
    return json.loads(Path(path).read_text())


def _write(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


def _ref(path):
    return {'uri': str(Path(path).resolve()), 'sha256': sha256(path)}


def _verify(ref):
    path = Path(ref['uri'])
    if sha256(path) != ref['sha256']:
        raise ValueError('Evidence bytes changed: ' + str(path))
    return path


def _root(path):
    path = Path(path).resolve()
    if path.name != 'front_probe':
        raise ValueError('Output root must be the version workspace front_probe directory')
    return path


def _inside(path, root):
    path = Path(path).resolve()
    if not path.is_relative_to(root):
        raise ValueError('Output/evidence path escapes front_probe: ' + str(path))
    return path


def _identity(row):
    identity = row['identity']
    for name in ('source', 'runtime'):
        _verify(identity[name]['value'])
    for ref in identity['dependencies']['value']:
        _verify(ref)
    transform = identity['canonical_transform']['value']
    matrix = transform['matrix_row_major']
    if (len(matrix) != 16 or any(type(x) not in (int, float) or not math.isfinite(x) for x in matrix)
            or (transform.get('units'), transform.get('up_axis'), transform.get('handedness')) != ('m', 'Z', 'right')):
        raise ValueError('Unsupported canonical matrix/unit/axis contract')
    if row['processing']['pool_status'] != 'prepared':
        raise ValueError('Parent source record is not prepared; front review cannot qualify it')
    return identity


def prepare_front_evidence(selection, native_source, blender, output_root, *, timeout_s=180, resolution=512):
    """Render 1..4 original source-release rows; return a pending report handle.

    selection: JSON path or dict with parent_delivery, parent_delivery_sha256,
    records (unmodified parent rows), and optional parent_release_set path.
    A child Blender process per source bounds importer failures and render time.
    """
    if type(timeout_s) not in (int, float) or not math.isfinite(timeout_s) or not 1 <= timeout_s <= 600:
        raise ValueError('timeout_s must be in 1..600')
    if type(resolution) is not int or not 128 <= resolution <= 1024:
        raise ValueError('resolution must be in 128..1024')
    selection = _read(selection) if not isinstance(selection, dict) else copy.deepcopy(selection)
    rows = selection['records']
    if not 1 <= len(rows) <= 4 or len({r['record_id'] for r in rows}) != len(rows):
        raise ValueError('Select 1..4 unique source records')
    root = _root(output_root)
    root.mkdir(parents=True, exist_ok=True)
    parent = {'uri': selection['parent_delivery'], 'sha256': selection['parent_delivery_sha256']}
    delivery = _read(_verify(parent))
    artifact = delivery['artifacts']['records.jsonl']
    _verify(artifact)
    desired = {r['record_id']: r for r in rows}
    found = set()
    with Path(artifact['uri']).open() as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row['record_id'] in desired:
                if row != desired[row['record_id']] or row['record_id'] in found:
                    raise ValueError('Selected record differs from published parent')
                found.add(row['record_id'])
    if found != set(desired):
        raise ValueError('Selected record absent from published parent')
    batch = root / ('views_' + str(time.time_ns()))
    batch.mkdir()
    report_path = batch / 'report.json'
    report = dict(schema='rhg.front_review_pending.v1', status='REVIEW-PENDING',
        output_root=str(root), parent_delivery=parent, parent_records=artifact,
        native_source=str(Path(native_source).resolve()), entries=[],
        qualification='source_material_views_only_not_geometry_support_collision_or_front_approval',
        axis_mapping=[{'camera_from': axis, 'offset_in_canonical_frame': list(offset),
                       'image_right': right, 'image_up': '+Z projected',
                       'interpretation': 'An access face pointing toward this camera has front ' + axis}
                      for axis, offset, right in VIEWS])
    if selection.get('parent_release_set'):
        report['parent_release_set'] = _ref(selection['parent_release_set'])
    _write(report_path, report)
    for row in rows:
        entry_dir = batch / hashlib.sha256(row['record_id'].encode()).hexdigest()[:16]
        entry_dir.mkdir()
        original = entry_dir / 'record.json'
        _write(original, row)
        entry = dict(record_id=row['record_id'], asset_id=row['asset_id'], status='RENDER-BLOCKED',
                     identity=copy.deepcopy(row['identity']), original_record=_ref(original), views=[])
        report['entries'].append(entry)
        try:
            _identity(row)
            job = entry_dir / 'job.json'
            _write(job, dict(record=str(original), native_source=report['native_source'],
                             output_dir=str(entry_dir), resolution=resolution))
            environment = dict(os.environ)
            # Every mutable runtime/cache path stays in the explicit v29 staging root.
            temp = root / 'tmp'
            temp.mkdir(exist_ok=True)
            environment.update(PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(temp),
                CUDA_CACHE_PATH=str(temp), XDG_CACHE_HOME=str(temp), BLENDER_USER_CONFIG=str(temp),
                RHG_RUNTIME_ROOT=str(temp), RHG_TMP_ROOT=str(temp), RHG_CANDIDATE_CACHE_DIR=str(temp),
                RHG_MDL_BAKE_CACHE=str(temp), RHG_MATERIAL_PHASE='scene_load_only',
                RHG_OUT_ROOT=str(entry_dir), RHG_TEXTURE_DERIVATIVE_ROOT=str(temp))
            command = [str(blender), '--factory-startup', '--background', '--threads', '4',
                '--python-exit-code', '1', '--python', str(Path(__file__).resolve()),
                '--', '--blender-entry', str(job)]
            with (entry_dir / 'render.log').open('w') as log:
                result = subprocess.run(command, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, timeout=timeout_s)
            if result.returncode:
                raise ValueError('Native source render exit ' + str(result.returncode))
            rendered = _read(entry_dir / 'render.json')
            _identity(row)
            if rendered['identity'] != row['identity']:
                raise ValueError('Rendered identity changed')
            entry.update(rendered, status='REVIEW-PENDING')
            entry['render_report'] = _ref(entry_dir / 'render.json')
            entry['contact_sheet'] = _ref(_contact_sheet(entry_dir, rendered['views'], row['asset_id']))
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            entry['error'] = type(exc).__name__ + ': ' + str(exc)
        report['status'] = 'REVIEW-PENDING' if all(e['status'] == 'REVIEW-PENDING' for e in report['entries']) else 'RENDER-BLOCKED'
        _write(report_path, report)
    return dict(report=str(report_path), report_sha256=sha256(report_path), status=report['status'],
                contact_sheets=[e['contact_sheet']['uri'] for e in report['entries'] if 'contact_sheet' in e])


def _contact_sheet(directory, views, asset_id):
    from PIL import Image, ImageDraw
    sheet = Image.new('RGB', (1024, 1120), 'white')
    draw = ImageDraw.Draw(sheet)
    draw.text((12, 8), asset_id, fill='black')
    for index, view in enumerate(views):
        x, y = (index % 2) * 512, 40 + (index // 2) * 540
        with Image.open(view['uri']) as image:
            image = image.convert('RGB')
            image.thumbnail((500, 500))
            sheet.paste(image, (x + (512-image.width)//2, y+28))
        draw.text((x+12, y+6), 'Camera from ' + view['axis'] + '; screen right ' + view['image_right'], fill='black')
    path = directory / 'contact_sheet.png'
    sheet.save(path)
    return path


def combine_pending_reports(reports, output_root):
    """Combine at most four authenticated entries sharing the exact parent branch.

    Existing renders are reused verbatim. This issues a new pending report hash,
    never carries forward an approval, and never publishes overlapping siblings.
    """
    root = _root(output_root)
    if not 1 <= len(reports) <= 4:
        raise ValueError('Combine 1..4 pending reports')
    combined = None
    identities = set()
    verified = set()
    for item in reports:
        path = _inside(item['report'] if isinstance(item, dict) else item, root)
        data = _read(path)
        if data.get('schema') != 'rhg.front_review_pending.v1' or data.get('status') != 'REVIEW-PENDING':
            raise ValueError('Cannot combine blocked or reviewed source reports')
        if combined is None:
            combined = copy.deepcopy(data)
            combined.update(entries=[], source_reports=[])
        for key in ('parent_delivery', 'parent_records', 'parent_release_set', 'native_source', 'axis_mapping'):
            if data.get(key) != combined.get(key):
                raise ValueError('Pending reports belong to different parent branches or camera contracts')
        for key in ('parent_delivery', 'parent_records', 'parent_release_set'):
            if data.get(key):
                ref = data[key]
                marker = (ref['uri'], ref['sha256'])
                if marker not in verified:
                    _verify(ref)
                    verified.add(marker)
        for entry in data['entries']:
            if entry['record_id'] in identities or entry.get('status') != 'REVIEW-PENDING':
                raise ValueError('Duplicate or blocked source entry')
            if len(entry['views']) != 4 or {v['axis'] for v in entry['views']} != {'+X', '-X', '+Y', '-Y'}:
                raise ValueError('Four canonical source images required')
            for ref in [entry['original_record'], *entry['views'],
                        *[entry[k] for k in ('render_report', 'contact_sheet') if entry.get(k)]]:
                _inside(ref['uri'], root)
                _verify(ref)
            row = _read(entry['original_record']['uri'])
            _identity(row)
            if (row['record_id'], row['asset_id'], row['identity']) != (entry['record_id'], entry['asset_id'], entry['identity']):
                raise ValueError('Source render identity mismatch')
            identities.add(entry['record_id'])
            combined['entries'].append(copy.deepcopy(entry))
        combined['source_reports'].append(_ref(path))
    if not 1 <= len(combined['entries']) <= 4:
        raise ValueError('Combined source batch must contain 1..4 entries')
    directory = root / ('combined_' + str(time.time_ns()))
    directory.mkdir()
    path = directory / 'report.json'
    _write(path, combined)
    return dict(report=str(path), report_sha256=sha256(path), status='REVIEW-PENDING',
                contact_sheets=[e['contact_sheet']['uri'] for e in combined['entries'] if e.get('contact_sheet')])


def publish_review(report, reviewdict):
    """Publish a full replacement parent release after explicit independent review.

    report is a pending report path, or the handle returned by prepare_front_evidence.
    Never load the replacement alongside its parent: use returned release_set or
    replace the parent's delivery reference in the caller's release set.
    """
    path = Path(report['report'] if isinstance(report, dict) else report).resolve()
    if not isinstance(reviewdict, dict) or not reviewdict.get('reviewer') or reviewdict.get('report_sha256') != sha256(path):
        raise ValueError('Named reviewer and exact pending report SHA256 are required')
    data = _read(path)
    root = _root(data['output_root'])
    _inside(path, root)
    if data.get('schema') != 'rhg.front_review_pending.v1' or data.get('status') != 'REVIEW-PENDING':
        raise ValueError('Only complete REVIEW-PENDING reports can be reviewed')
    for ref in data.get('source_reports', []):
        _inside(ref['uri'], root)
        _verify(ref)
    delivery = _read(_verify(data['parent_delivery']))
    _verify(data['parent_records'])
    if delivery['artifacts']['records.jsonl'] != data['parent_records']:
        raise ValueError('Parent artifact reference changed')
    decisions = reviewdict.get('decisions', {})
    if set(decisions) != {e['record_id'] for e in data['entries']}:
        raise ValueError('Review decisions must cover exactly the rendered records')
    records = {}
    allowed = {'axis', 'confidence', 'status', 'rationale', 'reviewed_view_sha256'}
    for entry in data['entries']:
        decision = decisions[entry['record_id']]
        if not isinstance(decision, dict) or set(decision) - allowed:
            raise ValueError('Review cannot override source identities, processing or other attributes')
        confidence = decision.get('confidence')
        if (decision.get('axis') not in {'+X', '-X', '+Y', '-Y', 'radial', 'no_unique_front'}
                or type(confidence) not in (int, float) or not math.isfinite(confidence) or not .9 <= confidence <= 1
                or decision.get('status') not in {'inferred', 'verified', 'measured'}
                or not isinstance(decision.get('rationale'), str) or not decision['rationale'].strip()):
            raise ValueError('Review requires an axis, status, substantive rationale and confidence in .9..1')
        if entry.get('status') != 'REVIEW-PENDING' or len(entry['views']) != 4 or {v['axis'] for v in entry['views']} != {'+X', '-X', '+Y', '-Y'}:
            raise ValueError('Four completed labelled canonical views are required')
        if sorted(decision.get('reviewed_view_sha256', [])) != sorted(v['sha256'] for v in entry['views']):
            raise ValueError('Review must acknowledge exactly all four image hashes')
        for view in entry['views']:
            _verify(view)
            _inside(view['uri'], root)
        for key in ('render_report', 'contact_sheet'):
            if entry.get(key):
                _verify(entry[key])
                _inside(entry[key]['uri'], root)
        row = _read(_verify(entry['original_record']))
        _inside(entry['original_record']['uri'], root)
        _identity(row)
        if (row['record_id'], row['asset_id'], row['identity']) != (entry['record_id'], entry['asset_id'], entry['identity']):
            raise ValueError('Original source identity differs from render')
        records[row['record_id']] = row
    # Check membership and exact parent rows before creating any published artifact.
    found = set()
    with Path(data['parent_records']['uri']).open() as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            if row['record_id'] in records:
                if row != records[row['record_id']] or row['record_id'] in found:
                    raise ValueError('Reviewed record differs from published parent')
                found.add(row['record_id'])
    if found != set(records):
        raise ValueError('Reviewed source record absent from parent release')
    release_set = None
    if data.get('parent_release_set'):
        release_set = _read(_verify(data['parent_release_set']))
        matches = [r for r in release_set['releases'] if (r.get('sha256') or r.get('delivery_sha256')) == data['parent_delivery']['sha256']
                   and Path(r.get('delivery') or r.get('delivery_uri')).resolve() == Path(data['parent_delivery']['uri']).resolve()]
        if len(matches) != 1:
            raise ValueError('Parent release must occur exactly once in release set')
    publication = root / 'published' / ('review_' + str(time.time_ns()))
    publication.mkdir(parents=True)
    _write(publication / 'review.json', reviewdict)
    for entry in data['entries']:
        row = records[entry['record_id']]
        decision = decisions[row['record_id']]
        identity = row['identity']
        certificate = dict(schema='rhg.functional_front_evidence.v1', record_id=row['record_id'],
            asset_id=row['asset_id'], source_sha256=identity['source']['value']['sha256'],
            runtime_sha256=identity['runtime']['value']['sha256'],
            canonical_transform=identity['canonical_transform']['value']['matrix_row_major'],
            canonical_axis=decision['axis'], scene_yaw_already_applied=False, geometry_changed=False,
            review_status=decision['status'], reviewer=reviewdict['reviewer'], rationale=decision['rationale'],
            review=_ref(publication / 'review.json'), pending_report=_ref(path),
            views=entry['views'], previous_functional_front=copy.deepcopy(row['attributes']['functional_front']),
            scope='static_visual_access_face_not_articulation_clearance_or_dynamics')
        cert_path = publication / (hashlib.sha256(row['record_id'].encode()).hexdigest()[:16] + '.front.json')
        _write(cert_path, certificate)
        registry = row['evidence_registry']
        if any(k.startswith('v29_front_') for k in registry):
            raise ValueError('Front evidence key collision')
        registry['v29_front_certificate'] = dict(_ref(cert_path), kind='source_visual_front_certificate')
        keys = ['v29_front_certificate']
        for index, view in enumerate(entry['views']):
            key = 'v29_front_image_' + str(index)
            registry[key] = dict(uri=view['uri'], sha256=view['sha256'], kind='source_material_render')
            keys.append(key)
        row['attributes']['functional_front'] = dict(status=decision['status'], confidence=decision['confidence'],
            value=dict(axis=decision['axis'], axis_frame=FRAME, certificate='v29_front_certificate',
                       visual=dict(axis=decision['axis'], confidence=decision['confidence'])),
            evidence=keys, provenance=dict(method='explicit_review_of_four_labelled_native_source_material_views',
                reviewer=reviewdict['reviewer'], limitations='Visual semantic direction only; no geometry or physical qualification changed'))
    target = publication / 'records.jsonl'
    with Path(data['parent_records']['uri']).open('rb') as source, target.open('wb') as output:
        for line in source:
            row = json.loads(line) if line.strip() else {}
            if row.get('record_id') in records:
                output.write((json.dumps(records[row['record_id']], ensure_ascii=False, allow_nan=False) + '\n').encode())
            else:
                output.write(line)
    published = copy.deepcopy(delivery)
    published.update(release=delivery['release'] + '_v29_front_' + publication.name,
        consumer_contract='rhg.source_geometry_attributes.v1',
        status='explicit_front_review_extension_other_fields_preserved',
        parent_delivery=data['parent_delivery'], front_review=_ref(publication / 'review.json'))
    published['artifacts']['records.jsonl'] = _ref(target)
    delivery_path = publication / 'delivery.json'
    _write(delivery_path, published)
    result = dict(status='PUBLISHED-REVIEWED-FRONT', delivery=str(delivery_path),
                  delivery_sha256=sha256(delivery_path), reviewed_record_ids=sorted(records),
                  qualification='front_only_native_preparation_and_final_admission_still_required')
    if release_set is not None:
        for index, ref in enumerate(release_set['releases']):
            if ref in matches:
                # Preserve parent metadata as provenance, not a second overlapping release.
                release_set['releases'][index] = dict(delivery=str(delivery_path), sha256=sha256(delivery_path))
        set_path = publication / 'attribute_releases.json'
        _write(set_path, release_set)
        result['release_set'] = str(set_path)
    _write(publication / 'publication.json', result)
    return result


def _render_blender(job_path):
    import bpy
    from mathutils import Vector
    job = _read(job_path)
    row = _read(job['record'])
    identity = _identity(row)
    root = Path(job['native_source'])
    helpers = root / 'scripts/internal/scene_generation'
    code = helpers / 'real_assets'
    sys.path.insert(0, str(code))
    sys.path.insert(0, str(helpers / 'base'))
    import asset_import as adapter
    comp = adapter.load_module('v29_front_native_compositor', helpers / 'base/blender_compose_asset_first_scene.py')
    directory = Path(job['output_dir'])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source, runtime = identity['source']['value'], identity['runtime']['value']
    item = dict(entity_id='front_probe', asset_id=row['asset_id'], canonical_path=source['uri'],
        runtime_path=runtime['uri'], asset_sha256=source['sha256'], runtime_sha256=runtime['sha256'],
        canonical_transform=identity['canonical_transform']['value']['matrix_row_major'],
        canonical_front_axis='+Y', units='m', up_axis='Z', uniform_scale=1.,
        dimensions_m=row['attributes']['geometry']['value']['dimensions_xyz_m'],
        center_xy_m=[0, 0], yaw_deg=0, base_z_m=0)
    adapter.validate_entities([item])
    measurement = comp._import_entity(item)
    meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
    adapter.correct_verified_reflection_winding(item, meshes)
    # No compatibility substitution or material edits: review the actual imported source.
    for mesh in meshes:
        if not mesh.material_slots:
            raise ValueError('Imported mesh has no source materials')
        for slot in mesh.material_slots:
            adapter.material_record(slot.material)
    for obj in list(bpy.data.objects):
        if obj.type != 'MESH':
            for child in list(obj.children):
                world = child.matrix_world.copy()
                child.parent = None
                child.matrix_world = world
            bpy.data.objects.remove(obj, do_unlink=True)
    low, high = adapter.mesh_bounds(meshes)
    center = Vector([(a+b)/2 for a, b in zip(low, high)])
    span = max(b-a for a, b in zip(low, high))
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = job['resolution']
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.world = bpy.data.worlds.new('FrontSourceNeutralWorld')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.35, .35, .35, 1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .8
    scene.view_settings.view_transform = 'AgX'
    # Symmetric illumination prevents the light rig from suggesting a semantic front.
    for offset in ((1, 1, 2), (-1, -1, 2)):
        bpy.ops.object.light_add(type='AREA', location=center + Vector(offset)*span)
        light = bpy.context.object
        light.data.energy = 180*span*span
        light.data.size = 2*span
        light.rotation_euler = (center-light.location).to_track_quat('-Z', 'Y').to_euler()
    views = []
    for axis, offset, right in VIEWS:
        bpy.ops.object.camera_add(location=center + Vector(offset)*span*1.5)
        camera = bpy.context.object
        camera.rotation_euler = (center-camera.location).to_track_quat('-Z', 'Y').to_euler()
        camera.data.type = 'ORTHO'
        camera.data.ortho_scale = span*1.4
        scene.camera = camera
        path = directory / ('view_' + axis.replace('+', 'pos').replace('-', 'neg') + '.png')
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        views.append(dict(_ref(path), axis=axis, image_right=right,
            camera_location=list(camera.location), look_at=list(center),
            camera_matrix_world=[list(r) for r in camera.matrix_world], ortho_scale=camera.data.ortho_scale))
    _identity(row)
    _write(directory / 'render.json', dict(identity=identity, views=views,
        native_importer=_ref(helpers / 'base/blender_compose_asset_first_scene.py'),
        material_inspector=_ref(code / 'asset_import.py'), blender_version=bpy.app.version_string,
        measured_dimensions_m=measurement['canonical_dimensions_m'],
        canonical_matrix=item['canonical_transform'], scene_yaw_deg=0, uniform_scale=1.,
        semantic_front_axis_applied=False, materials='original_imported_source_no_substitution',
        qualification='render_evidence_only', native_import_measurement=measurement))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender-entry')
    parser.add_argument('--selection')
    parser.add_argument('--native-source')
    parser.add_argument('--blender')
    parser.add_argument('--output-root')
    parser.add_argument('--timeout-s', type=float, default=180)
    parser.add_argument('--resolution', type=int, default=512)
    args = parser.parse_args(argv)
    if args.blender_entry:
        _render_blender(args.blender_entry)
        return 0
    for name in ('selection', 'native_source', 'blender', 'output_root'):
        if not getattr(args, name):
            parser.error('--' + name.replace('_', '-') + ' is required')
    result = prepare_front_evidence(args.selection, args.native_source, args.blender, args.output_root,
                                    timeout_s=args.timeout_s, resolution=args.resolution)
    print(json.dumps(result), flush=True)
    return 0 if result['status'] == 'REVIEW-PENDING' else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None))
