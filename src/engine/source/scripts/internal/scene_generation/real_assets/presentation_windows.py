"""Hash-pinned exterior images, packed into delivered scenes when persistent."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[6]))
import rhg_paths
import hashlib,json
import math
from pathlib import Path


WINDOW_FRAME_FINISH = {
    'material': 'rhg_window_frame_dark_gray_aluminum_v1',
    'base_color_srgb_hex': '#3B4045',
    'metallic': .85, 'roughness': .30, 'coat_weight': .12,
}


def window_frame_groups(objects, plan):
    """Match the shell's complete window ID, including rails and mullions."""
    objects = list(objects)
    return {w['window_id']: [o for o in objects
            if o.type == 'MESH' and not o.get('entity_id')
            and o.name.startswith('frame__' + w['window_id'] + '__')]
            for w in plan.get('windows', [])}


def apply_window_frame_materials(bpy, plan):
    """Assign a dedicated finish after generic structural material selection."""
    groups = window_frame_groups(bpy.context.scene.objects, plan)
    missing = [wid for wid, objects in groups.items() if not objects]
    if missing:
        raise ValueError('Missing window frame geometry: ' + ', '.join(missing))
    finish = dict(WINDOW_FRAME_FINISH)
    records = []
    if groups:
        mat = bpy.data.materials.get(finish['material'])
        if mat is None:
            mat = bpy.data.materials.new(finish['material'])
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        nodes.clear()
        shader = nodes.new('ShaderNodeBsdfPrincipled')
        output = nodes.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(shader.outputs['BSDF'], output.inputs['Surface'])
        srgb = [int(finish['base_color_srgb_hex'][i:i+2], 16)/255 for i in (1, 3, 5)]
        linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in srgb]
        mat.diffuse_color = (*linear, 1.)
        shader.inputs['Base Color'].default_value = (*linear, 1.)
        shader.inputs['Metallic'].default_value = finish['metallic']
        shader.inputs['Roughness'].default_value = finish['roughness']
        shader.inputs['Coat Weight'].default_value = finish['coat_weight']
        mat['delivery_window_frame_finish'] = json.dumps(finish)
        for w in plan.get('windows', []):
            objects = groups[w['window_id']]
            for obj in objects:
                if not obj.material_slots:
                    if obj.data.users > 1:
                        obj.data = obj.data.copy()
                    obj.data.materials.append(mat)
                for slot in obj.material_slots:
                    # Object overrides leave shared source mesh materials intact.
                    slot.link = 'OBJECT'
                    slot.material = mat
            records.append({'window_id': w['window_id'], 'room_id': w['room_id'],
                            'objects': sorted(o.name for o in objects), 'material': mat.name})
    return {'complete': True, 'expected_window_count': len(groups),
            'assigned_window_count': len(records),
            'frame_object_count': sum(len(v) for v in groups.values()),
            'finish': finish, 'records': records}


def audit_window_scenery(bpy, plan, receipt):
    """Fail delivery if any declared window has lost its actual packed texture."""
    expected = [w['window_id'] for w in plan.get('windows', [])]
    records = receipt.get('records', [])
    actual = [r['window_id'] for r in records]
    if len(set(expected)) != len(expected) or len(actual) != len(expected) or set(actual) != set(expected):
        raise ValueError('Window scenery coverage differs from the declared windows')
    packed = 0
    for row in records:
        obj = bpy.data.objects.get(row['object'])
        if obj is None or (receipt.get('persistent') and obj.hide_render):
            raise ValueError('Window scenery object missing or hidden: ' + row['window_id'])
        images = []
        for slot in obj.material_slots:
            mat = slot.material
            if not mat or not mat.use_nodes:
                continue
            for link in mat.node_tree.links:
                if (link.from_node.type == 'TEX_IMAGE' and link.to_node.type == 'BSDF_PRINCIPLED'
                        and link.to_socket.name == 'Base Color'):
                    images.append(link.from_node.image)
        # Access size first: opening a .blend leaves packed pixels lazy-loaded.
        if not images or any(im is None or min(im.size) <= 0 or not im.has_data for im in images):
            raise ValueError('Window scenery texture missing or disconnected: ' + row['window_id'])
        if all(im.packed_file for im in images):
            packed += 1
        elif receipt.get('persistent'):
            raise ValueError('Window scenery texture is not packed: ' + row['window_id'])
    return {'complete': True, 'expected_count': len(expected), 'textured_count': len(records),
            'packed_count': packed, 'window_ids': expected}


def read_manifest(path):
    path=Path(path).resolve();data=json.loads(path.read_text(encoding='utf-8-sig'))
    if data.get('schema')!='rhg.presentation_window_scenery.v1':raise ValueError('Unknown window scenery manifest')
    if not data.get('assets'):raise ValueError('Window scenery requires at least one image')
    for asset in data['assets']:
        image=Path(rhg_paths.resolve(asset['path']))
        asset['path']=str((image if image.is_absolute() else path.parent/image).resolve())
        if not all(asset.get(key) for key in ('asset_id','sha256','license','source_url')):
            raise ValueError('Window scenery requires source and license provenance')
        if hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest()!=asset['sha256']:
            raise ValueError('Historical window image hash changed')
    return data


