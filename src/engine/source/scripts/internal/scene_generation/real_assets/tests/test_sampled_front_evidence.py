"""Sampled human check of a vision-language front proposal: category-level, stratified, never verified."""
import hashlib,json,tempfile,unittest
from pathlib import Path
import style_attribute_consumer as sac
import source_attribute_consumer as src
STD=[1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]
FRAME='canonical right-handed Z-up; positive axis points outward from access face'
SRC={'sha256':'a'*64}; RUN={'sha256':'b'*64}
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
STRATA=[dict(stratum='strong',population=60,decided=25,wrong=0),dict(stratum='medium',population=40,decided=25,wrong=0)]
def build(tmp,axis='-Y',strata=None,mS=None,mcert=None,mfield=None):
    tmp=Path(tmp); table=tmp/'t.csv'; table.write_text('sample,answer\n')
    st=json.loads(json.dumps(STRATA if strata is None else strata))
    sample=dict(seed=20261108,strata=st,table_sha256=sha(table),estimated_error=src.sampled_error_estimate(st) if all(x['decided']>0 for x in st) else 0.)
    if mS: mS(sample)
    cert=dict(schema=src.SAMPLED_SCHEMA,record_id='r1',asset_id='a:b',source_sha256=SRC['sha256'],runtime_sha256=RUN['sha256'],canonical_transform=list(map(float,STD)),
        canonical_axis=axis,scene_yaw_already_applied=False,geometry_changed=False,evidence_kind=src.SAMPLED_KIND,review_status='inferred',vlm=dict(axis=axis),sample=sample)
    if mcert: mcert(cert)
    cp=tmp/'c.json'; cp.write_text(json.dumps(cert))
    row=dict(record_id='r1',asset_id='a:b',evidence_registry={src.SAMPLED_KEY:dict(uri=str(cp),sha256=sha(cp),kind='sampled_review_certificate_file'),
        src.SAMPLED_TABLE_KEY:dict(uri=str(table),sha256=sha(table),kind='source_sampled_review_table')},
        attributes={'functional_front':dict(status='inferred',confidence=.99,value=dict(axis=axis,axis_frame=FRAME,certificate=src.SAMPLED_KEY,evidence_kind=src.SAMPLED_KIND),
            evidence=[src.SAMPLED_KEY,src.SAMPLED_TABLE_KEY])})
    if mfield: mfield(row['attributes']['functional_front'])
    reader=object.__new__(sac.AttributeRelease); reader.verify_files=True; reader.memo=sac.HashMemo()
    return reader,row,dict(matrix_row_major=list(map(float,STD)))
def run(tmp,**kw):
    reader,row,tr=build(tmp,**kw); return src.qualified_front_value(reader,row,SRC,RUN,tr)
class Sampled(unittest.TestCase):
    def setUp(self): self.d=tempfile.TemporaryDirectory(); self.t=self.d.name
    def tearDown(self): self.d.cleanup()
    def bad(self,msg,**kw):
        with self.assertRaises(ValueError) as c: run(self.t,**kw)
        self.assertIn(msg,str(c.exception))
    def test_zero_errors_accepted(self): self.assertEqual(run(self.t)[1],'-Y')
    def test_estimate_is_population_weighted(self):
        self.assertAlmostEqual(src.sampled_error_estimate([dict(population=90,decided=25,wrong=0),dict(population=10,decided=25,wrong=1)]),.004)
    def test_weighted_estimate_at_limit_accepted(self):
        run(self.t,strata=[dict(stratum='a',population=90,decided=25,wrong=0),dict(stratum='b',population=10,decided=25,wrong=1)])
    def test_exactly_two_percent_accepted(self):
        run(self.t,strata=[dict(stratum='a',population=50,decided=25,wrong=0),dict(stratum='b',population=50,decided=25,wrong=1)])
    def test_error_above_two_percent_rejected(self):
        self.bad('sampled_statistics_unqualified',strata=[dict(stratum='a',population=40,decided=25,wrong=0),dict(stratum='b',population=60,decided=25,wrong=1)])
    def test_too_few_decided_rejected(self): self.bad('sampled_statistics_unqualified',strata=[dict(stratum='a',population=50,decided=19,wrong=0)])
    def test_stratum_without_answers_rejected(self): self.bad('sampled_stratum_invalid',strata=[dict(stratum='a',population=50,decided=25,wrong=0),dict(stratum='b',population=5,decided=0,wrong=0)])
    def test_reported_estimate_must_match(self): self.bad('sampled_statistics_unqualified',strata=[dict(stratum='a',population=40,decided=25,wrong=1)],mS=lambda s:s.update(estimated_error=0.))
    def test_hidden_errors_rejected(self): self.bad('sampled_statistics_unqualified',mS=lambda s:s['strata'][0].update(wrong=3))
    def test_missing_seed_rejected(self): self.bad('sampled_statistics_unqualified',mS=lambda s:s.pop('seed'))
    def test_table_hash_must_match(self): self.bad('sampled_table_evidence_mismatch',mS=lambda s:s.update(table_sha256='d'*64))
    def test_axis_must_match_vote(self): self.bad('sampled_axis_mismatch',mcert=lambda c:c.update(vlm=dict(axis='+Y')))
    def test_only_inferred(self): self.bad('sampled_certificate_unqualified',mcert=lambda c:c.update(review_status='verified'))
    def test_bool_counts_rejected(self): self.bad('sampled_stratum_invalid',strata=[dict(stratum='a',population=True,decided=25,wrong=0)])
if __name__=='__main__': unittest.main()
