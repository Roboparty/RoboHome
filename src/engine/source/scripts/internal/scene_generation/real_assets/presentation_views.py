"""Frame the actual frozen furniture group from inside its room."""
import math


def room_specs(composition,rooms,width,height):
    result=[]
    for room_id in sorted({e['room_id'] for e in composition['entities']}):
        entities=[e for e in composition['entities'] if e['room_id']==room_id]
        boxes=[e['world_bbox_m'] for e in entities]
        low=[min(b[0][i] for b in boxes) for i in range(3)]
        high=[max(b[1][i] for b in boxes) for i in range(3)]
        focus=[(low[i]+high[i])/2 for i in range(3)]
        span=max(high[0]-low[0],high[1]-low[1],.5)
        x0,y0,x1,y1=rooms[room_id]['bounds_m'];margin=.35
        corners=[(x,y) for x in (x0+margin,x1-margin) for y in (y0+margin,y1-margin)]
        wall_height=float(composition['floor_plan']['wall_height_m']);eye_z=min(wall_height-.3,1.65)
        tall=[box for box in boxes if box[0][2]-.05<=eye_z<=box[1][2]+.05]
        def clearance(point):
            return min((math.hypot(max(box[0][0]-point[0],0,point[0]-box[1][0]),
                max(box[0][1]-point[1],0,point[1]-box[1][1])) for box in tall),default=1.)
        corner=max(corners,key=lambda p:math.dist(p,focus[:2])+.8*min(1.,clearance(p)))
        length=math.dist(corner,focus[:2]);distance=min(length,max(1.5,span*1.6))
        xy=[focus[i]+(corner[i]-focus[i])*distance/max(length,1e-6) for i in (0,1)]
        eye_focus=[focus[0],focus[1],min(1.1,max(.8,focus[2]))]
        result.append({'name':f'diagnostic_{room_id}_human_view','room_id':room_id,
            'location':[*xy,eye_z],'look_at':eye_focus,
            'lens_mm':28,'sensor_width_mm':36,'natural_eye_level':True,
            'tall_furniture_camera_clearance_m':clearance(xy),
            'framing_authority':'natural_eye_level_room_view; full inventory covered by overview and cutaway'})
        result.append({'name':f'diagnostic_{room_id}_closeup','room_id':room_id,
            'location':[*xy,max(high[2]+.35,focus[2]+span*.75)],'target':focus,
            'ortho_scale':max(span*1.8,(high[2]-low[2]+span*.6)*width/height*1.3),
            'framing_authority':'actual_frozen_entity_world_bounds'})
    return result


def fit_and_measure(bpy,camera,composition,room_id,natural_view=False):
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    entities=[e for e in composition['entities'] if e['room_id']==room_id]
    def measure():
        records={}
        for entity in entities:
            low,high=entity['world_bbox_m']
            corners=[list(world_to_camera_view(bpy.context.scene,camera,Vector((x,y,z))))
                for x in (low[0],high[0]) for y in (low[1],high[1]) for z in (low[2],high[2])]
            records[entity['entity_id']]={'all_corners_in_frame':all(.025<=x<=.975 and .025<=y<=.975 and z>0 for x,y,z in corners),
                'projected_corners':corners,'scope':'actual_mesh_bbox_projection_not_semantic_visibility'}
        return records
    for _ in range(18):
        bpy.context.view_layer.update();records=measure()
        if natural_view:return records
        if all(r['all_corners_in_frame'] for r in records.values()):return records
        if camera.data.type=='ORTHO':camera.data.ortho_scale*=1.10
        else:camera.data.lens*=.90
    raise ValueError('Presentation camera cannot frame actual furniture group')