def assign_scenery_assets(windows, assets, *, seed=0):
    """Stable seeded choices; prioritize differing views at neighboring openings.

    Both neighboring windows on each facade and the nearest spatial window are
    considered, then the least-used image wins to keep the available pool varied.
    """
    if not assets:
        raise ValueError('Window scenery requires at least one image')
    windows = sorted(windows, key=lambda w: w['window_id'])
    assets = sorted({a['sha256']: a for a in assets}.values(), key=lambda a: a['asset_id'])
    positions = {}
    neighbors = {w['window_id']: set() for w in windows}
    facades = {}
    for w in windows:
        tangent = sum(w['window_interval_m'])/2
        positions[w['window_id']] = ((tangent, w['wall_line_m']) if w['wall_orientation']=='H'
                                     else (w['wall_line_m'], tangent))
        facades.setdefault((w['wall_orientation'], w['wall_line_m']), []).append((tangent, w['window_id']))
    for rows in facades.values():
        rows.sort()
        for (_, a), (_, b) in zip(rows, rows[1:]):
            neighbors[a].add(b); neighbors[b].add(a)
    for wid, point in positions.items():
        others = [other for other in positions if other != wid]
        if others:
            near = min(others, key=lambda other: (math.dist(point, positions[other]), other))
            neighbors[wid].add(near); neighbors[near].add(wid)
    assigned = {}; usage = {a['sha256']: 0 for a in assets}
    for w in windows:
        wid = w['window_id']
        def score(a):
            same = sum(assigned[n]['sha256']==a['sha256'] for n in neighbors[wid] if n in assigned)
            tie = hashlib.sha256((str(seed)+'|'+wid+'|'+a['asset_id']).encode()).hexdigest()
            return same, usage[a['sha256']], tie
        asset = min(assets, key=score)
        assigned[wid] = asset; usage[asset['sha256']] += 1
    return assigned


def create(bpy,plan,path,*,persistent=False,seed=None):
    from mathutils import Vector
    path=Path(path);data=read_manifest(path)
    assets=data['assets'];records=[]
    if seed is None:
        saved = next((o for o in bpy.context.scene.objects if o.get('delivery_window_record')), None)
        saved_seed = json.loads(saved['delivery_window_record']).get('selection_seed') if saved else None
        seed = plan.get('seed', 0) if saved_seed is None else saved_seed
    assignments = assign_scenery_assets(plan.get('windows', []), assets, seed=seed)
    for index,w in enumerate(plan.get('windows',[])):
        glass=bpy.data.objects['glass__'+w['window_id']]
        frosted=w.get('glazing',{}).get('glass_finish')=='frosted'
        existing=bpy.data.objects.get('pmp20_window_backdrop_'+str(index))
        if existing and existing.get('delivery_window_id')==w['window_id']:
            original=json.loads(existing['delivery_window_record'])
            if original['asset']['sha256']!=assignments[w['window_id']]['sha256']:
                raise ValueError('Saved window backplate differs from requested source; reprepare explicitly')
            original['preserve_frosted_glass']=frosted
            existing['delivery_window_record']=json.dumps(original)
            if persistent:
                existing.hide_render=False
                existing['presentation_only']=False
                for slot in existing.material_slots:
                    if slot.material and slot.material.use_nodes:
                        for node in slot.material.node_tree.nodes:
                            if node.type=='TEX_IMAGE' and node.image and not node.image.packed_file:
                                node.image.pack()
                glass.hide_render=not frosted
                glass['delivery_collision_only']=not frosted
            records.append(original)
            continue
        corners=[glass.matrix_world@Vector(c) for c in glass.bound_box]
        low=[min(p[i] for p in corners) for i in range(3)];high=[max(p[i] for p in corners) for i in range(3)]
        axis=1 if w['wall_orientation']=='H' else 0;tangent=1-axis
        sign=1 if w['side'] in ('N','E') else -1;plane=(low[axis]+high[axis])/2+sign*.08
        a,b=low[tangent]-.025,high[tangent]+.025;bottom,top=low[2]-.025,high[2]+.025
        vertices=[(plane,a,bottom),(plane,b,bottom),(plane,b,top),(plane,a,top)] if axis==0 else [(a,plane,bottom),(b,plane,bottom),(b,plane,top),(a,plane,top)]
        mesh=bpy.data.meshes.new('pmp20_window_mesh_'+str(index));mesh.from_pydata(vertices,[],[(0,1,2,3)]);mesh.update()
        asset=assignments[w['window_id']];image=bpy.data.images.load(asset['path'],check_existing=True);image.colorspace_settings.name='sRGB'
        ratio=(b-a)/(top-bottom);image_ratio=image.size[0]/image.size[1]
        u0,u1,v0,v1=0.,1.,0.,1.
        if ratio<image_ratio:u0=(1-ratio/image_ratio)/2;u1=1-u0
        else:v0=(1-image_ratio/ratio)/2;v1=1-v0
        uv=mesh.uv_layers.new(name='UVMap');coords=[(u0,v0),(u1,v0),(u1,v1),(u0,v1)]
        for loop in mesh.loops:uv.data[loop.index].uv=coords[loop.vertex_index]
        obj=bpy.data.objects.new('pmp20_window_backdrop_'+str(index),mesh);bpy.context.scene.collection.objects.link(obj)
        obj.hide_render=not persistent;obj['presentation_only']=not persistent;obj.visible_shadow=False
        obj['delivery_visual_only']=True
        mat=bpy.data.materials.new(obj.name);mat.use_nodes=True;nodes=mat.node_tree.nodes;shader=nodes.get('Principled BSDF')
        texture=nodes.new('ShaderNodeTexImage');texture.image=image;texture.extension='CLIP'
        mat.node_tree.links.new(texture.outputs['Color'],shader.inputs['Base Color']);shader.inputs['Roughness'].default_value=.52
        shader.inputs['Coat Weight'].default_value=.16
        mat.node_tree.links.new(texture.outputs['Color'],shader.inputs['Emission Color']);shader.inputs['Emission Strength'].default_value=.2
        mesh.materials.append(mat)
        records.append({'object':obj.name,'glass_object':glass.name,'window_id':w['window_id'],'room_id':w['room_id'],
            'preserve_frosted_glass':frosted,'selection_seed':seed,
            'asset':asset,'vertices_m':vertices,'scope':'photographic_presentation_backdrop_not_reconstructed_exterior'})
        obj['delivery_window_id']=w['window_id']
        obj['delivery_window_record']=json.dumps(records[-1])
        if persistent:
            image.pack()
            glass.hide_render=not frosted
            glass['delivery_collision_only']=not frosted
    return {'enabled':True,'source_manifest':str(path),'source_manifest_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'records':records,'persistent':persistent,'selection_seed':seed,
        'selection_policy':'seeded_neighbor_aware_balanced_v1','original_window_geometry_changed':False,
        'original_glass_hidden_only_in_selected_room_views':not persistent}


