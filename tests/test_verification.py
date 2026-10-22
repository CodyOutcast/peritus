import copy
from datetime import datetime, timezone
import json
from pathlib import Path

import polars as pl
import pytest

from peritus.data.segments import Segments, register
from peritus.data.solana import Decoder, DecodeError, AMM
from peritus.db import make_pool


@pytest.fixture
def receipt():
    return json.loads(Path('tests/fixtures/migration.json').read_text())


def test_real_canonical_migration_and_forged_logs_fail_closed(receipt):
    decoder=Decoder(Path('config'))
    evidence=decoder.graduation(receipt['transaction'],receipt['mint'])
    assert evidence['slot']==459175945
    assert evidence['quote_mint']=='So11111111111111111111111111111111111111112'
    forged=copy.deepcopy(receipt['transaction'])
    forged['meta']['logMessages']=[line.replace(AMM,'11111111111111111111111111111111') for line in forged['meta']['logMessages']]
    forged['meta']['innerInstructions']=[]
    with pytest.raises(DecodeError,match='Authenticated'):
        decoder.graduation(forged,receipt['mint'])
    failed=copy.deepcopy(receipt['transaction'])
    failed['meta']['err']={'InstructionError':[0,'failed']}
    with pytest.raises(DecodeError):
        decoder.graduation(failed,receipt['mint'])


def test_authenticated_event_cpi_survives_truncated_logs_and_wrong_authority_fails(receipt):
    decoder=Decoder(Path('config'));tx=copy.deepcopy(receipt['transaction'])
    tx['meta']['logMessages']=[]
    assert decoder.graduation(tx,receipt['mint'])['pool']==decoder.graduation(receipt['transaction'],receipt['mint'])['pool']
    assert decoder.migration_mints(tx)==[receipt['mint']]
    # Removing the CPI's event-authority account removes the remaining proof.
    for group in tx['meta']['innerInstructions']:
        for ix in group['instructions']:
            ix['accounts']=[]
    with pytest.raises(DecodeError):decoder.graduation(tx,receipt['mint'])


def test_v1_inline_accounts_and_future_versions_fail_closed(receipt):
    decoder=Decoder(Path('config'));tx=copy.deepcopy(receipt['transaction'])
    message=tx['transaction']['message'];keys,_=decoder.compiled_instructions(tx)
    message['accountKeys']=keys;message.pop('addressTableLookups',None)
    tx['meta']['loadedAddresses']={'writable':[],'readonly':[]};tx['version']=1
    message['transactionConfig']={'computeUnitLimit':500000,'loadedAccountsDataSizeLimit':67108864}
    assert decoder.graduation(tx,receipt['mint'])['pool']==decoder.graduation(receipt['transaction'],receipt['mint'])['pool']
    tx['version']=2
    with pytest.raises(DecodeError,match='version'):decoder.graduation(tx,receipt['mint'])


@pytest.mark.asyncio
async def test_chain_replay_provenance_and_available_time(database,tmp_path,receipt):
    observed=datetime.now(timezone.utc)
    discovery=Segments(tmp_path)
    discovery.append({'mint':receipt['mint'],'signature':receipt['signature']},observed)
    chain=Segments(tmp_path,source='helius')
    chain.append(receipt,observed)
    manifest=chain.seal()
    decoder=Decoder(Path('config'))
    async with make_pool(database) as pool:
        await register(pool,tmp_path,discovery.seal())
        await register(pool,tmp_path,manifest,decoder)
        await register(pool,tmp_path,manifest,decoder)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM market')).fetchone()
            count=await (await conn.execute('SELECT count(*) AS n FROM artifact')).fetchone()
        assert row['verification_state']=='verified'
        assert str(row['verification_artifact'])==manifest['id']
        assert row['verified_available_at']==observed
        assert row['verified_graduation_at']<observed
        assert count['n']==3  # discovery, raw chain, normalized Parquet
    parquet=next((tmp_path/'normalized/graduations').glob('*.parquet'))
    normalized=pl.read_parquet(parquet).to_dicts()
    assert len(normalized)==1
    assert normalized[0]['available_at']==observed.isoformat()
    assert normalized[0]['raw_sha256']==manifest['sha256']
    assert not chain.recover()  # do not rescan already committed history on restart
