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
