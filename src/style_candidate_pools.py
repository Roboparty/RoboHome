"""Indexed style/function discovery and independent per-generation candidate lists.

Style membership is inherited metadata, never native source qualification.
"""
import rhg_paths
from collections import defaultdict
import copy,json,os,random,sqlite3,tempfile
from pathlib import Path


def write_style_domains(source, destination):
    from dynamic_retrieval import _matching_roles
    destination.executescript('''
      CREATE TABLE retrieval_styles(style_id TEXT PRIMARY KEY,name_zh TEXT NOT NULL);
      CREATE TABLE style_role_candidates(style_id TEXT NOT NULL,role TEXT NOT NULL,
        asset_id TEXT NOT NULL,membership_status TEXT NOT NULL,
        PRIMARY KEY(style_id,role,asset_id));
      CREATE INDEX ix_style_role_asset ON style_role_candidates(asset_id,style_id,role);
      CREATE INDEX IF NOT EXISTS ix_function_tags_asset_id ON function_tags(asset_id);
    ''')
    styles={sid:name for sid,name in source.execute(
        "SELECT style_id,name_zh FROM corpus_style_taxonomy WHERE classification='aesthetic'")}
    destination.executemany('INSERT INTO retrieval_styles VALUES(?,?)',sorted(styles.items()))
    roles=defaultdict(set)
    for aid,kind,category in source.execute('SELECT asset_id,asset_kind,category FROM corpus_assets'):
        if kind=='OBJECT':roles[aid].update(_matching_roles(category)-{''})
    for aid,label in source.execute('SELECT asset_id,label FROM corpus_function_candidates'):
        if aid in roles:roles[aid].update(_matching_roles(label.removeprefix('role:'))-{''})
    # Match the existing discovery contract, including reviewed semantic roles
    # already projected by the adapter. Never re-infer excluded source labels.
    for table,column in [('functional_slots','slot'),('function_tags','tag')]:
        for aid,label in destination.execute('SELECT asset_id,'+column+' FROM '+table):
            if aid in roles:roles[aid].update(_matching_roles(label)-{''})
    rows=[]
    for aid,sid,status in source.execute('SELECT asset_id,style_id,status FROM corpus_style_memberships'):
        if sid in styles and status not in {'unknown','conflict','rejected','missing'}:
            rows.extend((sid,role,aid,status) for role in sorted(roles.get(aid,())))
    destination.executemany('INSERT INTO style_role_candidates VALUES(?,?,?,?)',rows)
    return dict(styles=len(styles),memberships=len(rows),native_qualification_changed=False)


def resolve_index(runtime):
    explicit=runtime.get('retrieval_index') or os.environ.get('RHG_RETRIEVAL_INDEX')
    if explicit:return Path(explicit)
    config=Path(__file__).parent/'input/style_sources.json'
    if config.is_file():
        value=json.loads(config.read_text()).get('retrieval_index')
        if value:return Path(rhg_paths.resolve(value))
    return Path(runtime['annotation_index'])


def _styles(index):
    with sqlite3.connect(Path(index).resolve().as_uri()+'?mode=ro',uri=True) as db:
        try:
            return [(sid,name,count) for sid,name,count in db.execute('''
              SELECT s.style_id,s.name_zh,COUNT(DISTINCT c.asset_id)
              FROM retrieval_styles s LEFT JOIN style_role_candidates c USING(style_id)
              GROUP BY s.style_id ORDER BY s.style_id''')]
        except sqlite3.OperationalError as exc:
            raise ValueError('style_pool_index_required: configure the style-indexed full matrix projection') from exc


def _resolve_labels(wanted, styles):
    from appearance_matching import labels
    lookup={label:sid for sid,name,_ in styles for value in (sid,name) for label in labels(value)}
    result=[]
    for label in sorted(labels(wanted)):
        sid=lookup.get(label)
        if sid is None:raise ValueError('style_scope_unknown_style: '+label)
        result.append(sid)
    return sorted(set(result))


