"""Only the redundant COS transfer object is eligible for early retirement."""
import os
from datetime import datetime,timezone,timedelta
import psycopg
import pytest

from peritus.db import make_pool
from peritus.operations import job_archive
from peritus.research import jobs
from peritus.research.files import checksum
from test_cleanup_operations import cleanup
from test_job_archive import archive_settings,archives,store
from test_research_jobs import job_settings,queued


@pytest.mark.asyncio
async def test_early_upload_retirement_keeps_originals_cos_and_locked_or_pending_bytes(archive_settings,store,monkeypatch):
    s=archive_settings
    identity,_,_=await queued(s)
    completed=await jobs.work(s,identity)
    def invoke(apply=True):
        report=cleanup.report_base(s,'research',apply)
        cleanup.release_upload_copies(s,apply,cleanup.policy(),report)
        return report
    assert completed['state']=='completed'
    entries=archives(s)
    assert len(entries)==9
    # Multiple archive rows can intentionally share one source object.
    first=next(r for r in entries if r['name']=='rounds.jsonl.gz')
    assert sum(r['sha256']==first['sha256'] for r in entries)==1
    target=s.data_dir/first['stage_path']
    old=(datetime.now(timezone.utc)-timedelta(days=2)).timestamp()
    os.utime(target,(old,old))
    assert not invoke()['upload_files_removed'] and target.exists()
    async with make_pool(s.database_dsn) as pool:
        assert await job_archive.archive_pending(pool,s,20)==9
    before=dict(store.objects)
    assert invoke(False)['candidates']==[{'sha256':first['sha256'],'bytes':first['byte_size']}]
    assert target.exists()
    with psycopg.connect(s.database_dsn) as guard:
        assert guard.info.dbname=='peritus_test'
        guard.execute('SELECT pg_advisory_xact_lock(%s,%s)',(job_archive.LOCK,int.from_bytes(bytes.fromhex(first['sha256'])[:4],signed=True)))
        assert not invoke()['upload_files_removed'] and target.is_file()
    for file in (target,s.data_dir/first['relative_path']):
        mode=file.stat().st_mode
        content=file.read_bytes()
        file.chmod(0o600);file.write_bytes(b'x'*len(content));file.chmod(mode)
        os.utime(file,(old,old))
        with pytest.raises(ValueError,match='verification'):
            invoke()
        assert target.exists()
        file.chmod(0o600);file.write_bytes(content);file.chmod(mode)
        os.utime(file,(old,old))
    from peritus.research import evaluate
    original_checksum=evaluate.cold_checksum
    def touch_after_read(file):
        value=original_checksum(file)
        if file==target:
            os.utime(target,(old+1,old+1))
        return value
    with monkeypatch.context() as change:
        change.setattr(evaluate,'cold_checksum',touch_after_read)
        with pytest.raises(ValueError,match='changed during verification'):
            invoke()
        assert target.is_file()
    size=target.stat().st_blocks*512
    report=invoke()
    assert report['upload_files_removed']==1 and report['upload_bytes_reclaimed']==size
    assert not target.exists() and not invoke()['upload_files_removed']
    assert len([r for r in archives(s) if r['stage_pruned_at']])==1
    for row in archives(s):
        assert row['original_pruned_at'] is None
        assert checksum(s.data_dir/row['relative_path'])==row['sha256']
    assert store.objects==before and await jobs.work(s,identity)==completed
