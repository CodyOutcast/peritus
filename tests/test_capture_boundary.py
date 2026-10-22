from pathlib import Path
import re
import stat
from types import SimpleNamespace

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.operations.boundary import database_checks,filesystem_checks


ROLE='pg_database_owner'


def install_grants(conn,identity):
    """Exercise the actual deployment recipe in a rolled-back isolated DB.

    The DB owner can SET ROLE pg_database_owner without superuser/CREATEROLE.
    It has no inherited table-owner privileges, providing a real permission test.
    Never change a deployed role or grant privileges on the production database.
    """
    source=re.sub(r'--[^\n]*','',Path('deploy/permissions.sql').read_text())
    # Execute role-specific procedural revocation from the real recipe too;
    # column ACLs cannot be repaired by its table-level statements alone.
    for block in re.findall(r'DO \$\$.*?END \$\$;',source,re.S):
        if "grantee='"+identity+"'" in block:
            conn.execute(re.sub(r'\b'+re.escape(identity)+r'\b',ROLE,block))
    for statement in source.split(';'):
        statement=statement.strip()
        match=re.fullmatch(r'(GRANT .* TO|REVOKE .* FROM) ([A-Za-z_,]+)',statement,re.S)
        if match and identity in match[2].split(','):
            conn.execute(match[1]+' '+ROLE)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab'])