def choose_style_scope(index, request, spec, *, seed):
    from style_combination import appearance_targets
    from appearance_matching import labels
    styles=_styles(index)
    targets={}
    for document in (spec,request):
        value=document.get('style')
        supplied=appearance_targets(value)
        if isinstance(value,dict) and not supplied.get('style_tags') and value.get('tags'):
            supplied['style_tags']=sorted(labels(value['tags']))
        targets.update(supplied)
    wanted=targets.get('style_tags',[])
    if wanted:
        ids=_resolve_labels(wanted,styles);mode='explicit'
    else:
        available=[sid for sid,_,count in styles if count]
        if not available:raise ValueError('no_aesthetic_style_candidates')
        ids=[random.Random(seed).choice(available)];mode='random'
    result=dict(schema='rhg.scene-style-scope.v1',mode=mode,style_ids=ids,
        requested_style_labels=copy.deepcopy(wanted),
        names_zh=[name for sid,name,_ in styles if sid in ids],seed=seed,
        available_styles=[dict(style_id=sid,name_zh=name,asset_count=count) for sid,name,count in styles],
        index=str(Path(index).resolve()),scope='style_and_function_metadata_not_native_certification',
        cross_style_fallback=False)
    from style_policy import policy
    if policy(request)=='soft':result.update(style_policy='soft',scope='full_role_domain_style_preferences_only')
    return result


def scope_needs(needs, scope, index):
    from appearance_matching import labels
    styles=_styles(index);result=copy.deepcopy(needs)
    for need in result:
        local=need.get('explicit_appearance',{}).get('style_tags')
        soft=scope.get('style_policy')=='soft' or need.get('children_room_style_preference')
        if soft and need.get('preferred_style_ids'):
            local=need['preferred_style_ids']
        if need.get('children_room_style_preference') and local:
            known={label for sid,name,_ in styles for value in (sid,name) for label in labels(value)}
            local=sorted(labels(local)&known)
        ids=_resolve_labels(local,styles) if local else scope['style_ids']
        if soft:
            from style_policy import soft_need
            need.update(style_policy='soft',preferred_style_ids=ids)
            normalized=soft_need(need)
            normalized['preferred_style_ids']=ids
            need.clear();need.update(normalized)
            continue
        need['domain_style_ids']=ids
        # Normalize all hard-matching channels as well as the SQL pool key.
        # Original authored labels remain in the request and scope receipt.
        if local:need['explicit_appearance']['style_tags']=ids
        for field in ('style','style_tags','tags'):
            if need.get(field):need[field]={'tags':ids} if field=='style' else ids
        # A random style restricts the search domain, not the native certificate
        # protocol. Keep authored hard appearance requirements unchanged.
        if scope['mode']=='random':
            need['style_preferences']=copy.deepcopy(need.get('explicit_appearance',{}))
        need.setdefault('style_preferences',{})['style_tags']=ids
    return result


def _snapshot(index, appearance_index):
    result=[]
    for value in sorted({str(Path(p).resolve()) for p in (index,appearance_index) if p}):
        p=Path(value)
        if any(p.with_name(p.name+s).exists() for s in ('-wal','-shm','-journal')):
            raise ValueError('candidate_pool_snapshot_changed: database has a journal')
        st=p.stat();result.append((value,st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns))
    return tuple(result)


def _clone_json(value, memo=None):
    t=type(value)
    if t in (str,int,float,bool) or value is None:return value
    if memo is None:memo={}
    oid=id(value)
    cached=memo.get(oid)
    if cached is not None:return cached
    if t is dict:
        out={};memo[oid]=out
        for k,v in value.items():out[k]=_clone_json(v,memo)
        return out
    if t is list:
        out=[];memo[oid]=out
        out.extend(_clone_json(v,memo) for v in value)
        return out
    out=copy.deepcopy(value,memo)
    memo[oid]=out
    return out


