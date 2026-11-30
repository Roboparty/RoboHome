"""Generation-only entry: require saved-mesh geometry review on every round."""
import argparse
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from geometry_validation import settings
from repair_execution import _absolute_config, execute_repairs
from run_chain import digest, load, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--blender', help='Override the existing Blender executable')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    source = args.config.resolve()
    source_sha = digest(source)
    config = _absolute_config(load(source), source.parent)
    geometry = config.setdefault('geometry_validation', {})
    if not isinstance(geometry, dict) or geometry.get('enabled', True) is not True:
        raise ValueError('This entry requires geometry_validation.enabled=true')
    geometry['enabled'] = True
    if args.blender:
        geometry['blender'] = args.blender
    settings(config)
    output = args.output.resolve()
    if output == BASE or BASE / 'source' == output or BASE / 'source' in output.parents:
        raise ValueError('Output must be outside the saved source tree')
    output.mkdir(parents=True, exist_ok=False)
    save(output / 'effective_config.json', config)
    result = execute_repairs(output / 'effective_config.json', output / 'chain', execute=args.execute)
    result['source_config'] = str(source)
    result['source_config_sha256'] = source_sha
    result['source_config_unchanged'] = digest(source) == source_sha
    if not result['source_config_unchanged']:
        result.update(status='input_integrity_failed', geometry_passed=False,
                      output_contract_passed=False)
    save(output / 'result.json', result)
    print({key: result.get(key) for key in ('status', 'count', 'geometry_current',
           'geometry_passed', 'preservation_verified', 'physical_qualified')})
    return 0 if result['status'] in ('preflight_complete', 'generation_completed_geometry_verified') else 1


if __name__ == '__main__':
    raise SystemExit(main())
