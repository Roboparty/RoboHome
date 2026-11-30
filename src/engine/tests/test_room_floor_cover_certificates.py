"""Room overlap requires a current full geometry certificate, not annotations."""
import copy,hashlib,json,sys
from pathlib import Path
import unittest
sys.path[:0]=[str(Path(__file__).resolve().parents[2]),str(Path(__file__).resolve().parent)]
import test_room_geometry_evidence as geometry_fixtures
from test_room_geometry_evidence import sha
from engine import room_program as room

class RoomFloorCoverCertificatesTests(unittest.TestCase):
 def setUp(self):
  self.fixture=geometry_fixtures.RoomGeometryEvidenceTests(methodName='runTest');self.fixture.setUp();self.addCleanup(self.fixture.temp.cleanup)
  f=self.fixture
  cover=f.entity('cover',[1.,1.,0.],[4.,4.,.002]);cover['role']='rug'
  chair=f.entity('chair',[2.,2.,0.],[3.,3.,1.]);chair['role']='cabinet'
  cover.update(pool_candidate_key='measured-cover-record',asset_sha256='a'*64,runtime_sha256='b'*64,canonical_transform=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.])
  f.manifest['entities']=[cover,chair]
  f.program=room.compile_room_program(f.manifest,dict(mode='locked',furniture=[dict(entity_id=e['entity_id'],asset_id=e['asset_id']) for e in f.manifest['entities']]))
  f.evidence=f.receipt();e=f.evidence
  e.update(full_geometry_complete=True,full_geometry_passed=True,full_scope_qualified=True,full_pending_fields=[],skipped_checks=[],skipped_pending_fields=[])
  e['provenance']['mesh_fingerprint']='d'*64
  e['entity_checks']={r['entity_id']:{k:True for k in ('solid_complete','contact_complete','contact_passed','collision_complete','collision_passed','geometry_complete','geometry_passed','full_geometry_complete','full_geometry_passed')} for r in f.manifest['entities']}
  for contact in e['contact_checks']:contact.update(support_type='floor',complete=True,status='measured',pending_fields=[])
  source=f.root/'source_contact.json';source.write_text(json.dumps({'schema':'rhg.layout_surface_feedback.v1','records':{cover['pool_candidate_key']:{'identity':{k:cover[k] for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform')}}}}))
  e['input_sha256'][str(source)]=sha(source)
  cert=dict(schema='rhg.permitted_floor_cover_contact.v1',policy_revision='thin-floor-cover-common-floor-v1',kind='thin_floor_cover_common_floor_contact',complete=True,passed=True,physical_qualified=False,entity_ids=['chair','cover'],floor_cover_entity_id='cover',furniture_entity_id='chair',room_id='room',overlap_volume_m3=.002,scene_sha256=e['scene_sha256'],manifest_fingerprint=e['manifest_fingerprint'],mesh_fingerprint=e['provenance']['mesh_fingerprint'],source_evidence_path=str(source),source_evidence_sha256=sha(source),source_identity={k:cover[k] for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform')},common_floor_z_m=0.,common_floor_mesh_names=['floor__room'],permitted_band_m=[0.,.005],intersection_z_range_m=[0.,.002],floor_support_proofs=[dict(entity_id=eid,support_type='floor',support_entity_id=None,complete=True,passed=True,actual_bottom_z_m=0.,common_floor_mesh_names=['floor__room']) for eid in ['chair','cover']])
  for proof in cert['floor_support_proofs']:
   proof['bottom_contact_geometry_proof']=dict(method='complete_saved_triangle_minimum_plane_points_edges_faces_covered',complete=True,passed=True,actual_bottom_z_m=0.,contact_geometry_kind='GeometryCollection',uncovered_geometry_empty=True,common_floor_mesh_names=['floor__room'])
  self.cert=cert;self.seal()
 def seal(self):
  cert=self.cert;cert.pop('certificate_id',None);cert['certificate_id']=room._fingerprint(cert)
  e=self.fixture.evidence;e['permitted_floor_cover_contacts']=[cert]
  e['pair_checks']=[dict(left='chair',right='cover',overlap_volume_m3=.002,complete=True,passed=True,status='measured',method='manifold3d_solid_intersection',permitted_contact=True,permitted_contact_certificate_id=cert['certificate_id'])]
 def evaluate(self):return self.fixture.evaluate()
 def conflicts(self):return [r for r in self.evaluate()['issues'] if r['code']=='occupancy_conflict']
 def test_current_full_geometry_certificate_resolves_only_its_positive_overlap(self):
  before=copy.deepcopy((self.fixture.manifest,self.fixture.evidence))
  report=self.evaluate()
  self.assertTrue(report['passed'],report)
  self.assertEqual(report['permitted_floor_cover_contacts'],[self.cert])
  self.assertFalse(report['physical_qualified'])
  self.assertEqual((self.fixture.manifest,self.fixture.evidence),before)
 def test_complete_minimum_plane_geometry_proof_supports_nonflat_bottom(self):
  contact=next(c for c in self.fixture.evidence['contact_checks'] if c['entity_id']=='cover')
  for key in ('flat_contact_region_checked','unsupported_area_m2','support_coverage'):contact.pop(key,None)
  self.assertTrue(self.evaluate()['passed'],self.evaluate())
 def test_nonflat_bottom_still_requires_complete_bound_geometry_difference_proof(self):
  contact=next(c for c in self.fixture.evidence['contact_checks'] if c['entity_id']=='cover')
  for key in ('flat_contact_region_checked','unsupported_area_m2','support_coverage'):contact.pop(key,None)
  original=copy.deepcopy(self.cert)
  for change in ({'complete':False},{'passed':False},{'uncovered_geometry_empty':False},{'actual_bottom_z_m':.001},{'common_floor_mesh_names':['floor__elsewhere']},{'method':'sampled_annotation_only'}):
   self.cert=copy.deepcopy(original);self.cert['floor_support_proofs'][0]['bottom_contact_geometry_proof'].update(change);self.seal()
   with self.subTest(change=change):self.assertTrue(self.conflicts())
 def test_annotation_alone_unqualified_or_missing_full_geometry_cannot_waive_overlap(self):
  mutations=[lambda e:e.pop('permitted_floor_cover_contacts'),lambda e:e.update(geometry_passed=False),lambda e:e.update(full_geometry_passed=False),lambda e:e.update(full_geometry_complete=False),lambda e:e.update(full_scope_qualified=False),lambda e:e.update(status='pending',complete=False,pending_fields=['other']),lambda e:e['entity_checks']['chair'].update(collision_complete=False),lambda e:e['entity_checks']['cover'].update(contact_passed=False),lambda e:e.update(diagnostics=[dict(code='collision',entity_ids=['chair','cover'])]),lambda e:e['pair_checks'][0].update(permitted_contact=False),lambda e:e['pair_checks'][0].update(overlap_volume_m3=.003),lambda e:e['pair_checks'].append(copy.deepcopy(e['pair_checks'][0])),lambda e:e['contact_checks'][0].update(support_type='surface'),lambda e:e['contact_checks'][0].update(complete=False),lambda e:e['contact_checks'][0].update(gaps_m=[None]*4)]
  original=copy.deepcopy(self.fixture.evidence)
  for i,change in enumerate(mutations):
   self.fixture.evidence=copy.deepcopy(original);change(self.fixture.evidence)
   with self.subTest(case=i):self.assertTrue(self.conflicts())
 def test_resealed_wrong_certificate_bindings_and_floor_geometry_are_rejected(self):
  changes=[dict(scene_sha256='e'*64),dict(manifest_fingerprint='e'*64),dict(mesh_fingerprint='e'*64),dict(entity_ids=['cover','chair']),dict(room_id='elsewhere'),dict(source_evidence_sha256='e'*64),dict(source_identity={}),dict(permitted_band_m=[0.,.01]),dict(intersection_z_range_m=[-.001,.002]),dict(intersection_z_range_m=[0.,.006]),dict(common_floor_z_m=.001),dict(common_floor_mesh_names=['shell:floor__room']),dict(complete=False),dict(passed=False),dict(physical_qualified=True),dict(policy_revision='unknown'),dict(floor_support_proofs=[])]
  original=copy.deepcopy(self.cert)
  for change in changes:
   self.cert=copy.deepcopy(original);self.cert.update(change);self.seal()
   with self.subTest(change=change):self.assertTrue(self.conflicts())
 def test_tampered_source_scene_mesh_or_manifest_bytes_keep_ordinary_conflict(self):
  f=self.fixture
  for path in (f.scene_path,f.mesh_path,f.manifest_path,Path(self.cert['source_evidence_path'])):
   before=path.read_bytes();path.write_bytes(before+b' ')
   with self.subTest(path=path):self.assertTrue(self.conflicts())
   path.write_bytes(before)
 def test_resealed_hash_cannot_promote_wrong_source_schema_or_candidate_record(self):
  source=Path(self.cert['source_evidence_path']);original=source.read_bytes()
  for change in ('schema','record','identity'):
   data=json.loads(original)
   if change=='schema':data['schema']='source_annotation'
   elif change=='record':data['records']={'wrong-pool-key':next(iter(data['records'].values()))}
   else:data['records']['measured-cover-record']['identity']['asset_id']='unrelated'
   source.write_text(json.dumps(data));digest=sha(source)
   self.cert['source_evidence_sha256']=digest;self.fixture.evidence['input_sha256'][str(source)]=digest;self.seal()
   with self.subTest(change=change):self.assertTrue(self.conflicts())
 def test_malformed_current_entity_checks_fail_closed(self):
  self.fixture.evidence['entity_checks']=[]
  try:conflicts=self.conflicts()
  except AttributeError:self.fail('Malformed current geometry checks must retain the occupancy conflict')
  self.assertTrue(conflicts)
 def test_no_blanket_rug_or_ordinary_furniture_exception(self):
  self.fixture.evidence.pop('permitted_floor_cover_contacts')
  self.assertTrue(self.conflicts())
  self.fixture.evidence['pair_checks'][0].pop('permitted_contact_certificate_id')
  self.assertTrue(self.conflicts())
if __name__=='__main__':unittest.main()
