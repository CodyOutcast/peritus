"""Eligible immutable manifests and administrator-owned exact file publication.

Preparing a manifest is not source deployment, funded activation or signing.
Positive qualification requires its original accepted prospective shadow receipt.
"""
from datetime import datetime
import hashlib
import os
from pathlib import Path
import stat
import uuid

from psycopg.types.json import Jsonb

from peritus.research.qualification import digest
from peritus.research.files import canonical,checksum,write_json
from peritus.research.job_fence import singleton
from peritus.research.evaluate import fsync_dir


def manifest(qualification,configuration,policy,source_artifact):
    report=qualification['report'];evidence=qualification['evidence']
    if (digest(report)!=qualification['report_hash'] or digest(evidence)!=qualification['evidence_hash']
        or report.get('qualification_eligible') is not True or report.get('outcome')!='qualified_for_proposal'
        or report.get('trading_authorized') is not False or report.get('activation_required') is not True
        or report['evidence_hash']!=qualification['evidence_hash']):
        raise ValueError('Release requires its original qualified assessment')
    if digest(configuration)!=report['config_hash'] or digest(policy)!=report['policy_hash']:
        raise ValueError('Release configuration/policy differs from original qualification')
    if (source_artifact['sha256']!=report['source_hash'] or source_artifact['verified_remote_at'] is None
        or source_artifact['remote_key']!='peritus/research/objects/'+report['source_hash']):
        raise ValueError('Release needs its exact original archived source')
    identity=uuid.uuid5(uuid.UUID(report['book_id']),'strategy-release-v1')
    artifact={key:source_artifact[key] for key in ('run_id','relative_path','sha256','byte_size','remote_key','verified_remote_at')}
    artifact['run_id']=str(artifact['run_id'])
    if isinstance(artifact['verified_remote_at'],datetime):artifact['verified_remote_at']=artifact['verified_remote_at'].isoformat(timespec='microseconds')
    value={'version':'immutable_strategy_release_v1','id':str(identity),'book_id':report['book_id'],
        'variant_id':report['variant_id'],'source_hash':report['source_hash'],'config_hash':report['config_hash'],
        'qualification_hash':qualification['report_hash'],'qualification':report,'original_evidence':evidence,
        'configuration':configuration,'policy':policy,'risk':evidence['risk'],'dependencies':evidence['dependencies'],
        'source_artifact':artifact,'release_eligible':True,'trading_authorized':False,'operator_activation_required':True}
    if len(canonical(value))>4*1024**2:raise ValueError('Release manifest exceeds bound')
    return value


def verify(row):
    value=row['manifest']
    if (digest(value)!=row['manifest_hash'] or value.get('version')!='immutable_strategy_release_v1'
        or value.get('id')!=str(row['id']) or value.get('book_id')!=str(row['book_id'])
        or any(value.get(key)!=row[key] for key in ('source_hash','config_hash','qualification_hash'))
        or value.get('variant_id')!=str(row['variant_id']) or value.get('release_eligible') is not True
        or value.get('trading_authorized') is not False or value.get('operator_activation_required') is not True):
        raise ValueError('Immutable release receipt identity/scope changed')
    q=value['qualification'];e=value['original_evidence']
    if digest(q)!=row['qualification_hash'] or q['evidence_hash']!=digest(e) or q['qualification_eligible'] is not True:
        raise ValueError('Immutable release original qualification changed')
    if (digest(value['configuration'])!=row['config_hash'] or value['source_artifact']['sha256']!=row['source_hash']
        or value['risk']!=e['risk'] or value['dependencies']!=e['dependencies'] or digest(value['policy'])!=q['policy_hash']):
        raise ValueError('Immutable release original config/source changed')
    return value


