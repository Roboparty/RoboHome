"""Every adult bedroom accepts beds from 1.2 m wide; the master still prefers 1.8 m."""
import unittest

import furnishing_suitability as fs


class BedWidthPolicyTests(unittest.TestCase):
    def requirements(self, room):
        policy = fs._policy({}, {})
        entity = dict(entity_id='bed', category='bed', room_id=room['room_id'])
        return fs._requirements(entity, room, {}, policy)

    def test_master_bed_minimum_is_1_2_m_and_target_unchanged(self):
        req = self.requirements(dict(room_id='master', room_type='master_bedroom', dimensions_m=[4.5, 4., 3.]))
        self.assertEqual(req['min_width_m'], 1.2)
        self.assertEqual(req['target_width_m'], 1.8)

    def test_other_bedroom_unchanged(self):
        req = self.requirements(dict(room_id='guest', dimensions_m=[4., 3.5, 3.]))
        self.assertEqual((req['min_width_m'], req['target_width_m']), (1.2, 1.5))

    def test_explicit_request_still_overrides_the_default(self):
        request = dict(constraints=dict(furnishing=dict(suitability=dict(master_bed_min_width_m=1.6))))
        self.assertEqual(fs._policy({}, request)['master_bed_min_width_m'], 1.6)


if __name__ == '__main__':
    unittest.main(verbosity=2)
