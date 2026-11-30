"""Exact reviewed producer registration; unknown bytes must still defer."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest

import early_surface_precheck as precheck

BINDER = 'scripts/internal/scene_generation/real_assets/bind_fixed_layout.py'
PREVIOUS_BINDER = 'f3d2859b93df2e2bb61fef3b3c1b7b5df6c58ddd0388ce881108aabba631f281'
REVIEWED_BINDER = '1d4e75c797a56766ba0145f079160c5ae69a982a791d5960446a794c9afc007e'
CURRENT_BINDER = 'a0d608f6482c3f3f981297bad5b88c5b818bbf62d661ba15f263654a16782308'


class EarlySurfaceProducerRegistrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        source = Path(precheck.__file__).resolve().parent/'engine/source'
        self.source = self.root/'source'
        for name in precheck.PRODUCER_HASHES:
            destination = self.source/name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source/name, destination)
        self.entity = {'entity_id':'counter','role':'cabinet'}
        self.child = {'entity_id':'cooktop','supported_by_entity_id':'counter','role':'stove'}
        index = self.root/'surfaces.json'
        index.write_text(json.dumps({'schema':'rhg.prepared_support_surfaces.v1','sources':[]}))
        self.runtime = dict(layout_surface_role_precheck=True,
            activation_attribute_request=dict(entities=[self.entity,self.child],
                furniture=[{'entity_id':'counter'},{'entity_id':'cooktop'}]),
            prepared_support_surfaces=str(index))
        self.candidate = dict(asset_id='cabinet',catalog_roles=['cabinet'],pool_candidate_key='cabinet-key',
            asset_sha256='a'*64,runtime_sha256='b'*64,canonical_transform=[1,0,0,1])
        self.native = SimpleNamespace(root=self.source)

    def check(self):
        return precheck.check_before_preparation(self.runtime,self.candidate,self.entity,self.native)

    def test_exact_reviewed_binder_versions_only(self):
        self.assertEqual(precheck.PRODUCER_HASHES[BINDER],{PREVIOUS_BINDER,REVIEWED_BINDER,CURRENT_BINDER})
        digest=hashlib.sha256((self.source/BINDER).read_bytes()).hexdigest()
        self.assertEqual(digest,CURRENT_BINDER)
        self.assertIn(digest,precheck.PRODUCER_HASHES[BINDER])
        state=precheck._producer_state(self.source)
        self.assertIsNotNone(state)
        self.assertEqual(state[str((self.source/BINDER).resolve())],digest)
        self.assertEqual(self.check()['reason'],'current_surface_producer_skips_all_catalog_roles')

    def test_unreviewed_bytes_in_each_producer_still_defer(self):
        self.assertIsNotNone(precheck._producer_state(self.source))
        for name in precheck.PRODUCER_HASHES:
            with self.subTest(producer=name):
                path=self.source/name;original=path.read_bytes()
                path.write_bytes(original+b'\n# unreviewed producer fixture\n')
                self.assertIsNone(precheck._producer_state(self.source))
                result=self.check()
                self.assertEqual(result['status'],'deferred')
                self.assertEqual(result['reason'],'producer_version_unreviewed')
                self.assertNotIn('preparation_skipped',result)
                path.write_bytes(original)

    def test_missing_producer_still_defers(self):
        self.assertIsNotNone(precheck._producer_state(self.source))
        (self.source/BINDER).unlink()
        self.assertIsNone(precheck._producer_state(self.source))
        self.assertEqual(self.check()['reason'],'producer_version_unreviewed')


if __name__=='__main__':
    unittest.main()
