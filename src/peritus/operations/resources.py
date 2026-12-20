"""Shared resource admission: optional compute yields to native collection."""
from pathlib import Path
import shutil


class ResourceUnavailable(RuntimeError):
    def __init__(self, reason, required_free_bytes=None):
        super().__init__(reason)
        self.reason = reason
        self.required_free_bytes = required_free_bytes


def check_resources(settings):
    memory={}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key,value=line.split(':',1);memory[key]=int(value.strip().split()[0])*1024
    if memory['MemAvailable']<768*1024**2:raise ResourceUnavailable('available_memory_low')
    floor=settings.policy['collection']['local_disk_floor_bytes']
    if shutil.disk_usage(settings.data_dir).free<floor:
        raise ResourceUnavailable('local_disk_below_collection_floor',floor)
