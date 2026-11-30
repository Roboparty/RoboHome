"""Mesh-evidenced support regions; no convexification of parent surfaces."""
import math
import os
import sys
import json

_REGIONS={}
_CENTER_DOMAINS={}
_OBSTACLES={}
_CONTACT_TRIANGLES={}
CONTACT_TOLERANCE_M=1e-5
SUPPORT_EDGE_MARGIN_M=2e-6
MAX_COOKTOP_SEAM_M=.010
MIN_COOKTOP_SUPPORT_FRACTION=.95


def _cooktop_counter(parent,child):
    return (parent.get('layout_slot_id')=='kitchen_counter' and
            child.get('layout_slot_id')=='kitchen_cooktop' and
            child.get('role') in ('oven','cooktop') and
            (child.get('supported_by_entity_id') or child.get('support_entity_id'))==parent['entity_id'])


def _interior_seams(patch):
    """Measure straight gaps between separate exterior edges, preserving holes."""
    if '_interior_seams' in patch:return patch['_interior_seams']
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    region=patch['geometry']
    parts=list(region.geoms) if region.geom_type=='MultiPolygon' else [region]
    holes=unary_union([Polygon(ring) for p in parts for ring in p.interiors])
    seams=[]
    for i,left in enumerate(parts):
        for right in parts[i+1:]:
            if left.distance(right)>MAX_COOKTOP_SEAM_M:continue
            for a,b in zip(left.exterior.coords,list(left.exterior.coords)[1:]):
                length=math.dist(a,b)
                if length<1e-8:continue
                ux,uy=(b[0]-a[0])/length,(b[1]-a[1])/length
                for c,d in zip(right.exterior.coords,list(right.exterior.coords)[1:]):
                    other=math.dist(c,d)
                    if other<1e-8:continue
                    vx,vy=(d[0]-c[0])/other,(d[1]-c[1])/other
                    if abs(ux*vy-uy*vx)>1e-6:continue
                    distances=[-uy*(p[0]-a[0])+ux*(p[1]-a[1]) for p in (c,d)]
                    width=max(abs(value) for value in distances)
                    if min(distances)*max(distances)<=0 or not 1e-9<width<=MAX_COOKTOP_SEAM_M:continue
                    start=max(0.,min(ux*(p[0]-a[0])+uy*(p[1]-a[1]) for p in (c,d)))
                    end=min(length,max(ux*(p[0]-a[0])+uy*(p[1]-a[1]) for p in (c,d)))
                    if end-start<1e-8:continue
                    # Use the actual opposing edge, including any measured taper.
                    def point(t):
                        x,y=a[0]+ux*t,a[1]+uy*t
                        along=((x-c[0])*ux+(y-c[1])*uy)/(vx*ux+vy*uy)
                        return (x,y),(c[0]+vx*along,c[1]+vy*along)
                    p,q=point(start);r,s=point(end)
                    corridor=Polygon([p,r,s,q])
                    if not corridor.is_valid or corridor.area<=1e-12:continue
                    if corridor.intersection(region).area>1e-12 or corridor.intersection(holes).area>1e-12:continue
                    seams.append((corridor,width,left,right))
    patch['_interior_seams']=seams
    return seams


def _seam_coverage(parent,child,patch,footprint):
    if not _cooktop_counter(parent,child):return None
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    outer=parent.get('source_visual_footprint_polygon_xy_m')
    if not outer or not Polygon(outer).buffer(1e-9).covers(footprint):return None
    missing=footprint.difference(patch['geometry'])
    fraction=1-missing.area/footprint.area
    if fraction<MIN_COOKTOP_SUPPORT_FRACTION:return None
    seams=[(polygon,width) for polygon,width,left,right in _interior_seams(patch)
           if polygon.intersection(missing).area>1e-15 and
           left.intersection(footprint).area>1e-12 and right.intersection(footprint).area>1e-12]
    if not seams or not unary_union([p for p,w in seams]).buffer(1e-9).covers(missing):return None
    return dict(policy='rigid_cooktop_counter_interior_seam_v1',
        maximum_allowed_width_m=MAX_COOKTOP_SEAM_M,
        maximum_unsupported_width_m=max(w for p,w in seams),
        minimum_actual_support_fraction=MIN_COOKTOP_SUPPORT_FRACTION,
        actual_support_fraction=fraction,actual_support_area_m2=footprint.area-missing.area,
        unsupported_projection_area_m2=missing.area,
        seam_polygons_parent_xy_m=[list(p.exterior.coords) for p,w in seams],
        physical_stability='unknown_not_simulated',source_region_modified=False)


