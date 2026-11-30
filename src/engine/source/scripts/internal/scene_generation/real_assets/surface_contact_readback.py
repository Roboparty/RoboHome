"""Independent static support readback against the actual imported parent mesh."""
import math


def validate(bpy,item,child,parent,comp,cache):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    parent_id=parent['entity_id']
    if parent_id not in cache:
        vertices=[];polygons=[];upward=[]
        for name in parent['mesh_object_names']:
            obj=bpy.data.objects[name];offset=len(vertices)
            vertices.extend(tuple(obj.matrix_world@v.co) for v in obj.data.vertices)
            polygons.extend(tuple(offset+i for i in face.vertices) for face in obj.data.polygons)
            obj.data.calc_loop_triangles()
            for tri in obj.data.loop_triangles:
                indices=tuple(offset+i for i in tri.vertices)
                a,b,c=(Vector(vertices[i]) for i in indices)
                normal=(b-a).cross(c-a)
                if normal.length>1e-12 and normal.normalized().z>=.95:upward.append(indices)
        cache[parent_id]=BVHTree.FromPolygons(vertices,polygons,all_triangles=False)
        cache[(parent_id,'upward')]=BVHTree.FromPolygons(vertices,upward,all_triangles=True)
    low=child['world_bbox_m'][0][2]
    contacts=[]
    for name in child['mesh_object_names']:
        obj=bpy.data.objects[name]
        for vertex in obj.data.vertices:
            world=obj.matrix_world@vertex.co
            if world.z<=low+.005:contacts.append((world.x,world.y,world.z))
    hull=comp._polygon_hull([(p[0],p[1]) for p in contacts])
    if len(hull)<3:raise ValueError('Actual supported source has no usable bottom contact hull')
    # The 5 mm band describes the projected support footprint. Raised vertices
    # on a curved bowl base are not all contact points; compare the parent with
    # the common bottom plane, retaining each vertex's height separately.
    samples=[(x,y,low) for x,y in hull]
    stride=max(1,len(contacts)//64);samples.extend(contacts[::stride][:64])
    # Interior and edge rays are independent of the layout's triangle-union check.
    # Vertex-only sampling can miss a hole inside a child's projected footprint.
    for a,b in zip(hull,hull[1:]+hull[:1]):
        steps=max(1,math.ceil(math.dist(a,b)/.005))
        samples.extend((a[0]+(b[0]-a[0])*i/steps,a[1]+(b[1]-a[1])*i/steps,low) for i in range(1,steps))
    xmin,xmax=min(p[0] for p in hull),max(p[0] for p in hull)
    ymin,ymax=min(p[1] for p in hull),max(p[1] for p in hull)
    for ix in range(math.ceil((xmax-xmin)/.01)+1):
        for iy in range(math.ceil((ymax-ymin)/.01)+1):
            x,y=xmin+ix*.01,ymin+iy*.01
            if all((b[0]-a[0])*(y-a[1])-(b[1]-a[1])*(x-a[0])>=-1e-10 for a,b in zip(hull,hull[1:]+hull[:1])):
                samples.append((x,y,low))
    rays=[];failures=[]
    for x,y,z in samples:
        hit,normal,index,distance=cache[parent_id].ray_cast(Vector((x,y,low+.02)),Vector((0,0,-1)),2.)
        gap=None if hit is None else low-hit.z
        method='vertical_ray';contact_distance=None if gap is None else abs(gap)
        if gap is None or abs(gap)>.005001:
            near,norm,face,dist=cache[(parent_id,'upward')].find_nearest(Vector((x,y,low)),.005001)
            if near is not None and norm.z>=.95 and dist<=.005001:
                hit=near;gap=low-near.z;contact_distance=dist;method='nearest_upward_surface_within_same_5mm_gate'
        row={'point_xyz_m':[x,y,low],'source_vertex_height_above_bottom_m':z-low,
             'surface_z_m':None if hit is None else hit.z,'gap_m':gap,
             'contact_distance_m':contact_distance,'contact_method':method}
        rays.append(row)
        if gap is None or contact_distance>.005001:failures.append(row)
    result={'parent_entity_id':parent_id,'supported_entity_id':item['entity_id'],
        'method':'ray_cast_actual_parent_at_projected_bottom_band_footprint',
        'contact_band_m':.005,'height_comparison':'common_child_bottom_plane',
        'tolerance_m':.005001,'samples':rays,'failed_samples':failures,'passed':not failures,
        'edge_ray_spacing_m':.005,'interior_ray_spacing_m':.01,
        'pose_modified':False,'physical_stability':'not_tested'}
    child['actual_parent_surface_readback']=result;item['actual_parent_surface_readback']=result
    if failures:
        error=ValueError('Actual parent surface contact failed: '+item['entity_id'])
        error.support_diagnostic=result
        raise error
    child['parent_support_contact_gap_m']=max(abs(r['gap_m']) for r in rays)
    child['support_contact_footprint_polygon_xy_m']=hull
    return result
