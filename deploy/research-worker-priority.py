"""Let the serial worker take a grounded proposal before another planner poll."""
import json
import os
from pathlib import Path
import sys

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
            # A deliberate yield must leave the unit healthy for worker admission.
            return 0
    except (OSError,ValueError,psycopg.Error):
        # Ordinary research admission is authoritative if this scheduling hint
        # cannot be observed. It still runs its normal source and data checks.
        pass
    cli = Path(sys.executable).with_name('peritus')
    os.execv(cli, [str(cli), 'research-step'])


if __name__=='__main__':
    raise SystemExit(main())
