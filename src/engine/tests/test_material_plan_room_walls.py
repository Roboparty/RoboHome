"""Room-specific wall roles must be bound to the independent room inventory."""

import copy
import unittest

from engine import material_plan
from engine.tests import test_material_plan as fixtures


class RoomWallMaterialPlanTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MaterialPlanTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.structural = self.fixture.structural
        self.manifest = self.fixture.manifest

    def add_wall(self, room='living', role=None, mapping=None):
        role = role if role is not None else 'interior_wall__room__' + room
        self.structural['roles'][role] = copy.deepcopy(self.structural['roles']['interior_wall'])
        self.structural.setdefault('room_wall_roles', {}).update(
            {room: role} if mapping is None else mapping)
        assignment = copy.deepcopy(self.structural['assignments'][0])
        assignment.update(role=role, room_id=room, object_name='wall__' + room)
        self.structural['assignments'].append(assignment)
        return role

    def compile(self):
        return material_plan.compile_material_plan(self.manifest)

    def audit(self, plan=None):
        return material_plan.audit_material_plan(
            self.compile() if plan is None else plan, self.structural, self.fixture.root)

    def test_registered_real_room_walls_pass_compile_and_repeated_audit(self):
        for room in ('living', 'bath'):
            self.add_wall(room)
        before = copy.deepcopy(self.manifest)
        plan = self.compile()
        self.assertTrue(plan['passed'], plan['issues'])
        self.assertEqual(plan['room_wall_roles'], self.structural['room_wall_roles'])
        self.assertEqual(plan['selected_suites'], self.structural['roles'])
        report = self.audit(plan)
        self.assertTrue(report['passed'], report)
        self.assertEqual(report, self.audit(plan))
        self.assertEqual(self.manifest, before)

    def test_unknown_or_unregistered_roles_remain_issues(self):
        for room, role, mapping in (
                ('living', 'interior_wall__room__living', {}),
                ('living', 'interior_wall__room__living', {'bath': 'interior_wall__room__living'}),
                ('ghost', 'interior_wall__room__ghost', {'ghost': 'interior_wall__room__ghost'}),
                ('living', 'interior_wall__room__', {'living': 'interior_wall__room__'}),
                ('living', 'interior_wall__room__living__extra',
                 {'living': 'interior_wall__room__living__extra'}),
                ('living', 'unknown_wall', {'living': 'unknown_wall'})):
            with self.subTest(room=room, role=role, mapping=mapping):
                before = copy.deepcopy(self.structural)
                self.add_wall(room, role, mapping)
                issue = dict(code='unexpected_structural_role', location=role)
                self.assertIn(issue, self.compile()['issues'])
                self.assertIn(issue, self.audit()['issues'])
                self.structural.clear()
                self.structural.update(before)

    def test_audit_rechecks_actual_registration(self):
        role = self.add_wall()
        plan = self.compile()
        self.structural.pop('room_wall_roles')
        self.assertIn(dict(code='unexpected_structural_role', location=role),
                      self.audit(plan)['issues'])

    def test_floor_mapping_cannot_invent_a_real_room_for_wall_role(self):
        role = self.add_wall('ghost')
        self.structural['room_floor_roles']['ghost'] = 'floor_dry'
        self.assertIn(dict(code='unexpected_structural_role', location=role),
                      self.compile()['issues'])

    def test_registered_wall_still_requires_identity_and_unchanged_suite(self):
        role = self.add_wall()
        plan = self.compile()
        self.structural['roles'][role].pop('material_revision')
        report = self.audit(plan)
        self.assertIn(dict(code='selected_identity_unknown', location=f'{role}/material_revision',
                           blocking=True),
                      report['unknowns'])
        self.assertIn(dict(code='selected_suite_mismatch', location=role), report['issues'])
        self.assertFalse(report['passed'])


if __name__ == '__main__':
    unittest.main()
