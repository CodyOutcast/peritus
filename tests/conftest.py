from pathlib import Path
import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from peritus.db import migrate
from peritus.settings import load_settings
from peritus.web.app import create_app
from peritus.web.auth import PASSWORDS

TEST_DSN = os.environ.get("PERITUS_TEST_DSN", "dbname=peritus_test host=/var/run/postgresql user=ubuntu")
TEST_PASSWORD = "fixture-only-correct-password"

# Only successful, completed test basetemps receive cleanup permission. The
# receipt is outside the disposable directory and keeps per-test outcomes.
_scratch_reports = []


def pytest_runtest_logreport(report):
    _scratch_reports.append({'test': report.nodeid, 'phase': report.when,
                             'outcome': report.outcome, 'seconds': report.duration})


def pytest_sessionfinish(session, exitstatus):
    import json
    import uuid
    from datetime import datetime, timezone
    factory = getattr(session.config, '_tmp_path_factory', None)
    path = getattr(factory, '_basetemp', None)
    workspace = Path(__file__).resolve().parents[1]
    local = workspace/'local_work'
    if not path or not Path(path).is_dir() or Path(path).is_symlink():
        return
    path = Path(path).absolute()
    if not path.is_relative_to(local) or not path.name.startswith('pytest-'):
        return
    for parent in path.parents:
        if parent == local:
            break
        if parent.is_symlink():
            return
    directory = local/'scratch-receipts'
    directory.mkdir(exist_ok=True)
    if directory.is_symlink():
        return
    info = path.stat()
    receipt = {'version': 'peritus_completed_test_scratch_v1',
               'workspace': str(path.relative_to(workspace)), 'exitstatus': int(exitstatus),
               'device': info.st_dev, 'inode': info.st_ino,
               'finished_at': datetime.now(timezone.utc).isoformat(), 'tests': _scratch_reports}
    with (directory/(uuid.uuid4().hex+'.json')).open('x') as stream:
        json.dump(receipt, stream)
        stream.write('\n')


@pytest.fixture
def database():
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        if conn.info.dbname != "peritus_test":
            raise RuntimeError("Destructive test reset is restricted to peritus_test")
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")
    migrate(TEST_DSN, Path("db/migrations"))
    return TEST_DSN


@pytest.fixture
def settings(database, tmp_path):
    archive=tmp_path/'job-archive';archive.mkdir();archive.chmod(0o2750)
    return load_settings().model_copy(update={
        "database_dsn": database, "data_dir": tmp_path, "dashboard_hostname": "testserver",
        "dashboard_password_hash": PASSWORDS.hash(TEST_PASSWORD),
        "dashboard_session_secret": "fixture-session-secret-with-more-than-32-characters",
    })


@pytest.fixture
def client(settings):
    # Revalidate SecretStr fields after constructing test overrides.
    settings = type(settings).model_validate(settings.model_dump())
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        yield client
