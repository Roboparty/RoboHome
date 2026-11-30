"""Derive the USD torso-body to URDF torso-frame mapping from joint anchors."""
import hashlib
import xml.etree.ElementTree as ET
import numpy as np
from ..reach.grasp_geometry import pose_errors


def body_to_model_from_anchors(usd_anchors,urdf_anchors):
    if len(usd_anchors)!=2 or len(urdf_anchors)!=2:
        raise ValueError('A bilateral shoulder anchor pair is required')
    mappings=[]
    for usd,urdf in zip(usd_anchors,urdf_anchors):
        if not pose_errors(usd,usd)['passed'] or not pose_errors(urdf,urdf)['passed']:
            raise ValueError('Anchor must be a rigid transform')
        mappings.append(np.asarray(usd)@np.linalg.inv(urdf))
    if not np.allclose(mappings[0],mappings[1],atol=1e-6,rtol=0):
        raise ValueError('Bilateral torso frame derivations disagree')
    return mappings[0]


def source_torso_frame(usd_path,urdf_path):
    from pxr import Usd,UsdPhysics
    from scipy.spatial.transform import Rotation
    stage=Usd.Stage.Open(str(usd_path))
    if stage is None: raise ValueError('Missing robot USD')
    urdf=ET.parse(urdf_path).getroot()
    usd_anchors=[];urdf_anchors=[];records=[]
    def local_joint_pose(joint,index):
        matrix=np.eye(4)
        matrix[:3,3]=getattr(joint,'GetLocalPos'+str(index)+'Attr')().Get()
        quat=getattr(joint,'GetLocalRot'+str(index)+'Attr')().Get()
        matrix[:3,:3]=Rotation.from_quat([*quat.GetImaginary(),quat.GetReal()]).as_matrix()
        return matrix
    for side in ('left','right'):
        name=side+'_shoulder_pitch_joint';child=side+'_shoulder_pitch_link'
        matches=[prim for prim in stage.Traverse() if prim.GetName()==name and prim.IsA(UsdPhysics.RevoluteJoint)]
        elements=urdf.findall("./joint[@name='"+name+"']")
        if len(matches)!=1 or len(elements)!=1: raise ValueError('Missing unique shoulder joint')
        joint=UsdPhysics.RevoluteJoint(matches[0]);element=elements[0]
        body0=joint.GetBody0Rel().GetTargets();body1=joint.GetBody1Rel().GetTargets()
        if (len(body0)!=1 or len(body1)!=1 or body0[0].name!='torso_link' or body1[0].name!=child
                or element.find('parent').get('link')!='torso_link' or element.find('child').get('link')!=child):
            raise ValueError('Shoulder joint body frame identity mismatch')
        local0,local1=local_joint_pose(joint,0),local_joint_pose(joint,1)
        origin=element.find('origin');native=np.eye(4)
        native[:3,3]=[float(v) for v in origin.get('xyz','0 0 0').split()]
        native[:3,:3]=Rotation.from_euler('xyz',[float(v) for v in origin.get('rpy','0 0 0').split()]).as_matrix()
        axis=np.asarray([float(v) for v in element.find('axis').get('xyz').split()])
        usd_axis=local1[:3,:3]@np.eye(3)[:,{'X':0,'Y':1,'Z':2}[str(joint.GetAxisAttr().Get())]]
        if not np.allclose(usd_axis,axis,atol=1e-6,rtol=0): raise ValueError('Shoulder axis mismatch')
        authored=local0@np.linalg.inv(local1)
        usd_anchors.append(authored);urdf_anchors.append(native)
        records.append(dict(joint=name,usd_prim_path=str(matches[0].GetPath()),
            usd_parent_to_child_zero=authored.tolist(),urdf_parent_to_child_zero=native.tolist()))
    mapping=body_to_model_from_anchors(usd_anchors,urdf_anchors)
    protocol=dict(method='bilateral_shoulder_joint_zero_pose_anchor_identity',
        measured_body='torso_link',model_frame='torso_link',body_to_model_matrix=mapping.tolist(),
        robot_usd_sha256=hashlib.sha256(usd_path.read_bytes()).hexdigest(),
        robot_urdf_sha256=hashlib.sha256(urdf_path.read_bytes()).hexdigest(),anchors=records)
    return mapping,protocol


