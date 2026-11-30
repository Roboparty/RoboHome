"""Exact qualified GLTF frame identity; no Blender-name or geometry inference."""
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import struct


SCHEMA = 'rhg.source-frame-identity.v1'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode()).hexdigest()


def _require(condition, reason):
    if not condition:
        raise ValueError('Collision frame identity: '+reason)


def _unique_name(start, contains, counts):
    # Match trimesh 4.5.1 util.unique_name, including preexisting numeric suffixes.
    if start is not None and len(start) > 0 and start not in contains:
        return start
    increment = counts.get(start, 0)
    if start is not None and len(start) > 0:
        formatter = start+'_{}'
        split = start.rsplit('_', 1)
        if len(split) == 2 and increment == 0:
            try:
                increment = int(split[1])
                formatter = split[0]+'_{}'
            except ValueError:
                pass
    else:
        formatter = 'geometry_{}'
    for number in range(increment+1, 2+increment+len(contains)):
        check = formatter.format(number)
        if check not in contains:
            counts[start] = number
            return check
    raise ValueError('Unable to establish unique GLTF node name')


def source_mesh_node_indices(document):
    """Return qualifier graph names -> original indices in its selected scene."""
    nodes, meshes, scenes = (document.get(key, []) for key in ('nodes', 'meshes', 'scenes'))
    scene = document.get('scene', 0)
    _require(type(scene) is int and 0 <= scene < len(scenes), 'source scene missing')
    all_names, counts = {}, {}
    for index, node in enumerate(nodes):
        name = node.get('name', str(index))
        _require(name is None or isinstance(name, str), 'non-string node name')
        all_names[_unique_name(name, all_names, counts)] = index
    reachable, active = set(), set()

    def visit(index):
        _require(type(index) is int and 0 <= index < len(nodes), 'invalid source node index')
        _require(index not in active, 'cyclic source graph')
        _require(index not in reachable, 'instanced or multiply parented source node')
        active.add(index)
        reachable.add(index)
        for child in nodes[index].get('children', []):
            visit(child)
        active.remove(index)

    for index in scenes[scene].get('nodes', []):
        visit(index)
    result = {}
    for name, index in all_names.items():
        node = nodes[index]
        if index not in reachable or 'mesh' not in node:
            continue
        mesh = node['mesh']
        _require(type(mesh) is int and 0 <= mesh < len(meshes), 'invalid source mesh index')
        primitives = meshes[mesh].get('primitives', [])
        # Multiple primitives receive nondeterministic child names in trimesh;
        # never guess those names or certify a parent without source geometry.
        _require(len(primitives) == 1, 'unsupported multi-primitive node identity')
        _require(name != 'world', 'reserved graph root name')
        result[name] = index
    _require(bool(result), 'no reachable source mesh nodes')
    return result


def _document(data):
    _require(len(data) >= 20 and data[:4] == b'glTF', 'invalid source GLB')
    _, version, length, size, kind = struct.unpack_from('<4sIIII', data)
    _require(version == 2 and length == len(data) and kind == 0x4e4f534a
             and size <= len(data)-20, 'invalid source GLB header')
    document = json.loads(data[20:20+size])
    _require(not document.get('skins') and not document.get('animations'), 'deformed source')
    return document


