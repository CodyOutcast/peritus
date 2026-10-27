"""Shared resource admission: optional compute yields to native collection."""
from pathlib import Path
import shutil


def check_resources(settings):
    memory={}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key,value=line.split(':',1);memory[key]=int(value.strip().split()[0])*1024
    if memory['MemAvailable']<768*1024**2:raise RuntimeError('Research paused for available memory')
    if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']:
        raise RuntimeError('Research paused for local disk')
