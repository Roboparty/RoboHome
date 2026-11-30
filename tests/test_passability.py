"""Whole-home passability: the blocked apartment from a real accepted scene, plus the rule in the audit."""
import json
import sys
import unittest
from pathlib import Path

HERE = (Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0, str(HERE))
import layout_conventions_audit as audit
import passability as P

SOURCE = HERE / 'passability_fixture.json'   # plan + the dining room furniture of scene w_440073633
# The recorded apartment is RPLAN-derived and is not distributed; the synthetic Carry cases always run.
DATA = json.loads(SOURCE.read_text()) if SOURCE.is_file() else None


def recorded():
    if DATA is None:
        raise unittest.SkipTest('RPLAN-derived fixture is not distributed: ' + SOURCE.name)
    return DATA


def footprint(e):
    return audit.footprint(e)


def home(cleared=False, shell=True):
    """The apartment as accepted (table across the dining room), or with the table turned along the room and the chairs taken away."""
    data = recorded()
    plan = json.loads(json.dumps(data['floor_plan']))
    entities = json.loads(json.dumps(data['entities']))
    if cleared:
        entities = [e for e in entities if e['role'] != 'dining_chair']
        for e in entities:
            if e['entity_id'] == 'dining_table':
                e.update(center_xy_m=[3.95, 6.3], yaw_deg=90.0)
                e.pop('world_bbox_m', None)
    return plan, entities, (data['shell'] if shell else None)


class Reachability(unittest.TestCase):
    def test_the_accepted_scene_with_the_blocking_table(self):
        plan, entities, shell = home()
        a = P.analyse(plan, entities, footprint, shell)
        self.assertTrue(a['entrance_ok'])
        self.assertEqual(a['unreachable_rooms'], ['master'])
        self.assertEqual(a['unreachable_doors'], ['door__dining__master'])
        self.assertEqual(P.blockers(plan, entities, footprint, shell), ['dining_table'])

    def test_moving_the_table_opens_the_way(self):
        plan, entities, shell = home(cleared=True)
        a = P.analyse(plan, entities, footprint, shell)
        self.assertEqual((a['unreachable_rooms'], a['unreachable_doors']), ([], []))

    def test_a_seven_centimetre_gap_is_not_a_passage(self):
        plan, entities, shell = home()
        gap = 5.14 - 5.0655      # east edge of the table to the inner wall face used in the report
        self.assertLess(gap, 2 * P.BODY_RADIUS_M)

    def test_without_the_shell_the_plan_alone_finds_the_same_defect(self):
        plan, entities, _ = home(shell=False)
        a = P.analyse(plan, entities, footprint, None)
        self.assertEqual(a['unreachable_rooms'], ['master'])

    def test_a_door_blocked_on_its_far_side_is_unreachable(self):
        plan, entities, shell = home(cleared=True)
        entities.append(dict(entity_id='wardrobe', role='wardrobe', room_id='master', center_xy_m=[3.5, 8.95], dimensions_m=[2.0, 0.7, 2.0], base_z_m=0.0, yaw_deg=0))
        a = P.analyse(plan, entities, footprint, shell)
        self.assertIn('door__dining__master', a['unreachable_doors'])
        self.assertIn('master', a['unreachable_rooms'])

    def test_a_wider_body_loses_more(self):
        plan, entities, shell = home()
        narrow = P.analyse(plan, entities, footprint, shell, P.BODY_RADIUS_M)
        wide = P.analyse(plan, entities, footprint, shell, P.CARRY_RADIUS_M)
        self.assertGreaterEqual(len(wide['unreachable_doors']), len(narrow['unreachable_doors']))

    def test_rugs_and_small_things_above_the_walking_band_do_not_block(self):
        plan, entities, shell = home(cleared=True)
        entities.append(dict(entity_id='rug', role='rug', room_id='dining', center_xy_m=[4.0, 7.0], dimensions_m=[2.0, 2.0, 0.01], base_z_m=0.0, yaw_deg=0))
        entities.append(dict(entity_id='hanging_cabinet', role='cabinet', room_id='dining', center_xy_m=[3.55, 7.9], dimensions_m=[1.2, 0.8, 0.5], base_z_m=2.0, yaw_deg=0))
        self.assertEqual(P.analyse(plan, entities, footprint, shell)['unreachable_rooms'], [])


def corridor_home():
    """Two rooms joined by a door; a cabinet in front of the entrance leaves 0.45 m beside it: enough for a body, not for a 0.55 m load."""
    plan = dict(wall_thickness_m=0.2, wall_height_m=3.0,
                rooms=[dict(room_id='A', room_type='living_room', bounds_m=[0, 0, 3, 3]), dict(room_id='B', room_type='bedroom', bounds_m=[3.2, 0, 6.2, 3])],
                doors=[dict(door_id='entry', room_ids=['A'], wall_orientation='V', wall_line_m=0.0, door_interval_m=[1.0, 2.0]),
                       dict(door_id='ab', room_ids=['A', 'B'], wall_orientation='V', wall_line_m=3.1, door_interval_m=[1.0, 2.0])],
                topology_adjacencies=[])
    cabinet = dict(entity_id='cabinet', role='cabinet', room_id='A', center_xy_m=[1.4, 1.275], dimensions_m=[1.0, 2.55, 1.8], base_z_m=0.0, yaw_deg=0)
    return plan, [cabinet]


class Carry(unittest.TestCase):
    def test_a_body_passes_where_a_wide_load_does_not(self):
        plan, entities = corridor_home()
        self.assertEqual(P.analyse(plan, entities, footprint, None, P.BODY_RADIUS_M)['unreachable_rooms'], [])
        self.assertEqual(P.analyse(plan, entities, footprint, None, P.CARRY_RADIUS_M)['unreachable_rooms'], ['B'])

    def test_the_audit_reports_it_once_as_a_warning_naming_the_cabinet(self):
        plan, entities = corridor_home()
        report = audit.audit(dict(floor_plan=plan, entities=entities))
        rows = [f for f in report['findings'] if f['rule'] == 'home_carry_path_blocked']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['severity'], 'warn')
        self.assertEqual(rows[0]['measured']['blockers'], ['cabinet'])
        self.assertEqual([f for f in report['findings'] if f['rule'] in ('home_room_unreachable', 'home_door_unreachable')], [])


class AuditRule(unittest.TestCase):
    def manifest(self, entities):
        plan = json.loads(json.dumps(recorded()['floor_plan']))
        return dict(floor_plan=plan, entities=entities)

    def test_the_blocked_home_fails_with_the_blocker_named(self):
        plan, entities, shell = home()
        report = audit.audit(self.manifest(entities), shell)
        fails = [f for f in report['findings'] if f['rule'] == 'home_room_unreachable']
        self.assertEqual([f['room_id'] for f in fails], ['master'])
        self.assertEqual(fails[0]['measured']['blockers'], ['dining_table'])
        self.assertEqual({f['severity'] for f in fails}, {'fail'})
        self.assertFalse(report['passed'])

    def test_the_cleared_home_passes_this_rule(self):
        plan, entities, shell = home(cleared=True)
        report = audit.audit(self.manifest(entities), shell)
        self.assertEqual([f for f in report['findings'] if f['rule'] in ('home_room_unreachable', 'home_door_unreachable', 'entrance_blocked')], [])

    def test_no_doors_no_finding(self):
        plan, entities, shell = home()
        m = self.manifest(entities)
        m['floor_plan']['doors'] = []
        self.assertEqual([f for f in audit.audit(m, shell)['findings'] if f['rule'].startswith('home_')], [])


if __name__ == '__main__':
    unittest.main()
