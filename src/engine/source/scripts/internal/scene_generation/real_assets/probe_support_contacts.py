#!/usr/bin/env python3
"""Measure only selected sources missing current support-contact evidence."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import asset_import as adapter
from probe_selected_assets import unscaled_transform
from source_probe_contract import implementation_signature as importer_signature, configure_preparation_context
from support_contact_cache import item_key, implementation_signature, record_matches, qualified_geometry_item
from source_support import capture_source_geometry, support_geometry_prepared


def main():
    import bpy
    parser = argparse.ArgumentParser()
    for name in ('manifest','out','helpers-dir','geometry-probe'):
        parser.add_argument('--'+name,type=Path,required=True)
    argv = sys.argv[sys.argv.index('--')+1:]
    args = parser.parse_args(argv)
    code,helpers = Path(__file__).resolve().parent,args.helpers_dir
    roots = [str(Path(path).resolve()) for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path]
    configure_preparation_context(roots,bpy.app.version_string)
    importer = importer_signature(code,helpers)
    signature = implementation_signature(code,importer)
    context = dict(blender_version=bpy.app.version_string,mdl_search_paths=roots,
                   importer_signature=importer,support_signature=signature)
    os.environ['RHG_BASE_BLENDER_SCRIPT'] = str(helpers/'base/rhg_fullhome_test_blender_v2.py')
    os.environ['RHG_BLENDER_COMPOSER_PATH'] = str(helpers/'base/blender_compose_asset_first_scene.py')
    os.environ['RHG_PRESERVE_ASSET_MATERIALS'] = '1'
    sys.path.insert(0,str(helpers));sys.path.insert(0,str(helpers/'base'))
    comp = adapter.load_module('support_contact_compositor',helpers/'base/blender_compose_asset_first_scene.py')
    material = adapter.load_module('support_contact_materials',code/'usd_material_compat.py')
    report = json.loads(args.out.read_text()) if args.out.is_file() else {'schema':'source_support_probe.v1','records':[]}
    records = {record['key']:record for record in report.get('records',[])}
    requested, reused, imported = set(),0,0
    failed, pending = [],[]
    geometry_probe = json.loads(args.geometry_probe.read_text())
    for entity in json.loads(args.manifest.read_text())['entities']:
        key = item_key(entity)
        if key in requested:
            continue
        requested.add(key)
        qualified = qualified_geometry_item(entity,geometry_probe,importer)
        if qualified is None:
            pending.append(key)
            print(json.dumps({'source_key':key,'asset_id':entity['asset_id'],'qualification_pending':True,
                              'classification':'source_preparation_pending','contact_rejection_cached':False}),flush=True)
            continue
        old = records.get(key,{})
        if record_matches(entity,old,**context) and (not old.get('passed') or support_geometry_prepared(old)):
            reused += 1
            if not old.get('passed'):
                failed.append(key)
            continue
        record = {'key':key,'asset_id':entity['asset_id'],'canonical_path':entity['canonical_path'],
                  'runtime_path':entity.get('runtime_path') or entity['canonical_path'],
                  'blender_version':bpy.app.version_string,'mdl_search_paths':roots,
                  'probe_implementation_sha256':importer,'support_implementation_sha256':signature,
                  'source_frame_contract':{name:entity.get(name) for name in ('canonical_front_axis','units','up_axis')},
                  'passed':False}
        item = dict(entity,canonical_transform=unscaled_transform(entity['canonical_transform'],entity['uniform_scale']),
                    uniform_scale=1,yaw_deg=0,center_xy_m=[0,0],base_z_m=0,dimensions_m=qualified['source_dimensions_m'])
        try:
            record['source_dependency_sha256'] = material.source_dependencies(item)
            adapter.validate_entities([item])
            bpy.ops.wm.read_factory_settings(use_empty=True)
            measurement = comp._import_entity(item)
            meshes = [bpy.data.objects[name] for name in measurement['mesh_object_names']]
            adapter.correct_verified_reflection_winding(item,meshes)
            compatibility = material.apply_source_material_compatibility(item,meshes,bpy)
            record['source_dependency_sha256'] = material.source_dependencies(item,meshes,compatibility,bpy)
            ratios = [float(actual)/float(expected) for actual,expected in zip(measurement['canonical_dimensions_m'],item['dimensions_m'])]
            if any(not .99 <= ratio <= 1.01 for ratio in ratios):
                raise ValueError('Selected source dimensions changed during support contact measurement')
            for mesh in meshes:
                materials = [adapter.material_record(slot.material) for slot in mesh.material_slots]
                if not materials or any(not image['loaded'] or min(image['size']) <= 0 for entry in materials for image in entry['images']):
                    raise ValueError('Selected support source materials unavailable: '+mesh.name)
            record.update(passed=True,source_support_geometry=capture_source_geometry(meshes,measurement))
            imported += 1
        except Exception as error:
            record['error'] = str(error)
            failed.append(key)
        records[key] = record
        report['records'] = list(records.values())
        adapter.write_json(args.out,report)
        print(json.dumps({'source_key':key,'asset_id':entity['asset_id'],'passed':record['passed']}),flush=True)
    report.update(requested_count=len(requested),imported_count=imported,reused_count=reused,failed_source_keys=failed,pending_source_keys=pending)
    adapter.write_json(args.out,report)
    print(json.dumps({key:report[key] for key in ('requested_count','imported_count','reused_count','failed_source_keys','pending_source_keys')}),flush=True)
    return 1 if failed or pending else 0


if __name__=='__main__':
    sys.exit(main())
