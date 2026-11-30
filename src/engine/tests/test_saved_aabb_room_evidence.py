"""Saved-mesh broad-phase proofs retain all final room-evidence gates."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from engine import geometry_validation as geometry
from engine import room_program as room


class SavedAabbRoomEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manifest = dict(task_kind='scene_generation',
            floor_plan=dict(rooms=[dict(room_id='r', room_type='bedroom', bounds_m=[0,0,5,5])], doors=[]),
            entities=[dict(entity_id=eid, room_id='r', role='wardrobe', asset_id=eid,
                center_xy_m=[x+.5,1.5], yaw_deg=0., base_z_m=0., dimensions_m=[1,1,1],
                world_bbox_m=[[x,1,0],[x+1,2,1]],
                footprint_polygon_xy_m=[[x-.00001,1],[x+1.00001,1],[x+1.00001,2],[x-.00001,2]])
                for eid,x in [('a',1.),('b',2.)]])
        request=dict(mode='locked',task_kind='scene_generation',furniture=[
            dict(entity_id=e['entity_id'],asset_id=e['asset_id']) for e in self.manifest['entities']])
        self.program=room.compile_room_program(self.manifest,request)
        self.entities={e['entity_id']:e for e in self.manifest['entities']}
        self.evidence=dict(schema=geometry.SCHEMA,status='measured',complete=True,pending_fields=[],
            inputs_unchanged=True,physical_qualified=False,whole_task_acceptance=False,
            collision_method='manifold3d_solid_intersection',diagnostics=[],
            entity_readbacks={eid:{k:copy.deepcopy(row[k]) for k in
                ('world_bbox_m','center_xy_m','yaw_deg','base_z_m','dimensions_m')}
                for eid,row in self.entities.items()},
            pair_checks=[dict(left='a',right='b',passed=True,complete=True,status='measured',
                overlap_volume_m3=0.,method='saved_mesh_aabb_separation')])
        paths=[self.root/n for n in ('manifest.json','scene.blend','meshes.json.gz')]
        paths[0].write_text(json.dumps(self.manifest))
        paths[1].write_bytes(b'saved scene fixture')
        paths[2].write_bytes(b'saved meshes fixture')
        pins={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        self.evidence.update(manifest_fingerprint=geometry.fingerprint(self.manifest),
            manifest_sha256=pins[str(paths[0])],scene_sha256=pins[str(paths[1])],input_sha256=pins,
            provenance=dict(scene_path=str(paths[1]),scene_sha256=pins[str(paths[1])],
                mesh_path=str(paths[2]),mesh_sha256=pins[str(paths[2])]))

    def clear(self,evidence=None):
        return room._exact_pair_clear('a','b',self.entities,evidence or self.evidence)

    def occupancy(self,evidence=None):
        report=room.evaluate_room_program(self.manifest,self.program,
            geometry_evidence=evidence or self.evidence)
        return [x for x in report['issues'] if x['code']=='occupancy_conflict']

    def test_explicit_zero_volume_saved_aabb_proof_resolves_polygon_conflict(self):
        self.assertTrue(self.clear())
        self.assertFalse(self.occupancy())
        self.assertTrue(self.occupancy(dict(self.evidence,pair_checks=[])))

    def test_failed_incomplete_unmeasured_missing_or_nonzero_aabb_proofs_rejected(self):
        for field,value in [('passed',False),('complete',False),('status','pending'),
                            ('overlap_volume_m3',1e-16),('overlap_volume_m3',-1e-16),
                            ('overlap_volume_m3',True),('method','unknown')]:
            with self.subTest(field=field,value=value):
                evidence=copy.deepcopy(self.evidence)
                evidence['pair_checks'][0][field]=value
                self.assertFalse(self.clear(evidence))
                self.assertTrue(self.occupancy(evidence))
        for field in ('passed','complete','status','overlap_volume_m3'):
            with self.subTest(missing=field):
                evidence=copy.deepcopy(self.evidence);evidence['pair_checks'][0].pop(field)
                self.assertFalse(self.clear(evidence))

    def test_duplicate_pair_collision_diagnostic_and_pose_mismatch_rejected(self):
        for kind in ('duplicate','diagnostic','pose'):
            with self.subTest(kind=kind):
                evidence=copy.deepcopy(self.evidence)
                if kind=='duplicate':evidence['pair_checks']*=2
                elif kind=='diagnostic':evidence['diagnostics']=[dict(code='collision',entity_ids=['a','b'])]
                else:evidence['entity_readbacks']['a']['yaw_deg']=90.
                self.assertFalse(self.clear(evidence))

    def test_stale_saved_inputs_and_manifest_cannot_clear_overlap(self):
        evidence=copy.deepcopy(self.evidence);evidence['manifest_fingerprint']='0'*64
        self.assertTrue(self.occupancy(evidence))
        (self.root/'scene.blend').write_bytes(b'changed scene')
        self.assertTrue(self.occupancy())

    def test_manifold_legacy_defaults_and_tolerated_depth_unchanged(self):
        evidence=copy.deepcopy(self.evidence);pair=evidence['pair_checks'][0]
        pair['method']='manifold3d_solid_intersection'
        self.assertTrue(self.clear(evidence))
        pair.pop('complete');pair.pop('status');pair.pop('method')
        self.assertTrue(self.clear(evidence))
        pair.update(overlap_volume_m3=1e-5,overlap_equivalent_depth_m=1e-6,penetration_tolerance_m=1e-4)
        self.assertTrue(self.clear(evidence))
        pair['overlap_equivalent_depth_m']=.01
        self.assertFalse(self.clear(evidence))


if __name__=='__main__':
    unittest.main()
