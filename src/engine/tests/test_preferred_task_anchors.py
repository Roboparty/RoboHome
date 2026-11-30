import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from task_scene_setup import preferred_task_anchors

NATIVE = ROOT.parent / 'deliveries/RP-RoboHavenGen-mainline/releases/wholehouse-v25/engine/source/scripts/internal/scene_generation/real_assets'
if not NATIVE.is_dir():
    NATIVE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(NATIVE))
from joint_layout import compile_relations, front_vector, relation_errors
from functional_layout import requires_wall_back
from functional_asset_policy import seating_boundary, errors as functional_errors
from functional_asset_policy import constrain_tv_points
from functional_front_policy import has_facing_relation


class PreferredTaskAnchorsTests(unittest.TestCase):
    def request(self):
        roles = dict(sofa='sofa', media_console='cabinet', television='television',
                     coffee_table='coffee_table', cup='cup', lamp='lamp')
        entities = [dict(entity_id=eid, role=role, room_id='living')
                    for eid, role in roles.items()]
        entities[2]['supported_by_entity_id'] = 'media_console'
        entities.append(dict(entity_id='bed', role='bed', room_id='master', marker=42))
        return dict(entities=entities, search={'max_nodes_per_room': 80000},
                    relations=[dict(kind='distance', subject='coffee_table', object='sofa',
                                    minimum_m=.9, maximum_m=1.2)])

    def test_new_anchors_preserve_support_budget_and_unrelated_entities(self):
        request = self.request()
        original = copy.deepcopy(request)
        result = preferred_task_anchors(request)
        rows = {e['entity_id']: e for e in result['entities']}
        self.assertEqual(request, original)
        self.assertEqual(result['search'], original['search'])
        self.assertEqual(rows['bed'], original['entities'][-1])
        self.assertEqual(rows['coffee_table']['preferred_center_xy_m'], [3.9, 3.])
        self.assertEqual(rows['cup']['preferred_center_xy_m'], [3.9, 2.8])
        self.assertEqual(rows['media_console']['preferred_center_xy_m'], [3.9, .315])
        self.assertEqual(rows['television']['supported_by_entity_id'], 'media_console')
        self.assertEqual(rows['sofa']['wall_anchor'], 'N')
        self.assertEqual(rows['media_console']['wall_anchor'], 'S')
        self.assertFalse(requires_wall_back(rows['sofa']))
        self.assertFalse(requires_wall_back(rows['media_console']))
        self.assertEqual(preferred_task_anchors(result), result)

    def test_native_relations_accept_opposed_fronts_and_reject_wrong_front(self):
        request = preferred_task_anchors(self.request())
        entities = [dict(e, center_xy_m=e.get('preferred_center_xy_m', [0., 0.]),
                         yaw_deg=e.get('preferred_yaw_deg', 0.), canonical_front_axis='+Y',
                         dimensions_m=[1., .5, .5])
                    for e in request['entities']]
        # The actual sofa uses -Y: contract 180 + 90 - (-90) = source yaw 0.
        sofa = next(e for e in entities if e['entity_id'] == 'sofa')
        sofa.update(canonical_front_axis='-Y', yaw_deg=(sofa['yaw_deg'] + 180.) % 360.)
        poses = {e['entity_id']: e for e in entities}
        relations = compile_relations(entities, request)
        self.assertEqual(relation_errors(poses, relations), [])
        distance = next(r for r in relations if r['kind'] == 'distance')
        self.assertEqual((distance['minimum_m'], distance['maximum_m']), (1.4, 1.6))
        self.assertLess(front_vector(poses['sofa'])[1], -.99)
        self.assertGreater(front_vector(poses['media_console'])[1], .99)
        poses['television']['yaw_deg'] = 180.
        self.assertTrue(relation_errors(poses, relations))

    def test_no_unique_front_console_is_not_subject_to_a_faces_gate(self):
        request = self.request()
        next(e for e in request['entities'] if e['entity_id'] == 'media_console')['front_target_entity_id'] = 'sofa'
        result = preferred_task_anchors(request)
        rows = {e['entity_id']: e for e in result['entities']}
        compiled = dict(result, relations=compile_relations(result['entities'], result))
        self.assertFalse(has_facing_relation(compiled, rows['media_console']))
        self.assertNotIn('front_target_entity_id', rows['media_console'])
        self.assertEqual(rows['television']['front_target_entity_id'], 'sofa')
        self.assertTrue(has_facing_relation(compiled, rows['television']))
        parent = dict(rows['media_console'], center_xy_m=[3.9, .315],
                      yaw_deg=0., canonical_front_axis='+Y')
        tv = dict(rows['television'], yaw_deg=0., canonical_front_axis='+Y')
        self.assertTrue(constrain_tv_points(tv, tv, parent, [[3.9, .315]], front_vector))
        tv['yaw_deg'] = 180.
        self.assertEqual(constrain_tv_points(tv, tv, parent, [[3.9, .315]], front_vector), [])

    def test_seating_policy_uses_explicit_north_boundary(self):
        request = preferred_task_anchors(self.request())
        sofa = next(e for e in request['entities'] if e['entity_id'] == 'sofa')
        room = dict(room_id='living', bounds_m=[0., 0., 8.6, 5.5])
        plan = dict(rooms=[room])
        self.assertEqual(seating_boundary(dict(sofa, center_xy_m=sofa['preferred_center_xy_m']), room, plan),
                         ('N', 'declared_scene_boundary'))
        pose = dict(sofa, center_xy_m=sofa['preferred_center_xy_m'],
                    canonical_front_axis='+Y', yaw_deg=sofa['preferred_yaw_deg'],
                    seating_back_wall='N', source_functional_layout={
                        'seating': {'face_room_interior': True, 'backrest_to_layout_boundary': True}})
        self.assertEqual(functional_errors(pose, {}, plan, front_vector), [])
        pose['yaw_deg'] = 0.
        self.assertTrue(functional_errors(pose, {}, plan, front_vector))


if __name__ == '__main__':
    unittest.main()
