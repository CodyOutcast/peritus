"""Bulk cleanup reports must not prevent independent operational checks."""
import hashlib
import json

import psycopg
import pytest

from test_cleanup_operations import cleanup, isolated_status_file


@pytest.mark.parametrize('scope', ['scratch', 'temporary'])
def test_large_cleanup_receipt_is_bounded_and_keeps_its_original_inventory(settings,scope):
    report=cleanup.report_base(settings,scope,True)
    rows=[{'path':f'local_work/fixture/{i:04}/'+'样本'*50,'files':1,'bytes':123} for i in range(1000)]
    report.update(candidates=rows,files_removed=len(rows),bytes_reclaimed=len(rows)*123)
    assert len(json.dumps(report))>8192
    if scope=='scratch':
        cleanup.write_scratch_report(report,'healthy')
        cleanup.check_health(settings)
        cleanup.check_health(settings)
        assert cleanup.read_scratch_report()['candidates']==rows
    else:
        cleanup.publish(settings,scope,report)
    assert report['candidates']==rows
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        name='cleanup_'+scope
        events=conn.execute("SELECT details,octet_length(details::text) FROM activity_log WHERE service=%s",(name,)).fetchall()
        assert len(events)==1
        details,size=events[0]
        assert size<8192 and 'candidates' not in details and details['candidate_count']==len(rows)
        assert details['candidates_sha256']==hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        assert details['files_removed']==1000 and details['bytes_reclaimed']==123000
        assert conn.execute("SELECT state,details FROM service_status WHERE name=%s",(name,)).fetchone()==('healthy',details)
        if scope=='scratch':
            assert conn.execute("SELECT count(*) FROM issue WHERE code='cleanup_backups_unavailable' AND resolved_at IS NULL").fetchone()==(1,)


def test_oversized_scratch_metadata_is_unavailable_without_breaking_other_checks(settings):
    report=cleanup.report_base(settings,'scratch',True)
    report['skipped']={'x'*9000:1}
    cleanup.write_scratch_report(report,'healthy')
    cleanup.check_health(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        issues={row[0] for row in conn.execute("SELECT code FROM issue WHERE resolved_at IS NULL")}
        assert {'cleanup_scratch_unavailable','cleanup_backups_unavailable'}<=issues
