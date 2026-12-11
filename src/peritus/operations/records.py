from psycopg.types.json import Jsonb


async def activity(conn,importance,service,message,details=None,issue_code=None):
    # Only reviewed structured summaries, never prompts, provider URLs or keys.
    await conn.execute('''INSERT INTO activity_log(importance,service,message,details,issue_code)
        VALUES(%s,%s,%s,%s,%s)''',(importance,service,message,Jsonb(details or {}),issue_code))


async def status(pool, name: str, state: str, summary: str, details: dict | None = None):
    async with pool.connection() as conn:
        await status_on(conn,name,state,summary,details)


async def status_on(conn,name,state,summary,details=None):
    previous=await (await conn.execute('SELECT state,summary FROM service_status WHERE name=%s',(name,))).fetchone()
    await conn.execute("""INSERT INTO service_status(name,state,summary,details)
        VALUES(%s,%s,%s,%s) ON CONFLICT(name) DO UPDATE SET state=excluded.state,
        summary=excluded.summary,details=excluded.details,updated_at=now()""",
        (name, state, summary, Jsonb(details or {})))
    if not previous or previous['state']!=state or previous['summary']!=summary:
        await activity(conn,'activity',name,summary,{'state':state})


async def issue(pool, code: str, summary: str, action: str, severity: str = "warning"):
    async with pool.connection() as conn:
        previous=await (await conn.execute('SELECT resolved_at,summary,action,severity FROM issue WHERE code=%s',(code,))).fetchone()
        await conn.execute("""INSERT INTO issue(code,severity,summary,action,attempts)
            VALUES(%s,%s,%s,%s,1) ON CONFLICT(code) DO UPDATE SET
            summary=excluded.summary,action=excluded.action,severity=excluded.severity,
            attempts=issue.attempts+1,last_seen=now(),resolved_at=NULL""",
            (code, severity, summary, action))
        if not previous or previous['resolved_at'] is not None or any(previous[k]!=v for k,v in [('summary',summary),('action',action),('severity',severity)]):
            await activity(conn,'error',code,summary,{'action':action,'severity':severity},code)


async def resolve(pool, code: str):
    async with pool.connection() as conn:
        changed=await (await conn.execute("UPDATE issue SET resolved_at=now() WHERE code=%s AND resolved_at IS NULL RETURNING code", (code,))).fetchone()
        if changed:await activity(conn,'routine',code,'Issue resolved.',issue_code=code)
