import unittest
import copy
import json
from engine.tests import test_room_floor_cover_certificates as fixtures
from engine.tests.test_room_geometry_evidence import sha


class MeasuredCoverConsumerTests(unittest.TestCase):
    setUp=fixtures.RoomFloorCoverCertificatesTests.setUp
    seal=fixtures.RoomFloorCoverCertificatesTests.seal
    evaluate=fixtures.RoomFloorCoverCertificatesTests.evaluate
    conflicts=fixtures.RoomFloorCoverCertificatesTests.conflicts

    def measured_certificate(self, thickness=.002):
        guard=8*(2.**-23)*.005
        self.cert.update(measured_cover_thickness_m=thickness, policy_ceiling_m=.005,
                         float32_export_arithmetic_guard_m=guard,
                         permitted_band_m=[0.,min(thickness,.005+guard)])
        self.seal()

    def test_room_accepts_band_measured_from_two_millimetre_cover(self):
        self.measured_certificate()
        self.assertTrue(self.evaluate()['passed'],self.evaluate())

    def test_room_rejects_forged_export_guard(self):
        self.measured_certificate()
        self.cert['float32_export_arithmetic_guard_m']=.0001
        self.seal()
        self.assertTrue(self.conflicts())

    def test_room_rejects_thickness_different_from_bound_saved_readback(self):
        self.measured_certificate()
        self.cert['measured_cover_thickness_m']=.003
        self.seal()
        self.assertTrue(self.conflicts())

    def test_room_accepts_only_verified_float32_boundary_band(self):
        thickness=.0050000036
        f=self.fixture
        cover=f.manifest['entities'][0]
        cover['world_bbox_m'][1][2]=thickness
        cover['dimensions_m'][2]=thickness
        f.evidence['entity_readbacks']['cover']['world_bbox_m'][1][2]=thickness
        f.evidence['entity_readbacks']['cover']['dimensions_m'][2]=thickness
        f.manifest_path.write_text(json.dumps(f.manifest))
        f.evidence['input_sha256'][str(f.manifest_path)]=sha(f.manifest_path)
        f.evidence['manifest_sha256']=sha(f.manifest_path)
        f.evidence['manifest_fingerprint']=fixtures.room._fingerprint(f.manifest)
        self.cert['manifest_fingerprint']=f.evidence['manifest_fingerprint']
        self.measured_certificate(thickness)
        self.assertFalse(self.conflicts())
