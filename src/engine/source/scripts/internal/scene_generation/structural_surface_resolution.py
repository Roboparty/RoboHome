"""Remove positive-volume architectural overlaps while preserving their union.

Orthogonal cells have one deterministic owner. Each owner's result remains a
closed solid with its original name; no exterior surface has two owners. No
furniture, floor slab, opening envelope, textures or normals are offset/hidden.
"""
import bisect
from collections import Counter
import hashlib
import itertools
import json
import math
from pathlib import Path
import sys

EPS=1e-5
SCHEMA='rhg.structural-surface-resolution.v1'
FLOAT32_EPS=2**-23
PRECISION_CAP_M=1e-4
PRECISION_SCHEMA='rhg.structural-precision-diagnostics.v1'


def precision_tolerance(points):
    """World-space metres; translation can never permit more than 0.1 mm."""
    coordinates=[float(v) for p in points for v in p]
    if not coordinates or not all(math.isfinite(v) for v in coordinates):
        raise ValueError('Precision gate requires finite nonempty coordinates')
    return min(PRECISION_CAP_M,max(EPS,8*FLOAT32_EPS*max(map(abs,coordinates))))


class StructuralPrecisionError(ValueError):
    def __init__(self,message,diagnostic):
        self.diagnostic=json_safe_diagnostic(diagnostic)
        super().__init__(message+'; diagnostic='+json.dumps(self.diagnostic,sort_keys=True,allow_nan=False))


