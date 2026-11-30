"""Measured support geometry and bounded placement for explicit parent relations."""
import hashlib
import math
from pathlib import Path
from functools import lru_cache

CONTACT_BAND_M = .005
SURFACE_MARGIN_M = .005
MAX_CORRECTION_M = .10
SOURCE_BOTTOM_BAND_M = .05
SUPPORT_GEOMETRY_SCHEMA = 'source_support_geometry.v1'


@lru_cache(maxsize=1)
def geometry_signature():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def explicit_wall_mount(entity):
    relation = str(entity.get('layout_relation', '')).lower()
    mounted_slot = entity.get('layout_slot_id') in {'kitchen_upper_cabinet', 'kitchen_range_hood', 'bath_mirror', 'master_television'}
    terms = ('wall_mounted', 'wall-mounted', 'upper_cabinets_above_counter', 'range_hood_above',
             'hood_above', 'mirror_above', 'wall_tv', 'tv_on_wall', 'tv_above', 'wall_mirror')
    return bool(entity.get('wall_anchor') and (mounted_slot or any(term in relation for term in terms)))


def support_mode(entity):
    if not (entity.get('supported_by_entity_id') or entity.get('support_entity_id')):
        return None
    if entity.get('layout_slot_id') == 'kitchen_sink':
        return 'inset_sink'
    return 'wall' if explicit_wall_mount(entity) else 'surface'


def polygon_hull(points):
    points = sorted(set(tuple(map(float, point)) for point in points))
    if len(points) < 3:
        return [list(point) for point in points]
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    lower, upper = [], []
    for chain, ordered in ((lower, points), (upper, reversed(points))):
        for point in ordered:
            while len(chain) >= 2 and cross(chain[-2], chain[-1], point) <= 0:
                chain.pop()
            chain.append(point)
    return [list(point) for point in lower[:-1]+upper[:-1]]


def capture_source_geometry(meshes, measurement):
    vertices = [tuple(obj.matrix_world @ vertex.co) for obj in meshes for vertex in obj.data.vertices]
    low = min(point[2] for point in vertices)
    points = sorted(set((float(x),float(y),float(z-low)) for x,y,z in vertices if z <= low+SOURCE_BOTTOM_BAND_M+1e-9))
    return {'schema':SUPPORT_GEOMETRY_SCHEMA, 'producer_sha256':geometry_signature(),
            'bottom_band_m':SOURCE_BOTTOM_BAND_M, 'bottom_vertices_xyz_m':[list(point) for point in points],
            'visual_footprint_polygon_xy_m':measurement['visual_footprint_polygon_xy_m']}


def support_geometry_prepared(entity):
    geometry = entity.get('source_support_geometry') or {}
    return (geometry.get('schema') == SUPPORT_GEOMETRY_SCHEMA and geometry.get('producer_sha256') == geometry_signature()
            and geometry.get('bottom_band_m') == SOURCE_BOTTOM_BAND_M
            and isinstance(geometry.get('visual_footprint_polygon_xy_m'),list) and len(geometry['visual_footprint_polygon_xy_m']) >= 3
            and all(len(point) == 2 and all(math.isfinite(float(value)) for value in point)
                    for point in geometry['visual_footprint_polygon_xy_m'])
            and isinstance(geometry.get('bottom_vertices_xyz_m'), list)
            and all(len(point) == 3 and all(math.isfinite(float(value)) for value in point)
                    and -1e-9 <= point[2] <= SOURCE_BOTTOM_BAND_M+1e-9 for point in geometry['bottom_vertices_xyz_m']))


def transform_polygon(points, entity, source=True):
    scale = float(entity.get('uniform_scale', 1)) if source else 1
    angle = math.radians(float(entity.get('yaw_deg', 0)))
    cosine, sine = math.cos(angle), math.sin(angle)
    center = entity['center_xy_m']
    return polygon_hull([(center[0]+scale*(cosine*x-sine*y), center[1]+scale*(sine*x+cosine*y)) for x,y in points])


def rectangle(entity):
    width, depth = entity['dimensions_m'][:2]
    return transform_polygon([[-width/2,-depth/2],[width/2,-depth/2],[width/2,depth/2],[-width/2,depth/2]],entity,source=False)


