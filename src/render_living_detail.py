"""Additional eye-level image, independent of native coverage qualification."""
from pathlib import Path
import json
import sys
import hashlib

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))


def render_detail(native, args):
    from review_cameras import add_living_detail_views
    import bpy
    output = args.output.with_name(args.output.name + '_living_detail').resolve()
    scene = args.scene.resolve()
    if scene == output or scene in output.parents or output in scene.parents:
        raise ValueError('Detail output must be outside source scene')
    output.mkdir(parents=True, exist_ok=False)
    before = native.snapshot(scene)
    manifest_path, manifest, blend = native.load_inputs(args)
    binding = dict(scene_id=manifest['scene_id'], source_sha256=native.digest(blend),
                   source_manifest_sha256=native.digest(manifest_path))
    plan = native.resolve_plan(args, manifest, binding['source_sha256'], binding['source_manifest_sha256'])
    rows = list(enumerate(plan['cameras']))
    camera = next((c for _, c in add_living_detail_views(rows)
                   if c['camera_id'] == 'living_seating_detail'), None)
    if camera is None:
        raise ValueError('No source-bound living camera for detail review')
    receipt = dict(schema='rhg.interior-detail-review.v1', passed=False,
                   scope='supplemental_image_only_not_wholehouse_coverage_or_robot_execution',
                   physical_qualified=False, whole_task_acceptance=False,
                   code_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                       [Path(__file__).resolve(),ROOT/'review_cameras.py']}, **binding)
    try:
        bpy.ops.wm.open_mainfile(filepath=str(blend))
        receipt['execution'] = native.configure(bpy, args, plan)
        indices, _ = native.assign_indices(bpy, plan)
        receipt['view'] = native.render_view(bpy, camera, output/'view_000', plan, indices, binding, 90.)
        receipt['render_completed'] = True
    finally:
        receipt['source_unchanged'] = native.snapshot(scene) == before
        receipt['source_sha256_after'] = native.digest(blend)
        receipt['passed'] = (receipt.get('render_completed') is True
                             and receipt['source_unchanged']
                             and receipt['source_sha256_after'] == binding['source_sha256'])
        native.save(output/'detail_review.json', receipt)
    if not receipt['passed']:
        raise ValueError('Detail render incomplete or source changed')
    print(json.dumps(dict(detail_review=str(output/'detail_review.json'),
                          source_unchanged=True, coverage_qualification=False)), flush=True)
    return receipt


if __name__ == '__main__':
    from real_test import render_wholehouse as native
    render_detail(native, native.parse_args())
