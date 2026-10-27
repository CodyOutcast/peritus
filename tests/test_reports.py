import hashlib
import json
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from test_auth import login


@pytest.mark.parametrize('kind,stability', [('factor_screen',False),('portfolio_replay',False),
    ('replay_study',False),('replay_study',True)])
def test_research_evidence_requires_login_and_checksum_validates_every_read(client,settings,database,kind,stability):
    run_id=uuid.uuid4()
    root=settings.data_dir/'research/runs'/str(run_id)/'output';root.mkdir(parents=True)
    report=root/'report.json'
    body=json.dumps({'kind':kind,'trading_authorized':False,'execution_pnl':None,'qualification_eligible':False,
        'outcome':'insufficient_evidence'}).encode()
    report.write_bytes(body)
    config={'mechanism':'<script>unsafe external text</script>','falsifier':'No effect after costs.'}
    summary={'screen':{'complete_decisions':2,'missing_matured_outcomes':0,'descriptive_mean_rank_ic':.1},
        'replay':{'modeled_net_pnl_account':'-1.234567','counts':{'round_trips':2},'maximum_drawdown_bps':123},
        'data':{'span_hours':1,'rounds':60}}
    registrations={}
    import asyncio
    from peritus.db import make_pool
    from peritus.research.registry import prepare
    if kind=='replay_study':
        from peritus.engine.study import evaluate,reference_specs
        from test_study import study_spec,data
        if stability:
            from test_stability import stability_spec
            spec=stability_spec(mechanism=config['mechanism'])
        else:spec=study_spec(mechanism=config['mechanism'])
        config=spec.model_dump()
        summary['study']=evaluate(data(),spec,lambda _:None)
        async def reserve():
            async with make_pool(settings.database_dsn) as pool:
                async with pool.connection() as conn:
                    return {role:await prepare(conn,settings,s) for role,s in reference_specs(spec).items()}
        registrations=asyncio.run(reserve())
    else:
        from pathlib import Path
        from peritus.research.spec import ScreenSpec,ReplaySpec
        model,name=(ScreenSpec,'momentum_screen.json') if kind=='factor_screen' else (ReplaySpec,'momentum_replay.json')
        spec=model.model_validate_json((Path('config/research')/name).read_text()).model_copy(update=config)
        config=spec.model_dump()
        async def reserve_single():
            async with make_pool(settings.database_dsn) as pool:
                async with pool.connection() as conn:return {'candidate':await prepare(conn,settings,spec)}
        registrations=asyncio.run(reserve_single())
    with psycopg.connect(database) as conn:
        conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,source_hash,
            dataset_hash,relative_path,config,summary,variant_id,batch_id) VALUES(%s,%s,%s,%s,'insufficient_evidence',
            'fixture_momentum',%s,%s,%s,%s,%s,%s,%s,%s)''',(run_id,'a'*64,kind,
            'running' if registrations else 'completed',spec.digest if registrations else 'b'*64,'c'*64,'d'*64,
            f'research/runs/{run_id}',Jsonb(config),Jsonb(summary),
            registrations.get('candidate',{}).get('variant_id'),registrations.get('candidate',{}).get('batch_id')))
        for role,registration in registrations.items():
            if role!='candidate':
                conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s)',(run_id,role,registration['variant_id']))
        if registrations:conn.execute("UPDATE research_run SET state='completed' WHERE id=%s",(run_id,))
        conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size)
            VALUES(%s,'report.json',%s,%s,%s)''',(run_id,str(report.relative_to(settings.data_dir)),hashlib.sha256(body).hexdigest(),len(body)))
    assert client.get(f'/reports/{run_id}/report.json',follow_redirects=False).status_code==303
    assert login(client).status_code==303
    page=client.get(f'/research/{run_id}')
    assert page.status_code==200 and '&lt;script&gt;' in page.text
    assert '<script>unsafe external text</script>' not in page.text
    if kind=='portfolio_replay':
        assert 'Development portfolio simulation' in page.text and '-1.234567' in page.text
    if kind=='replay_study':
        assert 'Development comparison and stress study' in page.text
        assert 'unsellable inventory' in page.text and 'uniform top n' in page.text
        assert 'Full-cohort equal weighting appears only' in page.text
        assert 'Modeled net results in USDC' in page.text
        assert 'Contribution and concentration' in page.text
        assert 'Paired time-block uncertainty' in page.text
        assert 'too few complete utc days' in page.text
        assert 'Daily budget-matched excess' in page.text
        if stability:
            assert 'Registered parameter stability' in page.text
            assert 'shorter lookback' in page.text and 'longer lookback' in page.text
            assert 'Five configurations count' in page.text
    assert client.get(f'/reports/{run_id}/report.json').json()['execution_pnl'] is None
    assert client.get(f'/reports/{run_id}/source.tar.gz').status_code==404
    status=client.get('/api/status').json()
    assert status['research_runs'][0]['id']==str(run_id)
    if kind=='portfolio_replay':
        assert status['pnl']['historical']['id']==str(run_id)
        assert status['pnl']['historical']['metrics']['modeled_net_pnl_account']=='-1.234567'
    else:assert status['pnl']['historical'] is None
    assert status['pnl']['shadow'] is None and status['pnl']['funded'] is None
    report.write_bytes(b'changed')
    assert client.get(f'/reports/{run_id}/report.json').status_code==503
    private=settings.data_dir/'credential-fixture';private.write_text('must-not-be-disclosed')
    with psycopg.connect(database) as conn:
        with pytest.raises(psycopg.errors.RaiseException,match='immutable'):
            conn.execute("UPDATE research_artifact SET relative_path='credential-fixture' WHERE run_id=%s",(run_id,))
    report.unlink();report.symlink_to(private)
    response=client.get(f'/reports/{run_id}/report.json')
    assert response.status_code==503 and 'must-not-be-disclosed' not in response.text
