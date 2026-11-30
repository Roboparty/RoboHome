"""Apply the existing PMP20 IOR compatibility rule before freezing Blender."""
import math,sys
import copy,hashlib,json
from pathlib import Path


def normalize(bpy):
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'source_transfer'))
    from blender_scene_transfer_worker import constant_socket
    materials={slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
    rows=[]
    for material in sorted(materials,key=lambda m:m.name):
        if not material.use_nodes:continue
        for node in material.node_tree.nodes:
            if node.type!='BSDF_PRINCIPLED':continue
            for name in ['IOR','Coat IOR']:
                socket=node.inputs.get(name)
                if socket is None:continue
                value=constant_socket(socket)
                if not isinstance(value,(float,int)) or not math.isfinite(value):
                    raise ValueError('IOR compatibility requires a finite source scalar: '+material.name)
                if value>=1.:continue
                links=[dict(node=l.from_node.name,socket=l.from_socket.name) for l in socket.links]
                for link in list(socket.links):material.node_tree.links.remove(link)
                socket.default_value=1.5
                rows.append(dict(material=material.name,node=node.name,input=name,original_value=value,
                                 value=1.5,original_links=links))
    return dict(policy='existing_PMP20_explicit_below_one_to_1_5',stage='saved_source_before_baking',
                measured_optical_properties=False,library_source_files_modified=False,changes=rows)


def channel_identity(bpy):
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'source_transfer'))
    from blender_scene_transfer_worker import material_record
    materials={slot.material for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material};rows={}
    for m in materials:
        row=copy.deepcopy(material_record(m));row.pop('signature',None);row.pop('active_node_types',None)
        for name in ['IOR','Coat IOR']:row.get('inputs',{}).pop(name,None)
        for n in row.get('nodes',[]):
            n.pop('active',None)
            if n['type']=='BSDF_PRINCIPLED':n['inputs']=[s for s in n['inputs'] if s['name'] not in ['IOR','Coat IOR']]
        rows[m.name]=row
    return hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
