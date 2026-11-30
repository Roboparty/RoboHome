"""Explicit style preference policy; metadata ranks never certify native assets."""
import copy
from appearance_matching import labels
FAMILIES=(('modern','minimalist','contemporary','transitional'),('scandinavian','japanese','mid_century'),('traditional','luxury'),('rustic','bohemian','coastal','industrial'))
FAMILY={style:i for i,family in enumerate(FAMILIES) for style in family}
_EXEMPT={'refrigerator','fridge','toilet','sink','kitchen_sink','bathroom_sink','stove','cooktop','hob','gas_hob','gas_stove','oven','range_hood','rangehood','kitchen_range_hood','extractor_hood'}

def policy(document):
    value=document.get('style_policy','hard')
    if not isinstance(value,str) or value not in {'hard','soft'}:raise ValueError('style_policy must be hard or soft')
    return value

def style_exempt(role):
    return str(role or '').strip().casefold().replace('-','_').replace(' ','_') in _EXEMPT

def soft_need(need):
    result=copy.deepcopy(need)
    if policy(result)!='soft':return result
    explicit=result.get('explicit_appearance') or {}
    targets=(labels(explicit.get('style_tags')) or labels(result.get('preferred_style_ids')) or labels((result.get('style_preferences') or {}).get('style_tags')) or labels(result.get('style')) or labels(result.get('style_tags')) or labels(result.get('tags')))
    explicit.pop('style_tags',None)
    if 'explicit_appearance' in result:result['explicit_appearance']=explicit
    if result.get('style_preferences'):result['style_preferences'].pop('style_tags',None)
    result['preferred_style_ids']=sorted(targets)
    result.pop('domain_style_ids',None)
    return result

def rank_memberships(role,targets,memberships):
    targets=labels(targets);usable=[]
    for member in memberships:
        status=member['membership_status']
        if status in {'unknown','conflict','rejected','missing','failed'}:continue
        observed=labels(member['style_id'])
        tier=0 if observed&targets else 1 if any(FAMILY.get(x) is not None and FAMILY.get(x)==FAMILY.get(y) for x in observed for y in targets) else 2
        strength=0 if status in {'reviewed','reviewed_label_normalization','verified'} else 1 if 'infer' in status.casefold() else 2
        usable.append((tier,strength))
    exempt=style_exempt(role)
    tier,strength=(0,0) if exempt or not targets else min(usable,default=(3,2))
    return dict(tier=tier,membership_penalty=strength,style_exempt=exempt,targets=sorted(targets),memberships=sorted(memberships,key=lambda m:(m['style_id'],m['membership_status'])),family_basis='runbook_defaults_pending_art_confirmation',qualification='metadata_rank_only_not_certification')
