"""Content identity shared by source measurement, binding and delivery gates."""
import hashlib
import ast
import json
import os
import re
from pathlib import Path
from functools import lru_cache

_MDL_SEARCH_PATH_CONTEXT = None
_BLENDER_VERSION_CONTEXT = None
_PREPARATION_CONTEXT_CONFIGURED = False
_MDL_RUNTIME_CONTEXT = None


def canonical_ast_dump(node):
    """Keep semantic code identity stable across host and Blender Python versions."""
    def normalize(value):
        if isinstance(value,ast.AST):
            return [type(value).__name__,[[name,normalize(field)] for name,field in ast.iter_fields(value)
                                        if not (name == 'type_params' and not field)]]
        if isinstance(value,list):
            return [normalize(field) for field in value]
        if isinstance(value,bytes):
            return {'bytes_hex':value.hex()}
        if value is Ellipsis:
            return {'constant':'Ellipsis'}
        return value
    return json.dumps(normalize(node),separators=(',',':'),ensure_ascii=True)


def parse_blender_version(output):
    match=re.search(r'^Blender (\d+\.\d+\.\d+(?:[- ].*)?)$',str(output).splitlines()[0] if str(output).splitlines() else '')
    if not match:
        raise ValueError('Configured binary did not report a Blender version')
    return match.group(1).strip()


def configure_preparation_context(mdl_search_paths,blender_version=None,material_runtime=None):
    global _MDL_SEARCH_PATH_CONTEXT, _BLENDER_VERSION_CONTEXT, _PREPARATION_CONTEXT_CONFIGURED, _MDL_RUNTIME_CONTEXT
    _MDL_SEARCH_PATH_CONTEXT = tuple(str(Path(path).resolve()) for path in mdl_search_paths)
    _BLENDER_VERSION_CONTEXT = str(blender_version).strip() if blender_version else None
    _PREPARATION_CONTEXT_CONFIGURED = True
    _MDL_RUNTIME_CONTEXT=material_runtime
    current_preparation_signatures.cache_clear()


def record_preparation_context_matches(record,blender_version):
    return bool(blender_version) and record.get('blender_version')==blender_version


def _geometry_probe_contract(path):
    module = ast.parse(Path(path).read_text())
    functions = {node.name:node for node in module.body if isinstance(node,ast.FunctionDef)}
    main = functions['main']
    preparation = next(node for node in ast.walk(main) if isinstance(node,ast.Try)
                       and node.body and isinstance(node.body[0],ast.Assign)
                       and any(isinstance(target,ast.Name) and target.id == 'item' for target in node.body[0].targets))
    production = next(node for node in preparation.body if isinstance(node,ast.If)
                      and node.orelse and 'bpy.ops.wm.read_factory_settings' in ast.unparse(node.orelse[0]))
    material_metadata = {'compatibility',"record['source_material_compatibility']","record['source_dependency_sha256']",
                         "record['compatibility_script_sha256']","record['probe_implementation_scope']"}
    body = list(preparation.body[:3])
    for node in production.orelse:
        if isinstance(node,ast.Assign) and any(ast.unparse(target) in material_metadata for target in node.targets):
            continue
        if isinstance(node,ast.If) and any(flag in ast.unparse(node.test) for flag in ('args.render_source_previews', 'args.sink_mount_probe_previews')):
            continue
        body.append(node)
    return {'normalization':[canonical_ast_dump(functions[name]) for name in ('unscaled_transform','source_key','cached_materials_valid')],
            'measurement_and_graph_audit':[canonical_ast_dump(node) for node in body]}


