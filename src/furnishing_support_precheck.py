"""Scene-local supported-pair advice using the unmodified native support domain.

Call only with current source-qualified measured candidates. This is not a source
qualification cache, a room placement proof, or permission to omit an entity.
Unknown evidence/dependencies never exclude a candidate. Returned indices refer
to the exact input lists (asset IDs alone cannot distinguish source variants).
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import copy
import importlib
import math
import os
from pathlib import Path
import sys
import time

SCHEMA = 'rhg.furnishing-support-precheck.v1'


def _memo_value(value):
    """Lossless, type-sensitive keys for plain input values; extensions bypass reuse."""
    kind=type(value)
    if kind in (type(None),bool,int,str,bytes):return (kind,value)
    if kind is float:
        if not math.isfinite(value):raise ValueError('nonfinite_memo_value')
        return (float,value.hex())
    if kind in (list,tuple):return (kind,tuple(_memo_value(item) for item in value))
    if kind is dict:
        return (dict,tuple((_memo_value(k),_memo_value(v)) for k,v in value.items()))
    raise TypeError('non_plain_memo_value')


class SupportPairMemo:
    """Bounded geometry diagnostics owned by one preparation invocation.

    Evidence loading, hashes, source identity, relation checks and timing stay
    outside the memo. Keys include all prepared values, not rounded dimensions
    or evidence IDs alone. Native policy/function changes invalidate reuse.
    Mutable native geometry caches remain owned by the unchanged solver.
    """
    def __init__(self,max_entries=128):
        self.max_entries=max(0,int(max_entries))
        self._entries=OrderedDict()

    def key(self,parent,child,angles,source,regions):
        if not self.max_entries:return None
        try:
            native=[]
            for module in (source,regions):
                native.append((module.__file__,tuple((name,value) for name,value in vars(module).items()
                    if callable(value)),tuple((name,_memo_value(value)) for name,value in vars(module).items()
                    if name.isupper() and type(value) in (type(None),bool,int,float,str,bytes))))
            key=(_memo_value((parent,child,angles)),tuple(native),_check_geometry,_level_probe,
                 LEVEL_PROBE_STEP_M,LEVEL_PROBE_MAX_CENTRES,LEVEL_PROBE_MIN_LEVEL_CENTRES,LEVEL_BLOCK_MARGIN,
                 os.environ.get('RHG_GEOMETRY_DEPENDENCIES'))
            hash(key)
            return key
        except (TypeError,ValueError,RecursionError):
            return None

    def get(self,key):
        if key not in self._entries:return None
        self._entries.move_to_end(key)
        return copy.deepcopy(self._entries[key])

    def put(self,key,result):
        self._entries[key]=copy.deepcopy(result)
        self._entries.move_to_end(key)
        while len(self._entries)>self.max_entries:self._entries.popitem(last=False)


@contextmanager
def _native(root):
    root=Path(root or Path(__file__).parent/'engine/source/scripts/internal/scene_generation/real_assets').resolve()
    old=list(sys.path)
    try:
        sys.path.insert(0,str(root))
        modules=[]
        for name in ('source_support','layout_surface_feedback','support_regions'):
            module=importlib.import_module(name)
            if Path(module.__file__).resolve().parent != root:
                raise ValueError('native_module_root_conflict:'+name)
            modules.append(module)
        yield modules
    finally:
        sys.path[:]=old


def _yaws(entity,candidate):
    front={'+X':0,'+Y':90,'-X':180,'-Y':-90}[candidate['canonical_front_axis']]
    original=float(entity.get('contract_yaw_deg',entity.get('yaw_deg',0)))
    preferred=(original+90-front+(180 if entity.get('role')=='bed' else 0))%360
    return list(dict.fromkeys(round(a%360,5) for a in [preferred,0.,90.,180.,270.]))


def _dimensions(candidate):
    values=candidate.get('source_dimensions_m',candidate.get('dimensions_m'))
    if (not isinstance(values,(tuple,list)) or len(values)!=3 or
            not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0 for v in values)):
        raise ValueError('measured_dimensions_missing')
    return list(values)


LEVEL_PROBE_STEP_M=.01
LEVEL_PROBE_MAX_CENTRES=600
LEVEL_PROBE_MIN_LEVEL_CENTRES=10
LEVEL_BLOCK_MARGIN=2.


def _level_probe(regions,parent,child,patches):
    """Dense-grid check that no covered centre is level enough for the child's contact footprint.

    `parent` sits at the origin with yaw 0 and `child` carries the tested relative yaw, exactly as in the sampling
    probe, so the result is independent of where the parent is later placed. `blocked` is True only under the
    conditions described in the module docstring of the level patch; any other outcome leaves the pair undecided.
    """
    import numpy as np
    import shapely
    tolerance=float(regions.CONTACT_TOLERANCE_M)
    angle=math.radians(child['yaw_deg']-parent.get('yaw_deg',0.));c,s=math.cos(angle),math.sin(angle)
    footprint=np.asarray([(c*x-s*y,s*x+c*y) for x,y in child['_layout_contact_hull']],dtype=float)
    centres=[]
    for patch in patches:
        region=patch['geometry']
        if region.is_empty:continue
        x0,y0,x1,y1=region.bounds
        low=np.array([x0,y0])-footprint.min(axis=0);high=np.array([x1,y1])-footprint.max(axis=0)
        if np.any(low>high):continue
        axes=[np.linspace(a,b,max(2,int(math.ceil((b-a)/LEVEL_PROBE_STEP_M))+1)) for a,b in zip(low,high)]
        grid=np.asarray([(x,y) for x in axes[0] for y in axes[1]],dtype=float)
        covered=patch['prepared'].covers(shapely.polygons(footprint[None,:,:]+grid[:,None,:]))
        centres.extend((float(x),float(y)) for x,y in grid[covered])
    probe=dict(covered_centres=len(centres),evaluated=0,level_failures=0,uncovered=0,other_failures=0,accepted=0,
        best_range_m=None,tolerance_m=tolerance,blocked=False)
    if not centres:return probe
    best=None
    for x,y in centres[::max(1,math.ceil(len(centres)/LEVEL_PROBE_MAX_CENTRES))]:
        probe['evaluated']+=1
        _,failures=regions.contact_pose(parent,dict(child,center_xy_m=[x,y]))
        if not failures:
            probe['accepted']+=1
            return probe
        failure=failures[0];span=failure.get('surface_height_range_parent_m')
        if failure.get('reason')=='actual_support_surface_not_level_at_contact' and span:
            probe['level_failures']+=1
            spread=float(span[1])-float(span[0])
            best=spread if best is None else min(best,spread)
        elif failure.get('reason')=='actual_support_region_does_not_cover_bottom':
            probe['uncovered']+=1
        else:
            probe['other_failures']+=1
    probe['best_range_m']=best
    probe['blocked']=bool(probe['level_failures']>=LEVEL_PROBE_MIN_LEVEL_CENTRES and probe['other_failures']==0
                          and best is not None and best>=LEVEL_BLOCK_MARGIN*tolerance)
    return probe


def _cooking_mode(candidate):
    from task_candidate_policy import cooking_appliance_mode
    return cooking_appliance_mode(candidate.get('source_dimensions_m') or candidate.get('dimensions_m'))


def _check_geometry(parent,child,angles,regions,result):
    """Run the unchanged native pose/probe checks after evidence validation."""
    feedback=parent['_surface_feedback']
    result['tested_relative_yaws_deg']=[]
    # Empty sampling is not a geometric proof: positions() can propose
    # an original offset absent from this source-local probe. A native
    # coverage region's area/bounds provide only permissive necessary
    # conditions. Reject only when every native yaw violates one.
    from shapely.geometry import Polygon
    patches=regions.regions(feedback,child['dimensions_m'][2])
    hull=Polygon(child['_layout_contact_hull'])
    if not hull.is_valid or hull.area<=1e-12:
        result['reason']='invalid_measured_contact';return result
    impossible_yaws=[];level_blocked=[];probed={}
    for yaw in angles:
        child['yaw_deg']=yaw
        result['tested_relative_yaws_deg'].append(yaw)
        points=regions.feasible_centers(parent,child,[[0.,0.]])
        if points:
            result.update(status='feasible',reason='native_measured_support_witness',
                witness=dict(relative_yaw_deg=yaw,center_parent_xy_m=list(points[0])))
            return result
        angle=math.radians(yaw);c,s=math.cos(angle),math.sin(angle)
        footprint=Polygon([(c*x-s*y,s*x+c*y) for x,y in child['_layout_contact_hull']])
        bx0,by0,bx1,by1=footprint.bounds
        could_fit=False
        for patch in patches:
            region=patch['geometry'].buffer(patch['lateral_tolerance_m'])
            if region.is_empty:continue
            x0,y0,x1,y1=region.bounds
            if (footprint.area<=region.area+1e-12 and bx1-bx0<=x1-x0+1e-9
                    and by1-by0<=y1-y0+1e-9):
                could_fit=True;break
        if not could_fit:impossible_yaws.append(yaw)
        else:
            shape=tuple(sorted({(round(x,9),round(y,9)) for x,y in footprint.exterior.coords}))
            if shape not in probed:probed[shape]=_level_probe(regions,parent,child,patches)
            probe=probed[shape]
            result.setdefault('level_probe',[]).append(dict(probe,relative_yaw_deg=yaw))
            if probe['blocked']:
                impossible_yaws.append(yaw);level_blocked.append(yaw)
    if len(impossible_yaws)==len(angles) and not regions._cooktop_counter(parent,child):
        result.update(status='incompatible',reason='empty_native_support_pose_domain',
            proof=('contact_exceeds_native_region_area_or_extent_at_every_native_yaw' if not level_blocked
                   else 'contact_exceeds_native_region_or_has_no_level_contact_witness_at_every_native_yaw'),
            evidence_sha256=feedback['evidence_sha256'])
    else:
        result.update(status='unknown',reason='no_sampled_witness_without_geometric_impossibility_proof')
    return result


def check_supported_pair(parent_entity,parent_candidate,child_entity,child_candidate,*,native_module_root=None,pair_memo=None):
    """Return feasible / incompatible / unknown and native diagnostics.

    Required parent evidence is native ``_surface_feedback`` with matching exact
    identity, or ``source_support_plane_evidence`` accepted by native attach().
    Child contact is native ``_layout_contact_hull`` plus readiness, or current
    source_support_geometry accepted by support_geometry_prepared(). Native
    preferred/cardinal yaws are evaluated for BOTH candidates; relative geometry
    is checked at origin without inventing room dimensions or size requirements.
    An empty result means an empty *native declared support pose domain*, not an
    analytic assertion that every continuous-world pose is impossible. Empty
    sampling without a permissive measured area/extent impossibility proof is
    unknown, because the native solver can propose additional original offsets.
    Exception: when the footprint fits the region by area/extent but a dense grid of covered centres shows
    no level contact (see _level_probe and its margin), that yaw also counts as impossible.
    """
    start=time.monotonic()
    result=dict(parent_entity_id=parent_entity.get('entity_id'),child_entity_id=child_entity.get('entity_id'),
        parent_asset_id=parent_candidate.get('asset_id'),child_asset_id=child_candidate.get('asset_id'),
        status='unknown',reason='support_evidence_missing')
    try:
        if parent_entity.get('room_id') != child_entity.get('room_id'):
            result['reason']='parent_room_mismatch';return result
        if (child_entity.get('supported_by_entity_id') or child_entity.get('support_entity_id')) != parent_entity.get('entity_id'):
            result['reason']='parent_relation_mismatch';return result
        if (child_entity.get('role')=='oven' and _cooking_mode(child_candidate)=='floor_range'):
            # a free-standing range does not rest on the counter; the room search places it in the counter's run
            result.update(status='unknown',reason='floor_standing_range_has_no_surface_pair',elapsed_s=round(time.monotonic()-start,6))
            return result
        with _native(native_module_root) as (source,surfaces,regions):
            if source.support_mode(child_entity)!='surface':
                result['reason']='non_surface_relation';return result
            parent=copy.deepcopy(parent_candidate)
            child=copy.deepcopy(child_candidate)
            for row in (parent,child):
                row['dimensions_m']=_dimensions(row)
                if row.get('uniform_scale',1.)!=1.:
                    result['reason']='non_native_scale';return result
            parent=surfaces.attach(parent,{}) if not parent.get('_surface_feedback') else parent
            feedback=parent.get('_surface_feedback') or {}
            if (feedback.get('identity')!=surfaces.identity(parent) or not feedback.get('evidence_sha256')
                    or not feedback.get('triangles_xyz_m') or not feedback.get('upward_planes')):
                result['reason']='parent_measured_surface_missing_or_identity_mismatch';return result
            if not child.get('_layout_support_ready') or not child.get('_layout_contact_hull'):
                if not source.support_geometry_prepared(child):
                    result['reason']='child_measured_contact_missing';return result
                points=[(x,y) for x,y,z in child['source_support_geometry']['bottom_vertices_xyz_m'] if z<=source.CONTACT_BAND_M]
                child['_layout_contact_hull']=source.polygon_hull(points)
                child['_layout_contact_points']=points
            plane=parent.get('source_support_plane_offset_m')
            if plane is None or not math.isfinite(float(plane)):
                result['reason']='measured_support_height_missing';return result
            parent.update(entity_id=parent_entity['entity_id'],center_xy_m=[0.,0.],base_z_m=0.,yaw_deg=0.,uniform_scale=1.)
            child.update(entity_id=child_entity['entity_id'],supported_by_entity_id=parent_entity['entity_id'],
                center_xy_m=[0.,0.],base_z_m=float(plane),uniform_scale=1.)
            # Keep native semantic slots (e.g. its rigid cooktop seam policy).
            for row,entity in ((parent,parent_entity),(child,child_entity)):
                for key in ('role','layout_slot_id'):
                    if key in entity:row[key]=entity[key]
            angles=list(dict.fromkeys(round((c-p)%360,5) for p in _yaws(parent_entity,parent_candidate)
                                      for c in _yaws(child_entity,child_candidate)))
            key=pair_memo.key(parent,child,angles,source,regions) if pair_memo is not None else None
            cached=pair_memo.get(key) if key is not None else None
            if cached is not None:
                result.update(cached)
            else:
                _check_geometry(parent,child,angles,regions,result)
                if key is not None:pair_memo.put(key,result)
    except Exception as error:
        result.update(status='unknown',reason='native_support_precheck_unavailable',detail=str(error))
    finally:
        result['elapsed_s']=round(time.monotonic()-start,6)
    return result


def precheck_supported_pairs(entities,candidates_by_entity,*,native_module_root=None,pinned_entity_ids=(),pair_memo=None):
    """Evaluate actual parent/child alternatives without mutating inputs.

    Consumers may use allowed_candidate_indices_by_entity only when complete
    measured alternatives were supplied. Each relation keeps every endpoint with
    at least one feasible OR unknown partner. If there is no such pair, retain
    the original domains and emit needs_alternatives: recover more candidates,
    never omit the required child/parent. Explicit pins supplied by the caller or
    asset_id/pinned_asset_id requirements are retained. Pair diagnostics remain
    available even when pins prevent pruning. Decisions are local to this call;
    an optional invocation-owned pair_memo reuses only validated geometry work.
    """
    start=time.monotonic();lookup={e['entity_id']:e for e in entities}
    allowed={eid:list(range(len(rows))) for eid,rows in candidates_by_entity.items()}
    pinned=set(pinned_entity_ids)
    degrees={eid:0 for eid in lookup}
    for entity in entities:
        pid=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
        if pid in lookup:
            degrees[pid]+=1;degrees[entity['entity_id']]+=1
    for e in entities:
        req=e.get('requirements') or {}
        if e.get('pinned') or req.get('asset_id') or req.get('pinned_asset_id'):
            pinned.add(e['entity_id'])
    result=dict(schema=SCHEMA,pairs=[],relations=[],allowed_candidate_indices_by_entity=allowed)
    for child_entity in entities:
        cid=child_entity['entity_id'];pid=child_entity.get('supported_by_entity_id') or child_entity.get('support_entity_id')
        if pid not in lookup:continue
        parents=candidates_by_entity.get(pid,[]);children=candidates_by_entity.get(cid,[])
        viable_parent=set();viable_child=set();entries=[]
        for pi,parent in enumerate(parents):
            for ci,child in enumerate(children):
                entry=check_supported_pair(lookup[pid],parent,child_entity,child,native_module_root=native_module_root,
                    pair_memo=pair_memo)
                entry.update(parent_candidate_index=pi,child_candidate_index=ci)
                entries.append(entry)
                if entry['status']!='incompatible':viable_parent.add(pi);viable_child.add(ci)
        result['pairs'].extend(entries)
        relation=dict(parent_entity_id=pid,child_entity_id=cid,status='checked')
        if not viable_parent or not viable_child:
            relation['status']='needs_alternatives'
        else:
            for eid,viable in ((pid,viable_parent),(cid,viable_child)):
                # Pairwise witnesses do not prove one common assignment for
                # several supported relations. Keep shared graph endpoints for
                # the authoritative native joint search instead of independently
                # pruning the only partner needed by a different child.
                if eid not in pinned and degrees.get(eid,0)<=1:
                    reduced=[i for i in allowed[eid] if i in viable]
                    # Multiple required children must not silently erase a parent.
                    if reduced:allowed[eid]=reduced
                    else:relation['status']='needs_alternatives'
        result['relations'].append(relation)
    result['allowed_asset_ids_by_entity']={eid:list(dict.fromkeys(candidates_by_entity[eid][i]['asset_id'] for i in indices))
                                         for eid,indices in allowed.items()}
    result['elapsed_s']=round(time.monotonic()-start,6)
    return result
