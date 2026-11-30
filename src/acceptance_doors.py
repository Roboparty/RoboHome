"""Consume source-bound door degradation decisions and native saved reread."""
from __future__ import annotations
import importlib.util
from pathlib import Path

def _helper():
    path=Path(__file__).resolve().parent/'engine/source/scripts/internal/scene_generation/real_assets/door_leaf_fallback.py'
    spec=importlib.util.spec_from_file_location('_acceptance_door_leaf_fallback',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def door_degradation_evidence(manifest,shell,structure,helper=None):
    plan=manifest['floor_plan'];m=manifest.get('door_leaf_fallback');s=shell.get('door_leaf_fallback')
    reread=structure.get('door_leaf_fallback_readback')
    if m is None and s is None:
        if reread is not None and (reread.get('passed') is not True or reread.get('degraded') is not False or reread.get('omitted_doors')!=[]):
            raise ValueError('door_saved_reread_without_matching_receipt')
        return dict(passed=True,legacy_no_degradation_receipt=True,all_original_doors_installed=True,
            original_door_count=len(plan.get('doors',[])),door_degradations=[],lost_capabilities=[])
    if m is None or s is None:raise ValueError('door_fallback_missing_on_one_artifact')
    h=helper or _helper()
    retained=h.retained_doors(plan,m);h.retained_doors(plan,s)
    if h.decision_identity(m)!=h.decision_identity(s):
        raise ValueError('shell_and_manifest_door_decisions_differ')
    if not isinstance(reread,dict):raise ValueError('door_fallback_saved_reread_missing')
    retained_ids=[d['door_id'] for d in retained]
    omissions=m['omitted_doors'];actual=reread.get('omitted_doors')
    if (reread.get('passed') is not True or reread.get('degraded')!=bool(omissions)
        or reread.get('original_door_count')!=len(plan['doors'])
        or reread.get('retained_door_ids')!=retained_ids
        or reread.get('receipt_sha256')!=h.signature(m)
        or not isinstance(actual,list)
        or sorted(r['door_id'] for r in actual)!=sorted(r['door_id'] for r in omissions)):
        raise ValueError('door_saved_reread_not_bound_to_decision')
    for row in actual:
        opening=row.get('opening_readback') or {}
        if (row.get('passed') is not True or row.get('remaining_components')!=[]
            or opening.get('passed') is not True
            or not any(x.get('has_wall_jambs') is True for x in opening.get('depth_slices',[]))):
            raise ValueError('door_saved_reread_remaining_hardware_or_unverified_opening')
    rows=[{k:r[k] for k in ('door_id','reason','disposition','room_ids','lost_capabilities')} for r in omissions]
    return dict(passed=True,legacy_no_degradation_receipt=False,original_door_count=len(plan['doors']),
        retained_door_ids=retained_ids,all_original_doors_installed=not omissions,
        door_degradations=rows,lost_capabilities=sorted({x for r in rows for x in r['lost_capabilities']}),
        receipt_sha256=h.signature(m))
