"""Trim only wall overlap strips already occupied by an identical visible cube.

This is a temporary render adaptation. Removing a duplicate covered volume
preserves the occupied wall union, while avoiding coincident exterior faces.
The renderer restores every original object transform after each view.
"""


def apply(bpy,plan,shell_names,mesh_bounds,material_record):
    boxes={};signatures={};records=[]
    for name in shell_names:
        obj=bpy.data.objects[name]
        if obj.hide_render or obj.type!='MESH' or not name.startswith('wall__'):continue
        if len(obj.data.vertices)!=8 or len(obj.data.polygons)!=6 or obj.parent:continue
        if any(abs(obj.matrix_world[i][j])>1e-7 for i in range(3) for j in range(3) if i!=j):continue
        boxes[name]=mesh_bounds([obj])
        signatures[name]=tuple(material_record(s.material)['signature_sha256'] for s in obj.material_slots if s.material)
    for window in plan.get('windows',[]):
        axis=0 if window['wall_orientation']=='H' else 1;lo,hi=window['window_interval_m']
        for prefix in ('wall__window_sill_infill__','wall__window_lintel_infill__'):
            name=prefix+window['window_id']
            if name not in boxes:continue
            low,high=boxes[name];new_low,new_high=low[axis],high[axis];proof=[]
            for side,a,b in (('low',low[axis],lo),('high',hi,high[axis])):
                if b-a<=1e-6 or b-a>.15:continue
                strip_low=list(low);strip_high=list(high);strip_low[axis]=a;strip_high[axis]=b
                covering=[]
                for other,(ol,oh) in boxes.items():
                    if other==name or signatures[other]!=signatures[name]:continue
                    if all(ol[i]<=strip_low[i]+1e-5 and oh[i]>=strip_high[i]-1e-5 for i in range(3)):
                        covering.append(other)
                if not covering:continue
                if side=='low':new_low=lo
                else:new_high=hi
                proof.append({'side':side,'removed_duplicate_bbox_m':[strip_low,strip_high],
                    'fully_covered_by_visible_identical_material_walls':covering})
            if not proof:continue
            obj=bpy.data.objects[name];before=list(obj.location);old_scale=list(obj.scale)
            obj.scale[axis]*=(new_high-new_low)/(high[axis]-low[axis])
            obj.location[axis]+=((new_high+new_low)-(high[axis]+low[axis]))/2
            records.append({'object':name,'original_bbox_m':[low,high],'proof':proof,
                'original_location':before,'original_scale':old_scale,'occupied_union_preserved':True})
    bpy.context.view_layer.update()
    # Perpendicular wall ends also overlap at room corners. Their coincident
    # exposed cut faces produce black squares even with intact source textures.
    # Trim only a full cross-section that another identical visible wall covers.
    boxes={name:mesh_bounds([bpy.data.objects[name]]) for name in boxes}
    for name in sorted(boxes):
        obj=bpy.data.objects[name]
        if obj.hide_render:continue
        low,high=boxes[name]
        axis=max((0,1),key=lambda i:high[i]-low[i])
        for other in sorted(boxes):
            if other==name or bpy.data.objects[other].hide_render or signatures[other]!=signatures[name]:continue
            ol,oh=boxes[other]
            if not all(ol[i]<=low[i]+1e-6 and oh[i]>=high[i]-1e-6 for i in range(3) if i!=axis):continue
            new_low,new_high=low[axis],high[axis]
            if ol[axis]<=low[axis]+1e-6 and oh[axis]>=high[axis]-1e-6:
                if name<other:continue
                obj.hide_render=True
                records.append({'object':name,'fully_covered_by_visible_identical_material_walls':[other],
                                'original_bbox_m':[low,high],'duplicate_hidden':True,'occupied_union_preserved':True})
                break
            if ol[axis]<=low[axis]+1e-6 and low[axis]+1e-6<oh[axis]<high[axis]-1e-6:new_low=oh[axis]
            elif oh[axis]>=high[axis]-1e-6 and low[axis]+1e-6<ol[axis]<high[axis]-1e-6:new_high=ol[axis]
            else:continue
            before=[list(low),list(high)]
            obj.scale[axis]*=(new_high-new_low)/(high[axis]-low[axis])
            obj.location[axis]+=((new_high+new_low)-(high[axis]+low[axis]))/2
            bpy.context.view_layer.update()
            low,high=mesh_bounds([obj]);boxes[name]=(low,high)
            records.append({'object':name,'original_bbox_m':before,'adapted_bbox_m':[low,high],
                            'fully_covered_by_visible_identical_material_walls':[other],
                            'reason':'covered_wall_end_at_coplanar_corner','occupied_union_preserved':True})
    bpy.context.view_layer.update()
    return {'method':'remove_only_fully_covered_identical_wall_volume','records':records,
        'source_mesh_vertices_modified':False,'material_signatures_modified':False,
        'scope':'temporary_view_transform_restored_after_render'}
