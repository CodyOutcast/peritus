"""Restore only a checksum-bound reviewed source bundle into private scratch.

No dependency install, arbitrary tar extraction, model-generated code or source
execution happens here. Runtime dependencies must match the frozen lock exactly.
"""
from pathlib import Path,PurePosixPath
import gzip
import os
import re
import tarfile

from peritus.research.files import checksum

MAX_COMPRESSED=32*1024**2
MAX_UNCOMPRESSED=64*1024**2
MAX_FILES=2048
REQUIRED={'src/peritus/__init__.py','src/peritus/engine/evaluation.py',
    'src/peritus/research/evaluation_spec.py','pyproject.toml','uv.lock'}


class _ArchiveReader:
    """Bound decompression before tarfile parses hidden PAX/GNU metadata."""
    def __init__(self,source,limit):self.source,self.remaining=source,limit
    def read(self,amount=-1):
        bounded=self.remaining+1 if amount<0 else min(amount,self.remaining+1)
        data=self.source.read(bounded);self.remaining-=len(data)
        if self.remaining<0:raise ValueError('Decompressed source archive exceeds its bound')
        return data


def restore_bundle(bundle,expected_hash,destination,runtime_project):
    bundle,destination,runtime_project=Path(bundle),Path(destination),Path(runtime_project).resolve()
    if bundle.is_symlink() or not bundle.is_file() or bundle.stat().st_size>MAX_COMPRESSED or checksum(bundle)!=expected_hash:
        raise ValueError('Frozen source checksum or size rejected')
    destination.mkdir(mode=0o700)  # Never merge into an existing source tree.
    names=set();size=0
    # Checking yielded members alone misses PAX/GNU extension headers, which
    # tarfile consumes internally before exposing the following member.
    with gzip.open(bundle,'rb') as compressed,tarfile.open(
            fileobj=_ArchiveReader(compressed,MAX_UNCOMPRESSED+MAX_FILES*2048),mode='r|') as source:
        for member in source:
            name=member.name;path=PurePosixPath(name)
            allowed=(name in ('pyproject.toml','uv.lock','config/application.toml') or
                re.fullmatch(r'src/peritus/(?:[a-zA-Z0-9_]+/)*[a-zA-Z0-9_]+\.py',name) or
                re.fullmatch(r'config/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.json',name))
            size+=member.size
            if (not member.isfile() or path.is_absolute() or '..' in path.parts or str(path)!=name
                or not allowed or name in names or len(names)>=MAX_FILES
                or not 0<=member.size<=4*1024**2 or size>MAX_UNCOMPRESSED):
                raise ValueError('Unapproved source archive member')
            names.add(name);target=destination.joinpath(*path.parts)
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            original=source.extractfile(member)
            if original is None:raise ValueError('Missing source member bytes')
            with original,target.open('xb') as output:
                while chunk:=original.read(1024*1024):output.write(chunk)
                output.flush();os.fsync(output.fileno())
            if target.stat().st_size!=member.size:raise ValueError('Truncated source member')
            target.chmod(0o400)
    if not REQUIRED<=names:raise ValueError('Frozen source does not support chronological evaluation')
    for name in ('pyproject.toml','uv.lock'):
        if checksum(destination/name)!=checksum(runtime_project/name):
            raise ValueError('Frozen dependencies differ from the reviewed runtime')
    # Site-packages are mounted read-only. PYTHONPATH selects this frozen source
    # instead of the runtime editable-install checkout, which may have changed.
    (destination/'.venv').symlink_to(runtime_project/'.venv',target_is_directory=True)
    descriptor=os.open(destination,os.O_DIRECTORY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)
    return destination