def _upward_triangle(triangle):
    a,b,c=triangle
    u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)]
    normal=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
    length=math.sqrt(sum(value*value for value in normal))
    return length>=1e-12 and normal[2]>=.95*length


def obstacle_geometry(parent):
    row=parent.get('_support_obstacles')
    if not row:return None
    key=(row['evidence_sha256'],row['record_id'])
    if key not in _OBSTACLES:
        from shapely import from_wkb
        _OBSTACLES[key]=from_wkb(bytes.fromhex(row['projection_wkb_hex']))
    return _OBSTACLES[key]


def body_hull(child):
    from source_support import polygon_hull
    points=child.get('source_visual_footprint_polygon_xy_m')
    if points and len(points)>=3:return polygon_hull(points)
    x,y=child['dimensions_m'][:2]
    return [[-x/2,-y/2],[x/2,-y/2],[x/2,y/2],[-x/2,y/2]]


def regions(row,child_height=None):
    selected=row.get('functional_surface_height_m')
    key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True),selected,child_height if selected is not None else None)
    if key in _REGIONS:
        return _REGIONS[key]
    dependency = os.environ.get('RHG_GEOMETRY_DEPENDENCIES')
    if dependency:
        sys.path.insert(0, dependency)
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.prepared import prep
    planes = [p for p in row['upward_planes'] if p['area_m2'] >= .05]
    if not planes:
        _REGIONS[key] = []
        return []
    # Highest substantial horizontal surface excludes faucet tips and basin floors.
    height = max(p['height_m'] for p in planes) if selected is None else float(selected)
    if selected is not None and (child_height is None or not any(abs(p['height_m']-height)<.001 for p in planes)):
        raise ValueError('Selected inner support plane requires measured height and child volume')
    faces, overhead = [], []
    maximum_height_deviation=0.
    for tri in row['triangles_xyz_m']:
        if not _upward_triangle(tri):continue
        poly = Polygon([(v[0], v[1]) for v in tri])
        if not poly.is_valid or poly.area < 1e-12:
            continue
        zs = [v[2] for v in tri]
        if max(abs(z-height) for z in zs) <= .004:
            faces.append(poly)
            maximum_height_deviation=max(maximum_height_deviation,max(abs(z-height) for z in zs))
        elif min(zs) > height+.005 and (selected is None or min(zs)<height+child_height+.005):
            overhead.append(poly)
    obstacles = unary_union(overhead)
    region = unary_union(faces).difference(obstacles)
    lateral_tolerance=math.sqrt(max(0.,.005**2-maximum_height_deviation**2))
    parts = list(region.geoms) if region.geom_type == 'MultiPolygon' else [region]
    encoded = [{'exterior_xy_m': list(p.exterior.coords),
                'holes_xy_m': [list(r.coords) for r in p.interiors]}
               for p in parts if p.geom_type == 'Polygon' and not p.is_empty]
    _REGIONS[key] = [{'height_m': height, 'geometry': region,
                        # The actual height variation determines the remaining
                        # lateral allowance within the 5 mm Euclidean gate.
                        # Keep the unbuffered polygons/holes as the actual geometry.
                        'prepared': prep(region.buffer(lateral_tolerance)), 'polygons': encoded,
                        'lateral_tolerance_m':lateral_tolerance,
                        'maximum_height_deviation_m':maximum_height_deviation,
                        'area_m2': region.area, 'obstacle_area_m2': obstacles.area}]
    return _REGIONS[key]


FLAT_TOP_MAX_DEVIATION_M=1e-6


