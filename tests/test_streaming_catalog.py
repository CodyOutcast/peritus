from datetime import datetime,timedelta,timezone
from pathlib import Path

import pytest

from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.research import catalog as current,dataset
from peritus.research.files import canonical,checksum
from peritus.research.finalists import WINDOW_LOCK
from peritus.research.tools import json_value
from test_private_evaluation import add_native


@pytest.mark.asyncio
@pytest.mark.parametrize('compact',[False,True])
async def test_streamed_catalog_and_frozen_bytes_match_original_contract(settings,tmp_path,compact):
    begin=(datetime.now(timezone.utc)-timedelta(days=2)).replace(hour=0,minute=0,second=0,microsecond=0)
    end=begin+timedelta(days=1)
    for minute in (1,2):await add_native(settings,{'begins_at':begin+timedelta(minutes=minute)})
    options={'evidence_windows':[dict(begins_at=begin,ends_at=end)]} if compact else dict(period_start=begin,period_end=end)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            await c.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'labeled native catalog comparison')",(begin,end))
        original,gaps=await dataset.catalog(pool,24,**options)
        streamed,missing=await current.catalog(pool,24,**options)
        assert canonical(json_value(streamed))==canonical(json_value(original)) and gaps==missing
        decoder=Decoder(Path('config'))
        old=dataset.freeze(settings.data_dir,original,gaps,tmp_path/'old',decoder,'a'*64,**({'evidence_windows':options['evidence_windows']} if compact else {}))
        new=dataset.freeze(settings.data_dir,streamed,missing,tmp_path/'new',decoder,'a'*64,**({'evidence_windows':options['evidence_windows']} if compact else {}))
        assert old==new and checksum(tmp_path/'old/rounds.jsonl.gz')==checksum(tmp_path/'new/rounds.jsonl.gz')
        async with pool.connection() as c:
            assert (await (await c.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='development_catalog'")).fetchone())['n']==2


@pytest.mark.asyncio
async def test_failed_stream_retains_disclosure_and_releases_window_fence(settings,monkeypatch):
    begin=(datetime.now(timezone.utc)-timedelta(days=2)).replace(hour=0,minute=0,second=0,microsecond=0)
    end=begin+timedelta(days=1)
    await add_native(settings,{'begins_at':begin+timedelta(minutes=1)})
    async def fail(*a,**kw):raise RuntimeError('Labeled interrupted metadata stream')
    monkeypatch.setattr(current,'read_records',fail)
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(RuntimeError,match='interrupted metadata stream'):
            await current.catalog(pool,24,period_start=begin,period_end=end)
        async with pool.connection() as c:
            assert (await (await c.execute('SELECT pg_try_advisory_lock(%s) AS held',(WINDOW_LOCK,))).fetchone())['held']
            await c.execute('SELECT pg_advisory_unlock(%s)',(WINDOW_LOCK,))
            assert (await (await c.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='development_catalog'")).fetchone())['n']==1
