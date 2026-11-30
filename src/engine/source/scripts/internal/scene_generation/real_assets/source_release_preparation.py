"""Prepare pinned source-release bytes afresh, without historical pool evidence."""
import json
from pathlib import Path
from stage_checkpoint import HashMemo


def verify_candidates(rows, release):
    memo=HashMemo()
    if memo.digest(release['delivery'])!=release['sha256']:
        raise ValueError('Source release delivery changed')
    delivery=json.loads(Path(release['delivery']).read_text())
    ref=delivery['artifacts']['records.jsonl']
    if memo.digest(ref['uri'])!=ref['sha256']:
        raise ValueError('Source release records changed')
    wanted={r['source_release_record_id'] for r in rows}
    records={}
    with Path(ref['uri']).open() as stream:
        for line in stream:
            row=json.loads(line)
            if row['record_id'] in wanted:records[row['record_id']]=row
    for candidate in rows:
        record=records[candidate['source_release_record_id']]
        if candidate['asset_id'] != record['asset_id']:
            raise ValueError('Source release asset identity changed')
        if record['processing']['pool_status']!='prepared':
            raise ValueError('Unqualified source release record')
        for name,path,sha in [('source','canonical_path','asset_sha256'),('runtime','runtime_path','runtime_sha256')]:
            value=record['identity'][name]['value']
            if candidate[sha]!=value['sha256'] or memo.digest(candidate[path])!=value['sha256']:
                raise ValueError('Source release bytes changed: '+candidate['asset_id'])
        if candidate['canonical_transform']!=record['identity']['canonical_transform']['value']['matrix_row_major']:
            raise ValueError('Source release canonical frame changed')
        for dependency in record['identity']['dependencies']['value']:
            if memo.digest(dependency['uri'])!=dependency['sha256']:
                raise ValueError('Source release dependency changed')
    # Attach per-row provenance only after every source and candidate is verified.
    pointer = dict(delivery=str(Path(release['delivery'])), sha256=release['sha256'],
                   records_sha256=ref['sha256'])
    for candidate in rows:
        candidate['source_attribute_release'] = dict(pointer)
    return rows
