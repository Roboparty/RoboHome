"""Compose static GLB mesh subsets with rigid translations and byte provenance.

Geometry accessors, indices, normals, UVs and source material definitions are
retained. No source vertices are resized, cut or invented. Unsupported animated
or skinned inputs are rejected. Source files are read-only.
"""
import copy
import hashlib
import json
from pathlib import Path
import struct

from stage_checkpoint import atomic_json,fingerprint


def read(path):
    data=Path(path).read_bytes();magic,version,length=struct.unpack_from('<III',data)
    if magic!=0x46546c67 or version!=2 or length!=len(data):raise ValueError('Invalid source GLB')
    size,kind=struct.unpack_from('<II',data,12)
    if kind!=0x4e4f534a:raise ValueError('Missing GLB JSON')
    doc=json.loads(data[20:20+size]);offset=20+size
    size,kind=struct.unpack_from('<II',data,offset)
    if kind!=0x004e4942:raise ValueError('Missing GLB BIN')
    if len(doc.get('buffers',[]))!=1 or doc['buffers'][0].get('uri'):
        raise ValueError('Native assembly requires a single embedded source buffer')
    if doc.get('animations') or doc.get('skins') or doc.get('cameras'):
        raise ValueError('Animated/skinned/camera source needs an explicit supported contract')
    return doc,data[offset+8:offset+8+size]


