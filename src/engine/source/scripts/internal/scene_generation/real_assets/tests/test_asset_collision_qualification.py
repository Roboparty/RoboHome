import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import trimesh

from asset_collision_qualification import CollisionQualifier, select_collision_candidates


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CollisionQualificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gate = CollisionQualifier(self.root / 'cache')

    def candidate(self, name='box', mesh=None):
        path = self.root / (name + '.glb')
        (mesh if mesh is not None else trimesh.creation.box()).export(path)
        return dict(asset_id=name, pool_candidate_key=name, canonical_path=str(path),
                    runtime_path=str(path), asset_sha256=digest(path), runtime_sha256=digest(path),
                    canonical_transform=np.eye(4).reshape(-1).tolist(),
                    source_dependency_sha256={str(path): digest(path)})

    def evidence(self, candidate, *, fidelity=True):
        mesh = trimesh.creation.box()
        payload = self.root / 'colliders.json'
        payload.write_text(json.dumps({'meshes': [dict(name='collider', vertices=mesh.vertices.tolist(),
                                                      triangles=mesh.faces.tolist())]}))
        identity = {k: candidate[k] for k in ('asset_sha256', 'runtime_sha256',
                                             'source_dependency_sha256', 'canonical_transform')}
        report = self.root / 'fidelity.json'
        report.write_text(json.dumps(dict(identity, schema='rhg.native_collision_fidelity.v1',
            passed=fidelity, coverage_complete=True, openings_preserved=True,
            mesh_payload_sha256=digest(payload),
            collider_bindings=[dict(mesh_name='collider', source_prim='/Asset/Collider', body_id='/Asset')])) )
        certificate = self.root / 'certificate.json'
        certificate.write_text(json.dumps(dict(identity, schema='rhg.asset_collision_evidence.v1',
            representation='authored_native_collider', meshes={'path': str(payload), 'sha256': digest(payload)},
            fidelity_report={'path': str(report), 'sha256': digest(report)})))
        return {candidate['pool_candidate_key']: {'path': str(certificate), 'sha256': digest(certificate)}}

    def test_closed_box_qualified_and_open_box_rejected(self):
        self.assertTrue(self.gate.qualify(self.candidate())['eligible'])
        box = trimesh.creation.box()
        box.update_faces(np.arange(len(box.faces)-1))
        result = self.gate.qualify(self.candidate('open', box))
        self.assertFalse(result['eligible'])
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'unqualified_collision_representation')
        self.assertEqual(result['geometry_reason'], 'open_boundary_edges')
        self.assertIs(result['asset_defect_established'], False)
        self.assertEqual(result['next_action'], 'next_asset')

    def test_exact_material_partition_can_qualify_without_filling(self):
        box = trimesh.creation.box()
        scene = trimesh.Scene()
        for i, faces in enumerate(np.array_split(box.faces, 2)):
            scene.add_geometry(trimesh.Trimesh(box.vertices, faces, process=False), node_name=str(i))
        result = self.gate.qualify(self.candidate('split', scene))
        self.assertTrue(result['eligible'])
        self.assertEqual(result['measurement']['method'], 'exact_position_surface_join')

    def test_one_open_part_cannot_hide_behind_closed_box(self):
        scene = trimesh.Scene(trimesh.creation.box())
        sheet = trimesh.Trimesh([[3, 0, 0], [4, 0, 0], [3, 1, 0]], [[0, 1, 2]], process=False)
        scene.add_geometry(sheet)
        self.assertFalse(self.gate.qualify(self.candidate('mixed', scene))['eligible'])

    def test_invalid_indices_and_degenerate_faces_do_not_reach_backend(self):
        from asset_collision_qualification import qualify_meshes
        for triangles in ([[0, 1, 5]], [[0, 0, 1]], [[0, 1, 2]]):
            result = qualify_meshes([dict(name='bad', vertices=[[0,0,0],[1,0,0],[2,0,0]],
                                         triangles=triangles)])
            self.assertFalse(result['eligible'])

    def test_inverted_and_duplicate_surfaces_rejected(self):
        from asset_collision_qualification import qualify_meshes
        box = trimesh.creation.box()
        box.invert()
        result = qualify_meshes([dict(vertices=box.vertices.tolist(), triangles=box.faces.tolist())])
        self.assertFalse(result['eligible'])
        box = trimesh.creation.box()
        result = qualify_meshes([dict(vertices=box.vertices.tolist(),
            triangles=np.concatenate([box.faces, box.faces[:1]]).tolist())])
        self.assertFalse(result['eligible'])

    def test_changed_bytes_rejected_even_with_prior_positive_cache(self):
        candidate = self.candidate()
        self.assertTrue(self.gate.qualify(candidate)['eligible'])
        path = Path(candidate['runtime_path'])
        # Size changes make the stat-bound memo invalidation deterministic even
        # when two writes share a filesystem timestamp tick.
        path.write_bytes(path.read_bytes() + b'\0')
        result = self.gate.qualify(candidate)
        self.assertFalse(result['eligible'])
        self.assertEqual(result['reason'], 'source_hash_mismatch')

    def test_runtime_and_dependency_bytes_are_pinned(self):
        candidate = self.candidate()
        extra = self.root / 'dependency.bin'; extra.write_bytes(b'original')
        candidate['source_dependency_sha256'][str(extra)] = digest(extra)
        self.assertTrue(self.gate.qualify(candidate)['eligible'])
        extra.write_bytes(b'changed')
        self.assertEqual(self.gate.qualify(candidate)['reason'], 'source_hash_mismatch')
        candidate = self.candidate('other')
        candidate['runtime_sha256'] = '0' * 64
        self.assertFalse(self.gate.qualify(candidate)['eligible'])

    def test_content_cache_reused_across_instances_but_not_transform(self):
        candidate = self.candidate()
        first = self.gate.qualify(candidate)
        gate = CollisionQualifier(self.root / 'cache')
        with patch('asset_collision_qualification.qualify_meshes', side_effect=AssertionError('cache missed')):
            second = gate.qualify(candidate)
        self.assertTrue(second['cache_hit'])
        self.assertEqual(first['qualification_key'], second['qualification_key'])
        candidate['canonical_transform'][12] = 1
        third = gate.qualify(candidate)
        self.assertNotEqual(first['qualification_key'], third['qualification_key'])

    def test_native_collider_cannot_qualify_open_render_without_actual_delivery(self):
        mesh = trimesh.creation.box(); mesh.update_faces(np.arange(10))
        candidate = self.candidate('open', mesh)
        refs = self.evidence(candidate)
        gate = CollisionQualifier(self.root / 'native_cache', evidence_index=refs)
        result = gate.qualify(candidate)
        self.assertFalse(result['eligible'])
        self.assertEqual(result['reason'], 'native_collider_delivery_unverified')
        Path(refs['open']['path']).write_text('{}')
        self.assertFalse(gate.qualify(candidate)['eligible'])

    def test_native_evidence_is_never_an_unused_alternate_success_path(self):
        candidate = self.candidate()
        refs = self.evidence(candidate, fidelity=False)
        gate = CollisionQualifier(self.root / 'bad_cache', evidence_index=refs)
        self.assertFalse(gate.qualify(candidate)['eligible'])
        refs = self.evidence(candidate)
        gate = CollisionQualifier(self.root / 'good_cache', evidence_index=refs)
        self.assertFalse(gate.qualify(candidate)['eligible'])
        (self.root / 'colliders.json').write_text('{}')
        self.assertFalse(gate.qualify(candidate)['eligible'])

    def test_native_certificate_must_cover_all_meshes_and_match_frame(self):
        candidate = self.candidate()
        refs = self.evidence(candidate)
        report = self.root / 'fidelity.json'
        data = json.loads(report.read_text()); data['collider_bindings'] = []; report.write_text(json.dumps(data))
        cert = Path(refs['box']['path']); data = json.loads(cert.read_text())
        data['fidelity_report']['sha256'] = digest(report); cert.write_text(json.dumps(data)); refs['box']['sha256'] = digest(cert)
        self.assertFalse(CollisionQualifier(self.root / 'cache2', refs).qualify(candidate)['eligible'])
        refs = self.evidence(candidate)
        candidate['canonical_transform'][0] = 2
        self.assertFalse(CollisionQualifier(self.root / 'cache3', refs).qualify(candidate)['eligible'])

    def test_unsupported_native_source_is_unknown_never_pass(self):
        candidate = self.candidate()
        path = self.root / 'native.usda'; path.write_text('#usda 1.0\n')
        candidate.update(canonical_path=str(path), runtime_path=str(path), asset_sha256=digest(path),
                         runtime_sha256=digest(path), source_dependency_sha256={str(path): digest(path)})
        result = self.gate.qualify(candidate)
        self.assertFalse(result['eligible'])
        self.assertEqual(result['status'], 'unknown')

    def test_fallback_and_explicit_domain_exhaustion(self):
        mesh = trimesh.creation.box(); mesh.update_faces(np.arange(10))
        bad, good = self.candidate('bad', mesh), self.candidate('good')
        result = select_collision_candidates([('bad', bad), ('good', good)], self.gate)
        self.assertEqual([key for key, _ in result['admitted']], ['good'])
        self.assertEqual(result['status'], 'qualified')
        result = select_collision_candidates([('bad', bad)], self.gate)
        self.assertEqual(result['status'], 'domain_exhausted')
        self.assertFalse(result['admitted'])

    def test_candidate_budget_is_not_reported_as_exhaustion(self):
        mesh = trimesh.creation.box(); mesh.update_faces(np.arange(10))
        result = select_collision_candidates([('bad', self.candidate('bad', mesh)),
            ('good', self.candidate('good'))], self.gate, max_checks=1)
        self.assertEqual(result['status'], 'budget_exhausted')
        self.assertEqual(result['unchecked_count'], 1)
        self.assertFalse(result['admitted'])

    def test_mesh_and_cache_budgets_are_bounded(self):
        candidate = self.candidate()
        limited = CollisionQualifier(self.root / 'limited', max_triangles=1)
        self.assertFalse(limited.qualify(candidate)['eligible'])
        gate = CollisionQualifier(self.root / 'bounded', max_cache_entries=2)
        for i in range(4):
            c = self.candidate(str(i)); c['canonical_transform'][12] = i
            gate.qualify(c)
        self.assertLessEqual(len(list((self.root / 'bounded').glob('*.json'))), 2)

    def test_repeated_entity_hashes_reused_and_selected_sources_can_be_fresh(self):
        candidate = self.candidate()
        import asset_collision_qualification as module
        with patch.object(module, '_sha', wraps=module._sha) as measured:
            self.assertTrue(self.gate.qualify(candidate)['eligible'])
            self.assertEqual(measured.call_count, 1)
            self.assertTrue(self.gate.qualify(dict(candidate, entity_id='other'))['eligible'])
            self.assertEqual(measured.call_count, 1)
            self.assertTrue(self.gate.qualify(candidate, fresh_source_verification=True)['eligible'])
            self.assertEqual(measured.call_count, 2)

    def test_source_wrapper_cannot_accept_alternate_representation(self):
        from asset_collision_qualification import qualify_source_candidate
        candidate = self.candidate()
        result = qualify_source_candidate(candidate, self.gate)
        self.assertTrue(result['eligible'])
        self.assertEqual(result['representation'], 'source_meshes')
        with patch.object(self.gate, 'qualify', return_value=dict(result, representation='native_collider')):
            self.assertFalse(qualify_source_candidate(candidate, self.gate)['eligible'])

    def test_missing_backend_fails_closed_at_admission(self):
        import asset_collision_qualification as module
        with patch.object(module.importlib.metadata, 'version', side_effect=module.importlib.metadata.PackageNotFoundError):
            gate = CollisionQualifier(self.root / 'missing_backend')
        result = gate.qualify(self.candidate())
        self.assertFalse(result['eligible'])
        self.assertEqual(result['reason'], 'collision_backend_unavailable')

    def test_production_selector_hook_rejects_open_candidate_and_keeps_backup(self):
        from eligible_candidate_request import select_domain
        mesh = trimesh.creation.box(extents=[2,1.2,.02]); mesh.update_faces(np.arange(10))
        bad = self.candidate('a_open', mesh)
        good = self.candidate('b_closed', trimesh.creation.box(extents=[2,1.2,.02]))
        for c in (bad, good):
            c.update(category='rug', normalized_category='rug', dimensions_m=[2,1.2,.02],
                catalog_roles=['rug'], canonical_front_axis='+Y', units='m', up_axis='Z',
                source_geometry_probe_key='synthetic_probe', probe_implementation_sha256='synthetic_importer',
                prepared_source_frame_contract=dict(canonical_front_axis='+Y',units='m',up_axis='Z'),
                provisional_geometry_dimensions=False)
        entity = dict(entity_id='rug', role='rug', layout_slot_id='rug')
        rule = dict(entity_id='rug', candidate_asset_ids=['a_open'])
        admitted, rejected = select_domain(entity, rule, {}, {'a_open':bad,'b_closed':good},
                                            [entity], {}, qualifier=self.gate)
        self.assertEqual([key for key,_ in admitted], ['b_closed'])
        self.assertEqual([r['record_id'] for r in rejected], ['a_open'])
        self.assertEqual(rejected[0]['collision_qualification']['geometry_reason'], 'open_boundary_edges')
        self.assertEqual(admitted[0][1]['collision_qualification']['representation'], 'source_meshes')
        # A hard record pin must not be expanded into an unrequested replacement.
        admitted, rejected = select_domain(entity, dict(rule,record_id='a_open'), {},
            {'a_open':bad,'b_closed':good}, [entity], {}, qualifier=self.gate)
        self.assertFalse(admitted)
        self.assertEqual(len(rejected), 1)

    def test_closed_touching_part_and_material_split_match_saved_policy(self):
        import sys
        import importlib
        sys.path.insert(0, str(Path(__file__).resolve().parents[6]))
        saved = importlib.import_module('geometry_validation')
        from asset_collision_qualification import qualify_meshes
        a = trimesh.creation.box(); a.apply_translation([.5,.5,.5])
        b = trimesh.creation.box(); b.apply_translation([1.5,.5,.5])
        meshes = [dict(name='closed_a', entity_id='fixture', vertices=a.vertices.tolist(), triangles=a.faces.tolist()),
            dict(name='split_b_1', entity_id='fixture', vertices=b.vertices.tolist(), triangles=b.faces[:6].tolist()),
            dict(name='split_b_2', entity_id='fixture', vertices=b.vertices.tolist(), triangles=b.faces[6:].tolist())]
        floor = trimesh.creation.box(extents=[10,10,.2]); floor.apply_translation([0,0,-.1])
        payload = dict(world_vertices=True, meshes=[dict(name='floor',entity_id=None,
            vertices=floor.vertices.tolist(),triangles=floor.faces.tolist()),*meshes])
        entity = dict(entity_id='fixture',room_id='room',role='prop',center_xy_m=[1,.5],
            yaw_deg=0.,base_z_m=0.,dimensions_m=[2,1,1],world_bbox_m=[[0,0,0],[2,1,1]],
            visual_footprint_polygon_xy_m=[[0,0],[2,0],[2,1],[0,1]])
        before = json.dumps(meshes,sort_keys=True)
        actual_saved = saved.audit_meshes(dict(entities=[entity]),payload,{})
        self.assertTrue(actual_saved['geometry_passed'], actual_saved)
        self.assertEqual(actual_saved['entity_readbacks']['fixture']['joined_surface_meshes'], ['split_b_1','split_b_2'])
        source = qualify_meshes(meshes)
        self.assertTrue(source['eligible'], source)
        self.assertAlmostEqual(source['measurement']['solid_union_volume_m3'],2.)
        self.assertEqual(json.dumps(meshes,sort_keys=True),before)


if __name__ == '__main__':
    unittest.main()
