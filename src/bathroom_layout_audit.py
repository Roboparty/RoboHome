"""Read saved bathroom extents with the generator's parameterized preferences."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from engine.source.scripts.internal.scene_generation.real_assets import bathroom_relations as rules
from layout_conventions_audit import footprint
from residential_profile import load_profile

def evaluate_manifest(manifest,config=None):
    cfg=rules.validate_config(config if config is not None else load_profile()['group_layout']['bathroom'])
    plan=manifest['floor_plan'];half=float(plan.get('wall_thickness_m',.2))/2
    results=[]
    def front(e):
        f=e.get('world_front_vector_xy') or e.get('applied_world_front_vector_xy')
        if not isinstance(f,(list,tuple)) or len(f)!=2:return None
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in f):return None
        return f
    for room in plan['rooms']:
        rid=room['room_id']
        if not rules.active(plan,rid,cfg):continue
        valid=[];unknown=[]
        for e in manifest.get('entities',[]):
            if e.get('room_id')!=rid:continue
            try:
                b=footprint(e).bounds
                if len(b)!=4 or not all(math.isfinite(v) for v in b) or b[0]>=b[2] or b[1]>=b[3]:raise ValueError('invalid bounds')
                valid.append(dict(e,_bathroom_saved_bounds=list(b)))
            except (KeyError,TypeError,ValueError,IndexError):
                unknown.append(dict(entity_id=e.get('entity_id'),metric='saved_geometry',value=None,status='unknown'))
        x0,y0,x1,y1=room['bounds_m'];inner=[x0+half,y0+half,x1-half,y1-half]
        result=rules.evaluate(valid,rid,plan,inner,lambda e:e['_bathroom_saved_bounds'],front,cfg)
        for key in result['unknown_terms']:result['terms'][key]=None
        if unknown:
            # Unknown bodies may occupy every apparently free region. Preserve
            # wall-only measurements, but do not issue obstacle-dependent passes.
            result['dry_routes']=[]
            unknown_ids={row['entity_id'] for row in unknown}
            unknown_kinds={rules.semantic(e) for e in manifest.get('entities',[]) if e.get('entity_id') in unknown_ids}
            if 'shower' in unknown_kinds:result['terms']['bath_entry_facing']=None
            if unknown_kinds&{'shower','toilet'}:result['terms']['bath_pair_group']=None
            dependent={'front_clearance_m','dry_route_available','wet_zone_free_ratio'}
            if unknown_kinds&{'shower','toilet'}:dependent.add('same_wall_shower_pair_loss')
            for measurement in result['measurements']:
                key=measurement['metric']
                if key in dependent or key.startswith(('side_fixture_','side_center_fixture_')):
                    measurement.update(value=None,status='unknown',reason='room_contains_unknown_geometry')
            for key in ('bath_front','bath_sides','bath_wet_zone','bath_dry_route'):
                result['terms'][key]=None
            kinds={rules.semantic(e) for e in manifest.get('entities',[]) if e.get('room_id')==rid}
            result['missing_functions']=[k for k in ('sink','toilet') if k not in kinds]+([] if kinds&{'shower','bathtub'} else ['shower_or_bathtub'])
        result['all_obstacle_geometry_known']=not unknown
        result.update(room_id=rid,net_bounds_m=inner,geometry_basis='saved_world_bbox_or_rotated_dimension_proxy')
        result['measurements']+=unknown
        results.append(result)
    return dict(schema='rhg.bathroom-layout-audit.v1',config=cfg,rooms=results,physical_qualification_claimed=False)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',required=True,type=Path);p.add_argument('--out',required=True,type=Path)
    args=p.parse_args()
    if args.manifest.resolve()==args.out.resolve():p.error('Output must differ from input')
    raw=args.manifest.read_bytes();result=evaluate_manifest(json.loads(raw))
    result['source']={'manifest':str(args.manifest.resolve()),'sha256':hashlib.sha256(raw).hexdigest()}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({'output':str(args.out),'rooms':len(result['rooms'])},ensure_ascii=False))

if __name__=='__main__':main()
