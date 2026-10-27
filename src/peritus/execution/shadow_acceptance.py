"""Original prospective quote-shadow acceptance, never wallet-fill authority."""
from collections import Counter
import hashlib
import time
import uuid

from psycopg.types.json import Jsonb

from peritus.execution import shadow_publication,simulation,shadow,acceptance,accounts
from peritus.research.files import canonical

AUTH=('program_binaries_verified','cpi_accounts_verified','effects_verified','simulation_verified',
      'fill_authorized','signing_authorized','submission_authorized')


def diagnostic(row):
    value=row['diagnostic']
    if value is None:return {'state':'missing','reasons':['final_unsigned_observation_missing']}
    if shadow.digest(value)!=row['diagnostic_hash']:raise ValueError('Original final diagnostic checksum changed')
    if value.get('candidate_hash')!=row['candidate_hash']:raise ValueError('Final diagnostic candidate changed')
    # A diagnostic is historical observation, not its separate whole receipt.
    if any(value.get(key) is not False for key in AUTH) or value.get('final_simulation_verified') is not False:
        raise ValueError('Unsigned diagnostic acquired financial authority')
    rejection=simulation.rejection_code(value)
    reasons=[]
    if value.get('pre_state_bank_identity_proven') is not True:reasons.append('pre_state_bank_identity_unproven')
    if value.get('program_binaries_verified') is not True:reasons.append('deployed_program_runtime_not_accepted')
    if value.get('effects_verified') is not True:reasons.append('complete_financial_effects_not_verified')
    if value.get('final_simulation_verified') is not True:reasons.append('final_compute_effects_not_accepted')
    return {'state':'mismatch' if rejection else 'incomplete','reasons':reasons,'rejection_code':rejection}


async def quote_assessment(conn,quote,at,spec):
    """Verify a retained quote against a preexisting, fresh original receipt."""
    from peritus.execution.shadow_operations import quote_observation
    from peritus.execution.jupiter import BuildOrder
    import json
    order=BuildOrder.model_validate_json(json.dumps(quote['order']))
    original_quote=await quote_observation(conn,order.operation_id)
    if (original_quote.model_dump(mode='json')!=quote or order.config_hash!=spec.digest
        or not original_quote.available_at<=at<original_quote.valid_until):
        raise ValueError('Original quote/build identity or clock changed')
    row=await (await conn.execute('''SELECT a.final_id FROM execution_acceptance a
        JOIN execution_final_simulation f ON f.id=a.final_id
        JOIN execution_simulation_attempt m ON m.id=f.measurement_id
        JOIN execution_account_probe p ON p.id=m.probe_id WHERE p.request_id=%s
        ORDER BY a.created_at LIMIT 1''',(original_quote.id,))).fetchone()
    original=await acceptance.historical(conn,row['final_id'],at) if row else None
    if original is None:return {'state':'incomplete','reasons':['fresh_original_whole_execution_missing']}
    report=original['report'];costs=report['wallet_operating_costs']
    if report['order_hash']!=order.digest or report['build_hash']!=original_quote.build_hash:
        raise ValueError('Whole execution receipt belongs to another original quote')
    if (int(costs['network_fee_lamports'])+int(costs.get('sender_tip_lamports','0'))>spec.network_fee_lamports
        or int(costs['unrecovered_setup_lamports'])>(spec.account_rent_lamports if order.side=='buy' else 0)):
        return {'state':'mismatch','reasons':['observed_execution_cost_exceeds_frozen_shadow_cost']}
    return {'state':'verified_quote_execution','reasons':[],'final_id':original['final_id'],
        'receipt_hash':original['report_hash'],'review_hash':original['review_hash']}


