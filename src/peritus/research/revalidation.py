"""Original fixed-rule checks and complete-library selection, never activation."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal,localcontext
import hashlib
from pathlib import Path
import shutil
import tempfile
import uuid

from psycopg.types.json import Jsonb

from peritus.research.files import canonical,checksum
from peritus.research.revalidation_spec import RevalidationSpec


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def latest_end(now):
    if now.tzinfo is None:raise ValueError('UTC clock required')
    # Two-minute settlement buffer includes the midnight boundary. Never select
    # a partially completed date or silently shorten an original assignment.
    return (now.astimezone(timezone.utc)-timedelta(minutes=2)).replace(hour=0,minute=0,second=0,microsecond=0)


async def catalog(pool,spec):
    from peritus.research.evaluate import assigned_catalog
    from peritus.research.finalists import disclose,window_lock
    if datetime.now(timezone.utc)<spec.ends_at+timedelta(minutes=2):raise ValueError('Recent period is unsettled')
    async with pool.connection() as conn:
        async with window_lock(conn):
            async with conn.transaction():await disclose(conn,spec.warmup_start,spec.ends_at)
            value=await assigned_catalog(conn,spec)
            return value['records'],value['gaps']


def decimal(value):
    if not isinstance(value,(str,int)) or isinstance(value,bool):raise ValueError('Exact decimal account values required')
    number=Decimal(value)
    if not number.is_finite() or abs(number)>Decimal('1e40'):raise ValueError('Invalid account quantity')
    return number


def daily_returns(summary,spec):
    daily=summary.get('daily',[])
    expected=[(spec.begins_at+timedelta(days=i)).date().isoformat() for i in range(7)]
    if len(daily)!=7 or [r.get('utc_date') for r in daily]!=expected:
        raise ValueError('All seven original daily closes are required')
    initial=decimal(summary['initial_cash_account'])
    if initial<=0:raise ValueError('Positive original account basis required')
    previous=initial;recent=Decimal(0)
    for i,point in enumerate(daily):
        nav,change=decimal(point['closing_nav_account']),decimal(point['change_account'])
        if nav<0 or nav-previous!=change:raise ValueError('Original daily cash/NAV arithmetic differs')
        if i>=4:recent+=change
        previous=nav
    pnl=decimal(summary['modeled_net_pnl_account'])
    if previous!=decimal(summary['ending_liquidation_nav_account']) or previous-initial!=pnl:
        raise ValueError('Original daily result does not reconcile')
    return pnl/initial,recent/initial


def assess(report,spec,*,job_id,report_hash):
    """Consumes an independently verified original engine report, not model text.

    The last three days are the subset of this same continuous seven-day book;
    no new cash reset or cherry-picked trade closes at the subset boundary.
    """
    if (report['kind']!='fixed_revalidation' or report['spec']!=spec.model_dump(mode='json')
        or report['config_hash']!=spec.strategy_config_hash or report['source_hash']!=spec.source_hash
        or report['qualification_eligible'] is not False or report['trading_authorized'] is not False
        or digest(report)!=report_hash):raise ValueError('Revalidation report original identity rejected')
    summary=report['summary'];missing=list(summary['insufficient_reasons']);failed=[]
    gate=summary.get('numeric_gate') or {}
    missing+=gate.get('insufficient_reasons',[]);failed+=gate.get('failed_reasons',[])
    if gate.get('outcome')!='passed' and not missing and not failed:missing.append('numeric_gate_unavailable')
    base=summary['cases']['baseline']['books']['candidate']['summary']
    from peritus.engine.study import CASE_NAMES
    stress={name:summary['cases'].get(name,{}).get('books',{}).get('candidate',{}).get('summary') for name in CASE_NAMES[1:]}
    numbers={}
    if base is None or any(value is None for value in stress.values()):missing.append('no_recent_book_or_mandatory_stress_observations')
    else:
        try:
            with localcontext() as context:
                context.prec=64
                net,recent=daily_returns(base,spec)
                stress_returns={name:daily_returns(value,spec)[0] for name,value in stress.items()}
                stressed=min(stress_returns.values())
            if recent<=0:failed.append('nonpositive_recent_three_day_net_return')
            if stressed<=0:failed.append('nonpositive_stressed_seven_day_net_return')
            # Deliberate unsellability/liquidity-loss treatments can retain
            # synthetic stranded units. Their conservative zero recovery stays
            # in NAV; do not erase those losses or require a fabricated exit.
            if base['positions']:missing.append('baseline_unresolved_inventory')
            fraction=base['maximum_drawdown_fraction']
            loss,peak=int(fraction['loss_units']),int(fraction['peak_units'])
            limit=spec.bindings()['candidate'].maximum_drawdown_bps
            if not 0<=loss<=peak or peak<=0:raise ValueError('Invalid original drawdown basis')
            if loss*10000>=peak*limit:failed.append('released_drawdown_limit_breached')
            numbers={'net_return_7d':str(net),'net_return_3d':str(recent),'stress_net_return_7d':str(stressed),
                'stress_returns_7d':{name:str(value) for name,value in stress_returns.items()},
                'maximum_drawdown_fraction':base['maximum_drawdown_fraction'],'trade_statistics':base['trade_statistics'],
                'approved_drawdown_limit':str(Decimal(limit)/10000),
                'initial_cash_account':base['initial_cash_account'],'modeled_net_pnl_account':base['modeled_net_pnl_account']}
        except (ValueError,KeyError):missing.append('seven_daily_closes_unavailable_or_inconsistent')
    from peritus.research.qualification import comparison_risk_manifest
    # These determine selection within the same aggregate token allocation;
    # they are frozen strategy rules, not a different cash/cost/risk envelope.
    budget=comparison_risk_manifest(spec.bindings()['candidate'])
    comparison={'version':'fixed_library_comparison_v1','dataset_hash':report['comparison_dataset_hash'],
        'begins_at':spec.begins_at.isoformat(),'ends_at':spec.ends_at.isoformat(),'source_hash':spec.source_hash,
        'policy_hash':spec.policy.digest,'stress_case':'minimum_mandatory_stress_cases_v1','risk_budget_hash':digest(budget)}
    missing=sorted(set(missing));failed=sorted(set(failed))
    eligible=not missing and not failed
    return {'version':'fixed_revalidation_assessment_v1','job_id':str(job_id),'release_id':str(spec.release_id),
        'release_hash':spec.release_hash,'source_hash':spec.source_hash,'config_hash':spec.strategy_config_hash,
        'dataset_hash':report['dataset_hash'],'report_hash':report_hash,'spec_hash':spec.digest,
        'begins_at':spec.begins_at.isoformat(),'ends_at':spec.ends_at.isoformat(),'policy_hash':spec.policy.digest,
        'comparison':comparison,'comparison_hash':digest(comparison),'risk_budget_hash':digest(budget),
        'eligible':eligible,'outcome':'insufficient_evidence' if missing else 'rejected' if failed else 'eligible',
        'missing_reasons':missing,'failed_reasons':failed,'numbers':numbers,
        'scope':'original_fixed_rule_revalidation','activation':False,'trading_authorized':False}


async def record(conn,job,result):
    spec=RevalidationSpec.model_validate(job['revalidation_spec'])
    old=await (await conn.execute('SELECT * FROM strategy_revalidation WHERE job_id=%s',(job['id'],))).fetchone()
    if old:
        if (old['assessment_hash']!=digest(old['assessment']) or old['report_hash']!=result['report_hash']
            or old['assessment']['release_hash']!=spec.release_hash or old['assessment']['spec_hash']!=spec.digest):
            raise ValueError('Original fixed-rule assessment differs')
        return old['assessment']
    value=assess(result['report'],spec,job_id=job['id'],report_hash=result['report_hash'])
    await conn.execute('''INSERT INTO strategy_revalidation(job_id,release_id,ends_at,report_hash,assessment,assessment_hash)
        VALUES(%s,%s,%s,%s,%s,%s)''',(job['id'],spec.release_id,spec.ends_at,result['report_hash'],Jsonb(value),digest(value)))
    return value


async def enqueue(conn,settings,release_id,*,now=None,scheduled=False):
    """Trusted evaluator freezes one exact release/date into the existing queue."""
    from peritus.research import releases
    from peritus.research.jobs import directory,path
    now=now or datetime.now(timezone.utc);end=latest_end(now);engineering_hash=None
    if scheduled:
        from peritus.operations.research_control import identities
        source,auditor=identities(settings.config_file.parent.parent)
        reasons=(await (await conn.execute('SELECT research_enable_blockers(%s,%s) AS value',(source,auditor))).fetchone())['value']
        enabled=(await (await conn.execute('SELECT research_running FROM control WHERE singleton')).fetchone())['research_running']
        if reasons or not enabled:raise RuntimeError('Automatic fixed-rule requests require current source/data/operator admission')
        engineering_hash=source
    row=await (await conn.execute('''SELECT r.*,q.batch_id,q.finalist_id,b.policy,run.config AS source_spec
      FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id JOIN research_batch b ON b.id=q.batch_id
      JOIN finalist_commitment f ON f.id=q.finalist_id JOIN research_run run ON run.id=f.source_run_id WHERE r.id=%s''',(release_id,))).fetchone()
    if not row:raise ValueError('Unknown original eligible release')
    releases.verify(row)
    original=row['manifest'];selected=original['configuration'];source=row['source_spec']
    role=selected.get('selection_role','candidate')
    spec=RevalidationSpec(release_id=row['id'],release_hash=row['manifest_hash'],source_hash=row['source_hash'],
        strategy_config_hash=row['config_hash'],period_end=end,policy=row['policy'],source_spec=source,candidate_role=role)
    old=await (await conn.execute("SELECT id,revalidation_spec FROM research_run_job WHERE release_id=%s AND ends_at=%s",(release_id,end))).fetchone()
    if old:
        if old['revalidation_spec']!=spec.model_dump(mode='json'):raise ValueError('Original daily request cannot change')
        return old['id']
    artifact=original['source_artifact'];relative='research/requests/'+row['source_hash']+'/source.tar.gz'
    source_file=path(settings,artifact['relative_path'])
    if source_file.stat().st_size!=artifact['byte_size'] or checksum(source_file)!=row['source_hash']:
        raise ValueError('Original release source must be restored before revalidation')
    folder=directory(settings,'research/requests/'+row['source_hash']);target=path(settings,relative)
    if not target.exists():
        with tempfile.TemporaryDirectory(prefix='.revalidation-source-',dir=folder) as scratch:
            temporary=Path(scratch)/'source.tar.gz';shutil.copyfile(source_file,temporary)
            if checksum(temporary)!=row['source_hash']:raise ValueError('Original source changed during staging')
            from peritus.research.evaluate import durable,fsync_dir
            import os
            durable(Path(scratch));os.replace(temporary,target);fsync_dir(folder)
    if checksum(target)!=row['source_hash']:raise ValueError('Existing requested source identity differs')
    identity=uuid.uuid5(row['id'],'fixed-revalidation-v1/'+end.isoformat())
    await conn.execute('''INSERT INTO research_run_job(id,variant_id,batch_id,period,config_hash,source_hash,source_path,
      begins_at,ends_at,ready_at,release_id,revalidation_spec,engineering_hash) VALUES(%s,%s,%s,'revalidation',%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT DO NOTHING''',(identity,row['variant_id'],row['batch_id'],row['config_hash'],row['source_hash'],relative,
        spec.begins_at,end,end+timedelta(minutes=2),release_id,Jsonb(spec.model_dump(mode='json')),engineering_hash))
    from peritus.operations.job_archive import register
    await register(conn,settings,identity,'source',('source.tar.gz',))
    return identity


LIBRARY_SQL='''SELECT r.id,r.variant_id,r.manifest_hash,r.source_hash,r.config_hash,
      r.manifest->'policy' AS policy,q.report->'qualification_eligible' AS qualified,
      a.assessment,a.assessment_hash,a.created_at AS checked_at,a.ends_at,j.state AS job_state,j.attempt,j.error_code
      FROM strategy_release r JOIN strategy_qualification q ON q.book_id=r.book_id
      LEFT JOIN research_run_job j ON j.release_id=r.id AND j.ends_at=%s AND j.period='revalidation'
      LEFT JOIN strategy_revalidation a ON a.job_id=j.id ORDER BY r.id'''


async def library_status(conn,policy,now):
    """All immutable releases, including failures/missing results; never LIMIT.

    Only the display layer may truncate rows. The replacement decision may not
    silently omit a better candidate or an incumbent behind a display limit.
    """
    rows=await (await conn.execute(LIBRARY_SQL,(latest_end(now),))).fetchall()
    return library_projection(rows,policy,now)


def library_projection(rows,policy,now):
    """Same full-library identity/freshness rules for async research and owner handover."""
    result=[]
    for row in rows:
        reasons=[];value=row['assessment']
        if row['policy']!=policy.model_dump():reasons.append('frozen_policy_differs')
        if row['qualified'] is not True:reasons.append('original_qualification_unavailable')
        if value is None:reasons.append('current_daily_revalidation_unavailable')
        else:
            if digest(value)!=row['assessment_hash'] or any(value[key]!=row[column] for key,column in
                [('release_hash','manifest_hash'),('source_hash','source_hash'),('config_hash','config_hash')]):
                raise ValueError('Original revalidation assessment identity differs')
            if not timedelta(0)<=now-row['checked_at']<=timedelta(hours=policy.evidence_max_age_hours):reasons.append('revalidation_stale')
            if not timedelta(0)<=now-row['ends_at']<=timedelta(hours=policy.evidence_max_age_hours):reasons.append('recent_window_stale')
            reasons+=value['missing_reasons']+value['failed_reasons']
            if value['eligible'] is not True and not reasons:reasons.append('revalidation_not_eligible')
        from peritus.research.job_fence import RETRYABLE
        terminal=(row['job_state'] in ('completed','cancelled') or row['job_state']=='technical_failure'
            and (row['attempt']>=2 or row['error_code'] not in RETRYABLE))
        result.append({'release_id':str(row['id']),'variant_id':str(row['variant_id']),
            'eligible':not reasons,'reasons':sorted(set(reasons)),'assessment':value,
            'checked_at':row['checked_at'],'ends_at':row['ends_at'],'job_state':row['job_state'],'job_terminal':terminal})
    return result


def selection_candidates(library,policy,*,switching_costs):
    """Costs come from a trusted handover/wallet assessment, never the model.

    Daily eligibility needs no switch estimate. Weekly recommendations do; an
    absent cost assessment cannot silently become a zero-cost replacement.
    """
    from peritus.research.selection import Candidate
    result=[];unavailable=[]
    for item in library:
        if not item['eligible']:continue
        if item['release_id'] not in switching_costs:
            unavailable.append(item['release_id']);continue
        value=item['assessment'];n=value['numbers'];stats=n['trade_statistics'];fraction=n['maximum_drawdown_fraction']
        with localcontext() as context:
            context.prec=64
            dd=decimal(fraction['loss_units'])/decimal(fraction['peak_units'])
        cost=decimal(switching_costs[item['release_id']])
        if cost<0:raise ValueError('Switching cost cannot be negative')
        result.append(Candidate(item['release_id'],True,item['checked_at'],item['ends_at'],value['comparison_hash'],value['risk_budget_hash'],
            stats['n'],stats['mints'],decimal(n['stress_net_return_7d']),decimal(n['net_return_3d']),dd,
            decimal(n['approved_drawdown_limit']),cost,sqn_7d=stats['sqn'],positive_trade_day_fraction=stats['positive_trade_day_fraction'],
            account_currency='SOL',drawdown_fraction=(int(fraction['loss_units']),int(fraction['peak_units']))))
    return result,unavailable


async def review(conn,settings,now,policy,*,incumbent=None,switching_costs=None):
    """Current library entry stops are immediate; weekly changes are proposals.

    Until the funded wallet/activation adapter supplies its original incumbent
    and handover costs, callers omit them and proposals remain explicitly denied.
    """
    from peritus.research.selection import choose
    library=await library_status(conn,policy,now)
    current=next((item for item in library if item['release_id']==incumbent),None)
    weekly=now.weekday()==0 and (now.hour,now.minute)>=(3,20)
    candidates,costs_missing=selection_candidates(library,policy,switching_costs=switching_costs or {})
    if incumbent and (current is None or not current['eligible']):
        decision={'action':'stop_entries','candidate':None,'reason':'incumbent_failed_stale_or_missing','activation':False}
    elif costs_missing:
        decision={'action':'keep' if incumbent else 'cash','candidate':incumbent,'reason':'trusted_handover_costs_missing','activation':False}
    else:decision=choose(candidates,incumbent,now,policy,weekly_review=weekly)
    return {'version':'fixed_library_review_v1','scope':'research_only','period_end':latest_end(now).isoformat(),
        'library_size':len(library),'eligible':sum(item['eligible'] for item in library),
        'decision':decision,'switching_costs_missing':costs_missing,
        'library':[{'release_id':item['release_id'],'variant_id':item['variant_id'],'eligible':item['eligible'],
            'reasons':item['reasons'],'job_state':item['job_state'],'job_terminal':item['job_terminal'],
            'assessment_hash':digest(item['assessment']) if item['assessment'] else None} for item in library],
        'weekly_review':weekly,'trading_authorized':False}


async def snapshot_week(conn,policy,summary,now):
    if (not summary['weekly_review'] or any(not item['job_terminal'] for item in summary['library'])):return False
    week=(now-timedelta(days=now.weekday())).date()
    row=await (await conn.execute('''INSERT INTO strategy_review(week_start,policy_hash,summary) VALUES(%s,%s,%s)
      ON CONFLICT(week_start) DO NOTHING RETURNING week_start''',(week,policy.digest,Jsonb(summary)))).fetchone()
    return row is not None


async def publication_review(conn,settings):
    """The last late-Monday result can seal the same once-only weekly record."""
    from peritus.research.policy import load_policy
    now=datetime.now(timezone.utc)
    if now.weekday()!=0 or (now.hour,now.minute)<(3,20):return
    policy=load_policy(settings.config_file.parent)
    summary=await review(conn,settings,now,policy)
    await snapshot_week(conn,policy,summary,now)
