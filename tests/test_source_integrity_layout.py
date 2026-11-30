"""Source inventories work through both repository and source entry points."""
import hashlib
import importlib.util
import json
from pathlib import Path


def test_integrity_accepts_repository_and_source_roots(tmp_path):
    path = Path(__file__).resolve().parents[1] / 'tools/release/check_source_integrity.py'
    spec = importlib.util.spec_from_file_location('source_integrity', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = tmp_path / 'src/engine'
    engine.mkdir(parents=True)
    (engine / 'module.py').write_text('value = 1\n')
    sha = hashlib.sha256((engine / 'module.py').read_bytes()).hexdigest()
    inventory = engine / 'BASE_SHA256SUMS'
    inventory.write_text(sha + '  module.py\n')
    (engine / 'REPAIR_V2_REVISION.json').write_text(json.dumps({
        'implementation_sha256': {'module.py': sha},
        'inventory_sha256': hashlib.sha256(inventory.read_bytes()).hexdigest()}))
    assert module.check(tmp_path)['passed']
    assert module.check(tmp_path / 'src')['passed']
    (engine / 'module.py').write_text('value = 2\n')
    assert not module.check(tmp_path)['passed']