def _inset_patch(patch):
    """The measured top shrunk by SUPPORT_EDGE_MARGIN_M, for flat tops only. A domed top's patch edge is a height contour inside the
    contact tolerance, so there the tolerance, not float32 noise, decides and the measured outline is kept."""
    cached=patch.get('_inset_geometry')
    if cached is not None:return cached
    geometry=patch['geometry']
    if patch.get('maximum_height_deviation_m',0.)>FLAT_TOP_MAX_DEVIATION_M:
        result=geometry
    else:
        inset=geometry.buffer(-SUPPORT_EDGE_MARGIN_M)
        result=geometry if (inset.is_empty or inset.area<.99*geometry.area) else inset
    patch['_inset_geometry']=result
    return result


def _inset_prepared(patch):
    cached=patch.get('_inset_prepared')
    if cached is not None:return cached
    from shapely.prepared import prep
    cached=prep(_inset_patch(patch).buffer(1e-9))
    patch['_inset_prepared']=cached
    return cached


def contact_pose(parent, child):
    """Resolve Z at this XY against actual faces, without editing either entity.

    A horizontal rigid bottom cannot follow a sloped or stepped support. Reject
    that candidate rather than preserving its old gap or flattening the source.
    """
    from source_support import transform_polygon
    import numpy as np
    import shapely
    from shapely.geometry import Polygon
    row=parent.get('_surface_feedback') or {}
    hull=child.get('_layout_contact_hull')
    failure={'reason':'actual_support_contact_unknown','entity_id':child['entity_id'],
             'parent_entity_id':parent['entity_id'],'evidence_sha256':row.get('evidence_sha256')}
    if not row.get('triangles_xyz_m') or not hull or child.get('uniform_scale',1.)!=1.:
        return None,[failure]
    angle=math.radians(-parent['yaw_deg']);c,s=math.cos(angle),math.sin(angle)
    cx,cy=parent['center_xy_m']
    footprint=Polygon([(c*(x-cx)-s*(y-cy),s*(x-cx)+c*(y-cy))
                       for x,y in transform_polygon(hull,child)])
    if not footprint.is_valid or footprint.area<=1e-12:
        return None,[failure]
    for patch in regions(row,child['dimensions_m'][2]):
        # The numerical buffer only absorbs rigid-transform roundoff. In
        # particular, the legacy 5 mm lateral band must not fill real holes.
        seam=None
        # A child must stand SUPPORT_EDGE_MARGIN_M inside the measured top: saved meshes are float32 (~3e-7 m at room scale), so a base
        # that sits exactly on the edge is judged against a sliver of unsupported area by the independent saved-geometry audit.
        if not _inset_prepared(patch).covers(footprint):
            seam=_seam_coverage(parent,child,patch,footprint)
            if seam is None:continue
        key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True),patch['height_m'])
        if key not in _CONTACT_TRIANGLES:
            triangles=np.asarray([t for t in row['triangles_xyz_m']
                if max(abs(v[2]-patch['height_m']) for v in t)<=.004],dtype=float)
            if not len(triangles):continue
            a,b,d=triangles[:,0],triangles[:,1],triangles[:,2]
            normals=np.cross(b-a,d-a)
            lengths=np.linalg.norm(normals,axis=1)
            valid=(lengths>=1e-12)&(normals[:,2]>=.95*lengths)
            triangles=triangles[valid];normals=normals[valid]
            coefficients=-normals[:,:2]/normals[:,2,None]
            constants=triangles[:,0,2]-np.sum(coefficients*triangles[:,0,:2],axis=1)
            _CONTACT_TRIANGLES[key]=(shapely.polygons(triangles[:,:,:2]),coefficients,constants)
        polygons,coefficients,constants=_CONTACT_TRIANGLES[key]
        relevant=np.flatnonzero(shapely.intersects(polygons,footprint))
        low,high=math.inf,-math.inf
        for index in relevant:
            clipped=polygons[index].intersection(footprint)
            if clipped.area<=1e-15:continue
            xy=shapely.get_coordinates(clipped)
            heights=xy@coefficients[index]+constants[index]
            low=min(low,float(heights.min()));high=max(high,float(heights.max()))
        if not math.isfinite(low) or high-low>CONTACT_TOLERANCE_M:
            failure=dict(failure,reason='actual_support_surface_not_level_at_contact',
                surface_height_range_parent_m=[low,high] if math.isfinite(low) else None)
            continue
        surface_z=parent.get('base_z_m',0)+high
        # The importer bakes normalized coordinates, rotation and world target
        # into float32 vertices. Four vertical ULPs bound these rounding steps;
        # this changes placement only, never the strict collision detector.
        vertical_scale=max(abs(parent.get('base_z_m',0)),abs(high),abs(surface_z),
                           abs(surface_z+child['dimensions_m'][2]))
        exponent=math.frexp(vertical_scale)[1] if vertical_scale else -125
        guard=4*max(2.**-149,2.**(exponent-24))
        saved_gap_bound=high-low+2*guard
        if saved_gap_bound>CONTACT_TOLERANCE_M:
            failure=dict(failure,reason='actual_support_float32_precision_exceeds_contact_tolerance',
                         numerical_guard_m=guard,maximum_saved_gap_bound_m=saved_gap_bound)
            continue
        pose=dict(child,base_z_m=surface_z+guard)
        pose['support_contact_measurement']={
            'status':'measured','method':'actual_triangle_footprint_intersection_extrema',
            'parent_entity_id':parent['entity_id'],'parent_source_identity':row['identity'],
            'evidence_path':row['evidence_path'],'evidence_sha256':row['evidence_sha256'],
            'center_xy_m':list(child['center_xy_m']),'yaw_deg':child['yaw_deg'],
            'nominal_surface_z_parent_m':patch['height_m'],
            'surface_height_range_parent_m':[low,high],
            'base_z_world_m':pose['base_z_m'],'surface_z_world_m':surface_z,
            'maximum_gap_m':high-low+guard,'maximum_saved_gap_bound_m':saved_gap_bound,
            'numerical_guard_m':guard,'numerical_guard_basis':'four_vertical_float32_ulps',
            'contact_tolerance_m':CONTACT_TOLERANCE_M,
            'unsupported_projection_area_m2':footprint.difference(patch['geometry']).area}
        if seam is not None:pose['support_contact_measurement']['seam_bridging']=seam
        return pose,[]
    return None,[dict(failure,reason=failure['reason'] if failure['reason']!='actual_support_contact_unknown'
                       else 'actual_support_region_does_not_cover_bottom')]


