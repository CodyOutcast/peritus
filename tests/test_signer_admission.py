"""Labeled synthesized native/account/provider fixtures, never real acceptance.

All clocks/history describe an isolated peritus_test fixture. Real decoder,
feature engine, original wallet/risk/technical and signer gates remain enabled.
"""
import base64
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.data.solana import Decoder,AMM,PUMP,SOL,TOKEN
from peritus.data.snapshots import decode_batches,policy_record
from peritus.data.segments import Segments,register
from peritus.execution import shadow_forward,targets
from peritus.execution.instructions import associated
from test_execution import program_response
from test_private_evaluation import local_settings
from test_account_evidence import envelope
from test_research_tool_broker import address

PUBLIC_SEED=bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')


def wallet_setup(wallet_store,wallet,mint):
    """Original signed setup receipt and finalized full bank, not a balance edit.

    The only signing seed is the published RFC8032 vector. Raw balances and
    owner indexes are labeled synthetic node observations, as in the existing
    wallet tests. The production parser, ledger and reconciliation do all work.
    """
    from solders.keypair import Keypair
    from solders.hash import Hash
    from solders.instruction import Instruction,AccountMeta
    from solders.message import MessageV0
    from solders.transaction import VersionedTransaction
    from solders.system_program import transfer
    from peritus.execution.instructions import ASSOCIATED,SYSTEM
    from peritus.execution import wallet_receipt
    from peritus.data.solana import TOKEN_2022
    from test_account_evidence import wallet_token
    at=datetime.now(timezone.utc);payer=Pubkey.from_string(wallet)
    base=associated(wallet,mint,TOKEN_2022);quote=associated(wallet,SOL,TOKEN)
    instructions=[]
    for address,token,program in ((base,mint,TOKEN_2022),(quote,SOL,TOKEN)):
        metas=[AccountMeta(payer,True,True),AccountMeta(Pubkey.from_string(address),False,True),AccountMeta(payer,False,False),
            AccountMeta(Pubkey.from_string(token),False,False),AccountMeta(Pubkey.from_string(SYSTEM),False,False),
            AccountMeta(Pubkey.from_string(program),False,False)]
        instructions.append(Instruction(Pubkey.from_string(ASSOCIATED),b'\x01',metas))
    instructions.extend([transfer({'from_pubkey':payer,'to_pubkey':Pubkey.from_string(quote),'lamports':500000000}),
        Instruction(Pubkey.from_string(TOKEN),b'\x11',[AccountMeta(Pubkey.from_string(quote),False,True)])])
    message=MessageV0.try_compile(payer,instructions,[],Hash.from_bytes(bytes([7])*32))
    tx=VersionedTransaction(message,[Keypair.from_seed(PUBLIC_SEED)]);wire=base64.b64encode(bytes(tx)).decode();signature=str(tx.signatures[0])
    assert str(Keypair.from_seed(PUBLIC_SEED).pubkey())==wallet
    raw_base=wallet_token(mint,wallet,0,program=TOKEN_2022)
    raw_base['data'][0]=base64.b64encode(base64.b64decode(raw_base['data'][0])+bytes([2,7,0,0,0])).decode()
    raw_base['space']=170;raw_base['lamports']=2074080
    owned={base:raw_base,quote:wallet_token(SOL,wallet,500000000,native=True)}
    native=1000000000-500000000-sum(value['lamports']-(500000000 if address==quote else 0) for address,value in owned.items())-5000
    keys=[str(key) for key in message.account_keys];pre=[0]*len(keys);post=pre.copy();pre[0]=1000000000;post[0]=native
    tokens=[]
    for address,value in owned.items():
        index=keys.index(address);post[index]=value['lamports'];token=SOL if address==quote else mint
        tokens.append({'accountIndex':index,'mint':token,'owner':wallet,'programId':value['owner'],
            'uiTokenAmount':{'amount':'500000000' if address==quote else '0','decimals':9 if token==SOL else 6}})
    raw={'slot':21,'version':0,'transaction':[wire,'base64'],'meta':{'err':None,'fee':5000,
        'preBalances':pre,'postBalances':post,'preTokenBalances':[],'postTokenBalances':tokens,
        'loadedAddresses':{'writable':[],'readonly':[]},'innerInstructions':[]}}
    receipt=wallet_receipt.normalize(raw);assert not receipt['issues'],receipt['issues']
    for asset in {row['asset'] for row in receipt['postings']}:
        assert sum(int(row['delta']) for row in receipt['postings'] if row['asset']==asset)==0
    block=str(Pubkey.from_bytes(bytes([8])*32));prior=str(Pubkey.from_bytes(bytes([9])*32))
    identity=wallet_store.retain(wallet,raw,block,0)
    applied=wallet_store.append(wallet,uuid.uuid4(),{'kind':'apply','receipt_id':identity})
    assert applied['result']['applied'] and not applied['state']['issues'],applied['state']
    wallet_store.append(wallet,uuid.uuid4(),{'kind':'finalize','receipt_id':identity,'proof':{
        'slot':21,'block':{'blockhash':block,'previousBlockhash':prior,'parentSlot':20,'signatures':[signature]},
        'status_response':{'context':{'slot':30},'value':[{'slot':21,'confirmationStatus':'finalized','confirmations':None,'err':None}]}}})
    first=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text());values=dict(zip(first['batches'][0]['keys'],first['batches'][0]['response']['value'],strict=True))
    sol=bytearray(82);sol[36:44]=(10**12).to_bytes(8,'little');sol[44:46]=bytes([9,1])
    bank={wallet:envelope(b'',SYSTEM,lamports=native),**owned,mint:values[mint],SOL:envelope(sol)}
    before={program:{'context':{'slot':29},'value':[{'pubkey':address,'account':value} for address,value in owned.items() if value['owner']==program]}
        for program in (TOKEN,TOKEN_2022)}
    after=deepcopy(before)
    for value in after.values():value['context']['slot']=31
    pages=[{'before':None,'rows':[{'signature':signature,'slot':21,'err':None,'confirmationStatus':'finalized','blockTime':None,'memo':None}]},
        {'before':signature,'rows':[]}]
    keys=sorted(bank);at=datetime.now(timezone.utc)
    proof={'version':'finalized_wallet_reconciliation_v1','wallet':wallet,'genesis_hash':targets.accounts.GENESIS,
        'started_at':at.isoformat(),'observed_at':at.isoformat(),'from_slot':20,'before':before,'after':after,
        'core':{'keys':keys,'response':{'context':{'slot':30},'value':[bank[k] for k in keys]},
            'block':{'blockhash':prior,'previousBlockhash':block,'parentSlot':29,'blockTime':int(at.timestamp())}},
        'history':{address:deepcopy(pages) for address in (wallet,*owned)}}
    reconciled=wallet_store.reconcile(wallet,uuid.uuid4(),proof)
    assert reconciled['state']['history_complete'] and not reconciled['state']['reconciliation_required'],reconciled['result']
    return reconciled,proof,{'wallet_base_units':0,'wallet_quote_units':500000000,'wallet_native_lamports':native}


def fixture_landing(final,wire):
    """A new labeled mock getTransaction response, never a production fill API.

    This controlled landing has the same amounts as the fixture simulation.
    Production still needs the unfinished independently fetched Sender source.
    """
    from test_unsigned_simulation import b58encode
    result=final['diagnostic']['result'];meta=result['balance_metadata']
    observed={'err':None,'fee':int(meta['fee_lamports']),'preBalances':[int(v) for v in meta['pre_lamports']],
        'postBalances':[int(v) for v in meta['post_lamports']],'loadedAddresses':deepcopy(meta['loaded_addresses']),
        'innerInstructions':[{'index':group['index'],'instructions':[{'programIdIndex':ix['programIdIndex'],'accounts':ix['accounts'],
            'stackHeight':ix['stackHeight'],'data':b58encode(base64.b64decode(ix['data_base64']))} for ix in group['instructions']]}
            for group in result['inner_instructions']]}
    for name,field in (('pre_tokens','preTokenBalances'),('post_tokens','postTokenBalances')):
        observed[field]=[{'accountIndex':r['account_index'],'mint':r['mint'],'owner':r['owner'],'programId':r['program'],
            'uiTokenAmount':{'amount':r['amount'],'decimals':r['decimals']}} for r in meta[name]]
    return {'slot':1001,'version':0,'transaction':[wire['transactionBase64'],'base64'],'meta':observed}


def fixture_journal(settings,identity,commands):
    from test_execution_signature import run_node
    return run_node(settings.database_dsn,"""import {Client} from 'pg';import {Store} from './src/store.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();const s=new Store(c),ids=[];
      for(const command of COMMANDS){const id=crypto.randomUUID();await s.append(INTENT,id,command);ids.push(id);}
      await c.end();console.log(JSON.stringify(ids));""".replace('COMMANDS',json.dumps(commands)).replace('INTENT',json.dumps(str(identity))))