async def assess_original(conn,book_id):
    publication=await (await conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(book_id,))).fetchone()
    if publication is None:raise RuntimeError('Execution assessment needs the original completed shadow publication')
    shadow_publication.verify_publication(publication)
    from peritus.execution import shadow_operations as ops
    book=ops.book_from_row(await (await conn.execute('SELECT * FROM shadow_book WHERE id=%s',(book_id,))).fetchone())
    spec=shadow.specification(book['spec'])
    counts=Counter();reasons=Counter();root=hashlib.sha256();seen=set();deadline=time.monotonic()+600
    # Only original commands at or before the immutable publication head count.
    # Later protective exits cannot rewrite that experiment's original verdict.
    async with conn.cursor(name='shadow_acceptance_'+uuid.uuid4().hex) as cursor:
        await cursor.execute('''SELECT q.*,j.id AS request_id,j.evidence_hash,j.evidence,j.operation_id,
            d.id AS diagnostic_id,d.diagnostic,d.diagnostic_hash,d.candidate_hash,d.state AS diagnostic_state
          FROM shadow_original_quotes(%s,%s) q LEFT JOIN jupiter_request j ON j.id=(q.q->>'id')::uuid
          LEFT JOIN LATERAL (SELECT f.* FROM execution_account_probe p
            JOIN execution_simulation_attempt s ON s.probe_id=p.id
            JOIN execution_final_simulation f ON f.measurement_id=s.id
            WHERE p.request_id=j.id AND f.state IN ('completed','rejected') ORDER BY f.finished_at DESC LIMIT 1) d ON true
          ORDER BY q.sequence''',(book_id,publication['sequence']))
        while rows:=await cursor.fetchmany(16):
            for row in rows:
                if time.monotonic()>deadline:raise RuntimeError('Original execution assessment exceeded bounded audit time')
                counts['quote_events']+=1;quote=row['q'];quote_id=quote['id']
                if quote_id not in seen and len(seen)>=10000:raise ValueError('Original execution quote audit exceeds fixed capacity')
                if quote_id not in seen:seen.add(quote_id);counts['unique_quotes']+=1
                if quote['origin']!='jupiter_build':
                    reasons['fixture_quote_not_financial_evidence']+=1;counts['fixture_quotes']+=1;continue
                if row['request_id'] is None:raise ValueError('Original provider quote receipt disappeared')
                if any(quote['order'][key]!=book[key] for key in ('source_hash','config_hash','wallet')):
                    raise ValueError('Original shadow quote belongs to another source or wallet')
                from peritus.execution.jupiter import BuildEvidence
                import json
                original=BuildEvidence.model_validate_json(json.dumps(row['evidence']))
                if original.digest!=row['evidence_hash'] or original.digest!=quote['build_hash']:
                    raise ValueError('Original quote/build identity changed')
                assessment=await quote_assessment(conn,quote,row['at'],spec)
                if assessment['state']=='incomplete':
                    observed=diagnostic(row)
                    if observed['state']=='mismatch':assessment=observed
                counts[assessment['state']]+=1;reasons.update(assessment['reasons'])
                if assessment.get('rejection_code'):reasons[assessment['rejection_code']]+=1
                root.update(canonical({'sequence':row['sequence'],'request_id':str(row['request_id']),
                    'build_hash':row['evidence_hash'],'diagnostic_id':str(row['diagnostic_id']) if row['diagnostic_id'] else None,
                    'diagnostic_hash':row['diagnostic_hash'],'assessment':assessment})+b'\n')
    if not counts['unique_quotes']:reasons['no_prospective_quote_execution_evidence']+=1
    report=publication['report']
    operational=bool(report['coverage_complete'] and report['arming_valid'] and report['period_closed']
        and not report['fixture_events'] and not report['outside_period_financial_events']
        and not report['summary']['positions'] and not report['summary']['state']['entries'])
    if not operational:reasons['prospective_shadow_operation_incomplete']+=1
    accepted=bool(operational and counts['quote_events'] and counts['verified_quote_execution']==counts['quote_events'] and not reasons)
    return {'version':'shadow_execution_assessment_v2','book_id':str(book_id),
        'source_hash':publication['report']['source_hash'],'config_hash':publication['report']['config_hash'],
        'shadow_report_hash':publication['report_hash'],'sequence':publication['sequence'],'head_hash':publication['head_hash'],
        'counts':dict(counts),'reasons':dict(sorted(reasons.items())),'diagnostic_audit_hash':root.hexdigest(),
        'outcome':'accepted' if accepted else 'rejected' if counts['mismatch'] else 'insufficient_evidence',
        'operational_contract':'prospective_shadow_operation_v1','scope':'quote_backed_shadow_only',
        'execution_accepted':accepted,'operational_ok':operational,'qualification_eligible':False,'trading_authorized':False}


async def record(conn,book_id):
    # Assessment retries serialize separately from the financial book root;
    # historical audit must not block protection or a current owner pause.
    await conn.execute('SELECT pg_advisory_xact_lock(71933544,hashtext(%s))',(str(book_id),))
    old=await (await conn.execute('SELECT * FROM shadow_execution_acceptance WHERE book_id=%s',(book_id,))).fetchone()
    if old:
        if (shadow.digest(old['evidence'])!=old['evidence_hash'] or old['evidence']['book_id']!=str(book_id)
            or any(old['evidence'][key]!=old[key] for key in ('source_hash','config_hash','shadow_report_hash','outcome'))):
            raise ValueError('Original execution assessment changed')
        return old['evidence']|{'id':str(old['id'])}
    intact=await (await conn.execute('''SELECT NOT EXISTS(SELECT FROM (VALUES
        ('shadow_book','shadow_book_guard'),('shadow_book','shadow_book_permanent'),
        ('shadow_event','shadow_event_guard'),('shadow_event','shadow_event_permanent'),
        ('shadow_session','shadow_session_guard'),('shadow_session','shadow_session_permanent'),
        ('shadow_decision','shadow_decision_guard'),('shadow_decision','shadow_decision_permanent'),
        ('shadow_publication','shadow_publication_guard'),('shadow_publication','shadow_publication_permanent'),
        ('shadow_execution_acceptance','shadow_execution_acceptance_guard'),
        ('shadow_execution_acceptance','shadow_execution_acceptance_permanent')) r(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.table_name)
          AND t.tgname=r.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) AS intact''')).fetchone()
    if not intact['intact']:raise ValueError('Original shadow acceptance guards missing')
    evidence=await assess_original(conn,book_id);identity=uuid.uuid5(book_id,'execution-assessment-v2')
    await conn.execute('''INSERT INTO shadow_execution_acceptance(id,book_id,source_hash,config_hash,shadow_report_hash,
        outcome,evidence,evidence_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,book_id,evidence['source_hash'],
        evidence['config_hash'],evidence['shadow_report_hash'],evidence['outcome'],Jsonb(evidence),shadow.digest(evidence)))
    return evidence|{'id':str(identity)}