def preparation_signatures(code_dir,helpers_dir):
    code,helpers = Path(code_dir),Path(helpers_dir)
    files = [code/'asset_import.py',*(helpers/'base').rglob('*.py')]
    if len(files) == 1:
        raise ValueError('Source importer helpers are missing')
    geometry = {'schema':'source_preparation_scope.v1','probe':_geometry_probe_contract(code/'probe_selected_assets.py'),
                'producer_files':{str(path.relative_to(code)) if path.is_relative_to(code) else 'helpers/'+str(path.relative_to(helpers)):
                                  hashlib.sha256(path.read_bytes()).hexdigest() for path in files}}
    mdl_module = ast.parse((code/'usd_material_compat.py').read_text())
    native = next(node for node in mdl_module.body if isinstance(node,ast.FunctionDef) and node.name == 'surface_connected')
    def signature(material):
        return hashlib.sha256(json.dumps({'geometry':geometry,'material':material},sort_keys=True).encode()).hexdigest()
    roots = _MDL_SEARCH_PATH_CONTEXT
    if roots is None:
        roots = tuple(str(Path(path).resolve()) for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path)
    backend=(_MDL_RUNTIME_CONTEXT or {}).get('mdl_backend',os.environ.get('RHG_MDL_BACKEND','official_sdk'))
    runtime=None
    if backend=='official_sdk' and (code/'official_mdl_adapter.py').is_file():
        from official_mdl_adapter import runtime_identity
        runtime=runtime_identity(_MDL_RUNTIME_CONTEXT)
    return {'native_importer_graph':signature(canonical_ast_dump(native)),
            'translated_mdl':signature({'converter':hashlib.sha256((code/'usd_material_compat.py').read_bytes()).hexdigest(),
                'backend':backend,'sdk_runtime':runtime,'mdl_search_roots':roots})}


@lru_cache(maxsize=1)
def current_preparation_signatures():
    code = Path(__file__).resolve().parent
    return preparation_signatures(code,code.parent)


def record_implementation_matches(record,current_full,signatures=None):
    if _PREPARATION_CONTEXT_CONFIGURED and not record_preparation_context_matches(record,_BLENDER_VERSION_CONTEXT):
        return False
    scope = record.get('probe_implementation_scope')
    if scope:
        signatures = current_preparation_signatures() if signatures is None else signatures
        return scope.get('mode') in signatures and scope.get('sha256') == signatures[scope['mode']]
    return bool(current_full) and record.get('probe_implementation_sha256') == current_full


def record_preparation_scope(record,signatures=None):
    signatures = current_preparation_signatures() if signatures is None else signatures
    compatibility = record.get('source_material_compatibility',{})
    mode = 'native_importer_graph' if record.get('passed') and not compatibility.get('translated_materials') else 'translated_mdl'
    return {'schema':'source_preparation_scope.v1','mode':mode,'sha256':signatures[mode]}


def implementation_signature(code_dir, helpers_dir):
    code, helpers = Path(code_dir), Path(helpers_dir)
    files = {"code/" + name: code / name for name in
             ("source_probe_contract.py", "asset_import.py", "usd_material_compat.py")}
    files.update({"helpers/base/" + str(path.relative_to(helpers / "base")): path
                  for path in (helpers / "base").rglob("*.py")})
    for name in ('official_mdl_adapter.py','mdl_sdk_worker.py','prepared_materials.py'):
        if (code/name).is_file():files['code/'+name]=code/name
    if not any(name.startswith("helpers/base/") for name in files):
        raise ValueError("Source importer helpers are missing")
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}
    probe = ast.parse((code / 'probe_selected_assets.py').read_text())
    probe.body = [node for node in probe.body if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != 'render_source_previews']
    hashes['code/probe_geometry_contract'] = hashlib.sha256(canonical_ast_dump(probe).encode()).hexdigest()
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


class DependencyHashMemo:
    """Run-local reuse only; a fresh process always reads each dependency once."""
    def __init__(self):
        self.hashes = {}

    def digest(self, path):
        path = Path(path)
        stat = path.stat()
        identity = (str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size,
                    stat.st_mtime_ns, stat.st_ctime_ns)
        if identity not in self.hashes:
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
                    digest.update(block)
            after = path.stat()
            if (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) != (stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns):
                raise OSError('Dependency changed during hashing')
            self.hashes[identity] = digest.hexdigest()
        return self.hashes[identity]


def dependency_hashes_match(record, memo=None):
    dependencies = record.get("source_dependency_sha256", {})
    if not dependencies:
        return False
    try:
        memo = memo or DependencyHashMemo()
        return all(memo.digest(path) == expected
                   for path, expected in dependencies.items())
    except OSError:
        return False
