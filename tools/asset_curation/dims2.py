import curation_paths as paths
import sys,json,os,math,sqlite3,collections as C
paths.add_usd_site()
import numpy as np
from multiprocessing import Pool
from pxr import Usd,UsdGeom
R=paths.R; W=paths.W; A=paths.A
prev=json.load(open(A+"/dims_remeasured.json")); todo=[o["asset_id"] for o in prev if o.get("err")=="nonpositive"]
db=sqlite3.connect("file:"+paths.L+"/full_matrix_reviewed_compatibility_v6.sqlite3?mode=ro",uri=True)
info={a:(s.lower(),json.loads(rj)) for a,s,rj in db.execute("select asset_id,source,record_json from assets") if a in set(todo)}
def work(aid):
    s,r=info[aid]; p=r.get("canonical_path")
    try:
        st=Usd.Stage.Open(p); mpu=UsdGeom.GetStageMetersPerUnit(st) or 1.0; up=UsdGeom.GetStageUpAxis(st)
        pts=[]; cache=UsdGeom.XformCache(Usd.TimeCode.Default())
        for prim in st.Traverse(Usd.TraverseInstanceProxies()):
            if prim.IsA(UsdGeom.Mesh):
                P=UsdGeom.Mesh(prim).GetPointsAttr().Get()
                if P is None or len(P)==0: continue
                M=cache.GetLocalToWorldTransform(prim); A_=np.array(M).T
                a=np.array(P,dtype=float); pts.append(a@A_[:3,:3].T+A_[:3,3])
        if not pts: return dict(asset_id=aid,err="no_mesh_points",source=s)
        Pn=np.concatenate(pts); ext=((Pn.max(0)-Pn.min(0))*mpu).tolist()
        if not all(math.isfinite(x) and x>1e-6 for x in ext): return dict(asset_id=aid,err="degenerate",source=s)
        return dict(asset_id=aid,source=s,ext_xyz_m=[round(x,4) for x in ext],declared_up=up,how="usd_mesh_points_instance_proxies",old=r.get("dimensions_m"))
    except Exception as e: return dict(asset_id=aid,err=str(e)[:60],source=s)
if __name__=="__main__":
    with Pool(16) as p: out=p.map(work,todo,chunksize=8)
    ok=[o for o in out if "ext_xyz_m" in o]; print("zero-extent assets",len(todo),"fixed",len(ok),dict(C.Counter(o.get("err") for o in out if "err" in o)),dict(C.Counter(o["source"] for o in ok)))
    json.dump(out,open(W+"/out/dims_remeasured2.json","w"))
