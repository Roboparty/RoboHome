"""Room program contracts, source-schema regression, and geometry evidence."""
import copy
import importlib
import json
import os
from pathlib import Path
import sys
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))


def scene():
    return dict(task_kind='scene_generation', floor_plan=dict(rooms=[
        dict(room_id='living', room_type='living_room', bounds_m=[0, 0, 4, 4]),
        dict(room_id='bed', room_type='bedroom', bounds_m=[4, 0, 8, 4])],
        doors=[dict(door_id='d', room_ids=['living', 'bed'],
                    wall_orientation='V', wall_line_m=4, door_interval_m=[1, 2])]),
        entities=[dict(entity_id='table', room_id='living', role='side_table',
                       asset_id='a', base_z_m=0, dimensions_m=[1, 1, 1]),
                  dict(entity_id='cup', room_id='living', role='cup', asset_id='b',
                       supported_by_entity_id='table')])


def request(m):
    return dict(task_kind='scene_generation', mode='locked',
                furniture=[dict(entity_id=e['entity_id'], asset_id=e['asset_id'])
                           for e in m['entities']])


def codes(report, field='issues'):
    return {row['code'] for row in report[field]}


class RoomProgramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = importlib.import_module('room_program')

    def compile(self, m=None, policy=None):
        m = m or scene()
        return self.api.compile_room_program(m, request(m), policy)

    def test_schema_inventory_dag_determinism_and_no_mutation(self):
        m = scene(); before = copy.deepcopy(m)
        p = self.compile(m)
        self.assertEqual(p['schema'], 'rhg.wholehouse-room-program.v1')
        self.assertEqual(p['support_order'], ['table', 'cup'])
        self.assertEqual(p['room_graph']['adjacency'], {'bed': ['living'], 'living': ['bed']})
        self.assertEqual(p, self.compile(m))
        json.dumps(p, allow_nan=False)
        self.assertEqual(m, before)
        self.assertIn('recommended_role_missing', codes(p, 'warnings'))
        self.assertEqual(p['rooms'][1]['entity_ids'], ['cup', 'table'])

    def test_support_malformed_missing_conflicting_cycle_and_cross_room(self):
        for updates in [dict(supported_by_entity_id=[]),
                        dict(supported_by_entity_id='absent'),
                        dict(support_entity_id='cup'),
                        dict(room_id='bed')]:
            with self.subTest(updates=updates):
                m = scene(); m['entities'][1].update(updates)
                with self.assertRaises(ValueError): self.compile(m)
        m = scene(); m['entities'][0]['parent_entity_id'] = 'cup'
        with self.assertRaisesRegex(ValueError, 'cycle'): self.compile(m)

    def test_missing_room_entity_and_required_role_fail_compile(self):
        m = scene(); m['entities'][0]['room_id'] = 'absent'
        with self.assertRaises(ValueError): self.compile(m)
        m = scene(); r = request(m); r['furniture'].pop()
        with self.assertRaises(ValueError): self.api.compile_room_program(m, r)
        with self.assertRaises(ValueError): self.compile(policy={'required_roles': {'bed': ['bed']}})
        with self.assertRaises(ValueError): self.compile(policy={'required_rooms': ['absent']})

    def test_declared_open_passages_only_and_exterior(self):
        m = scene(); plan = m['floor_plan']; plan['doors'] = []
        plan['topology_adjacencies'] = [dict(room_ids=['living', 'bed'], open_connection=False)]
        p = self.compile(m)
        self.assertEqual(p['room_graph']['adjacency']['living'], [])
        self.assertIn('rooms_disconnected', codes(p))
        plan['topology_adjacencies'][0].update(open_connection=True,
            wall_orientation='V', wall_line_m=4, open_interval_m=[1, 2])
        plan['doors'] = [dict(door_id='entry', room_ids=['living'], exterior=True,
            wall_orientation='H', wall_line_m=0, door_interval_m=[1, 2])]
        p = self.compile(m)
        self.assertEqual(p['room_graph']['entry_rooms'], ['living'])
        self.assertEqual(len(p['room_graph']['edges']), 1)
        self.assertEqual(p['room_graph']['components'], [['bed', 'living']])

    def test_bad_door_references_and_intervals_rejected(self):
        for update in [dict(room_ids=['living', 'missing']),
                       dict(room_ids=['living']), dict(door_interval_m=[2, 1]),
                       dict(wall_orientation='diagonal')]:
            m = scene(); m['floor_plan']['doors'][0].update(update)
            with self.assertRaises(ValueError): self.compile(m)

    def test_mandatory_request_assignments_task_and_assets(self):
        for update in [dict(room_id='bed'), dict(supported_by_entity_id='cup'), dict(role='bed')]:
            m = scene(); r = request(m); r['furniture'][0].update(update)
            with self.assertRaises(ValueError): self.api.compile_room_program(m, r)
        m = scene(); r = request(m); r['task_kind'] = 'other'
        with self.assertRaises(ValueError): self.api.compile_room_program(m, r)
        p = self.compile(m); out = copy.deepcopy(m)
        out['task_kind'] = 'other'; out['entities'][0]['asset_id'] = 'invented'
        report = self.api.evaluate_room_program(out, p)
        self.assertTrue({'task_kind_changed', 'asset_outside_domain'} <= codes(report))
        out = copy.deepcopy(m); out['entities'].pop(); out['floor_plan']['rooms'][0]['bounds_m'][0] = -1
        report = self.api.evaluate_room_program(out, p)
        self.assertTrue({'entity_inventory_changed', 'floor_plan_changed'} <= codes(report))
        out = copy.deepcopy(m); out['entities'][1]['supported_by_entity_id'] = 'absent'
        self.assertIn('support_assignment_changed', codes(self.api.evaluate_room_program(out, p)))

    def test_unknown_geometry_never_passes(self):
        m = scene(); p = self.compile(m)
        report = self.api.evaluate_room_program(m, p)
        self.assertFalse(report['passed'])
        self.assertIn('footprint_unknown', codes(report, 'unknowns'))

    def test_polygons_detect_doorway_and_occupancy_not_aabb(self):
        m = scene(); m['entities'][1].pop('supported_by_entity_id')
        a, b = m['entities']; b.update(base_z_m=0, dimensions_m=[1, 1, 1])
        a['footprint_polygon_xy_m'] = [[0, 0], [3, 0], [0, 3]]
        b['footprint_polygon_xy_m'] = [[2, 2], [3, 2], [3, 3], [2, 3]]
        p = self.compile(m); report = self.api.evaluate_room_program(m, p)
        self.assertTrue(report['passed'], report)
        b['footprint_polygon_xy_m'] = [[1, 1], [2, 1], [2, 2], [1, 2]]
        self.assertIn('occupancy_conflict', codes(self.api.evaluate_room_program(m, p)))
        b['footprint_polygon_xy_m'] = [[3.5, 1], [4, 1], [4, 2], [3.5, 2]]
        self.assertIn('doorway_conflict', codes(self.api.evaluate_room_program(m, p)))

    def test_source_polygon_transformed_with_yaw_and_scale(self):
        m = scene(); m['entities'] = m['entities'][:1]; e = m['entities'][0]
        e.update(source_visual_footprint_polygon_xy_m=[[-.1, -.2], [.1, -.2], [.1, .2], [-.1, .2]],
                 center_xy_m=[3.5, 1.5], yaw_deg=90, uniform_scale=2)
        report = self.api.evaluate_room_program(m, self.compile(m))
        self.assertIn('doorway_conflict', codes(report))

    def test_invalid_json_policy_and_polygon(self):
        for policy in [[], {'required_roles': []}, {'required_roles': {'absent': ['bed']}},
                       {'doorway_approach_m': float('nan')}, {'invent_entities': True}]:
            with self.subTest(policy=policy), self.assertRaises(ValueError): self.compile(policy=policy)
        m = scene(); m['entities'][0]['source_visual_footprint_polygon_xy_m'] = [[0, 0], [1, 1]]
        with self.assertRaises(ValueError): self.compile(m)

    def test_reservations_are_explicitly_metadata(self):
        p = self.compile(policy={'search_reservations': [{'room_id': 'living', 'purpose': 'seating'}]})
        self.assertFalse(p['search']['enforced'])
        self.assertEqual(p['search']['reservations'][0]['purpose'], 'seating')

    def test_native_dimensions_scale_source_and_record_pins_are_preserved(self):
        m = scene()
        m['entities'][0].update(source_dimensions_m=[1, 1, 1], uniform_scale=1,
                                asset_sha256='a' * 64, pool_candidate_key='original',
                                source_visual_footprint_polygon_xy_m=[[0, 0], [1, 0], [0, 1]])
        p = self.compile(m)
        for key, value in [('dimensions_m', [.1, .1, .1]), ('uniform_scale', .1),
                           ('source_dimensions_m', [.1, .1, .1]),
                           ('asset_sha256', 'b' * 64), ('pool_candidate_key', 'other'),
                           ('canonical_transform', [.5] * 16),
                           ('source_visual_footprint_polygon_xy_m', [[0, 0], [.1, 0], [0, .1]])]:
            with self.subTest(key=key):
                out = copy.deepcopy(m); out['entities'][0][key] = value
                report = self.api.evaluate_room_program(out, p)
                self.assertFalse(report['passed'])
                self.assertIn('native_asset_changed', codes(report))

    def test_pool_domain_and_replacement_measurements_are_not_native_proof(self):
        m = scene(); r = request(m); r['mode'] = 'pool'
        for row in r['furniture']:
            row['candidate_asset_ids'] = [row.pop('asset_id'), 'backup']
        p = self.api.compile_room_program(m, r)
        out = copy.deepcopy(m); out['entities'][0]['asset_id'] = 'backup'
        report = self.api.evaluate_room_program(out, p)
        self.assertNotIn('asset_outside_domain', codes(report))
        self.assertIn('native_candidate_evidence_unknown', codes(report, 'unknowns'))
        self.assertFalse(report['physical_qualified'])
        self.assertFalse(report['whole_task_acceptance'])
        out['entities'][0]['asset_id'] = 'unlisted'
        self.assertIn('asset_outside_domain', codes(self.api.evaluate_room_program(out, p)))

    def test_effective_pool_can_exclude_baseline_without_releasing_assignments(self):
        m = scene(); r = request(m); r['mode'] = 'pool'
        for row in r['furniture']:
            row['candidate_asset_ids'] = ['sealed-derived-' + row.pop('asset_id')]
        p = self.api.compile_room_program(m, r)
        out = copy.deepcopy(m)
        for row in out['entities']:
            row['asset_id'] = 'sealed-derived-' + row['asset_id']
        report = self.api.evaluate_room_program(out, p)
        self.assertNotIn('asset_outside_domain', codes(report))
        out['entities'][1]['supported_by_entity_id'] = None
        self.assertIn('support_assignment_changed', codes(self.api.evaluate_room_program(out, p)))

    def test_request_only_tasks_and_relations_need_output_evidence(self):
        m = scene(); r = request(m)
        r.update(task={'kind': 'move'}, relations=[dict(kind='near', subject='cup', object='table')])
        p = self.api.compile_room_program(m, r)
        report = self.api.evaluate_room_program(m, p)
        self.assertIn('task_evidence_unknown', codes(report, 'unknowns'))
        self.assertIn('relation_evidence_unknown', codes(report, 'unknowns'))
        out = copy.deepcopy(m); out.update(task=r['task'], relations=r['relations'])
        report = self.api.evaluate_room_program(out, p)
        self.assertNotIn('task_changed', codes(report))
        self.assertNotIn('relations_changed', codes(report))
        out['task']['kind'] = 'other'
        self.assertIn('task_changed', codes(self.api.evaluate_room_program(out, p)))

    def test_projected_request_cannot_change_native_dimensions(self):
        m = scene(); r = request(m); r['entities'] = copy.deepcopy(m['entities'])
        r['entities'][0]['dimensions_m'] = [.1, .1, .1]
        with self.assertRaises(ValueError): self.api.compile_room_program(m, r)

    def test_invalid_opening_vertical_measurements_rejected(self):
        for changes in (dict(door_height_m=-1), dict(sill_height_m=2, head_height_m=1)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                m = scene(); m['floor_plan']['doors'][0].update(changes)
                self.compile(m)

    def test_request_record_and_source_pins_cannot_be_bypassed(self):
        m = scene(); r = request(m)
        r['furniture'][0].update(record_id='pinned', source_sha256='a' * 64)
        p = self.api.compile_room_program(m, r)
        report = self.api.evaluate_room_program(m, p)
        self.assertIn('asset_pin_mismatch', codes(report))

    def test_task_relation_and_room_semantics_are_frozen(self):
        m = scene(); m.update(seed=7, task={'kind': 'move'},
            relations=[dict(kind='near', subject='cup', object='table')])
        p = self.compile(m)
        for mutate, code in [
            (lambda o: o.update(seed=8), 'seed_changed'),
            (lambda o: o.update(task={'kind': 'other'}), 'task_changed'),
            (lambda o: o.update(relations=[]), 'relations_changed'),
            (lambda o: o['entities'][0].update(role='bed'), 'entity_semantics_changed'),
            (lambda o: o['entities'][0].update(room_id='bed'), 'room_assignment_changed')]:
            with self.subTest(code=code):
                out = copy.deepcopy(m); mutate(out)
                self.assertIn(code, codes(self.api.evaluate_room_program(out, p)))
        out = copy.deepcopy(m); out.pop('relations')
        self.assertIn('relations_changed', codes(self.api.evaluate_room_program(out, p)))

    def test_duplicate_ids_and_invalid_measured_polygons_rejected(self):
        for mutation in [
            lambda m: m['entities'].append(copy.deepcopy(m['entities'][0])),
            lambda m: m['floor_plan']['rooms'].append(copy.deepcopy(m['floor_plan']['rooms'][0])),
            lambda m: m['entities'][0].update(footprint_polygon_xy_m=[[0, 0], [1, 1], [0, 1], [1, 0]]),
            lambda m: m['entities'][0].update(footprint_polygon_xy_m=[[0, 0], [1, 0], [2, 0]])]:
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                m = scene(); mutation(m); self.compile(m)

    def test_missing_transform_or_height_cannot_be_inferred_from_dimensions(self):
        m = scene(); m['entities'] = m['entities'][:1]
        e = m['entities'][0]
        e['source_visual_footprint_polygon_xy_m'] = [[0, 0], [1, 0], [0, 1]]
        self.assertIn('footprint_unknown', codes(self.api.evaluate_room_program(m, self.compile(m)), 'unknowns'))
        e.pop('source_visual_footprint_polygon_xy_m')
        e['footprint_polygon_xy_m'] = [[0, 0], [1, 0], [0, 1]]
        e.pop('base_z_m')
        report = self.api.evaluate_room_program(m, self.compile(m))
        self.assertFalse(report['passed'])
        self.assertIn('height_unknown', codes(report, 'unknowns'))

    def test_disjoint_vertical_intervals_and_boundary_contact_do_not_collide(self):
        m = scene(); a, b = m['entities']; b.pop('supported_by_entity_id')
        for e in (a, b):
            e.update(footprint_polygon_xy_m=[[0, 0], [1, 0], [1, 1], [0, 1]],
                     base_z_m=0, dimensions_m=[1, 1, 1])
        b['base_z_m'] = 1
        self.assertTrue(self.api.evaluate_room_program(m, self.compile(m))['passed'])
        b.update(base_z_m=0, footprint_polygon_xy_m=[[1, 0], [2, 0], [2, 1], [1, 1]])
        self.assertTrue(self.api.evaluate_room_program(m, self.compile(m))['passed'])

    def test_supported_footprints_do_not_certify_contact(self):
        m = scene()
        for i, e in enumerate(m['entities']):
            e.update(footprint_polygon_xy_m=[[0, 0], [1, 0], [0, 1]],
                     base_z_m=i, dimensions_m=[1, 1, 1])
        report = self.api.evaluate_room_program(m, self.compile(m))
        self.assertNotIn('occupancy_conflict', codes(report))
        self.assertIn('support_contact_unknown', codes(report, 'unknowns'))
        self.assertFalse(report['passed'])

    def test_closed_topology_door_metadata_is_not_a_declared_door(self):
        m = scene(); plan = m['floor_plan']; door = plan['doors'].pop()
        plan['topology_adjacencies'] = [dict(door, open_connection=False)]
        self.assertIn('rooms_disconnected', codes(self.compile(m)))

    def test_evaluator_returns_structured_failure_for_malformed_output(self):
        p = self.compile()
        for out in (None, {}, dict(entities=[None]), dict(scene(), entities=[])):
            with self.subTest(out=out):
                report = self.api.evaluate_room_program(out, p)
                self.assertFalse(report['passed'])
                self.assertTrue(report['issues'])
                json.dumps(report, allow_nan=False)

    def test_real_source_schema_regression(self):
        configured = os.environ.get('RHG_ROOM_PROGRAM_RECORDED_MANIFEST')
        if configured is None:
            self.skipTest('set RHG_ROOM_PROGRAM_RECORDED_MANIFEST to an external recorded source manifest')
        self.assertTrue(configured.strip(), 'Recorded manifest path must be nonempty')
        target = Path(configured).expanduser().resolve()
        self.assertTrue(target.is_file(), 'Real source manifest regression fixture missing')
        m = json.loads(target.read_text())
        r = request(m)
        p = self.api.compile_room_program(m, r)
        self.assertEqual(len(p['entities']), len(m['entities']))
        self.assertEqual(len(p['room_graph']['components']), 1)
        self.assertEqual(len(p['room_graph']['edges']), 6)
        self.assertEqual(len(p['room_graph']['entry_rooms']), 1)
        report = self.api.evaluate_room_program(m, p)
        self.assertIn('footprint_unknown', codes(report, 'unknowns'))
        self.assertNotIn('support_assignment_changed', codes(report))
        json.dumps(report, allow_nan=False)


if __name__ == '__main__':
    unittest.main()
