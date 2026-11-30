import curation_paths as paths
import sys,json,sqlite3,collections as C
W=paths.W; RA=paths.S+"/engine/source/scripts/internal/scene_generation/real_assets"
sys.path[:0]=[RA,paths.S+"/engine/supervisor_site"]
import style_attribute_consumer as sac, source_attribute_consumer as src, annotation_retrieval as ar
db=sqlite3.connect("file:"+paths.L+"/full_matrix_reviewed_compatibility_v9.sqlite3?mode=ro",uri=True)
rs=sac.load_attribute_releases(W+"/release_9/attribute_releases.json")
kinds=C.Counter(); bad=C.Counter(); mism=C.Counter(); n=0; cand_none=0; pose=C.Counter()
for rel in rs.releases:
    rel.verify_files=True
    for rid,row in rel.rows.items():
        ff=row["attributes"].get("functional_front") or {}; v=ff.get("value")
        k=(v or {}).get("evidence_kind") if isinstance(v,dict) else None
        meth=(ff.get("provenance") or {}).get("method")
        if k not in("articulation_kinematic_transfer","authored_source_front") and meth!="vlm_multiview_choice_v2": continue
        kind=k or "vlm_visual"; n+=1
        try:
            s=rel.field(row,"identity","source",sac.ACCEPTED_GEOMETRY); r=rel.field(row,"identity","runtime",sac.ACCEPTED_GEOMETRY); t=rel.field(row,"identity","canonical_transform",sac.ACCEPTED_GEOMETRY)
            f,ax=src.qualified_front_value(rel,row,s,r,t); kinds[(kind,ax)]+=1
        except Exception as e: bad[(kind,str(e)[:70])]+=1; continue
        rec=json.loads(db.execute("select record_json from annotations where asset_id=?",(row["asset_id"],)).fetchone()[0])
        cand=ar.build_candidate(rec)
        if cand["canonical_front_axis"]!=ax: mism[(kind,str(cand["canonical_front_axis"]),ax)]+=1
        if cand["canonical_transform"]!=t["matrix_row_major"]: pose["transform_mismatch_db_vs_release"]+=1
print("records with new evidence kinds:",n)
print("accepted by the LIVE consumer:",{f"{k[0]}:{k[1]}":v for k,v in kinds.items()})
print("REJECTED:",dict(bad)); print("main-table axis != release axis:",dict(mism) or 0); print("transform db vs release:",dict(pose) or "all equal")
