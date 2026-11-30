"""Blender readback of an unscaled source-preserving kitchen assembly proposal."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from native_glb_assembly import read
from stage_checkpoint import atomic_json,fingerprint


def points(path,transform):
    doc,blob=read(path);result=[]
    def visit(index,translation):
        node=doc['nodes'][index]
        if any(k in node for k in ('matrix','rotation','scale')):raise ValueError('Unexpected non-translation source node')
        translation=[translation[i]+node.get('translation',[0,0,0])[i] for i in range(3)]
        if 'mesh' in node:
            for primitive in doc['meshes'][node['mesh']]['primitives']:
                a=doc['accessors'][primitive['attributes']['POSITION']];view=doc['bufferViews'][a['bufferView']]
                if a['componentType']!=5126 or a['type']!='VEC3':raise ValueError('Unsupported position representation')
                start=view.get('byteOffset',0)+a.get('byteOffset',0);stride=view.get('byteStride',12)
                for j in range(a['count']):
                    raw=struct.unpack_from('<fff',blob,start+j*stride);raw=[raw[i]+translation[i] for i in range(3)]
                    result.append(tuple(sum(transform[i*4+k]*raw[k] for k in range(3))+transform[i*4+3] for i in range(3)))
        for child in node.get('children',[]):visit(child,translation)
    for root in doc['scenes'][doc.get('scene',0)]['nodes']:visit(root,[0,0,0])
    return result


def main():
    import bpy
    from mathutils import Vector,kdtree
    import asset_import as adapter
    import usd_material_compat as material
    from source_support import polygon_hull
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--helpers-dir',type=Path,required=True)
    p.add_argument('--output-dir',type=Path)
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);root=a.root;out=a.output_dir or root
    out.mkdir(parents=True,exist_ok=True)
    comp=adapter.load_module('native_pair_compositor',a.helpers_dir/'base/blender_compose_asset_first_scene.py')
    entities=json.loads((root/'source_manifest.measured.json').read_text())['entities']
    parent=next(e for e in entities if e['entity_id']=='native_counter');child=next(e for e in entities if e['entity_id']=='native_sink')
    def anchor(entity):
        pts=points(entity['runtime_path'],entity['canonical_transform'])
        hull=comp._polygon_hull([(p[0],p[1]) for p in pts]);xy=comp._polygon_centroid(hull)
        return [*xy,min(p[2] for p in pts)]
    pa,ca=anchor(parent),anchor(child);relative=[ca[i]-pa[i] for i in range(3)]
    child.update(center_xy_m=relative[:2],base_z_m=relative[2],supported_by_entity_id=parent['entity_id'])
    bpy.ops.wm.read_factory_settings(use_empty=True);measured={};entity_meshes={}
    for item in entities:
        if item['entity_id']=='native_upper':continue
        m=comp._import_entity(item);meshes=[bpy.data.objects[n] for n in m['mesh_object_names']]
        material.apply_source_material_compatibility(item,meshes,bpy)
        m['world_bbox_m']=list(adapter.mesh_bounds(meshes));measured[item['entity_id']]=m;entity_meshes[item['entity_id']]=meshes
    parent_meshes=entity_meshes['native_counter'];child_meshes=entity_meshes['native_sink']
    top=max(p['height_m'] for p in adapter.upward_planes(parent_meshes) if p['area_m2']>.02)
    low,high=adapter.mesh_bounds(child_meshes);rim=adapter.choose_rim_plane(adapter.upward_planes(child_meshes),low,high)
    openings=adapter.worktop_openings(parent_meshes,top)
    rim_gap=abs(rim['height_m']-top)
    if not openings or rim_gap>.005:raise ValueError('Authored native sink/worktop installation lacks a matching opening or rim contact')
    actual_points=[tuple(obj.matrix_world@v.co) for obj in parent_meshes+child_meshes for v in obj.data.vertices]
    recipe=json.loads((root/'recipe.json').read_text())
    expected=[]
    whole=recipe['source_sink_unit']
    for point in points(whole['runtime_path'],whole['canonical_transform']):expected.append(tuple(point[i]-pa[i] for i in range(3)))
    for part in recipe['counter']['parts'][1:]:
        for point in points(part['runtime_path'],parent['canonical_transform']):
            raw_delta=part['translation_raw_xyz'];matrix=parent['canonical_transform']
            delta=[sum(matrix[i*4+k]*raw_delta[k] for k in range(3)) for i in range(3)]
            expected.append(tuple(point[i]+delta[i]-pa[i] for i in range(3)))
    if len(expected)!=len(actual_points):raise ValueError('Native recomposition changed source vertex multiplicity')
    tree=kdtree.KDTree(len(actual_points))
    for i,point in enumerate(actual_points):tree.insert(Vector(point),i)
    tree.balance();error=max(tree.find(Vector(p))[2] for p in expected)
    if error>5e-5:raise ValueError('Native recomposition changed source geometry')
    # Explicit views from both sides distinguish functional front from the
    # generator's historical, misleading "front_oblique" camera name.
    scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=16
    scene.render.resolution_x=768;scene.render.resolution_y=512;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='AgX'
    scene.world=bpy.data.worlds.new('NativePairWorld');scene.world.use_nodes=True
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.5
    bpy.ops.object.light_add(type='AREA',location=(1,-2,3));bpy.context.object.data.energy=300;bpy.context.object.data.size=3
    bpy.context.object.rotation_euler=(Vector((0,0,.5))-bpy.context.object.location).to_track_quat('-Z','Y').to_euler()
    views=[]
    for name,location in [('from_negY',(2,-3,2)),('from_posY',(2,3,2)),('top',(0,0,4))]:
        bpy.ops.object.camera_add(location=location);camera=bpy.context.object;camera.data.type='ORTHO';camera.data.ortho_scale=2.3
        camera.rotation_euler=(Vector((0,0,.55))-camera.location).to_track_quat('-Z','Y').to_euler();scene.camera=camera
        path=out/(name+'.png');scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
        views.append({'name':name,'path':str(path),'sha256':adapter.sha256(path),'location':location})
    report={'schema':'rhg.native_kitchen_pair_qualification.v1','passed':True,
        'parent_asset_id':parent['asset_id'],'child_asset_id':child['asset_id'],
        'parent_runtime_sha256':parent['runtime_sha256'],'child_runtime_sha256':child['runtime_sha256'],
        'parent_canonical_transform':parent['canonical_transform'],'child_canonical_transform':child['canonical_transform'],
        'source_manifest_path':str(root/'source_manifest.measured.json'),'source_manifest_sha256':adapter.sha256(root/'source_manifest.measured.json'),
        'recipe_path':str(root/'recipe.json'),
        'source_recipe_sha256':adapter.sha256(root/'recipe.json'),
        'parent_anchor_in_authored_frame_m':pa,'child_anchor_in_authored_frame_m':ca,
        'relative_child_center_xy_m':relative[:2],'relative_child_base_z_m':relative[2],'relative_yaw_deg':0,
        'parent_top_m':top,'sink_rim_m':rim['height_m'],'rim_contact_gap_m':rim_gap,'source_openings':openings,
        'native_recomposition_vertex_count':len(expected),'native_recomposition_max_error_m':error,
        'source_geometry_scaled':False,'source_geometry_cut':False,'source_materials_replaced':False,
        'views':views,'physical_qualification':'not_run','scope':'authored_geometry_recomposition_and_static_installation_only'}
    atomic_json(out/'pair_qualification.json',report)
    bpy.ops.wm.save_as_mainfile(filepath=str(out/'native_pair_qualified.blend'))
    print(json.dumps({k:report[k] for k in ('passed','native_recomposition_max_error_m','rim_contact_gap_m')}),flush=True)


if __name__=='__main__':main()
