"""Streaming frozen UTF-8 JSONL with exact standard-decoder numeric semantics."""
import gzip
from io import BufferedReader
import json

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


def read_frames(path):
    # Larger reads avoid tens of thousands of tiny gzip/TextIO read1 calls.
    with gzip.open(path,'rb') as compressed,BufferedReader(compressed,buffer_size=1024**2) as stream:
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