def resolve_frame_identity(entity):
    """Verify the existing verdict and real source bytes; never qualify new assets."""
    qualification = entity.get('collision_qualification') or {}
    if (qualification.get('representation') != 'source_frame_nodes'
            and not qualification.get('frame_mapping')):
        return None
    _require(qualification.get('schema') == 'rhg.asset_collision_qualification.v1'
             and qualification.get('policy') == 'explicit_structural_collision_nodes.v2'
             and qualification.get('representation') == 'source_frame_nodes'
             and qualification.get('eligible') is True and qualification.get('status') == 'qualified'
             and qualification.get('reason') == 'closed_solid_geometry', 'not an eligible frame verdict')
    mapping = qualification.get('frame_mapping')
    cache = qualification.get('cache_identity')
    _require(isinstance(mapping, dict) and isinstance(cache, dict), 'missing mapping or cache envelope')
    _require(cache.get('schema') == 'rhg.asset_collision_cache_key.v2'
             and cache.get('policy') == qualification['policy']
             and cache.get('representation') == 'source_frame_nodes'
             and cache.get('frame_mapping') == mapping
             and cache.get('versions', {}).get('trimesh') == '4.5.1'
             and fingerprint(cache) == qualification.get('qualification_key'), 'qualification envelope mismatch')
    _require(fingerprint(mapping) == qualification.get('frame_mapping_entry_sha256'), 'mapping hash mismatch')
    _require(qualification.get('asset_id') == entity.get('asset_id')
             and qualification.get('record_id') == entity.get('pool_candidate_key'), 'candidate mismatch')
    for key in ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_path', 'runtime_path'):
        _require(isinstance(entity.get(key), str) and bool(entity[key])
                 and mapping.get(key) == entity[key], 'mapping '+key+' mismatch')
    source_identity = dict(asset_sha256=entity['asset_sha256'], runtime_sha256=entity['runtime_sha256'],
                           canonical_transform=entity.get('canonical_transform'),
                           source_dependency_sha256=entity.get('source_dependency_sha256'))
    _require(qualification.get('identity') == source_identity and cache.get('identity') == source_identity,
             'source identity mismatch')
    _require(all(qualification.get(key) == entity[key] for key in ('asset_sha256', 'runtime_sha256')),
             'verdict source SHA mismatch')
    measurement = qualification.get('measurement', {})
    volume, triangles = measurement.get('solid_union_volume_m3'), measurement.get('triangle_count')
    _require(type(volume) in (int, float) and math.isfinite(volume) and volume > 0
             and type(triangles) is int and triangles > 0, 'invalid qualified solid measurement')
    dependencies = entity.get('source_dependency_sha256')
    _require(isinstance(dependencies, dict) and bool(dependencies), 'missing source dependency pins')
    pins = dict(dependencies)
    for key, path_key in (('asset_sha256', 'canonical_path'), ('runtime_sha256', 'runtime_path')):
        path = entity[path_key]
        _require(path not in pins or pins[path] == entity[key], 'conflicting source pin')
        pins[path] = entity[key]
    runtime_bytes = None
    for path, expected in pins.items():
        _require(isinstance(expected, str) and len(expected) == 64, 'invalid source digest')
        source = Path(path)
        _require(source.stat().st_size <= 256*1024*1024, 'source byte budget exceeded')
        data = source.read_bytes()
        _require(hashlib.sha256(data).hexdigest() == expected, 'real source SHA mismatch: '+path)
        if path == entity['runtime_path']:
            runtime_bytes = data
    graph = source_mesh_node_indices(_document(runtime_bytes))
    frames = mapping.get('frame_nodes')
    _require(isinstance(frames, list) and bool(frames)
             and all(isinstance(name, str) for name in frames), 'invalid mapped frame list')
    # The qualifier selects frame_nodes only. Some frozen visual_only_nodes use
    # Blender display names, so they cannot identify trimesh graph nodes. The
    # exact positive selection defines structure; retain every other source node.
    _require(len(set(frames)) == len(frames) and set(frames) <= set(graph),
             'qualified source frame node missing')
    return dict(schema=SCHEMA, representation='source_frame_nodes', asset_id=entity['asset_id'],
                asset_sha256=entity['asset_sha256'], runtime_sha256=entity['runtime_sha256'],
                frame_mapping_entry_sha256=fingerprint(mapping),
                frame_node_indices=sorted(graph[name] for name in frames),
                node_index_by_graph_name={name: graph[name] for name in sorted(frames)},
                all_source_mesh_node_indices=sorted(graph.values()),
                qualification_key=qualification['qualification_key'])


def bind_mesh_roles(entity, rows, identity):
    """Bind every original node exactly once; retain all geometry rows unchanged."""
    expected = set(identity['all_source_mesh_node_indices'])
    indices, names = [], []
    for row in rows:
        index = row.get('source_node_index')
        _require(type(index) is int and index in expected, 'missing or unknown original node tag')
        _require(row.get('source_node_entity_id') == entity['entity_id']
                 and row.get('source_node_asset_id') == entity['asset_id']
                 and row.get('source_node_runtime_sha256') == entity['runtime_sha256'], 'import tag identity mismatch')
        indices.append(index)
        names.append(row['name'])
    _require(len(set(indices)) == len(indices) and set(indices) == expected
             and len(set(names)) == len(names), 'incomplete or duplicate source mesh node presence')
    structural = set(identity['frame_node_indices'])
    for row in rows:
        row['collision_role'] = 'structural' if row['source_node_index'] in structural else 'visual_only'
    return dict(identity, structural_mesh_names=sorted(row['name'] for row in rows if row['collision_role'] == 'structural'),
                visual_mesh_names=sorted(row['name'] for row in rows if row['collision_role'] == 'visual_only'))


@contextmanager
def tag_gltf_node_indices(entity, *, node_class=None):
    """Scope the Blender importer hook to exactly one synchronous asset import."""
    if Path(entity.get('runtime_path') or entity.get('canonical_path', '')).suffix.lower() not in {'.glb', '.gltf'}:
        yield
        return
    if node_class is None:
        from io_scene_gltf2.blender.imp.node import BlenderNode
        node_class = BlenderNode
    original_descriptor = node_class.__dict__['create_object']
    original = node_class.create_object

    def create_object(gltf, vnode_id):
        obj = original(gltf, vnode_id)
        if obj is not None and obj.type == 'MESH':
            vnode = gltf.vnodes[vnode_id]
            index = vnode.mesh_node_idx if vnode.mesh_node_idx is not None else vnode_id
            _require(type(index) is int and 0 <= index < len(gltf.data.nodes)
                     and gltf.data.nodes[index].mesh is not None, 'imported mesh has no original node identity')
            obj['source_node_index'] = index
            obj['source_node_entity_id'] = entity['entity_id']
            obj['source_node_asset_id'] = entity['asset_id']
            obj['source_node_runtime_sha256'] = entity['runtime_sha256']
        return obj

    node_class.create_object = staticmethod(create_object)
    try:
        yield
    finally:
        node_class.create_object = original_descriptor
