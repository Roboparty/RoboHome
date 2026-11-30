"""Native conflict history survives backtracking without retaining pose logs."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import joint_layout as joint


class JointConflictEvidenceTests(unittest.TestCase):
    def assert_search_history(self,layout_parent=False):
        entities=[dict(entity_id=eid,asset_id='asset-'+eid,role='lamp',room_id='master',
            dimensions_m=[.2,.2,.2],center_xy_m=[1,1],yaw_deg=0,base_z_m=0)
            for eid in ('bed','bedroom_1_lamp','other_bedside_surface')]
        if layout_parent:
            entities[1].update(_layout_parent_id='bed',_layout_targets=['other_bedside_surface','foreign_room_entity'])
        else:
            entities[1]['support_entity_id']='bed'
        entities.append(dict(entities[0],entity_id='foreign_room_entity',asset_id='foreign_asset',room_id='other_room'))
        manifest=dict(entities=entities,floor_plan=dict(rooms=[dict(room_id='master',bounds_m=[0,0,5,5]),
            dict(room_id='other_room',bounds_m=[5,0,10,5])],
            wall_height_m=3.,wall_thickness_m=.2,doors=[],windows=[]))
        request=dict(mode='pool',_sha256='a'*64,task_text='Conflict evidence only',
            furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['asset_id']]) for e in entities],
            search=dict(max_nodes_per_room=1000,max_seconds_per_room=10),
            support_region_policy='legacy_vertex',floor_cover_policy='legacy')
        candidates=[dict(asset_id=e['asset_id'],dimensions_m=e['dimensions_m'],category='lamp',canonical_front_axis='+Y')
                    for e in entities]
        trace=[]
        def positions(entity,candidate,room,plan,assigned,request,**kwargs):
            eid=entity['entity_id'];trace.append((eid,assigned.get('bed',{}).get('branch')))
            if eid=='bed':
                return [dict(entity,branch=i) for i in range(63)]
            if eid=='bedroom_1_lamp' and assigned['bed']['branch']<62:
                return []
            return [dict(entity,attempt=i) for i in range(12 if eid=='other_bedside_surface' else 1)]
        def errors(pose,assigned,*args):
            if pose['entity_id']!='other_bedside_surface': return []
            return [dict(reason='furniture_collision',other='bed',
                detail=dict(parent_entity_id='bedroom_1_lamp',entity_ids=['foreign_room_entity'],
                            asset_id='unknown-asset',path=_fixture_path('unknown/bedroom_1_lamp')))]
        def ready(entity,assigned):
            return (entity['entity_id']=='bed' or 'bed' in assigned) and (
                entity['entity_id']!='other_bedside_surface' or 'bedroom_1_lamp' in assigned)
        with tempfile.TemporaryDirectory() as temporary, \
                patch('bind_fixed_layout.prepared_candidate',return_value=True), \
                patch('bind_fixed_layout.semantic_match',return_value=True), \
                patch.object(joint,'candidate_suitability',return_value=None), \
                patch.object(joint,'dimension_reason',return_value=None), \
                patch.object(joint,'support_mode',return_value=None), \
                patch.object(joint,'positions',side_effect=positions), \
                patch.object(joint,'placement_errors',side_effect=errors), \
                patch('functional_layout.dependency_ready',side_effect=ready), \
                patch('functional_layout.order_priority',return_value=0):
            with self.assertRaises(joint.JointLayoutFailure):
                joint.solve(manifest,candidates,request,temporary)
            report=json.loads((Path(temporary)/'joint_search_report.json').read_text())
        stats=report['rooms'][0]
        self.assertEqual(stats['last_conflict']['entity_id'],'other_bedside_surface')
        self.assertEqual(stats['rejections'],{'no_native_pose_domain':62,'furniture_collision':12})
        self.assertEqual(stats['nodes'],76)
        self.assertEqual(stats['backtracks'],64)
        self.assertFalse(stats['budget_exhausted'])
        self.assertEqual(trace,[('bed',None)]+[('bedroom_1_lamp',i) for i in range(63)]+[('other_bedside_surface',62)])
        self.assertEqual(stats['conflict_evidence'],[
            dict(entity_id='bedroom_1_lamp',entity_ids=['bedroom_1_lamp','bed']+(['other_bedside_surface'] if layout_parent else []),
                 reason='no_native_pose_domain',count=62),
            dict(entity_id='other_bedside_surface',entity_ids=['other_bedside_surface','bed','bedroom_1_lamp'],
                 reason='furniture_collision',count=12)])

    def test_early_support_conflicts_remain_counted_after_later_other_surface_failure(self):
        self.assert_search_history()

    def test_zero_pose_domain_retains_layout_parent_and_targets_with_room_filter(self):
        self.assert_search_history(layout_parent=True)

    def test_entity_references_are_scoped_to_declared_ids_and_semantic_fields(self):
        stats={'conflict_evidence':[]}
        known={'actor','bed','lamp','other'}
        error=dict(reason='entity_relation',entity_id='lamp',relation=dict(subject='bed',object='other'),
            detail=dict(parent_entity_id='bed',entity_ids=['lamp','not-an-entity'],
                        asset_id='other',path='bed',source='lamp',message='actor'),
            asset_id='not-an-entity',path=_fixture_path('asset/lamp'))
        original=copy.deepcopy(error)
        joint.record_conflict_evidence(stats,'actor',[error],known)
        joint.record_conflict_evidence(stats,'actor',[dict(reason='entity_relation',other='lamp')],known)
        self.assertEqual(stats['conflict_evidence'],[
            dict(entity_id='actor',entity_ids=['actor','lamp','bed','other'],reason='entity_relation',count=1),
            dict(entity_id='actor',entity_ids=['actor','lamp'],reason='entity_relation',count=1)])
        self.assertEqual(error,original)
        filtered={'conflict_evidence':[]}
        joint.record_conflict_evidence(filtered,'actor',[dict(reason='opening',opening_id='lamp',asset_id='bed',
            source_path='other',other='unknown',detail=dict(path='bed',asset_id='other'))],known)
        self.assertEqual(filtered['conflict_evidence'][0]['entity_ids'],['actor'])

    def test_completion_errors_without_actor_only_count_declared_entity_references(self):
        stats={'conflict_evidence':[]}
        known={'bed','lamp'}
        joint.record_conflict_evidence(stats,None,[dict(reason='entity_relation',relation=dict(subject='bed',object='lamp'))],known)
        joint.record_conflict_evidence(stats,None,[dict(reason='entity_relation',relation=dict(subject='lamp',object='bed'))],known)
        joint.record_conflict_evidence(stats,None,[dict(reason='no_entity',asset_id='bed',path='lamp')],known)
        self.assertEqual(stats['conflict_evidence'],[
            dict(entity_ids=['bed','lamp'],reason='entity_relation',count=2)])

    def test_same_participants_in_another_order_aggregate_without_inflating_other_pairs(self):
        stats={'conflict_evidence':[]}
        known={'actor','bed','lamp'}
        joint.record_conflict_evidence(stats,'actor',[dict(reason='collision',entity_ids=['lamp','bed'])],known)
        joint.record_conflict_evidence(stats,'actor',[dict(reason='collision',entity_ids=['bed','lamp'])],known)
        joint.record_conflict_evidence(stats,'actor',[dict(reason='collision',other='lamp')],known)
        self.assertEqual(stats['conflict_evidence'],[
            dict(entity_id='actor',entity_ids=['actor','lamp','bed'],reason='collision',count=2),
            dict(entity_id='actor',entity_ids=['actor','lamp'],reason='collision',count=1)])

    def test_counts_are_exact_per_participant_set_and_bounded_by_entities_not_poses(self):
        stats={'conflict_evidence':[]}
        for i in range(10000):
            joint.record_conflict_evidence(stats,'actor',[dict(reason='furniture_collision',other=('bed' if i%2 else 'lamp'),
                center_xy_m=[i,i],asset_id=str(i))],{'actor','bed','lamp'})
        self.assertEqual(stats['conflict_evidence'],[
            dict(entity_id='actor',entity_ids=['actor','lamp'],reason='furniture_collision',count=5000),
            dict(entity_id='actor',entity_ids=['actor','bed'],reason='furniture_collision',count=5000)])

if __name__=='__main__':unittest.main()
