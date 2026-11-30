import curation_paths as paths
import json,sqlite3,re,random,collections as C
R=paths.R; W=paths.W
db=sqlite3.connect("file:"+paths.L+"/full_matrix_reviewed_compatibility_v6.sqlite3?mode=ro",uri=True)
def token(aid):
    base=aid.split("/")[-1].split("::")[-1] if "::" not in aid else aid.split("::")[0].split(":")[-1]
    base=re.sub(r"^thor_","",base.split(":")[-1]).lower()
    t=re.split(r"[_\-\s\.]+",base)
    t=[x for x in t if x and not x.isdigit()]
    return re.sub(r"\d+","",t[0]) if t else None
src={};cat={};st={}
for aid,c,s,rj in db.execute("select asset_id,normalized_category,source,record_json from assets where asset_kind='OBJECT'"):
    src[aid]=s.lower(); cat[aid]=c; st[aid]=(json.loads(rj).get("annotation_status") or {}).get("semantic")
res={}; props=[]
for s in sorted(set(src.values())):
    ids=[a for a in src if src[a]==s]
    known=[a for a in ids if cat[a]!="unknown" and st[a]=="inferred" and token(a)]
    unk=[a for a in ids if cat[a]=="unknown"]
    if not unk: continue
    # hssd: hashed names carry no token; skip here (handled by synset / urdf inheritance)
    toks=C.Counter(token(a) for a in known)
    if s=="hssd" or len(known)<30: res[s]=dict(unknown=len(unk),note="no usable name token (hash ids) or too few known"); continue
    ks=sorted(known); random.Random(5).shuffle(ks); cut=len(ks)*8//10
    def learn(items):
        m=C.defaultdict(C.Counter)
        for a in items: m[token(a)][cat[a]]+=1
        return {t:(c.most_common(1)[0][0],c.most_common(1)[0][1]/sum(c.values()),sum(c.values())) for t,c in m.items()}
    mp=learn(ks[:cut]); cov=ok=0
    for a in ks[cut:]:
        m=mp.get(token(a))
        if m and m[1]>=.9 and m[2]>=3: cov+=1; ok+=(m[0]==cat[a])
    full=learn(ks); lab=0
    for a in unk:
        m=full.get(token(a))
        if m and m[1]>=.9 and m[2]>=3: props.append(dict(asset_id=a,proposed_category=m[0],token=token(a),purity=round(m[1],3),support=m[2],basis="asset_name_token_to_category_majority_within_source",source=s)); lab+=1
    res[s]=dict(unknown=len(unk),labelled=lab,holdout_coverage="%d/%d"%(cov,len(ks)-cut),holdout_accuracy=round(ok/max(cov,1),3))
for s,v in res.items(): print(s,v)
print("total proposals",len(props),dict(C.Counter(p["source"] for p in props)))
print("sample",[(p["asset_id"][-32:],p["proposed_category"]) for p in props[:5]])
json.dump(dict(per_source=res,proposals=props),open(W+"/out/category_proposals_names.json","w"))
