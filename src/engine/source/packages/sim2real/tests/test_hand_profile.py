import unittest
import numpy as np
from types import SimpleNamespace
from packages.sim2real.reach.solver_profile import hand_targets,with_hand_targets,validate_plan_profile,closed_joint_targets


class HandProfileTests(unittest.TestCase):
    def test_named_selected_hand_profile_and_unmodified_arm(self):
        names=['left_'+str(i) for i in range(7)]+['right_'+str(i) for i in range(7)]+['arm']
        model=SimpleNamespace(joint_to_dof_index={n:i for i,n in enumerate(names)},
            supplemental_info=SimpleNamespace(left_hand_actuated_joints=names[:7],right_hand_actuated_joints=names[7:14]))
        source=np.arange(15,dtype=float)
        result=with_hand_targets(model,source,'left',True)
        np.testing.assert_allclose(result[:7],[0,.97,.82,-.6,-1.2,-.6,-1.2])
        np.testing.assert_array_equal(result[7:14],np.zeros(7))
        self.assertEqual(result[-1],source[-1])
        np.testing.assert_array_equal(source,np.arange(15))
        np.testing.assert_allclose(hand_targets('right',True),-np.asarray([0,.97,.82,-.6,-1.2,-.6,-1.2]))

    def test_stale_plan_profile_rejected(self):
        with self.assertRaisesRegex(ValueError,'profile'):
            validate_plan_profile({'carry_wrist_xyz_m':[.20,.20,.35]})

    def test_named_plan_profile_and_named_mutation(self):
        plan={'carry_wrist_xyz_m':[.19,.20,.35],'carry_wrist_yaw_deg':-60.,
              'left_hand_closed_targets_rad':[0,.97,.82,-.6,-1.2,-.6,-1.2],
              'closed_joint_targets_rad':closed_joint_targets()}
        validate_plan_profile(plan)
        plan['closed_joint_targets_rad']['left_hand_thumb_1_joint']=.7
        with self.assertRaisesRegex(ValueError,'profile'): validate_plan_profile(plan)


if __name__=='__main__': unittest.main()
