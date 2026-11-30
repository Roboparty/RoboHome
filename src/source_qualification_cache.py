"""Shared, byte-verified native source geometry evidence; never scene exclusions.

The native qualifier owns identity construction and fresh dependency verification.
Only measured source representations may persist. A negative means this exact
representation failed this policy, never that the asset is globally defective.
"""
from pathlib import Path
import hashlib
import json

MEASURED_FAILURES = frozenset({
    'repeated_vertex_degenerate_triangles', 'exact_zero_area_triangles',
    'open_boundary_edges', 'nonmanifold_edge_incidence', 'inconsistent_edge_winding',
    'solid_backend_rejected', 'nonpositive_solid_volume', 'solid_union_rejected',
})


def reusable_result(result):
    if not isinstance(result, dict) or not result.get('qualification_key'):
        return False
    if result.get('representation') not in {'source_meshes', 'source_frame_nodes'}:
        return False
    measurement = result.get('measurement')
    if not isinstance(measurement, dict) or type(measurement.get('triangle_count')) is not int or measurement['triangle_count'] <= 0:
        return False
    if result.get('eligible') is True:
        return result.get('status') == 'qualified' and result.get('reason') == 'closed_solid_geometry'
    return (result.get('eligible') is False
            and result.get('reason') == 'unqualified_collision_representation'
            and result.get('geometry_reason') in MEASURED_FAILURES
            and result.get('asset_defect_established') is False
            and type(measurement.get('mesh_count')) is int and measurement['mesh_count'] > 0)


def _proof_digest(result):
    return hashlib.sha256(json.dumps({key:value for key,value in result.items()
        if key != '_shared_result_sha256'},sort_keys=True,separators=(',',':'),
        allow_nan=False).encode()).hexdigest()


def make_qualifier(native, cache_dir, *, lookup_only=False):
    """Use native key/envelope validation and atomic writer with stricter admission."""
    class SharedQualifier(native.CollisionQualifier):
        def _cached(self, key, identity):
            value = super()._cached(key, identity)
            if (value is not None and reusable_result(value)
                    and value.get('_shared_result_sha256') == _proof_digest(value)):
                return value
            if lookup_only:
                raise native._Reject('shared_source_qualification_cache_miss')
            return None

        def _save(self, key, result):
            if reusable_result(result):
                result=dict(result)
                result['_shared_result_sha256']=_proof_digest(result)
                super()._save(key, result)
    return SharedQualifier(cache_dir)


def native_cache_dir(runtime, fallback):
    root = runtime.get('artifact_cache_root')
    return Path(root).resolve() / 'source_qualification' / 'native' if root else Path(fallback)


def precheck_candidates(runtime, candidates, output_dir):
    """Return exact measured negatives only; unresolved sources fall through.

    Read-only resolver must select the same release variant as activation and
    verify completed prepared metadata. Discovery rows are never proof inputs.
    """
    if not runtime.get('artifact_cache_root'):
        return {}
    from native_collision_filter import filter_source_solids
    catalog={str(index):candidate for index,candidate in enumerate(candidates)}
    result=filter_source_solids(runtime,catalog,list(catalog),output_dir,
                               lookup_only=True,resolve_prepared=True)
    return {int(key): value for key, value in result.get('records', {}).items()
            if value.get('eligible') is False and reusable_result(value)}
