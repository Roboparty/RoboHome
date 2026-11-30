"""Real GLB fixtures exercise cache identity, I/O bounds and fresh source checks."""
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import trimesh

import asset_collision_qualification as module


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def asset(tmp_path, monkeypatch):
    monkeypatch.delenv("RHG_COLLISION_FRAME_MAPPINGS", raising=False)
    path = tmp_path / "box.glb"
    trimesh.creation.box().export(path)
    return dict(asset_id="box", pool_candidate_key="box-record",
                canonical_path=str(path), runtime_path=str(path),
                asset_sha256=sha(path), runtime_sha256=sha(path),
                canonical_transform=np.eye(4).reshape(-1).tolist(),
                source_dependency_sha256={str(path): sha(path)},
                probe_implementation_sha256="importer-a",
                source_geometry_probe_key="probe-a", source_geometry_variant="variant-a")


def qualifier(tmp_path, **kwargs):
    return module.CollisionQualifier(tmp_path / "cache", **kwargs)


@pytest.mark.parametrize("change", [
    "implementation", "versions", "probe_implementation_sha256",
    "source_geometry_probe_key", "source_geometry_variant",
    "max_triangles", "max_file_bytes", "max_total_bytes",
])
def test_changed_producer_or_budget_never_uses_old_verdict(tmp_path, asset, change):
    first = qualifier(tmp_path).qualify(asset)
    assert first["eligible"]
    gate = qualifier(tmp_path)
    candidate = copy.deepcopy(asset)
    if change == "implementation":
        gate._implementation = "different-implementation"
    elif change == "versions":
        gate._versions["trimesh"] = "different-backend-version"
    elif change.startswith("max_"):
        setattr(gate, change, getattr(gate, change) + 1)
    else:
        candidate[change] = "changed-producer-input"
    with patch.object(module, "qualify_meshes", wraps=module.qualify_meshes) as measured:
        actual = gate.qualify(candidate)
    assert actual["eligible"]
    assert not actual["cache_hit"], change
    assert actual["qualification_key"] != first["qualification_key"]
    assert measured.call_count == 1


def write_mapping(tmp_path, asset, monkeypatch, nodes=("body",), extra=False):
    entry = dict(asset_id=asset["asset_id"], asset_sha256=asset["asset_sha256"],
                 runtime_sha256=asset["runtime_sha256"], runtime_path=asset["runtime_path"],
                 frame_nodes=list(nodes))
    mappings = {asset["pool_candidate_key"]: entry}
    if extra:
        mappings["unrelated-record"] = dict(entry, asset_id="unrelated")
    path = tmp_path / "mapping.json"
    path.write_text(json.dumps(dict(schema="rhg.asset_frame_collision_mapping.v1", mappings=mappings)))
    monkeypatch.setenv("RHG_COLLISION_FRAME_MAPPINGS", str(path))
    return path


def mapped_asset(asset):
    path = Path(asset["runtime_path"])
    scene = trimesh.Scene()
    scene.add_geometry(trimesh.creation.box(), node_name="body")
    scene.add_geometry(trimesh.Trimesh([[3, 0, 0], [4, 0, 0], [3, 1, 0]],
                                     [[0, 1, 2]], process=False), node_name="open_sheet")
    scene.export(path)
    return dict(asset, asset_sha256=sha(path), runtime_sha256=sha(path),
                source_dependency_sha256={str(path): sha(path)})


def test_unrelated_mapping_addition_preserves_key_and_receipt_provenance(tmp_path, asset, monkeypatch):
    asset = mapped_asset(asset)
    mapping = write_mapping(tmp_path, asset, monkeypatch)
    first = qualifier(tmp_path).qualify(asset)
    assert first["eligible"]
    write_mapping(tmp_path, asset, monkeypatch, extra=True)
    with patch.object(module, "qualify_meshes", wraps=module.qualify_meshes) as measured:
        second = qualifier(tmp_path).qualify(asset)
    assert second["eligible"] and second["cache_hit"]
    assert second["qualification_key"] == first["qualification_key"]
    assert measured.call_count == 0
    assert second["frame_mapping_sha256"] == sha(mapping)
    assert first["frame_mapping_sha256"] != second["frame_mapping_sha256"]


def test_changed_asset_mapping_remeasures_and_rejects_open_surface(tmp_path, asset, monkeypatch):
    asset = mapped_asset(asset)
    write_mapping(tmp_path, asset, monkeypatch)
    assert qualifier(tmp_path).qualify(asset)["eligible"]
    write_mapping(tmp_path, asset, monkeypatch, nodes=("open_sheet",))
    actual = qualifier(tmp_path).qualify(asset)
    assert not actual["eligible"]
    assert not actual["cache_hit"]
    assert actual["geometry_reason"] == "open_boundary_edges"