def source_body_frame_mappings(usd_path,urdf_path,body_names):
    """Match source body frames through zero-angle joint anchors, including fixed joints."""
    import pinocchio as pin
    from pxr import Usd,UsdPhysics
    from scipy.spatial.transform import Rotation
    stage=Usd.Stage.Open(str(usd_path));urdf=ET.parse(urdf_path).getroot()
    model=pin.buildModelFromUrdf(str(urdf_path));data=model.createData()
    pin.forwardKinematics(model,data,pin.neutral(model));pin.updateFramePlacements(model,data)
    graph=[]
    for prim in stage.Traverse():
        if not prim.IsA(UsdPhysics.Joint): continue
        joint=UsdPhysics.Joint(prim)
        parents=joint.GetBody0Rel().GetTargets();children=joint.GetBody1Rel().GetTargets()
        if not parents or not children: continue
        if len(parents)!=1 or len(children)!=1: raise ValueError('Ambiguous native joint bodies')
        local=[]
        for index in (0,1):
            matrix=np.eye(4);matrix[:3,3]=getattr(joint,'GetLocalPos'+str(index)+'Attr')().Get()
            quat=getattr(joint,'GetLocalRot'+str(index)+'Attr')().Get()
            matrix[:3,:3]=Rotation.from_quat([*quat.GetImaginary(),quat.GetReal()]).as_matrix()
            local.append(matrix)
        graph.append(dict(name=prim.GetName(),parent=parents[0].name,child=children[0].name,
            matrix=local[0]@np.linalg.inv(local[1]),child_joint=local[1],prim=prim))
    zero={'pelvis':np.eye(4)};pending=list(graph)
    while pending:
        ready=[edge for edge in pending if edge['parent'] in zero]
        if not ready: raise ValueError('Disconnected native body joint graph')
        for edge in ready:
            value=zero[edge['parent']]@edge['matrix']
            if edge['child'] in zero and not np.allclose(zero[edge['child']],value,atol=1e-6,rtol=0):
                raise ValueError('Inconsistent native body joint graph')
            zero[edge['child']]=value;pending.remove(edge)
    mappings={}
    for name in body_names:
        frame=model.getFrameId(name)
        if name not in zero or frame>=model.nframes: raise ValueError('Unmatched source body frame: '+name)
        mappings[name]=np.linalg.inv(zero[name])@data.oMf[frame].homogeneous
        if not pose_errors(mappings[name],mappings[name])['passed']: raise ValueError('Invalid source body mapping')
    for edge in graph:
        if edge['child'] not in mappings or not edge['prim'].IsA(UsdPhysics.RevoluteJoint): continue
        elements=urdf.findall("./joint[@name='"+edge['name']+"']")
        if len(elements)!=1: raise ValueError('Unmatched native revolute joint')
        element=elements[0]
        if element.find('child').get('link')!=edge['child']: raise ValueError('Native joint child mismatch')
        axis=np.asarray([float(v) for v in element.find('axis').get('xyz').split()])
        native_axis=edge['child_joint'][:3,:3]@np.eye(3)[:,{'X':0,'Y':1,'Z':2}[
            str(UsdPhysics.RevoluteJoint(edge['prim']).GetAxisAttr().Get())]]
        if not np.allclose(native_axis,mappings[edge['child']][:3,:3]@axis,atol=1e-6,rtol=0):
            raise ValueError('Mapped native joint axis mismatch: '+edge['name'])
    torso,_=source_torso_frame(usd_path,urdf_path)
    if 'torso_link' in mappings and not np.allclose(mappings['torso_link'],torso,atol=1e-6,rtol=0):
        raise ValueError('Root-chain and bilateral torso mappings disagree')
    return mappings
