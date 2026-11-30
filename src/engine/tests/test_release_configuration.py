"""Configuration boundaries for portable generation and explicit API access."""
import importlib.util
import os
from pathlib import Path
import sys

import pytest


ENGINE = Path(__file__).resolve().parents[1]
SOURCE = ENGINE / 'source'
sys.path.insert(0, str(SOURCE))


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def relay_settings(monkeypatch):
    from packages.generative.client import RelaySettings
    for key in tuple(os.environ):
        if key.startswith(('IMAGE2_', 'OPENAI_', 'MULTIMODAL_', 'RHG_PLANNER_')):
            monkeypatch.delenv(key)
    return RelaySettings


def test_image_service_requires_explicit_endpoint(relay_settings, monkeypatch):
    monkeypatch.setenv('IMAGE2_API_KEY', 'test-credential')
    with pytest.raises(RuntimeError, match='IMAGE2_BASE_URL'):
        relay_settings.from_env()


def test_image_service_rejects_blank_endpoint(relay_settings, monkeypatch):
    monkeypatch.setenv('IMAGE2_API_KEY', 'test-credential')
    monkeypatch.setenv('IMAGE2_BASE_URL', '   ')
    with pytest.raises(RuntimeError, match='IMAGE2_BASE_URL'):
        relay_settings.from_env()


def test_image_service_requires_environment_credential(relay_settings, monkeypatch, tmp_path):
    key_file = tmp_path / 'api-key'
    key_file.write_text('file-credential')
    key_file.chmod(0o600)
    monkeypatch.setenv('IMAGE2_API_KEY_FILE', str(key_file))
    monkeypatch.setenv('IMAGE2_BASE_URL', 'https://example.com/v1')
    with pytest.raises(RuntimeError, match='IMAGE2_API_KEY'):
        relay_settings.from_env()


def test_explicit_image_configuration_is_normalized(relay_settings, monkeypatch):
    monkeypatch.setenv('IMAGE2_API_KEY', ' test-credential ')
    monkeypatch.setenv('IMAGE2_BASE_URL', ' https://example.com/v1/ ')
    settings = relay_settings.from_env()
    assert settings.base_url == 'https://example.com/v1'
    assert settings.api_key == 'test-credential'
    assert settings.resolved_text_base_url == settings.base_url
    assert settings.resolved_text_api_key == settings.api_key


def test_status_requires_endpoint_and_credential(relay_settings, monkeypatch):
    status = relay_settings.status_from_env()
    assert status['configured'] is False
    assert status['base_url'] == ''
    assert status['text_configured'] is False
    monkeypatch.setenv('IMAGE2_API_KEY', 'test-credential')
    assert relay_settings.status_from_env()['configured'] is False
    monkeypatch.setenv('IMAGE2_BASE_URL', 'https://example.com/v1')
    assert relay_settings.status_from_env()['configured'] is True


def test_text_service_keeps_explicit_configuration(relay_settings, monkeypatch):
    monkeypatch.setenv('IMAGE2_API_KEY', 'image-credential')
    monkeypatch.setenv('IMAGE2_BASE_URL', 'https://example.com/images/v1')
    monkeypatch.setenv('OPENAI_API_KEY', 'text-credential')
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://example.com/text/v1')
    settings = relay_settings.from_env()
    assert settings.resolved_text_base_url == 'https://example.com/text/v1'
    assert settings.resolved_text_api_key == 'text-credential'


def test_default_data_root_is_generic_and_overridable(monkeypatch, tmp_path):
    from packages.runtime import paths
    monkeypatch.delenv('RHG_DATA_ROOT', raising=False)
    assert paths.data_root() == (paths.PROJECT_ROOT.parent / 'data').resolve()
    monkeypatch.setenv('RHG_DATA_ROOT', str(tmp_path))
    assert paths.data_root() == tmp_path.resolve()


