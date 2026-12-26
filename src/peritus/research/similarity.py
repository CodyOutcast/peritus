"""Bounded original development-signal diagnostics, never a novelty allowance.

Only verified published research artifacts enter this reader. It does not open
private jobs/evaluation, compute new signals, inspect labels or call a provider.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import json
import math

from peritus.engine.screen import rank_ic
from peritus.operations.evaluation_cache import verify_copy
from peritus.research.files import canonical,development_scope
from peritus.research.sandbox import EDGE_DECISIONS_LIMIT,decision_file_limit

MIN_NAMES=5
MIN_DECISIONS=20
MIN_DAYS=2
MIN_COHORT_COVERAGE=.8
REDUNDANCY=.9
MAX_LINE=1024**2
MAX_EXPANDED=256*1024**2
MAX_EDGE_EXPANDED=512*1024**2
MAX_FORMATIONS=40000


def clock(value):
    if not isinstance(value,str):raise ValueError('Original signal clock unavailable')
    result=datetime.fromisoformat(value)
    if result.tzinfo is None:raise ValueError('Signal evidence requires an original aware clock')
    return result.astimezone(timezone.utc)


def unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate original signal JSON field')
        result[key]=value
    return result


def json_value(body):
    def invalid(_):raise ValueError('Nonfinite original signal evidence')
    return json.loads(body,object_pairs_hook=unique,parse_constant=invalid)


def compare(left,right):
    """Merge bounded chronological iterators; keep only two cohorts in memory."""
    left=iter(left);right=iter(right)
    a=next(left,None);b=next(right,None)
    common=points=rejected=constant=0;total=absolute_total=0.;days=set()
    while a is not None and b is not None:
        if a[0]<b[0]:a=next(left,None);continue
        if b[0]<a[0]:b=next(right,None);continue
        names=sorted(a[1].keys()&b[1].keys())
        if len(names)<MIN_NAMES or len(names)/max(len(a[1]),len(b[1]))<MIN_COHORT_COVERAGE:
            rejected+=1
        else:
            correlation=rank_ic([a[1][name] for name in names],[b[1][name] for name in names])
            if correlation is None:constant+=1
            else:
                common+=1;points+=len(names);total+=correlation;absolute_total+=abs(correlation);days.add(a[0].date())
        a=next(left,None);b=next(right,None)
    # Validate remaining original records too; never silently truncate evidence
    # at the first sufficient overlap or ignore a later invalid/private clock.
    for _ in left:pass
    for _ in right:pass
    enough=common>=MIN_DECISIONS and len(days)>=MIN_DAYS
    mean=total/common if enough else None
    absolute_mean=absolute_total/common if enough else None
    redundant=enough and absolute_mean>=REDUNDANCY
    return {'version':'development_signal_similarity_v1',
        'state':'insufficient_overlap' if not enough else 'substantial_redundancy' if redundant else 'no_substantial_redundancy_measured',
        'common_decisions':common,'common_points':points,'common_utc_days':len(days),
        'cohorts_with_insufficient_common_membership':rejected,'constant_cohorts':constant,
        'mean_cross_sectional_rank_correlation':mean,
        'mean_absolute_cross_sectional_rank_correlation':absolute_mean,
        'relationship':'unknown' if not enough else 'same_direction' if mean>=REDUNDANCY else
            'opposite_direction' if mean<=-REDUNDANCY else 'sign_changes_or_mixed' if redundant else 'mixed_or_weaker',
        'criteria':{'minimum_common_names':MIN_NAMES,'minimum_common_decisions':MIN_DECISIONS,
            'minimum_common_utc_days':MIN_DAYS,'minimum_cohort_coverage':MIN_COHORT_COVERAGE,
            'substantial_mean_absolute_rank_correlation':REDUNDANCY},
        'incremental_prediction_required':bool(redundant),'fresh_family_allowance':False,
        'independence_established':False,'profitability_established':False,'trading_authorized':False}


def observations(path,kind,lookback,begins,ends,*,check=None,expanded_limit=None,intervals=None):
    """Extract only causal scores from an original hash-verified gzip stream."""
    if expanded_limit is None:
        expanded_limit=MAX_EXPANDED
    size=count=0;previous=None
    with gzip.open(path,'rb') as source:
        while body:=source.readline(MAX_LINE+1):
            size+=len(body)
            if len(body)>MAX_LINE or size>expanded_limit:raise ValueError('Original signal stream exceeds the bounded reader')
            if check is not None and size//(4*1024**2)!=(size-len(body))//(4*1024**2):check()
            value=json_value(body)
            if not isinstance(value,dict):raise ValueError('Original signal record must be an object')
            if kind=='factor_screen':
                if not value.get('cohort'):continue
                scores=value['cohort']
            else:
                if value.get('type')!='formation' or value.get('stream')!='normal' or value.get('lookback_minutes')!=lookback:continue
                signal=value.get('cohort_signal',{})
                if not isinstance(signal,dict):raise ValueError('Original signal projection must be an object')
                if signal.get('version')!='causal_cohort_signal_v1':continue
                scores=signal.get('scores')
            if not scores:continue
            if not isinstance(scores,list) or len(scores)>300:raise ValueError('Original signal cohort exceeds the capture bound')
            when=clock(value['decision_at'])
            if not begins<=when<ends or previous is not None and when<=previous:
                raise ValueError('Original signal clock escapes development scope or chronology')
            if intervals and not any(w['begins_at']<=when<w['ends_at'] for w in intervals):
                raise ValueError('Original signal clock lies on an excluded development day')
            previous=when;cohort={}
            for point in scores:
                if not isinstance(point,dict) or not {'mint','score'}<=point.keys():
                    raise ValueError('Original signal member/score unavailable')
                name=point['mint'];score=point['score']
                if (not isinstance(name,str) or not 1<=len(name)<=64 or name in cohort
                    or type(score) not in (int,float) or abs(score)>1e100 or not math.isfinite(score)):
                    raise ValueError('Original signal member/score is invalid or duplicated')
                cohort[name]=score
            count+=1
            if count>MAX_FORMATIONS:raise ValueError('Original signal formations exceed the bounded reader')
            yield when,cohort


def original_coverage(manifest,begins,ends,assigned):
    """Compare an audited sample with its actual assigned days. Keep the legacy reader."""
    coverage=manifest['acceptance']
    if coverage.get('historical_quality') is not None:
        from peritus.research.calendar import windows
        from peritus.research.historical_quality import validate
        from peritus.research.gates import development_coverage
        from peritus.research.policy import load_policy
        validate(manifest)
        if (not assigned or windows(coverage['evidence_windows'])!=assigned or
                not assigned[0]['begins_at']<=begins<ends<=assigned[-1]['ends_at']):
            raise ValueError('Original signal differs from its assigned development days')
        # A partial original is readable, but cannot establish complete overlap.
        return (begins==assigned[0]['begins_at'] and ends==assigned[-1]['ends_at']
            and development_coverage(coverage,load_policy()))
    quality=coverage.get('quality_counts')
    expected=int((ends-begins).total_seconds()/60)
    return (all(type(coverage.get(name)) is int for name in ('rounds','expected_rounds','missing_rounds','unverified_remote_artifacts'))
        and coverage['rounds']==coverage['expected_rounds']==expected and coverage['missing_rounds']==0
        and coverage['unverified_remote_artifacts']==0 and not manifest.get('coverage_gaps',[])
        and isinstance(quality,dict) and not any(quality.get(name,0) for name in
            ('unobserved_selected_states','unusable_selected_states','unreviewed_selected_states')))


async def published(conn,settings,identity):
    """Original report plus manifest and stream; no private table/file fallback."""
    from peritus.research.tools import report,published_run
    from peritus.research.jobs import read_json
    from peritus.research.run import check_resources
    row=await published_run(conn,identity)
    if row['finished_at'] is None:raise ValueError('Original completed signal timestamp unavailable')
    batch=await (await conn.execute('SELECT starts_at,development_end FROM research_batch WHERE id=%s',(row['batch_id'],))).fetchone()
    if batch is None:raise ValueError('Original signal needs its counted development batch')
    artifacts={}
    decision_limit=decision_file_limit(row['config'])
    for name in ('manifest.json','decisions.jsonl.gz'):
        original=await (await conn.execute('SELECT * FROM research_artifact WHERE run_id=%s AND name=%s',(identity,name))).fetchone()
        if original is None:raise ValueError('Original published signal artifact unavailable')
        maximum=128*1024**2 if name=='manifest.json' else decision_limit
        if not 0<original['byte_size']<=maximum:raise ValueError('Original published signal artifact exceeds its bound')
        artifacts[name]=original
    def read():
        check_resources(settings)
        artifact=artifacts['manifest.json']
        path=verify_copy(settings.data_dir,artifact['relative_path'],artifact,('research/runs/'+str(identity),))
        manifest=read_json(path,128*1024**2)
        if (not isinstance(manifest,dict) or manifest.get('schema_version')!=2 or not development_scope(manifest)
            or manifest.get('dataset_hash')!=row['dataset_hash'] or manifest.get('source_hash')!=row['source_hash']
            or hashlib.sha256(canonical({k:v for k,v in manifest.items() if k!='dataset_hash'})).hexdigest()!=row['dataset_hash']
            or manifest.get('acceptance',{}).get('integrity')!='passed'):
            raise ValueError('Original signal manifest identity or development scope changed')
        acceptance=manifest['acceptance'];begins=clock(acceptance['period_start']);ends=clock(acceptance['period_end'])+timedelta(minutes=1)
        if not begins<ends<=datetime.now(timezone.utc):raise ValueError('Original signal scope must be observed development')
        if manifest['scope']=='development_observed_cohort' and not batch['starts_at']<=begins<ends<=batch['development_end']:
            raise ValueError('Calibration or out-of-batch signals are not development novelty evidence')
        return manifest,begins,ends
    manifest,begins,ends=await asyncio.to_thread(read)
    assigned=None
    if manifest['acceptance'].get('historical_quality') is not None:
        from peritus.research.calendar import batch_windows
        assigned=await batch_windows(conn,row['batch_id'],'development')
    complete=original_coverage(manifest,begins,ends,assigned)
    if manifest['scope']=='supplied_exposed_development':
        from peritus.research.historical_acceptance import verify_publication
        origin=manifest['supplied_acceptance']
        export=await (await conn.execute('SELECT * FROM historical_export WHERE export_hash=%s',(origin['export_sha256'],))).fetchone()
        if export is None:raise ValueError('Original supplied signal acceptance unavailable')
        verify_publication(export)
        if (origin['original_dataset_hash']!=export['dataset_hash'] or origin['original_source_hash']!=export['source_hash']
            or origin['original_manifest_sha256']!=export['files']['manifest.json']['sha256']
            or export['report']['supplied_history']['state']!='accepted_for_retrospective_development'
            or not export['begins_at']<=begins<ends<=export['ends_at']):
            raise ValueError('Original supplied signal scope or acceptance differs')
    clear=await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(begins,ends))).fetchone()
    if not clear['clear']:raise ValueError('Protected financial periods cannot enter signal novelty evidence')
    _,_,report_hash=await report(conn,settings,identity)
    def signal_path():
        check_resources(settings);artifact=artifacts['decisions.jsonl.gz']
        return verify_copy(settings.data_dir,artifact['relative_path'],artifact,('research/runs/'+str(identity),))
    path=await asyncio.to_thread(signal_path)
    return {'path':path,'kind':row['kind'],'lookback':row['config']['lookback_minutes'],'begins':begins,'ends':ends,
        'expanded_limit':MAX_EDGE_EXPANDED if decision_limit==EDGE_DECISIONS_LIMIT else MAX_EXPANDED,
        'original_coverage_complete':bool(complete),'intervals':assigned,
        'original':{'run_id':str(identity),'variant_id':str(row['variant_id']),'batch_id':str(row['batch_id']),
            'config_hash':row['config_hash'],'source_hash':row['source_hash'],'dataset_hash':row['dataset_hash'],
            'report_sha256':report_hash,'manifest_sha256':artifacts['manifest.json']['sha256'],
            'signal_sha256':artifacts['decisions.jsonl.gz']['sha256'],'finished_at':row['finished_at'].isoformat(),
            'scope':manifest['scope'],'begins_at':begins.isoformat(),'ends_at':ends.isoformat()}}


async def compare_published(conn,settings,left_id,right_id):
    from peritus.research.run import check_resources
    left=await published(conn,settings,left_id);right=await published(conn,settings,right_id)
    def calculate():
        def stream(value):
            return observations(value['path'],value['kind'],value['lookback'],value['begins'],value['ends'],
                check=lambda:check_resources(settings),expanded_limit=value['expanded_limit'],intervals=value.get('intervals'))
        check_resources(settings)
        return compare(stream(left),stream(right))
    result=await asyncio.to_thread(calculate)
    return result|{'originals':[left['original'],right['original']],'scope':'original_published_development_signals',
        'private_periods_disclosed':False,'new_signal_compute_performed':False}
