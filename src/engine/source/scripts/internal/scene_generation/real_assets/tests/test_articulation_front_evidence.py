"""Articulation-transfer front evidence: accepted only with a complete, hash-bound, geometry-matched certificate."""
import copy,hashlib,json,tempfile,unittest
from pathlib import Path
import style_attribute_consumer as sac
import source_attribute_consumer as src

MATRIX=[1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]
FRAME='canonical right-handed Z-up; positive axis points outward from access face'
SRC={'sha256':'a'*64}; RUN={'sha256':'b'*64}; TR={'matrix_row_major':MATRIX}
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def A(name): return getattr(src,name)

def build(tmp,axis='-Y',mrow=None,mcert=None,mfield=None,verify=True):
    tmp=Path(tmp); urdf=tmp/'m.urdf'; urdf.write_text('<robot name="m"/>')
    cert=dict(schema=A('ARTICULATION_SCHEMA'),record_id='r1',asset_id='hssd:objects/x/y',source_sha256=SRC['sha256'],runtime_sha256=RUN['sha256'],
        canonical_transform=MATRIX,canonical_axis=axis,scene_yaw_already_applied=False,geometry_changed=False,
        evidence_kind=A('ARTICULATION_KIND'),review_status='inferred',
        transfer=dict(front_axis=axis,agreement=1.0,matches=[dict(urdf_asset_id='hssd:urdf/z',urdf_sha256=sha(urdf),chamfer_over_bbox_diag=.001,vote_share=1.0,axis=axis)]))
    if mcert: mcert(cert)
    cp=tmp/'c.json'; cp.write_text(json.dumps(cert))
    row=dict(record_id='r1',asset_id='hssd:objects/x/y',
        evidence_registry={A('ARTICULATION_KEY'):dict(uri=str(cp),sha256=sha(cp),kind='articulation_kinematics_certificate'),
                           'articulation_urdf_0':dict(uri=str(urdf),sha256=sha(urdf),kind='source_articulation_urdf')},
        attributes={'functional_front':dict(status='inferred',confidence=.9,
            value=dict(axis=axis,axis_frame=FRAME,certificate=A('ARTICULATION_KEY'),evidence_kind=A('ARTICULATION_KIND')),
            evidence=[A('ARTICULATION_KEY'),'articulation_urdf_0'])})
    if mrow: mrow(row)
    if mfield: mfield(row['attributes']['functional_front'])
    reader=object.__new__(sac.AttributeRelease); reader.verify_files=verify; reader.memo=sac.HashMemo()
    return reader,row

def run(tmp,**kw):
    reader,row=build(tmp,**kw)
    return src.qualified_front_value(reader,row,SRC,RUN,TR)

