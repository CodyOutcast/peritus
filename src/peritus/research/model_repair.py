"""Private one-correction records; never a fresh operation or retry allowance."""
import hashlib

from psycopg.types.json import Jsonb

from peritus.research.files import canonical


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


async def read(pool,operation_id):
    async with pool.connection() as conn:
        return await (await conn.execute('SELECT * FROM model_schema_repair WHERE operation_id=%s',(operation_id,))).fetchone()


async def plan(pool,operation_id,request_id,response_hash,contract,codes,messages):
    async with pool.connection() as conn:
        await conn.execute('''INSERT INTO model_schema_repair(operation_id,source_request_id,source_response_sha256,
            contract_hash,prompt_hash,error_codes) VALUES(%s,%s,%s,%s,%s,%s)''',
            (operation_id,request_id,response_hash,contract.identity,digest(messages),Jsonb(codes)))


async def issue(pool,operation_id,request_id):
    async with pool.connection() as conn:
        await conn.execute('UPDATE model_schema_repair SET request_id=%s WHERE operation_id=%s',(request_id,operation_id))