def fixture_settlement(settings,store,risks,identity,final,signed,landing,receipt,previous):
    """Labeled node observations through original finality, journal and risk gates.

    The fixture records a synthetic submission marker; it performs no HTTP send
    and cannot stand in for the still unfinished production Sender adapter.
    """
    from peritus.execution import wallet_receipt
    from peritus.execution.wallet_risk_store import digest
    from peritus.data.solana import TOKEN_2022
    wallet=settings.trading_wallet_address;observed=wallet_receipt.normalize(landing)
    block=str(Pubkey.from_bytes(bytes([10 if landing['slot']==1001 else 14])*32))
    prior=str(Pubkey.from_bytes(bytes([11])*32));at=datetime.now(timezone.utc)
    submitted=fixture_journal(settings,identity,[{'kind':'broadcast_started','wireHash':signed['wire']['wireHash'],
        'currentBlockHeight':100}])[0]
    risks.record_journal(wallet,submitted)
    store.append(wallet,uuid.uuid4(),{'kind':'finalize','receipt_id':receipt,'proof':{
        'slot':landing['slot'],'block':{'blockhash':block,'previousBlockhash':prior,'parentSlot':landing['slot']-1,
            'blockTime':int(at.timestamp()),'signatures':[observed['signature']]},
        'status_response':{'context':{'slot':landing['slot']+9},'value':[{'slot':landing['slot'],
            'confirmationStatus':'finalized','confirmations':None,'err':None}]}}})
    # Full post-receipt bank and complete wallet/owned-account history, not a
    # balance projection injected into the risk journal.
    proof=deepcopy(previous);slot=landing['slot']+9
    proof.update(from_slot=previous['core']['response']['context']['slot'],started_at=at.isoformat(),observed_at=at.isoformat())
    bank=dict(zip(proof['core']['keys'],proof['core']['response']['value'],strict=True))
    post=dict(zip(final['prepared'].observation_addresses,final['diagnostic']['result']['post_accounts'],strict=True))
    bank.update({key:post[key] for key in bank if key in post})
    proof['core']['response']={'context':{'slot':slot},'value':[bank[key] for key in proof['core']['keys']]}
    proof['core']['block']={'blockhash':prior,'previousBlockhash':block,'parentSlot':slot-1,'blockTime':int(at.timestamp())}
    owned={key:bank[key] for key in previous['history'] if key!=wallet}
    for field,offset in (('before',-1),('after',1)):
        proof[field]={program:{'context':{'slot':slot+offset},'value':[{'pubkey':key,'account':value}
            for key,value in owned.items() if value['owner']==program]} for program in (TOKEN,TOKEN_2022)}
    pages=[{'before':None,'rows':[{'signature':observed['signature'],'slot':landing['slot'],'err':None,
        'confirmationStatus':'finalized','blockTime':int(at.timestamp()),'memo':None}]},{'before':observed['signature'],'rows':[]}]
    proof['history']={key:deepcopy(pages) for key in (wallet,*owned)}
    reconciled=store.reconcile(wallet,uuid.uuid4(),proof)
    assert reconciled['state']['history_complete'] and not reconciled['state']['issues'],reconciled['result']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        intent=conn.execute('SELECT intent FROM execution_intent WHERE id=%s',(identity,)).fetchone()['intent']
    delta={(row['after'] or row['before'])['mint']:int((row['after'] or {}).get('amount','0'))-int((row['before'] or {}).get('amount','0'))
        for row in observed['tokens'] if (row['after'] or row['before'])['owner']==wallet}
    output=delta[intent['mint']] if intent['side']=='buy' else delta[SOL]
    input_units=-delta[SOL] if intent['side']=='buy' else -delta[intent['mint']]
    from peritus.execution.sender_contract import receipt_tip
    effects={'signatureBase64':signed['wire']['signatureBase64'],'slot':landing['slot'],'blockHash':digest(block),
        'observedAt':at.isoformat(timespec='milliseconds').replace('+00:00','Z'),'snapshotHash':digest(observed),
        'inputUnits':str(input_units),'outputUnits':str(output),'networkLamports':observed['fee_lamports'],
        'rentLamports':'0','tipLamports':str(receipt_tip(observed,wallet)),
        'postings':[row|{'account':'observed:'+digest(row['account'])} for row in observed['postings']]}
    finalized=fixture_journal(settings,identity,[{'kind':'confirmed','effects':effects},{'kind':'finalized',
        'signatureBase64':signed['wire']['signatureBase64'],'slot':landing['slot'],'blockHash':digest(block),
        'finalizedSnapshotHash':digest(proof)}])[-1]
    risks.record_journal(wallet,finalized)
    risks.record_wallet(wallet,uuid.uuid4(),reconciled['event_id'])
    state=reconciled['state'];base=next(value for value in state['token_accounts'].values() if value['mint']==intent['mint'])
    quote=next(value for value in state['token_accounts'].values() if value['mint']==SOL)
    return reconciled,proof,{'wallet_base_units':int(base['amount']),'wallet_quote_units':int(quote['amount']),
        'wallet_native_lamports':int(state['wallet_lamports'])}


def data(value,offset,raw):
    body=bytearray(base64.b64decode(value['data'][0]));body[offset:offset+len(raw)]=raw
    value['data'][0]=base64.b64encode(body).decode();value['space']=len(body)


def native_template(decision):
    """25 distinct canonical pools, including the existing technical-fixture mint."""
    native=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text());first=native['markets'][0]
    original=dict(zip(native['batches'][0]['keys'],native['batches'][0]['response']['value'],strict=True))
    decoder=Decoder(Path('config'));pool=decoder.pool(base64.b64decode(original[first['pool']]['data'][0]))
    rows=[]
    for index in range(25):
        mint=first['mint'] if index==0 else str(Pubkey.from_bytes(hashlib.sha256(('signer-fixture-mint-'+str(index)).encode()).digest()))
        authority=Pubkey.find_program_address([b'pool-authority',bytes(Pubkey.from_string(mint))],Pubkey.from_string(PUMP))[0]
        key,bump=Pubkey.find_program_address([b'pool',bytes(2),bytes(authority),bytes(Pubkey.from_string(mint)),
            bytes(Pubkey.from_string(SOL))],Pubkey.from_string(AMM))
        key=str(key)
        if index==0:
            base=pool['pool_base_token_account'];quote=pool['pool_quote_token_account']
            values={name:deepcopy(original[name]) for name in (key,base,quote,mint)}
        else:
            base=associated(key,mint,TOKEN);quote=associated(key,SOL,TOKEN)
            values={key:deepcopy(original[first['pool']])}
            data(values[key],8,bytes([bump]));data(values[key],11,bytes(authority));data(values[key],43,bytes(Pubkey.from_string(mint)))
            data(values[key],139,bytes(Pubkey.from_string(base)));data(values[key],171,bytes(Pubkey.from_string(quote)))
            raw=bytearray(82);raw[36:44]=(10**15).to_bytes(8,'little');raw[44:46]=bytes([6,1]);values[mint]=envelope(raw)
            for address,token,native_coin in ((base,mint,False),(quote,SOL,True)):
                raw=bytearray(165);raw[:32]=bytes(Pubkey.from_string(token));raw[32:64]=bytes(Pubkey.from_string(key));raw[108]=1
                if native_coin:raw[109:113]=(1).to_bytes(4,'little');raw[113:121]=(2039280).to_bytes(8,'little')
                values[address]=envelope(raw)
        data(values[key],245,bytes(16)) # No virtual reserve in this synthesized cohort.
        data(values[base],64,(10**12).to_bytes(8,'little'))
        rows.append(({'mint':mint,'pool':key,'quote_mint':SOL,
            'graduated_at':(decision-timedelta(hours=3+index*index/30)).isoformat()},values,quote))
    return native,rows