def test_isolated_case_uses_bundled_demo_floorplans(monkeypatch, tmp_path):
    from packages.scene_generation.case_configuration import isolated_configuration
    monkeypatch.delenv('RHG_RPLAN_SEEDS', raising=False)
    config = isolated_configuration({}, tmp_path / 'case', tmp_path, SOURCE, 1, 2)
    assert Path(config['rplan_seeds']) == SOURCE / 'configs/floorplans/demo_floorplans.json'
    assert Path(config['rplan_seeds']).is_file()


def test_runtime_default_uses_bundled_demo_floorplans(monkeypatch):
    monkeypatch.delenv('RHG_RPLAN_SEEDS', raising=False)
    module = load_module('release_runtime_configuration', SOURCE /
        'scripts/internal/scene_generation/real_assets/runtime_configuration.py')
    assert module.DEFAULTS['rplan_seeds'] == 'configs/floorplans/demo_floorplans.json'


def test_three_house_runtime_uses_bundled_demo_floorplans(monkeypatch, tmp_path):
    monkeypatch.delenv('RHG_RPLAN_SEEDS', raising=False)
    module = load_module('release_three_house_runtime', ENGINE / 'real_test/run_three_houses.py')
    config = module.case_runtime({}, tmp_path, 1)
    assert Path(config['rplan_seeds']) == SOURCE / 'configs/floorplans/demo_floorplans.json'


def test_server_local_path_guard_checks_nested_path_components(tmp_path):
    module = load_module('release_server_runtime', ENGINE / 'real_test/run_server_house.py')
    assert hasattr(module, 'contains_local_machine_path')
    foreign_home = str(Path(os.sep) / 'Users' / 'example' / 'runtime.json')
    assert module.contains_local_machine_path({'command': ['python', foreign_home]})
    assert not module.contains_local_machine_path({'runtime': str(tmp_path / 'runtime.json')})
    assert not module.contains_local_machine_path({'url': 'https://example.com/Users/example'})


def floorplan_seed_loader():
    import ast
    import copy
    import json
    generator = SOURCE / 'scripts/internal/scene_generation/rhg_task_contract_generate_v16_1p_procedural_pure.py'
    tree = ast.parse(generator.read_text())
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == 'local_fallback_seed_plans')
    namespace = dict(Path=Path, os=os, json=json, copy=copy, Any=object,
                     __file__=str(generator))
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(generator), 'exec'), namespace)
    return namespace['local_fallback_seed_plans']


def test_floorplan_seed_loader_does_not_probe_implicit_directories(monkeypatch):
    monkeypatch.delenv('RHG_FLOORPLAN_SEED_ROOT', raising=False)
    def unexpected_glob(*args, **kwargs):
        raise AssertionError('unconfigured floorplan seeds must not probe directories')
    monkeypatch.setattr(Path, 'glob', unexpected_glob)
    assert floorplan_seed_loader()() == []


def test_floorplan_seed_loader_reads_only_configured_manifests(monkeypatch, tmp_path):
    import json
    root = tmp_path / 'seeds'
    for name, content in (
        ('fullhome_asset_v16_001', json.dumps({'floor_plan': {'rooms': [{'id': 'living'}]}})),
        ('fullhome_asset_v16_002', json.dumps({'floor_plan': {'rooms': [{'id': 'bedroom'}], 'rplan_source_file': 'reference.json'}})),
        ('fullhome_asset_v16_003', '{invalid'),
        ('fullhome_asset_v16_004', json.dumps({'floor_plan': {'rooms': []}})),
    ):
        directory = root / name
        directory.mkdir(parents=True)
        (directory / 'composition_manifest.runtime.json').write_text(content)
    monkeypatch.setenv('RHG_FLOORPLAN_SEED_ROOT', str(root))
    plans = floorplan_seed_loader()()
    assert len(plans) == 2
    first_path = root / 'fullhome_asset_v16_001/composition_manifest.runtime.json'
    assert plans[0] == {'rooms': [{'id': 'living'}],
                        'rplan_source_file': str(first_path),
                        'local_fallback_seed_manifest': str(first_path)}
    assert plans[1]['rplan_source_file'] == 'reference.json'
    assert plans[1]['local_fallback_seed_manifest'] == str(root / 'fullhome_asset_v16_002/composition_manifest.runtime.json')
