"""A fixed reviewed compute entry point with only its assigned input/output mounted."""
from pathlib import Path
import sys


def command(project,input_dir,output_dir,module='peritus.engine.screen'):
    project=Path(project).resolve()
    if module not in ('peritus.engine.screen','peritus.engine.replay','peritus.engine.study','peritus.engine.evaluation','peritus.engine.probe'):raise ValueError('Unapproved compute module')
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session',
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--symlink','usr/bin','/bin','--ro-bind',str(Path(sys.base_prefix).resolve().parent),str(Path(sys.base_prefix).resolve().parent),
          '--ro-bind',str((project/'.venv').resolve()),'/runtime/venv',
          '--ro-bind',str(project/'src'),'/code/src',
          '--ro-bind',str(project/'config'),'/code/config',
          '--ro-bind',str(Path(input_dir).resolve()),'/input','--bind',str(Path(output_dir).resolve()),'/output',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--chdir','/input','--clearenv']
    for key,value in {'PATH':'/usr/bin','LANG':'C.UTF-8','HOME':'/tmp','TZ':'UTC',
                      'PYTHONPATH':'/code/src','PYTHONDONTWRITEBYTECODE':'1','POLARS_MAX_THREADS':'1','OPENBLAS_NUM_THREADS':'1',
                      'OMP_NUM_THREADS':'1'}.items():args+=['--setenv',key,value]
    return ['/usr/bin/prlimit','--cpu=600','--fsize=67108864','--nofile=128','--',*args,
            '/runtime/venv/bin/python','-m',module,'/input','/output']
