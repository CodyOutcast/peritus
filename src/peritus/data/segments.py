from datetime import datetime, timezone
from pathlib import Path
import gzip
import hashlib
import json
import os
import uuid


class Segments:
    """Durable receipt evidence. These are observations, not accepted chain events."""

    def __init__(self, root: Path, max_bytes: int = 4194304, source: str = "pumpportal"):
        if source not in ("pumpportal", "helius", "helius_snapshot", "helius_reconciliation"):
            raise ValueError("Unknown receipt source")
        self.root = root
        self.source = source
        self.directory = root / "raw" / source
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.max_bytes = max_bytes
        self.path = None
        self.handle = None

    def append(self, payload: dict, received_at: datetime):
        if self.handle is None:
            self.path = self.directory / f"{uuid.uuid4()}.open"
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self.handle = os.fdopen(descriptor, "ab")
            directory_fd = os.open(self.directory, os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        record = {"schema_version": 1, "source": self.source,
                  "received_at": received_at.isoformat(), "available_at": None,
                  "verification": "unverified", "payload": payload}
        self.handle.write((json.dumps(record, separators=(",", ":"))+"\n").encode())
        self.handle.flush()
        os.fsync(self.handle.fileno())

    @property
    def full(self):
        return self.handle is not None and self.handle.tell() >= self.max_bytes

    def seal(self) -> dict | None:
        if self.handle is None:
            return None
        self.handle.close()
        path, self.path, self.handle = self.path, None, None
        return self._seal_path(path)

    def _seal_path(self, path: Path) -> dict:
        raw = path.read_bytes()
        rows = [json.loads(line) for line in raw.splitlines() if line]
        if not rows:
            raise ValueError("Empty segment cannot be published")
        # A torn/corrupt receipt blocks recovery; evidence is retained for inspection.
        if not raw.endswith(b"\n"):
            raise ValueError("Incomplete raw segment; manual recovery required")
        compressed = gzip.compress(raw, mtime=0)
        destination = path.with_suffix(".jsonl.gz")
        if destination.exists():
            if destination.read_bytes() != compressed:
                raise ValueError("Conflicting sealed segment")
        else:
            temp = destination.with_suffix(".tmp")
            descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(compressed)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, destination)
            directory_fd = os.open(destination.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        return self.manifest(destination, rows)

    def manifest(self, path: Path, rows: list | None = None) -> dict:
        data = path.read_bytes()
        if rows is None:
            rows = [json.loads(line) for line in gzip.decompress(data).splitlines() if line]
        kinds={"pumpportal":"raw_discovery","helius":"raw_chain","helius_snapshot":"raw_snapshot","helius_reconciliation":"raw_reconciliation"}
        return {"id": path.name.split(".")[0], "kind": kinds[self.source],
                "relative_path": str(path.relative_to(self.root)),
                "sha256": hashlib.sha256(data).hexdigest(), "byte_size": len(data),
                "row_count": len(rows), "first_received": rows[0]["received_at"],
                "last_received": rows[-1]["received_at"]}

    def recover(self) -> list[dict]:
        # .open survives until the corresponding DB transaction commits. Sealed
        # files without .open are registered; do not replay the whole archive.
        return [self._seal_path(path) for path in self.directory.glob("*.open")]


async def register(pool, root: Path, manifest: dict, decoder=None):
    path = (root / manifest["relative_path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Artifact escapes storage root")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest["sha256"]:
        raise ValueError("Local artifact checksum mismatch")
    rows = [json.loads(line) for line in gzip.decompress(data).splitlines()]
    if len(rows) != manifest["row_count"]:
        raise ValueError("Artifact row count mismatch")
    async with pool.connection() as conn:
        existing = await (await conn.execute("SELECT sha256 FROM artifact WHERE id=%s", (manifest["id"],))).fetchone()
        if existing:
            if existing["sha256"] != manifest["sha256"]:
                raise ValueError("Artifact identity conflicts with durable evidence")
        else:
            await conn.execute("""INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,
                row_count,first_received,last_received) VALUES
                (%(id)s,%(kind)s,%(relative_path)s,%(sha256)s,%(byte_size)s,
                 %(row_count)s,%(first_received)s,%(last_received)s)""", manifest)
        # Project from durable receipts in the same transaction as the manifest.
        for row in rows if not existing and manifest["kind"] == "raw_discovery" else []:
            payload = row["payload"]
            mint = payload.get("mint")
            if not valid_mint(mint):
                continue
            await conn.execute("""INSERT INTO market(mint,source,first_seen,last_seen,migration_signature)
                VALUES(%s,'pumpportal',%s,%s,%s) ON CONFLICT(mint) DO UPDATE SET
                first_seen=least(market.first_seen,excluded.first_seen),
                last_seen=greatest(market.last_seen,excluded.last_seen),
                migration_signature=coalesce(market.migration_signature,excluded.migration_signature)""",
                (mint, row["received_at"], row["received_at"], payload.get("signature") if isinstance(payload.get("signature"), str) else None))
        if not existing and manifest["kind"] == "raw_chain":
            from peritus.data.verification import project_chain
            if decoder is None:
                raise ValueError("Chain projection requires the reviewed decoder")
            await project_chain(conn, root, manifest, rows, decoder)
        if not existing and manifest['kind']=='raw_snapshot':
            from peritus.data.snapshots import project_snapshot
            if decoder is None:
                raise ValueError('Market projection requires the reviewed decoder')
            await project_snapshot(conn,root,manifest,rows,decoder)
        if not existing and manifest['kind']=='raw_reconciliation':
            from peritus.data.reconciliation import project_reconciliation
            if decoder is None:raise ValueError('Reconciliation requires reviewed decoder')
            await project_reconciliation(conn,root,manifest,rows,decoder)
    # Delete the crash-recovery source only after the manifest/projection commit.
    (root / manifest["relative_path"]).with_suffix("").with_suffix(".open").unlink(missing_ok=True)


def valid_mint(value) -> bool:
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    if not isinstance(value, str) or not 32 <= len(value) <= 44:
        return False
    number = 0
    try:
        for character in value:
            number = number * 58 + alphabet.index(character)
    except ValueError:
        return False
    size = (number.bit_length()+7)//8 + (len(value)-len(value.lstrip("1")))
    return size == 32
