"""Reject stale or incomplete structural collision mappings in saved exports."""
import copy
import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(os.environ.get('WHOLEHOUSE_TEST_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('candidate_geometry', ROOT/'geometry_validation.py')
geometry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(geometry)


class CollisionPartitionTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {'entities': [{'entity_id': 'bed'}]}
        self.identity = dict(schema='rhg.source-frame-identity.v1', representation='source_frame_nodes',
            asset_id='asset', asset_sha256='a'*64, runtime_sha256='b'*64,
            frame_mapping_entry_sha256='c'*64, frame_node_indices=[0],
            node_index_by_graph_name={'frame': 0}, all_source_mesh_node_indices=[0, 1],
            qualification_key='d'*64)
        self.payload = dict(meshes=[
            dict(name='bed_frame', entity_id='bed', source_node_index=0, collision_role='structural'),
            dict(name='duvet', entity_id='bed', source_node_index=1, collision_role='visual_only')],
            collision_representations={'bed': dict(self.identity,
                structural_mesh_names=['bed_frame'], visual_mesh_names=['duvet'])})

    def partition(self, resolver=None):
        return geometry.collision_mesh_partitions(self.manifest, self.payload,
            resolver=resolver or (lambda row: copy.deepcopy(self.identity)))

    def test_verified_structural_partition_retains_all_exported_meshes(self):
        self.assertEqual(self.partition(), {'bed': {'bed_frame'}})
        self.assertEqual(len(self.payload['meshes']), 2)

    def test_missing_identity_or_mesh_fails_closed(self):
        for key in ('collision_representations',):
            saved = self.payload.pop(key)
            with self.assertRaises(ValueError): self.partition()
            self.payload[key] = saved
        self.payload['meshes'].pop()
        with self.assertRaises(ValueError): self.partition()

    def test_unmapped_entity_cannot_drop_a_visual_mesh(self):
        with self.assertRaises(ValueError): self.partition(lambda row: None)
        self.payload.pop('collision_representations')
        for mesh in self.payload['meshes']:
            mesh.pop('collision_role')
            mesh.pop('source_node_index')
        self.assertEqual(self.partition(lambda row: None), {'bed': {'bed_frame', 'duvet'}})

    def test_stale_identity_rejected(self):
        proof = self.payload['collision_representations']['bed']
        for key in self.identity:
            before = proof[key]
            proof[key] = None
            with self.subTest(key=key), self.assertRaises(ValueError): self.partition()
            proof[key] = before

    def test_wrong_role_wrong_index_or_overlapping_partition_rejected(self):
        for key, value in (('collision_role', 'structural'), ('source_node_index', 0)):
            before = self.payload['meshes'][1][key]
            self.payload['meshes'][1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError): self.partition()
            self.payload['meshes'][1][key] = before
        self.payload['collision_representations']['bed']['structural_mesh_names'].append('duvet')
        with self.assertRaises(ValueError): self.partition()

    def test_unknown_entity_or_extra_mesh_rejected(self):
        self.payload['collision_representations']['ghost'] = self.identity
        with self.assertRaises(ValueError): self.partition()
        self.payload['collision_representations'].pop('ghost')
        self.payload['meshes'].append(dict(self.payload['meshes'][0], name='extra'))
        with self.assertRaises(ValueError): self.partition()
        self.payload['collision_representations']['bed']['structural_mesh_names'].append('extra')
        with self.assertRaises(ValueError): self.partition()


if __name__ == '__main__': unittest.main()
