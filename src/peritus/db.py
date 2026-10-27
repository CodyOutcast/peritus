from pathlib import Path
import hashlib
import tomllib

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from psycopg.conninfo import conninfo_to_dict


def make_pool(dsn: str) -> AsyncConnectionPool:
    # Preserve a configured role and other DSN options. Apply our finite clock/
    # timeout constraints last, rather than silently discarding the role.
    options=conninfo_to_dict(dsn).get('options','')+' -c timezone=UTC -c statement_timeout=5000'
    return AsyncConnectionPool(
        dsn, min_size=1, max_size=3, open=False, timeout=3,
        kwargs={"row_factory": dict_row, "options": options.strip()},
    )


def migrate(dsn: str, directory: Path, *, config_file: Path | None = None) -> list[str]:
    applied = []
    with psycopg.connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(71933501)")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migration (
            name text PRIMARY KEY, sha256 text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now())""")
        for path in sorted(directory.glob("*.sql")):
            sql = path.read_text()
            digest = hashlib.sha256(sql.encode()).hexdigest()
            previous = conn.execute(
                "SELECT sha256 FROM schema_migration WHERE name=%s", (path.name,)
            ).fetchone()
            if previous:
                if previous[0] != digest:
                    raise RuntimeError(f"Applied migration changed: {path.name}")
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO schema_migration(name,sha256) VALUES (%s,%s)",
                         (path.name, digest))
            applied.append(path.name)
        if conn.execute("SELECT to_regclass('public.jupiter_gate')").fetchone()[0] is not None:
            from peritus.operations.jupiter_requests import JupiterPolicy,install_policy
            config=tomllib.loads((config_file or Path(__file__).resolve().parents[2]/'config/application.toml').read_text())
            install_policy(conn,JupiterPolicy.model_validate(config['jupiter']))
    return applied
