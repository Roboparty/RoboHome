import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch
from engine import geometry_validation as gv, runtime_identity


class FloorCoverIdentityTests(unittest.TestCase):
    def test_worker_and_runtime_pin_actual_helper_bytes(self):
        identity=gv.implementation_identity()
        self.assertIn('floor_cover_contacts.py',identity['helper_sha256'])
        for name,digest in identity['helper_sha256'].items():
            self.assertEqual(digest,hashlib.sha256((gv.BASE/name).read_bytes()).hexdigest())
        self.assertEqual(runtime_identity.validate_validator(gv,gv.BASE),identity)

    def test_stale_imported_helper_bytes_are_rejected(self):
        original=gv._file_sha256
        def changed(path):return '0'*64 if Path(path).name=='floor_cover_contacts.py' else original(path)
        with patch.object(gv,'_file_sha256',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'helper'):
                gv.implementation_identity()

    def test_release_missing_helper_identity_fails(self):
        import json,tempfile
        # Use a copied release next to the real validator without writing the workspace.
        original_read=Path.read_text;original_is_file=Path.is_file
        release=gv.BASE/'REPAIR_V2_REVISION.json'
        def is_file(p):return True if p==release else original_is_file(p)
        def read(p,*a,**kw):
            if p==release:return json.dumps({'implementation_sha256':{'geometry_validation.py':gv._file_sha256(gv.__file__)}})
            return original_read(p,*a,**kw)
        with patch.object(Path,'is_file',is_file),patch.object(Path,'read_text',read):
            with self.assertRaisesRegex(ValueError,'helper'):
                runtime_identity.implementation_identity(gv.BASE,gv)
