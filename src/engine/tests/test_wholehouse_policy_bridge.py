"""CPU policy contracts using synthetic receipts, never rendered acceptance."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from engine import material_plan, search_bridge
from engine.visibility_plan import (
    audit_visibility, build_visibility_plan)

ROOT = Path(__file__).resolve().parents[1]


def native_module(name):
    path = ROOT / 'source/scripts/internal/scene_generation/real_assets' / (name + '.py')
    spec = importlib.util.spec_from_file_location('policy_test_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inputs():
    entities = [dict(entity_id='table', room_id='living', role='table',
                     material_id='original-wood', center_xy_m=[2, 2], yaw_deg=0,
                     dimensions_m=[1, 1, .7], base_z_m=0),
                dict(entity_id='mug', room_id='living', role='mug',
                     support_entity_id='table', center_xy_m=[2, 2], yaw_deg=0,
                     dimensions_m=[.1, .1, .15], base_z_m=.7)]
    manifest = dict(scene_id='house', source_sha256='a'*64,
                    source_manifest_sha256='b'*64,
                    floor_plan=dict(rooms=[dict(room_id='living', room_type='living_room',
                                                bounds_m=[0, 0, 5, 4])]),
                    entities=entities)
    request = dict(schema='rhg.scene_request.v1', mode='pool', entities=copy.deepcopy(entities),
                   furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=['native'])
                              for e in entities])
    return manifest, request


def receipt(plan, pixels=12, include_alternatives=False):
    """Structurally bound fixture, without any actual image or render claim."""
    views, files = [], {}
    for camera in plan['cameras']:
        if not camera['required'] and not include_alternatives:
            continue
        artifacts = {}
        for key in ('image', 'depth', 'object_index', 'material_index'):
            path = camera['camera_id'] + '/' + key
            files[path] = 'c'*64
            artifacts[key] = dict(path=path, sha256=files[path], decoded=True,
                                  dimensions=[plan['width'], plan['height']])
        artifacts['image']['nonblank'] = True
        artifacts['depth'].update(valid_pixels=200, min_m=1., max_m=9.)
        views.append(dict(camera_id=camera['camera_id'], camera=copy.deepcopy(camera),
                          scene_id=plan['scene_id'], source_sha256=plan['source_sha256'],
                          source_manifest_sha256=plan['source_manifest_sha256'],
                          rendered=True, mask_source='object_index', room_mask_source='material_index',
                          room_pixels={rid:12 for rid in camera['room_ids']},
                          target_pixels={target: pixels for target in camera['target_ids']},
                          **artifacts))
    return dict(schema='rhg.wholehouse-visibility-evidence.v1', passed=True,
                renderer='BLENDER_CYCLES', scene_id=plan['scene_id'],
                source_sha256=plan['source_sha256'], source_sha256_after=plan['source_sha256'],
                source_manifest_sha256=plan['source_manifest_sha256'], source_unchanged=True,
                files_sha256=files, views=views,
                room_index_map={rid:i+1 for i,rid in enumerate(plan['room_ids'])},
                room_structure=dict(schema='rhg.room-floor-index.v1', passed=True,
                    geometry_schema='rhg.legacy-room-floor.v1', room_bounds_m=plan['room_bounds_m'], region_room_ids=plan['floor_region_room_ids'],
                    scene_id=plan['scene_id'], source_sha256=plan['source_sha256'],
                    source_manifest_sha256=plan['source_manifest_sha256'],
                    regions={rid:dict(object_name='floor__'+rid,material_slots=[1],index=i+1,
                        top_face_count=1,top_face_area_m2=20.) for i,rid in enumerate(plan['room_ids'])}),
                object_index_map={t: i+1 for i, t in enumerate(plan['target_ids'])})


class PolicyBridgeTests(unittest.TestCase):
    def test_functional_children_default_only_adds_native_search_flag(self):
        for search in (None, {}, dict(max_nodes=1234, seconds_per_room=180,
                                     dependent_furniture_first=False)):
            manifest, request = inputs()
            if search is not None:
                request['search'] = search
                request['search_constraints'] = dict(schema='rhg.search-constraints.v1', reservations=[])
            before = copy.deepcopy((manifest, request))
            expected = copy.deepcopy(request)
            expected.setdefault('search', {})['functional_children_first'] = True
            with self.subTest(search=search):
                result = search_bridge.compile_search_request(request, {}, manifest)
                self.assertEqual(result, expected)
                self.assertEqual((manifest, request), before)
                self.assertEqual(search_bridge.compile_search_request(result, {}, manifest), result)

    def test_functional_children_explicit_boolean_preserves_baseline_and_other_fields(self):
        for flag in (False, True):
            manifest, request = inputs()
            request['search'] = dict(functional_children_first=flag, max_nodes=1234,
                                     dependent_furniture_first=False)
            before = copy.deepcopy(request)
            with self.subTest(flag=flag):
                result = search_bridge.compile_search_request(request, {}, manifest)
                self.assertEqual(result, before)
                self.assertEqual(request, before)
                self.assertIs(result['search']['functional_children_first'], flag)

    def test_search_must_be_object_and_functional_children_flag_must_be_boolean(self):
        for search in (None, [], '', False, 1):
            manifest, request = inputs()
            request['search'] = search
            with self.subTest(search=search), self.assertRaisesRegex(ValueError, 'search must be an object'):
                search_bridge.compile_search_request(request, {}, manifest)
        for flag in (None, 0, 1, 'true', 'false', [], {}):
            manifest, request = inputs()
            request['search'] = dict(functional_children_first=flag)
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, 'functional_children_first.*boolean'):
                search_bridge.compile_search_request(request, {}, manifest)

    def test_main_chain_freezes_default_and_explicit_baseline_for_generator(self):
        from engine.run_chain import run_chain
        for explicit in (None, False):
            manifest = dict(scene_id='synthetic_search_order_only',
                            floor_plan=dict(rooms=[dict(room_id='living')]),
                            entities=[dict(entity_id='table', room_id='living', role='side_table',
                                           asset_id='native', dimensions_m=[1., 1., .7],
                                           center_xy_m=[0., 0.], yaw_deg=0.)])
            request = dict(schema='rhg.scene_request.v1', mode='pool', task_kind='scene_generation',
                           task_text='Synthetic CPU contract only.',
                           entities=copy.deepcopy(manifest['entities']),
                           furniture=[dict(entity_id='table', candidate_asset_ids=['native'])])
            expected = explicit is None
            if explicit is not None:
                request['search'] = dict(functional_children_first=explicit)
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for name, value in (('manifest.json', manifest), ('request.json', request)):
                    (root / name).write_text(json.dumps(value))
                original = (root / 'request.json').read_bytes()
                config = dict(schema='rhg.frontier-chain-config.v1', manifest='manifest.json',
                              request='request.json', geometry_validation=dict(enabled=False),
                              generation=dict(command=[sys.executable, '-B', '-c',
                                  'import json,shutil,sys; '
                                  'r=json.load(open(sys.argv[1])); '
                                  'assert r["search"]["functional_children_first"] is '
                                  + str(expected) + '; shutil.copyfile(sys.argv[2],sys.argv[3])',
                                  '{request}', '{manifest}', '{attempt_dir}/generated.json'],
                                  manifest_output='generated.json', timeout_s=5))
                (root / 'config.json').write_text(json.dumps(config))
                result = run_chain(root / 'config.json', root / 'output', execute=True)
                self.assertEqual(result['status'], 'generation_completed_pending_native_validation', result)
                frozen = json.loads((root / 'output/attempt_01/request.json').read_text())
                self.assertIs(frozen['search']['functional_children_first'], expected)
                self.assertEqual((root / 'request.json').read_bytes(), original)

    def test_palette_uses_native_style_without_changing_asset_domains_or_materials(self):
        manifest, request = inputs()
        request['style'] = dict(name='modern', minimum_compatibility=.4)
        config = dict(wholehouse=dict(material_policy=dict(style=dict(
            materials=['wood'], palette_hex=['#aabbcc'], maximum_palette_distance=.2))))
        before = copy.deepcopy((manifest, request, config))
        result = search_bridge.compile_search_request(request, config, manifest)
        self.assertEqual(result['style'], dict(request['style'], **config['wholehouse']['material_policy']['style']))
        self.assertEqual(result['entities'], request['entities'])
        self.assertEqual(result['furniture'], request['furniture'])
        self.assertEqual((manifest, request, config), before)
        self.assertEqual(search_bridge.compile_search_request(result, config, manifest), result)

    def test_conflicting_or_unusable_explicit_palette_is_rejected(self):
        manifest, request = inputs()
        request['style'] = dict(name='modern', palette_hex=['#ffffff'])
        for style in (dict(palette_hex=['#000000']), dict(palette_hex=['bad']),
                      dict(palette_hex=[]), dict(maximum_palette_distance=True),
                      dict(unsupported_shader_override='red')):
            with self.subTest(style=style), self.assertRaises(ValueError):
                search_bridge.compile_search_request(request, dict(wholehouse=dict(
                    material_policy=dict(style=style))), manifest)
        with self.assertRaisesRegex(ValueError, 'name'):
            search_bridge.compile_search_request(inputs()[1], dict(wholehouse=dict(
                material_policy=dict(style=dict(palette_hex=['#ffffff'])))), manifest)

    def test_native_runtime_pins_are_explicit_and_audit_only_limits_are_reported(self):
        policy = dict(pins=dict(interior_wall=dict(material_id='wall:plaster', material_revision='r2'),
                                door_family=dict(family_id='door:oak'),
                                floor_dry=dict(material_id='floor:oak')))
        compiler = getattr(search_bridge, 'compile_search_runtime', None)
        self.assertTrue(callable(compiler), 'runtime bridge must use native selector configuration')
        template = dict(wall_material_id=None, door_family_id=None, seed=17)
        config = dict(wholehouse=dict(material_policy=policy))
        result = compiler(template, config)
        self.assertEqual(result, dict(template, wall_material_id='wall:plaster', door_family_id='door:oak'))
        self.assertEqual(template['wall_material_id'], None)
        self.assertEqual(compiler(result, config), result)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            compiler(dict(template, wall_material_id='another'), config)
        manifest, request = inputs()
        planned = material_plan.compile_material_plan(manifest, policy)
        self.assertEqual(planned['search_policy']['audit_only_pins'], dict(
            interior_wall=dict(material_revision='r2'), floor_dry=dict(material_id='floor:oak')))
        self.assertFalse(planned['search_policy']['search_enforced'])
        # Unsupported selector keys must never be invented in a scene request.
        self.assertEqual(search_bridge.compile_search_request(request, config, manifest),
                         dict(request, search=dict(functional_children_first=True)))

    def test_functional_policy_and_reservation_reach_actual_native_consumer(self):
        manifest, request = inputs()
        reserve = dict(support_entity_id='table', bounds_xy_m=[-.2, -.2, .2, .2],
                       occupancy_scope='supported_children', purpose='grasp-clearance',
                       z_range_m=[.7, 1.2])
        config = dict(wholehouse=dict(functional_policy=dict(
            functional_layout_policy='source_attributes_v1', require_verified_usage_space=True,
            reservations=[reserve])))
        before = copy.deepcopy(config)
        result = search_bridge.compile_search_request(request, config, manifest)
        self.assertEqual(result.get('functional_layout_policy'), 'source_attributes_v1')
        self.assertIs(result.get('require_verified_usage_space'), True)
        native = native_module('repair_constraints').RepairConstraints(result, manifest)
        errors = native.assignment_errors({e['entity_id']: e for e in manifest['entities']}, complete=True)
        self.assertEqual([(e['reason'], e['entity_id']) for e in errors], [('repair_reserved_volume', 'mug')])
        result['search_constraints']['reservations'][0]['exempt_entity_ids'] = ['mug']
        self.assertEqual(native_module('repair_constraints').RepairConstraints(result, manifest).assignment_errors(
            {e['entity_id']: e for e in manifest['entities']}, complete=True), [])
        self.assertEqual(config, before)

    def test_conflicting_functional_policy_and_bad_reservation_do_not_freeze(self):
        manifest, request = inputs()
        request['functional_layout_policy'] = 'legacy'
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            search_bridge.compile_search_request(request, dict(wholehouse=dict(functional_policy=dict(
                functional_layout_policy='source_attributes_v1'))), manifest)
        for extra in (dict(occupancy_scope='made_up'), dict(room_id='other'),
                      dict(exempt_entity_ids=['unknown']), dict(z_range_m=[1, 0])):
            reserve = dict(support_entity_id='table', bounds_xy_m=[0, 0, 1, 1], purpose='access', **extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                search_bridge.compile_search_request(inputs()[1], dict(wholehouse=dict(
                    room_policy=dict(search_reservations=[reserve]))), manifest)

    def test_existing_reservations_are_normalized_before_idempotent_merge(self):
        manifest, request = inputs()
        reserve = dict(support_entity_id='table', bounds_xy_m=[0, 0, 1, 1], purpose='access')
        request['search_constraints'] = dict(schema='rhg.search-constraints.v1', reservations=[reserve])
        config = dict(wholehouse=dict(room_policy=dict(search_reservations=[reserve])))
        result = search_bridge.compile_search_request(request, config, manifest)
        self.assertEqual(len(result['search_constraints']['reservations']), 1)
        self.assertEqual(search_bridge.compile_search_request(result, config, manifest), result)

    def test_runtime_bridge_pins_are_consumed_by_native_material_selector(self):
        compiler = getattr(search_bridge, 'compile_search_runtime', None)
        self.assertTrue(callable(compiler))
        runtime = compiler({}, dict(wholehouse=dict(material_policy=dict(
            wall_material_id='wall:pinned', door_family_id='door:pinned'))))
        with patch.object(sys, 'path', [str(ROOT / 'source/scripts/internal/scene_generation/real_assets'), *sys.path]):
            selector = native_module('structural_material_selection')
        pools = {}
        for role, material, family in [('interior_wall', 'wall:pinned', 'wall-family'),
                                       ('door_family', 'door-material', 'door:pinned'),
                                       ('floor_dry', 'floor-material', 'floor-family')]:
            pools[role] = [dict(material_id=material, family_id=family,
                                material_revision='r1', role=role, channels={}),
                           dict(material_id=material+'-other', family_id=family+'-other',
                                material_revision='r1', role=role, channels={})]
        with tempfile.TemporaryDirectory() as temporary:
            catalog = Path(temporary) / 'catalog.json'
            catalog.write_text(json.dumps(dict(pools=pools)))
            selected = selector.select_structural_materials(catalog, 'house', 11, {},
                floor_plan=inputs()[0]['floor_plan'], **runtime)
        self.assertEqual(selected['roles']['interior_wall']['material_id'], 'wall:pinned')
        self.assertEqual(selected['roles']['door_leaf']['family_id'], 'door:pinned')
        self.assertEqual(selected['roles']['door_frame']['family_id'], 'door:pinned')
        self.assertFalse(selected['furniture_materials_modified'])

    def test_material_audit_cannot_inherit_forged_search_enforcement(self):
        manifest, _ = inputs()
        plan = material_plan.compile_material_plan(manifest)
        plan['search_policy'] = dict(search_enforced=True, palette_qualification_proven=True)
        report = material_plan.audit_material_plan(plan, dict(roles={}, room_floor_roles={}))
        self.assertFalse(report['search_policy']['search_enforced'])
        self.assertFalse(report['search_policy']['palette_qualification_proven'])


class CoverageThresholdTests(unittest.TestCase):
    def test_renderer_rebuilds_default_and_manifest_bound_thresholds(self):
        spec = importlib.util.spec_from_file_location('policy_test_renderer', ROOT / 'real_test/render_wholehouse.py')
        runner = importlib.util.module_from_spec(spec)
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            spec.loader.exec_module(runner)
        for policy in ({}, dict(min_target_pixels=9, target_min_pixels=dict(mug=24))):
            manifest, _ = inputs()
            manifest['visibility_policy'] = policy
            plan = build_visibility_plan(manifest, width=540, height=960)
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / 'plan.json'
                path.write_text(json.dumps(plan))
                args = runner.parse_args(['--scene', _fixture_path('unused'), '--output', _fixture_path('unused'), '--plan', str(path)])
                self.assertEqual(runner.resolve_plan(args, manifest, 'a'*64, 'b'*64), plan)
                tampered = copy.deepcopy(plan)
                tampered['target_min_pixels']['mug'] = 2
                path.write_text(json.dumps(tampered))
                with self.assertRaisesRegex(ValueError, 'target_min_pixels'):
                    runner.resolve_plan(args, manifest, 'a'*64, 'b'*64)

    def test_single_pixel_is_presence_but_not_sufficient_coverage(self):
        plan = build_visibility_plan(inputs()[0])
        self.assertGreater(plan['min_target_pixels'], 1)
        report = audit_visibility(plan, receipt(plan, pixels=1))
        self.assertFalse(report['visibility_passed'])
        self.assertEqual(report['target_visibility']['mug'], 'visible')
        self.assertEqual(report['target_coverage']['mug'], 'insufficient')
        self.assertEqual(report['target_observations']['mug'][0]['pixels'], 1)
        self.assertEqual(report['alternative_camera_ids'], [camera['camera_id']
            for camera in plan['cameras'] if camera.get('purpose') == 'target_coverage'])

    def test_target_thresholds_use_best_single_bound_view_without_summing(self):
        manifest, _ = inputs()
        manifest['visibility_policy'] = dict(min_target_pixels=8, target_min_pixels=dict(mug=24))
        plan = build_visibility_plan(manifest)
        self.assertEqual(plan['target_min_pixels'], dict(mug=24, table=8))
        evidence = receipt(plan, pixels=12)
        report = audit_visibility(plan, evidence)
        self.assertFalse(report['passed'])
        self.assertEqual(report['target_coverage'], dict(mug='insufficient', table='sufficient'))
        evidence = receipt(plan, pixels=12, include_alternatives=True)
        evidence['views'][-1]['target_pixels']['mug'] = 24
        report = audit_visibility(plan, evidence)
        self.assertTrue(report['visibility_passed'])
        self.assertFalse(report['appearance_qualified'])
        self.assertEqual(report['appearance_status'], 'not_assessed')

    def test_invalid_threshold_policy_is_rejected(self):
        plan = build_visibility_plan(inputs()[0])
        capacity = plan['width'] * plan['height']
        for policy in (dict(min_target_pixels=1), dict(min_target_pixels=True),
                       dict(target_min_pixels=dict(mug=0)), dict(target_min_pixels=dict(ghost=8)),
                       dict(target_min_pixels=dict(mug=capacity+1)), dict(min_target_pixels=float('nan'))):
            manifest, _ = inputs()
            manifest['visibility_policy'] = policy
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                build_visibility_plan(manifest)

    def test_low_coverage_still_checks_hashes_and_camera_binding(self):
        plan = build_visibility_plan(inputs()[0])
        for change in ('source', 'file', 'camera'):
            evidence = receipt(plan, pixels=1)
            if change == 'source':
                evidence['source_sha256'] = 'f'*64
            elif change == 'file':
                required = next(c['camera_id'] for c in plan['cameras']
                                if c['required'] and c['room_ids'])
                view = next(v for v in evidence['views'] if v['camera_id'] == required)
                evidence['files_sha256'][view['image']['path']] = 'f'*64
            else:
                evidence['views'][0]['camera']['location'][0] += 1
            with self.subTest(change=change):
                report = audit_visibility(plan, evidence)
                self.assertEqual(report['status'], 'failed')
                self.assertFalse(report['visibility_passed'])

    def test_legacy_threshold_only_plan_and_missing_evidence_remain_supported(self):
        plan = build_visibility_plan(inputs()[0])
        plan.pop('target_min_pixels', None)
        plan['min_target_pixels'] = 1
        report = audit_visibility(plan, receipt(plan, pixels=1))
        self.assertTrue(report['visibility_passed'])
        self.assertFalse(report['appearance_qualified'])
        self.assertFalse(audit_visibility(plan, None)['visibility_passed'])


if __name__ == '__main__':
    unittest.main()