def test_legacy_verdict_without_producer_is_recomputed_not_rekeyed(tmp_path, asset):
    gate = qualifier(tmp_path)
    first = gate.qualify(asset)
    cached = gate.cache_dir / (first["qualification_key"] + ".json")
    legacy = json.loads(cached.read_text())
    legacy.pop("cache_identity", None)
    cached.write_text(json.dumps(legacy))
    with patch.object(module, "qualify_meshes", wraps=module.qualify_meshes) as measured:
        actual = qualifier(tmp_path).qualify(asset)
    assert actual["eligible"] and not actual["cache_hit"]
    assert measured.call_count == 1
    assert "cache_identity" in json.loads(cached.read_text())


@pytest.mark.parametrize("field", ["identity", "representation", "cache_identity", "measurement"])
def test_exact_filename_does_not_override_inconsistent_receipt(tmp_path, asset, field):
    gate = qualifier(tmp_path)
    first = gate.qualify(asset)
    path = gate.cache_dir / (first["qualification_key"] + ".json")
    damaged = json.loads(path.read_text())
    damaged[field] = {"unexpected": "value"}
    path.write_text(json.dumps(damaged))
    with patch.object(module, "qualify_meshes", wraps=module.qualify_meshes) as measured:
        actual = qualifier(tmp_path).qualify(asset)
    assert actual["eligible"] and not actual["cache_hit"]
    assert measured.call_count == 1


def test_miss_never_reads_unrelated_cache_json(tmp_path, asset):
    cache = tmp_path / "cache"
    cache.mkdir()
    unrelated = set()
    for i in range(100):
        path = cache / (f"{i:064x}" + ".json")
        path.write_text("{}")
        unrelated.add(path)
    original = Path.read_text
    reads = []

    def observed(path, *args, **kwargs):
        if path in unrelated:
            reads.append(path)
        return original(path, *args, **kwargs)

    with patch.object(Path, "read_text", observed):
        assert qualifier(tmp_path).qualify(asset)["eligible"]
    assert reads == []


def test_directory_inventory_and_stats_are_not_repeated_per_save(tmp_path, asset):
    cache = tmp_path / "cache"
    cache.mkdir()
    for i in range(20):
        (cache / (f"{i:064x}" + ".json")).write_text("{}")
    original_glob, original_stat = Path.glob, Path.stat
    scans, stats = [], []

    def globbed(path, pattern):
        if path == cache:
            scans.append(pattern)
        return original_glob(path, pattern)

    def stated(path, *args, **kwargs):
        if path.parent == cache and path.suffix == ".json":
            stats.append(path)
        return original_stat(path, *args, **kwargs)

    gate = qualifier(tmp_path, max_cache_entries=22)
    with patch.object(Path, "glob", globbed), patch.object(Path, "stat", stated):
        for i in range(5):
            candidate = copy.deepcopy(asset)
            candidate["canonical_transform"][12] = i
            assert gate.qualify(candidate)["eligible"]
    assert len(scans) <= 1
    assert len(stats) <= 25
    assert len(list(cache.glob("*.json"))) <= 22


def test_disk_cache_hit_is_memoized_for_repeated_entities(tmp_path, asset):
    first = qualifier(tmp_path).qualify(asset)
    path = tmp_path / "cache" / (first["qualification_key"] + ".json")
    original = Path.read_text
    reads = []

    def observed(p, *args, **kwargs):
        if p == path:
            reads.append(p)
        return original(p, *args, **kwargs)

    gate = qualifier(tmp_path)
    with patch.object(Path, "read_text", observed):
        for i in range(5):
            assert gate.qualify(dict(asset, entity_id=str(i)))["cache_hit"]
    assert len(reads) == 1


def test_fresh_selection_still_hashes_every_dependency_on_a_cache_hit(tmp_path, asset):
    dependency = tmp_path / "texture.bin"
    dependency.write_bytes(b"source-texture")
    asset["source_dependency_sha256"][str(dependency)] = sha(dependency)
    gate = qualifier(tmp_path)
    assert gate.qualify(asset)["eligible"]
    with patch.object(module, "_sha", wraps=module._sha) as measured:
        assert gate.qualify(asset, fresh_source_verification=True)["cache_hit"]
    assert {Path(call.args[0]) for call in measured.call_args_list} == {
        Path(asset["runtime_path"]), dependency}
    assert measured.call_count == 2
    dependency.write_bytes(b"changed-source-texture")
    actual = gate.qualify(asset, fresh_source_verification=True)
    assert not actual["eligible"] and actual["reason"] == "source_hash_mismatch"


def test_open_mesh_stays_rejected_across_cache_hit(tmp_path, asset):
    path = Path(asset["runtime_path"])
    mesh = trimesh.creation.box()
    mesh.update_faces(np.arange(11))
    mesh.export(path)
    asset.update(asset_sha256=sha(path), runtime_sha256=sha(path),
                 source_dependency_sha256={str(path): sha(path)})
    first = qualifier(tmp_path).qualify(asset)
    second = qualifier(tmp_path).qualify(asset)
    assert not first["eligible"] and not second["eligible"]
    assert second["cache_hit"]
    assert second["geometry_reason"] == "open_boundary_edges"
