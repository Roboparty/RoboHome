"""SDK task adapter using the installed Pink self-collision barrier."""
import numpy as np


class BarrierBodySolver:
    def __init__(self,inner,usd,side='left'):
        import pinocchio as pin
        import pink
        from pink.barriers import SelfCollisionBarrier
        from ..native.self_geometry import SelfGeometry
        from ..native.torso_frame import source_body_frame_mappings
        self.inner=inner
        model=inner.configuration.model
        guard=SelfGeometry(usd,list(dict.fromkeys(frame.name for frame in model.frames)),side)
        body_frames=source_body_frame_mappings(usd,usd.parent/'wbc_robot_model/g1_29dof_with_hand.urdf',
            list(dict.fromkeys(shape['name'] for shape in guard.shapes)))
        geometry=pin.GeometryModel()
        for shape in guard.shapes:
            frame_id=model.getFrameId(shape['name']);frame=model.frames[frame_id]
            local=np.linalg.inv(body_frames[shape['name']])@shape['local']
            placement=frame.placement*pin.SE3(local[:3,:3],local[:3,3])
            geometry.addGeometryObject(pin.GeometryObject(shape['path'],frame.parentJoint,frame_id,
                placement,shape['shape']))
        pairs=[(i,j) for i,j in guard.pairs if '_hand_' not in guard.shapes[i]['name']]
        for i,j in pairs: geometry.addCollisionPair(pin.CollisionPair(i,j))
        inner.configuration=pink.Configuration(model,inner.configuration.data,inner.configuration.q,
            collision_model=geometry,collision_data=pin.GeometryData(geometry))
        self.barrier=SelfCollisionBarrier(n_collision_pairs=min(4,len(pairs)),d_min=.02,gain=1.,safe_displacement_gain=0.)
        self.profile=dict(engine='installed_pink.SelfCollisionBarrier',minimum_distance_m=.02,
            solver_dt_s=inner.dt,amplify_factor=inner.amplify_factor,
            safe_displacement_gain=0.,barrier_gain=1.,
            selected_nearest_pairs=min(4,len(pairs)),pair_count=len(pairs),
            scope='selected_elbow_wrist_vs_nonadjacent_body_authored_hulls',
            authored_body_mapping_scope='source_zero_ancestor_configuration_with_native_joint_axes_checked',
            body_to_model_frame_matrices={name:value.tolist() for name,value in body_frames.items()},
            robot_usd_sha256=guard.protocol['robot_usd_sha256'])
        if inner.amplify_factor!=1.: raise ValueError('Barrier requires unamplified native IK update')

    def __getattr__(self,name): return getattr(self.inner,name)

    def __call__(self,target_pose):
        import pinocchio as pin
        import pink
        inner=self.inner
        for name,pose in target_pose.items():
            if name in inner.tasks: inner.tasks[name].set_target(pin.SE3(pose[:3,:3],pose[:3,3]))
        for _ in range(inner.num_step_per_frame):
            velocity=pink.solve_ik(inner.configuration,inner.tasks.values(),dt=inner.dt,
                solver='osqp',barriers=[self.barrier])
            q=inner.robot.clip_configuration(inner.configuration.q+velocity*inner.dt*inner.amplify_factor)
            if not np.isfinite(q).all(): raise ValueError('Nonfinite collision-constrained IK command')
            inner.configuration.update(q)
            inner.robot.cache_forward_kinematics(inner.configuration.q)
        return inner.configuration.q.copy()


def add_self_barrier(solver,usd,side='left'):
    solver.body_ik_solver=BarrierBodySolver(solver.body_ik_solver,usd,side)
    return solver
