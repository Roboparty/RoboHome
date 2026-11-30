"""Exercise the real native geometry implementation, not a bbox surrogate."""
import copy
import gzip
import json
from pathlib import Path
import unittest
from unittest import mock

from furnishing_support_precheck import check_supported_pair, precheck_supported_pairs


def parent(width=.5, depth=.5, asset_id='table'):
    x,y=width/2,depth/2
    return dict(asset_id=asset_id,asset_sha256=asset_id,runtime_sha256=asset_id,
        canonical_transform=[1]*16,canonical_front_axis='+Y',dimensions_m=[width,depth,.5],
        source_support_plane_offset_m=.5,source_support_plane_evidence={
            'height_m':.5,'bbox_m':[[-x,-y,.5],[x,y,.5]],'evidence_sha256':f'{asset_id}:{width}:{depth}'})


def child(width=.2, depth=.2, asset_id='lamp'):
    x,y=width/2,depth/2
    return dict(asset_id=asset_id,canonical_front_axis='+Y',dimensions_m=[width,depth,.4],
        _layout_contact_hull=[[-x,-y],[x,-y],[x,y],[-x,y]],_layout_support_ready=True)


def entities(room='room'):
    return [dict(entity_id='table',room_id=room,role='side_table',yaw_deg=0),
        dict(entity_id='lamp',room_id=room,role='lamp',yaw_deg=0,
            support_relation='on_top',supported_by_entity_id='table',requirements={'native_asset_required':True})]


class SupportedPairTests(unittest.TestCase):
    def test_large_contact_rejected_and_real_alternative_retained(self):
        es=entities();pool={'table':[parent(.3,.3)],'lamp':[child(.6,.6,'large'),child(.2,.2,'small')]}
        before=copy.deepcopy((es,pool))
        result=precheck_supported_pairs(es,pool)
        self.assertEqual([p['status'] for p in result['pairs']],['incompatible','feasible'])
        self.assertEqual(result['allowed_candidate_indices_by_entity']['lamp'],[1])
        self.assertEqual(result['allowed_candidate_indices_by_entity']['table'],[0])
        self.assertEqual((es,pool),before)

    def test_rotation_preserves_native_fit(self):
        result=check_supported_pair(entities()[0],parent(.3,.6),entities()[1],child(.5,.2))
        self.assertEqual(result['status'],'feasible')
        self.assertIn(round(result['witness']['relative_yaw_deg'])%180,[90])

    def test_visual_body_bbox_does_not_replace_measured_contact(self):
        c=child();c['dimensions_m']=[1,1,.4]
        self.assertEqual(check_supported_pair(entities()[0],parent(),entities()[1],c)['status'],'feasible')

    def test_unknown_measurement_falls_through(self):
        p=parent();p.pop('source_support_plane_evidence');p.pop('source_support_plane_offset_m')
        result=precheck_supported_pairs(entities(),{'table':[p],'lamp':[child(1,1)]})
        self.assertEqual(result['pairs'][0]['status'],'unknown')
        self.assertEqual(result['allowed_candidate_indices_by_entity']['lamp'],[0])

    def test_no_feasible_pair_keeps_requirements_and_requests_alternatives(self):
        es=entities();result=precheck_supported_pairs(es,{'table':[parent(.3,.3)],'lamp':[child(1,1)]})
        self.assertEqual(result['relations'][0]['status'],'needs_alternatives')
        self.assertEqual(result['allowed_candidate_indices_by_entity'],{'table':[0],'lamp':[0]})
        self.assertTrue(es[1]['requirements']['native_asset_required'])

    def test_pinned_candidate_is_retained(self):
        result=precheck_supported_pairs(entities(),{'table':[parent(.3,.3)],'lamp':[child(1,1),child()]},pinned_entity_ids={'lamp'})
        self.assertEqual(result['allowed_candidate_indices_by_entity']['lamp'],[0,1])

    def test_room_parent_mismatch_is_unknown(self):
        es=entities();es[0]['room_id']='other'
        result=precheck_supported_pairs(es,{'table':[parent()],'lamp':[child(1,1)]})
        self.assertEqual(result['pairs'][0]['status'],'unknown')
        self.assertEqual(result['pairs'][0]['reason'],'parent_room_mismatch')

    def test_completed_retest_reproduces_empty_native_support_domain(self):
        fixture=json.loads((Path(__file__).resolve().parents[1] / 'tests/fixtures/support_pair_completed_retest.json').read_text())
        p,c=fixture['candidates']
        result=check_supported_pair(entities()[0],p,entities()[1],c)
        self.assertEqual(fixture['conflict']['rejections']['no_native_pose_domain'],198)
        self.assertEqual(result['status'],'incompatible')
        self.assertEqual(result['reason'],'empty_native_support_pose_domain')

    def test_real_alternatives_from_both_completed_bedrooms_are_retained(self):
        fixture_path=Path(__file__).resolve().parents[1] / 'tests/fixtures/support_pair_completed_success.json.gz'
        with gzip.open(fixture_path,'rt') as stream:fixture=json.load(stream)
        failure=json.loads((Path(__file__).resolve().parents[1] / 'tests/fixtures/support_pair_completed_retest.json').read_text())
        for pair in fixture['pairs']:
            es=entities(pair['room_id'])
            result=precheck_supported_pairs(es,{'table':[failure['candidates'][0],pair['parent']],
                'lamp':[failure['candidates'][1],pair['child']]})
            self.assertIn(1,result['allowed_candidate_indices_by_entity']['table'])
            self.assertIn(1,result['allowed_candidate_indices_by_entity']['lamp'])
            self.assertEqual(result['pairs'][-1]['status'],'feasible')

    def test_repeated_parent_is_not_pruned_independently_between_children(self):
        es=entities();es.append(dict(es[1],entity_id='other_lamp'))
        result=precheck_supported_pairs(es,{'table':[parent(.3,.6,'narrow'),parent(.6,.3,'wide')],
            'lamp':[child(.2,.5)],'other_lamp':[child(.5,.2)]})
        self.assertTrue(result['allowed_candidate_indices_by_entity']['table'])

    def test_missing_sample_witness_alone_cannot_reject_a_possible_pair(self):
        import sys
        check_supported_pair(entities()[0],parent(),entities()[1],child())
        with mock.patch.object(sys.modules['support_regions'],'feasible_centers',return_value=[]):
            result=check_supported_pair(entities()[0],parent(),entities()[1],child())
        self.assertEqual(result['status'],'unknown')

    def test_multiple_relations_keep_shared_endpoint_alternatives(self):
        es=entities();es.append(dict(es[1],entity_id='other_lamp'))
        def checked(pe,pc,ce,cc,**kwargs):
            return {'status':'feasible' if (pc['asset_id']=='first')==(ce['entity_id']=='lamp') else 'incompatible'}
        with mock.patch('furnishing_support_precheck.check_supported_pair',side_effect=checked):
            result=precheck_supported_pairs(es,{'table':[parent(asset_id='first'),parent(asset_id='second')],
                'lamp':[child()],'other_lamp':[child()]})
        self.assertEqual(result['allowed_candidate_indices_by_entity']['table'],[0,1])

    def test_corrupt_feedback_is_unknown(self):
        p=parent();p['_surface_feedback']={'identity':{},'triangles_xyz_m':[[0]],'upward_planes':[]}
        self.assertEqual(check_supported_pair(entities()[0],p,entities()[1],child())['status'],'unknown')


if __name__=='__main__':unittest.main()
