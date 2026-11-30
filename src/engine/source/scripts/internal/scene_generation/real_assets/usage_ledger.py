"""Committed-scene usage, serialized by an OS file lock and atomic replacement."""
import fcntl
import json
import os
import tempfile
from pathlib import Path


def read_counts(path):
    if not path or not Path(path).is_file():
        return {}
    return json.loads(Path(path).read_text()).get('counts',{})


def commit(path, scene_key, manifest_digest, choices, *, replace_scene=False,selection_policy=None):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with Path(str(path)+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        ledger = json.loads(path.read_text()) if path.exists() else {'schema':1,'counts':{},'scenes':{}}
        prior = ledger['scenes'].get(scene_key)
        if prior:
            if prior['manifest_digest'] == manifest_digest:
                return False
            if not replace_scene:
                raise ValueError('scene already committed with different manifest digest')
            for aid in prior['choices']:
                remaining = ledger['counts'][aid]-1
                if remaining:
                    ledger['counts'][aid] = remaining
                else:
                    ledger['counts'].pop(aid)
        ids, suites = [],set()
        for choice in choices:
            if isinstance(choice,dict):
                aid = str(choice['asset_id'])
                diverse=selection_policy == 'content_diverse_v1' or (selection_policy is None and bool(choice.get('source_content_identity')))
                if not diverse and choice.get('binding_semantic_key',choice.get('role')) == 'dining_chair':
                    suite = (choice.get('room_id',choice.get('room','')),aid)
                    if suite in suites:
                        continue
                    suites.add(suite)
            else:
                aid = str(choice)
            ids.append(aid)
            ledger['counts'][aid] = ledger['counts'].get(aid,0)+1
            if isinstance(choice,dict) and diverse and choice.get('source_content_identity'):
                content = 'content:'+choice['source_content_identity']
                ids.append(content)
                ledger['counts'][content] = ledger['counts'].get(content,0)+1
        ledger['scenes'][scene_key] = {'manifest_digest':manifest_digest,'choices':ids}
        fd,temp = tempfile.mkstemp(prefix=path.name+'.',dir=path.parent)
        try:
            with os.fdopen(fd,'w') as handle:
                json.dump(ledger,handle,sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp,path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return True
