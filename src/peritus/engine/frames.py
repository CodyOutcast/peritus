"""Streaming frozen UTF-8 JSONL with exact standard-decoder numeric semantics."""
import gzip
import hashlib
from io import BufferedReader
import json
import os

try:
    # Already pinned by the existing LangGraph runtime; no dependency change.
    from orjson import loads as _fast_loads
except ImportError:
    _fast_loads=None


def decode_frame(raw):
    if _fast_loads is not None:
        try:value=_fast_loads(raw)
        except ValueError:pass
        else:
            # The fast decoder may round floating literals / oversized integers.
            # Any resulting float uses the original decoder for the entire row.
            # Native prices/reserves are decimal strings, so normal rows retain
            # the fast path without changing even one financial numeric bit.
            pending=[value]
            while pending:
                item=pending.pop();kind=type(item)
                if kind is float:break
                if kind is dict:pending.extend(item.values())
                elif kind is list:pending.extend(item)
            else:return value
    return json.loads(raw.decode('utf-8'))


def _frames(compressed):
    # Larger reads avoid tens of thousands of tiny gzip/TextIO read1 calls.
    with BufferedReader(compressed,buffer_size=1024**2) as stream:
        for raw in stream:
            # Match TextIO's historical universal-newline behavior too.
            records=raw.replace(b'\r\n',b'\n').split(b'\r') if b'\r' in raw else (raw,)
            for record in records:
                if not record.strip():continue
                try:value=decode_frame(record)
                except json.JSONDecodeError:
                    if not record.decode('utf-8').strip():continue
                    raise
                yield value


class _VerifiedCompressedReader:
    """Hash the exact compressed bytes in the original sequential decode."""
    def __init__(self,stream):
        self.stream=stream;self.digest=hashlib.sha256();self.offset=0;self.released=0
        self.advise=getattr(os,'posix_fadvise',None)
        if self.advise:
            try:self.advise(stream.fileno(),0,0,os.POSIX_FADV_SEQUENTIAL)
            except OSError:pass

    def read(self,size=-1):
        value=self.stream.read(size);self.digest.update(value);self.offset+=len(value)
        # A best-effort cache hint, never a read, byte or identity shortcut.
        if self.advise and self.offset-self.released>=4*1024**2:
            end=self.offset//4096*4096
            try:self.advise(self.stream.fileno(),self.released,end-self.released,os.POSIX_FADV_DONTNEED)
            except OSError:pass
            self.released=end
        return value


def read_frames(path,*,expected_sha256=None):
    if expected_sha256 is None:
        with gzip.open(path,'rb') as compressed:
            yield from _frames(compressed)
        return
    # Only an exhausted verified iterator may return a result. The private
    # isolated engine emits no report or acceptance receipt until this check.
    with open(path,'rb',buffering=0) as stream:
        def stamp():
            s=os.fstat(stream.fileno());return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
        original=stamp();reader=_VerifiedCompressedReader(stream)
        with gzip.GzipFile(fileobj=reader,mode='rb') as compressed:
            yield from _frames(compressed)
        # Include any allowed trailing gzip padding in the same raw identity.
        while reader.read(1024**2):pass
        if reader.digest.hexdigest()!=expected_sha256 or reader.offset!=original[2] or stamp()!=original:
            raise ValueError('Frozen input checksum mismatch')