def parent_footprint(entity):
    points = entity.get('source_visual_footprint_polygon_xy_m')
    return transform_polygon(points,entity) if points else rectangle(entity)


def contact_footprint(entity):
    if not support_geometry_prepared(entity):
        return rectangle(entity)
    scale = float(entity['uniform_scale'])
    if not .1-1e-9 <= scale <= 5+1e-9:
        raise ValueError('Support contact geometry requires uniform scale in [0.1,5]')
    band = CONTACT_BAND_M/scale
    points = [(x,y) for x,y,z in entity['source_support_geometry']['bottom_vertices_xyz_m'] if z <= band+1e-9]
    return transform_polygon(points,entity)


def minimum_translation(parent, child):
    """Project zero onto the intersection of convex inward-edge constraints."""
    constraints = []
    for a,b in zip(parent,parent[1:]+parent[:1]):
        dx,dy = b[0]-a[0],b[1]-a[1]
        length = math.hypot(dx,dy)
        if length < 1e-12:
            continue
        nx,ny = -dy/length,dx/length
        bound = SURFACE_MARGIN_M-min(nx*(x-a[0])+ny*(y-a[1]) for x,y in child)
        constraints.append((nx,ny,bound))
    def feasible(point):
        return all(nx*point[0]+ny*point[1] >= bound-1e-9 for nx,ny,bound in constraints)
    if feasible((0.,0.)):
        return (0.,0.)
    candidates = [(0.,0.)]+[(nx*bound,ny*bound) for nx,ny,bound in constraints]
    for i,(ax,ay,ab) in enumerate(constraints):
        for bx,by,bb in constraints[i+1:]:
            determinant = ax*by-ay*bx
            if abs(determinant) > 1e-10:
                candidates.append(((ab*by-ay*bb)/determinant,(ax*bb-ab*bx)/determinant))
    valid = [point for point in candidates if feasible(point)]
    return min(valid,key=lambda point:(math.hypot(*point),point)) if valid else None


def surface_fit(parent, child):
    parent_polygon, child_polygon = parent_footprint(parent), contact_footprint(child)
    report = {'classification':'layout_pair_incompatible', 'global_source_rejection':False,
              'parent_entity_id':parent['entity_id'], 'supported_entity_id':child['entity_id'],
              'parent_asset_id':parent.get('asset_id'), 'supported_asset_id':child.get('asset_id'),
              'parent_footprint_polygon_xy_m':parent_polygon, 'child_contact_footprint_polygon_xy_m':child_polygon,
              'child_footprint_basis':'actual_source_contact_band' if support_geometry_prepared(child) else 'provisional_body_envelope',
              'parent_footprint_basis':'actual_source_visual_hull' if parent.get('source_visual_footprint_polygon_xy_m') else 'provisional_body_envelope',
              'surface_margin_m':SURFACE_MARGIN_M, 'maximum_correction_m':MAX_CORRECTION_M,
              'passed':False, 'required_correction_m':None}
    if len(parent_polygon) < 3 or len(child_polygon) < 3:
        report['support_reason'] = 'insufficient_actual_support_contact_geometry'
        return report
    delta = minimum_translation(parent_polygon,child_polygon)
    if delta is None:
        report['support_reason'] = 'prop_body_larger_than_support_surface'
        return report
    required = math.hypot(*delta)
    report.update(required_correction_m=required,delta_xy_m=list(delta))
    if required > MAX_CORRECTION_M+1e-9:
        report['support_reason'] = 'support_correction_exceeds_0.10m'
        return report
    report.update(passed=True,classification='support_pair_compatible',support_reason=None)
    return report


def selection_order(entities):
    by_id = {entity['entity_id']:entity for entity in entities}
    result, active, visited = [], set(), set()
    def visit(entity):
        eid = entity['entity_id']
        if eid in active:
            raise ValueError('support cycle: '+eid)
        if eid in visited:
            return
        active.add(eid)
        parent = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
        if parent:
            if parent not in by_id:
                raise ValueError('support parent missing: '+eid+' -> '+parent)
            visit(by_id[parent])
        active.remove(eid)
        visited.add(eid)
        result.append(entity)
    for entity in entities:
        visit(entity)
    return result
