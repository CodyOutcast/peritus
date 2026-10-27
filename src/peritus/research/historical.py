"""Bounded supplied native-snapshot exports, through the ordinary native audit.

The archive is data, never code. Run this parser in the fixed isolated worker:
only one round's raw/Parquet files are expanded at once. A supplied history is
exposed development evidence; it never becomes forward collection or untouched
validation. Unknown graduation coverage remains explicit.
"""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile
import tempfile
import uuid

from peritus.data.solana import Decoder
from peritus.research.dataset import freeze,stamp
from peritus.research.files import canonical,checksum,write_json
from peritus.research.source import _ArchiveReader

VERSION='supplied_native_snapshots_v1'
MAX_COMPRESSED=8*1024**3
MAX_EXPANDED=64*1024**3
MAX_HEADER=128*1024**2
MAX_MEMBER=8*1024**2
MAX_ROUNDS=25*1440
KINDS={'pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity'}
HASH=re.compile(r'^[0-9a-f]{64}$')


def strict_json(data):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('Duplicate export JSON field')
            result[key]=value
        return result
    def invalid(_):raise ValueError('Nonfinite export JSON')
    return json.loads(data,object_pairs_hook=unique,parse_constant=invalid)


def checked_member(archive,name,maximum):
    member=archive.next()
    # Reject PAX/GNU headers too: no unbounded hidden metadata or renamed paths.
    if (member is None or not member.isfile() or member.name!=name or member.pax_headers
        or not 0<member.size<=maximum):raise ValueError('Export member order, type or size rejected')
    return member


