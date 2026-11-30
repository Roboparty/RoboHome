"""Bake the selected assets' authored MDL using the project's official SDK."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rhg_paths
import argparse
import json
import os
import sys
from pathlib import Path

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=os.environ.get('RHG_MATERIAL_CONFIG'),
                        help='Material SDK configuration JSON (or RHG_MATERIAL_CONFIG)')
    parser.add_argument('--sources-json', type=Path)
    parser.add_argument('--only')
    parser.add_argument('--materials-only', help='Optional comma-separated authored material names')
    args = parser.parse_args()
    if args.config is None:
        parser.error('set --config or RHG_MATERIAL_CONFIG to the material SDK configuration')
    config = rhg_paths.resolve(json.loads(args.config.read_text()))
    runtime_path = Path(config['runtime_template'])
    if not runtime_path.is_absolute():
        runtime_path = args.config.resolve().parent / runtime_path
    runtime = rhg_paths.resolve(json.loads(runtime_path.read_text()))
    if (args.tree / 'src/engine').is_dir():
        args.tree = args.tree / 'src'
    sys.path.insert(0, str(args.tree))
    sys.path.insert(0, str(args.tree / 'engine/source/scripts/internal/scene_generation/real_assets'))
    from supplemental_asset_sources import SOURCES
    sources = ({k: Path(v) for k, v in rhg_paths.resolve(json.loads(args.sources_json.read_text())).items()}
               if args.sources_json else SOURCES)
    import usd_material_compat as compat
    from official_mdl_adapter import compile_and_bake, digest
    from pxr import Usd, UsdGeom, UsdShade
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ.update(RHG_MATERIAL_PHASE='offline_prepare',
                      RHG_MDL_SDK_ROOT=config['mdl_sdk_root'],
                      RHG_MDL_SDK_PYTHON=config['mdl_sdk_python'],
                      RHG_MDL_SEARCH_PATH=os.pathsep.join(runtime['mdl_search_paths']),
                      RHG_MDL_BAKE_CACHE=str(args.output / 'mdl-cache'),
                      RHG_MDL_BAKE_RESOLUTION='1024')
    report = {}
    names = args.only.split(',') if args.only else (tuple(sources) if args.sources_json else ('fridge', 'art1', 'art2', 'ornament'))
    for name in names:
        source = Path(rhg_paths.resolve(str(sources[name])))
        stage = Usd.Stage.Open(str(source))
        materials = {}
        for prim in stage.Traverse():
            if not (prim.IsA(UsdGeom.Mesh) or prim.IsA(UsdGeom.Subset)):
                continue
            material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
            if material:
                materials[str(material.GetPath())] = material
        rows = {}
        for path, material in materials.items():
            if args.materials_only and material.GetPrim().GetName() not in args.materials_only.split(','):
                continue
            connection = None
            for output in (material.GetSurfaceOutput('mdl'), material.GetSurfaceOutput()):
                if output:
                    connection = output.GetConnectedSource()
                    if connection:
                        break
            if not connection:
                raise ValueError('Missing authored surface: ' + path)
            shader = UsdShade.Shader(connection[0].GetPrim())
            result, request, cache = compile_and_bake(shader, source, compat)
            rows[material.GetPrim().GetName()] = dict(result=result, cache=str(cache),
                                                      shader=str(shader.GetPath()))
            print('BAKED', name, material.GetPrim().GetName(), flush=True)
        joints = []
        for prim in stage.Traverse():
            if prim.GetTypeName() == 'PhysicsRevoluteJoint':
                joint = {}
                for attribute in prim.GetAttributes():
                    if not attribute.HasAuthoredValueOpinion():
                        continue
                    value = attribute.Get()
                    joint[attribute.GetName()] = ([value.GetReal(), *value.GetImaginary()]
                                                 if hasattr(value, 'GetImaginary')
                                                 else compat.plain(value, attribute))
                joint.update(path=str(prim.GetPath()),
                             body0=[str(p) for p in prim.GetRelationship('physics:body0').GetTargets()],
                             body1=[str(p) for p in prim.GetRelationship('physics:body1').GetTargets()])
                joints.append(joint)
        report[name] = dict(source=str(source), source_sha256=digest(source),
                            materials=rows, joints=joints)
        (args.output / 'materials.json').write_text(json.dumps(report, indent=2) + '\n')
    print('MATERIAL_PREPARATION_COMPLETE', flush=True)


if __name__ == '__main__':
    main()
