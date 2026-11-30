"""Compile authored MDL call graphs with NVIDIA MDL SDK, then distill and bake.

Runs in the SDK's Python ABI, separately from Blender. No shader-source parsing
or template-name allowlist is used. Failed stages remain explicit in result.json.
"""
import argparse
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback


def digest(path):
    with open(path,'rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(stream.read()).hexdigest()


def valid(obj,label):
    if obj is None or not obj.is_valid_interface():raise ValueError(label)
    return obj


class Compiler:
    def __init__(self,sdk,neuray,transaction,request,result,out):
        self.s=sdk;self.n=neuray;self.t=transaction;self.request=request;self.result=result;self.out=out
        self.f=neuray.get_api_component(sdk.IMdl_factory)
        self.io=neuray.get_api_component(sdk.IMdl_impexp_api)
        self.ef=self.f.create_expression_factory(transaction);self.vf=self.f.create_value_factory(transaction)
        self.context=self.f.create_execution_context();self.loaded={};self.calls={};self.active=set();self.parameter_resolution=[]

    def messages(self):
        return [self.context.get_message(i).get_string() for i in range(self.context.get_messages_count())]

    def definition(self,node):
        name=valid(self.io.get_mdl_module_name(node['module_path']),'module_outside_search_paths').get_c_str()
        if self.io.load_module(self.t,name,self.context)<0:raise ValueError('module_compile_failed: '+str(self.messages()))
        db=self.f.get_db_module_name(name).get_c_str();module=valid(self.t.access_as(self.s.IModule,db),'module_unavailable')
        self.loaded[db]=node['module_path']
        if Path(module.get_filename()).resolve()!=Path(node['module_path']).resolve():raise ValueError('module_search_path_identity_collision')
        wanted=node['subidentifier'];matches=[]
        for i in range(module.get_material_count()):matches.append(module.get_material(i))
        for i in range(module.get_function_count()):matches.append(module.get_function(i))
        matches=[x for x in matches if x[len(db)+2:]==wanted or x[len(db)+2:].split('(')[0]==wanted]
        if len(matches)!=1:raise ValueError('definition_ambiguous_or_absent: '+str(matches)+' wanted='+wanted)
        return valid(self.t.access_as(self.s.IFunction_definition,matches[0]),'definition_unavailable')

    def value(self,typ,value):
        s=self.s;typ=typ.skip_all_type_aliases();kind=typ.get_kind().name
        scalar={'TK_BOOL':'bool','TK_INT':'int','TK_FLOAT':'float','TK_DOUBLE':'double','TK_STRING':'string'}
        if kind in scalar:return getattr(self.vf,'create_'+scalar[kind])(value)
        if kind=='TK_COLOR':
            if len(value)!=3:raise ValueError('MDL color requires three components')
            return self.vf.create_color(*value)
        if kind=='TK_TEXTURE':
            path=value['resolved_path'];texture_type=typ.get_interface(s.IType_texture)
            # Filesystem filenames and absolute MDL resource names are different
            # namespaces. Import the exact hash-bound filename into the SDK DB.
            key=hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
            image_name='rhg::image_'+key;texture_name='rhg::texture_'+key
            image=self.t.create_as(s.IImage,'Image')
            rc=image.reset_file(path,value.get('selector',''))
            if rc!=0:raise ValueError('texture_import_failed: '+path+' '+str(rc))
            if self.t.store(image,image_name)!=0:raise ValueError('image_store_failed')
            texture=self.t.create_as(s.ITexture,'Texture');texture.set_image(image_name);texture.set_gamma(float(value.get('gamma',0)))
            if self.t.store(texture,texture_name)!=0:raise ValueError('texture_store_failed')
            return self.vf.create_texture(texture_type,texture_name)
        if kind=='TK_ENUM':
            result=self.vf.create_enum(typ.get_interface(s.IType_enumeration))
            code=result.set_name(value) if isinstance(value,str) else result.set_value(int(value))
            if code!=0:raise ValueError('invalid_enum_value: '+str(value))
            return result
        compound={'TK_VECTOR':('vector',s.IType_vector),'TK_MATRIX':('matrix',s.IType_matrix),
                  'TK_ARRAY':('array',s.IType_array),'TK_STRUCT':('struct',s.IType_structure)}
        if kind not in compound:raise ValueError('unsupported_authored_value_type: '+kind)
        factory,interface=compound[kind];typed=typ.get_interface(interface)
        result=getattr(self.vf,'create_'+factory)(typed)
        if kind=='TK_ARRAY' and not typed.is_immediate_sized():result.set_size(len(value))
        if kind=='TK_STRUCT':
            if not isinstance(value,dict):raise ValueError('struct_input_requires_named_fields')
            for name,item in value.items():
                index=typed.find_field(name)
                if index>=typed.get_size():raise ValueError('unknown_struct_field: '+name)
                if result.set_field(name,self.value(typed.get_field_type(index),item))!=0:raise ValueError('invalid_struct_field: '+name)
        else:
            if result.get_size()!=len(value):raise ValueError('compound_arity_mismatch: '+kind)
            for i,item in enumerate(value):
                subtype=typed.get_element_type() if kind in {'TK_VECTOR','TK_ARRAY'} else typed.get_element_type()
                if result.set_value(i,self.value(subtype,item))!=0:raise ValueError('compound_assignment_failed')
        return result

    def call(self,node_id):
        if node_id in self.calls:return self.calls[node_id]
        if node_id in self.active:raise ValueError('cyclic_USD_shader_graph')
        self.active.add(node_id);node=self.request['nodes'][node_id];definition=self.definition(node)
        types=definition.get_parameter_types();parameters=self.ef.create_expression_list()
        for name,item in node['inputs'].items():
            typ=types.get_type(name)
            valid(typ,'unknown_authored_parameter: '+name)
            if 'connection' in item:expression=self.ef.create_call(self.call(item['connection']))
            else:
                value=item['value']
                if typ.skip_all_type_aliases().get_kind()==self.s.IType.Kind.TK_TEXTURE and isinstance(value,dict) and not value.get('gamma_authored'):
                    default=definition.get_defaults().get_expression(name)
                    if default.is_valid_interface() and default.get_kind()==self.s.IExpression.Kind.EK_CONSTANT:
                        default_value=default.get_interface(self.s.IExpression_constant).get_value().get_interface(self.s.IValue_texture)
                        if default_value.is_valid_interface():
                            value={**value,'gamma':default_value.get_gamma()}
                            self.parameter_resolution.append({'node':node_id,'parameter':name,'gamma':value['gamma'],'origin':'compiled_MDL_parameter_default'})
                expression=self.ef.create_constant(self.value(typ,value))
            if parameters.add_expression(name,expression)!=0:raise ValueError('parameter_assignment_failed: '+name)
        rc=self.s.ReturnCode();instance=definition.create_function_call(parameters,rc)
        valid(instance,'material_instantiation_failed: '+str(rc.value)+' '+str(self.messages()))
        db='rhg::call_'+str(len(self.calls));check=self.t.store(instance,db)
        if check!=0:raise ValueError('call_store_failed: '+str(check))
        self.calls[node_id]=db;self.active.remove(node_id);return db

    def module_dependencies(self):
        pending=list(self.loaded);seen=set();paths={}
        while pending:
            db=pending.pop()
            if db in seen:continue
            seen.add(db);module=valid(self.t.access_as(self.s.IModule,db),'dependency_module_unavailable')
            filename=module.get_filename()
            if filename:
                if not Path(filename).is_file():raise ValueError('unhashable_module_dependency: '+filename)
                paths[filename]=digest(filename)
            pending.extend(module.get_import(i) for i in range(module.get_import_count()))
        return paths

    def resources(self,compiled):
        records=[]
        for i in range(compiled.get_resources_count()):
            value=compiled.get_resource(i);kind=value.get_kind().name
            if kind=='VK_TEXTURE':
                value=value.get_interface(self.s.IValue_texture);db=value.get_value()
                if not db:continue
                texture=self.t.access_as(self.s.ITexture,db);image=self.t.access_as(self.s.IImage,texture.get_image())
                if image.is_animated() or image.is_uvtile():raise ValueError('animated_or_UDIM_bake_requires_explicit_tile_contract')
                filename=image.get_filename(0,0)
            else:
                filename=value.get_file_path()
            if not filename or not Path(filename).is_file():raise ValueError('unhashable_active_resource: '+str(filename))
            records.append({'path':filename,'sha256':digest(filename),'kind':kind})
        return records

    def semantic(self,compiled,path):
        expr=compiled.lookup_sub_expression(path)
        while expr.is_valid_interface() and expr.get_kind()==self.s.IExpression.Kind.EK_TEMPORARY:
            expr=compiled.get_temporary(expr.get_interface(self.s.IExpression_temporary).get_index())
        call=expr.get_interface(self.s.IExpression_direct_call)
        if not call.is_valid_interface():return 'constant'
        definition=self.t.access_as(self.s.IFunction_definition,call.get_definition())
        return definition.get_semantic().name

    def channels(self,compiled):
        # Traversal of the official transmissive_pbr target contract. These are
        # compiled DAG semantics, independent of source template names/text.
        paths={'normal':'geometry.normal','opacity':'geometry.cutout_opacity','volume_ior':'ior',
               'attenuation_color':'volume.absorption_coefficient.s.v.attenuation',
               'subsurface_color':'volume.absorption_coefficient.s.v.subsurface',
               'attenuation_distance':'volume.scattering_coefficient.s.v.distance',
               'emission':'surface.emission.intensity','displacement':'geometry.displacement'}
        defaults={'metallic':0.,'specular':0.,'roughness':0.,'clearcoat_weight':0.,'clearcoat_roughness':0.,
                  'anisotropy':0.,'anisotropy_rotation':0.,'transparency':0.}
        prefix='surface.scattering.'
        def sem():return self.semantic(compiled,prefix[:-1]).removeprefix('DS_INTRINSIC_DF_')
        if sem()=='CUSTOM_CURVE_LAYER':
            paths.update(clearcoat_weight=prefix+'weight',clearcoat_roughness=prefix+'layer.roughness_u',clearcoat_normal=prefix+'normal');prefix+='base.'
        if sem()=='WEIGHTED_LAYER':paths['normal']=prefix+'normal';prefix+='layer.'
        if sem()=='NORMALIZED_MIX':
            paths.update(metallic=prefix+'components.value1.weight',base_color=prefix+'components.value1.component.tint',
                         roughness=prefix+'components.value1.component.roughness_u.s.r.roughness',
                         anisotropy=prefix+'components.value1.component.roughness_u.s.r.anisotropy',
                         anisotropy_rotation=prefix+'components.value1.component.roughness_u.s.r.rotation')
            prefix+='components.value0.component.'
        if sem()=='CUSTOM_CURVE_LAYER':
            paths.update(specular=prefix+'weight',roughness=prefix+'layer.roughness_u.s.r.roughness',
                         anisotropy=prefix+'layer.roughness_u.s.r.anisotropy',anisotropy_rotation=prefix+'layer.roughness_u.s.r.rotation');prefix+='base.'
        if sem()=='NORMALIZED_MIX':
            paths.update(transparency=prefix+'components.value1.weight',transmission_color=prefix+'components.value1.component.tint');prefix+='components.value0.component.'
        if sem()=='MICROFACET_GGX_VCAVITIES_BSDF':
            if 'metallic' not in paths:defaults['metallic']=1.
            if 'roughness' not in paths:paths['roughness']=prefix+'roughness_u'
            if 'base_color' not in paths:paths['base_color']=prefix+'tint'
        elif sem()=='DIFFUSE_REFLECTION_BSDF':
            if 'base_color' not in paths:paths['base_color']=prefix+'tint'
        if 'base_color' not in paths:raise ValueError('unhandled_distilled_target_structure: '+sem())
        return paths,defaults

    def state_dependencies(self,compiled,path):
        seen=set();states=set();unsupported=[]
        allowed={'DS_INTRINSIC_STATE_NORMAL','DS_INTRINSIC_STATE_GEOMETRY_NORMAL',
                 'DS_INTRINSIC_STATE_TEXTURE_COORDINATE','DS_INTRINSIC_STATE_TEXTURE_TANGENT_U','DS_INTRINSIC_STATE_TEXTURE_TANGENT_V'}
        def walk(expression,owner):
            if not expression.is_valid_interface():return
            kind=expression.get_kind().name
            if kind=='EK_TEMPORARY':
                index=expression.get_interface(self.s.IExpression_temporary).get_index();key=(owner.__iinterface_ptr_as_uint64__(),index)
                if key not in seen:seen.add(key);walk(owner.get_temporary(index),owner)
            elif kind=='EK_DIRECT_CALL':
                call=expression.get_interface(self.s.IExpression_direct_call);name=call.get_definition()
                definition=self.t.access_as(self.s.IFunction_definition,name);semantic=definition.get_semantic().name
                arguments=call.get_arguments()
                if semantic.startswith('DS_INTRINSIC_STATE_'):
                    states.add(semantic)
                    disabled_rounding=False
                    if semantic=='DS_INTRINSIC_STATE_ROUNDED_CORNER_NORMAL':
                        radius=arguments.get_expression('radius')
                        while radius.is_valid_interface() and radius.get_kind()==self.s.IExpression.Kind.EK_TEMPORARY:
                            radius=owner.get_temporary(radius.get_interface(self.s.IExpression_temporary).get_index())
                        constant=radius.get_interface(self.s.IExpression_constant)
                        if constant.is_valid_interface():
                            value=constant.get_value().get_interface(self.s.IValue_float)
                            disabled_rounding=value.is_valid_interface() and value.get_value()==0.0
                        if disabled_rounding:states.add('rounded_corner_radius_zero_no_geometry_effect')
                    if semantic not in allowed and not disabled_rounding:unsupported.append(semantic)
                    if semantic=='DS_INTRINSIC_STATE_TEXTURE_COORDINATE':
                        argument=arguments.get_expression(0).get_interface(self.s.IExpression_constant)
                        if not argument.is_valid_interface() or argument.get_value().get_interface(self.s.IValue_int).get_value()!=0:
                            unsupported.append('nonzero_or_dynamic_texture_coordinate_set')
                for i in range(arguments.get_size()):walk(arguments.get_expression(i),owner)
                if semantic=='DS_UNKNOWN' and name not in seen:
                    seen.add(name);walk(definition.get_body(),definition)
        walk(compiled.lookup_sub_expression(path),compiled)
        if unsupported:raise ValueError('unsupported_bake_state_dependency: '+path+' '+str(sorted(set(unsupported))))
        return sorted(states)

    def bake(self,compiled,name,path):
        state_dependencies=self.state_dependencies(compiled,path)
        distiller=self.n.get_api_component(self.s.IMdl_distiller_api);images=self.n.get_api_component(self.s.IImage_api)
        baker=valid(distiller.create_baker(compiled,path,self.s.Baker_resource.BAKE_ON_CPU),'baker_unavailable: '+name+' '+path)
        uniform=baker.is_uniform();size=1 if uniform else self.request.get('resolution',1024)
        if uniform and baker.get_type_name()=='Boolean':
            constant=self.t.create_as(self.s.IBoolean,'Boolean')
            if baker.bake_constant(constant)!=0:raise ValueError('boolean_bake_failed: '+name)
            return {'path':path,'pixel_type':baker.get_pixel_type(),'uniform':True,'value':constant.get_value(),'state_dependencies':state_dependencies}
        canvas=valid(images.create_canvas(baker.get_pixel_type(),size,size,1,False,1.0),'bake_canvas_unavailable')
        uv=self.request.get('uv_range',[0.,1.,0.,1.]);rc=baker.bake_texture(canvas,*uv,0.,self.request.get('samples',4))
        if rc!=0:raise ValueError('bake_failed: '+name+' '+str(rc))
        rec={'path':path,'pixel_type':baker.get_pixel_type(),'uniform':uniform,'resolution':[size,size],'gamma':1.0,'state_dependencies':state_dependencies}
        if uniform:
            pixel=canvas.get_tile().get_pixel(0,0);v=[pixel.r,pixel.g,pixel.b]
            if not all(math.isfinite(x) for x in v):raise ValueError('nonfinite_bake_value: '+name)
            rec['value']=v[0] if baker.get_pixel_type() in {'Float32','Sint8'} else v
        else:
            filename=self.out/(name+'.exr');canvas=images.convert(canvas,'Rgb_fp')
            if self.io.export_canvas(str(filename),canvas)!=0:raise ValueError('bake_export_failed: '+name)
            rec.update(texture=str(filename),sha256=digest(filename))
        return rec

    def run(self):
        self.result['stage']='compile';db=self.call(self.request['root'])
        call=self.t.access_as(self.s.IMaterial_instance,db)
        compiled=valid(call.create_compiled_material(0,self.context),'material_compile_failed: '+str(self.messages()))
        self.result['compile']={'passed':True,'messages':self.messages(),'module_dependencies':self.module_dependencies(),
            'active_resources':self.resources(compiled),'parameter_resolution':self.parameter_resolution,
            'referenced_scene_data':[compiled.get_referenced_scene_data_name(i) for i in range(compiled.get_referenced_scene_data_count())]}
        (self.out/'result.json').write_text(json.dumps(self.result,indent=2))
        if compiled.get_referenced_scene_data_count():raise ValueError('scene_data_baking_requires_explicit_values')
        self.result['stage']='distill';distiller=self.n.get_api_component(self.s.IMdl_distiller_api)
        rc=self.s.ReturnCode();distilled=valid(distiller.distill_material(compiled,'transmissive_pbr',None,rc),'distillation_failed: '+str(rc.value))
        self.result['distill']={'passed':True,'target':'transmissive_pbr','approximation':True,'lossless':False}
        self.result['stage']='bake';paths,defaults=self.channels(distilled);channels={}
        for name,path in paths.items():channels[name]=self.bake(distilled,name,path)
        for name,path in {'absorption_coefficient':'volume.absorption_coefficient',
                          'scattering_coefficient':'volume.scattering_coefficient','thin_walled':'thin_walled',
                          'emission':'surface.emission.intensity'}.items():
            channels[name]=self.bake(compiled,name,path)
        self.result['source_emission_semantic']=self.semantic(compiled,'surface.emission.emission')
        self.result['source_scattering_semantic']=self.semantic(compiled,'volume.scattering')
        if self.result['source_scattering_semantic']=='DS_INTRINSIC_DF_ANISOTROPIC_VDF':
            channels['volume_anisotropy']=self.bake(compiled,'volume_anisotropy','volume.scattering.directional_bias')
        for name,value in defaults.items():channels.setdefault(name,{'value':value,'origin':'absent_lobe_in_official_target'})
        self.result['channels']=channels;self.result['bake']={'passed':True,'device':'CPU','uv_range':self.request.get('uv_range',[0.,1.,0.,1.]),'samples':self.request.get('samples',4)}
        self.result.update(stage='complete',passed=True,appearance={'status':'pending','reason':'SDK compilation and baking do not establish renderer appearance equivalence'})


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--request',type=Path,required=True);parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
    request=json.loads(args.request.read_text());sdk=Path(request['sdk_root']);args.out.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(sdk/'lib/python'));import pymdlsdk as mdl
    result={'schema':'rhg.official_mdl_bake.v1','passed':False,'stage':'sdk_start','request_sha256':digest(args.request),'worker_sha256':digest(__file__)};started=time.monotonic()
    try:
        with mdl.load_and_get_ineuray(str(sdk/'lib/libmdl_sdk.so')) as neuray:
            valid(neuray,'SDK_load_failed')
            result['actual_sdk_version']=neuray.get_version()
            result['sdk_identity']=request.get('sdk_identity')
            with neuray.get_api_component(mdl.IMdl_configuration) as config:
                for path in request['search_paths']:
                    if config.add_mdl_path(path)!=0:raise ValueError('invalid_mdl_search_path: '+path)
                config.add_mdl_path(str(sdk/'examples/mdl'))
            for plugin in ('nv_openimageio','dds','mdl_distiller'):
                if not mdl.load_plugin(neuray,str(sdk/'lib'/(plugin+'.so'))):raise ValueError('SDK_plugin_failed: '+plugin)
            if neuray.start()!=0:raise ValueError('SDK_start_failed')
            with neuray.get_api_component(mdl.IDatabase) as database, database.get_global_scope() as scope, scope.create_transaction() as transaction:
                try:
                    Compiler(mdl,neuray,transaction,request,result,args.out).run()
                except Exception as error:
                    result.update(passed=False,error=str(error),traceback=traceback.format_exc())
                gc.collect();transaction.commit()
            (args.out/'result.json').write_text(json.dumps(result,indent=2))
            if neuray.shutdown()!=0:raise ValueError('SDK_shutdown_failed')
        mdl.unload()
    except Exception as error:
        result.update(passed=False,error=str(error),traceback=traceback.format_exc())
    result['elapsed_s']=time.monotonic()-started;(args.out/'result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({'passed':result['passed'],'stage':result['stage'],'error':result.get('error'),'elapsed_s':result['elapsed_s']}),flush=True)
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