class ArticulationFront(unittest.TestCase):
    def setUp(self): self.d=tempfile.TemporaryDirectory(); self.t=self.d.name
    def tearDown(self): self.d.cleanup()
    def bad(self,message,**kw):
        with self.assertRaises(ValueError) as c: run(self.t,**kw)
        self.assertIn(message,str(c.exception))

    def test_complete_certificate_is_accepted_for_each_axis(self):
        for axis in ('-Y','+Y','-X','+X'):
            with tempfile.TemporaryDirectory() as t:
                front,got=run(t,axis=axis); self.assertEqual(got,axis); self.assertEqual(front['evidence_kind'],A('ARTICULATION_KIND'))
    def test_unknown_status_is_not_enough(self):
        self.bad('functional_front:unknown',mfield=lambda f:f.update(status='unknown'))
    def test_confidence_below_floor_rejected(self):
        self.bad('confidence_unavailable',mfield=lambda f:f.update(confidence=.8))
    def test_visual_frame_label_cannot_be_used_with_articulation_kind(self):
        self.bad('frame_unqualified',mfield=lambda f:f['value'].update(axis_frame='labelled_canonical_camera_frame'))
    def test_radial_or_no_unique_front_is_not_an_operation_side(self):
        for axis in ('radial','no_unique_front'):
            with tempfile.TemporaryDirectory() as t:
                with self.assertRaises(ValueError): run(t,mfield=lambda f,a=axis:f['value'].update(axis=a))
    def test_certificate_axis_must_equal_field_axis(self):
        self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(canonical_axis='+Y'))
    def test_certificate_source_identity_bound(self):
        self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(source_sha256='c'*64))
    def test_certificate_transform_bound(self):
        self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]))
    def test_wrong_schema_rejected(self):
        self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(schema='rhg.functional_front_evidence.v1'))
    def test_only_inferred_status_allowed(self):
        self.bad('articulation_certificate_unqualified',mcert=lambda c:c.update(review_status='verified'))
    def test_weak_geometry_match_rejected(self):
        self.bad('match_unqualified',mcert=lambda c:c['transfer']['matches'][0].update(chamfer_over_bbox_diag=.02))
    def test_low_vote_share_rejected(self):
        self.bad('match_unqualified',mcert=lambda c:c['transfer']['matches'][0].update(vote_share=.5))
    def test_match_axis_must_agree(self):
        self.bad('match_unqualified',mcert=lambda c:c['transfer']['matches'][0].update(axis='+Y'))
    def test_disagreeing_models_rejected(self):
        self.bad('disagreement',mcert=lambda c:c['transfer'].update(agreement=.5))
    def test_no_matches_rejected(self):
        self.bad('matches_missing',mcert=lambda c:c['transfer'].update(matches=[]))
    def test_urdf_hash_must_match_registry(self):
        self.bad('urdf_evidence_mismatch',mcert=lambda c:c['transfer']['matches'][0].update(urdf_sha256='d'*64))
    def test_tampered_certificate_bytes_rejected_by_registry_hash(self):
        reader,row=build(self.t); p=Path(row['evidence_registry'][A('ARTICULATION_KEY')]['uri']); p.write_text(p.read_text()+' ')
        with self.assertRaises(ValueError) as c: src.qualified_front_value(reader,row,SRC,RUN,TR)
        self.assertIn('evidence_hash_mismatch',str(c.exception))
    def test_certificate_key_required(self):
        self.bad('frame_unqualified',mfield=lambda f:f['value'].update(certificate='something_else'))
    def test_articulation_value_without_marker_falls_back_to_visual_contract_and_fails(self):
        def drop(f): f['value'].pop('evidence_kind')
        self.bad('actual_material_image_evidence_required',mfield=drop)

class LegacyVisualPathUnchanged(unittest.TestCase):
    def test_labelled_visual_review_still_accepted(self):
        with tempfile.TemporaryDirectory() as t:
            t=Path(t); img=t/'i.png'; img.write_bytes(b'png'); cert=t/'c.json'
            cert.write_text(json.dumps(dict(schema='rhg.functional_front_evidence.v1',record_id='r1',asset_id='a',source_sha256=SRC['sha256'],
                runtime_sha256=RUN['sha256'],canonical_transform=MATRIX,canonical_axis='-Y',scene_yaw_already_applied=False,geometry_changed=False,review_status='inferred')))
            row=dict(record_id='r1',asset_id='a',evidence_registry={'v29_front_certificate':dict(uri=str(cert),sha256=sha(cert),kind='source_visual_front_certificate'),
                'v29_front_image_0':dict(uri=str(img),sha256=sha(img),kind='source_material_render')},
                attributes={'functional_front':dict(status='inferred',confidence=.95,value=dict(axis='-Y',axis_frame='labelled_canonical_camera_frame',
                    certificate='v29_front_certificate',visual=dict(axis='-Y',confidence=.95)),evidence=['v29_front_certificate','v29_front_image_0'])})
            reader=object.__new__(sac.AttributeRelease); reader.verify_files=True; reader.memo=sac.HashMemo()
            front,axis=src.qualified_front_value(reader,row,SRC,RUN,TR); self.assertEqual(axis,'-Y')
    def test_row_without_certificate_key_still_returns_for_old_scoped_reviews(self):
        reader=object.__new__(sac.AttributeRelease)
        src.validate_front_certificate(reader,{},{'axis':'-Y'},'-Y',SRC,RUN,TR)

if __name__=='__main__': unittest.main()
