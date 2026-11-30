"""Read-only final geometry checks for the reviewed home revision.

Call apply(bpy, manifest, tree) after reopening the saved blend. No scene poses,
meshes, materials or manifest values are changed. Static geometry and sampled
support/motion evidence do not qualify dynamics, fasteners or whole-house physics.
"""
import math
import sys
from pathlib import Path

TOL=.0031


def triangle_box_intersects(triangle,box):
    """Triangle/AABB separating-axis test, including triangles crossing the box."""
    center=[(box[0][i]+box[1][i])/2 for i in range(3)]
    half=[(box[1][i]-box[0][i])/2 for i in range(3)]
    points=[[p[i]-center[i] for i in range(3)] for p in triangle]
    def cross(a,b):return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
    edges=[[points[(j+1)%3][i]-points[j][i] for i in range(3)] for j in range(3)]
    basis=[[1,0,0],[0,1,0],[0,0,1]]
    axes=basis+[cross(edges[0],edges[1])]+[cross(edge,axis) for edge in edges for axis in basis]
    for axis in axes:
        if sum(v*v for v in axis)<1e-24:continue
        projected=[sum(p[i]*axis[i] for i in range(3)) for p in points]
        radius=sum(half[i]*abs(axis[i]) for i in range(3))
        if min(projected)>radius+1e-9 or max(projected)<-radius-1e-9:return False
    return True