def test_upgrade_removes_raw_sql_access_without_breaking_metadata_or_web_counts(database,identity):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        try:
            # Simulate the old broad grants so an additive-only change fails.
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT ON market,artifact,pool_tracking,snapshot_round,coverage_gap,provider_cursor TO {ROLE}')
            conn.execute(f'GRANT INSERT,UPDATE ON research_run TO {ROLE}')
            conn.execute(f'GRANT UPDATE(local_pruned_at) ON research_artifact TO {ROLE}')
            conn.execute(f'GRANT UPDATE(local_pruned_at,private_pruned_at) ON evaluation_artifact TO {ROLE}')
            conn.execute(f'GRANT INSERT ON finalist_commitment,research_disclosure TO {ROLE}')
            install_grants(conn,identity)
            assert database_checks(conn,{identity:ROLE})[identity]['passed']
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            assert conn.execute('SELECT count(*) FROM strategy_variant').fetchone()['count']==0
            for table in ('market','artifact','pool_tracking','snapshot_round','coverage_gap','provider_cursor','evaluation_run','evaluation_attempt'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(f'SELECT * FROM {table}')
            for statement in ("UPDATE research_run SET state='running'",
                              'INSERT INTO finalist_commitment DEFAULT VALUES',
                              'UPDATE research_artifact SET local_pruned_at=now()',
                              'UPDATE evaluation_artifact SET local_pruned_at=now()',
                              'UPDATE evaluation_artifact SET private_pruned_at=now()',
                              'INSERT INTO research_disclosure DEFAULT VALUES'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
            if identity=='peritus_lab':
                row=conn.execute('SELECT * FROM capture_health_counts()').fetchone()
                assert row==dict(discovered=0,verified=0,segments=0,pending_uploads=0,snapshot_rounds=0,tracked_pools=0,gaps=0)
                assert conn.execute('SELECT * FROM research_artifact').fetchall()==[]
            else:
                for statement in ('SELECT * FROM capture_health_counts()','SELECT * FROM research_artifact'):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


def test_boundary_preflight_detects_column_level_financial_leaks_and_missing_roles(database):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,'peritus_research')
            assert database_checks(conn,{'peritus_research':ROLE})['peritus_research']['passed']
            conn.execute(f'GRANT SELECT(selected_pools) ON snapshot_round TO {ROLE}')
            assert not conn.execute("SELECT has_table_privilege(%s,'snapshot_round','SELECT') AS allowed",(ROLE,)).fetchone()['allowed']
            result=database_checks(conn,{'peritus_research':ROLE})['peritus_research']
            assert not result['passed'] and result['native_sql_readable']
            conn.execute(f'REVOKE SELECT(selected_pools) ON snapshot_round FROM {ROLE}')
            conn.execute(f'GRANT UPDATE(local_pruned_at) ON research_artifact TO {ROLE}')
            result=database_checks(conn,{'peritus_research':ROLE})['peritus_research']
            assert not result['passed'] and result['evidence_writable']
            assert database_checks(conn,{'peritus_agent':'peritus_test_missing_identity'})['peritus_agent']['reason']=='identity_missing'
        finally:conn.rollback()


def test_absent_deployed_filesystem_layout_blocks_preflight(tmp_path):
    result=filesystem_checks(tmp_path)
    assert any(not row['passed'] for row in result.values())


@pytest.mark.parametrize('fault',[None,'raw_world_readable','scratch_group_readable','symlink','acl','capture_member','report_member',
    'job_group_readable','transport_member','model_data_member','model_capture_member','model_archive_member'])
def test_filesystem_preflight_rejects_permission_acl_symlink_and_membership_drift(monkeypatch,tmp_path,fault):
    from peritus.operations import boundary
    users={name:SimpleNamespace(pw_name=name,pw_uid=1000+i,pw_gid=2000+i)
        for i,name in enumerate(('peritus_collector','peritus_evaluator','peritus_lab','peritus_agent','peritus_research','peritus_model'))}
    groups={name:SimpleNamespace(gr_name=name,gr_gid=gid) for name,gid in
        [('peritus_capture',3000),('peritus_data',3001),('peritus_evaluator',2001),('peritus_job_archive',3002)]}
    membership={name:[user.pw_gid] for name,user in users.items()}
    for name in ('peritus_collector','peritus_evaluator'):membership[name].append(3000)
    for name in ('peritus_collector','peritus_evaluator'):membership[name].append(3002)
    for name in ('peritus_collector','peritus_evaluator','peritus_lab'):membership[name].append(3001)
    if fault=='capture_member':membership['peritus_lab'].append(3000)
    if fault=='report_member':membership['peritus_agent'].append(3001)
    modes={'raw':0o2750,'normalized':0o2750,'research':0o2750,'evaluation':0o700,'jobs':0o700,'requests':0o700,'job-archive':0o2750}
    if fault=='job_group_readable':modes['jobs']=0o750
    if fault=='transport_member':membership['peritus_lab'].append(3002)
    if fault=='model_data_member':membership['peritus_model'].append(3001)
    if fault=='model_capture_member':membership['peritus_model'].append(3000)
    if fault=='model_archive_member':membership['peritus_model'].append(3002)
    if fault=='raw_world_readable':modes['raw']=0o2755
    if fault=='scratch_group_readable':modes['evaluation']=0o750
    def metadata(path):
        name=path.name;owner='peritus_collector' if name in ('raw','normalized') else 'peritus_evaluator'
        group='peritus_capture' if name in ('raw','normalized') else 'peritus_data' if name=='research' else 'peritus_job_archive' if name=='job-archive' else 'peritus_evaluator'
        kind=stat.S_IFLNK if fault=='symlink' and name=='raw' else stat.S_IFDIR
        return SimpleNamespace(st_uid=users[owner].pw_uid,st_gid=groups[group].gr_gid,st_mode=kind|modes[name])
    monkeypatch.setattr(boundary.pwd,'getpwnam',users.__getitem__)
    monkeypatch.setattr(boundary.pwd,'getpwall',lambda:list(users.values()))
    monkeypatch.setattr(boundary.grp,'getgrnam',groups.__getitem__)
    monkeypatch.setattr(boundary.os,'getgrouplist',lambda name,_:membership[name])
    with monkeypatch.context() as paths:
        paths.setattr(Path,'lstat',metadata)
        paths.setattr(boundary.os,'listxattr',lambda path,**_:['system.posix_acl_access'] if fault=='acl' and path.name=='raw' else [])
        result=filesystem_checks(tmp_path)
    assert all(row['passed'] for row in result.values())==(fault is None)


def test_capture_aggregate_uses_qualified_objects_and_cannot_be_shadowed(database):
    with psycopg.connect(database) as conn:
        try:
            conn.execute('CREATE TEMP TABLE market AS SELECT 1 AS secret_price')
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,'peritus_lab')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            # A temp relation of the same name must never inject provider data
            # into a SECURITY DEFINER function or change its answer.
            assert conn.execute('SELECT discovered FROM capture_health_counts()').fetchone()[0]==0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT * FROM public.market')
        finally:conn.rollback()


def test_trusted_evaluator_keeps_existing_tools_and_retention_capabilities(database):
    with psycopg.connect(database) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            for table in ('market','snapshot_round','artifact','coverage_gap','pool_tracking','research_artifact'):
                conn.execute(f'SELECT * FROM {table}')
            for table in ('strategy_trial','research_run_reference','research_artifact','finalist_commitment','research_disclosure'):
                assert conn.execute('SELECT has_table_privilege(current_user,%s,%s)',(table,'INSERT')).fetchone()[0]
            assert conn.execute("SELECT has_column_privilege(current_user,'research_artifact','local_pruned_at','UPDATE')").fetchone()[0]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('UPDATE control SET authorized_capital=0')
            for table in ('research_disclosure','finalist_commitment','strategy_trial'):
                assert not conn.execute('SELECT has_table_privilege(current_user,%s,%s)',(table,'DELETE')).fetchone()[0]
        finally:conn.rollback()
