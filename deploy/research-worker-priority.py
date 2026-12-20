"""Let the serial worker take a grounded proposal before another planner poll."""
import json

import psycopg
from psycopg.conninfo import conninfo_to_dict

from peritus.operations.research_control import identities
from peritus.settings import load_settings


def pending(settings):
    source,auditor=identities(settings.config_file.parent.parent)
    dsn=settings.database_dsn
    options=conninfo_to_dict(dsn).get('options','')+' -c statement_timeout=3000'
    with psycopg.connect(dsn,connect_timeout=3,options=options.strip()) as conn:
        value=conn.execute('SELECT research_discovery_status(%s,%s)',(source,auditor)).fetchone()[0]
    return value['enabled'] and not value['readiness_blockers'] and value['pending']>0


def main():
    try:
        if pending(load_settings()):
            print(json.dumps({'state':'waiting','reason':'pending_experiments_require_serial_worker'}))
            return 1
    except (OSError,ValueError,psycopg.Error):
        # Ordinary research admission is authoritative if this scheduling hint
        # cannot be observed. It still runs its normal source and data checks.
        pass
    return 0


if __name__=='__main__':
    raise SystemExit(main())
