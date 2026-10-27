"""Lossless private program-account byte deduplication, no RPC or authority."""
import base64
import hashlib

from peritus.execution import accounts,programs


def compact(packet):
    if packet.get('version')!='independent_program_code_v1':raise programs.ProgramError('invalid_full_program_packet')
    values=[];blobs={}
    for value in packet['bank']['values']:
        raw=accounts.data(value);identity=hashlib.sha256(raw).hexdigest();blobs[identity]=raw
        values.append({k:v for k,v in value.items() if k!='data'}|{'data_ref':identity})
    stored=packet|{'version':'independent_program_code_ref_v1','full_packet_hash':accounts.digest(packet),
        'bank':packet['bank']|{'values':values}}
    return stored,blobs


async def store(conn,packet):
    stored,blobs=compact(packet)
    for identity,raw in blobs.items():
        await conn.execute('''INSERT INTO execution_program_data(data_sha256,byte_size,data)
            VALUES(%s,%s,%s) ON CONFLICT(data_sha256) DO NOTHING''',(identity,len(raw),raw))
    return stored


async def restore(conn,stored):
    refs=references(stored)
    rows=await (await conn.execute('SELECT data_sha256,byte_size,data FROM execution_program_data WHERE data_sha256=ANY(%s)',(refs,))).fetchall()
    return restore_rows(stored,rows)


def references(stored):
    if stored.get('version')!='independent_program_code_ref_v1':raise programs.ProgramError('invalid_stored_program_packet')
    try:return sorted({value['data_ref'] for value in stored['bank']['values']})
    except (ValueError,TypeError,KeyError):raise programs.ProgramError('stored_program_packet_changed_or_missing') from None


def restore_rows(stored,rows):
    """One byte reconstruction for both synchronous journals and async observers."""
    refs=references(stored)
    try:
        blobs={row['data_sha256']:bytes(row['data']) for row in rows}
        if set(blobs)!=set(refs):raise ValueError()
        if sum(len(raw) for raw in blobs.values())>programs.MAX_TOTAL_BYTES:raise ValueError()
        for identity,raw in blobs.items():
            if hashlib.sha256(raw).hexdigest()!=identity:raise ValueError()
        values=[]
        for value in stored['bank']['values']:
            raw=blobs[value['data_ref']]
            if len(raw)!=value['space']:raise ValueError()
            values.append({k:v for k,v in value.items() if k!='data_ref'}|{'data':[base64.b64encode(raw).decode(),'base64']})
        packet={k:v for k,v in stored.items() if k!='full_packet_hash'}|{'version':'independent_program_code_v1',
            'bank':stored['bank']|{'values':values}}
        if accounts.digest(packet)!=stored['full_packet_hash']:raise ValueError()
        return packet
    except (ValueError,TypeError,KeyError):raise programs.ProgramError('stored_program_packet_changed_or_missing') from None
