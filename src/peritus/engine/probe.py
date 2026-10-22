"""Deployment/test probe for the compute boundary; produces no model or data output."""
import json
import os
from pathlib import Path
import socket
import sys


def probe(input_dir,output_dir):
    try:
        (Path(input_dir)/'.write-probe').write_text('must fail')
        readonly=False
    except OSError:readonly=True
    connection=None
    try:
        connection=socket.socket();connection.settimeout(.5)
        connection.connect(('1.1.1.1',443));no_network=False
    except OSError:no_network=True
    finally:
        if connection:connection.close()
    result={'assigned_input_readonly':readonly,'network_unreachable':no_network,
            'database_socket_invisible':not Path('/var/run/postgresql').exists(),
            'credentials_invisible':not Path('/etc/peritus').exists(),
            'capture_and_other_runs_invisible':not Path('/var/lib/peritus').exists(),
            'provider_environment_absent':not any(k.endswith('_API_KEY') or k.startswith('PERITUS_') for k in os.environ)}
    (Path(output_dir)/'probe.json').write_text(json.dumps(result))
    if not all(result.values()):raise SystemExit(1)


if __name__=='__main__':probe(sys.argv[1],sys.argv[2])
