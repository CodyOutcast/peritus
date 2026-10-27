"""Test-database-only time translation for an accelerated prospective rehearsal.

All comparisons, delays, money, gates and triggers remain intact. Only clock
primitives in copied peritus_test function definitions/defaults/issued SQL and
Python's imported datetime are translated. No server clock or pg_catalog object
is modified. New fixture DB state is discarded by the ordinary locked reset.
"""
from datetime import datetime as RealDatetime,timezone
import re
import sys

import psycopg
from psycopg import sql

CLOCK=re.compile(r'(?<![\w.])(?:pg_catalog\.)?(?:clock_timestamp|statement_timestamp|transaction_timestamp|now)\(\)',re.I)
EXPRESSION='public.peritus_lifecycle_now()'


def translated(value):
    return CLOCK.sub(EXPRESSION,value)


class Clock:
    def __init__(self,dsn,monkeypatch):
        self.dsn=dsn;self.at=RealDatetime.now(timezone.utc);self.origin=self.at;self.rewrites=[]
        with psycopg.connect(dsn) as conn:
            if conn.info.dbname!='peritus_test':raise RuntimeError('Fixture clock is restricted to peritus_test')
            existing=conn.execute("SELECT to_regclass('public.peritus_lifecycle_clock')").fetchone()[0]
            if existing:
                self.at,self.origin=conn.execute('SELECT at,origin FROM public.peritus_lifecycle_clock').fetchone()
            else:
                conn.execute('CREATE TABLE peritus_lifecycle_clock(at timestamptz NOT NULL,origin timestamptz NOT NULL)')
                self.origin=conn.execute('INSERT INTO peritus_lifecycle_clock VALUES(%s,pg_catalog.clock_timestamp()) RETURNING origin',(self.at,)).fetchone()[0]
            conn.execute('''CREATE OR REPLACE FUNCTION peritus_lifecycle_now() RETURNS timestamptz LANGUAGE plpgsql VOLATILE AS $$
              BEGIN
                IF current_database()<>'peritus_test' THEN RAISE EXCEPTION 'Test clock cannot run outside peritus_test'; END IF;
                RETURN (SELECT at+(pg_catalog.clock_timestamp()-origin) FROM public.peritus_lifecycle_clock);
              END $$''')
            functions=conn.execute('''SELECT p.oid::regprocedure::text,pg_get_functiondef(p.oid) FROM pg_proc p
                JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_language l ON l.oid=p.prolang
                WHERE n.nspname='public' AND p.proname<>'peritus_lifecycle_now'
                  AND p.prokind='f' AND l.lanname IN ('sql','plpgsql') ORDER BY p.oid''').fetchall()
            for name,body in functions:
                changed=translated(body)
                if changed!=body:
                    assert CLOCK.sub('',body)==changed.replace(EXPRESSION,'')
                    conn.execute(changed);self.rewrites.append({'kind':'function','name':name,'clock_replacements':len(CLOCK.findall(body))})
            defaults=conn.execute('''SELECT c.relname,a.attname,pg_get_expr(d.adbin,d.adrelid)
                FROM pg_attrdef d JOIN pg_class c ON c.oid=d.adrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=d.adnum WHERE n.nspname='public' ''').fetchall()
            for table,column,expression in defaults:
                changed=translated(expression)
                if changed!=expression:
                    conn.execute(sql.SQL('ALTER TABLE {} ALTER COLUMN {} SET DEFAULT '+changed).format(sql.Identifier(table),sql.Identifier(column)))
                    self.rewrites.append({'kind':'default','name':table+'.'+column,'clock_replacements':len(CLOCK.findall(expression))})
        # All application SQL uses the same translated time, including an explicit
        # SELECT clock_timestamp(). Raw external connections still see wall time.
        original_async=psycopg.AsyncConnection.execute;original_sync=psycopg.Connection.execute
        def query_text(conn,query):
            if conn.info.dbname!='peritus_test':raise RuntimeError('Clocked application I/O is restricted to peritus_test')
            if isinstance(query,sql.Composable):query=query.as_string(conn)
            return translated(query) if isinstance(query,str) else query
        async def async_execute(conn,query,*args,**kwargs):return await original_async(conn,query_text(conn,query),*args,**kwargs)
        def sync_execute(conn,query,*args,**kwargs):return original_sync(conn,query_text(conn,query),*args,**kwargs)
        monkeypatch.setattr(psycopg.AsyncConnection,'execute',async_execute)
        monkeypatch.setattr(psycopg.Connection,'execute',sync_execute)
        clock=self
        class Meta(type):
            def __instancecheck__(cls,value):return isinstance(value,RealDatetime)
            def __getattr__(cls,name):return getattr(RealDatetime,name)
        class Datetime(metaclass=Meta):
            def __new__(cls,*args,**kwargs):return RealDatetime(*args,**kwargs)
            @staticmethod
            def now(tz=None):
                value=clock.now()
                return value.astimezone(tz) if tz else value.replace(tzinfo=None)
        self.Datetime=Datetime;self.monkeypatch=monkeypatch
        self.refresh()
        self.original_sync=original_sync

    def refresh(self):
        for name,module in tuple(sys.modules.items()):
            if name.startswith(('peritus.','test_')) and getattr(module,'datetime',None) is RealDatetime:self.monkeypatch.setattr(module,'datetime',self.Datetime)

    def now(self):
        return (self.at+(RealDatetime.now(timezone.utc)-self.origin)).astimezone(timezone.utc)

    def move_to(self,at):
        if at<self.now():raise ValueError('Fixture time cannot move backwards')
        with psycopg.connect(self.dsn) as conn:
            self.origin=self.original_sync(conn,'UPDATE peritus_lifecycle_clock SET at=%s,origin=pg_catalog.clock_timestamp() RETURNING origin',(at,)).fetchone()[0]
        self.at=at
