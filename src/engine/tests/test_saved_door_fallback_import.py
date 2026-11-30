"""Verify early omitted-door readback can import the real structural helper."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
SCRIPT=Path(os.environ.get('RHG_TEST_VERIFY_SCRIPT',str(ROOT/'source/scripts/internal/scene_generation/real_assets/verify_saved_blend.py')))
DRIVER="""import sys,types,json,runpy
from pathlib import Path
scene=Path(sys.argv[2]);mode=sys.argv[3]
manifest={'scene_id':'fixture'}
if mode=='manifest':manifest['door_leaf_fallback']={'policy':'open_internal_v1'}
(scene/'composition_manifest.runtime.json').write_text(json.dumps(manifest))
(scene/'real_asset_import_audit.json').write_text('{}')
(scene/'metric_layout_spec.json').write_text(json.dumps({'scene_id':'fixture'}))
if mode=='geometry':
    mathutils=types.ModuleType('mathutils');mathutils.Vector=object;sys.modules['mathutils']=mathutils
    support=types.ModuleType('source_support');support.polygon_hull=lambda *a:None;support.support_mode=lambda *a:None;sys.modules['source_support']=support
    surface=types.ModuleType('surface_contact_readback');surface.validate=lambda *a:None;sys.modules['surface_contact_readback']=surface
bpy=types.ModuleType('bpy');bpy.ops=types.SimpleNamespace(wm=types.SimpleNamespace(open_mainfile=lambda **kw:None));bpy.context=types.SimpleNamespace(scene={'rhg_door_leaf_fallback_json':mode=='scene'})
sys.modules['bpy']=bpy
sys.modules['blender_replace_render']=types.ModuleType('blender_replace_render')
fallback=types.ModuleType('door_leaf_fallback')
def validate_saved(bpy,manifest):
    from shell_opening_geometry import measure_blender_opening
    assert callable(measure_blender_opening)
    raise RuntimeError('REAL_STRUCTURAL_HELPER_IMPORTED')
fallback.validate_saved=validate_saved;sys.modules['door_leaf_fallback']=fallback
script=sys.argv[1];sys.argv=[script,'--','--scene',str(scene)]
try:
    if mode=='geometry':runpy.run_path(str(Path(script).with_name('verify_scene_geometry.py')),run_name='isolated_geometry')['audit'](scene)
    else:runpy.run_path(script,run_name='__main__')
except RuntimeError as exc:
    if str(exc)!='REAL_STRUCTURAL_HELPER_IMPORTED':raise
    print(str(exc))
else:raise AssertionError('Early door readback not reached')
"""
class EarlyDoorReadbackImports(unittest.TestCase):
    def check(self,mode):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);driver=root/'driver.py';driver.write_text(DRIVER)
            run=subprocess.run([sys.executable,'-I','-B',str(driver),str(SCRIPT),str(root),mode],text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('REAL_STRUCTURAL_HELPER_IMPORTED',run.stdout)
    def test_manifest_fallback_imports_real_structural_helper_before_floor_check(self):self.check('manifest')
    def test_saved_scene_fallback_imports_real_structural_helper_before_floor_check(self):self.check('scene')
    def test_independent_geometry_imports_real_structural_helper_before_mesh_check(self):self.check('geometry')
if __name__=='__main__':unittest.main()
