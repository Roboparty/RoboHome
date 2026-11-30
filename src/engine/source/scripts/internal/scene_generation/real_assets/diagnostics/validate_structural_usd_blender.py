"""Isolated selected-material USD binding test; no physics or renderer acceptance."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import bpy
import argparse
import math
import traceback
from pxr import Gf,Sdf,Usd,UsdGeom,UsdShade,UsdLux

def box_face_support(normal, blend=.05, axis_tolerance=1e-6):
    """Cycles BOX corner tests; smooth shading can change the evaluated normal."""
    absolute=[abs(float(value)) for value in normal]
    total=sum(absolute)
    if total <= 1e-12:
        return {'near_single_axis':False,'possible_blend_zone':True,'degenerate_normal':True}
    values=[value/total for value in absolute]
    limit=.5*(1+blend)
    single=any(values[axis]>limit*(values[axis]+values[other[0]]) and
               values[axis]>limit*(values[axis]+values[other[1]])
               for axis,other in ((0,(1,2)),(1,(0,2)),(2,(0,1))))
    return {'near_single_axis':sum(value>axis_tolerance for value in values)==1,
            'possible_blend_zone':not single,'degenerate_normal':False}

def mapping_scale_matches(actual, expected):
    return len(actual)==len(expected) and all(
        math.isclose(float(a),float(b),rel_tol=1e-6,abs_tol=1e-6) for a,b in zip(actual,expected))

def active_pbr_nodes(nodes):
    output=next(node for node in nodes if node.bl_idname=='ShaderNodeOutputMaterial' and node.is_active_output)
    def upstream(node,socket):
        links=node.inputs[socket].links
        if len(links)!=1:raise ValueError('Expected one active link: '+socket)
        return links[0].from_node
    bsdf=upstream(output,'Surface')
    if bsdf.bl_idname!='ShaderNodeBsdfPrincipled':raise ValueError('Active surface is not Principled BSDF')
    color=upstream(bsdf,'Base Color')
    rough=upstream(bsdf,'Roughness')
    normal=upstream(bsdf,'Normal')
    if normal.bl_idname!='ShaderNodeNormalMap':raise ValueError('Active normal is not NormalMap')
    normal_image=upstream(normal,'Color')
    images=[color,rough,normal_image]
    if any(node.bl_idname!='ShaderNodeTexImage' for node in images):raise ValueError('Active PBR channels are not image nodes')
    mappings=[upstream(node,'Vector') for node in images]
    mapping=mappings[0]
    if mapping.bl_idname!='ShaderNodeMapping' or any(node.as_pointer()!=mapping.as_pointer() for node in mappings):
        raise ValueError('Active PBR textures do not share one Mapping')
    geometry=upstream(mapping,'Vector')
    if geometry.bl_idname!='ShaderNodeNewGeometry' or mapping.inputs['Vector'].links[0].from_socket.name!='Position':
        raise ValueError('Active Mapping does not use world Geometry Position')
    return bsdf,normal,mapping,images

parser=argparse.ArgumentParser()
parser.add_argument('--source-scene',type=Path,required=True)
parser.add_argument('--out-root',type=Path,required=True)
parser.add_argument('--repo-root',type=Path,default=next((parent for parent in Path(__file__).resolve().parents if (parent/'scripts/internal/physics_isaac').is_dir()),Path(__file__).resolve().parent/'repo'))
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
REPO=args.repo_root.resolve()
CODE=REPO/'scripts/internal/physics_isaac'
sys.path.insert(0,str(CODE))
import rhg_visual_scene_package_v16_60 as package
import rhg_author_textured_collision_visual_usd_v16_53 as bridge
sys.path.insert(0,str(REPO/'scripts/internal/scene_generation/real_assets'))
import asset_import

SOURCE=args.source_scene.resolve()
ROOT=args.out_root.resolve()
SCENE=ROOT/SOURCE.name
if ROOT.exists():raise ValueError('Use a fresh validation output root')
SCENE.mkdir(parents=True)
def failure_receipt(error_type,error,tb):
    existing=ROOT/'selected_structural_usd_validation.json'
    if existing.is_file() and json.loads(existing.read_text()).get('failures'):
        sys.__excepthook__(error_type,error,tb)
        return
    payload={'passed':False,'scope':'selected structural USD export/bindings only',
             'error_type':error_type.__name__,'error':str(error),
             'traceback':''.join(traceback.format_exception(error_type,error,tb)),
             'source_scene':str(SOURCE),'physics_isaac_status':'not_run',
             'material_appearance_comparison':'not_completed'}
    (ROOT/'selected_structural_usd_validation.json').write_text(json.dumps(payload,indent=2)+'\n')
    sys.__excepthook__(error_type,error,tb)
sys.excepthook=failure_receipt
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write(path,value):Path(path).write_text(json.dumps(value,indent=2)+'\n')
source_blend=SOURCE/(SOURCE.name+'.blend')
source_hash=digest(source_blend)
blend=SCENE/source_blend.name
shutil.copy2(source_blend,blend)
shutil.copy2(SOURCE/'structural_material_manifest.json',SCENE/'structural_material_manifest.json')
for name in ('SceneManifest.v16.json','composition_manifest.runtime.json'):
    shutil.copy2(SOURCE/name,SCENE/name)
composition=json.loads((SCENE/'composition_manifest.runtime.json').read_text())
reference=composition.get('structural_material_manifest',{})
if reference.get('path')!='structural_material_manifest.json' or reference.get('sha256')!=digest(SCENE/'structural_material_manifest.json'):
    raise ValueError('Delivered runtime structural manifest reference is not exact')
materials,record=package.package_structural_material_manifest(SCENE,composition)
contract={'materials':materials,'structural_material_manifest':record}
write(SCENE/'selected_structural_visual_contract.json',contract)
issues=package.structural_contract_issues(SCENE,contract)
if issues:raise ValueError(issues)
bpy.ops.wm.open_mainfile(filepath=str(blend))
selected=json.loads((SCENE/'structural_material_manifest.json').read_text())
blender_inputs={}
box_support_objects={}
for assignment in selected['assignments']:
    obj=bpy.data.objects.get(assignment['object_name'])
    material=obj.material_slots[assignment['material_slot_index']].material if obj else None
    if not material or asset_import.material_record(material)['signature_sha256']!=assignment['material_signature_sha256']:
        raise ValueError('Saved Blender structural material signature differs from persisted assignment')
    nodes=material.node_tree.nodes
    if obj.name not in box_support_objects:
        face_support=[box_face_support(face.normal) for face in obj.data.polygons]
        box_support_objects[obj.name]={'role':assignment['role'],'polygon_count':len(face_support),
            'use_smooth_polygon_count':sum(face.use_smooth for face in obj.data.polygons),
            'near_single_axis_local_face_count':sum(row['near_single_axis'] for row in face_support),
            'possible_BOX_blend_zone_local_face_count':sum(row['possible_blend_zone'] for row in face_support),
            'degenerate_local_normal_count':sum(row['degenerate_normal'] for row in face_support)}
    bsdf,normal,mapping,image_nodes=active_pbr_nodes(nodes)
    blender_inputs[assignment['role']]={'mapping_scale':list(mapping.inputs['Scale'].default_value),
        'normal_strength':normal.inputs['Strength'].default_value,'normal_space':normal.space,
        'bsdf_inputs':{name:[link.from_node.bl_idname+':'+link.from_socket.name for link in bsdf.inputs[name].links]
                       for name in ('Base Color','Roughness','Normal')},
        'image_projections':[{'projection':node.projection,'blend':node.projection_blend,
                             'color_space':node.image.colorspace_settings.name}
                            for node in image_nodes]}
    spec=selected['roles'][assignment['role']]
    if abs(normal.inputs['Strength'].default_value-1)>1e-6:
        raise ValueError('Non-unit Blender normal strength has no verified USD PreviewSurface equivalence')
    if not mapping_scale_matches(mapping.inputs['Scale'].default_value,
                                  (1/spec['texture_scale_m'][0],1/spec['texture_scale_m'][1],1/spec['texture_scale_m'][1])):
        raise ValueError('Saved Blender mapping scale differs from selected source contract')
base=SCENE/'visual_scene_base.usdc'
bpy.ops.wm.usd_export(filepath=str(base),check_existing=False,selected_objects_only=False,
    export_animation=False,export_materials=True,export_uvmaps=True,export_normals=True,
    generate_preview_surface=True,generate_materialx_network=False,export_textures_mode='NEW',
    relative_paths=True,root_prim_path='/World',export_custom_properties=True,
    custom_properties_namespace='rhg',author_blender_name=True,convert_orientation=False,
    export_meshes=True,export_lights=False,export_cameras=False,use_instancing=False)
stage=Usd.Stage.Open(str(base))
modules=(Gf,Sdf,Usd,UsdGeom,UsdShade,UsdLux)
entities=[row['entity_id'] for row in composition['entities']]
def inventory(stage):
    def array_hash(value):return hashlib.sha256(memoryview(value)).hexdigest() if value is not None else None
    return {str(prim.GetPath()):{'points':array_hash(UsdGeom.Mesh(prim).GetPointsAttr().Get()),
             'counts':array_hash(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get()),
             'indices':array_hash(UsdGeom.Mesh(prim).GetFaceVertexIndicesAttr().Get()),
             'world_transform':str(UsdGeom.XformCache().GetLocalToWorldTransform(prim))}
            for prim in stage.Traverse() if prim.GetTypeName()=='Mesh'}
def furniture_bindings(stage):
    return {str(prim.GetPath()):str(UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0].GetPath())
            for prim in stage.Traverse() if prim.GetTypeName() in ('Mesh','GeomSubset') and bridge.extract_entity_id_from_prim(prim,entities)}
def furniture_graphs(stage,bindings):
    result={}
    flattened=stage.Flatten()
    for path in sorted(set(bindings.values())):
        if not path:continue
        layer=Sdf.Layer.CreateAnonymous()
        Sdf.CopySpec(flattened,path,layer,'/Material')
        result[path]=hashlib.sha256(layer.ExportToString().encode()).hexdigest()
    return result
before_geometry=inventory(stage)
before_furniture=furniture_bindings(stage)
before_furniture_graphs=furniture_graphs(stage,before_furniture)
summary=bridge.author_structural_materials(stage,SCENE,contract,modules)
delivery=SCENE/'selected_structural_validation.usdc'
stage.GetRootLayer().Export(str(delivery))
reopened=Usd.Stage.Open(str(delivery))
failures=[]
uv_precision=[]
for row in summary['selected_structural_bindings']:
    prim=reopened.GetPrimAtPath(row['mesh_prim'])
    material=UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    expected='/World/_materials/RHG_structural_v16_60/'+bridge.safe_identifier(row['role'])
    if str(material.GetPath())!=expected:failures.append({'reason':'binding_mismatch','prim':row['mesh_prim']})
    cfg=materials[row['role']]
    for channel,input_name in (('baseColor','diffuseColor'),('roughness','roughness'),('normal','normal')):
        shader=UsdShade.Shader(reopened.GetPrimAtPath(expected+'/'+input_name+'_Texture'))
        texture=shader.GetInput('file').Get()
        texture_path=SCENE/texture.path if texture else None
        if not texture_path or not texture_path.is_file() or digest(texture_path)!=cfg['channels'][channel]['sha256']:
            failures.append({'reason':'channel_hash_mismatch','role':row['role'],'channel':channel})
        preview=UsdShade.Shader(reopened.GetPrimAtPath(expected+'/PreviewSurface'))
        connection=preview.GetInput(input_name).GetConnectedSource()
        if not connection or str(connection[0].GetPath())!=str(shader.GetPath()) or str(connection[1])!=('r' if channel=='roughness' else 'rgb'):
            failures.append({'reason':'channel_not_connected','role':row['role'],'channel':channel})
        if shader.GetInput('sourceColorSpace').Get()!=cfg['channels'][channel]['color_space']:
            failures.append({'reason':'channel_color_space_mismatch','role':row['role'],'channel':channel})
        uv_connection=shader.GetInput('st').GetConnectedSource()
        reader=UsdShade.Shader(uv_connection[0].GetPrim()) if uv_connection else None
        if not reader or reader.GetIdAttr().Get()!='UsdPrimvarReader_float2' or reader.GetInput('varname').Get()!='st':
            failures.append({'reason':'texture_uv_not_connected','role':row['role'],'channel':channel})
        if channel=='normal' and (tuple(shader.GetInput('scale').Get() or ())!=(2.,2.,2.,1.) or tuple(shader.GetInput('bias').Get() or ())!=(-1.,-1.,-1.,0.)):
            failures.append({'reason':'normal_decode_mismatch','role':row['role']})
    st=UsdGeom.PrimvarsAPI(prim).GetPrimvar('st')
    if not st or st.GetInterpolation()!='faceVarying':failures.append({'reason':'missing_world_uv','prim':row['mesh_prim']})
    else:
        mesh=UsdGeom.Mesh(prim)
        counts=mesh.GetFaceVertexCountsAttr().Get()
        uv_values=st.ComputeFlattened()
        if len(uv_values)!=sum(counts):failures.append({'reason':'uv_count_mismatch','prim':row['mesh_prim']})
        transform=UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        world=[transform.Transform(Gf.Vec3d(*point)) for point in mesh.GetPointsAttr().Get()]
        indices=mesh.GetFaceVertexIndicesAttr().Get()
        expected_uv=[]
        offset=0
        sx,sy=cfg['texture_scale_m']
        for count in counts:
            face=[world[index] for index in indices[offset:offset+count]]
            offset+=count
            local_points=mesh.GetPointsAttr().Get()
            local_face=[local_points[index] for index in indices[offset-count:offset]]
            normal=Gf.Cross(local_face[1]-local_face[0],local_face[2]-local_face[0])
            axis=max(range(3),key=lambda index:abs(normal[index]))
            expected_uv.extend(((1-point[1]/sy if normal[0]<0 else point[1]/sy),point[2]/sy) if axis==0 else
                               ((1-point[0]/sx if normal[1]>0 else point[0]/sx),point[2]/sy) if axis==1 else
                               ((1-point[1]/sy if normal[2]>0 else point[1]/sy),point[0]/sx) for point in face)
        expected_float32=[Gf.Vec2f(*value) for value in expected_uv]
        double_delta=max((abs(a-b) for first,second in zip(uv_values,expected_uv) for a,b in zip(first,second)),default=0)
        storage_delta=max((abs(a-b) for first,second in zip(uv_values,expected_float32) for a,b in zip(first,second)),default=0)
        uv_precision.append({'prim':row['mesh_prim'],'max_double_reference_delta':double_delta,'max_float32_reference_delta':storage_delta})
        if storage_delta>1e-6:
            failures.append({'reason':'uv_world_scale_mismatch','prim':row['mesh_prim']})
after_geometry=inventory(reopened)
after_furniture=furniture_bindings(reopened)
after_furniture_graphs=furniture_graphs(reopened,after_furniture)
if before_geometry!=after_geometry:failures.append({'reason':'geometry_changed','added_meshes':sorted(set(after_geometry)-set(before_geometry))})
if before_furniture!=after_furniture:failures.append({'reason':'furniture_binding_changed'})
if before_furniture_graphs!=after_furniture_graphs:failures.append({'reason':'furniture_shader_graph_changed'})
if digest(source_blend)!=source_hash or digest(blend)!=source_hash:failures.append({'reason':'durable_blend_changed'})
report={'passed':not failures,'failures':failures,'scope':'selected structural USD export/bindings only',
        'blender_version':bpy.app.version_string,'source_blend_sha256':source_hash,
        'base_usd_sha256':digest(base),'delivery_usd_sha256':digest(delivery),
        'manifest_sha256':digest(SCENE/'structural_material_manifest.json'),
        'geometry_preserved':before_geometry==after_geometry,'furniture_bindings_preserved':before_furniture==after_furniture,
        'furniture_shader_graphs_preserved':before_furniture_graphs==after_furniture_graphs,
        'furniture_mesh_count':len(before_furniture),'selected_mesh_count':len(summary['selected_structural_bindings']),
        'role_surface_counts':selected['application']['role_surface_counts'],
        'target_absent_roles':selected['application']['target_absent_roles'],
        'selected_material_ids':record['material_ids'],'structural_summary':summary,
        'blender_actual_material_inputs':blender_inputs,
        'uv_precision_comparison':uv_precision,
        'actual_BOX_support':{'objects':box_support_objects,
            'totals':{key:sum(row[key] for row in box_support_objects.values()) for key in
                      ('polygon_count','use_smooth_polygon_count','near_single_axis_local_face_count',
                       'possible_BOX_blend_zone_local_face_count','degenerate_local_normal_count')},
            'actual_flat_no_blend_transition_scope':bool(box_support_objects) and all(
                row['use_smooth_polygon_count']==0 and row['possible_BOX_blend_zone_local_face_count']==0
                and row['degenerate_local_normal_count']==0 for row in box_support_objects.values()),
            'normal_basis':'saved Blender local polygon normals; smooth/interpolated shading separately counted',
            'usd_mapping':'signed object face axis; world-position physical scaling; faceVarying st',
            'usd_normal':'OpenGL texture decode scale(2,2,2,1) bias(-1,-1,-1,0); tangent visual comparison pending'},
        'physics_isaac_status':'not_run','material_appearance_comparison':'single_face_BOX_coordinates_checked_full_renderer_visual_equivalence_pending',
        'mapping_limitations':['BOX blend .05 multi-axis transition cannot be represented by single st UV',
                               'Blender tangent NormalMap versus USD tangent basis remains visually unverified'],
        'projection_reference':'https://github.com/blender/blender/blob/v5.0.0/intern/cycles/kernel/svm/image.h'}
write(ROOT/'selected_structural_usd_validation.json',report)
print(json.dumps(report,indent=2),flush=True)
if failures:raise RuntimeError('Selected structural USD validation failed')