async def native_history(settings,decision):
    native,templates=native_template(decision);decoder=Decoder(settings.config_file.parent)
    async with make_pool(settings.database_dsn) as pool:
        for index in range(36):
            at=decision-timedelta(minutes=36-index);values={};markets=[]
            for rank,(market,source,quote) in enumerate(templates):
                row=deepcopy(source);amount=(20+(rank%7)*5)*10**9+(100 if rank==0 else rank)*index*10**6
                data(row[quote],64,amount.to_bytes(8,'little'));row[quote]['lamports']=amount+2039280
                values.update(row);markets.append(market)
            keys=sorted(values);batches=[{'keys':keys,'response':{'context':{'slot':1000},'value':[values[k] for k in keys]}}]
            states=decode_batches(markets,batches,decoder,at.isoformat());assert all(s['valid'] for s in states)
            candidates=[{k:s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')}|
                {'graduated_at':market['graduated_at']} for s,market in zip(states,markets,strict=True)]
            program=program_response(native);program['context']['slot']=1000
            payload={'due_at':at.isoformat(),'decided_at':at.isoformat(),'policy':policy_record(settings)|{'name':'sol-physical-quote-depth-v1'},
                'markets':markets,'batches':batches,'marks_body':native['marks_body'],'candidates':candidates,'program_state':program}
            async with pool.connection() as conn:
                assert conn.info.dbname=='peritus_test'
                for market in markets:
                    await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
                        verified_slot,pool,quote_mint) VALUES(%s,'synthesized_signer_fixture',%s,%s,'verified',%s,1,%s,%s)
                        ON CONFLICT DO NOTHING''',(market['mint'],at,at,market['graduated_at'],market['pool'],SOL))
            segment=Segments(settings.data_dir,source='helius_snapshot');segment.append(payload,at)
            await register(pool,settings.data_dir,segment.seal(),decoder)
        # Owner-only fixture calendar/catalog seeding, as in existing elapsed
        # period fixtures. No production path can retroactively collect a bank.
        async with pool.connection() as conn:
            assert conn.info.dbname=='peritus_test';await conn.execute('UPDATE artifact SET created_at=first_received')
    return templates[0][0]['mint']


@pytest.mark.asyncio
async def test_synthesized_25_name_native_capture_forms_the_actual_released_feature_engine_without_stubs(settings):
    from peritus.execution.shadow import specification
    from test_shadow_accounting import fixture_book
    from peritus.engine.screen import form_decision
    settings=local_settings(settings);decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    mint=await native_history(settings,decision);book,_=fixture_book();spec=specification(book['spec'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:rows,gaps=targets.inputs(conn,decision,spec)
    history=shadow_forward.feature_history(settings,rows);formed=form_decision(history,decision,spec)
    assert not gaps and len(rows)==36 and len(formed['cohort'])==25 and formed['status']=='formed',formed
    assert next(row for row in formed['cohort'] if row['mint']==mint)['selected']


@pytest.mark.asyncio
async def test_public_fixture_setup_enters_original_wallet_history_without_balance_or_reconciliation_stubs(settings,monkeypatch):
    from solders.keypair import Keypair
    import test_activation as authority_fixture
    import test_wallet_ledger as ledger_fixture
    import test_wallet_reconciliation as reconciliation_fixture
    wallet=str(Keypair.from_seed(PUBLIC_SEED).pubkey())
    for module in (authority_fixture,ledger_fixture,reconciliation_fixture):monkeypatch.setattr(module,'WALLET',wallet)
    settings,authority,_,_,release,store,risks,_,_=await authority_fixture.ready_fixture(settings,monkeypatch)
    mint=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())['markets'][0]['mint']
    original,_,_=wallet_setup(store,wallet,mint);risks.record_wallet(wallet,uuid.uuid4(),original['event_id'])
    assert authority.activate(wallet,uuid.uuid4(),1,release,'1000000000')['state']['mode']=='funded'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'backup','wallet_bank','wallet_slot','target','during_crypto',
    'protective_exit','protective_exit_halted','protective_exit_old_bank','protective_exit_missing_tip','protective_exit_valuation','protective_exit_producer','protective_exit_producer_halted',
    'sender_tip','sender_tip_limit','sender_tip_fee','sender_tip_missing',
    'transport','transport_crash','transport_halted','transport_expired','transport_health','transport_cancel','transport_backoff','transport_risk_latch',
    'settlement','settlement_failed','settlement_fork','settlement_bad_status','settlement_finality_later','settlement_adverse_fee','settlement_risk_commit','settlement_unknown_clock',
    'expiry','expiry_height','expiry_bank_height','expiry_bank_height_missing','expiry_signature','expiry_transaction',
    'expiry_late_signature','expiry_late_transaction','expiry_lagging_status','expiry_history','expiry_source_failed','expiry_risk_commit','expiry_cancel','expiry_unsent','expiry_after_fork',
    'expiry_impossible_bank_height','expiry_impossible_context_height','expiry_replacement'])
async def test_original_financial_signer_admission_uses_native_engine_complete_wallet_risk_and_technical_receipt(settings,monkeypatch,address,fault):
    """Full signer admission/crypto, no feature/admission/wallet/technical stubs.

    Research release/daily eligibility is owner-seeded hypothetical, account and
    node/program packets are synthetic, and the key is the public RFC vector.
    This is coupled local mechanics, not a market profit/live acceptance claim.
    """
    from solders.keypair import Keypair
    from psycopg.conninfo import make_conninfo
    from peritus.execution import signing,activation
    from peritus.execution.wallet_risk_store import digest
    from peritus.execution.shadow import specification
    from peritus.execution.jupiter import BuildEvidence
    from peritus.execution.signer_client import SignerClient
    from peritus.operations import signer as service
    from peritus.research.files import canonical
    from test_whole_execution import durable
    from test_jupiter_build import order
    from test_execution_signature import run_node
    from test_execution_journal import node_runtime
    from test_signer_service import install_signer_grants
    import test_activation as authority_fixture
    import test_wallet_ledger as ledger_fixture
    import test_wallet_reconciliation as reconciliation_fixture
    wallet=str(Keypair.from_seed(PUBLIC_SEED).pubkey())
    exit_case=fault is not None and fault.startswith('protective_exit')
    sender_case=fault is not None and fault.startswith('sender_tip')
    transport_case=fault is not None and fault.startswith(('transport','settlement','expiry'))
    for module in (authority_fixture,ledger_fixture,reconciliation_fixture):monkeypatch.setattr(module,'WALLET',wallet)
    settings,authority,_,_,release,wallet_store,risks,_,_=await authority_fixture.ready_fixture(settings,monkeypatch)
    settings=local_settings(settings).model_copy(update={'trading_wallet_address':wallet})
    # A bounded real cadence rendezvous avoids starting a multi-stage fixture
    # in the last seconds of its actual one-minute released target. No clock
    # override, backdated target, or extended production expiry is introduced.
    at=datetime.now(timezone.utc)
    remaining=60-at.second-at.microsecond/1e6
    if remaining<(30 if fault=='expiry_replacement' else 10):await asyncio.sleep(remaining+.01)
    decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    mint=await native_history(settings,decision)
    observed,wallet_proof,economic=wallet_setup(wallet_store,wallet,mint)
    risks.record_wallet(wallet,uuid.uuid4(),observed['event_id'])
    authority.activate(wallet,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for name,state in (('snapshot_collector','observing'),('collection_monitor','healthy'),('backup','archived')):
            conn.execute('''INSERT INTO service_status(name,state,summary) VALUES(%s,%s,'labeled signer admission fixture')
                ON CONFLICT(name) DO UPDATE SET state=excluded.state,updated_at=clock_timestamp()''',(name,state))
        released=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release,)).fetchone()
    formed=targets.TargetStore(settings).record(release,decision)
    assert formed['state']=='formed' and mint in {row['mint'] for row in formed['target']['ranked']}
    identity=uuid.uuid4();request=order('buy').model_copy(update={'wallet':wallet,'order_id':identity,
        'sender_tip_lamports':0 if fault=='sender_tip_missing' else 5000})
    economic=economic|{'network_fee_lamports':47000 if fault=='sender_tip_fee' else 44000}
    intent={'version':'execution_intent_v2','wallet':wallet,'release':str(release),'targetVersion':formed['target_hash'],
        'mint':mint,'side':'buy','action':'labeled_native_entry','policyHash':released['config_hash'],
        'riskHash':digest(risks.inspect(wallet)['manifest']['policy']),'amount':'50000','minimumOutput':str(request.minimum_output),
        'reservedLamports':'3105000','reservedTokenUnits':'0','expectedEffectsHash':'0'*64,
        'limits':{'maximumNetworkLamports':'50000','maximumRentLamports':'3000000',
            'maximumTipLamports':'0' if fault=='sender_tip_limit' else '5000'}}
    if fault=='target':intent['targetVersion']='0'*64
    intent['expectedEffectsHash']=signing.effect_contract(intent)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('''INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash)
            VALUES(%s,%s,%s,%s,%s,%s)''',(identity,digest([intent[k] for k in ('wallet','release','targetVersion','mint','side','action')]),
                wallet,Jsonb(intent),digest(intent),digest(intent)))
    risks.record_wallet(wallet,uuid.uuid4(),observed['event_id'])
    facts={'source_hash':released['source_hash'],'spec':specification(released['manifest']['configuration']),
        'run_id':uuid.UUID(released['manifest']['source_artifact']['run_id']),'variant_id':released['variant_id']}
    if fault=='wallet_bank':economic=economic|{'wallet_native_lamports':economic['wallet_native_lamports']+1}
    settings,_,final,_,technical,calls=await durable(settings,method='buy',request=request,facts=facts,**economic)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('''SELECT q.* FROM jupiter_request q JOIN execution_account_probe p ON p.request_id=q.id
            JOIN execution_simulation_attempt m ON m.probe_id=p.id WHERE m.id=%s''',(final['measurement_id'],)).fetchone()
        build=BuildEvidence.model_validate_json(canonical(row['evidence']))
    def clock(at):return at.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    prepared=final['prepared'];candidate={'messageHash':prepared.message_hash,'unsignedWireHash':prepared.wire_hash,
        'effectsHash':intent['expectedEffectsHash'],'lastValidBlockHeight':prepared.last_valid_block_height}
    commands=[{'kind':'quoted','quote':{'quoteHash':build.digest,'quotedAt':clock(build.received_at),
        'expiresAt':clock(build.received_at+timedelta(seconds=5))}},{'kind':'simulated','candidate':candidate}]
    run_node(settings.database_dsn,"""import {Client} from 'pg';import {Store} from './src/store.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();const s=new Store(c);
      for(const command of COMMANDS)await s.append(INTENT,crypto.randomUUID(),command);await c.end();console.log(true);"""
        .replace('COMMANDS',json.dumps(commands)).replace('INTENT',json.dumps(str(identity))))
    if fault=='wallet_slot':
        later=deepcopy(wallet_proof);at=datetime.now(timezone.utc)
        later.update(from_slot=30,started_at=at.isoformat(),observed_at=at.isoformat())
        for value in later['before'].values():value['context']['slot']=1199
        for value in later['after'].values():value['context']['slot']=1201
        later['core']['response']['context']['slot']=1200
        later['core']['block'].update(parentSlot=1199,blockTime=int(at.timestamp()),blockhash=str(Pubkey.from_bytes(bytes([12])*32)))
        later['history']={key:[{'before':None,'rows':[]}] for key in later['history']}
        newer=wallet_store.reconcile(wallet,uuid.uuid4(),later)
        assert newer['state']['history_complete']
        risks.record_wallet(wallet,uuid.uuid4(),newer['event_id'])
    with psycopg.connect(settings.database_dsn) as conn:install_signer_grants(conn)
    configured=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role=pg_database_owner')})
    with tempfile.TemporaryDirectory(prefix='.peritus-public-admission-fixture-',dir=Path.home()) as directory:
        key=Path(directory)/'public-rfc8032.json';key.write_text(json.dumps(list(bytes(Keypair.from_seed(PUBLIC_SEED)))));key.chmod(0o600)
        signer=signing.SigningStore(configured,node_runtime(),key)
        crypto=signer.crypto;key_operations=[]
        def observed_crypto(body):
            key_operations.append(body['expected']['messageHash']);result=crypto(body)
            with psycopg.connect(settings.database_dsn) as conn:
                assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(len(key_operations)-1,)
                # The actual owner/control lock survives original admission and
                # the key operation. A second session cannot restrict between
                # that check and its durable journal/receipt commit.
                conn.execute("SET LOCAL lock_timeout='5ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    with conn.transaction():conn.execute('SELECT * FROM control WHERE singleton FOR UPDATE')
            if fault=='during_crypto':
                with psycopg.connect(settings.database_dsn) as conn:
                    conn.execute("UPDATE service_status SET state='attention' WHERE name='collection_monitor'")
            return result
        monkeypatch.setattr(signer,'crypto',observed_crypto)
        if fault=='backup':
            with psycopg.connect(settings.database_dsn) as conn:conn.execute("UPDATE service_status SET state='local_only' WHERE name='backup'")
        if fault and not exit_case and fault!='sender_tip' and not transport_case:
            expected={'backup':'recent_offhost_recovery_copy_required','wallet_bank':'original_wallet_prebalance_changed',
                'wallet_slot':'original_technical_bank_precedes_wallet','target':'original_released_engine_receipt_required',
                # Current owner admission includes the collection monitor and
                # is rederived after crypto, before the signing receipt commits.
                'during_crypto':'signer_current_owner_authority_required','sender_tip_limit':'all_in_released_fee_budget_required',
                'sender_tip_fee':'all_in_released_fee_budget_required','sender_tip_missing':'original_sender_tip_required'}[fault]
            with pytest.raises(ValueError,match=expected):signer.sign(identity,final['id'],uuid.uuid4())
            assert len(key_operations)==(1 if fault=='during_crypto' else 0)
            with psycopg.connect(settings.database_dsn) as conn:
                assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
                assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('simulated',)
            return
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
        signed=signer.sign(identity,final['id'],uuid.uuid4())
        assert len(key_operations)==1
        assert not signed['submission_authorized'] and not signed['trading_authorized']
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            proof=conn.execute('SELECT * FROM execution_signing').fetchone()
            assert proof['evidence']['technical_report_hash']==technical['report_hash']
            assert proof['evidence']['target_hash']==formed['target_hash']
            assert conn.execute('SELECT execution_signing_valid(s) AS value FROM execution_signing s').fetchone()['value']
            assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()['phase']=='signed'
        if transport_case:
            import httpx
            from peritus.execution.sender import Sender,SenderError
            from solders.signature import Signature
            calls=[];event=uuid.uuid4()
            expiry_blocked=asyncio.Event();expiry_resume=asyncio.Event()
            if fault.startswith('expiry'):
                from test_settlement import ExpiryFixture
                chain=ExpiryFixture(final,signed,wallet_proof,fault)
            if fault.startswith('settlement'):
                from test_settlement import ChainFixture
                chain=ChainFixture(final,signed,wallet_proof,failed=fault=='settlement_failed',
                    confirmed=fault in ('settlement_fork','settlement_finality_later'),
                    network_fee=60000 if fault=='settlement_adverse_fee' else None)
                if fault in ('settlement_finality_later','settlement_unknown_clock'):chain.raw['blockTime']=None
            # The same actual prepared recipe under the isolated narrow role;
            # no owner/table/key privilege in the Sender connection.
            from test_capture_boundary import ROLE
            with psycopg.connect(settings.database_dsn) as conn:
                assert conn.info.dbname=='peritus_test'
                conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
            execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
            async def respond(request):
                body=json.loads(request.content);calls.append(body['method'])
                if fault.startswith('expiry') and chain.expiring and body['method']!='sendTransaction':
                    if fault=='expiry_cancel' and body['method']=='getTransaction' and chain.transaction_checks==1 and not expiry_resume.is_set():
                        expiry_blocked.set();await expiry_resume.wait()
                    return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':chain.response(body['method'],body['params'])})
                if fault.startswith('settlement') and body['method'] not in ('getBlockHeight','sendTransaction'):
                    value=chain.response(body['method'],body['params'])
                    if fault=='settlement_bad_status' and body['method']=='getSignatureStatuses':value['value'][0]['slot']+=1
                    return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
                if body['method']=='getBlockHeight':return httpx.Response(200,json={'jsonrpc':'2.0','id':1,
                    'result':final['prepared'].last_valid_block_height+1 if fault=='transport_expired' else 100})
                assert str(request.url)=='https://sender.helius-rpc.com/fast?swqos_only=true'
                with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                    attempt=conn.execute('SELECT * FROM execution_sender_attempt WHERE event_id=%s',(uuid.UUID(body['id']),)).fetchone()
                    assert attempt['state']=='reserved' and attempt['request']==body
                    assert risks.missing_original(conn,wallet) is None
                current_wire=signed['wire']
                if fault=='expiry_replacement':
                    with psycopg.connect(settings.database_dsn) as conn:
                        current_wire=conn.execute("SELECT j.payload->'command'->'wire' FROM execution_signing s JOIN execution_journal j ON j.id=s.event_id ORDER BY s.attempt DESC LIMIT 1").fetchone()[0]
                assert body['params'][0]==current_wire['transactionBase64']
                assert body['params'][1]['skipPreflight'] is False and body['params'][1]['maxRetries']==0
                with pytest.raises(SenderError,match='sender_wallet_busy'):
                    await Sender(execution,node_runtime()).send(pool,identity,uuid.uuid4(),client=client)
                if fault=='transport_crash':raise RuntimeError('labeled_crash_after_request_arrival')
                if fault=='transport_cancel':raise asyncio.CancelledError()
                if fault=='transport_backoff':return httpx.Response(429,headers={'Retry-After':'30'},text='labeled unavailable')
                signature=str(Signature.from_bytes(base64.b64decode(current_wire['signatureBase64'])))
                return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':signature})
            async with make_pool(execution.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                sender=Sender(execution,node_runtime())
                if fault=='transport':
                    actual_send=Sender.send;private=settings.data_dir/'signing/source'
                    async def without_signer_scratch(*args,**kwargs):
                        mode=private.stat().st_mode & 0o777;private.chmod(0)
                        try:return await actual_send(*args,**kwargs)
                        finally:private.chmod(mode)
                    monkeypatch.setattr(Sender,'send',without_signer_scratch)
                with psycopg.connect(execution.database_dsn,row_factory=dict_row) as conn:
                    assert conn.execute('SELECT current_user AS who').fetchone()['who']==ROLE
                    assert not conn.execute("SELECT has_table_privilege(current_user,'execution_signing','INSERT') AS allowed").fetchone()['allowed']
                    assert not conn.execute("SELECT has_column_privilege(current_user,'control','execution_mode','UPDATE') AS allowed").fetchone()['allowed']
                if fault=='transport_health':
                    originals=signing.current_originals;checks=[];owner_dsn=settings.database_dsn
                    def changed(settings,conn,root,final_id,**kwargs):
                        checks.append(root['phase'])
                        if len(checks)==3:
                            with psycopg.connect(owner_dsn) as owner:
                                owner.execute("UPDATE service_status SET state='attention' WHERE name='collection_monitor'")
                        return originals(settings,conn,root,final_id,**kwargs)
                    monkeypatch.setattr(signing,'current_originals',changed)
                if fault=='transport_halted':
                    authority.restrict(wallet,uuid.uuid4(),2,'halted')
                    with pytest.raises(ValueError,match='current_owner_authority_required'):
                        await sender.send(pool,identity,event,client=client)
                    assert not calls;return
                if fault=='transport_risk_latch':
                    originals=signing.current_originals
                    def latched(settings,conn,root,final_id,**kwargs):
                        originals(settings,conn,root,final_id,**kwargs)
                        row,state=risks.load(conn,wallet)
                        risks.write(conn,row,state,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'3'*64})
                        raise ValueError('labeled_independent_risk_refusal')
                    monkeypatch.setattr(signing,'current_originals',latched)
                    with pytest.raises(ValueError,match='labeled_independent_risk_refusal'):
                        await sender.send(pool,identity,event,client=client)
                    assert 'effect_discrepancy' in risks.inspect(wallet)['state']['latched_reasons']
                    assert not calls
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(0,)
                    return
                if fault=='transport_expired':
                    with pytest.raises(ValueError,match='journal_process_refused'):await sender.send(pool,identity,event,client=client)
                    assert calls==['getBlockHeight']
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(0,)
                        assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('signed',)
                    return
                if fault in ('transport_crash','transport_cancel'):
                    exception=RuntimeError if fault=='transport_crash' else asyncio.CancelledError
                    with pytest.raises(exception):await sender.send(pool,identity,event,client=client)
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT state FROM execution_sender_attempt').fetchone()==('reserved',)
                    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                        root=sender.root(conn,identity,wallet)
                        with pytest.raises(psycopg.errors.RaiseException,match='Recover original pending Sender'):
                            with conn.transaction():
                                sender.journal.append(conn,root,uuid.uuid4(),{'kind':'chain_failed',
                                    'signatureBase64':signed['wire']['signatureBase64'],'finalized':True,
                                    'errorHash':'1'*64,'walletSnapshotHash':'2'*64})
                    authority.restrict(wallet,uuid.uuid4(),2,'halted')
                    sent=await Sender(execution,node_runtime()).send(pool,identity,event,client=client)
                    assert sent['state']=='unknown'
                elif fault!='expiry_unsent':
                    sent=await sender.send(pool,identity,event,client=client)
                    assert sent['state']==('unknown' if fault in ('transport_health','transport_backoff') else 'accepted') and not sent['trading_authorized'],sent
                if fault!='expiry_unsent':assert await sender.send(pool,identity,event,client=client)==sent
                if fault.startswith('expiry'):
                    from peritus.execution.settlement import Settlement
                    if fault!='expiry_replacement':authority.restrict(wallet,uuid.uuid4(),2,'halted')
                    chain.expiring=True
                    observation=uuid.uuid4();settler=Settlement(execution,node_runtime())
                    if fault=='expiry_after_fork':
                        chain.provisional=True;chain.confirmed=True
                        confirmed=await settler.observe(pool,identity,uuid.uuid4(),client=client)
                        assert confirmed['state']=='confirmed' and wallet_store.inspect(wallet)['state']['positions']
                        chain.orphaned=True
                        rolled_back=await settler.observe(pool,identity,uuid.uuid4(),client=client)
                        assert rolled_back['state']=='rolled_back' and not wallet_store.inspect(wallet)['state']['positions']
                        chain.provisional=False
                    if fault=='expiry_cancel':
                        task=asyncio.create_task(settler.expire(pool,identity,observation,client=client))
                        await asyncio.wait_for(expiry_blocked.wait(),10);task.cancel()
                        with pytest.raises(asyncio.CancelledError):await task
                        expiry_resume.set()
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('unresolved',)
                            assert conn.execute('SELECT count(*) FROM execution_chain_observation').fetchone()==(0,)
                    if fault=='expiry_risk_commit':
                        original=settler.risks.record_wallet_in_transaction
                        def interrupted(*args,**kwargs):
                            original(*args,**kwargs)
                            raise RuntimeError('fixture_expiry_interrupted_after_risk_observation')
                        monkeypatch.setattr(settler.risks,'record_wallet_in_transaction',interrupted)
                        with pytest.raises(RuntimeError,match='fixture_expiry_interrupted_after_risk_observation'):
                            await settler.expire(pool,identity,observation,client=client)
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('unresolved',)
                            assert conn.execute("SELECT count(*) FROM execution_chain_observation WHERE action='expired'").fetchone()==(0,)
                        monkeypatch.setattr(settler.risks,'record_wallet_in_transaction',original)
                    expired=await settler.expire(pool,identity,observation,client=client)
                    success=fault in ('expiry','expiry_risk_commit','expiry_cancel','expiry_unsent','expiry_after_fork','expiry_replacement')
                    assert expired['state']==('expired' if success else 'waiting'),expired
                    before=len(calls)
                    assert await settler.expire(pool,identity,observation,client=client)==expired
                    assert len(calls)==before
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('expired' if success else 'unresolved',)
                        assert conn.execute("SELECT count(*) FROM execution_risk_event WHERE command->>'outcome'='expired_unlanded'").fetchone()==(1 if success and fault!='expiry_unsent' else 0,)
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                        if fault=='expiry_unsent':
                            assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(0,)
                            assert not risks.inspect(wallet)['state']['submissions']
                    if success:
                        state=wallet_store.inspect(wallet)['state'];assert state['history_complete'] and not state['positions'] and not state['pending']
                        assert state['network_fees_lamports']=='5000'
                        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_unlanded_expiry_restore_v1_begin')
                        end=recipe.index('  -- original_unlanded_expiry_restore_v1_end',start);check='DO $$ BEGIN\n'+recipe[start:end]+'END $$;'
                        with psycopg.connect(settings.database_dsn) as conn:conn.execute(check)
                    if fault=='expiry_replacement':
                        from peritus.execution.intent_orders import IntentOrders
                        from peritus.execution import quote_operations
                        before=len(calls);orders=IntentOrders(execution,node_runtime())
                        fresh=orders.replace(identity)
                        assert fresh['bound_intent_id']==identity and fresh['bound_attempt']==1
                        assert fresh['order_id']!=identity and fresh['id']!=request.operation_id
                        assert orders.prepare(identity)==fresh and len(calls)==before
                        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                            root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
                            old=conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(identity,)).fetchone()
                            assert root['phase']=='reserved' and not quote_operations.intent_binding(old,root,1)
                            assert quote_operations.intent_binding(fresh,root,1)
                            assert conn.execute('SELECT count(*) AS n FROM execution_signing').fetchone()['n']==1
                            assert conn.execute('SELECT count(*) AS n FROM execution_sender_attempt').fetchone()['n']==1
                        with psycopg.connect(execution.database_dsn) as conn:
                            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                                with conn.transaction():conn.execute('SELECT * FROM research_run')
                            for field,value in (('bound_attempt',2),('side','sell')):
                                changed=quote_operations.from_row(fresh).model_copy(update={'operation_id':uuid.uuid4(),'order_id':uuid.uuid4()})
                                plan,values,sql=quote_operations.admission_plan(execution,changed,facts['run_id'],facts['variant_id'],identity,1)
                                values[field]=value
                                with pytest.raises(psycopg.errors.RaiseException,match='original reserved intent'):
                                    with conn.transaction():conn.execute(sql,list(values.values()))
                            changed=quote_operations.from_row(fresh).model_copy(update={'operation_id':uuid.uuid4(),'order_id':uuid.uuid4()})
                            plan,values,sql=quote_operations.admission_plan(execution,changed,facts['run_id'],facts['variant_id'],identity,1)
                            with pytest.raises(psycopg.errors.UniqueViolation):
                                with conn.transaction():conn.execute(sql,list(values.values()))
                        from peritus.execution import wallet_source
                        waiting=(fresh['not_before']-datetime.now(timezone.utc)).total_seconds()
                        if waiting>0:await asyncio.sleep(waiting+.01)
                        source=await wallet_source.run(pool,execution,wallet,client=client)
                        assert source['state']=='reconciled'
                        risks.record_wallet(wallet,uuid.uuid4(),source['event_id'])
                        assert orders.prepare(identity)==fresh
                        _,_,next_final,_,_,_=await durable(settings,method='buy',request=quote_operations.from_row(fresh),facts=facts,
                            bank_slot=chain.bank_base+200,preserve_order_clock=True,intent_id=identity,attempt=1,
                            observed_height=chain.last_valid+11,blockhash_seed=17,last_valid_height=chain.last_valid+200,**economic)
                        source=await wallet_source.run(pool,execution,wallet,client=client)
                        assert source['state']=='reconciled'
                        risks.record_wallet(wallet,uuid.uuid4(),source['event_id'])
                        with orders.risks.transaction(wallet) as conn:
                            root=orders.root(conn,identity);quote=quote_operations.receipt(
                                conn.execute('SELECT * FROM jupiter_request WHERE operation_id=%s',(fresh['id'],)).fetchone(),quote_operations.from_row(fresh))['evidence']
                            p=orders.journal.append(conn,root,uuid.uuid4(),{'kind':'quoted','quote':{'quoteHash':quote.digest,
                                'quotedAt':clock(quote.received_at),'expiresAt':clock(quote.received_at+timedelta(seconds=5))}})
                            root=orders.root(conn,identity);candidate=next_final['prepared']
                            orders.journal.append(conn,root,uuid.uuid4(),{'kind':'simulated','candidate':{
                                'messageHash':candidate.message_hash,'unsignedWireHash':candidate.wire_hash,'effectsHash':intent['expectedEffectsHash'],
                                'lastValidBlockHeight':candidate.last_valid_block_height}})
                        with psycopg.connect(settings.database_dsn) as conn:install_signer_grants(conn)
                        new_signer=signing.SigningStore(configured,node_runtime(),key)
                        new_signed=new_signer.sign(identity,next_final['id'],uuid.uuid4())
                        assert new_signed['wire']['wireHash']!=signed['wire']['wireHash']
                        assert not new_signed['submission_authorized']
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT attempt FROM execution_signing ORDER BY attempt').fetchall()==[(0,),(1,)]
                            assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(1,)
                            conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
                        second_event=uuid.uuid4()
                        second=await Sender(execution,node_runtime()).send(pool,identity,second_event,client=client)
                        assert second['state']=='accepted'
                        assert not wallet_store.inspect(wallet)['state']['positions']
                        with psycopg.connect(settings.database_dsn) as conn:
                            proof=json.loads(conn.execute("SELECT command->>'canonical_proof' FROM execution_wallet_event WHERE id=%s",(source['event_id'],)).fetchone()[0])
                        from test_settlement import ChainFixture
                        old_chain=chain
                        chain=ChainFixture(next_final,new_signed,proof,landing_slot=old_chain.bank_base+201,height=old_chain.last_valid+12)
                        chain.expiring=True
                        completion_event=uuid.uuid4()
                        completed=await Settlement(execution,node_runtime()).observe(pool,identity,completion_event,client=client)
                        assert completed['state']=='finalized',completed
                        actual=wallet_store.inspect(wallet)['state']
                        assert actual['history_complete'] and actual['positions'][mint]['basis_lamports']=='49204'
                        assert actual['network_fees_lamports']=='49000'
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(2,)
                            assert conn.execute("SELECT command->>'outcome' FROM execution_risk_event WHERE command->>'kind'='outcome' ORDER BY sequence").fetchall()==[('expired_unlanded',),('success',)]
                        authority.restrict(wallet,uuid.uuid4(),2,'halted')
                        before_wallet=wallet_store.inspect(wallet);before_risk=risks.inspect(wallet);before=len(calls)
                        dump=settings.data_dir/'public-replacement.dump'
                        with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
                        done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                            assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
                        done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        recipe=Path('deploy/restore-check.sh').read_text()
                        with psycopg.connect(settings.database_dsn) as conn:
                            for name in ('actual_wallet_ledger_restore_v1','original_execution_signing_restore_v1',
                                'original_sender_attempt_restore_v1','original_chain_observation_restore_v1',
                                'original_unlanded_expiry_restore_v1','original_held_bank_marks_restore_v2',
                                'original_quote_attempt_binding_restore_v1'):
                                start=recipe.index('  -- '+name+'_begin');end=recipe.index('  -- '+name+'_end',start)
                                conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
                        assert wallet_store.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
                        def forbidden(*args):raise AssertionError('Retained replacement recovery cannot repeat admission or crypto')
                        for cached_signer in (signer,new_signer):
                            monkeypatch.setattr(cached_signer,'originals',forbidden);monkeypatch.setattr(cached_signer,'crypto',forbidden)
                        assert signer.sign(identity,final['id'],signed['event_id'])==signed|{'deduplicated':True}
                        assert new_signer.sign(identity,next_final['id'],new_signed['event_id'])==new_signed|{'deduplicated':True}
                        assert await Sender(execution,node_runtime()).send(pool,identity,event,client=client)==sent
                        assert await Sender(execution,node_runtime()).send(pool,identity,second_event,client=client)==second
                        assert await Settlement(execution,node_runtime()).expire(pool,identity,observation,client=client)==expired
                        assert await Settlement(execution,node_runtime()).observe(pool,identity,completion_event,client=client)==completed
                        assert len(calls)==before
                        return
                    if fault=='expiry':
                        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                            row=conn.execute("SELECT * FROM execution_chain_observation WHERE action='expired'").fetchone()
                            original=conn.execute('SELECT * FROM execution_signing').fetchone()
                            root=settler.sender.root(conn,identity,wallet)
                            terminal=conn.execute('SELECT payload FROM execution_journal WHERE id=%s',(row['journal_event_id'],)).fetchone()['payload']
                            from peritus.execution.accounts import stamp
                            with pytest.raises(ValueError,match='freshness'):
                                settler.expiry_proof(conn,root,original,row['packet'],row['reconciliation_event_id'],stamp(terminal['at'])+timedelta(seconds=6))
                            with pytest.raises(psycopg.errors.RaiseException,match='Original unlanded expiry'):
                                with conn.transaction():
                                    corrupted=deepcopy(row['packet']);corrupted['expiry']['status_after']['value']=[{'confirmationStatus':'processed'}]
                                    conn.execute('ALTER TABLE execution_chain_observation DISABLE TRIGGER USER')
                                    conn.execute('UPDATE execution_chain_observation SET packet=%s,canonical_packet=%s,packet_hash=%s WHERE id=%s',
                                        (Jsonb(corrupted),canonical(corrupted).decode(),digest(corrupted),row['id']))
                                    conn.execute('ALTER TABLE execution_chain_observation ENABLE TRIGGER USER');conn.execute(check)
                        before_wallet=wallet_store.inspect(wallet);before_risk=risks.inspect(wallet)
                        dump=settings.data_dir/'public-expiry.dump'
                        with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
                        done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                            assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
                        done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        with psycopg.connect(settings.database_dsn) as conn:conn.execute(check)
                        assert wallet_store.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
                        assert await settler.expire(pool,identity,observation,client=client)==expired
                        assert len(calls)==before
                    return
                if fault.startswith('settlement'):
                    from peritus.execution.settlement import Settlement
                    observation=uuid.uuid4();settler=Settlement(execution,node_runtime())
                    authority.restrict(wallet,uuid.uuid4(),2,'halted') # Observation/recovery does not require renewed trading authority.
                    if fault=='settlement_risk_commit':
                        original=settler.risks.record_wallet_in_transaction
                        def interrupted(*args,**kwargs):
                            original(*args,**kwargs)
                            raise RuntimeError('fixture_interrupted_after_risk_observation')
                        monkeypatch.setattr(settler.risks,'record_wallet_in_transaction',interrupted)
                        with pytest.raises(RuntimeError,match='fixture_interrupted_after_risk_observation'):
                            await settler.observe(pool,identity,observation,client=client)
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('confirmed',)
                            assert conn.execute("SELECT count(*) FROM execution_chain_observation WHERE action='finalized'").fetchone()==(0,)
                        assert wallet_store.inspect(wallet)['state']['history_complete']
                        before=chain.calls.count('getTransaction');assert before==1
                        monkeypatch.setattr(settler.risks,'record_wallet_in_transaction',original)
                    settled=await settler.observe(pool,identity,observation,client=client)
                    if fault=='settlement_risk_commit':assert chain.calls.count('getTransaction')==before
                    if fault=='settlement_bad_status':
                        assert settled['state']=='waiting',settled
                        assert not wallet_store.inspect(wallet)['state']['positions'];return
                    if fault=='settlement_fork':
                        assert settled['state']=='confirmed',settled
                        first=wallet_store.inspect(wallet)['state'];assert first['pending'] and first['positions'][mint]['units']=='100'
                        chain.orphaned=True
                        reverted=await settler.observe(pool,identity,uuid.uuid4(),client=client)
                        assert reverted['state']=='rolled_back',reverted
                        state=wallet_store.inspect(wallet)['state']
                        assert not state['positions'] and not state['pending'] and not state['history_complete']
                        with psycopg.connect(settings.database_dsn) as conn:
                            assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('unresolved',)
                        return
                    if fault=='settlement_finality_later':
                        assert settled['state']=='confirmed',settled
                        assert wallet_store.inspect(wallet)['state']['pending']
                        chain.confirmed=False;chain.raw['blockTime']=int(datetime.now(timezone.utc).timestamp())
                        observation=uuid.uuid4()
                        settled=await settler.observe(pool,identity,observation,client=client)
                    assert settled['state']==('failed' if fault=='settlement_failed' else 'finalized'),settled
                    assert await settler.observe(pool,identity,observation,client=client)==settled
                    s=wallet_store.inspect(wallet)['state']
                    assert s['history_complete'] and not s['pending'] and not s['issues']
                    if fault=='settlement_failed':
                        assert not s['positions'] and s['network_fees_lamports']=='49000' and s['realized_pnl_lamports']=='-49000'
                    else:
                        assert s['positions'][mint]['units']=='100'
                        assert s['positions'][mint]['basis_lamports']==('65204' if fault=='settlement_adverse_fee' else '49204')
                    if fault=='settlement_adverse_fee':
                        risk_state=risks.inspect(wallet)['state']
                        assert 'effect_discrepancy' in risk_state['latched_reasons']
                        assert s['network_fees_lamports']=='65000'
                    if fault=='settlement_unknown_clock':
                        from peritus.execution import wallet_risk,accounts
                        state=risks.inspect(wallet)['state'];o=state['observation'];h=o['holdings'][0]
                        assert o['version']=='execution_risk_observation_v2' and h['exit_due_at']==o['observed_at']
                        now=datetime.now(timezone.utc)
                        reduction={'side':'sell','mint':mint,'intent_id':str(uuid.uuid4()),'target':None,
                            'cash_lamports':'55000','token_units':'100','quote_at':now.isoformat(),
                            'impact_bps':0,'deterioration_bps':0,'slippage_bps':300}
                        assert wallet_risk.assess(risks.inspect(wallet)['manifest'],state,reduction,now)['numerically_admissible']
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('failed' if fault=='settlement_failed' else 'finalized',)
                    if fault=='settlement':
                        before=len(calls);risk_before=risks.inspect(wallet);wallet_before=wallet_store.inspect(wallet)
                        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_chain_observation_restore_v1_begin')
                        end=recipe.index('  -- original_chain_observation_restore_v1_end',start)
                        check='DO $$ BEGIN\n'+recipe[start:end]+'END $$;'
                        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                            assert conn.execute('SELECT bool_and(execution_chain_observation_valid(o)) AS ok FROM execution_chain_observation o').fetchone()['ok']
                            conn.execute(check)
                            for sql in ('DELETE FROM execution_chain_observation','TRUNCATE execution_chain_observation',
                                'UPDATE execution_chain_observation SET packet_hash=packet_hash'):
                                with pytest.raises(psycopg.errors.RaiseException):
                                    with conn.transaction():conn.execute(sql)
                            with pytest.raises(psycopg.errors.RaiseException,match='chain observation proof'):
                                with conn.transaction():
                                    conn.execute('ALTER TABLE execution_chain_observation DISABLE TRIGGER USER')
                                    conn.execute("UPDATE execution_chain_observation SET packet_hash=repeat('0',64)")
                                    conn.execute('ALTER TABLE execution_chain_observation ENABLE TRIGGER USER')
                                    conn.execute(check)
                        dump=settings.data_dir/'public-settlement.dump'
                        with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
                        done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                            assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
                        done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
                        assert done.returncode==0,done.stderr.decode()
                        with psycopg.connect(settings.database_dsn) as conn:conn.execute(check)
                        assert risks.inspect(wallet)==risk_before and wallet_store.inspect(wallet)==wallet_before
                        assert await settler.observe(pool,identity,observation,client=client)==settled
                        assert len(calls)==before
                    return
                if fault=='transport_backoff':
                    with pytest.raises(SenderError,match='sender_interval_or_backoff_not_due'):
                        await sender.send(pool,identity,uuid.uuid4(),client=client)
                if fault=='transport':
                    before_risk=risks.inspect(wallet);before_wallet=wallet_store.inspect(wallet)
                    recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_sender_attempt_restore_v1_begin')
                    end=recipe.index('  -- original_sender_attempt_restore_v1_end',start);block_sql='DO $$ BEGIN\n'+recipe[start:end]+'END $$;'
                    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                        assert conn.execute('SELECT execution_sender_attempt_valid(a) AS value FROM execution_sender_attempt a').fetchone()['value']
                        for sql in ('DELETE FROM execution_sender_attempt','TRUNCATE execution_sender_attempt',
                            "UPDATE execution_sender_attempt SET request_hash=repeat('0',64)"):
                            with pytest.raises(psycopg.errors.RaiseException):
                                with conn.transaction():conn.execute(sql)
                        conn.execute(block_sql)
                        with pytest.raises(psycopg.errors.RaiseException,match='Sender request or outcome proof mismatch'):
                            with conn.transaction():
                                conn.execute('ALTER TABLE execution_sender_attempt DISABLE TRIGGER execution_sender_attempt_guard')
                                conn.execute("UPDATE execution_sender_attempt SET request_hash=repeat('0',64)")
                                conn.execute('ALTER TABLE execution_sender_attempt ENABLE TRIGGER execution_sender_attempt_guard')
                                conn.execute(block_sql)
                    dump=settings.data_dir/'public-sender.dump'
                    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
                    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
                    assert done.returncode==0,done.stderr.decode()
                    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
                    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
                    assert done.returncode==0,done.stderr.decode()
                    with psycopg.connect(settings.database_dsn) as conn:conn.execute(block_sql)
                    assert risks.inspect(wallet)==before_risk and wallet_store.inspect(wallet)==before_wallet
                    assert await Sender(execution,node_runtime()).send(pool,identity,event,client=client)==sent
            assert calls==(['getBlockHeight'] if fault=='transport_health' else ['getBlockHeight','sendTransaction'])
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                assert risks.missing_original(conn,wallet) is None
                assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()['phase']=='unresolved'
                assert conn.execute('SELECT count(*) AS n FROM execution_sender_attempt').fetchone()['n']==1
                assert not wallet_store.inspect(wallet)['state']['positions']
            return
        landing=fixture_landing(final,signed['wire']);block=str(Pubkey.from_bytes(bytes([10])*32))
        if sender_case:
            from peritus.execution import wallet_ledger,wallet_receipt
            # An observed expense exceeding even a zero ceiling stays in the
            # financial book with a discrepancy; it cannot be ignored as rent.
            bounded,accepted,_=wallet_ledger.apply(observed['state'],wallet_receipt.normalize(landing),
                receipt_id='labeled_zero_tip_ceiling',block_hash=block,transaction_index=0,
                intent=intent|{'id':str(identity),'limits':intent['limits']|{'maximumTipLamports':'0'}})
            assert accepted and 'actual_sender_tip_over_limit' in bounded['issues']
            assert bounded['positions'][mint]['basis_lamports']=='49204'
        receipt=wallet_store.retain(wallet,landing,block,0)
        applied=wallet_store.append(wallet,uuid.uuid4(),{'kind':'apply','receipt_id':receipt})
        assert applied['result']['applied'] and not applied['state']['issues'],applied['state']['issues']
        position=applied['state']['positions'][mint]
        expected_basis='49204'
        assert position['units']=='100' and position['basis_known'] and position['basis_lamports']==expected_basis
        if sender_case:
            tipped,_,_=fixture_settlement(settings,wallet_store,risks,identity,final,signed,landing,receipt,wallet_proof)
            assert tipped['state']['positions'][mint]['basis_lamports']=='49204'
            assert tipped['state']['network_fees_lamports']=='49000'
        if exit_case:
            held,held_proof,sell_economic=fixture_settlement(settings,wallet_store,risks,identity,final,signed,landing,receipt,wallet_proof)
            assert authority.restrict(wallet,uuid.uuid4(),2,'reduce_only')['state']['mode']=='reduce_only'
            with psycopg.connect(settings.database_dsn) as conn:
                conn.execute("UPDATE service_status SET state='attention' WHERE name IN ('collection_monitor','snapshot_collector')")
                conn.execute("UPDATE service_status SET state='local_only' WHERE name='backup'")
            sell_economic=sell_economic|{'network_fee_lamports':44000}
            producer=fault in ('protective_exit_producer','protective_exit_producer_halted')
            if producer:
                from peritus.execution.intent_orders import IntentOrders
                from peritus.execution import quote_operations
                from test_capture_boundary import ROLE
                with psycopg.connect(settings.database_dsn) as conn:
                    conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
                orders=IntentOrders(configured,node_runtime())
                if fault=='protective_exit_producer_halted':
                    authority.restrict(wallet,uuid.uuid4(),3,'halted')
                    with pytest.raises(ValueError,match='current_owner_authority_required'):orders.protect(mint)
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(1,)
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                        assert conn.execute("SELECT count(*) FROM jupiter_build_operation WHERE side='sell'").fetchone()==(0,)
                    return
                planned=orders.protect(mint);exit_id=uuid.UUID(planned['intent_id'])
                assert exit_id==uuid.uuid5(identity,'position-protection')
                assert orders.protect(mint)['intent_id']==str(exit_id)
                with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                    exit_intent=conn.execute('SELECT intent FROM execution_intent WHERE id=%s',(exit_id,)).fetchone()['intent']
                    original=conn.execute('SELECT * FROM jupiter_build_operation WHERE bound_intent_id=%s',(exit_id,)).fetchone()
                    exit_request=quote_operations.from_row(original)
                    assert original['bound_attempt']==0 and original['order_id']==exit_id
                    assert exit_intent['action']=='position_protection' and exit_intent['amount']=='100'
                    assert conn.execute('SELECT count(*) AS n FROM execution_signing').fetchone()['n']==1
                    install_signer_grants(conn)
            else:
                exit_id=uuid.uuid4();exit_request=order('sell').model_copy(update={'wallet':wallet,'order_id':exit_id,'amount':100,
                    'sender_tip_lamports':0 if fault=='protective_exit_missing_tip' else 5000})
                exit_intent=intent|{'side':'sell','action':'labeled_protective_exit','targetVersion':'0'*64,'amount':'100',
                    'reservedLamports':'3055000','reservedTokenUnits':'100','expectedEffectsHash':'0'*64}
                exit_intent['expectedEffectsHash']=signing.effect_contract(exit_intent)
                with psycopg.connect(settings.database_dsn) as conn:
                    conn.execute('''INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash)
                        VALUES(%s,%s,%s,%s,%s,%s)''',(exit_id,digest([exit_intent[k] for k in ('wallet','release','targetVersion','mint','side','action')]),
                            wallet,Jsonb(exit_intent),digest(exit_intent),digest(exit_intent)))
                risks.record_wallet(wallet,uuid.uuid4(),held['event_id'])
            _,_,exit_final,_,_,_=await durable(settings,method='sell',request=exit_request,facts=facts,quoted_output=196,
                bank_slot=1000 if fault=='protective_exit_old_bank' else 1200,
                preserve_order_clock=producer,intent_id=exit_id if producer else None,attempt=0 if producer else None,
                movements={'amount':100,'base':100,'pool_quote':199,'protocol':1,'creator':1,'user_quote':196},
                event_amounts=(100,1,1,30,10),**sell_economic)
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                row=conn.execute('''SELECT q.* FROM jupiter_request q JOIN execution_account_probe p ON p.request_id=q.id
                    JOIN execution_simulation_attempt m ON m.probe_id=p.id WHERE m.id=%s''',(exit_final['measurement_id'],)).fetchone()
                exit_build=BuildEvidence.model_validate_json(canonical(row['evidence']))
            candidate=exit_final['prepared']
            if fault in ('protective_exit','protective_exit_valuation','protective_exit_producer'):
                marked=risks.record_wallet(wallet,uuid.uuid4(),held['event_id'],marks={mint:exit_final['id']})
                assert marked['state']['observation']['version']=='execution_risk_observation_v2'
                assert marked['state']['observation']['holdings'][0]['retained_basis_lamports']=='2123284'
            fixture_journal(settings,exit_id,[{'kind':'quoted','quote':{'quoteHash':exit_build.digest,
                'quotedAt':clock(exit_build.received_at),'expiresAt':clock(exit_build.received_at+timedelta(seconds=5))}},
                {'kind':'simulated','candidate':{'messageHash':candidate.message_hash,'unsignedWireHash':candidate.wire_hash,
                    'effectsHash':exit_intent['expectedEffectsHash'],'lastValidBlockHeight':candidate.last_valid_block_height}}])
            if fault=='protective_exit_halted':authority.restrict(wallet,uuid.uuid4(),3,'halted')
            if fault not in ('protective_exit','protective_exit_valuation','protective_exit_producer'):
                expected={'protective_exit_halted':'current_owner_authority_required',
                    'protective_exit_old_bank':'technical_bank_precedes_wallet',
                    'protective_exit_missing_tip':'original_sender_tip_required'}[fault]
                with pytest.raises(ValueError,match=expected):signer.sign(exit_id,exit_final['id'],uuid.uuid4())
                assert len(key_operations)==1
                with psycopg.connect(settings.database_dsn) as conn:
                    assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(exit_id,)).fetchone()==('simulated',)
                    assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                return
            if fault=='protective_exit_valuation':
                from peritus.execution.wallet_risk_store import RiskStore
                original_assess=RiskStore.assess_in_transaction;valuations=[]
                def advance_risk_head(store,conn,*args,**kwargs):
                    result=original_assess(store,conn,*args,**kwargs)
                    if not valuations:
                        row,state=store.load(conn,wallet);valuations.append(store.write(conn,row,state,uuid.uuid4(),{'kind':'valuation'}))
                    return result
                monkeypatch.setattr(RiskStore,'assess_in_transaction',advance_risk_head)
            exit_signed=signer.sign(exit_id,exit_final['id'],uuid.uuid4())
            assert len(key_operations)==2 and not exit_signed['submission_authorized']
            exit_landing=fixture_landing(exit_final,exit_signed['wire']);exit_landing['slot']=1201
            exit_receipt=wallet_store.retain(wallet,exit_landing,str(Pubkey.from_bytes(bytes([14])*32)),0)
            exited=wallet_store.append(wallet,uuid.uuid4(),{'kind':'apply','receipt_id':exit_receipt})
            assert exited['result']['applied'] and not exited['state']['issues'],exited
            flat,_,_=fixture_settlement(settings,wallet_store,risks,exit_id,exit_final,exit_signed,exit_landing,exit_receipt,held_proof)
            # Closed per-mint results remain in the immutable receipt event;
            # reconciliation compacts the active watch once units/basis are zero.
            p=exited['state']['positions'][mint]
            assert p['units']=='0' and p['basis_lamports']=='0' and p['realized_pnl_lamports']=='-98008'
            assert mint not in flat['state']['positions']
            assert flat['state']['realized_pnl_lamports']=='-103008'
            assert flat['state']['network_fees_lamports']=='93000'
            if producer:
                with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                    with pytest.raises(ValueError,match='original_finalized_exit_cooldown'):
                        orders.cooldown(conn,mint,facts['spec'],datetime.now(timezone.utc))
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                assert risks.missing_original(conn,wallet) is None
                assert conn.execute("SELECT count(*) AS n FROM execution_intent WHERE phase='finalized'").fetchone()['n']==2
                assert conn.execute("SELECT count(*) AS n FROM execution_journal WHERE jsonb_array_length(payload->'projection'->'discrepancies')>0").fetchone()['n']==0
        # Original recovery over the mutually authenticated socket grants no new
        # calculation, key operation or later submission freshness.
        def forbidden(*args):raise AssertionError('Original signed recovery cannot repeat admission or key access')
        monkeypatch.setattr(signer,'crypto',forbidden);monkeypatch.setattr(signer,'originals',forbidden)
        async with service.endpoint(configured,address,os.getuid(),signer):
            recovered=await SignerClient(os.getuid(),address).call({'version':'execution_signer_v1','action':'sign',
                'intent_id':str(identity),'final_id':final['id'],'event_id':str(proof['event_id'])})
            assert recovered['status']=='completed' and recovered['result']==signed|{'deduplicated':True}
        if exit_case or sender_case:
            # Restore the complete coupled chain, not just isolated signature
            # rows. The external key remains the public RFC fixture only.
            before_wallet=wallet_store.inspect(wallet);before_risk=risks.inspect(wallet)
            dump=settings.data_dir/'coupled-public-exit.dump'
            with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
            done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
            assert done.returncode==0,done.stderr.decode()
            with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                assert conn.info.dbname=='peritus_test'
                conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
            done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
            assert done.returncode==0,done.stderr.decode()
            assert wallet_store.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
            recipe=Path('deploy/restore-check.sh').read_text()
            with psycopg.connect(settings.database_dsn) as conn:
                for name in ('actual_wallet_ledger_restore_v1','original_execution_signing_restore_v1',
                    'execution_intent_contracts_restore_v2','original_sender_tip_restore_v1','original_quote_attempt_binding_restore_v1'):
                    start=recipe.index('  -- '+name+'_begin');end=recipe.index('  -- '+name+'_end',start)
                    conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
            assert signer.sign(identity,final['id'],proof['event_id'])==signed|{'deduplicated':True}
            if exit_case:assert signer.sign(exit_id,exit_final['id'],exit_signed['event_id'])==exit_signed|{'deduplicated':True}
