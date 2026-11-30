"""Exercise native-source frame/unit contracts with the maintained Blender importer."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    import bpy
    from pxr import Usd,UsdGeom,Vt,Gf
    import asset_import
    from annotation_retrieval import build_candidate,IDENTITY,Y_TO_Z
    compositor=asset_import.load_module('basis_compositor',CODE.parent/'base/blender_compose_asset_first_scene.py')
    args.out.mkdir(parents=True,exist_ok=True)
    results=[]
    for up,unit in [('Z',1),('Y',1),('Z',.01),('Y',.01)]:
        path=args.out/f'fixture_{up}_{unit}.usda'
        stage=Usd.Stage.CreateNew(str(path))
        UsdGeom.SetStageUpAxis(stage,up)
        UsdGeom.SetStageMetersPerUnit(stage,unit)
        mesh=UsdGeom.Mesh.Define(stage,'/fixture')
        mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(x,y,z) for x,y,z in
            [(0,0,0),(1,0,0),(1,2,0),(0,2,0),(0,0,3),(1,0,3),(1,2,3),(0,2,3)]]))
        mesh.CreateFaceVertexCountsAttr([4]*6)
        mesh.CreateFaceVertexIndicesAttr([0,3,2,1,4,5,6,7,0,1,5,4,1,2,6,5,2,3,7,6,3,0,4,7])
        stage.GetRootLayer().Save()
        del stage
        transform=list(Y_TO_Z if up=='Y' else IDENTITY)
        for key in (0,1,2,4,5,6,8,9,10):
            transform[key]*=unit
        expected=[unit,3*unit,2*unit] if up=='Y' else [unit,2*unit,3*unit]
        record={'asset_id':path.stem,'canonical_path':str(path),'category':'cabinet','dimensions_m':expected,
            'canonical_transform':transform,'units_and_up_axis':{'up_axis':up,'meters_per_unit':unit},
            'direction_annotation':{'front_axis':'+Z' if up=='Y' else '-Y','axis_frame':'native_canonical_file_world_coordinates'},
            'annotation_status':{'direction':'candidate','dimensions':'measured_unverified'},
            'field_values':{'coordinate_transform':{'source_to_offline_canonical':transform}}}
        candidate=build_candidate(record)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        entity=dict(candidate,entity_id=path.stem,role='cabinet',asset_sha256=digest,runtime_sha256=digest,
                    uniform_scale=1,yaw_deg=0,center_xy_m=[0,0],base_z_m=0)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        measured=compositor._import_entity(entity)
        actual=measured['canonical_dimensions_m']
        passed=all(abs(a-b)<1e-5 for a,b in zip(actual,expected)) and abs(measured['world_min_z_m'])<1e-5
        results.append({'source_up_axis':up,'source_meters_per_unit':unit,'expected_dimensions_m':expected,
            'actual_dimensions_m':actual,'compositor_transform':candidate['canonical_transform'],
            'canonical_front_axis':candidate['canonical_front_axis'],'passed':passed})
    report={'schema':'rhg.annotation_import_basis_validation.v1','passed':all(r['passed'] for r in results),
        'blender_version':bpy.app.version_string,'scope':'synthetic_backend_axis_unit_regression_not_asset_semantic_acceptance','results':results}
    (args.out/'basis_validation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report),flush=True)
    if not report['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