class CandidatePoolSession:
    """One ranked query per generation; rejections never affect other sessions."""
    def __init__(self,retrieve):
        self.retrieve=retrieve;self.report=None;self.initial={};self.snapshot=None
        self.stats=dict(discovery_queries=0,pool_reuses=0,source_hydration_queries=0)
        self._binding=None

    def save(self,path,*,case_id,request_fingerprint):
        """Atomically persist a successful ranked pool for this exact case/request."""
        if self.report is None or self.report.get('status')!='ok':
            raise ValueError('candidate_pool_successful_session_required')
        if not case_id or not request_fingerprint:
            raise ValueError('candidate_pool_case_and_request_required')
        binding=(case_id,request_fingerprint)
        if self._binding is not None:
            if case_id!=self._binding[0]:raise ValueError('candidate_pool_case_changed')
            if request_fingerprint!=self._binding[1]:raise ValueError('candidate_pool_requirements_changed')
        if _snapshot(self.index,self.appearance_index)!=self.snapshot:
            raise ValueError('candidate_pool_snapshot_changed')
        payload=dict(schema='rhg.candidate_pool_session.v1',case_id=case_id,
            request_fingerprint=request_fingerprint,seed=self.seed,
            index=self.index,appearance_index=self.appearance_index,
            snapshot=self.snapshot,initial=self.initial,report=self.report,stats=self.stats)
        text=json.dumps(payload,ensure_ascii=False,allow_nan=False)+'\n'
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                    prefix=path.name+'.',delete=False) as stream:
                temporary=Path(stream.name);stream.write(text)
            os.replace(temporary,path)
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)
        self._binding=binding

    @classmethod
    def restore(cls,path,retrieve,*,case_id,request_fingerprint,seed,index,appearance_index=None):
        """Load unchanged discovery evidence without making a retrieval query."""
        saved=json.loads(Path(path).read_text(encoding='utf-8'))
        if saved.get('schema')!='rhg.candidate_pool_session.v1':
            raise ValueError('candidate_pool_invalid_snapshot')
        if saved.get('case_id')!=case_id:raise ValueError('candidate_pool_case_changed')
        if saved.get('request_fingerprint')!=request_fingerprint:
            raise ValueError('candidate_pool_requirements_changed')
        if saved.get('seed')!=seed:raise ValueError('candidate_pool_seed_changed')
        if (saved.get('index')!=str(Path(index).resolve()) or
                saved.get('appearance_index')!=(str(Path(appearance_index).resolve()) if appearance_index else None)):
            raise ValueError('candidate_pool_snapshot_changed')
        try:
            stamp=tuple(tuple(row) for row in saved['snapshot'])
            if stamp!=_snapshot(index,appearance_index):raise ValueError('candidate_pool_snapshot_changed')
            if saved['report']['status']!='ok' or not isinstance(saved['initial'],dict):
                raise ValueError('candidate_pool_invalid_snapshot')
            session=cls(retrieve)
            session.seed=seed;session.index=saved['index'];session.appearance_index=saved['appearance_index']
            session.snapshot=stamp;session.initial=saved['initial']
            session.report=saved['report'];session.stats=saved['stats']
            session._binding=(case_id,request_fingerprint)
            return session
        except OSError as exc:
            raise ValueError('candidate_pool_snapshot_changed') from exc
        except (KeyError,TypeError) as exc:
            raise ValueError('candidate_pool_invalid_snapshot') from exc

    def _query(self,index,needs,**kwargs):
        """Keep retrieval failures distinct from successful empty domains."""
        try:
            result=self.retrieve(index,needs,**kwargs)
        except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
            result=dict(status='failed',needs=[],errors=[type(exc).__name__+': '+str(exc)])
        if result.get('status')=='ok' and not result.get('errors'):
            missing={n['entity_id'] for n in needs}-{r.get('entity_id') for r in result.get('needs',[])}
            if not missing:return result
            result=copy.deepcopy(result)
            result.update(status='failed',needs=[],errors=list(result.get('errors',[]))+
                ['candidate_pool_missing_need: '+', '.join(sorted(missing))])
        else:
            result=copy.deepcopy(result)
            result['status']='failed'
        result['errors']=result.get('errors') or ['candidate_pool_query_failed']
        detail=' '.join(str(error) for error in result['errors']).lower()
        transient=any(code in detail for code in ('index_io_timeout','index_query_timeout','timeouterror',
            'timed out','input/output error','[errno 5]','database is locked','database is busy'))
        invalid=any(code in detail for code in ('candidate_pool_','source_hydration_'))
        result['retryable']=not invalid and (bool(result.get('retryable')) or transient)
        return result

    def _extend_exhausted_style_domains(self,index,wanted,exclude_asset_ids,seed,batch_size,appearance_index):
        """Scene style is a preference: once every candidate of a function's
        style domain has been rejected, add that function's cross-style pool
        (ranked closest style first) to this session, once per function.
        Per-item explicit style requirements stay hard."""
        for row in self.report['needs']:
            eid=row['entity_id']
            need=wanted.get(eid)
            # Older saved sessions may contain a failed marker; it is not cacheable evidence.
            if (row.get('style_domain_fallback') or {}).get('status')=='cross_style_fallback_failed':
                row.pop('style_domain_fallback')
            if (need is None or need.get('style_policy')=='soft' or row.get('style_domain_fallback') or not row.get('ranked_assets')
                    or not need.get('domain_style_ids')
                    or (need.get('explicit_appearance') or {}).get('style_tags')):
                continue
            excluded=set(exclude_asset_ids)|set(need.get('exclude_asset_ids',[]))
            if any(h['asset_id'] not in excluded for h in row['ranked_assets']):continue
            probe=dict({k:v for k,v in self.initial[eid].items() if k not in {'exclude_asset_ids','asset_id'}},
                       style_domain_exhausted=True)
            self.stats['cross_style_fallback_queries']=self.stats.get('cross_style_fallback_queries',0)+1
            extra=self._query(index,[probe],seed=seed,batch_size=batch_size,
                exclude_asset_ids=[],appearance_index=appearance_index)
            if extra.get('status')!='ok':return extra
            found=next(r for r in extra['needs'] if r['entity_id']==eid)
            domain_count=len(row['ranked_assets'])
            for key in ('ranked_assets','hits','unresolved_assets'):
                known={h['asset_id'] for h in row.get(key,[])}
                row[key]=row.get(key,[])+[h for h in found.get(key,[]) if h['asset_id'] not in known]
            row['style_domain_fallback']=dict(status='cross_style_fallback_style_domain_exhausted',
                domain_style_ids=list(need['domain_style_ids']),
                style_domain_candidate_count=domain_count,
                cross_style_candidate_count=len(row['ranked_assets'])-domain_count)

    def __call__(self,index,needs,*,seed=0,batch_size=4,exclude_asset_ids=(),appearance_index=None):
        try:
            stamp=_snapshot(index,appearance_index)
            if self.snapshot is not None and stamp!=self.snapshot:
                raise ValueError('candidate_pool_snapshot_changed')
            if self.report is None:
                self.stats['discovery_queries']+=1
                report=self._query(index,needs,seed=seed,batch_size=batch_size,
                    exclude_asset_ids=exclude_asset_ids,appearance_index=appearance_index)
                if _snapshot(index,appearance_index)!=stamp:raise ValueError('candidate_pool_snapshot_changed')
                if report.get('status')=='ok':
                    self.snapshot=stamp;self.seed=seed
                    self.index=str(Path(index).resolve())
                    self.appearance_index=str(Path(appearance_index).resolve()) if appearance_index else None
                    self.initial={n['entity_id']:_clone_json(n) for n in needs}
                    self.report=_clone_json(report)
                return report
            if seed!=self.seed:raise ValueError('candidate_pool_seed_changed')
            hydrate=False
            for need in needs:
                original=self.initial[need['entity_id']]
                clean=lambda n:{k:v for k,v in n.items() if k not in {'exclude_asset_ids','asset_id'}}
                if clean(original)!=clean(need):raise ValueError('candidate_pool_requirements_changed')
                if need.get('asset_id')!=original.get('asset_id'):
                    if original.get('asset_id') or not need.get('asset_id'):raise ValueError('candidate_pool_pin_changed')
                    domain=next(r for r in self.report['needs'] if r['entity_id']==need['entity_id'])
                    if need['asset_id'] not in {r['asset_id'] for r in domain['ranked_assets']}:
                        raise ValueError('source_hydration_outside_candidate_pool')
                    hydrate=True
            if hydrate:
                if not all(n.get('asset_id') for n in needs):raise ValueError('source_hydration_requires_exact_ids')
                self.stats['source_hydration_queries']+=1
                result=self._query(index,needs,seed=seed,batch_size=batch_size,
                    exclude_asset_ids=exclude_asset_ids,appearance_index=appearance_index)
            else:
                self.stats['pool_reuses']+=1
                wanted={n['entity_id']:n for n in needs}
                failure=self._extend_exhausted_style_domains(index,wanted,exclude_asset_ids,seed,batch_size,appearance_index)
                if failure is not None:return failure
                # Filter borrowed rows first: unrequested domains and rejected
                # assets can be large, and never appear in the returned value.
                result=dict(self.report)
                result['needs']=[dict(r) for r in self.report['needs'] if r['entity_id'] in wanted]
                for row in result['needs']:
                    excluded=set(exclude_asset_ids)|set(wanted[row['entity_id']].get('exclude_asset_ids',[]))
                    for key in ('ranked_assets','hits','unresolved_assets'):
                        row[key]=[h for h in row.get(key,[]) if h['asset_id'] not in excluded]
                    row['available_count']=len(row['ranked_assets'])
                    row['excluded_count']=len(excluded)
                    row['status']='candidates_found' if row['ranked_assets'] else 'no_candidates'
                    row['hits_truncated']=len(row['ranked_assets'])>len(row['hits'])
                # Detach the entire returned value together, preserving isolation
                # while avoiding Python copy.deepcopy's per-scalar memo overhead.
                result=_clone_json(result)
            if _snapshot(index,appearance_index)!=stamp:raise ValueError('candidate_pool_snapshot_changed')
            return result
        except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
            return dict(status='failed',needs=[],errors=[type(exc).__name__+': '+str(exc)],retryable=False)