def apply(bpy,manifest,tree):
    from mathutils import Vector,Matrix
    from mathutils.bvhtree import BVHTree
    code=Path(tree)/'engine/source/scripts/internal/scene_generation'
    sys.path[:0]=[str(code),str(code/'real_assets')]
    from verify_scene_geometry import mesh_record,intersection_points
    objects=list(bpy.context.scene.objects)
    frozen={o.name:tuple(tuple(r) for r in o.matrix_world) for o in objects}
    physical=[o for o in objects if o.type=='MESH' and len(o.data.vertices) and not o.get('delivery_visual_only') and o.get('kind')!='door_swing_keepout_v9']
    cache={}
    def record(group):
        key=tuple(o.name for o in group)
        if key not in cache:cache[key]=mesh_record(group)
        return cache[key]
    def bbox(r):return [r['low'],r['high']]
    def overlap(a,b,tol=1e-6):return all(min(a[1][i],b[1][i])-max(a[0][i],b[0][i])>tol for i in range(3))
    def get(name):
        obj=bpy.data.objects.get(name)
        if obj is None:raise ValueError('Final object missing: '+name)
        return obj
    def near(actual,expected,label,tol=3e-5):
        if abs(actual-expected)>tol:raise ValueError('Final '+label+' mismatch: '+str((actual,expected)))
    checks=[]
    def clear_box(label,box,candidates=physical):
        inspected=[]
        for obj in candidates:
            r=record([obj])
            if not overlap(box,bbox(r)):continue
            inspected.append(obj.name)
            for tri in r['triangles']:
                if triangle_box_intersects([r['vertices'][i] for i in tri],box):
                    raise ValueError('Final clear space blocked: '+label+' / '+obj.name)
            # A box wholly enclosed in a solid has no intersecting surface.
            center=Vector(tuple((box[0][i]+box[1][i])/2 for i in range(3)))
            nearest,normal,_,distance=r['bvh'].find_nearest(center)
            if nearest is not None and (center-nearest).dot(normal)<-1e-5:
                raise ValueError('Final clear space lies inside geometry: '+label+' / '+obj.name)
        row=dict(check=label,box_m=box,passed=True,narrow_phase_objects=inspected,method='actual_mesh_triangle_box_SAT_and_center_containment')
        checks.append(row);return row
    def rays(label,support,origins,direction,distance,expected_hit=True):
        result=[]
        for origin in origins:
            hit=support['bvh'].ray_cast(Vector(origin),Vector(direction),distance)[0]
            if (hit is not None)!=expected_hit:raise ValueError('Final ray failed: '+label+' '+str(origin))
            result.append(None if hit is None else list(hit))
        checks.append(dict(check=label,passed=True,ray_count=len(result),expected_hit=expected_hit))
        return result
    def missing_portal(did):
        remaining=[o.name for o in objects if did in o.name or o.get('portal_id')==did]
        if remaining:raise ValueError('Removed portal still has objects: '+str(remaining))
    floor=record([get('floor__whole_house')]);walls=record([o for o in physical if o.name.startswith('wall__')])
    missing_portal('door__hallway__living')
    hall=next(a for a in manifest['floor_plan']['topology_adjacencies'] if set(a['room_ids'])=={'hallway','living'})
    assert hall.get('open_connection') and 'door_id' not in hall
    near(hall['open_interval_m'][0],7.16,'hallway lower edge');near(hall['open_interval_m'][1],8.62,'hallway upper edge')
    clear_box('hallway_full_1.46m_aperture',[[7.831,7.161,.001],[8.029,8.619,2.999]])
    south=walls['bvh'].ray_cast(Vector((7.93,7.89,1.1)),Vector((0,-1,0)),1.)[0]
    north=walls['bvh'].ray_cast(Vector((7.93,7.89,1.1)),Vector((0,1,0)),1.)[0]
    assert south is not None and north is not None,'Hallway transverse boundary missing'
    near(north.y-south.y,1.46,'measured hallway clear width')
    checks.append(dict(check='hallway_measured_width',passed=True,width_m=north.y-south.y,boundary_hits_m=[list(south),list(north)]))

    portal='door__kitchen__dining__sliding';slider=manifest['kitchen_sliding_door']
    west=record([get(portal+'__jamb_west')]);east=record([get(portal+'__jamb_east')])
    leaf_records=[]
    for i in (1,2):
        name=portal+'__leaf_'+str(i);rig=get(name+'__slide')
        assert rig.get('joint_type')=='prismatic' and list(rig.get('slide_axis'))==[1.,0.,0.]
        near(rig.matrix_world.translation.x,9.62,'slider default x')
        constraints=[c for c in rig.constraints if c.type=='LIMIT_LOCATION' and c.owner_space=='WORLD']
        assert len(constraints)==1 and constraints[0].use_min_x and constraints[0].use_max_x
        near(constraints[0].min_x,8.68,'slider travel min');near(constraints[0].max_x,9.62,'slider travel max')
        group=[o for o in physical if o.parent==rig];r=record(group);leaf_records.append(r)
        near(r['high'][0]-r['low'][0],1.,'slider leaf width')
        near(r['low'][2],.015,'slider sill');near(r['high'][2],2.35,'slider head')
        panes=[o for o in group if o.get('component_kind')=='glass'];assert len(panes)==6,'Expected six actual panes per leaf'
        frame=record([o for o in group if o not in panes and not o.name.endswith('__pull')])
        pane_checks=[]
        for pane in panes:
            pr=record([pane]);lo,hi=pr['low'],pr['high'];cx,cy,cz=[(lo[j]+hi[j])/2 for j in range(3)]
            for point,direction in [((cx,cy,lo[2]+.001),(0,0,-1)),((cx,cy,hi[2]-.001),(0,0,1)),((lo[0]+.001,cy,cz),(-1,0,0)),((hi[0]-.001,cy,cz),(1,0,0))]:
                hit=frame['bvh'].ray_cast(Vector(point),Vector(direction),.006)[0]
                assert hit is not None,('Glass edge unsupported',pane.name,point)
            pane_checks.append(pane.name)
        track=record([get(name+'__track')]);gap=track['low'][2]-r['high'][2]
        assert 0<=gap<=.005 and track['low'][0]<=r['low'][0]+1e-5 and track['high'][0]>=r['high'][0]-1e-5
        checks.append(dict(check='kitchen_leaf_frame_and_track',leaf_id=name,passed=True,glass_panes=pane_checks,
            track_gap_m=gap,default_bounds_m=bbox(r),support_scope='glass edges in authored frame and top-track geometric alignment; bearing hardware/load unqualified'))
    left_edge=min(r['low'][0] for r in leaf_records);width=left_edge-west['high'][0]
    near(width,.94,'kitchen default clear width');near(width,slider['clear_width_m'],'kitchen width metadata')
    near(east['low'][0],10.12,'kitchen east jamb inner edge')
    clear_box('kitchen_default_0.94m_aperture',[[west['high'][0]+.001,3.551,.001],[left_edge-.001,3.769,2.349]])
    checks.append(dict(check='kitchen_measured_default_width',passed=True,width_m=width))

    bath=manifest.get('bathroom_mode_revision',{});assert bath.get('mode')=='separated','Expected approved separated bathroom'
    missing_portal('door__hallway__bath')
    clear_box('bath_north_open_entry_1.80m',[[6.031,6.961,.001],[7.829,7.159,2.999]])
    inner='bath__dry_wet_glass_door';rig=get(inner+'__hinge')
    assert rig.type=='EMPTY' and rig.get('joint_type')=='revolute'
    near(math.degrees(rig.matrix_world.to_euler().z),-90.,'bathroom current opening',.0001)
    group=[o for o in physical if o.parent==rig];assert len(group)==6,'Bath glass leaf requires frame, pane and pull'
    glass=[o for o in group if o.get('component_kind')=='frosted_glass'];assert len(glass)==1
    west=record([get(inner+'__jamb_west')]);east=record([get(inner+'__jamb_east')])
    near(east['low'][0]-west['high'][0],.85,'bath jamb clear width')
    clear_box('bath_current_open_passage',[[6.367,6.031,.016],[7.174,6.129,2.074]])
    checks.append(dict(check='bath_measured_jamb_width',passed=True,width_m=east['low'][0]-west['high'][0],current_open_clear_width_m=7.175-max(record(group)['high'][0],6.325)))
    fixtures={e['entity_id']:record([o for o in physical if o.get('entity_id')==e['entity_id']]) for e in manifest['entities'] if e['entity_id'] in ('bathroom_sink','toilet','shower','bathroom_mirror')}
    leaf=record(group);center=rig.matrix_world.translation.copy();sweep=[]
    for angle in range(0,91,5):
        transform=Matrix.Translation(center)@Matrix.Rotation(math.radians(90-angle),4,'Z')@Matrix.Translation(-center)
        vv=[transform@p for p in leaf['vertices']];tree_bvh=BVHTree.FromPolygons(vv,leaf['triangles'],all_triangles=True)
        for eid,r in fixtures.items():
            hits=tree_bvh.overlap(r['bvh'])
            for ia,ib in hits:
                if intersection_points([vv[i] for i in leaf['triangles'][ia]],[r['vertices'][i] for i in r['triangles'][ib]]):
                    raise ValueError('Bath leaf sampled sweep hits '+eid+' at '+str(angle))
            sweep.append(dict(angle_deg=angle,entity_id=eid,passed=True))
    checks.append(dict(check='bath_leaf_offline_sampled_sweep',passed=True,angular_step_deg=5,samples=sweep,scope='Actual leaf vertices transformed offline; no dynamics or continuous-motion certificate'))
    floor_points=[(7.93,7.2),(7.93,8.5),(8.5,3.66),(9.,3.66),(6.4,7.06),(7.5,7.06),(6.7,6.08)]
    hits=rays('continuous_floor_at_revised_openings',floor,[(x,y,.1) for x,y in floor_points],[0,0,-1],.2)
    for hit in hits:near(hit[2],0.,'flat floor level')

    entities={e['entity_id']:e for e in manifest['entities']}
    selected={eid for eid in entities if eid.startswith(('master__media_','master__television','master__vanity','children_','balcony__lounge_','balcony__side_')) or eid.endswith('__main_ceiling_light')}
    selected.update(eid for eid in ('stove','bathroom_sink','bathroom_mirror','living__occasional_surface__01','living__greenery__01','lamp','balcony__outdoor_greenery__01','dining__marked_greenery__01') if eid in entities)
    selected.update(manifest.get('north_bedroom_mirror',{}).get('moved_existing_entities',[]))
    selected.update(manifest.get('coffee_seat_spacing_revision',{}).get('moved_existing_entities',[]))
    selected.update(manifest.get('dining_chair_revision',{}).get('moved_existing_entities',[]))
    structure=[o for o in physical if not o.get('entity_id') and o.name.startswith(('wall__','ceiling__','door_','window','bath__'))]
    ceiling=record([o for o in physical if o.name.startswith('ceiling__')])
    furniture=[]
    for eid in sorted(selected):
        e=entities[eid];group=[o for o in physical if o.get('entity_id')==eid];assert group,('Missing final furniture',eid)
        r=record(group);expected=e['world_bbox_m']
        for k in (0,1):
            for j in range(3):near(bbox(r)[k][j],expected[k][j],'entity '+eid+' bbox')
        parent=e.get('support_entity_id') or e.get('supported_by_entity_id')
        is_ceiling=e.get('category')=='ceiling_light';is_wall=e.get('reviewed_installation')=='wall'
        if is_wall:
            axis=0;extreme=r['low'][0];samples=[v for v in r['vertices'] if v.x<=extreme+.003];support=walls;direction=Vector((-1,0,0));offset=.02;limit=.03
            origin=lambda v:Vector((extreme+.02,v.y,v.z));measure=lambda hit:extreme-hit.x
        else:
            extreme=r['high'][2] if is_ceiling else r['low'][2]
            samples=[v for v in r['vertices'] if abs(v.z-extreme)<.003]
            support=ceiling if is_ceiling else record([o for o in physical if o.get('entity_id')==parent]) if parent else floor
            direction=Vector((0,0,1 if is_ceiling else -1));limit=.1
            origin=lambda v:Vector((v.x,v.y,extreme-.02 if is_ceiling else extreme+.02))
            measure=lambda hit:hit.z-extreme if is_ceiling else extreme-hit.z
        gaps=[]
        for v in samples[::max(1,len(samples)//64)][:64]:
            hit=support['bvh'].ray_cast(origin(v),direction,limit)[0];gaps.append(None if hit is None else measure(hit))
        assert gaps and all(g is not None and abs(g)<=.0101 if is_wall else g is not None and abs(g)<=TOL for g in gaps),('Final support',eid,gaps)
        collision_candidates=0
        for obj in structure:
            other=record([obj])
            if not overlap(bbox(r),bbox(other),.0031):continue
            collision_candidates+=1
            for ia,ib in r['bvh'].overlap(other['bvh']):
                pts=intersection_points([r['vertices'][i] for i in r['triangles'][ia]],[other['vertices'][i] for i in other['triangles'][ib]])
                if pts:raise ValueError('Final furniture intersects structure: '+eid+' / '+obj.name)
        support_name=parent or ('ceiling' if is_ceiling else 'walls' if is_wall else 'floor__whole_house')
        furniture.append(dict(entity_id=eid,passed=True,world_bbox_m=bbox(r),support_entity_id=support_name,
            support_samples=len(gaps),maximum_support_gap_m=max(abs(g) for g in gaps),structure_overlap_candidates=collision_candidates))
    assert {o.name:tuple(tuple(r) for r in o.matrix_world) for o in bpy.context.scene.objects}==frozen,'Verifier changed scene objects or transforms'
    return dict(schema='rhg.home-final-static-verification.v1',passed=True,checks=checks,furniture_checks=furniture,
                scene_transforms_unchanged=True,scope='Saved current meshes: revised openings, slider pane/frame/track geometry, bathroom sampled leaf sweep, selected revised furniture contact and structure intersections',
                wholehouse_physics_qualified=False,fasteners_and_load_qualified=False,continuous_motion_qualified=False)