def errors(parent, child):
    from source_support import transform_polygon
    row = parent.get('_surface_feedback')
    hull = child.get('_layout_contact_hull')
    if not row or not hull:
        return [{'reason': 'actual_support_region_unknown'}]
    patches = regions(row,child.get('dimensions_m',[None,None,None])[2])
    from shapely.geometry import Polygon
    yaw = math.radians(-parent['yaw_deg'])
    c, s = math.cos(yaw), math.sin(yaw)
    cx, cy = parent['center_xy_m']
    local = [(c*(x-cx)-s*(y-cy), s*(x-cx)+c*(y-cy))
             for x, y in transform_polygon(hull, child)]
    footprint = Polygon(local)
    z = child['base_z_m']-parent.get('base_z_m', 0)
    measured=None
    if row.get('triangles_xyz_m'):
        resolved,failures=contact_pose(parent,child)
        if failures:return failures
        if abs(resolved['base_z_m']-child['base_z_m'])>CONTACT_TOLERANCE_M:
            return [{'reason':'actual_support_contact_height_mismatch',
                'entity_id':child['entity_id'],'expected_base_z_m':resolved['base_z_m'],
                'actual_base_z_m':child['base_z_m'],'evidence_sha256':row['evidence_sha256']}]
        measured=resolved['support_contact_measurement']
    for patch in patches:
        selected_height=measured['nominal_surface_z_parent_m'] if measured else z
        covered=patch['prepared'].covers(footprint) or bool(measured and measured.get('seam_bridging'))
        if abs(selected_height-patch['height_m']) <= .001 and covered:
            obstacles=obstacle_geometry(parent)
            if obstacles is not None and not obstacles.is_empty:
                body=[(c*(x-cx)-s*(y-cy),s*(x-cx)+c*(y-cy))
                      for x,y in transform_polygon(body_hull(child),child)]
                if obstacles.intersects(Polygon(body)):
                    return [{'reason':'native_support_obstacle_intersects_prop_body',
                        'parent_entity_id':parent['entity_id'],'entity_id':child['entity_id'],
                        'evidence_sha256':parent['_support_obstacles']['evidence_sha256']}]
            child['selected_support_surface'] = {
                'status': 'measured', 'method': 'actual_triangle_union_with_holes_and_overhead_exclusion',
                'parent_entity_id': parent['entity_id'], 'parent_asset_id': parent['asset_id'],
                'parent_source_identity': row['identity'], 'evidence_path': row['evidence_path'],
                'evidence_sha256': row['evidence_sha256'],
                'coordinate_frame': 'parent_native_center_xy_bottom_z',
                'surface_z_world_m': measured['surface_z_world_m'] if measured else parent.get('base_z_m', 0)+patch['height_m'],
                'surface_z_parent_m': measured['surface_height_range_parent_m'][1] if measured else patch['height_m'], 'area_m2': patch['area_m2'],
                'polygons': patch['polygons'], 'excluded_overhead_projection_area_m2': patch['obstacle_area_m2'],
                'source_region_modified':False,'lateral_contact_tolerance_m':patch['lateral_tolerance_m'],
                'maximum_source_plane_height_deviation_m':patch['maximum_height_deviation_m'],
                'three_dimensional_contact_tolerance_m':.005,
                'unsupported_projection_area_m2':footprint.difference(patch['geometry']).area,
                'projected_bottom_area_m2':footprint.area,
                'independent_gate':'dense_actual_mesh_rays_and_nearest_upward_surface_within_5mm',
                'contact_footprint_parent_xy_m': local,
                'physical_stability': 'unknown_not_simulated', 'load_capacity': 'unknown', 'friction': 'unknown'}
            if measured:
                child['support_contact_measurement']=measured
                child['selected_support_surface']['contact_measurement']=measured
                child['selected_support_surface']['lateral_contact_tolerance_m']=1e-9
                child['selected_support_surface']['three_dimensional_contact_tolerance_m']=CONTACT_TOLERANCE_M
                child['selected_support_surface']['independent_gate']='strict_saved_actual_mesh_contact_and_collision_required'
            if parent.get('_support_obstacles'):
                child['selected_support_surface']['full_parent_obstacle_evidence']={k:parent['_support_obstacles'][k]
                    for k in ('identity','evidence_path','evidence_sha256','plane_height_m','method')}
            child['support_height_hypothesis'] = {
                'status': 'measured', 'basis': 'selected_actual_triangle_region',
                'value_m': measured['surface_height_range_parent_m'][1] if measured else patch['height_m']}
            return []
    return [{'reason': 'actual_support_region_does_not_cover_bottom',
             'height_m': z, 'evidence_sha256': row['evidence_sha256']}]


