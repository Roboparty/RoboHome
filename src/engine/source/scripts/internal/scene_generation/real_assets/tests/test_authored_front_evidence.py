"""Dataset-authored front (objects.csv up/front) as non-visual, re-derived, hash-bound evidence."""
import hashlib,json,tempfile,unittest
from pathlib import Path
import style_attribute_consumer as sac
import source_attribute_consumer as src
OLD=[1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]; NEW=[1,0,0,0,0,-1,0,0,0,0,-1,0,0,0,0,1]
FRAME='canonical right-handed Z-up; positive axis points outward from access face'
SRC={'sha256':'a'*64}; RUN={'sha256':'b'*64}
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def build(tmp,matrix=NEW,up=(0,0,-1),front=(0,1,0),axis='-Y',mcert=None,mfield=None,mauth=None):
    tmp=Path(tmp); table=tmp/'objects.csv'; table.write_text('id,up,front\nabc,"0,0,-1","0,1,0"\n')
    cert=dict(schema=src.AUTHORED_SCHEMA,record_id='r1',asset_id='hssd:objects/a/abc',source_sha256=SRC['sha256'],runtime_sha256=RUN['sha256'],
        canonical_transform=list(map(float,matrix)),canonical_axis=axis,scene_yaw_already_applied=False,geometry_changed=False,
        evidence_kind=src.AUTHORED_KIND,review_status='inferred',authored=dict(table_sha256=sha(table),row_id='abc',up=list(up),front=list(front)))
    if mauth: mauth(cert['authored'])
    if mcert: mcert(cert)
    cp=tmp/'c.json'; cp.write_text(json.dumps(cert))
    row=dict(record_id='r1',asset_id='hssd:objects/a/abc',evidence_registry={src.AUTHORED_KEY:dict(uri=str(cp),sha256=sha(cp),kind='authored_front_certificate_file'),
        src.AUTHORED_TABLE_KEY:dict(uri=str(table),sha256=sha(table),kind='source_authored_front_table')},
        attributes={'functional_front':dict(status='inferred',confidence=.9,value=dict(axis=axis,axis_frame=FRAME,certificate=src.AUTHORED_KEY,evidence_kind=src.AUTHORED_KIND),
            evidence=[src.AUTHORED_KEY,src.AUTHORED_TABLE_KEY])})
    if mfield: mfield(row['attributes']['functional_front'])
    reader=object.__new__(sac.AttributeRelease); reader.verify_files=True; reader.memo=sac.HashMemo()
    return reader,row,dict(matrix_row_major=list(map(float,matrix)))
def run(tmp,**kw):
    reader,row,tr=build(tmp,**kw); return src.qualified_front_value(reader,row,SRC,RUN,tr)
class AuthoredFront(unittest.TestCase):
    def setUp(self): self.d=tempfile.TemporaryDirectory(); self.t=self.d.name
    def tearDown(self): self.d.cleanup()
    def bad(self,msg,**kw):
        with self.assertRaises(ValueError) as c: run(self.t,**kw)
        self.assertIn(msg,str(c.exception))
    def test_corrected_frame_minus_y(self): self.assertEqual(run(self.t)[1],'-Y')
    def test_standard_frame_up_y_front_z_is_minus_y(self):
        with tempfile.TemporaryDirectory() as t: self.assertEqual(run(t,matrix=OLD,up=(0,1,0),front=(0,0,1))[1],'-Y')
    def test_standard_frame_side_fronts(self):
        for front,axis in(((-1,0,0),'-X'),((1,0,0),'+X')):
            with tempfile.TemporaryDirectory() as t: self.assertEqual(run(t,matrix=OLD,up=(0,1,0),front=front,axis=axis)[1],axis)
    def test_axis_must_be_rederived_from_vectors(self): self.bad('authored_axis_mismatch',axis='+Y')
    def test_up_vector_must_land_on_canonical_z(self): self.bad('authored_up_not_canonical_z',matrix=OLD)
    def test_front_must_be_horizontal(self): self.bad('not_horizontal',up=(0,0,-1),front=(0,0,1))
    def test_oblique_front_rejected(self): self.bad('not_axis_aligned',front=(0.7,0.7,0))
    def test_nonfinite_vector_rejected(self): self.bad('vector_invalid',mauth=lambda a:a.update(front=[float('nan'),1,0]))
    def test_table_hash_must_match_registry(self): self.bad('table_evidence_mismatch',mauth=lambda a:a.update(table_sha256='d'*64))
    def test_row_identity_bound_to_asset(self): self.bad('row_identity_mismatch',mauth=lambda a:a.update(row_id='zzz'))
    def test_only_inferred_status(self): self.bad('authored_certificate_unqualified',mcert=lambda c:c.update(review_status='verified'))
    def test_wrong_schema_rejected(self): self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(schema=src.ARTICULATION_SCHEMA))
    def test_certificate_axis_must_equal_field_axis(self): self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(canonical_axis='+Y'))
    def test_certificate_transform_bound(self): self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(canonical_transform=list(map(float,OLD))))
    def test_visual_frame_label_rejected(self): self.bad('frame_unqualified',mfield=lambda f:f['value'].update(axis_frame='labelled_canonical_camera_frame'))
    def test_wrong_key_rejected(self): self.bad('frame_unqualified',mfield=lambda f:f['value'].update(certificate=src.ARTICULATION_KEY))
    def test_low_confidence_rejected(self): self.bad('confidence_unavailable',mfield=lambda f:f.update(confidence=.5))
    def test_tampered_table_rejected_by_registry_hash(self):
        reader,row,tr=build(self.t); p=Path(row['evidence_registry'][src.AUTHORED_TABLE_KEY]['uri']); p.write_text(p.read_text()+'x')
        with self.assertRaises(ValueError) as c: src.qualified_front_value(reader,row,SRC,RUN,tr)
        self.assertIn('evidence_hash_mismatch',str(c.exception))
if __name__=='__main__': unittest.main()
