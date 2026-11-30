import curation_paths as paths
import csv,json,sqlite3,random,collections as C
B=paths.B
R=paths.R; W=paths.W
rows={r["id"]:r for r in csv.DictReader(open(B+"/semantics/objects.csv"))}
db=sqlite3.connect("file:"+paths.L+"/full_matrix_reviewed_compatibility_v6.sqlite3?mode=ro",uri=True)
known={};unk=[];conf=[]
for aid,cat,rj in db.execute("select asset_id,normalized_category,record_json from assets where asset_id like 'hssd:objects/%'"):
    t=aid.split("/")[-1]; r=rows.get(t)
    st=(json.loads(rj).get("annotation_status") or {}).get("semantic")
    if not r or not r["wnsynsetkey"]: 
        if cat=="unknown": unk.append((aid,None))
        continue
    if cat!="unknown" and st=="inferred": known[aid]=(r["wnsynsetkey"],cat)
    elif cat=="unknown": unk.append((aid,r["wnsynsetkey"]))
    elif st=="conflict": conf.append((aid,r["wnsynsetkey"],cat))
print("known (inferred) with synset",len(known),"| unknown category",len(unk),"(no synset:",sum(1 for _,s in unk if s is None),") | conflict",len(conf))
def build(items):
    m=C.defaultdict(C.Counter)
    for a,(s,c) in items: m[s][c]+=1
    return {s:(c.most_common(1)[0][0],c.most_common(1)[0][1]/sum(c.values()),sum(c.values())) for s,c in m.items()}
ks=sorted(known); random.Random(3).shuffle(ks); cut=len(ks)*8//10
tr={a:known[a] for a in ks[:cut]}; te=[(a,known[a]) for a in ks[cut:]]
mp=build(tr.items()); cover=ok=0
for a,(s,c) in te:
    if s in mp and mp[s][1]>=.9 and mp[s][2]>=2: cover+=1; ok+=(mp[s][0]==c)
print("HOLDOUT: coverage %d/%d (%.0f%%), accuracy where applied %.3f"%(cover,len(te),100*cover/len(te),ok/max(cover,1)))
full=build(known.items())
out=[];c=C.Counter()
for a,s in unk:
    if s and s in full and full[s][1]>=.9 and full[s][2]>=2: out.append(dict(asset_id=a,proposed_category=full[s][0],synset=s,purity=round(full[s][1],3),support=full[s][2],basis="hssd_wordnet_synset_to_category_majority")); c["labelled"]+=1
    else: c["left_unknown"]+=1
print("unknown category -> labelled",dict(c))
print("proposed category mix",C.Counter(o["proposed_category"] for o in out).most_common(10))
cf=C.Counter()
for a,s,cat in conf:
    if s in full and full[s][1]>=.9: cf["synset_agrees_with_registered" if full[s][0]==cat else "synset_disagrees"]+=1
print("semantic-conflict assets:",dict(cf))
json.dump(dict(proposals=out,holdout=dict(coverage=cover,n=len(te),correct=ok)),open(W+"/out/category_proposals.json","w"))