def feasible_centers(parent, child, proposed):
    """Filter existing poses, then add samples from the actual support regions.

    Support-valid proposed points keep their original order and come first; the
    measured-region samples are appended (deduplicated). Both pass the same
    support gate. The caller's later room/wall/structure checks may reject a
    support-valid proposed point (e.g. a lamp shade wider than a wall-backed
    nightstand), so the measured samples are never skipped just because some
    proposed point survived the support gate.

    Cache the relative geometry, not a world pose: moving an incompatible sink
    must not enumerate the same rejected bottle footprint tens of thousands of times.
    """
    row=parent.get('_surface_feedback');hull=child.get('_layout_contact_hull')
    if not row or not hull:return proposed
    if len(hull)<3:return []
    import numpy as np
    import shapely
    from shapely.geometry import Polygon
    angle=math.radians(child['yaw_deg']-parent['yaw_deg']);c,s=math.cos(angle),math.sin(angle)
    footprint=np.asarray([(c*x-s*y,s*x+c*y) for x,y in hull],dtype=float)
    footprint_shape=Polygon(footprint)
    if not footprint_shape.is_valid or footprint_shape.area<=1e-12:return []
    obstacles=obstacle_geometry(parent)
    body=np.asarray([(c*x-s*y,s*x+c*y) for x,y in body_hull(child)],dtype=float) if obstacles is not None and not obstacles.is_empty else None
    yaw=math.radians(parent['yaw_deg']);pc,ps=math.cos(yaw),math.sin(yaw)
    cx,cy=parent['center_xy_m'];height=child['base_z_m']-parent.get('base_z_m',0)
    patches=regions(row,child.get('dimensions_m',[None,None,None])[2])
    if not patches:return []
    def covered(points,patch):
        if not len(points):return np.zeros(0,dtype=bool)
        polygons=shapely.polygons(footprint[None,:,:]+np.asarray(points)[:,None,:])
        valid=patch['prepared'].covers(polygons)
        if _cooktop_counter(parent,child):
            from shapely.ops import unary_union
            seams=_interior_seams(patch)
            envelope=unary_union([patch['geometry'],*[p for p,w,left,right in seams]])
            valid=shapely.covers(envelope.buffer(1e-9),polygons)
        if body is not None:
            bodies=shapely.polygons(body[None,:,:]+np.asarray(points)[:,None,:])
            valid &= ~shapely.intersects(obstacles,bodies)
        return valid
    local=[(pc*(x-cx)+ps*(y-cy),-ps*(x-cx)+pc*(y-cy)) for x,y,*_ in proposed]
    keep=np.zeros(len(local),dtype=bool)
    for patch in patches:keep |= covered(local,patch)
    existing=[]
    if any(keep):
        existing=[p for p,ok in zip(proposed,keep) if ok and not (
            contact_pose(parent,dict(child,center_xy_m=list(p[:2])))[1] if row.get('triangles_xyz_m')
            else errors(parent,dict(child,center_xy_m=list(p[:2]))))]
    key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True),
         tuple(map(tuple,footprint.round(8))),tuple(map(tuple,body.round(8))) if body is not None else None,
         (parent.get('_support_obstacles') or {}).get('evidence_sha256'),round(height,8),
         _cooktop_counter(parent,child))
    if key not in _CENTER_DOMAINS:
        candidates=[];center=footprint_shape.centroid
        radius=max(math.hypot(x-center.x,y-center.y) for x,y in footprint)
        extents=np.ptp(footprint,axis=0);step=max(.01,min(.04,float(min(extents))/3))
        for patch in patches:
            region=patch['geometry']
            if region.is_empty:continue
            lo_x,lo_y,hi_x,hi_y=region.bounds
            # A disk erosion supplies valid anchors on narrow ledges which a
            # rectangular parent-box grid can miss. The exact polygon check follows.
            eroded=region.buffer(patch['lateral_tolerance_m']).buffer(-radius)
            parts=list(eroded.geoms) if hasattr(eroded,'geoms') else [eroded]
            points=[(p.representative_point().x-center.x,p.representative_point().y-center.y)
                    for p in parts if not p.is_empty]
            low=np.array([lo_x,lo_y])-footprint.min(axis=0)
            high=np.array([hi_x,hi_y])-footprint.max(axis=0)
            if np.all(low<=high):
                axes=[np.linspace(a,b,max(2,int(math.ceil((b-a)/step))+1)) for a,b in zip(low,high)]
                points.extend((float(x),float(y)) for x in axes[0] for y in axes[1])
            candidates.extend(p for p,ok in zip(points,covered(points,patch)) if ok)
        _CENTER_DOMAINS[key]=list(dict.fromkeys(candidates))
    world=[[cx+pc*x-ps*y,cy+ps*x+pc*y] for x,y in _CENTER_DOMAINS[key]]
    # Repeat the exact world-to-source transform used by the existing gate;
    # round-trip cancellation at a polygon boundary is never a valid pose.
    sampled=[p for p in world if not (contact_pose(parent,dict(child,center_xy_m=p))[1]
        if row.get('triangles_xyz_m') else errors(parent,dict(child,center_xy_m=p)))]
    if not existing:return sampled
    seen={(round(float(p[0]),9),round(float(p[1]),9)) for p in existing}
    return existing+[p for p in sampled if (round(float(p[0]),9),round(float(p[1]),9)) not in seen]
