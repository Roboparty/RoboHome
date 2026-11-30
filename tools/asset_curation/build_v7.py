import curation_paths as paths
import sqlite3,json,os,shutil,time,hashlib,collections as C
R=paths.R; W=paths.W; L=paths.L
SRC=L+"/full_matrix_reviewed_compatibility_v6.sqlite3"; DST=L+"/full_matrix_reviewed_compatibility_v7.sqlite3"
if os.path.exists(DST): os.chmod(DST,0o644); os.remove(DST)
shutil.copy(SRC,DST); os.chmod(DST,0o644); db=sqlite3.connect(DST)
ld=lambda p:json.load(open(p))
cat1=ld(W+"/out/category_proposals.json"); cat2=ld(W+"/out/category_proposals_names.json"); ui=ld(W+"/out/urdf_inherit.json")
dm1=ld(paths.A+"/dims_remeasured.json"); dm2=ld(W+"/out/dims_remeasured2.json")
add=C.defaultdict(dict); st=C.Counter()
for p in cat2["proposals"]: add[p["asset_id"]]["category_proposal"]=dict(status="inferred",proposed=p["proposed_category"],basis=p["basis"],purity=p["purity"],support=p["support"],holdout_accuracy=cat2["per_source"][p["source"]]["holdout_accuracy"]); st["cat_name"]+=1
for p in ui["categories"]: add[p["asset_id"]]["category_proposal"]=dict(status="inferred",proposed=p["proposed_category"],basis=p["basis"],agreement=p["agreement"]); st["cat_urdf"]+=1
for p in cat1["proposals"]: add[p["asset_id"]].setdefault("category_proposal",dict(status="inferred",proposed=p["proposed_category"],basis=p["basis"],purity=p["purity"],holdout_accuracy=round(cat1["holdout"]["correct"]/max(cat1["holdout"]["coverage"],1),3))); st["cat_synset"]+=1
for a,r in [(x,y) for x,y in db.execute("select asset_id,record_json from assets where asset_id like 'hssd:objects/%'")]:
    pass
# semantic-conflict hssd assets: synset suggestion as review hint
import csv
B=paths.B
rows={r["id"]:r for r in csv.DictReader(open(B+"/semantics/objects.csv"))}
known=C.defaultdict(C.Counter)
for a,c,rj in db.execute("select asset_id,normalized_category,record_json from assets where asset_id like 'hssd:objects/%'"):
    r=rows.get(a.split("/")[-1]); 
    if r and r["wnsynsetkey"] and c!="unknown" and (json.loads(rj).get("annotation_status") or {}).get("semantic")=="inferred": known[r["wnsynsetkey"]][c]+=1
for a,c,rj in db.execute("select asset_id,normalized_category,record_json from assets where asset_id like 'hssd:objects/%'").fetchall():
    if (json.loads(rj).get("annotation_status") or {}).get("semantic")!="conflict": continue
    r=rows.get(a.split("/")[-1]); k=known.get(r["wnsynsetkey"]) if r else None
    if k and k.most_common(1)[0][1]/sum(k.values())>=.9 and sum(k.values())>=2:
        add[a]["category_review_hint"]=dict(status="inferred",registered=c,synset_suggests=k.most_common(1)[0][0],synset=r["wnsynsetkey"],basis="hssd_wordnet_synset_majority"); st["cat_conflict_hint"]+=1
for o in dm1+dm2:
    if "ext_xyz_m" in o: add[o["asset_id"]]["dimensions_remeasured"]=dict(status="measured",ext_xyz_m=o["ext_xyz_m"],how=o["how"],declared_up=o.get("declared_up"),frame_note="extents in file frame axes (X,Y,Z); NOT mapped to canonical; molmospaces file frame is Y-up"); st["dims_measured"]+=1
for o in ui["dims"]: add[o["asset_id"]].setdefault("dimensions_remeasured",dict(status="inherited",ext_xyz_m=o["ext_xyz_m"],how=o["how"])); st["dims_inherited"]+=1
rows_=[]
for a,f in add.items():
    r=db.execute("select record_json from annotations where asset_id=?",(a,)).fetchone()
    if not r: st["missing_asset"]+=1; continue
    rec=json.loads(r[0]); sa=rec.setdefault("supplemental_annotations",{"schema":"rhg.supplemental_annotations.v1","fields":{}}); sa["fields"].update(f)
    rows_.append((json.dumps(rec,ensure_ascii=False,separators=(",",":")),a))
db.executemany("update annotations set record_json=? where asset_id=?",rows_); db.executemany("update assets set record_json=? where asset_id=?",rows_)
db.execute("insert or replace into audit_meta_v3 values('v7_note','v7 = v6 + category proposals (name token / synset / urdf geometry match), dimension re-measurements, urdf-inherited dims, all inside supplemental_annotations (inferred/measured-in-file-frame). Main category, dimensions_m, annotation_status unchanged.')")
db.commit(); db.execute("ANALYZE"); db.commit(); print("rows rewritten",len(rows_),dict(st),"integrity",db.execute("pragma integrity_check").fetchone()[0]); db.close(); os.chmod(DST,0o444)
print("sha256",hashlib.sha256(open(DST,"rb").read()).hexdigest()[:16])