def accessor_bytes(doc,binary,index):
    a=doc['accessors'][index]
    if a.get('sparse'):raise ValueError('Sparse accessors are not supported by this assembly verifier')
    v=doc['bufferViews'][a['bufferView']]
    sizes={5120:1,5121:1,5122:2,5123:2,5125:4,5126:4}
    components={'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4,'MAT2':4,'MAT3':9,'MAT4':16}
    width=sizes[a['componentType']]*components[a['type']];stride=v.get('byteStride',width)
    start=v.get('byteOffset',0)+a.get('byteOffset',0)
    return b''.join(binary[start+i*stride:start+i*stride+width] for i in range(a['count']))


def primitive_signature(doc,binary,primitive):
    keys={k:hashlib.sha256(accessor_bytes(doc,binary,v)).hexdigest() for k,v in primitive['attributes'].items()}
    if 'indices' in primitive:keys['indices']=hashlib.sha256(accessor_bytes(doc,binary,primitive['indices'])).hexdigest()
    return keys


def compose(parts,destination):
    """parts: runtime_path, source identity, mesh_indices, translation_raw_xyz."""
    destination=Path(destination)
    if destination.exists():raise ValueError('Native assembly output already exists')
    output={'asset':{'version':'2.0','generator':'RHG native static source assembly'},
            'buffers':[{'byteLength':0}],'scenes':[{'nodes':[]}],'scene':0}
    arrays=('bufferViews','accessors','images','samplers','textures','materials','meshes','nodes')
    for name in arrays:output[name]=[]
    binary=bytearray();proof=[]
    for part in parts:
        path=Path(part['runtime_path']);doc,blob=read(path)
        selected=set(part['mesh_indices'])
        if not selected or not selected.issubset(range(len(doc['meshes']))):raise ValueError('Invalid source mesh subset')
        if any('matrix' in n or 'rotation' in n or 'scale' in n or 'translation' in n for n in doc['nodes']):
            raise ValueError('This qualified recipe requires identity-authored source nodes')
        if any(p.get('targets') or p.get('extensions') for m in doc['meshes'] for p in m['primitives']):
            raise ValueError('Unsupported morph/primitive extension in source')
        offsets={name:len(output[name]) for name in arrays}
        binary.extend(b'\0'*(-len(binary)%4));byte_offset=len(binary);binary.extend(blob)
        converted=copy.deepcopy(doc)
        for v in converted.get('bufferViews',[]):v['byteOffset']=v.get('byteOffset',0)+byte_offset;v['buffer']=0
        for a in converted.get('accessors',[]):a['bufferView']+=offsets['bufferViews']
        for image in converted.get('images',[]):
            if 'bufferView' in image:image['bufferView']+=offsets['bufferViews']
            elif image.get('uri') and not image['uri'].startswith('data:'):
                image['uri']=str((path.parent/image['uri']).resolve())
        for texture in converted.get('textures',[]):
            if 'source' in texture:texture['source']+=offsets['images']
            if 'sampler' in texture:texture['sampler']+=offsets['samplers']
            if texture.get('extensions'):raise ValueError('Decode source textures before native assembly')
        def material_textures(value,key=''):
            if isinstance(value,dict):
                if 'index' in value and 'texture' in key.lower():value['index']+=offsets['textures']
                for k,v in value.items():material_textures(v,k)
            elif isinstance(value,list):
                for v in value:material_textures(v,key)
        for material in converted.get('materials',[]):material_textures(material)
        for mesh in converted['meshes']:
            for primitive in mesh['primitives']:
                primitive['attributes']={k:v+offsets['accessors'] for k,v in primitive['attributes'].items()}
                if 'indices' in primitive:primitive['indices']+=offsets['accessors']
                if 'material' in primitive:primitive['material']+=offsets['materials']
        for node in converted['nodes']:
            if 'mesh' in node:
                if node['mesh'] not in selected:node.pop('mesh')
                else:node['mesh']+=offsets['meshes']
            if 'children' in node:node['children']=[v+offsets['nodes'] for v in node['children']]
            if node.get('extensions'):raise ValueError('Unsupported source node extension')
        for name in arrays:output[name].extend(converted.get(name,[]))
        root_nodes=doc['scenes'][doc.get('scene',0)]['nodes']
        wrapper={'name':part['instance_id'],'children':[v+offsets['nodes'] for v in root_nodes],
                 'translation':list(part['translation_raw_xyz'])}
        output['scenes'][0]['nodes'].append(len(output['nodes']));output['nodes'].append(wrapper)
        for key in ('extensionsUsed','extensionsRequired'):
            output[key]=sorted(set(output.get(key,[]))|set(doc.get(key,[])))
        for mi in selected:
            for pi,primitive in enumerate(doc['meshes'][mi]['primitives']):
                actual=output['meshes'][mi+offsets['meshes']]['primitives'][pi]
                if primitive_signature(doc,blob,primitive)!=primitive_signature(output,binary,actual):
                    raise ValueError('Native source geometry accessor changed while composing')
                # Undo only index relocation to compare every material value.
                if 'material' in primitive:
                    material=copy.deepcopy(output['materials'][actual['material']])
                    def undo(value,key=''):
                        if isinstance(value,dict):
                            if 'index' in value and 'texture' in key.lower():value['index']-=offsets['textures']
                            for k,v in value.items():undo(v,k)
                        elif isinstance(value,list):
                            for v in value:undo(v,key)
                    undo(material)
                    if material!=doc['materials'][primitive['material']]:raise ValueError('Native source material definition changed')
        proof.append({**part,'runtime_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'source_mesh_indices':sorted(selected),'geometry_accessor_signatures':{
                str(mi):[primitive_signature(doc,blob,p) for p in doc['meshes'][mi]['primitives']] for mi in selected},
            'source_materials_sha256':fingerprint(doc.get('materials',[])),
            'transform_policy':'rigid_translation_only_no_scale_no_vertex_edits'})
    binary.extend(b'\0'*(-len(binary)%4));output['buffers'][0]['byteLength']=len(binary)
    for key in arrays:
        if not output[key]:output.pop(key)
    for key in ('extensionsUsed','extensionsRequired'):
        if not output.get(key):output.pop(key,None)
    encoded=json.dumps(output,separators=(',',':')).encode();encoded+=b' '*(-len(encoded)%4)
    data=struct.pack('<III',0x46546c67,2,28+len(encoded)+len(binary))+struct.pack('<II',len(encoded),0x4e4f534a)+encoded+struct.pack('<II',len(binary),0x004e4942)+binary
    destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(data)
    receipt={'schema':'rhg.native_glb_assembly.v1','runtime_path':str(destination),
        'runtime_sha256':hashlib.sha256(data).hexdigest(),'parts':proof,'geometry_and_material_values_preserved':True,
        'source_files_modified':False,'new_procedural_geometry':False,'measurement_and_installation_status':'pending'}
    atomic_json(destination.with_suffix('.provenance.json'),receipt)
    return receipt
