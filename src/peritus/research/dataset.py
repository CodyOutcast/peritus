"""Freeze an observed-cohort dataset; replay membership from recorded evidence."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
import os
from pathlib import Path

import polars as pl

from peritus.data.snapshots import choose_admissions,decode_batches,policy_hash,quote_marks,admission_rows,quantitative_fields
from peritus.data.activity import activity_rows,same_activity
from peritus.data.capture import scout_rows
from peritus.data.solana import Decoder
from peritus.data.execution import ExecutionDecoder
from peritus.data.token_extensions import review_pool
from peritus.research.files import canonical,checksum,private_artifact,write_json

STATE_FIELDS=('pool','mint','quote_mint','slot','available_at','valid','error','base_reserve','quote_reserve',
              'virtual_quote_reserve','effective_quote_reserve','base_decimals','spot_quote')
# Streaming, uncompressed bytes, not an in-memory allocation. The measured v2
# quote-bearing layout needs ~6.4 GiB for 300 full states across seven days;
# the required 21 observed days need ~19.2 GiB. Compressed-file, disk/copy,
# worker memory and execution-time bounds remain independent.
MAXIMUM_COMPACT_BYTES=32*1024**3


def stamp(value):
    result=datetime.fromisoformat(value) if isinstance(value,str) else value
    if result.tzinfo is None:raise ValueError('Evidence timestamp has no timezone')
    return result.astimezone(timezone.utc)


def checked_source(root,source):
    path=private_artifact(root,source['relative_path'])
    if checksum(path)!=source['sha256']:raise ValueError('Source artifact checksum mismatch')
    if path.stat().st_size!=source['byte_size']:raise ValueError('Source artifact size mismatch')
    return path


def extract_round(root,record,decoder,execution_decoder=None):
    """Fail closed on corrupt financial fields, admission or parent provenance."""
    raw=record['raw'];path=checked_source(root,raw)
    with gzip.open(path,'rt') as stream:
        receipts=[json.loads(line) for line in stream if line.strip()]
    if len(receipts)!=1 or raw['row_count']!=1:raise ValueError('Unexpected snapshot receipt count')
    receipt=receipts[0];p=receipt['payload']
    if stamp(p['due_at'])!=record['due_at'] or stamp(p['decided_at'])!=record['decided_at']:
        raise ValueError('Round catalog clocks differ from raw evidence')
    if stamp(receipt['received_at'])<stamp(p['decided_at']) or stamp(p['decided_at'])<stamp(p['due_at']):
        raise ValueError('Snapshot evidence is backdated')
    if p['policy']['snapshot_seconds']!=60:raise ValueError('Unsupported sampling cadence')
    version=policy_hash(p['policy'])
    selected,reasons=choose_admissions(p['candidates'],p['decided_at'],p['policy'])
    membership_matches=(hashlib.sha256(canonical(selected)).hexdigest()==record['selected_pools_sha256']
        if 'selected_pools_sha256' in record else selected==record['selected_pools'])
    if version!=record['policy_version'] or not membership_matches:
        raise ValueError('Recorded admission does not replay')
    if len(selected)>p['policy']['capacity']:raise ValueError('Capture capacity exceeded')
    normalized={}
    proofs=[raw]
    for source in record['derived']:
        name=source['kind']
        if name in normalized:raise ValueError('Duplicate derived artifact kind')
        rows=pl.read_parquet(checked_source(root,source)).to_dicts()
        if len(rows)!=source['row_count']:raise ValueError('Derived row count mismatch')
        if any(row['raw_artifact']!=raw['id'] for row in rows):raise ValueError('Derived parent mismatch')
        normalized[name]=rows;proofs.append(source)
    states=decode_batches(p['markets'],p['batches'],decoder,p['decided_at'])
    expected={row['pool']:row for row in states}
    actual={row['pool']:row for row in normalized.get('pool_snapshots',[])}
    if len(actual)!=len(normalized.get('pool_snapshots',[])) or set(actual)!=set(expected):
        raise ValueError('Missing or duplicated normalized pools')
    compact=[];versions=set();candidates={};compact_by_pool={}
    for candidate in p['candidates']:candidates.setdefault(candidate['pool'],candidate)
    execution_decoder=execution_decoder or ExecutionDecoder(amm=decoder.amm)
    execution_program=execution_decoder.program_state(p.get('program_state'))
    execution_program.update(raw_artifact=raw['id'],raw_sha256=raw['sha256'])
    v2=p['policy']['name']=='sol-depth-activity-followup-v2'
    if v2:
        scouts=scout_rows(p['scout_markets'],p['scout_batches'],p['discovery'],decoder)
        expected_scout=[{k:s[k] for k in ('pool','mint','quote_mint','slot','available_at','valid','quote_reserve','error')}|
            {'metadata_json':json.dumps(s['metadata'],sort_keys=True),'raw_artifact':raw['id']} for s in scouts]
        if normalized.get('pool_scout',[])!=expected_scout:raise ValueError('Scout evidence mismatch')
        if not same_activity(normalized.get('pool_activity',[]),[r|{'raw_artifact':raw['id']} for r in activity_rows(p['activity_batches'])]):
            raise ValueError('Activity evidence mismatch')
    accounts={key:account for batch in p['batches'] for key,account in zip(batch['keys'],batch['response']['value'],strict=True)}
    graduated={row['pool']:row['graduated_at'] for row in p['candidates']}
    for pool,state in expected.items():
        row=actual[pool]
        if any(row.get(key)!=state.get(key) for key in STATE_FIELDS):
            raise ValueError('Normalized state differs from chain accounts')
        if row['raw_sha256']!=raw['sha256'] or row['selected']!=(pool in selected):
            raise ValueError('Normalized state provenance/admission mismatch')
        if json.loads(row['metadata_json'])!=state['metadata']:raise ValueError('Token/pool controls differ from raw evidence')
        if stamp(row['available_at'])!=stamp(p['decided_at']):raise ValueError('State availability mismatch')
        versions.add(row['decoder_version'])
        details=state['metadata']
        review=review_pool(accounts,row['mint'],details.get('base_vault'),details.get('quote_vault'))
        # Raw artifact hashes already bind every account byte. Keep only the
        # extension IDs/reasons here, rather than copying three verbose account
        # reviews into every minute of every pool's compact research history.
        token_review={'extension_types':{name:[entry['type'] for entry in review[name]['extensions']]
            for name in ('mint','base_vault','quote_vault')},
            'reasons':{name:review[name]['reasons'] for name in ('mint','base_vault','quote_vault') if review[name]['reasons']}}
        compact.append({key:row.get(key) for key in STATE_FIELDS}|{
            'selected':row['selected'],'graduated_at':graduated[pool],
            'controls_reviewed':review['supported'],'token_review':token_review,
            'execution':execution_decoder.pool_state(state,accounts,execution_program,review['supported'])})
        compact_by_pool[pool]=compact[-1]
        if v2:
            candidate=candidates[pool]
            if not candidate['full_fresh'] or candidate['controls_supported']!=review['supported']:
                raise ValueError('Capture controls differ from authenticated account evidence')
            compact[-1]['activity']=candidate['activity']
    expected_admissions=admission_rows(p,selected,reasons,raw['id'])
    if normalized.get('capture_admission',[])!=expected_admissions:raise ValueError('Admission artifact differs from frozen inputs')
    slot=max((row.get('slot') or 0 for row in states),default=0)
    slot=max(slot,(p.get('program_state') or {}).get('context',{}).get('slot',0))
    marks=quote_marks(p.get('marks_body'),slot,p['policy']['quote_mark_max_slot_lag'])
    if v2:
        for pool,state in expected.items():
            fields=quantitative_fields(state,marks,graduated[pool])
            if any(actual[pool].get(k)!=v for k,v in fields.items()):
                raise ValueError('Quantitative fields differ from raw account evidence')
            compact_by_pool[pool].update(fields)
    mark_rows=normalized.get('quote_marks',[])
    if len(mark_rows)!=1 or json.loads(mark_rows[0]['marks_json'])!=marks or stamp(mark_rows[0]['available_at'])!=stamp(p['decided_at']):
        raise ValueError('Reference mark artifact mismatch')
    return ({'due_at':p['due_at'],'available_at':p['decided_at'],'selected_pools':selected,
        'candidate_count':len(p['candidates']),'policy_version':version,'observations':compact,'marks':marks,
        'execution_program':execution_program},
        proofs,versions)


async def catalog(pool,hours,now=None,*,period_start=None,period_end=None,evidence_windows=None):
    from peritus.research.finalists import window_lock,disclose
    if not 1<=hours<=504:raise ValueError('Dataset window must be between one hour and twenty-one days')
    cutoff=(now or datetime.now(timezone.utc))-timedelta(minutes=2)
    if evidence_windows is not None:
        from peritus.research.calendar import windows
        assigned=windows(evidence_windows,hours)
        if period_start is not None or period_end is not None or any(w['ends_at']>cutoff for w in assigned):
            raise ValueError('Invalid or unsettled actual evidence intervals')
        result=[];gaps=[]
        for window in assigned:
            rows,missing=await catalog(pool,int((window['ends_at']-window['begins_at']).total_seconds()/3600),now,
                period_start=window['begins_at'],period_end=window['ends_at'])
            # Use the existing native evaluator's membership-hash contract.
            # Repeating 200 addresses per minute would exceed the bounded
            # 14/21-day private catalog; the raw receipt still binds all names.
            for row in rows:
                row['selected_pools_sha256']=hashlib.sha256(canonical(row.pop('selected_pools'))).hexdigest()
            result.extend(rows)
            for gap in missing:
                if gap not in gaps:gaps.append(gap)
        return result,gaps
    bounded=period_start is not None or period_end is not None
    if bounded and (period_start is None or period_end is None or period_start.tzinfo is None or period_end.tzinfo is None
        or period_end<=period_start or period_end-period_start!=timedelta(hours=hours)
        or period_end>cutoff):raise ValueError('Invalid or unsettled fixed development window')
    if bounded:cutoff=min(cutoff,period_end-timedelta(microseconds=1))
    async with pool.connection() as conn:
        async with window_lock(conn):
            async with conn.transaction():
                last=await (await conn.execute('SELECT max(due_at) AS last FROM snapshot_round WHERE decided_at<=%s AND (%s::timestamptz IS NULL OR due_at<%s)',(cutoff,period_end,period_end))).fetchone()
                if last['last'] is None:raise ValueError('No closed snapshot history is available')
                start=period_start if bounded else last['last']-timedelta(hours=hours)
                # Persist before returning any evidence, including failed audits.
                # Cover availability and the inclusive last sampling endpoint.
                await disclose(conn,start,period_end if bounded else max(cutoff,last['last'])+timedelta(microseconds=1))
            async with conn.transaction():
                await conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                rows=await (await conn.execute('''SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
                row_to_json(r) AS raw,coalesce(json_agg(a ORDER BY a.kind) FILTER(WHERE a.id IS NOT NULL),'[]') AS derived
                FROM snapshot_round s JOIN artifact r ON r.id=s.id LEFT JOIN artifact a
                ON a.first_received=r.first_received AND a.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')
                WHERE s.due_at BETWEEN %s AND %s AND s.decided_at<=%s
                GROUP BY s.id,r.id ORDER BY s.due_at''',(start,last['last'],cutoff))).fetchall()
                gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at,reason FROM coverage_gap
                WHERE started_at<=%s AND coalesce(ended_at,%s)>=%s AND recovered_at IS NULL
                ORDER BY started_at''',(cutoff,cutoff,start))).fetchall()
    # Only immutable fields go into identity; retrieval time is not a new dataset.
    for row in rows:
        for source in [row['raw'],*row['derived']]:
            source['id']=str(source['id'])
            for key in list(source):
                if key not in ('id','kind','relative_path','sha256','byte_size','row_count','remote_key','verified_remote_at'):
                    source.pop(key)
            source['remote_verified']=source.pop('verified_remote_at') is not None
    return rows,[{k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in gap.items()} for gap in gaps]


def freeze(root,records,gaps,directory,decoder,source_hash,maximum_bytes=MAXIMUM_COMPACT_BYTES,progress=None,evidence_windows=None):
    if type(maximum_bytes) is not int or not 1<=maximum_bytes<=MAXIMUM_COMPACT_BYTES:
        raise ValueError('Invalid bounded input allowance')
    directory.mkdir(parents=True,exist_ok=True,mode=0o750)
    path=directory/'rounds.jsonl.gz'
    proofs=[];versions=set();policies=set();bad=Counter();token_reasons=Counter();observations=0;size=0
    previous_due=None;previous_available=None;first_due=None;last_due=None;total_selected=0
    assigned=None
    if evidence_windows is not None:
        from peritus.research.calendar import windows,serialized
        assigned=windows(evidence_windows)
    execution_decoder=ExecutionDecoder(amm=decoder.amm)
    execution_counts=Counter();selected_execution_counts=Counter();execution_reasons=Counter()
    with path.open('xb') as target, gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as stream:
        for record in records:
            row,sources,source_versions=extract_round(root,record,decoder,execution_decoder)
            due=stamp(row['due_at']);available=stamp(row['available_at'])
            if assigned:
                selected=next((w for w in assigned if w['begins_at']<=due<w['ends_at']),None)
                if selected is None or due.second or due.microsecond or not due<=available<selected['ends_at']:
                    raise ValueError('Evidence escapes actual observed intervals')
                row['evidence_window']={key:value.isoformat() for key,value in selected.items()}
            if previous_due is not None and (due<=previous_due or available<=previous_available):
                raise ValueError('Non-monotonic sampling/availability clocks')
            first_due=first_due or due;last_due=due;previous_due=due;previous_available=available
            expected_pools=set(row['selected_pools']);seen=set()
            for point in row['observations']:
                execution=point['execution']
                execution_counts[execution['state']]+=1
                if point['selected']:selected_execution_counts[execution['state']]+=1
                if execution['reason']:execution_reasons[execution['reason']]+=1
                if point['selected']:
                    seen.add(point['pool']);total_selected+=1
                    if not point['valid'] or point['spot_quote'] is None:bad['unusable_selected_states']+=1
                    if not point['controls_reviewed']:bad['unreviewed_selected_states']+=1
                if not point['valid']:bad['invalid_observations']+=1
                if not point['controls_reviewed']:bad['unreviewed_controls']+=1
                for reasons in point['token_review']['reasons'].values():token_reasons.update(reasons)
            bad['unobserved_selected_states']+=len(expected_pools-seen)
            if row['marks']['state']!='valid':bad['missing_quote_mark_rounds']+=1
            encoded=canonical(row)+b'\n';size+=len(encoded)
            if size>maximum_bytes:raise ValueError('Frozen dataset exceeds the bounded input allowance')
            stream.write(encoded)
            observations+=len(row['observations']);proofs.extend(sources);versions.update(source_versions);policies.add(row['policy_version'])
            if progress:progress(len(proofs))
    with path.open('rb') as stream:os.fsync(stream.fileno())
    expected_rounds=(sum(int((w['ends_at']-w['begins_at']).total_seconds()/60) for w in assigned) if assigned else
        int((last_due-first_due).total_seconds()//60)+1 if first_due else 0)
    missing_rounds=expected_rounds-len(records)
    unbacked=sum(not proof['remote_verified'] for proof in proofs)
    covered_seconds=sum((w['ends_at']-w['begins_at']).total_seconds() for w in assigned) if assigned else (last_due-first_due).total_seconds() if first_due else 0
    native_capture_ready=bool(first_due and covered_seconds>=7*86400 and missing_rounds==0
        and unbacked==0 and bad['unobserved_selected_states']==0 and bad['unusable_selected_states']==0 and len(policies)==1)
    capture_ready=bool(first_due and covered_seconds>=7*86400 and missing_rounds==0
        and unbacked==0 and bad['unobserved_selected_states']==0 and bad['unusable_selected_states']==0
        and bad['missing_quote_mark_rounds']==0 and len(policies)==1)
    if assigned and (gaps or bad['unreviewed_selected_states']):
        native_capture_ready=capture_ready=False
    acceptance={'integrity':'passed','scope':'observed_capture_cohort','execution_ready':False,
        'capture_seven_day_gate':capture_ready,'native_sol_seven_day_gate':native_capture_ready,'rounds':len(records),'expected_rounds':expected_rounds,
        'missing_rounds':missing_rounds,'observations':observations,'selected_observations':total_selected,
        'period_start':first_due.isoformat() if first_due else None,'period_end':last_due.isoformat() if last_due else None,
        'span_hours':(last_due-first_due).total_seconds()/3600 if first_due else 0,
        'unverified_remote_artifacts':unbacked,'quality_counts':dict(bad),'token_review_reasons':dict(token_reasons),
        'execution_quote_review':{'model':execution_decoder.review['model'],'version':execution_decoder.version,
            'observation_counts':dict(execution_counts),'selected_observation_counts':dict(selected_execution_counts),
            'reason_counts':dict(execution_reasons),'scope':'Protocol quote inputs only; portfolio replay and execution readiness remain incomplete.'},
        'discovery_gaps':sum(gap['source']=='pumpportal' for gap in gaps),
        'limitations':['Development observations only; full-chain graduation coverage is not established.',
            'Snapshots do not establish fills, intraminute paths or complete fee/token execution semantics.',
            'Seven-day capture is a data gate, not statistical evidence of alpha.']}
    manifest={'schema_version':2,'scope':'development_observed_cohort','rounds_sha256':checksum(path),
        'rounds_uncompressed_bytes':size,'sampling_seconds':60,'sources':proofs,'decoder_versions':sorted(versions),
        'admission_policies':sorted(policies),'coverage_gaps':gaps,'acceptance':acceptance,
        'audit_decoder_version':decoder.version}
    if assigned:
        acceptance.update(evidence_windows=serialized(assigned),observed_hours=covered_seconds/3600,
            unresolved_gap_count=len(gaps))
    manifest['source_hash']=source_hash
    dataset_hash=hashlib.sha256(canonical(manifest)).hexdigest()
    manifest['dataset_hash']=dataset_hash
    write_json(directory/'manifest.json',manifest)
    return manifest
