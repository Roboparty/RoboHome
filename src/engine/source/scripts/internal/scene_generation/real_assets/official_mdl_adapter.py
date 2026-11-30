"""Blender bridge for hash-bound official SDK compilation and baking."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import re

_FILE_HASHES={}


def digest(path):
    path=Path(path);stat=path.stat();key=(str(path.resolve()),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
    if key in _FILE_HASHES:return _FILE_HASHES[key]
    h=hashlib.sha256()
    with open(path,'rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    after=path.stat()
    if (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns):raise OSError('File changed while hashing: '+str(path))
    _FILE_HASHES[key]=h.hexdigest();return _FILE_HASHES[key]


def runtime_identity(settings=None):
    configured=settings is not None
    settings=settings or {}
    root=settings.get('mdl_sdk_root') if configured else os.environ.get('RHG_MDL_SDK_ROOT')
    result={'backend':settings.get('mdl_backend',os.environ.get('RHG_MDL_BACKEND','official_sdk')),
        'adapter_sha256':digest(__file__),'worker_sha256':digest(Path(__file__).with_name('mdl_sdk_worker.py')),
        'bake_resolution':int(settings.get('mdl_bake_resolution',os.environ.get('RHG_MDL_BAKE_RESOLUTION','1024')))}
    if result['backend']=='legacy':return result
    if not root:return dict(result,available=False)
    root=Path(root)
    files=[root/'lib'/name for name in ('libmdl_sdk.so','mdl_distiller.so','nv_openimageio.so','dds.so')]
    files.extend((root/'lib/python').glob('_pymdlsdk*.so'));files.append(root/'lib/python/pymdlsdk.py')
    if not all(p.is_file() for p in files):return dict(result,available=False,root=str(root))
    return dict(result,available=True,sdk_binary_sha256={str(p.relative_to(root)):digest(p) for p in files},
        worker_python=str(settings.get('mdl_sdk_python') if configured else os.environ.get('RHG_MDL_SDK_PYTHON')))


def shader_request(shader,source,compat):
    from pxr import UsdShade
    nodes={};module_dirs=[];pending=[shader];source_inputs={}
    while pending:
        current=pending.pop();key=str(current.GetPath())
        if key in nodes:continue
        prim=current.GetPrim();attr=prim.GetAttribute('info:mdl:sourceAsset')
        if not attr or not attr.Get():raise ValueError('Connected shader is not an authored MDL call: '+key)
        program=compat.resolve_mdl_program(compat.plain(attr.Get(),attr),source)
        sub=prim.GetAttribute('info:mdl:sourceAsset:subIdentifier').Get()
        if not sub:raise ValueError('Missing authored MDL subIdentifier: '+key)
        node={'module_path':str(program),'module_sha256':digest(program),'subidentifier':str(sub),'inputs':{}}
        configured=compat.mdl_search_roots()
        package_root=next((p for p in configured if program.is_relative_to(p)),None)
        if package_root is None:
            package_root=program.parent
            for parent in program.parents:
                if parent.name.lower() in {'materials','mdl'}:
                    package_root=parent
                    relative=program.relative_to(parent)
                    if len(relative.parts)>1 and re.fullmatch(r'\d{4}_\d+(?:_\d+)?',relative.parts[0]):package_root=parent/relative.parts[0]
                    break
        node['module_root']=str(package_root)
        module_dirs.append(str(package_root));nodes[key]=node
        for socket in current.GetInputs():
            attribute=socket.GetAttr();connection=socket.GetConnectedSource()
            if connection:
                target=UsdShade.Shader(connection[0].GetPrim())
                if not target:raise ValueError('Unsupported connected USD value: '+str(attribute.GetPath()))
                node['inputs'][socket.GetBaseName()]={'connection':str(target.GetPath()),'output':str(connection[1])};pending.append(target)
            else:
                value=compat.plain(socket.Get(),attribute)
                if isinstance(value,dict) and 'path' in value:
                    resource=compat.resolve_texture(value,program);value['resolved_path']=str(resource)
                    value['sha256']=digest(resource)
                    color_space=attribute.GetColorSpace()
                    value['gamma']=1.0 if color_space in {'raw','linear'} else 2.2 if color_space=='sRGB' else 0.0
                    value['gamma_authored']=color_space in {'raw','linear','sRGB'}
                node['inputs'][socket.GetBaseName()]={'value':value,'usd_type':str(socket.GetTypeName())}
    sdk_root=os.environ.get('RHG_MDL_SDK_ROOT');python=os.environ.get('RHG_MDL_SDK_PYTHON')
    if not sdk_root or not python:raise RuntimeError('Official MDL SDK requires RHG_MDL_SDK_ROOT and RHG_MDL_SDK_PYTHON; no fallback material is created')
    roots=list(dict.fromkeys(module_dirs+[str(x) for x in compat.mdl_search_roots()]))
    return {'schema':'rhg.official_mdl_request.v1','sdk_root':sdk_root,'nodes':nodes,'root':str(shader.GetPath()),
            'search_paths':roots,'resolution':int(os.environ.get('RHG_MDL_BAKE_RESOLUTION','1024')),'samples':4,
            'source_path':str(source),'source_sha256':digest(source)},python


def compile_and_bake(shader,source,compat):
    if os.environ.get('RHG_MATERIAL_PHASE') != 'offline_prepare':
        raise RuntimeError('MDL compilation/baking is offline-only; prepare an accepted material library first')
    request,python=shader_request(shader,source,compat);worker=Path(__file__).with_name('mdl_sdk_worker.py')
    request['worker_sha256']=digest(worker)
    sdk=Path(request['sdk_root']);request['sdk_identity']=runtime_identity();request['sdk_binary_sha256']=request['sdk_identity']['sdk_binary_sha256']
    key=hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest()
    cache=Path(os.environ['RHG_MDL_BAKE_CACHE'])/key
    result_path=cache/'result.json'
    if result_path.is_file():
        result=json.loads(result_path.read_text())
        dependencies=(result.get('compile') or {}).get('module_dependencies',{})
        resources=(result.get('compile') or {}).get('active_resources',[])
        output_textures=[{'path':r['texture'],'sha256':r['sha256']} for r in result.get('channels',{}).values() if 'texture' in r]
        if result.get('passed') and all(Path(p).is_file() and digest(p)==sha for p,sha in dependencies.items()) and all(Path(r['path']).is_file() and digest(r['path'])==r['sha256'] for r in resources+output_textures):
            return result,request,cache
    # Each failed attempt gets a new output directory; no overwritten failures.
    if cache.exists():cache=cache/('attempt_'+str(time.time_ns()))
    cache.mkdir(parents=True);request_path=cache/'request.json';request_path.write_text(json.dumps(request,indent=2))
    env=os.environ.copy();env['LD_LIBRARY_PATH']=str(sdk/'lib')+os.pathsep+env.get('LD_LIBRARY_PATH','')
    with (cache/'worker.log').open('w') as log:
        completed=subprocess.run([python,str(worker),'--request',str(request_path),'--out',str(cache)],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
    if not (cache/'result.json').is_file():raise RuntimeError('MDL worker process failed: '+str(completed.returncode)+' log='+str(cache/'worker.log'))
    result=json.loads((cache/'result.json').read_text())
    if completed.returncode or not result.get('passed'):raise RuntimeError('Official MDL '+result['stage']+' failed: '+result.get('error','unknown')+' result='+str(cache/'result.json'))
    return result,request,cache


def bind_material(material,result,bpy):
    channels=result['channels']
    displacement=channels.get('displacement',{})
    if 'texture' in displacement or any(abs(x)>1e-7 for x in displacement.get('value',[0,0,0])):
        raise ValueError('Nonzero MDL displacement needs explicit geometry preparation; frozen geometry is not silently changed')
    # Build separately. A binding failure does not destroy a native material.
    replacement=bpy.data.materials.new(material.name+'__official_mdl');replacement.use_nodes=True
    nodes=replacement.node_tree.nodes;links=replacement.node_tree.links;nodes.clear()
    bsdf=nodes.new('ShaderNodeBsdfPrincipled');output=nodes.new('ShaderNodeOutputMaterial');links.new(bsdf.outputs['BSDF'],output.inputs['Surface'])
    uv=nodes.new('ShaderNodeTexCoord').outputs['UV'];cache={}
    def channel(name):
        if name in cache:return cache[name]
        row=channels[name]
        if 'texture' not in row:return row['value']
        node=nodes.new('ShaderNodeTexImage');node.image=bpy.data.images.load(row['texture'],check_existing=True);node.image.colorspace_settings.name='Non-Color'
        links.new(uv,node.inputs['Vector']);cache[name]=node.outputs['Color'];return cache[name]
    def attach(value,socket):
        if hasattr(value,'is_output'):links.new(value,socket)
        elif isinstance(value,list):socket.default_value=tuple(value)+((1.,) if len(socket.default_value)==4 and len(value)==3 else ())
        else:socket.default_value=value
    def normal(name,target):
        if name not in channels:return
        value=channel(name)
        if isinstance(value,list) and max(abs(v-e) for v,e in zip(value,[0,0,1]))<1e-6:return
        mult=nodes.new('ShaderNodeVectorMath');mult.operation='SCALE';attach(value,mult.inputs[0]);mult.inputs['Scale'].default_value=.5
        add=nodes.new('ShaderNodeVectorMath');add.operation='ADD';links.new(mult.outputs['Vector'],add.inputs[0]);add.inputs[1].default_value=(.5,.5,.5)
        node=nodes.new('ShaderNodeNormalMap');links.new(add.outputs['Vector'],node.inputs['Color']);links.new(node.outputs['Normal'],bsdf.inputs[target])
    mapping={'base_color':'Base Color','metallic':'Metallic','roughness':'Roughness','opacity':'Alpha',
             'specular':'Specular IOR Level','clearcoat_weight':'Coat Weight','clearcoat_roughness':'Coat Roughness',
             'anisotropy':'Anisotropic','anisotropy_rotation':'Anisotropic Rotation','transparency':'Transmission Weight','emission':'Emission Color'}
    for name,target in mapping.items():
        if name in channels:attach(channel(name),bsdf.inputs[target])
    if 'emission' in channels:bsdf.inputs['Emission Strength'].default_value=1
    ior=channels.get('volume_ior',{}).get('value')
    if ior:
        if max(ior)-min(ior)>1e-4:raise ValueError('Spectral IOR needs a separate dispersion model')
        bsdf.inputs['IOR'].default_value=float(ior[0])
    normal('normal','Normal');normal('clearcoat_normal','Coat Normal')
    limitations=[]
    if 'transmission_color' in channels:
        mix=nodes.new('ShaderNodeMixRGB');mix.blend_type='MIX'
        attach(channel('transparency'),mix.inputs[0]);attach(channel('base_color'),mix.inputs[1]);attach(channel('transmission_color'),mix.inputs[2])
        links.new(mix.outputs['Color'],bsdf.inputs['Base Color'])
        limitations.append({'channel':'transmission_color','status':'single_Principled_reflection_transmission_tint_approximation'})
    thin=channels.get('thin_walled',{}).get('value',False)
    if thin:
        thin_input=bsdf.inputs.get('Thin Wall') or bsdf.inputs.get('Thin Walled')
        if thin_input:thin_input.default_value=True
        else:limitations.append({'channel':'thin_walled','status':'renderer_lacks_native_thin_wall_input; appearance_review_required'})
    def coefficient_volume(name,kind):
        if name not in channels:return None
        value=channel(name)
        if isinstance(value,list) and max(abs(x) for x in value)<1e-8:return None
        volume=nodes.new(kind)
        if isinstance(value,list):
            if min(value)<0:raise ValueError('Negative source volume coefficient')
            density=max(value);color=[v/density for v in value]
            volume.inputs['Density'].default_value=density
            volume.inputs['Color'].default_value=tuple(1-v if kind=='ShaderNodeVolumeAbsorption' else v for v in color)+(1.,)
        else:
            separate=nodes.new('ShaderNodeSeparateXYZ');attach(value,separate.inputs[0])
            maximum=nodes.new('ShaderNodeMath');maximum.operation='MAXIMUM';links.new(separate.outputs[0],maximum.inputs[0]);links.new(separate.outputs[1],maximum.inputs[1])
            maximum2=nodes.new('ShaderNodeMath');maximum2.operation='MAXIMUM';links.new(maximum.outputs[0],maximum2.inputs[0]);links.new(separate.outputs[2],maximum2.inputs[1])
            divide=nodes.new('ShaderNodeVectorMath');divide.operation='DIVIDE';attach(value,divide.inputs[0]);links.new(maximum2.outputs[0],divide.inputs[1]);color=divide.outputs[0]
            if kind=='ShaderNodeVolumeAbsorption':
                inverse=nodes.new('ShaderNodeVectorMath');inverse.operation='SUBTRACT';inverse.inputs[0].default_value=(1,1,1);links.new(color,inverse.inputs[1]);color=inverse.outputs[0]
            links.new(color,volume.inputs['Color']);links.new(maximum2.outputs[0],volume.inputs['Density'])
        return volume
    absorption=coefficient_volume('absorption_coefficient','ShaderNodeVolumeAbsorption')
    scattering=None
    if result.get('source_scattering_semantic')=='DS_INTRINSIC_DF_ANISOTROPIC_VDF':
        scattering=coefficient_volume('scattering_coefficient','ShaderNodeVolumeScatter')
        if scattering and 'volume_anisotropy' in channels:attach(channel('volume_anisotropy'),scattering.inputs['Anisotropy'])
    elif result.get('source_scattering_semantic') not in {None,'constant'}:
        raise ValueError('Unsupported source volume distribution: '+str(result['source_scattering_semantic']))
    volume_nodes=[node for node in (absorption,scattering) if node]
    if len(volume_nodes)==2:
        add=nodes.new('ShaderNodeAddShader');links.new(volume_nodes[0].outputs[0],add.inputs[0]);links.new(volume_nodes[1].outputs[0],add.inputs[1]);links.new(add.outputs[0],output.inputs['Volume'])
    elif volume_nodes:links.new(volume_nodes[0].outputs[0],output.inputs['Volume'])
    replacement['rhg_mdl_backend']='NVIDIA_MDL_SDK';replacement['rhg_mdl_lossless']=False
    return replacement,limitations


def apply_source_material_compatibility(item,meshes,bpy,compat):
    from pxr import Usd,UsdGeom,UsdShade
    source=Path(item.get('runtime_path') or item['canonical_path'])
    report={'compatibility_script_sha256':digest(__file__),'translated_materials':[],'mesh_slot_bindings':[],
            'source_material_mode':'native_importer_graph','backend':'official_mdl_sdk','preserved_native_materials':[]}
    if source.suffix.lower() not in {'.usd','.usda','.usdc','.usdz'}:return report
    stage=Usd.Stage.Open(str(source))
    if not stage:raise ValueError('USD source unavailable: '+str(source))
    mesh_prims={}
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh):mesh_prims.setdefault(prim.GetName(),[]).append(prim)
    translated={}
    for mesh in meshes:
        name=mesh.name.split('entity__'+item['entity_id']+'__',1)[-1]
        names={name,re.sub(r'\.\d{3}$','',name)}
        matches={str(p.GetPath()):p for n in names for p in mesh_prims.get(n,[])}
        if len(matches)>1:
            chain=[];parent=mesh.parent
            while parent is not None:
                chain.append(re.sub(r'\.\d{3}$','',parent.name));parent=parent.parent
            chain=list(reversed(chain))
            def hierarchy_matches(prim):
                ancestors=str(prim.GetPath()).strip('/').split('/')[:-1]
                return bool(chain) and len(ancestors)>=len(chain) and ancestors[-len(chain):]==chain
            narrowed={path:prim for path,prim in matches.items() if hierarchy_matches(prim)}
            if len(narrowed)==1:matches=narrowed
        for index,slot in enumerate(mesh.material_slots):
            material=slot.material
            if material is None:raise ValueError('Source material slot is empty: '+mesh.name)
            original=material.name
            if original in translated:
                slot.material=translated[original];continue
            if compat.surface_connected(material):
                report['preserved_native_materials'].append(original);continue
            if len(matches)!=1:raise ValueError('Cannot verify exact USD mesh binding: '+name+' '+str(list(matches)))
            prim=next(iter(matches.values()));bound=[]
            for binding_prim in [prim]+[s.GetPrim() for s in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(prim))]:
                source_material,relationship=UsdShade.MaterialBindingAPI(binding_prim).ComputeBoundMaterial()
                if source_material:bound.append((source_material,relationship))
            possible={original,re.sub(r'\.\d{3}$','',original)}
            candidates={str(m.GetPath()):(m,r) for m,r in bound if m.GetPrim().GetName() in possible}
            if len(candidates)!=1:raise ValueError('USD material binding ambiguous: '+name+'/'+original+' '+str(list(candidates)))
            source_material,relationship=next(iter(candidates.values()));connection=None
            for context in ('mdl',''):
                output=source_material.GetSurfaceOutput(context);candidate=output.GetConnectedSource() if output else None
                if candidate and candidate[0].GetPrim().GetAttribute('info:mdl:sourceAsset'):connection=candidate;break
            if not connection:raise ValueError('No authored MDL surface: '+str(source_material.GetPath()))
            shader=UsdShade.Shader(connection[0].GetPrim());result,request,cache=compile_and_bake(shader,source,compat)
            replacement,limitations=bind_material(material,result,bpy);translated[original]=replacement;slot.material=replacement
            record={'blender_material_name':replacement.name,'original_blender_material_name':original,
                    'source_material_prim_path':str(source_material.GetPath()),'source_shader_prim_path':str(shader.GetPath()),
                    'mdl_template_path':request['nodes'][request['root']]['module_path'],
                    'mdl_template_sha256':request['nodes'][request['root']]['module_sha256'],
                    'mdl_dependency_sha256':result['compile']['module_dependencies'],
                    'active_texture_resources':result['compile']['active_resources'],
                    'backend':'NVIDIA_MDL_SDK','compile':result['compile'],'distill':result['distill'],'bake':result['bake'],
                    'binding':{'passed':True,'method':'official_distilled_PBR_channels_to_Principled'},
                    'appearance':result['appearance'],'renderer_mapping_limitations':limitations,
                    'sdk_binary_sha256':request['sdk_binary_sha256'],'bake_result_path':str(cache/'result.json'),
                    'bake_result_sha256':digest(cache/'result.json'),'lossless':False}
            report['translated_materials'].append(record)
            report['mesh_slot_bindings'].append({'mesh_object_name':mesh.name,'source_mesh_prim_path':str(prim.GetPath()),
                'slot_index':index,'source_material_prim_path':str(source_material.GetPath()),'binding_relationship':str(relationship.GetPath())})
    if translated:
        identity=runtime_identity();report.update(source_material_mode='translated_mdl',converter_version=digest(__file__),
            material_pipeline_identity=identity,material_pipeline_sha256=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest())
    return report
