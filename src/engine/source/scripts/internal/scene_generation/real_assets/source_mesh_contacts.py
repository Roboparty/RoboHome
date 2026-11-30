"""Native triangle narrow phase for planning; saved Blender meshes remain the gate."""
import math
import numpy as np

_MESHES={}
_PAIRS={}


def triangle_points(a,b):
    na=np.cross(a[1]-a[0],a[2]-a[0]);nb=np.cross(b[1]-b[0],b[2]-b[0])
    la,lb=np.linalg.norm(na),np.linalg.norm(nb)
    if la<=1e-12 or lb<=1e-12:return []
    ua,ub=na/la,nb/lb
    da=(b-a[0])@ua;db=(a-b[0])@ub
    if min(da)>1e-6 or max(da)<-1e-6 or min(db)>1e-6 or max(db)<-1e-6:return []
    if np.linalg.norm(np.cross(ua,ub))<1e-5 and max(abs(da))<1e-6:
        axis=int(np.argmax(abs(na)));axes=[i for i in range(3) if i!=axis]
        def cross(p,q,r):return (q[axes[0]]-p[axes[0]])*(r[axes[1]]-p[axes[1]])-(q[axes[1]]-p[axes[1]])*(r[axes[0]]-p[axes[0]])
        sign=1 if cross(*b)>=0 else -1;poly=list(a)
        for start,end in zip(b,np.roll(b,-1,axis=0)):
            clipped=[]
            for p,q in zip(poly,poly[1:]+poly[:1]):
                dp,dq=sign*cross(start,end,p),sign*cross(start,end,q)
                if dp>=-1e-9:clipped.append(p)
                if (dp>=0)!=(dq>=0) and abs(dp-dq)>1e-12:clipped.append(p+(q-p)*(dp/(dp-dq)))
            poly=clipped
            if not poly:break
        return poly
    points=[]
    for first,second in ((a,b),(b,a)):
        v0,v1,v2=second;edge1=v1-v0;edge2=v2-v0
        for p,q in zip(first,np.roll(first,-1,axis=0)):
            delta=q-p;length=np.linalg.norm(delta)
            if length<1e-10:continue
            h=np.cross(delta,edge2);det=float(edge1@h)
            if abs(det)<1e-14:continue
            inverse=1/det;s=p-v0;u=inverse*float(s@h)
            if u<-1e-7 or u>1+1e-7:continue
            cross=np.cross(s,edge1);v=inverse*float(delta@cross)
            if v<-1e-7 or u+v>1+1e-7:continue
            t=inverse*float(edge2@cross)
            if t*length*length>=-1e-8 and abs(t)*length<=length+1e-6:points.append(p+t*delta)
    return points


def mesh(row):
    key=(row['evidence_sha256'],row.get('record_id',str(row['identity'])))
    if key not in _MESHES:
        import shapely
        from shapely.strtree import STRtree
        triangles=np.asarray(row['triangles_xyz_m'],dtype=float)
        lo=triangles.min(axis=1);hi=triangles.max(axis=1)
        boxes=shapely.box(lo[:,0],lo[:,1],hi[:,0],hi[:,1])
        _MESHES[key]=(triangles,lo,hi,STRtree(boxes))
    return key,_MESHES[key]


def forbidden_contact(rug_row,body_row,xy_transform,relative_z,contact_top):
    import shapely
    rk,(rug,rlo,rhi,tree)=mesh(rug_row);bk,(body,blo,bhi,_)=mesh(body_row)
    key=(rk,bk,tuple(round(v,10) for v in xy_transform),round(relative_z,10),
         None if contact_top is None else round(contact_top,10))
    if key in _PAIRS:return _PAIRS[key]
    maximum=float(rhi[:,2].max())
    active=(blo[:,2]+relative_z<=maximum+1e-6)
    if contact_top is not None:active &= bhi[:,2]+relative_z>contact_top
    ids=np.flatnonzero(active)
    if not len(ids):_PAIRS[key]=None;return None
    native=body[ids];world=native.copy();a,b,c,d,tx,ty=xy_transform
    world[:,:,0]=a*native[:,:,0]+b*native[:,:,1]+tx
    world[:,:,1]=c*native[:,:,0]+d*native[:,:,1]+ty
    world[:,:,2]+=relative_z
    lo=world.min(axis=1);hi=world.max(axis=1)
    pairs=tree.query(shapely.box(lo[:,0],lo[:,1],hi[:,0],hi[:,1]))
    if pairs.size:
        bi,ri=pairs
        lower=np.maximum(lo[bi,2],rlo[ri,2]);upper=np.minimum(hi[bi,2],rhi[ri,2])
        valid=lower<=upper+1e-6
        if contact_top is not None:valid &= upper>contact_top
        for i,j in zip(bi[valid],ri[valid]):
            points=triangle_points(world[i],rug[j])
            bad=[p for p in points if contact_top is None or p[2]>contact_top]
            if bad:
                result={'body_triangle_index':int(ids[i]),'rug_triangle_index':int(j),
                    'point_rug_native_m':[float(v) for v in bad[0]]}
                _PAIRS[key]=result;return result
    _PAIRS[key]=None
    return None