def validate_header(value,*,now,license_hash,chain_review_hash):
    required={'version','provenance','begins_at','ends_at','warmup_minutes','sampling_seconds','membership',
        'availability','coverage_gaps','records','graduation_rows'}
    if not isinstance(value,dict) or set(value)!=required or value['version']!=VERSION:
        raise ValueError('Unsupported supplied-export schema')
    begin,end=stamp(value['begins_at']),stamp(value['ends_at'])
    if (begin.second or begin.microsecond or end.second or end.microsecond or end>stamp(now)
        or not timedelta(minutes=1)<=end-begin<=timedelta(days=25)
        or type(value['warmup_minutes']) is not int or not 0<=value['warmup_minutes']<=1440
        or type(value['sampling_seconds']) is not int or value['sampling_seconds']!=60):
        raise ValueError('Export period, warmup or cadence rejected')
    p=value['provenance']
    if not isinstance(p,dict) or set(p)!={'source','query','license','license_sha256','exclusions','cost',
        'acquired_at','chain_source','chain_evidence_review_sha256'}:
        raise ValueError('Complete export provenance required')
    for name in ('source','query','license','chain_source'):
        if not isinstance(p[name],str) or not 1<=len(p[name])<=16000:raise ValueError('Export provenance text rejected')
    if (p['source']==p['chain_source'] or not HASH.fullmatch(license_hash) or not HASH.fullmatch(chain_review_hash)
        or p['license_sha256']!=license_hash or p['chain_evidence_review_sha256']!=chain_review_hash
        or hashlib.sha256(p['license'].encode()).hexdigest()!=license_hash):
        raise ValueError('Export license or independent chain review differs from deliberate acceptance')
    if not end<=stamp(p['acquired_at'])<=stamp(now):raise ValueError('Export acquisition clock rejected')
    if (not isinstance(p['exclusions'],list) or len(p['exclusions'])>1000
        or any(not isinstance(item,str) or not 1<=len(item)<=1000 for item in p['exclusions'])):
        raise ValueError('Export exclusions rejected')
    cost=p['cost']
    if not isinstance(cost,dict) or set(cost)!={'currency','amount'} or cost['currency'] not in ('USD','CNY'):
        raise ValueError('Explicit export cost required')
    if not isinstance(cost['amount'],str) or not re.fullmatch(r'(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?',cost['amount']):
        raise ValueError('Export cost rejected')
    if not Decimal(cost['amount']).is_finite():raise ValueError('Export cost rejected')
    if value['membership']!='point_in_time_including_rejected_dead_unsellable':
        raise ValueError('Present-day or filtered membership cannot be accepted')
    a=value['availability']
    if (not isinstance(a,dict) or set(a)!={'mode','assumption','lag_seconds'} or a['mode'] not in ('recorded','declared_historical_lag')
        or not isinstance(a['assumption'],str) or not 1<=len(a['assumption'])<=4000
        or type(a['lag_seconds']) is not int or not 0<=a['lag_seconds']<=86400
        or (a['mode']=='recorded' and a['lag_seconds']!=0)):
        raise ValueError('Explicit availability evidence or lag assumption required')
    gaps=value['coverage_gaps']
    if not isinstance(gaps,list) or len(gaps)>10000:raise ValueError('Export gap bound rejected')
    for gap in gaps:
        if (not isinstance(gap,dict) or set(gap)!={'source','started_at','ended_at','reason'}
            or not isinstance(gap['source'],str) or not 1<=len(gap['source'])<=100
            or not isinstance(gap['reason'],str) or not 1<=len(gap['reason'])<=1000
            or not begin<=stamp(gap['started_at'])<stamp(gap['ended_at'])<=end):
            raise ValueError('Explicit export gap interval required')
    records=value['records']
    if not isinstance(records,list) or not 1<=len(records)<=MAX_ROUNDS:raise ValueError('Export round bound rejected')
    if type(value['graduation_rows']) is not int or not 0<=value['graduation_rows']<=10000:raise ValueError('Graduation bound rejected')
    seen=set();previous=None
    for ordinal,record in enumerate(records):
        if not isinstance(record,dict) or set(record)!={'id','due_at','decided_at','policy_version','selected_pools_sha256','raw','derived'}:
            raise ValueError('Export catalog shape rejected')
        due,available=stamp(record['due_at']),stamp(record['decided_at'])
        if (not begin<=due<=available<end or due.second or due.microsecond or (previous and due<=previous)
            or (a['mode']=='declared_historical_lag' and available!=due+timedelta(seconds=a['lag_seconds']))):
            raise ValueError('Export catalog availability is noncausal or differs from declared lag')
        previous=due
        if not HASH.fullmatch(record['policy_version']) or not HASH.fullmatch(record['selected_pools_sha256']):raise ValueError('Export catalog hash rejected')
        uuid.UUID(record['id'])
        if (not isinstance(record['derived'],list) or not 3<=len(record['derived'])<=5
            or {s.get('kind') for s in record['derived']} not in
                ({'pool_snapshots','capture_admission','quote_marks'},KINDS)):
            raise ValueError('Export derived sources rejected')
        for source in (record['raw'],*record['derived']):
            if not isinstance(source,dict) or set(source)!={'id','kind','relative_path','sha256','byte_size','row_count'}:
                raise ValueError('Export source identity rejected')
            raw=source is record['raw'];kind='snapshot_round' if raw else source['kind']
            suffix='jsonl.gz' if raw else 'parquet'
            if (source['kind']!=kind or source['relative_path']!=f'rounds/{ordinal:05d}/{kind}.{suffix}'
                or not HASH.fullmatch(source['sha256']) or type(source['byte_size']) is not int
                or not 1<=source['byte_size']<=MAX_MEMBER or type(source['row_count']) is not int
                or not 0<=source['row_count']<=10000 or source['id'] in seen
                or (raw and (source['id']!=record['id'] or source['row_count']!=1))):
                raise ValueError('Export source path, size or identity rejected')
            uuid.UUID(source['id']);seen.add(source['id'])
    return value


