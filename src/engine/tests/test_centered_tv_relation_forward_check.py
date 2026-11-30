"""Propagate a centered surface TV's exact facing necessities before recursion."""
import copy
import importlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(NATIVE), str(NATIVE.parent)]
import joint_layout as joint


class CenteredTVForwardCheckTests(unittest.TestCase):
    def setUp(self):
        self.parent = dict(entity_id='console', role='media_console', center_xy_m=[0., 0.],
                           yaw_deg=0., canonical_front_axis='+Y', dimensions_m=[1., .4, .7])
        self.tv = dict(entity_id='tv', role='television', support_entity_id='console',
                       support_relation='on_top', yaw_deg=0., dimensions_m=[.8, .2, .5])
        self.candidate = dict(canonical_front_axis='+Y')
        self.request = dict(functional_layout_policy='source_attributes_v1', support_region_policy='mesh_union')

    def check(self, assigned, relations, *, candidates=None, constraints=None):
        return joint.centered_tv_relation_errors(self.parent, assigned,
            [(self.tv, candidates or [self.candidate])], relations, self.request, constraints)

    def test_projection_checks_reciprocal_faces_with_official_relation_errors(self):
        other = dict(self.parent, entity_id='sofa', center_xy_m=[0., 3.], yaw_deg=180.)
        relation = dict(kind='faces', subject='tv', object='sofa')
        self.parent['yaw_deg'] = 180.
        before = copy.deepcopy((self.parent, self.tv, self.candidate, other, relation))
        self.assertEqual(self.check({'sofa': other}, [relation]),
                         [dict(reason='centered_tv_relation_forward_check', relation=relation)])
        self.assertEqual((self.parent, self.tv, self.candidate, other, relation), before)

    def test_permitted_five_degree_tv_alignment_can_rescue_parent_front(self):
        angle = math.radians(58.)
        other = dict(self.parent, entity_id='sofa', center_xy_m=[3*math.cos(angle), 3*math.sin(angle)])
        self.tv['contract_yaw_deg'] = -4.
        relation = dict(kind='faces', subject='tv', object='sofa', tolerance_deg=30.)
        exact_parent_front = dict(self.parent, entity_id='tv')
        self.assertTrue(joint.relation_errors(dict(tv=exact_parent_front, sofa=other), [relation]))
        self.assertEqual(self.check({'sofa': other}, [relation]), [])

    def test_functional_anchor_offset_is_used_in_both_directions(self):
        self.parent['source_functional_layout'] = {'television_support': {'center_xy_m': [1., 0.]}}
        other = dict(self.parent, entity_id='sofa', center_xy_m=[1., 3.], yaw_deg=180.)
        relations = [dict(kind='faces', subject=a, object=b, tolerance_deg=.01)
                     for a, b in [('tv', 'sofa'), ('sofa', 'tv')]]
        self.assertEqual(self.check({'sofa': other}, relations), [])

    def test_custom_tolerance_and_all_native_source_axes_preserve_valid_front(self):
        other = dict(self.parent, entity_id='sofa', center_xy_m=[0., 3.])
        relation = dict(kind='faces', subject='tv', object='sofa', tolerance_deg=.01)
        for axis in ['+X', '-X', '+Y', '-Y']:
            with self.subTest(axis=axis):
                self.assertEqual(self.check({'sofa': other}, [relation], candidates=[dict(canonical_front_axis=axis)]), [])
        other['center_xy_m'] = [.1, 3.]
        self.assertTrue(self.check({'sofa': other}, [relation]))

    def test_mixed_source_axes_preserve_a_valid_shared_front(self):
        other = dict(self.parent, entity_id='sofa', center_xy_m=[0., 3.])
        relation = dict(kind='faces', subject='tv', object='sofa', tolerance_deg=.01)
        candidates = [dict(canonical_front_axis=axis) for axis in ['-X', '-Y', '+X', '+Y']]
        self.assertEqual(self.check({'sofa': other}, [relation], candidates=candidates), [])

    def test_each_unassigned_tv_must_have_a_compatible_projection(self):
        front = dict(self.parent, entity_id='front', center_xy_m=[0., 3.])
        back = dict(self.parent, entity_id='back', center_xy_m=[0., -3.])
        second_tv = dict(self.tv, entity_id='tv2')
        relations = [dict(kind='faces', subject='tv', object='front'),
                     dict(kind='faces', subject='tv2', object='back')]
        domains = [(self.tv, [self.candidate]), (second_tv, [self.candidate])]
        errors = joint.centered_tv_relation_errors(self.parent, dict(front=front, back=back),
                                                   domains, relations, self.request)
        self.assertEqual(errors, [dict(reason='centered_tv_relation_forward_check', relation=relations[1])])
        stats = dict(conflict_evidence=[])
        joint.record_conflict_evidence(stats, 'console', errors, {'console', 'tv', 'tv2', 'front', 'back'})
        self.assertEqual(stats['conflict_evidence'], [dict(entity_id='console',
            entity_ids=['console', 'tv2', 'back'], reason='centered_tv_relation_forward_check', count=1)])

    def test_already_assigned_tv_is_left_to_its_actual_pose(self):
        back = dict(self.parent, entity_id='back', center_xy_m=[0., -3.])
        assigned_tv = dict(self.tv, center_xy_m=[0., -4.], canonical_front_axis='+Y')
        relation = dict(kind='faces', subject='tv', object='back')
        self.assertTrue(self.check(dict(back=back), [relation]))
        self.assertEqual(self.check(dict(back=back, tv=assigned_tv), [relation]), [])

    def sparse_valid_console_search(self, prefilter, *, seconds=10, tick_per_check=0):
        entities = [
            dict(entity_id='sofa', role='sofa', center_xy_m=[3., 4.], yaw_deg=180.,
                 dimensions_m=[1., .5, .8], base_z_m=0.),
            dict(entity_id='console', role='media_console', center_xy_m=[3., 1.], yaw_deg=180.,
                 dimensions_m=[1.2, .4, .7], base_z_m=0.),
            dict(entity_id='tv', role='television', center_xy_m=[3., 1.], yaw_deg=0.,
                 dimensions_m=[.8, .2, .5], base_z_m=.7,
                 support_entity_id='console', support_relation='on_top')]
        for entity in entities:
            entity.update(room_id='living', asset_id=entity['entity_id']+'-native')
        relations = [dict(kind='faces', subject=a, object=b) for a,b in [('sofa','tv'),('tv','sofa')]]
        request = dict(mode='pool', _sha256='a'*64, task_text='Late compatible console', relations=relations,
            furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=[e['asset_id']]) for e in entities],
            search=dict(max_nodes_per_room=8 if not tick_per_check else 1000, max_seconds_per_room=seconds,
                        functional_children_first=True, relation_prefilter=prefilter),
            support_region_policy='mesh_union', floor_cover_policy='legacy',
            functional_layout_policy='source_attributes_v1')
        plan = dict(rooms=[dict(room_id='living', bounds_m=[0.,0.,6.,6.])],
                    wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[])
        candidates = [dict(asset_id=e['asset_id'], role=e['role'], dimensions_m=e['dimensions_m'],
                           asset_sha256='a'*64, runtime_sha256='b'*64,
                           canonical_front_axis='+Y', _surface_feedback={'fixture':True}) for e in entities]
        visits=[];checked=[];now=[0.]
        def positions(entity, candidate, room, plan, assigned, request, **kwargs):
            visits.append(entity['entity_id'])
            pose=dict(entity, canonical_front_axis='+Y', _inner=[.105,.105,5.895,5.895],
                      _access=None, _layout_support_ready=True)
            return ([dict(pose, yaw_deg=180., attempt=i) for i in range(50)]+[dict(pose,yaw_deg=0.,attempt=50)]
                    if entity['entity_id']=='console' else [pose])
        original_check=joint.centered_tv_relation_errors
        def check(parent, assigned, *args):
            checked.append((copy.deepcopy(parent),copy.deepcopy(assigned)))
            now[0]+=tick_per_check
            return original_check(parent,assigned,*args)
        with tempfile.TemporaryDirectory() as temporary, \
                patch('bind_fixed_layout.prepared_candidate',return_value=True), \
                patch('bind_fixed_layout.semantic_match',return_value=True), \
                patch.object(joint,'candidate_suitability',return_value=None), \
                patch.object(joint,'dimension_reason',return_value=None), \
                patch.object(joint,'requires_qualified_front',return_value=False), \
                patch.object(joint,'positions',side_effect=positions), \
                patch('support_regions.errors',return_value=[]), \
                patch.object(joint,'centered_tv_relation_errors',side_effect=check), \
                patch.object(joint.time,'monotonic',side_effect=lambda:now[0]):
            try:
                chosen,_=joint.solve(dict(entities=entities,floor_plan=plan),candidates,request,temporary)
            except joint.JointLayoutFailure:
                chosen={}
            report=json.loads((Path(temporary)/'joint_search_report.json').read_text())
        return report,chosen,visits,checked

    def test_relation_prefilter_reaches_late_valid_parent_without_spending_dynamic_nodes(self):
        report,chosen,visits,checked=self.sparse_valid_console_search(True)
        self.assertTrue(report['passed'], report['rooms'][0])
        stats=report['rooms'][0]
        self.assertEqual(stats['nodes'],3)
        self.assertEqual(stats['relation_prefiltered'],50)
        self.assertEqual(stats['entity_tries'],dict(sofa=1,console=51,tv=1))
        self.assertEqual(chosen['console'][1]['attempt'],50)
        self.assertEqual(visits,['sofa','console','tv'])
        self.assertEqual([p['attempt'] for p,_ in checked],list(range(51)))
        self.assertEqual(stats['conflict_evidence'],[dict(entity_id='console',entity_ids=['console','tv','sofa'],
            reason='centered_tv_relation_forward_check',count=50)])

    def test_disabled_relation_prefilter_preserves_dynamic_node_accounting(self):
        report,chosen,visits,checked=self.sparse_valid_console_search(False)
        self.assertFalse(report['passed'])
        self.assertEqual(report['rooms'][0]['budget_reason'],'max_nodes_per_room')
        self.assertNotIn('relation_prefiltered',report['rooms'][0])
        self.assertNotIn('tv',visits)

    def test_relation_prefilter_still_obeys_room_seconds_budget(self):
        report,chosen,visits,checked=self.sparse_valid_console_search(True,seconds=3,tick_per_check=1)
        self.assertFalse(report['passed'])
        self.assertEqual(report['rooms'][0]['budget_reason'],'max_seconds_per_room')
        self.assertLessEqual(len(checked),3)
        self.assertNotIn('tv',visits)

    def test_relation_prefilter_still_obeys_global_seconds_budget(self):
        deadline_type=joint.SearchDeadline
        for prefilter in [False,True]:
            with self.subTest(relation_prefilter=prefilter), patch.object(joint,'SearchDeadline',
                    side_effect=lambda search,started:deadline_type(dict(search,max_seconds_total=2),started)):
                report,chosen,visits,checked=self.sparse_valid_console_search(
                    prefilter,seconds=100,tick_per_check=1)
            self.assertFalse(report['passed'])
            self.assertEqual(report['rooms'][0]['budget_reason'],'max_seconds_total')
            self.assertLessEqual(len(checked),2)
            self.assertNotIn('tv',visits)

    def test_fixed_legacy_wall_and_unassigned_endpoints_are_left_to_actual_poses(self):
        other = dict(self.parent, entity_id='sofa', center_xy_m=[0., -3.])
        relations = [dict(kind='faces', subject='tv', object='sofa')]
        fixed = SimpleNamespace(fixed={'tv': dict(center_xy_m=[0., -4.], yaw_deg=0.)})
        self.assertEqual(self.check({'sofa': other}, relations, constraints=fixed), [])
        self.assertEqual(self.check({}, relations), [])
        self.request['support_region_policy'] = 'legacy_vertex'
        self.assertEqual(self.check({'sofa': other}, relations), [])
        self.request['support_region_policy'] = 'mesh_union'
        self.tv['support_relation'] = 'wall_mounted'
        self.tv['layout_relation'] = 'wall_mounted'
        self.tv['wall_anchor'] = 'N'
        self.assertEqual(self.check({'sofa': other}, relations), [])

    def test_wrong_facing_parent_does_not_descend_to_television(self):
        sofa = dict(entity_id='sofa', asset_id='sofa-native', role='sofa', room_id='living',
                    center_xy_m=[3., 4.], yaw_deg=180., dimensions_m=[1., .5, .8], base_z_m=0.)
        parent = dict(entity_id='media_console', asset_id='console-native', role='media_console', room_id='living',
                      center_xy_m=[3., 1.], yaw_deg=180., dimensions_m=[1.2, .4, .7], base_z_m=0.)
        tv = dict(entity_id='television', asset_id='tv-native', role='television', room_id='living',
                  center_xy_m=[3., 1.], yaw_deg=180., dimensions_m=[.8, .2, .5], base_z_m=.7,
                  support_entity_id='media_console', support_relation='on_top')
        entities = [sofa, parent, tv]
        relations = [dict(kind='faces', subject='sofa', object='television'),
                     dict(kind='faces', subject='television', object='sofa')]
        request = dict(mode='pool', _sha256='a' * 64, task_text='Reciprocal TV-facing fixture',
                       furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=[e['asset_id']]) for e in entities],
                       relations=relations, search=dict(max_nodes_per_room=100, max_seconds_per_room=10,
                       functional_children_first=True), support_region_policy='mesh_union', floor_cover_policy='legacy',
                       functional_layout_policy='source_attributes_v1')
        room = dict(room_id='living', bounds_m=[0., 0., 6., 6.])
        plan = dict(rooms=[room], wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[])
        candidates = [dict(asset_id=e['asset_id'], role=e['role'], dimensions_m=e['dimensions_m'],
                           canonical_front_axis='+Y', _surface_feedback={'fixture': True}) for e in entities]
        visits = []
        def positions(entity, candidate, room, plan, assigned, request, **kwargs):
            visits.append(entity['entity_id'])
            if entity['entity_id'] == 'television':
                return []
            return [dict(entity, canonical_front_axis='+Y', _inner=[.105, .105, 5.895, 5.895],
                         _access=None, _layout_support_ready=True)]
        with tempfile.TemporaryDirectory() as temporary, \
                patch('bind_fixed_layout.prepared_candidate', return_value=True), \
                patch('bind_fixed_layout.semantic_match', return_value=True), \
                patch.object(joint, 'candidate_suitability', return_value=None), \
                patch.object(joint, 'dimension_reason', return_value=None), \
                patch.object(joint, 'requires_qualified_front', return_value=False), \
                patch.object(joint, 'positions', side_effect=positions):
            with self.assertRaises(joint.JointLayoutFailure):
                joint.solve(dict(entities=entities, floor_plan=plan), candidates, request, temporary)
            report = json.loads((Path(temporary) / 'joint_search_report.json').read_text())
        self.assertNotIn('television', visits, 'The parent already fixes every possible TV front away from the sofa')
        self.assertIn('centered_tv_relation_forward_check', report['rooms'][0]['rejections'])


if __name__ == '__main__':
    unittest.main()
