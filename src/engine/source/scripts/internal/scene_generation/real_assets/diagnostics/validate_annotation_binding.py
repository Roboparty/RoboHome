"""Verify the production binder consumes the SQLite annotation pool."""
import argparse
import json
import os
from pathlib import Path
import sys

CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',type=Path,required=True)
    parser.add_argument('--sample-dir',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--library',type=Path,required=True)
    parser.add_argument('--candidate-cache',type=Path,required=True)
    args=parser.parse_args()
    from stage_checkpoint import atomic_json
    import bind_fixed_layout as binding
    from source_probe_contract import configure_preparation_context
    samples=json.loads((args.sample_dir/'selected_annotations_manifest.json').read_text())
    args.out.mkdir(parents=True,exist_ok=True)
    source=args.out/'baseline'
    source.mkdir(exist_ok=True)
    entities=[{key:item[key] for key in ('entity_id','role','room_id','layout_slot_id','center_xy_m','base_z_m','contract_yaw_deg') if key in item}
              for item in samples['entities']]
    for item,sample in zip(entities,samples['entities']):
        item['dimensions_m']=sample['slot_dimensions_m']
        item['yaw_deg']=sample['contract_yaw_deg']
    manifest={'scene_id':'annotation_production_binding_validation','floor_plan':{'rooms':[]},'entities':entities}
    for name in ('composition_manifest.runtime.json','SceneManifest.v16.json'):
        atomic_json(source/name,manifest)
    roots=[path for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path]
    configure_preparation_context(roots,'5.2.1 LTS')
    os.environ.update(RHG_ANNOTATION_INDEX=str(args.index),RHG_CANDIDATE_CACHE_DIR=str(args.candidate_cache),
        RHG_FIXED_GEOMETRY_PROBE=str(args.sample_dir/'source_geometry_probe.json'),
        RHG_ASSET_SELECTION_POLICY='legacy_weighted',RHG_MDL_SEARCH_PATH=os.pathsep.join(roots),
        RHG_PREPARATION_BLENDER_VERSION='5.2.1 LTS')
    # The validation has its own source and output; no scene usage is committed.
    for key in ('RHG_FIXED_SOURCE_CANDIDATES','RHG_FIXED_ORIENTATION_OVERRIDES','RHG_FIXED_SUPPORT_PROBE'):
        os.environ.pop(key,None)
    result=binding.bind_scene(source,args.out/'bound',args.library,CODE.parent,seed=20261012,phase='final')
    bound=json.loads((args.out/'bound/composition_manifest.runtime.json').read_text())
    semantic=binding.validate_bound_semantics(bound)
    selected=[{'entity_id':item['entity_id'],'asset_id':item['asset_id'],
        'has_annotation_reference':bool(item.get('annotation_source')),
        'annotation_status':item.get('annotation_status'),'canonical_front_axis':item['canonical_front_axis']}
        for item in bound['entities']]
    generated=result['retrieval']['generated_annotations']
    report={'passed':generated['completed_annotation_count']==20048 and len(selected)==len(entities)
        and all(item['has_annotation_reference'] for item in selected) and semantic['passed'],
        'production_function':'bind_fixed_layout.bind_scene','generated_annotation_pool':generated,
        'legacy_retrieval':{key:result['retrieval'].get(key) for key in ('cache_hit','cache_key','cache_path')},
        'selected':selected,'semantic_audit':semantic,'formal_registry_modified':False,'model_calls':0,
        'scope':'eight_role_binding_contract_not_full_house_validation'}
    atomic_json(args.out/'production_binding_validation.json',report)
    print(json.dumps(report,indent=2),flush=True)
    if not report['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
