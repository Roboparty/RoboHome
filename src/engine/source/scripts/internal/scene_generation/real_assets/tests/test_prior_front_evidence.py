"""Authoring-convention prior: statistical, category-bound, standard-frame-only, never visual or verified."""
import hashlib,json,tempfile,unittest
from pathlib import Path
import style_attribute_consumer as sac
import source_attribute_consumer as src
STD=[1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]; NEW=[1,0,0,0,0,-1,0,0,0,0,-1,0,0,0,0,1]
FRAME='canonical right-handed Z-up; positive axis points outward from access face'
SRC={'sha256':'a'*64}; RUN={'sha256':'b'*64}
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def build(tmp,matrix=STD,axis='-Y',n=268,correct=266,mprior=None,mcert=None,mfield=None):
    tmp=Path(tmp); table=tmp/'stats.json'; table.write_text(json.dumps({'cabinet':[n,correct]}))
    prior=dict(category='cabinet',axis='-Y',n=n,correct=correct,accuracy=round(correct/n,4),table_sha256=sha(table))
    if mprior: mprior(prior)
    cert=dict(schema=src.PRIOR_SCHEMA,record_id='r1',asset_id='hssd:objects/a/abc',source_sha256=SRC['sha256'],runtime_sha256=RUN['sha256'],
        canonical_transform=list(map(float,matrix)),canonical_axis=axis,scene_yaw_already_applied=False,geometry_changed=False,
        evidence_kind=src.PRIOR_KIND,review_status='inferred',prior=prior)
    if mcert: mcert(cert)
    cp=tmp/'c.json'; cp.write_text(json.dumps(cert))
    row=dict(record_id='r1',asset_id='hssd:objects/a/abc',evidence_registry={src.PRIOR_KEY:dict(uri=str(cp),sha256=sha(cp),kind='convention_prior_certificate_file'),
        src.PRIOR_TABLE_KEY:dict(uri=str(table),sha256=sha(table),kind='source_convention_prior_statistics')},
        attributes={'functional_front':dict(status='inferred',confidence=.97,value=dict(axis=axis,axis_frame=FRAME,certificate=src.PRIOR_KEY,evidence_kind=src.PRIOR_KIND),
            evidence=[src.PRIOR_KEY,src.PRIOR_TABLE_KEY])})
    if mfield: mfield(row['attributes']['functional_front'])
    reader=object.__new__(sac.AttributeRelease); reader.verify_files=True; reader.memo=sac.HashMemo()
    return reader,row,dict(matrix_row_major=list(map(float,matrix)))
def run(tmp,**kw):
    reader,row,tr=build(tmp,**kw); return src.qualified_front_value(reader,row,SRC,RUN,tr)
class Prior(unittest.TestCase):
    def setUp(self): self.d=tempfile.TemporaryDirectory(); self.t=self.d.name
    def tearDown(self): self.d.cleanup()
    def bad(self,msg,**kw):
        with self.assertRaises(ValueError) as c: run(self.t,**kw)
        self.assertIn(msg,str(c.exception))
    def test_accepts_qualified_category(self): self.assertEqual(run(self.t)[1],'-Y')
    def test_non_standard_frame_rejected(self): self.bad('prior_population_mismatch',matrix=NEW)
    def test_sample_too_small(self): self.bad('prior_statistics_unqualified',n=24,correct=24)
    def test_accuracy_below_threshold(self): self.bad('prior_statistics_unqualified',n=100,correct=96)
    def test_boundary_97_percent_accepted(self): self.assertEqual(run(self.t,n=100,correct=97)[1],'-Y')
    def test_correct_greater_than_n_rejected(self): self.bad('prior_statistics_unqualified',n=30,correct=31)
    def test_bool_counts_rejected(self): self.bad('prior_statistics_unqualified',mprior=lambda p:p.update(n=True,correct=True))
    def test_prior_axis_must_equal_field_axis(self): self.bad('prior_axis_mismatch',mprior=lambda p:p.update(axis='+Y'))
    def test_table_hash_must_match_registry(self): self.bad('prior_table_evidence_mismatch',mprior=lambda p:p.update(table_sha256='d'*64))
    def test_only_inferred(self): self.bad('prior_certificate_unqualified',mcert=lambda c:c.update(review_status='verified'))
    def test_wrong_schema(self): self.bad('identity_or_frame_mismatch',mcert=lambda c:c.update(schema=src.AUTHORED_SCHEMA))
    def test_low_confidence_rejected(self): self.bad('confidence_unavailable',mfield=lambda f:f.update(confidence=.5))
    def test_tampered_table_rejected(self):
        reader,row,tr=build(self.t); p=Path(row['evidence_registry'][src.PRIOR_TABLE_KEY]['uri']); p.write_text(p.read_text()+' ')
        with self.assertRaises(ValueError) as c: src.qualified_front_value(reader,row,SRC,RUN,tr)
        self.assertIn('evidence_hash_mismatch',str(c.exception))
if __name__=='__main__': unittest.main()