class Packet:
    def __init__(self,path):self.path=Path(path);self.archive=None;self.compressed=None
    def __enter__(self):
        if self.path.is_symlink() or not self.path.is_file() or not 1<=self.path.stat().st_size<=MAX_COMPRESSED:
            raise ValueError('Export archive path or compressed size rejected')
        self.compressed=gzip.open(self.path,'rb')
        try:
            first=self.compressed.read(512)
            # tarfile consumes PAX/GNU headers internally before yielding them.
            # Inspect this header before the parent parses bounded metadata.
            info=tarfile.TarInfo.frombuf(first,'utf-8','strict')
            if info.type not in (tarfile.REGTYPE,tarfile.AREGTYPE) or info.name!='export.json' or not 0<info.size<=MAX_HEADER:
                raise ValueError('Export must start with a bounded regular export.json')
            self.compressed.seek(0)
            self.archive=tarfile.open(fileobj=_ArchiveReader(self.compressed,MAX_EXPANDED),mode='r|')
        except BaseException:self.compressed.close();raise
        return self
    def __exit__(self,*args):
        if self.archive:self.archive.close()
        if self.compressed:self.compressed.close()
    def header(self):
        item=checked_member(self.archive,'export.json',MAX_HEADER)
        return strict_json(self.archive.extractfile(item).read())


def header(path,*,now,license_hash,chain_review_hash):
    with Packet(path) as packet:
        return validate_header(packet.header(),now=now,license_hash=license_hash,chain_review_hash=chain_review_hash)


