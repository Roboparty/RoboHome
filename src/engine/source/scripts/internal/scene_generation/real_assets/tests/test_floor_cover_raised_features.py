"""Layout must not stand feet on a cover that saved-geometry validation rejects."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import floor_cover_layout
import support_regions


def quad(x0, y0, x1, y1, z):
    a, b, c, d = [x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]
    return [[a, b, c], [a, c, d]]


def scene(spike):
    triangles = quad(-1, -.5, 1, .5, .0003)
    if spike:
        triangles.append([[.9, -.05, .0003], [.95, .05, .0003], [.95, 0, .0156]])
    rug = dict(entity_id='rug', asset_id='rug-source', role='rug', room_id='room',
               center_xy_m=[0, 0], yaw_deg=0, base_z_m=0., dimensions_m=[2, 1, .016],
               _surface_feedback=dict(identity={'asset_id': 'rug-source'}, evidence_sha256=repr(triangles),
                                      evidence_path='measured-fixture', triangles_xyz_m=triangles,
                                      upward_planes=[dict(height_m=.0003, area_m2=2.)]))
    feet = [[x, y, 0.] for x in (-.3, .3) for y in (-.2, .2)]
    sofa = dict(entity_id='sofa', asset_id='sofa-source', role='sofa', room_id='room',
                center_xy_m=[.2, 0], yaw_deg=0, base_z_m=0., dimensions_m=[.8, .5, .8],
                source_support_geometry=dict(bottom_vertices_xyz_m=feet))
    return {'rug': rug, 'sofa': sofa}, dict(wall_height_m=3.)


class RaisedFloorCoverTests(unittest.TestCase):
    def setUp(self):
        support_regions._REGIONS.clear()
        floor_cover_layout._BODY_PROJECTIONS.clear()

    def test_thin_cover_still_carries_feet_on_the_common_floor(self):
        assigned, plan = scene(spike=False)
        poses, failure = floor_cover_layout.resolve(assigned, 'room', plan)
        self.assertIsNotNone(poses, failure)
        evidence = poses['sofa']['floor_cover_contact_evidence']
        self.assertEqual([e['floor_cover_entity_id'] for e in evidence], ['rug'])
        self.assertEqual(poses['sofa']['base_z_m'], 0.)

    def test_cover_with_raised_features_cannot_carry_feet(self):
        assigned, plan = scene(spike=True)
        poses, failure = floor_cover_layout.resolve(assigned, 'room', plan)
        self.assertIsNone(poses)
        self.assertEqual(failure['reason'], 'floor_cover_raised_features_under_feet')
        self.assertAlmostEqual(failure['cover_max_height_m'], .0156)


if __name__ == '__main__':
    unittest.main(verbosity=2)