def json_safe_diagnostic(value):
    """Keep invalid measurements visible as 'nan'/'inf', in strict JSON."""
    if isinstance(value,float) and not math.isfinite(value):return str(value)
    if isinstance(value,dict):return {k:json_safe_diagnostic(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [json_safe_diagnostic(v) for v in value]
    return value


def write_precision_diagnostic(record,scene_dir=None):
    """Use the assembly output --scene, never the loaded baseline .blend path.

    An explicit directory also supports library callers. The existing assembly
    CLI supplies --scene; keeping discovery here avoids modifying its caller.
    Without an output directory the record remains available on the exception.
    """
    if scene_dir is None:
        argv=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
        for i,arg in enumerate(argv):
            if arg=='--scene' and i+1<len(argv):scene_dir=argv[i+1];break
            if arg.startswith('--scene='):scene_dir=arg.split('=',1)[1];break
    if scene_dir is None:return None
    path=Path(scene_dir)/'structural_precision_022.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    document=json.loads(path.read_text()) if path.exists() else dict(schema=PRECISION_SCHEMA,records=[])
    if document.get('schema')!=PRECISION_SCHEMA or not isinstance(document.get('records'),list):
        raise ValueError('Invalid structural precision diagnostic file: '+str(path))
    document['records'].append(json_safe_diagnostic(record))
    temporary=path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(document,indent=2,sort_keys=True,allow_nan=False)+'\n')
    temporary.replace(path)
    return path


def _polygon_contains(point,polygon):
    """Even/odd polygon test, including concave n-gons; half-open edge rule."""
    x,y=point;inside=False
    for a,b in zip(polygon,polygon[1:]+polygon[:1]):
        if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            inside=not inside
    return inside


def _interior_probe(polygons):
    """Choose a point in the unit cell away from every triangulation edge."""
    edges=[(a,b) for polygon in polygons for a,b in zip(polygon,polygon[1:]+polygon[:1])]
    def on_edge(point,a,b):
        dx,dy=b[0]-a[0],b[1]-a[1]
        if dx==dy==0:return False
        return (all(min(a[i],b[i])-1e-10<=point[i]<=max(a[i],b[i])+1e-10 for i in (0,1))
                and abs((point[0]-a[0])*dy-(point[1]-a[1])*dx)<=1e-10*math.hypot(dx,dy))
    def candidates():
        yield (.371,.613)
        # A straight edge intersects this parabola at most twice. Extra
        # candidates allow us to avoid every edge rather than assume a fixed
        # point can never coincide with a valid triangulation diagonal.
        count=2*len(edges)+3
        for j in range(1,count+1):
            t=j/(count+1)
            yield (t,t*t)
    for point in candidates():
        if not any(on_edge(point,a,b) for a,b in edges):return point
    raise ValueError('Cannot find a structural scan point away from polygon edges')


def _snapped_faces(faces,tol):
    """Reconcile float32 plane noise, bounding *total* snap including q()."""
    planes=[]
    for axis in range(3):
        clusters=[]
        for value in sorted({f['plane'] for f in faces if f['axis']==axis}):
            if not clusters or value-clusters[-1][0]>tol:clusters.append([])
            clusters[-1].append(value)
        planes.append([q((c[0]+c[-1])/2) for c in clusters])
    def snap(value,axis):
        nearest=min(planes[axis],key=lambda p:abs(p-value),default=q(value))
        return nearest if abs(nearest-value)<=tol else q(value)
    result=[];max_distance=0.
    for face in faces:
        points=[[snap(p[i],i) for i in range(3)] for p in face['points']]
        plane=snap(face['plane'],face['axis'])
        # A face itself must remain on exactly one axis plane after snapping.
        for old,new in zip(face['points'],points):
            new[face['axis']]=plane
            max_distance=max(max_distance,math.dist(old,new))
        if max_distance>tol:
            raise ValueError('Plane snapping exceeds bounded precision tolerance: displacement_m='+str(max_distance))
        result.append(dict(face,points=points,plane=plane))
    return result,max_distance


def _check_closed_edges(faces):
    """Two incident faces per geometric edge, including collinear T splits.

    Integer grid predicates also detect missing triangles that a ray sample
    could miss. Collinear n-gon edges are split at every mesh vertex first.
    """
    polygons=[[tuple(round(v*100000) for v in p) for p in f['points']] for f in faces]
    vertices={p for polygon in polygons for p in polygon};edges=Counter()
    for polygon in polygons:
        for a,b in zip(polygon,polygon[1:]+polygon[:1]):
            delta=[b[i]-a[i] for i in range(3)]
            if not any(delta):continue
            axis=max(range(3),key=lambda i:abs(delta[i]));split=[]
            for p in vertices:
                if (all(min(a[i],b[i])<=p[i]<=max(a[i],b[i]) for i in range(3))
                        and all((p[i]-a[i])*delta[j]==(p[j]-a[j])*delta[i]
                                for i,j in ((0,1),(1,2),(2,0)))):split.append(p)
            split.sort(key=lambda p:p[axis])
            for start,end in zip(split,split[1:]):edges[tuple(sorted((start,end)))]+=1
    if not edges or any(count!=2 for count in edges.values()):
        raise ValueError('Open or nonmanifold orthogonal solid edges')


def _orthogonal_solid_boxes(name,faces):
    """Scan the actual face polygons on all three axes, preserving voids.

    Every line must enter/exit an outward-oriented closed solid. Independent
    axis scans must agree on every occupied cell, so a missing/flipped face or
    an AABB approximation of a concave face cannot silently fill a doorway.
    Coordinates are quantized only onto partition_boxes' existing 10 um grid.
    """
    _check_closed_edges(faces)
    axes=[sorted({p[i] for f in faces for p in f['points']}) for i in range(3)]
    if any(len(a)<2 for a in axes):raise ValueError('Degenerate orthogonal solid')
    indices=[{v:j for j,v in enumerate(a)} for a in axes]
    occupied=None
    for axis in range(3):
        tang=[i for i in range(3) if i!=axis]
        projected=[(indices[axis][f['plane']],f['sign'],
                    [[p[i] for i in tang] for p in f['points']]) for f in faces if f['axis']==axis]
        current=set()
        for key in itertools.product(*(range(len(axes[i])-1) for i in tang)):
            low=[axes[i][j] for i,j in zip(tang,key)]
            widths=[axes[i][j+1]-axes[i][j] for i,j in zip(tang,key)]
            # Normalize to this cell before sampling, avoiding cancellation
            # in world coordinates and points on shared triangulation edges.
            local=[(plane,sign,[[(p[i]-low[i])/widths[i] for i in (0,1)] for p in polygon])
                   for plane,sign,polygon in projected]
            probe=_interior_probe([polygon for _,_,polygon in local])
            hits=sorted((plane,sign) for plane,sign,polygon in local if _polygon_contains(probe,polygon))
            if len(hits)%2 or any(sign!=(-1 if j%2==0 else 1) for j,(_,sign) in enumerate(hits)):
                raise ValueError('Open, overlapping or inconsistently oriented orthogonal faces on axis '+str(axis))
            for (start,_),(end,_) in zip(hits[::2],hits[1::2]):
                if end<=start:raise ValueError('Collapsed or duplicate orthogonal face planes')
                for j in range(start,end):
                    cell=[0,0,0];cell[axis]=j
                    for i,k in zip(tang,key):cell[i]=k
                    current.add(tuple(cell))
        if occupied is not None and current!=occupied:
            raise ValueError('Orthogonal face scans disagree on occupied volume')
        occupied=current
    if not occupied:raise ValueError('Empty orthogonal solid')
    return [dict(name=name+'::cell'+str(j),low=[axes[i][k[i]] for i in range(3)],
                 high=[axes[i][k[i]+1] for i in range(3)]) for j,k in enumerate(sorted(occupied))]


def component_boxes(name,faces,low,high):
    """Validate a raw AABB, or decompose a generated wall after opening cuts."""
    points=[p for f in faces for p in f['points']]
    tol=precision_tolerance([low,high]+points)
    violations=[];planarity=[];deviations=[]
    for index,f in enumerate(faces):
        axis=f['axis'];boundary=high[axis] if f['sign']>0 else low[axis]
        deviation=abs(f['plane']-boundary);deviations.append(deviation)
        if deviation>tol:
            violations.append(dict(face_index=index,axis=axis,sign=f['sign'],plane_m=f['plane'],
                                   bbox_boundary_m=boundary,deviation_m=deviation))
        error=max(abs(p[axis]-f['plane']) for p in f['points'])
        if error>tol:planarity.append(dict(face_index=index,axis=axis,deviation_m=error))
    record=dict(stage='structure_component',component_name=name,passed=False,
                tolerance_m=tol,absolute_cap_m=PRECISION_CAP_M,
                max_abs_coordinate=max(abs(v) for p in [low,high]+points for v in p),
                bounds_m=[low,high],max_face_boundary_deviation_m=max(deviations,default=0),
                face_boundary_violations=violations,face_planarity_violations=planarity)
    if planarity:
        raise StructuralPrecisionError('Structure component has nonplanar/nonorthogonal faces: '+name,record)
    if not violations:
        boxes=[dict(name=name,low=list(map(q,low)),high=list(map(q,high)))]
        record.update(passed=True,disposition='box',box_count=1)
        return boxes,record
    # Opening-clearance Boolean cuts also trim native exterior/interior walls.
    # These names permit validation of the actual closed solid, never filling
    # its AABB or treating an opening notch as floating-point plane noise.
    object_name=name.split('::',1)[0]
    if not (object_name.endswith('__structural_soffit_shadow')
            or object_name.startswith(('wall__exterior__','wall__interior__'))):
        raise StructuralPrecisionError('Structure component is not a box: '+name,record)
    try:
        snapped,max_snap=_snapped_faces(faces,tol)
        record['max_vertex_snap_m']=max_snap
        boxes=_orthogonal_solid_boxes(name,snapped)
    except ValueError as error:
        record['decomposition_error']=str(error)
        raise StructuralPrecisionError('Invalid orthogonal structural solid: '+name,record) from error
    record.update(passed=True,disposition='decomposed_orthogonal_solid',box_count=len(boxes))
    return boxes,record

def q(x):return round(float(x),5)

def _validated(boxes):
    seen=set();out=[]
    for b in boxes:
        name=b['name'];lo=list(map(q,b['low']));hi=list(map(q,b['high']))
        if name in seen or not all(math.isfinite(v) for v in lo+hi) or any(hi[i]<=lo[i] for i in range(3)):
            raise ValueError('Invalid/duplicate architectural box: '+name)
        seen.add(name);out.append(dict(name=name,low=lo,high=hi))
    return out

def partition_boxes(boxes,split_coordinates=None):
    """Partition input AABBs into disjoint grid cells; input order is priority."""
    boxes=_validated(boxes)
    if not boxes:return []
    axes=[sorted({b[k][i] for b in boxes for k in ('low','high')}|{q(v) for v in (split_coordinates or [[],[],[]])[i]}) for i in range(3)]
    owned={}
    for b in boxes:
        ranges=[range(bisect.bisect_left(axes[i],b['low'][i]),bisect.bisect_left(axes[i],b['high'][i])) for i in range(3)]
        for key in itertools.product(*ranges):owned.setdefault(key,b['name'])
    return [dict(name=name,low=[axes[i][key[i]] for i in range(3)],high=[axes[i][key[i]+1] for i in range(3)]) for key,name in sorted(owned.items())]

def uncovered_threshold_boxes(boxes,floor_rectangles):
    """Retain only threshold XY outside the already continuous zero-sill floor."""
    result=[]
    for b in _validated(boxes):
        axes=[sorted({b['low'][i],b['high'][i]}|{q(r[j]) for r in floor_rectangles for j in (i,i+2) if b['low'][i]<r[j]<b['high'][i]}) for i in (0,1)]
        for ix,iy in itertools.product(range(len(axes[0])-1),range(len(axes[1])-1)):
            x0,x1=axes[0][ix:ix+2];y0,y1=axes[1][iy:iy+2];mx,my=(x0+x1)/2,(y0+y1)/2
            if any(r[0]-EPS<mx<r[2]+EPS and r[1]-EPS<my<r[3]+EPS for r in floor_rectangles):continue
            result.append(dict(name=b['name'],low=[x0,y0,b['low'][2]],high=[x1,y1,b['high'][2]]))
    return result

def _sig(obj):
    return hashlib.sha256(repr((tuple(tuple(r) for r in obj.matrix_world),[(tuple(v.co)) for v in obj.data.vertices],[(tuple(p.vertices),p.material_index) for p in obj.data.polygons])).encode()).hexdigest()

def _bounds(obj):
    vv=[obj.matrix_world@v.co for v in obj.data.vertices]
    return [list(map(q,(min(v[i] for v in vv) for i in range(3)))),list(map(q,(max(v[i] for v in vv) for i in range(3))))]

def _original_faces(obj):
    from mathutils import Vector
    world=[obj.matrix_world@v.co for v in obj.data.vertices];nm=obj.matrix_world.to_3x3().inverted().transposed()
    uv=obj.data.uv_layers.active
    faces=[]
    for f in obj.data.polygons:
        normal=(nm@f.normal).normalized();axis=max(range(3),key=lambda i:abs(normal[i]));sign=1 if normal[axis]>0 else -1
        if abs(normal[axis])<.99999:raise ValueError('Non-orthogonal structural face: '+obj.name)
        pts=[world[i] for i in f.vertices];tang=[i for i in range(3) if i!=axis]
        faces.append(dict(vertex_indices=list(f.vertices),axis=axis,sign=sign,plane=float(pts[0][axis]),low=[min(p[i] for p in pts) for i in range(3)],high=[max(p[i] for p in pts) for i in range(3)],mat=f.material_index,points=pts,uv=[Vector((*uv.data[i].uv,0)) for i in f.loop_indices] if uv else None))
    return faces

def _rebuild(bpy,obj,cells,original_faces):
    """Closed mesh per owner. Copy material and affine UVs of exposed old faces."""
    from mathutils import Vector
    from mathutils.geometry import barycentric_transform
    import bmesh
    tol=precision_tolerance([f['low'] for f in original_faces]+[f['high'] for f in original_faces])
    # Exact elementary-cell adjacency makes all internal same-owner faces vanish.
    axes=[sorted({c[k][i] for c in cells for k in ('low','high')}) for i in range(3)]
    coord=[{v:j for j,v in enumerate(a)} for a in axes]
    occupied={(coord[0][c['low'][0]],coord[1][c['low'][1]],coord[2][c['low'][2]]):c for c in cells}
    verts=[];idx={};polys=[];slots=[];uvs=[]
    def vid(p):
        p=tuple(p)
        if p not in idx:idx[p]=len(verts);verts.append(p)
        return idx[p]
    # All cells use the original group's grid, including gaps. Local axes may
    # omit absent coordinates, so actual neighbor face coordinates also matter.
    for key,c in occupied.items():
        lo,hi=c['low'],c['high']
        for axis in range(3):
            t=[i for i in range(3) if i!=axis]
            for sign in (-1,1):
                nei=list(key);nei[axis]+=sign;other=occupied.get(tuple(nei));plane=lo[axis] if sign<0 else hi[axis]
                if other and abs((other['high'][axis] if sign<0 else other['low'][axis])-plane)<EPS:continue
                pts=[]
                for a,b in ((0,0),(1,0),(1,1),(0,1)):
                    p=list(lo);p[axis]=plane;p[t[0]]=hi[t[0]] if a else lo[t[0]];p[t[1]]=hi[t[1]] if b else lo[t[1]];pts.append(p)
                cross=(Vector(pts[1])-Vector(pts[0])).cross(Vector(pts[2])-Vector(pts[0]))
                if cross[axis]*sign<0:pts.reverse()
                center=[sum(p[i] for p in pts)/4 for i in range(3)]
                source=next((f for f in original_faces if f['axis']==axis and f['sign']==sign and abs(f['plane']-plane)<=tol and all(f['low'][i]-tol<=center[i]<=f['high'][i]+tol for i in t)),None)
                polys.append([vid(p) for p in pts]);slots.append(source['mat'] if source else 0)
                coords=[]
                if source and source['uv']:
                    pp=source['points'];uv=source['uv'];tri=next((ij for ij in itertools.combinations(range(1,len(pp)),2) if (pp[ij[0]]-pp[0]).cross(pp[ij[1]]-pp[0]).length>1e-8),None)
                    if tri:
                        i,j=tri;coords=[tuple(barycentric_transform(Vector(p),pp[0],pp[i],pp[j],uv[0],uv[i],uv[j]))[:2] for p in pts]
                uvs.append(coords or [(p[t[0]],p[t[1]]) for p in pts])
    old=obj.data;inv=obj.matrix_world.inverted();mesh=bpy.data.meshes.new(old.name+'__resolved')
    mesh.from_pydata([inv@Vector(p) for p in verts],[],polys);mesh.update()
    for mat in old.materials:mesh.materials.append(mat)
    uv=mesh.uv_layers.new(name=old.uv_layers.active.name if old.uv_layers.active else 'UVMap')
    for f,slot,coords in zip(mesh.polygons,slots,uvs):
        f.material_index=slot
        for loop,co in zip(f.loop_indices,coords):uv.data[loop].uv=co
    # Collinear cell splits are retained, ensuring no T-junctions or overlap.
    bm=bmesh.new();bm.from_mesh(mesh)
    if any(not e.is_manifold for e in bm.edges):
        bm.free();raise ValueError('Resolved object is not a closed manifold: '+obj.name)
    bm.normal_update();bm.to_mesh(mesh);bm.free();obj.data=mesh
    if old.users==0:bpy.data.meshes.remove(old)
    obj['surface_resolution_schema']=SCHEMA
    obj['surface_resolution_sha256']=_sig(obj)

def apply(bpy,plan=None,diagnostic_dir=None):
    """Repair one saved/final generated architectural shell, not imported assets."""
    groups=[('walls',lambda n:n.startswith('wall__')),('ceilings',lambda n:n.startswith('ceiling__full_house_top_plate'))]
    records=[];removed=[]
    for group,predicate in groups:
        objects=sorted([o for o in bpy.context.scene.objects if o.type=='MESH' and not o.get('entity_id') and predicate(o.name)],key=lambda o:o.name)
        if not objects:continue
        if all(o.get('surface_resolution_schema')==SCHEMA and o.get('surface_resolution_sha256')==_sig(o) for o in objects):continue
        if any(o.get('surface_resolution_schema')==SCHEMA for o in objects):
            raise ValueError('Previously resolved structure changed; rebuild the shell before reapplying')
        boxes=[];sources={};splits=[set(),set(),set()];before={};owners={}
        for o in objects:
            faces=_original_faces(o);sources[o.name]=faces;before[o.name]=_sig(o)
            # Doorway projection can produce both disconnected solids and
            # connected non-box walls/soffits. Preserve both instead of filling AABBs.
            graph={v.index:set() for v in o.data.vertices}
            for edge in o.data.edges:
                x,y=edge.vertices;graph[x].add(y);graph[y].add(x)
            pending=set(graph);parts=[]
            while pending:
                todo=[pending.pop()];component=set(todo)
                while todo:
                    for v in graph[todo.pop()]:
                        if v in pending:pending.remove(v);component.add(v);todo.append(v)
                parts.append(component)
            for j,component in enumerate(parts):
                ff=[f for f in faces if f['vertex_indices'][0] in component]
                pp=[o.matrix_world@o.data.vertices[i].co for i in component]
                lo=[min(p[i] for p in pp) for i in range(3)];hi=[max(p[i] for p in pp) for i in range(3)]
                name=o.name+'::'+str(j)
                try:
                    component,diagnostic=component_boxes(name,ff,lo,hi)
                except StructuralPrecisionError as error:
                    write_precision_diagnostic(error.diagnostic,diagnostic_dir)
                    raise
                write_precision_diagnostic(diagnostic,diagnostic_dir)
                for box in component:owners[box['name']]=o.name;boxes.append(box)
            for f in faces:
                for p in f['points']:
                    for i in range(3):splits[i].add(q(p[i]))
        cells=partition_boxes(boxes,splits);by_name={o.name:[] for o in objects}
        for c in cells:c['name']=owners[c['name']];by_name[c['name']].append(c)
        volume=lambda b:math.prod(b['high'][i]-b['low'][i] for i in range(3))
        for o in objects:
            if not by_name[o.name]:
                removed.append(o.name);bpy.data.objects.remove(o,do_unlink=True);continue
            _rebuild(bpy,o,by_name[o.name],sources[o.name])
        records.append(dict(group=group,object_count_before=len(objects),cell_count=len(cells),sum_volume_before_m3=sum(map(volume,boxes)),union_volume_after_m3=sum(map(volume,cells)),before=before))
    floor=bpy.data.objects.get('floor__whole_house');thresholds=[]
    if floor:
        floor_sig=_sig(floor);rects=[]
        for f in floor.data.polygons:
            pp=[floor.matrix_world@floor.data.vertices[i].co for i in f.vertices]
            if f.normal.z>.99 and all(abs(p.z)<EPS for p in pp):
                xs={q(p.x) for p in pp};ys={q(p.y) for p in pp}
                if len(pp)!=4 or len(xs)!=2 or len(ys)!=2 or len({(q(p.x),q(p.y)) for p in pp})!=4:
                    raise ValueError('Threshold repair requires rectangular continuous-floor cells')
                rects.append([min(xs),min(ys),max(xs),max(ys)])
        zero_ids={d['door_id'] for d in (plan or {}).get('doors',[]) if float(d.get('sill_height_m',0))==0}
        for o in list(bpy.context.scene.objects):
            if o.type!='MESH' or not o.name.startswith('threshold__') or o.get('entity_id'):continue
            if o.get('surface_resolution_schema')==SCHEMA:continue
            lo,hi=_bounds(o)
            if abs(hi[2])>EPS or hi[2]-lo[2]>.06 or (plan and o.name[len('threshold__'):] not in zero_ids):continue
            cells=uncovered_threshold_boxes([dict(name=o.name,low=lo,high=hi)],rects)
            thresholds.append(dict(name=o.name,remaining_cells=len(cells)))
            if cells:_rebuild(bpy,o,cells,_original_faces(o))
            else:removed.append(o.name);bpy.data.objects.remove(o,do_unlink=True)
        assert _sig(floor)==floor_sig,'Floor modified'
    bpy.context.view_layer.update()
    report=dict(schema=SCHEMA,groups=records,thresholds=thresholds,removed_redundant_objects=removed,floor_unchanged=True,architectural_union_preserved=True)
    if records or thresholds or not bpy.context.scene.get('rhg_surface_resolution'):
        bpy.context.scene['rhg_surface_resolution']=json.dumps(report,sort_keys=True)
    return report
