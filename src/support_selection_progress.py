"""Finite, scene-local support pair progress; never source-level rejection."""
import copy
import json
from pathlib import Path


def ranked_assignment(by_need, rules, retained, catalog, excluded, excluded_by_need, blocked, admitted_components=None, *, candidate_check=None, candidate_order=None, candidate_window=None):
    """Search constrained endpoints; optional preferences only reorder their domains."""
    endpoints=sorted({eid for p,_,c,_ in blocked for eid in (p,c)})
    domains={};indexed_hits={}
    for eid in endpoints:
        rule=rules.get(eid,{})
        allowed={rule['asset_id']} if rule.get('asset_id') else set(rule.get('candidate_asset_ids',[])) or None
        refs={rule['record_id']} if rule.get('record_id') else set(rule.get('candidate_record_ids',[]))
        if refs:
            assets={catalog[r]['asset_id'] for r in refs if r in catalog}
            allowed=assets if allowed is None else allowed & assets
        if eid in retained:
            assets={retained[eid]['asset_id']}
            allowed=assets if allowed is None else allowed & assets
        rows=list(by_need[eid].get('ranked_assets',by_need[eid].get('hits',[])))
        indexed_hits[eid]={r['asset_id']:r for r in rows}
        # Only exact refs already authenticated and admitted in this scene;
        # current binding and certificate qualification still run afterward.
        if allowed is not None:
            rows.extend(dict(asset_id=catalog[ref]['asset_id'])
                for ref in (admitted_components or {}).get(eid,[]) if ref in catalog)
        domains[eid]=list(dict.fromkeys(r['asset_id'] for r in rows if r['asset_id'] not in excluded|excluded_by_need[eid]
            and (allowed is None or r['asset_id'] in allowed)))
    selected={}
    def search(index):
        if index==len(endpoints):return dict(selected)
        eid=endpoints[index]
        ordered=domains[eid]
        def stages():
            remaining=[indexed_hits[eid].get(aid,dict(asset_id=aid)) for aid in ordered]
            while remaining:
                head,tail=(candidate_window(eid,remaining,candidate_check,selected)
                           if candidate_window is not None and candidate_check is not None else (remaining,[]))
                if candidate_order is not None:head=candidate_order(eid,head,selected)
                for hit in head:yield hit['asset_id']
                if len(tail)==len(remaining):return
                remaining=tail
        for aid in stages():
            selected[eid]=aid
            if not any(selected.get(p)==pa and selected.get(c)==ca for p,pa,c,ca in blocked):
                # Reject immutable source metadata before committing a pair;
                # authenticated nonindexed components keep their native path.
                hit=indexed_hits[eid].get(aid)
                if candidate_check is not None and hit is not None and candidate_check(eid,hit):
                    continue
                found=search(index+1)
                if found is not None:return found
        selected.pop(eid,None)
        return None
    return search(0)


def attach_pool_support_geometry(runtime, candidates):
    """Attach the measured source_support_geometry the native child would load.

    The controller catalogue keeps only candidate_json; the native prepared pool
    loader adds support_json['source_support_geometry'] to each row (supplement
    rows take precedence over the main pool). Read those same verified,
    read-only pool rows so the pair precheck sees the child's bottom contact.
    Returns the number of candidates that received geometry.
    """
    import sqlite3
    wanted={c.get('pool_candidate_key') for rows in candidates.values() for c in rows
            if c.get('pool_candidate_key') and not c.get('source_support_geometry')}
    found={}
    for key in ('supplemental_prepared_pool','prepared_asset_pool'):
        path=runtime.get(key)
        missing=sorted(wanted-set(found))
        if not path or not missing or not Path(path).is_file():
            continue
        with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True) as db:
            for record in missing:
                row=db.execute('SELECT support_json FROM candidates WHERE candidate_key=?',(record,)).fetchone()
                if not row:
                    continue
                support=json.loads(row[0])
                if support.get('passed') and support.get('source_support_geometry'):
                    found[record]=support['source_support_geometry']
    attached=0
    for rows in candidates.values():
        for c in rows:
            geometry=found.get(c.get('pool_candidate_key'))
            if geometry is not None and not c.get('source_support_geometry'):
                c['source_support_geometry']=copy.deepcopy(geometry)
                if geometry.get('visual_footprint_polygon_xy_m'):
                    c['source_visual_footprint_polygon_xy_m']=copy.deepcopy(geometry['visual_footprint_polygon_xy_m'])
                attached+=1
    return attached


def measured_pair_blocks(runtime, request, catalog, *, pair_memo=None):
    """Consume native hash-checked surface evidence after layout cache closure."""
    from furnishing_support_precheck import _native,precheck_supported_pairs
    candidates={r['entity_id']:[copy.deepcopy(catalog[k]) for k in r.get('candidate_record_ids',[])] for r in request['furniture']}
    try:
        attach_pool_support_geometry(runtime,candidates)
        from native_asset_activation import _source_root
        native_root=_source_root(runtime)/'scripts/internal/scene_generation/real_assets'
        with _native(native_root) as (_,surfaces,_):
            refs=copy.deepcopy(request.get('support_surface_feedback',[]))
            if runtime.get('prepared_support_surfaces'):
                index=json.loads(Path(runtime['prepared_support_surfaces']).read_text())
                if index['schema']!='rhg.prepared_support_surfaces.v1':raise ValueError('invalid_surface_index')
                for ref in index['sources']:
                    if ref not in refs:refs.append(ref)
            records=surfaces.load(dict(support_surface_feedback=refs))
            for rule in request['furniture']:
                eid=rule['entity_id']
                candidates[eid]=[surfaces.attach(dict(c,pool_candidate_key=key),records)
                    for key,c in zip(rule.get('candidate_record_ids',[]),candidates[eid])]
    except Exception as error:
        return [],dict(status='unknown',reason='native_surface_evidence_unavailable',detail=str(error))
    report=precheck_supported_pairs(request['entities'],candidates,native_module_root=native_root,pair_memo=pair_memo)
    grouped={}
    for pair in report['pairs']:
        key=(pair['parent_entity_id'],pair['parent_asset_id'],pair['child_entity_id'],pair['child_asset_id'])
        grouped.setdefault(key,[]).append(pair['status'])
    blocked=[key for key,statuses in grouped.items() if statuses and all(s=='incompatible' for s in statuses)]
    return blocked,report
