"""Bounded streaming identity/provenance for canonical original job catalogs.

No capture decoding or strategy calculation. Canonical bytes and record checks
are the same as the full original catalog reader, but never materialize the
multi-week record array or its flattened native proof list.
"""
from dataclasses import dataclass
import hashlib
import json

from peritus.research.files import canonical


class NoncanonicalOrder(ValueError):
    """A legacy externally formatted catalog needs the original reader."""


class _Digest:
    def __init__(self):
        self.sha=hashlib.sha256();self.size=0
    def add(self,value):
        self.sha.update(value);self.size+=len(value)
    def result(self):
        return self.sha.hexdigest(),self.size


class _Reader:
    def __init__(self,stream,chunk=256*1024):
        self.stream=stream;self.buf='';self.at=0;self.eof=False;self.chunk=chunk
        def unique(pairs):
            out={}
            for key,value in pairs:
                if key in out:raise ValueError('Ambiguous job JSON')
                out[key]=value
            return out
        def invalid(_):raise ValueError('Nonfinite job JSON')
        self.decoder=json.JSONDecoder(object_pairs_hook=unique,parse_constant=invalid)
    def fill(self):
        # Discard every fully parsed prefix before reading another bounded chunk.
        self.buf=self.buf[self.at:];self.at=0
        block=self.stream.read(self.chunk)
        if not block:self.eof=True
        else:self.buf+=block
    def peek(self):
        while True:
            while self.at<len(self.buf) and self.buf[self.at] in ' \t\r\n':self.at+=1
            if self.at<len(self.buf):return self.buf[self.at]
            if self.eof:return ''
            self.fill()
    def take(self,token):
        if self.peek()!=token:raise ValueError('Invalid catalog JSON punctuation')
        self.at+=1
    def value(self):
        self.peek()
        while True:
            try:value,end=self.decoder.raw_decode(self.buf,self.at)
            except json.JSONDecodeError:
                if self.eof:raise
                self.fill();continue
            # A primitive can look complete exactly at a chunk boundary.
            if end==len(self.buf) and not self.eof:
                self.fill();continue
            self.at=end;return value


@dataclass(frozen=True)
class CatalogIdentity:
    sha256:str
    byte_size:int
    scope_sha256:str
    proof_sha256:str
    fields:dict
    records:int
    artifacts:int


def _records(reader):
    reader.take('[')
    if reader.peek()!=']':
        while True:
            row=reader.value()
            if not isinstance(row,dict):raise ValueError('Original catalog record must be an object')
            yield row
            if reader.peek()==']':break
            reader.take(',')
    reader.take(']')


def iter_records(path,limit):
    """Read the records of a previously verified catalog in their original order."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:
        raise ValueError('Job JSON path/size rejected')
    with path.open('r',encoding='utf-8') as stream:
        reader=_Reader(stream)
        reader.take('{')
        while reader.peek()!='}':
            key=reader.value();reader.take(':')
            if key=='records':
                yield from _records(reader)
                return
            reader.value()
            if reader.peek()=='}':break
            reader.take(',')
    raise ValueError('Original catalog lacks records')


def measure(path,limit,*,each_record=None,chunk=256*1024):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:
        raise ValueError('Job JSON path/size rejected')
    full=_Digest();scope=_Digest();proof=_Digest()
    full.add(b'{');scope.add(b'{');proof.add(b'[')
    fields={};records=0;proof_count=0;seen_records=False;first=True;scope_first=True;previous=None
    excluded={'job_id','source_hash','config_hash'}
    with path.open('r',encoding='utf-8') as stream:
        reader=_Reader(stream,chunk)
        reader.take('{')
        if reader.peek()=='}':raise ValueError('Original catalog object is empty')
        while True:
            key=reader.value()
            if not isinstance(key,str):raise ValueError('Catalog key must be a string')
            if previous is not None and key<=previous:
                # An exact duplicate remains invalid in the fallback reader.
                raise NoncanonicalOrder('Catalog keys are not in canonical order')
            previous=key;reader.take(':')
            prefix=canonical(key)+b':'
            if not first:full.add(b',')
            full.add(prefix);first=False
            included=key not in excluded
            if included:
                if not scope_first:scope.add(b',')
                scope.add(prefix);scope_first=False
            def add(value):
                full.add(value)
                if included:scope.add(value)
            if key=='records':
                seen_records=True
                add(b'[')
                for row in _records(reader):
                    if each_record is not None:each_record(row,fields)
                    if records:add(b',')
                    add(canonical(row));records+=1
                    for artifact in (row['raw'],*row['derived']):
                        if proof_count:proof.add(b',')
                        proof.add(canonical(artifact));proof_count+=1
                add(b']')
            else:
                value=reader.value();fields[key]=value;add(canonical(value))
            if reader.peek()=='}':break
            reader.take(',')
        reader.take('}')
        if reader.peek():raise ValueError('Trailing original catalog JSON')
    full.add(b'}');scope.add(b'}');proof.add(b']')
    if not seen_records:raise ValueError('Original catalog lacks records')
    sha,size=full.result()
    return CatalogIdentity(sha,size,scope.result()[0],proof.result()[0],fields,records,proof_count)
