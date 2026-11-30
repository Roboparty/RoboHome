
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from asset_import import canonical_image_path


class MaterialIdentityTests(unittest.TestCase):
    def test_saved_blend_absolute_to_blender_relative_image_path_has_one_identity(self):
        blend = Path(_fixture_path('tmp/fixture/scene/focused_contracts.blend'))
        source = Path(_fixture_path('tmp/fixture/assets/wall/base_color.jpg'))
        relative = '//../assets/wall/base_color.jpg'
        self.assertEqual(
            canonical_image_path(str(source), blend_filepath=str(blend)),
            canonical_image_path(relative, blend_filepath=str(blend)),
        )

    def test_blender_abspath_branch_is_used_after_saved_blend_reopen(self):
        source = _fixture_path('external/assets/wall/base_color.jpg')
        blender = types.ModuleType('bpy')
        blender.path = types.SimpleNamespace(abspath=lambda raw: source if raw.startswith('//') else raw)
        blender.data = types.SimpleNamespace(filepath=_fixture_path('tmp/fixture/scene.blend'))
        with patch.dict(sys.modules, {'bpy': blender}):
            self.assertEqual(canonical_image_path(source), canonical_image_path('//../assets/wall/base_color.jpg'))


if __name__ == '__main__':
    unittest.main()
