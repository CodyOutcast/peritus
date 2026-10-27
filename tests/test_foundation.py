from datetime import datetime, timezone
from pathlib import Path
import gzip
import hashlib
import io
import json
import shutil

import psycopg
import pytest

from peritus.data.segments import Segments, register, valid_mint
from peritus.db import make_pool, migrate
from peritus.operations import cos
from peritus.settings import Settings

MINT = "So11111111111111111111111111111111111111112"


def test_migration_idempotency_and_integrity(database, tmp_path):
    directory = tmp_path / "migrations"
    shutil.copytree("db/migrations", directory)
    assert migrate(database, directory) == []
    path = directory / "001_foundation.sql"
    path.write_text(path.read_text()+"\n-- changed\n")
    with pytest.raises(RuntimeError, match="Applied migration changed"):
        migrate(database, directory)
    with psycopg.connect(database) as conn:
        with pytest.raises(psycopg.errors.RaiseException,match="permanent original event"):
            conn.execute("UPDATE control SET authorized_capital=1,execution_mode='funded'")


@pytest.mark.asyncio
async def test_segment_crash_recovery_dedup_and_unverified_state(database, tmp_path):
    segments = Segments(tmp_path)
    received = datetime.now(timezone.utc)
    segments.append({"mint": MINT, "signature": "fixture-signature"}, received)
    segments.handle.close()  # Crash before sealing/manifest registration.
    recovered = Segments(tmp_path)
    manifests = recovered.recover()
    assert len(manifests) == 1
    manifest = manifests[0]
    path = tmp_path / manifest["relative_path"]
    row = json.loads(gzip.decompress(path.read_bytes()))
    assert row["received_at"] == received.isoformat()
    assert row["available_at"] is None
    async with make_pool(database) as pool:
        await register(pool, tmp_path, manifest)
        await register(pool, tmp_path, manifest)
        async with pool.connection() as conn:
            artifact = await (await conn.execute("SELECT count(*) AS total FROM artifact")).fetchone()
            market = await (await conn.execute("SELECT * FROM market")).fetchone()
        assert artifact["total"] == 1
        assert market["verification_state"] == "unverified"
        assert market["verified_graduation_at"] is None
        assert market["first_seen"] == received
        conflict = dict(manifest, sha256="0"*64)
        with pytest.raises(ValueError, match="checksum mismatch"):
            await register(pool, tmp_path, conflict)
    assert not list(path.parent.glob("*.open"))


def test_corrupt_receipt_is_retained(tmp_path):
    directory = tmp_path / "raw/pumpportal"
    directory.mkdir(parents=True)
    damaged = directory / "damaged.open"
    damaged.write_bytes(b'{"truncated":')
    with pytest.raises(ValueError):
        Segments(tmp_path).recover()
    assert damaged.exists()
    assert not list(directory.glob("*.jsonl.gz"))
    assert valid_mint(MINT)
    assert not valid_mint("0"*44)


def test_cos_missing_keys_and_readback_integrity(monkeypatch):
    with pytest.raises(ValueError, match="Missing COS"):
        cos.client(Settings())
    payload = b"fixture-only-data"
    checksum = hashlib.sha256(payload).hexdigest()
    class Store:
        def put_object(self, **kwargs):
            self.data = kwargs["Body"]
        def get_object(self, **kwargs):
            body = io.BytesIO(b"corrupted")
            return {"Body": type("Body", (), {"get_raw_stream": lambda _: body})()}
    store = Store()
    monkeypatch.setattr(cos, "client", lambda _: store)
    with pytest.raises(ValueError, match="read-back checksum"):
        cos.put_verified(Settings(), "peritus/raw/fixture", payload, checksum)
    with pytest.raises(ValueError, match="Invalid project key"):
        cos.put_verified(Settings(), "outside-project/fixture", payload, checksum)
