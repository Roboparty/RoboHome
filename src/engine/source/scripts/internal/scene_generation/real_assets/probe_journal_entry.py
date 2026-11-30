"""Journal completed probe records without changing the measurement implementation.

The original source probe and its compatibility signature remain unchanged. This
entry adds durable diagnostic sidecars only, used by the bounded batch runner.
"""
import copy
from pathlib import Path
import runpy
import sys

CODE = Path(__file__).resolve().parent
sys.path.insert(0,str(CODE))
from stage_checkpoint import atomic_json, HashMemo
import source_probe_contract

position = sys.argv.index('--journal-dir')
journal = Path(sys.argv[position+1])
del sys.argv[position:position+2]
manifest = Path(sys.argv[sys.argv.index('--manifest')+1])
manifest_hash = HashMemo().digest(manifest)
original_scope = source_probe_contract.record_preparation_scope


def journaled_scope(record,signatures=None):
    scope = original_scope(record,signatures)
    saved = copy.deepcopy(record)
    saved['probe_implementation_scope'] = scope
    atomic_json(journal/(record['key']+'.json'),{'manifest_sha256':manifest_hash,'record':saved})
    return scope


source_probe_contract.record_preparation_scope = journaled_scope
runpy.run_path(str(CODE/'probe_selected_assets.py'),run_name='__main__')
