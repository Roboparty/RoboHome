"""Camera planning degradation must not block whole-house generation."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from visibility_plan import audit_visibility, build_visibility_plan

_RENDER_SPEC = importlib.util.spec_from_file_location(
    'camera_preflight_render_wholehouse', ROOT / 'real_test/render_wholehouse.py')
_RENDERER = importlib.util.module_from_spec(_RENDER_SPEC)
_RENDER_SPEC.loader.exec_module(_RENDERER)


def compact_bathroom(*, with_door=True):
    floor = dict(wall_height_m=3., rooms=[
        dict(room_id='bath', room_type='bathroom', bounds_m=[0., 0., 1.81, 1.98]),
    ])
    if with_door:
        floor['rooms'].append(dict(room_id='living', room_type='living_room',
                                   bounds_m=[0., 1.98, 5., 5.]))
        floor['doors'] = [dict(door_id='door__bath__living', room_ids=['bath', 'living'],
                               wall_orientation='H', wall_line_m=1.98,
                               door_interval_m=[.4, 1.4], door_width_m=1.)]
    return dict(scene_id='compact_bath', source_sha256='a' * 64, floor_plan=floor,
                entities=[
                    dict(entity_id='toilet', room_id='bath', role='toilet',
                         asset_id='fixture', world_bbox_m=[[.05, .05, 0.], [.9, .9, .8]]),
                    dict(entity_id='sink', room_id='bath', role='sink',
                         asset_id='fixture', world_bbox_m=[[.95, .05, 0.], [1.76, .75, 1.]]),
                    dict(entity_id='shower', room_id='bath', role='shower',
                         asset_id='fixture', world_bbox_m=[[.05, .85, 0.], [1.76, 1.93, 2.2]]),
                ])


class CameraPreflight016Tests(unittest.TestCase):
    def test_compact_bathroom_uses_doorway_fallback_without_raising(self):
        plan = build_visibility_plan(compact_bathroom())
        record = plan['room_visibility_degraded']['bath']
        self.assertEqual(record['level'], 'd')
        self.assertEqual(record['strategy'], 'doorway')
        camera = next(c for c in plan['cameras'] if c['camera_id'] == 'room_bath_doorway')
        self.assertTrue(camera['required'])
        self.assertEqual(camera['room_ids'], ['bath'])
        self.assertAlmostEqual(camera['location'][1], 2.43)
        self.assertLess(camera['target'][1], camera['location'][1])

    def test_compact_bathroom_without_door_records_final_degradation_and_warning(self):
        plan = build_visibility_plan(compact_bathroom(with_door=False))
        record = plan['room_visibility_degraded']['bath']
        self.assertEqual(record['level'], 'e')
        self.assertEqual(record['strategy'], 'no_view')
        self.assertFalse([c for c in plan['cameras'] if c['room_ids'] == ['bath']])
        audit = audit_visibility(plan, None)
        self.assertFalse(audit['errors'])
        self.assertTrue(any('room_visibility_degraded:bath:e' in item
                            for item in audit['unknowns']))

    def test_renderer_accepts_plan_without_degraded_room_view(self):
        plan = build_visibility_plan(compact_bathroom(with_door=False))
        self.assertEqual(_RENDERER.camera_schedule(plan), [])

    def test_large_fully_blocked_room_records_nonblocking_degradation(self):
        manifest = dict(scene_id='large_blocked', source_sha256='a' * 64,
                        floor_plan=dict(rooms=[dict(room_id='living', room_type='living_room',
                                                    bounds_m=[0., 0., 5., 5.])]),
                        entities=[dict(entity_id='blocking_entity', room_id='living',
                                       role='furniture', asset_id='fixture',
                                       world_bbox_m=[[-.1, -.1, 0.], [5.1, 5.1, 2.]])])
        plan = build_visibility_plan(manifest)
        record = plan['room_visibility_degraded']['living']
        self.assertEqual(record['level'], 'e')
        self.assertEqual(record['strategy'], 'no_view')
        self.assertEqual(record['reason'], 'large_room_camera_planning_failed')
        self.assertFalse([c for c in plan['cameras'] if c['room_ids'] == ['living']])

    def test_normal_room_plan_keeps_original_required_camera_shape(self):
        manifest = dict(scene_id='normal', source_sha256='a' * 64,
                        floor_plan=dict(rooms=[dict(room_id='bedroom', room_type='bedroom',
                                                    bounds_m=[0., 0., 5., 4.])]),
                        entities=[dict(entity_id='bed', role='bed', room_id='bedroom',
                                       center_xy_m=[2.5, 2.8], dimensions_m=[2., 2., .7],
                                       base_z_m=0., yaw_deg=0.)])
        plan = build_visibility_plan(manifest)
        primary = [c for c in plan['cameras'] if c['required']]
        self.assertEqual([c['camera_id'] for c in primary],
                         ['room_bedroom', 'room_bedroom_alternative'])
        self.assertEqual([c['location'] for c in primary],
                         [[.3, .3, 1.55], [4.7, .3, 1.55]])
        self.assertNotIn('room_visibility_degraded', plan)

    def test_wholehouse_pipeline_does_not_preflight_block_compact_bathroom(self):
        from wholehouse_pipeline import run_wholehouse

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = compact_bathroom()
            request = dict(schema='rhg.scene_request.v1', mode='pool',
                           task_kind='scene_generation', task_text='compact bathroom',
                           entities=copy.deepcopy(manifest['entities']),
                           furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=['fixture'])
                                      for e in manifest['entities']])
            (root / 'manifest.json').write_text(json.dumps(manifest))
            (root / 'request.json').write_text(json.dumps(request))
            config = dict(schema='rhg.frontier-chain-config.v1', manifest='manifest.json',
                          request='request.json', geometry_validation=dict(enabled=False),
                          generation=dict(command=[sys.executable, '-c',
                              'import shutil,sys; shutil.copyfile(sys.argv[1],sys.argv[2])',
                              '{manifest}', '{attempt_dir}/generated.json'],
                              manifest_output='generated.json', timeout_s=5))
            (root / 'config.json').write_text(json.dumps(config))
            result = run_wholehouse(root / 'config.json', root / 'output', execute=True)
            self.assertTrue(result['generation_executed'], result)
            self.assertNotEqual(result['status'], 'wholehouse_preflight_blocked')
            audits = json.loads((root / 'output' / 'wholehouse_audits.json').read_text())
            self.assertTrue(any('room_visibility_degraded:bath:d' in item
                                for item in audits['visibility']['unknowns']))


if __name__ == '__main__':
    unittest.main()
