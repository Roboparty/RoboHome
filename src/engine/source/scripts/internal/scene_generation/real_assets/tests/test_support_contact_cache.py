
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import support_contact_cache as cache
from probe_selected_assets import source_key
from source_support import geometry_signature, SUPPORT_GEOMETRY_SCHEMA


class SupportContactCacheTests(unittest.TestCase):
    def test_geometry_qualification_reads_full_lookup_instead_of_record_summaries(self):
        import source_probe_contract as contract
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.usd'
            source.write_bytes(b'actual source')
            entity,record=self.fixture(source)
            record.update(dimensions_m=[1,2,3],**{key:entity[key] for key in ('canonical_path','runtime_path','asset_sha256','runtime_sha256')})
            report={'lookup':{record['key']:record},'records_are_summaries':True,
                    'records':[{key:record[key] for key in ('key','passed','dimensions_m')}]}
            with patch.object(contract,'_PREPARATION_CONTEXT_CONFIGURED',False):
                qualified=cache.qualified_geometry_item(entity,report,'importer')
                self.assertIsNotNone(qualified)
                self.assertEqual(qualified['source_dimensions_m'],[1,2,3])
                report['lookup'][record['key']]=dict(record,passed=False)
                self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))
                report['lookup']={}
                self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))
                report.pop('lookup')
                self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))
                report['lookup']={record['key']:record}
                with patch.object(contract,'_PREPARATION_CONTEXT_CONFIGURED',True), \
                     patch.object(contract,'_BLENDER_VERSION_CONTEXT','5.2.1 LTS'):
                    report['lookup'][record['key']]=dict(record,blender_version='other version')
                    self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))
                report['lookup'][record['key']]=dict(record,probe_implementation_sha256='other importer')
                self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))
                report['lookup'][record['key']]=record
                source.write_bytes(b'changed dependency')
                self.assertIsNone(cache.qualified_geometry_item(entity,report,'importer'))

    def test_legacy_full_geometry_records_remain_qualified(self):
        import source_probe_contract as contract
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.usd'
            source.write_bytes(b'actual source')
            entity,record=self.fixture(source)
            record.update(dimensions_m=[1,2,3],**{key:entity[key] for key in ('canonical_path','runtime_path','asset_sha256','runtime_sha256')})
            with patch.object(contract,'_PREPARATION_CONTEXT_CONFIGURED',False):
                for schema in ('real_asset_source_geometry_probe.v1','real_asset_source_geometry_probe.v2'):
                    self.assertIsNotNone(cache.qualified_geometry_item(entity,{'schema':schema,'records':[record]},'importer'))
                self.assertIsNone(cache.qualified_geometry_item(entity,{'records':[record]},'importer'))
                self.assertIsNone(cache.qualified_geometry_item(entity,{'schema':'real_asset_source_geometry_probe.v2',
                    'lookup':None,'records':[record]},'importer'))

    def fixture(self,path):
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        entity={'entity_id':'renamed','role':'television','supported_by_entity_id':'cabinet',
                'asset_id':'tv','canonical_path':str(path),'runtime_path':str(path),
                'asset_sha256':digest,'runtime_sha256':digest,'uniform_scale':1,
                'canonical_transform':transform,'canonical_front_axis':'+Y','units':None,'up_axis':None}
        record={'key':cache.item_key(entity),'passed':True,'blender_version':'5.2.1 LTS',
                'mdl_search_paths':[_fixture_path('mdl')],'probe_implementation_sha256':'importer',
                'support_implementation_sha256':'contacts','source_dependency_sha256':{str(path):digest},
                'source_frame_contract':{k:entity[k] for k in ('canonical_front_axis','units','up_axis')},
                'source_support_geometry':{'schema':SUPPORT_GEOMETRY_SCHEMA,'producer_sha256':geometry_signature(),
                                           'bottom_band_m':.05,'bottom_vertices_xyz_m':[[0,0,0],[1,0,0],[0,1,0]],
                                           'visual_footprint_polygon_xy_m':[[0,0],[1,0],[0,1]]}}
        return entity,record

    def test_context_and_dependencies_are_required_for_contact_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.usd';source.write_bytes(b'actual source')
            item,record=self.fixture(source)
            args={'blender_version':'5.2.1 LTS','mdl_search_paths':[_fixture_path('mdl')],'importer_signature':'importer','support_signature':'contacts'}
            self.assertTrue(cache.record_matches(item,record,**args))
            for field,value in [('blender_version','different'),('support_implementation_sha256','different'),
                                ('probe_implementation_sha256','different'),('mdl_search_paths',[_fixture_path('other')])]:
                bad=dict(record,**{field:value});self.assertFalse(cache.record_matches(item,bad,**args),field)
            source.write_bytes(b'changed real geometry')
            self.assertFalse(cache.record_matches(item,record,**args))

    def test_identity_hashes_only_used_contact_records(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.usd';source.write_bytes(b'actual source')
            item,record=self.fixture(source)
            records={'records':[record]}
            before=cache.evidence_identity([item],records)
            records['records'].append(dict(record,key='unrelated_source'))
            self.assertEqual(before,cache.evidence_identity([item],records))
            record['source_support_geometry']['bottom_vertices_xyz_m'][0][2]=.004
            self.assertNotEqual(before,cache.evidence_identity([item],records))


if __name__=='__main__':
    unittest.main()