def show_for_view(bpy,receipt,spec):
    visible=[]
    for row in receipt.get('records',[]):
        glass=bpy.data.objects[row['glass_object']];obj=bpy.data.objects[row['object']]
        if receipt.get('persistent'):
            obj.hide_render=False;glass.hide_render=not row.get('preserve_frosted_glass',False);visible.append(row['window_id']);continue
        if row['window_id']==spec.get('window_scenery_target'):
            glass.hide_render=False
        show=row['room_id']==spec.get('room_id') and not glass.hide_render
        obj.hide_render=not show
        if show:glass.hide_render=not row.get('preserve_frosted_glass',False);visible.append(row['window_id'])
    return visible


def hide(bpy,receipt):
    if receipt.get('persistent'):return
    for row in receipt.get('records',[]):bpy.data.objects[row['object']].hide_render=True


def overview_preview(receipt,rooms,entities):
    """One eye-level view makes default scenery inspectable beside the top plan."""
    records=receipt.get('records',[])
    if not records:return None
    def room_area(row):
        x0,y0,x1,y1=rooms[row['room_id']]['bounds_m']
        return (x1-x0)*(y1-y0)
    row=max(records,key=room_area)
    target=[sum(v[i] for v in row['vertices_m'])/4 for i in range(3)]
    x0,y0,x1,y1=rooms[row['room_id']]['bounds_m']
    margin=min(.5,(x1-x0)/4,(y1-y0)/4);eye=1.65
    candidates=[(x,y) for x in (x0+margin,(x0+x1)/2,x1-margin)
                        for y in (y0+margin,(y0+y1)/2,y1-margin)]
    boxes=[e['world_bbox_m'] for e in entities if e['room_id']==row['room_id']]
    def score(point):
        clearance=min((math.hypot(max(lo[0]-point[0],0,point[0]-hi[0]),
                                 max(lo[1]-point[1],0,point[1]-hi[1]))
                       for lo,hi in boxes if lo[2]-.1<=eye<=hi[2]+.1),default=1.)
        return (clearance>=.2, math.dist(point,target[:2]))
    point=max(candidates,key=score)
    return {'name':'diagnostic_window_scenery','room_id':row['room_id'],
        'location':[*point,eye],'look_at':target,'lens_mm':28,'sensor_width_mm':36,
        'window_scenery_target':row['window_id'],'natural_eye_level':True,
        'framing_authority':'actual_window_rectangle; geometry and furniture remain unchanged'}


OVERVIEW_VIEW_NAMES=('diagnostic_top','diagnostic_oblique')


def overview_output_paths(scene,scene_id):
    return [Path(scene)/(scene_id+'_'+name+'.png') for name in OVERVIEW_VIEW_NAMES]


def overview_views_valid(views,scenery=None):
    return (len(views)==len(OVERVIEW_VIEW_NAMES)
            and {v.get('name') for v in views}==set(OVERVIEW_VIEW_NAMES)
            and all(v.get('projection')=='ORTHO' for v in views))