def audit(packet_path,destination,config,request,*,progress=None):
    """Fixed worker entry; caller must record disclosure before invoking it."""
    packet_path,destination=Path(packet_path),Path(destination)
    expected=request['export_sha256']
    if not HASH.fullmatch(expected) or checksum(packet_path)!=expected:raise ValueError('Export archive checksum rejected')
    decoder=Decoder(Path(config));counts=Counter();graduations={};known={};unproved=set();pools=set()
    with Packet(packet_path) as packet,tempfile.TemporaryDirectory(prefix='.export-',dir=destination.parent) as scratch:
        value=validate_header(packet.header(),now=request['now'],license_hash=request['license_sha256'],chain_review_hash=request['chain_review_sha256'])
        member=checked_member(packet.archive,'graduations.jsonl.gz',128*1024**2)
        with packet.archive.extractfile(member) as data,gzip.GzipFile(fileobj=data) as compressed:
            # Bounded lines without buffering the entire evidence collection.
            with compressed as lines:
                total=0
                for _ in range(value['graduation_rows']):
                    line=lines.readline(MAX_MEMBER+1);total+=len(line)
                    if not line or len(line)>MAX_MEMBER or total>128*1024**2:raise ValueError('Graduation evidence size rejected')
                    row=strict_json(line)
                    if not isinstance(row,dict) or set(row)!={'mint','signature','transaction'}:raise ValueError('Graduation receipt shape rejected')
                    tx=row['transaction']
                    if tx['transaction']['signatures'][0]!=row['signature']:raise ValueError('Graduation signature mismatch')
                    result=decoder.graduation(tx,row['mint'])
                    if result['pool'] in graduations:raise ValueError('Duplicate graduation receipt')
                    graduations[result['pool']]=result
                if lines.read(1):raise ValueError('Unexpected extra graduation evidence')
        root=Path(scratch)
        class Records:
            def __len__(self):return len(value['records'])
            def __iter__(self):
                for ordinal,record in enumerate(value['records']):
                    folder=root/'rounds'/f'{ordinal:05d}';folder.mkdir(parents=True,mode=0o700)
                    try:
                        for source in (record['raw'],*record['derived']):
                            member=checked_member(packet.archive,source['relative_path'],MAX_MEMBER)
                            if member.size!=source['byte_size']:raise ValueError('Export member length differs from catalog')
                            target=root/source['relative_path']
                            with packet.archive.extractfile(member) as original,target.open('xb') as output:shutil.copyfileobj(original,output,1024**2)
                            if checksum(target)!=source['sha256']:raise ValueError('Export member checksum rejected')
                        with gzip.open(root/record['raw']['relative_path'],'rb') as original:
                            raw=original.read(16*1024**2+1)
                        if len(raw)>16*1024**2:raise ValueError('Raw snapshot decompression bound exceeded')
                        receipt=strict_json(raw);payload=receipt['payload']
                        if not stamp(receipt['received_at'])<=stamp(value['provenance']['acquired_at']):
                            raise ValueError('Snapshot receipt postdates supplied acquisition')
                        if not isinstance(payload['candidates'],list) or len(payload['candidates'])>10000:raise ValueError('Export membership bound rejected')
                        for candidate in payload['candidates']:
                            pool=candidate['pool'];identity=(candidate['mint'],candidate['quote_mint'],stamp(candidate['graduated_at']))
                            if pool in known and known[pool]!=identity:raise ValueError('Historical pool identity or graduation changed')
                            known[pool]=identity;pools.add(pool)
                            if len(pools)>10000:raise ValueError('Export universe bound exceeded')
                            proof=graduations.get(pool)
                            if proof is None:unproved.add(pool)
                            elif identity!=(proof['mint'],proof['quote_mint'],proof['graduated_at']):
                                raise ValueError('Export graduation differs from independent chain receipt')
                            counts['candidate_observations']+=1
                        # Native validation redecodes every financial state and
                        # replays recorded membership, including rejection rows.
                        yield {**record,'due_at':stamp(record['due_at']),'decided_at':stamp(record['decided_at']),
                            'raw':record['raw']|{'remote_verified':False},
                            'derived':[s|{'remote_verified':False} for s in record['derived']]}
                    finally:shutil.rmtree(folder)
                    if progress:progress(ordinal+1)
                if packet.archive.next() is not None:raise ValueError('Unlisted export member rejected')
        begin,end=stamp(value['begins_at']),stamp(value['ends_at'])
        manifest=freeze(root,Records(),value['coverage_gaps'],destination,decoder,request['source_hash'],
            evidence_windows=[{'begins_at':begin,'ends_at':end}])
    acceptance=manifest['acceptance'];reasons=acceptance_reasons(value,manifest,len(unproved))
    # Never let supplied history contribute to deployed collection readiness,
    # or become the current native batch's audited prospective development.
    acceptance.update(scope='supplied_exposed_development',capture_seven_day_gate=False,native_sol_seven_day_gate=False,
        supplied_history={'version':VERSION,'export_sha256':expected,'provenance':value['provenance'],
            'membership':value['membership'],'availability':value['availability'],'warmup_minutes':value['warmup_minutes'],
            'candidate_observations':counts['candidate_observations'],'observed_pools':len(pools),
            'unproved_graduations':len(unproved),'unused_graduation_receipts':len(set(graduations)-pools),
            'financial_state_audit':'native_raw_accounts_and_membership_replayed',
            'state':'accepted_for_retrospective_development' if not reasons else 'insufficient_evidence','reasons':reasons},
        qualification_eligible=False,trading_authorized=False,execution_ready=False)
    manifest['scope']='supplied_exposed_development';manifest.pop('dataset_hash')
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(destination/'acceptance.json',acceptance)
    # freeze's original manifest is private, uncommitted scratch. Replace it
    # before the trusted caller publishes its immutable identity.
    write_json(destination/'manifest.json',manifest)
    return manifest



def acceptance_reasons(value,manifest,unproved_graduations):
    acceptance=manifest['acceptance'];reasons=[]
    begin,end=stamp(value['begins_at']),stamp(value['ends_at'])
    if (end-begin).total_seconds()-value['warmup_minutes']*60<24*86400:reasons.append('fewer_than_24_observed_days_plus_warmup')
    if acceptance['missing_rounds']:reasons.append('missing_minute_rounds')
    if value['coverage_gaps']:reasons.append('unresolved_declared_gaps')
    if unproved_graduations:reasons.append('missing_independent_graduation_receipts')
    if len(manifest['admission_policies'])!=1:reasons.append('mixed_capture_policies')
    if any(acceptance['quality_counts'].get(k,0) for k in ('unobserved_selected_states','unusable_selected_states','unreviewed_selected_states')):
        reasons.append('unusable_selected_financial_state')
    if value['availability']['mode']!='recorded':reasons.append('historical_availability_is_assumed')
    return reasons

def main():
    source,destination=map(Path,sys.argv[1:3]);destination.mkdir(exist_ok=True)
    request=strict_json((source/'request.json').read_bytes())
    audit(source/'export.tar.gz',destination,Path('/code/config'),request)


if __name__=='__main__':main()