async def prepare(settings,book_id):
    async with singleton(settings.database_dsn) as guard:
        if guard is None:return {'state':'waiting','reason':'research_or_retention_active','trading_authorized':False}
        old=await (await guard.execute('SELECT * FROM strategy_release WHERE book_id=%s',(book_id,))).fetchone()
        if old:verify(old);return {'release_id':str(old['id']),'manifest_hash':old['manifest_hash'],'deduplicated':True,'trading_authorized':False}
        q=await (await guard.execute('SELECT * FROM strategy_qualification WHERE book_id=%s',(book_id,))).fetchone()
        if q is None:raise RuntimeError('Release waits for original qualification')
        from peritus.operations.boundary import check
        from peritus.research.run import check_resources
        if check(settings)['state']!='passed':raise RuntimeError('Release preparation requires evaluator permission preflight')
        check_resources(settings)
        variant=await (await guard.execute('SELECT config FROM strategy_variant WHERE id=%s',(q['variant_id'],))).fetchone()
        batch=await (await guard.execute('SELECT policy FROM research_batch WHERE id=%s',(q['batch_id'],))).fetchone()
        source=await (await guard.execute('''SELECT a.* FROM research_artifact a JOIN finalist_commitment f ON f.source_run_id=a.run_id
            WHERE f.id=%s AND a.name='source.tar.gz' ''',(q['finalist_id'],))).fetchone()
        value=manifest(q,variant['config'],batch['policy'],source);identity=uuid.UUID(value['id'])
        await guard.execute('''INSERT INTO strategy_release(id,book_id,variant_id,source_hash,config_hash,qualification_hash,manifest,manifest_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,book_id,q['variant_id'],q['source_hash'],q['config_hash'],q['report_hash'],Jsonb(value),digest(value)))
        return {'release_id':str(identity),'manifest_hash':digest(value),'deduplicated':False,'trading_authorized':False}


def publish_files(settings,row,root):
    """Administrator caller only; immutable bounded bytes, never merge/overwrite."""
    value=verify(row);root=Path(root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():raise ValueError('Release root must be an existing administrator-owned directory')
    for path in (root,*root.parents):
        if path.is_symlink():raise ValueError('Release parent symlink refused')
    if root.stat().st_mode&0o022:raise ValueError('Release root writable outside administrator')
    destination=root/value['id']
    expected=canonical(value)+b'\n'
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink() or not destination.is_dir() or destination.stat().st_mode&0o222:
            raise ValueError('Existing release directory identity/mode rejected')
        if {p.name for p in destination.iterdir()}!={'manifest.json','source.tar.gz'}:raise ValueError('Existing release packet shape rejected')
        for name in ('manifest.json','source.tar.gz'):
            file=destination/name
            if file.is_symlink() or not file.is_file() or file.stat().st_mode&0o222:raise ValueError('Existing release file is mutable or linked')
        if ((destination/'manifest.json').stat().st_size>4*1024**2+1
            or (destination/'source.tar.gz').stat().st_size!=value['source_artifact']['byte_size']
            or (destination/'manifest.json').read_bytes()!=expected or checksum(destination/'source.tar.gz')!=value['source_hash']):
            raise ValueError('Existing release bytes are corrupt; preserve for inspection')
        return False
    from pathlib import PurePosixPath
    relative=PurePosixPath(value['source_artifact']['relative_path'])
    if (relative.is_absolute() or '..' in relative.parts or len(relative.parts)!=5 or relative.parts[:2]!=('research','runs')
        or relative.parts[2]!=str(value['source_artifact']['run_id']) or relative.parts[3:]!=('input','source.tar.gz')):
        raise ValueError('Release source path is not its fixed original input')
    # Root must not follow an evaluator-writable parent/link during copying.
    # Walk pinned directory descriptors, then open only a regular bounded file.
    parent=os.open(settings.data_dir,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for name in relative.parts[:-1]:
            child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);os.close(parent);parent=child
        descriptor=os.open(relative.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
    finally:os.close(parent)
    original=os.fdopen(descriptor,'rb');info=os.fstat(original.fileno())
    if not stat.S_ISREG(info.st_mode) or not info.st_size==value['source_artifact']['byte_size']<=32*1024**2:
        original.close();raise ValueError('Release source type/length exceeds bounded archive allowance')
    with original:
        staging=root/('.release-'+uuid.uuid4().hex);staging.mkdir(mode=0o700)
        write_json(staging/'manifest.json',value)
        digest_source=hashlib.sha256();size=0
        with (staging/'source.tar.gz').open('xb') as target:
            while chunk:=original.read(1024**2):
                size+=len(chunk)
                if size>32*1024**2:raise ValueError('Release source grew during copy')
                digest_source.update(chunk);target.write(chunk)
            target.flush();os.fsync(target.fileno())
    if size!=value['source_artifact']['byte_size'] or digest_source.hexdigest()!=value['source_hash']:
        raise ValueError('Release source changed during copy')
    for path in staging.iterdir():path.chmod(0o444)
    fsync_dir(staging);staging.chmod(0o555);os.rename(staging,destination);fsync_dir(root)
    return True
