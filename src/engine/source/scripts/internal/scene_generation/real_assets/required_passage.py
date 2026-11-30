"""Required 0.35 m passage, reusing the unchanged native saved-geometry audit."""
import copy
import importlib.util
from pathlib import Path
import time
from shapely.geometry import box
from shapely.ops import unary_union

def _native():
    path=Path(__file__).resolve().parents[6]/'passability.py'
    spec=importlib.util.spec_from_file_location('_native_required_passability',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def failed(result):
    return (not result['entrance_ok'] or bool(result['unreachable_doors'])
            or bool(result['unreachable_rooms']))

def severity(result):
    return (int(not result['entrance_ok']),len(result['unreachable_rooms']),
            len(result['unreachable_doors']))

class RequiredPassage:
    def __init__(self,plan,shell,bounds):
        self.plan=plan;self.shell=shell;self.bounds=bounds
        self.native=_native();self.cache={};self._free_cache={};self._box_cache={}
        self.calls=0;self.hits=0;self.elapsed=0.
        self.enabled=bool(shell and shell.get('floor_mesh_bounds') and shell.get('wall_mesh_bounds')
                          and any(len(d.get('room_ids',[]))==1 for d in plan.get('doors',[])))
        self._precomputed=(self.native.precompute_plan(self.plan)
                           if self.enabled and hasattr(self.native,'precompute_plan') else None)
        self.space=self.native.free_space(plan,[],None,shell) if self.enabled else None
        if self.enabled:
            self._free_cache[()]=self.space
        self.baseline=(self.native.analyse_space(plan,self.space,precomputed=self._precomputed)
                       if self.enabled else None)

    def report(self):
        return dict(enabled=self.enabled,body_radius_m=self.native.BODY_RADIUS_M,
                    body_diameter_m=2*self.native.BODY_RADIUS_M,
                    method='existing_passability_analyse_space_on_measured_shell',
                    partial_scope='stable_ground_bodies_only; all walking-height bodies checked at room completion',
                    empty_shell=self.baseline,calls=self.calls,cache_hits=self.hits,
                    elapsed_s=round(self.elapsed,6),
                    disabled_reason=None if self.enabled else 'measured_shell_or_exterior_entrance_unavailable',
                    saved_scene_acceptance_still_required=True)

    def structure_error(self):
        if not self.enabled or not failed(self.baseline):return None
        return dict(reason='required_home_passage_structure_blocked',
                    cause='empty_measured_shell_unreachable',entity_ids=[],blocker_entity_ids=[],
                    body_radius_m=self.native.BODY_RADIUS_M,empty_shell=self.baseline,
                    unreachable_rooms=self.baseline['unreachable_rooms'],
                    unreachable_doors=self.baseline['unreachable_doors'],
                    furniture_removal_can_fix=False)

    def _rows(self,poses,complete):
        rows=[]
        for e in poses.values():
            if e.get('role') in self.native.NOT_OBSTACLES:continue
            base=float(e.get('base_z_m',0) or 0);height=float(e['dimensions_m'][2])
            if base>=self.native.WALK_BAND_M[1] or base+height<=self.native.WALK_BAND_M[0]:continue
            # Supported/high bodies can change classification after parent/rug
            # elevation; defer them to exact room completion rather than pruning.
            if not complete and (base>.05 or height<=.10 or
                e.get('supported_by_entity_id') or e.get('support_entity_id')):continue
            rows.append((e['entity_id'],tuple(self.bounds(e))))
        return tuple(sorted(rows))

    def _box(self,b):
        poly=self._box_cache.get(b)
        if poly is None:
            if len(self._box_cache)>=4096:self._box_cache.clear()
            poly=box(*b)
            self._box_cache[b]=poly
        return poly

    def _free_space_for(self,rows):
        rows=tuple(rows)
        free=self._free_cache.get(rows)
        if free is not None:return free
        if not rows:return self.space
        # Incremental difference when a single obstacle was added to a cached parent state.
        if len(rows)<=40:
            for i in range(len(rows)):
                parent_rows=rows[:i]+rows[i+1:]
                parent_free=self._free_cache.get(parent_rows)
                if parent_free is not None:
                    free=parent_free.difference(self._box(rows[i][1]))
                    break
        if free is None:
            polygons=[self._box(b) for _,b in rows]
            free=self.space.difference(unary_union(polygons))
        if len(self._free_cache)>=2048:
            self._free_cache.clear()
            self._free_cache[()]=self.space
        self._free_cache[rows]=free
        return free

    def _analyse(self,rows):
        free=self._free_space_for(rows)
        if self._precomputed is not None:
            return self.native.analyse_space(self.plan,free,precomputed=self._precomputed)
        return self.native.analyse_space(self.plan,free)

    def errors(self,poses,complete=False,room_id=None):
        if not self.enabled:return []
        structural=self.structure_error()
        if structural:return [structural]
        started=time.monotonic();self.calls+=1
        rows=self._rows(poses,complete)
        if rows in self.cache:
            self.hits+=1;result=self.cache[rows]
        else:
            body=self._analyse(rows);result=[]
            if failed(body):
                blockers=[]
                for eid,b in rows:
                    trial=self._analyse([r for r in rows if r[0]!=eid])
                    if severity(trial)<severity(body):blockers.append(eid)
                basis='single_body_removal_improves_native_reachability'
                if not blockers:
                    core=list(rows)
                    for row in rows:
                        trial=[r for r in core if r!=row]
                        if failed(self._analyse(trial)):core=trial
                    blockers=[eid for eid,b in core]
                    basis='irreducible_subset_still_blocks_empty_measured_shell'
                result=[dict(reason='required_home_passage_blocked',
                    cause='furniture_blocks_previously_connected_measured_shell',
                    global_blockers=blockers,blocker_basis=basis,
                    body_radius_m=self.native.BODY_RADIUS_M,entrance_ok=body['entrance_ok'],
                    unreachable_rooms=body['unreachable_rooms'],
                    unreachable_doors=body['unreachable_doors'],
                    reachable_room_fraction=body['reachable_room_fraction'],
                    empty_shell_connected=True)]
            if len(self.cache)>=2048:self.cache.clear()
            self.cache[rows]=result
        self.elapsed+=time.monotonic()-started
        output=copy.deepcopy(result)
        for error in output:
            all_ids=error.pop('global_blockers')
            local=[eid for eid in all_ids if room_id is None or poses[eid]['room_id']==room_id]
            error.update(entity_ids=local,blocker_entity_ids=local,
                         cross_room_blockers=[eid for eid in all_ids if eid not in local])
            if not local:
                error.update(reason='required_home_passage_fixed_context_blocked',
                             local_recovery_allowed=False,
                             cause='only_other_room_assignments_block_required_passage')
        return output
