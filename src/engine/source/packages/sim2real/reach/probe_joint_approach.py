"""Screen joint bridges into backward-continued native descent branches."""
import argparse
import gzip
import json
from pathlib import Path
import numpy as np
from .preflight import NativeReachPreflight,sha256
from .screen_endpoint_envelope import root_pose
from .mesh_clearance import ArmClearance
from ..native.joint_motion import joint_path


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('sdk-root','urdf','backward','forward','meshes','out'): p.add_argument('--'+key,type=Path,required=True)
    args=p.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    native=NativeReachPreflight.from_sdk(args.urdf,args.sdk_root)
    with gzip.open(args.meshes,'rt') as stream: clear=ArmClearance(native.robot,args.urdf,json.load(stream))
    forward=json.loads(args.forward.read_text())['runs'];results=[]
    for row in json.loads(args.backward.read_text())['runs']:
        if not row['passed']: continue
        source=next(r for r in forward if r['candidate']==row['candidate'])
        raised=[r for r in source['observations'] if r['phase']=='raise_hand'][-1]
        start=np.asarray(raised['q']);end=np.asarray(row['observations'][-1]['q'])
        root=root_pose(row['candidate']['approach_pose']);model=native.robot.pinocchio_wrapper.model
        observations=[]
        for alpha in np.linspace(0,1,41):
            q=joint_path(start,end,float(alpha),model.lowerPositionLimit,model.upperPositionLimit)
            collision=clear.screen(q,root)
            observations.append(dict(alpha=float(alpha),q=q.tolist(),clearance=collision,
                wrist_world_matrix=(root@native.robot.frame_placement(native.frame).homogeneous).tolist()))
            if not collision['passed']: break
        passed=all(r['clearance']['passed'] for r in observations) and len(observations)==41
        results.append(dict(candidate=row['candidate'],pregrasp_offset_world_m=row['pregrasp_offset_world_m'],
            passed=passed,bridge=observations,descent=list(reversed(row['observations']))))
        args.out.write_text(json.dumps(dict(scope='nominal_joint_branch_bridge_not_execution',
            backward_sha256=sha256(args.backward),forward_sha256=sha256(args.forward),runs=results),indent=2)+'\n')
        print(json.dumps(dict(base=row['candidate']['approach_pose'],offset=row['pregrasp_offset_world_m'],
            passed=passed,last=observations[-1]['clearance'])),flush=True)


if __name__=='__main__': main()
