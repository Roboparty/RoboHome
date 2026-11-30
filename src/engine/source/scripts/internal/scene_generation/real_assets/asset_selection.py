"""Small extraction of the generator's v16_101 quality/exponential-race policy."""
import hashlib
import json
import math
import random


def stable_identity(item):
    if item.get('_content_diverse_selection'):
        return json.dumps([item['asset_id'],item['canonical_path'],item.get('runtime_path') or item['canonical_path'],item['source_content_identity']],separators=(',',':'))
    return json.dumps([str(item.get(k) or '') for k in ('asset_id','canonical_path','runtime_path','asset_sha256','runtime_sha256')], separators=(',',':'))


def asset_quality_score_v16_101(item):
    raw = item.get('quality_overall', item.get('quality_score', item.get('quality')))
    try:
        quality = max(0.0,min(1.0,float(raw))) if raw is not None else .5
        if not math.isfinite(quality):
            quality = .5
    except (TypeError,ValueError):
        quality = .5
    tier = str(item.get('quality_tier') or item.get('quality_grade') or '').lower()
    bonus = {'a':.16,'a+':.20,'high':.14,'medium':.04,'low':-.08}.get(tier,0)
    return max(.08,min(1.5,.20+quality*.80+bonus))


def selection_weight(item, fit_weight, reuse_count, reuse_penalty=.75):
    if reuse_penalty < 0 or not math.isfinite(reuse_penalty):
        raise ValueError('reuse penalty must be finite and nonnegative')
    return asset_quality_score_v16_101(item)*fit_weight/(1+reuse_penalty*reuse_count)


def content_identity(item):
    return item.get('source_content_identity') or ('source_sha256:'+item['asset_sha256'] if item.get('asset_sha256') else 'source_path:'+str(item.get('canonical_path') or item.get('runtime_path') or item['asset_id']))


def seeded_weighted_order(rows, *, seed, scene_id, role, slot_id, counts, local_counts, reuse_penalty=.75, policy='legacy_weighted'):
    derived = hashlib.sha256(json.dumps([seed,scene_id,role,slot_id],separators=(',',':')).encode()).hexdigest()
    diverse = policy == 'content_diverse_v1'
    source_row_count = len(rows)
    if diverse:
        unique = {}
        for row in sorted(rows,key=lambda row:(-asset_quality_score_v16_101(row[2]),stable_identity(row[2]))):
            unique.setdefault(content_identity(row[2]),row)
        rows = list(unique.values())
    weighted = []
    # Per-identity draws retain relative order when a probe rejects a candidate.
    for fit_score, _, item, scale, dims in sorted(rows,key=lambda row:stable_identity(row[2])):
        identity = stable_identity(item)
        content = content_identity(item)
        rng = random.Random(derived+(content if diverse else identity))
        history_key = 'content:'+content
        reuse = (counts.get(history_key,counts.get(str(item['asset_id']),0))+local_counts.get(history_key,local_counts.get(str(item['asset_id']),0))) if diverse else counts.get(str(item['asset_id']),0)+local_counts.get(str(item['asset_id']),0)
        weight = selection_weight(item,1.0 if diverse else math.exp(-min(50,max(-50,fit_score))),reuse,reuse_penalty)
        weighted.append((-math.log(max(1e-12,rng.random()))/max(weight,1e-8),identity,(fit_score,_,item,scale,dims),weight))
    def rank(row):
        item=row[2][2]
        key='content:'+content_identity(item)
        reuse=counts.get(key,counts.get(str(item['asset_id']),0))+local_counts.get(key,local_counts.get(str(item['asset_id']),0))
        return (reuse,*row[:2]) if diverse else row[:2]
    weighted.sort(key=rank)
    fingerprint = hashlib.sha256(json.dumps([(identity,weight) for _,identity,_,weight in sorted(weighted,key=lambda r:r[1])],separators=(',',':')).encode()).hexdigest()
    return [row[2] for row in weighted], {'seed_sha256':derived,'selection_policy':policy,'eligible_source_row_count':source_row_count,'eligible_pool_fingerprint':fingerprint,'eligible_pool_size':len(rows),'weighted_order':[{'identity':identity,'asset_id':row[2]['asset_id'],'source_content_identity':content_identity(row[2]),'weight':weight,'race_key':key,'quality_tier':row[2].get('quality_tier'),'quality_score_supplied':any(k in row[2] for k in ('quality_overall','quality_score','quality'))} for key,identity,row,weight in weighted]}
