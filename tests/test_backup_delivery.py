"""Backup mechanics use only disposable files and peritus_test, never a live paid test."""
from datetime import datetime, timezone
import hashlib
import io
import json
import shutil
import subprocess
import uuid

from pydantic import SecretStr
import psycopg
import pytest

from peritus.operations import cli, cos


class Archive:
    def __init__(self, fault=None):
        self.objects={}
        self.fault=fault
        self.readbacks=[]

    def put_object(self, *, Key, Body, Metadata, ServerSideEncryption, **kwargs):
        body=Body if isinstance(Body,bytes) else Body.read()
        assert ServerSideEncryption=='AES256'
        assert Metadata['sha256']==hashlib.sha256(body).hexdigest()
        self.objects[Key]=body

    def upload_file(self, *, LocalFilePath, PartSize, MAXThread, EnableMD5, **kwargs):
        assert (PartSize,MAXThread,EnableMD5)==(8,1,True)
        with open(LocalFilePath,'rb') as source:self.put_object(Body=source,**kwargs)

    def get_object(self, *, Key, **kwargs):
        self.readbacks.append(Key)
        body=self.objects[Key]
        if Key.endswith('.dump') and self.fault=='wrong_hash':body=b'x'+body[1:]
        if Key.endswith('.dump') and self.fault=='short':body=body[:-1]
        if Key.endswith('.json') and self.fault=='manifest_failure':body=body[:-1]
        return {'Body':type('Body',(),{'get_raw_stream':lambda _:io.BytesIO(body)})()}


def new_dump(tmp_path):
    file=tmp_path/('peritus-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-')+uuid.uuid4().hex+'.dump')
    file.write_bytes(b'fixture original database bytes')
    return file


def test_new_backup_requires_exact_unique_identity_and_keeps_existing_archive_contract(settings,monkeypatch,tmp_path):
    path=new_dump(tmp_path);body=path.read_bytes();key='peritus/backups/dumps/'+path.name
    store=Archive()
    monkeypatch.setattr(cos,'client',lambda _:store)
    assert cos.put_new_backup_verified(settings,key,path)==(hashlib.sha256(body).hexdigest(),len(body))
    assert store.readbacks==[key]
    with pytest.raises(ValueError,match='Invalid new backup'):
        cos.put_new_backup_verified(settings,'peritus/backups/dumps/incorrect.dump',path)
    alias=tmp_path/('peritus-20261211T000000Z-'+uuid.uuid4().hex+'.dump');alias.symlink_to(path)
    with pytest.raises(ValueError,match='Invalid new backup'):
        cos.put_new_backup_verified(settings,'peritus/backups/dumps/'+alias.name,alias)
    with pytest.raises(ValueError,match='checksum'):
        cos.put_file_verified(settings,key,path,'f'*64)
    assert store.readbacks==[key]


def test_new_backup_refuses_local_replacement_even_when_remote_bytes_match(settings,monkeypatch,tmp_path):
    path=new_dump(tmp_path);body=path.read_bytes();key='peritus/backups/dumps/'+path.name
    store=Archive();monkeypatch.setattr(cos,'client',lambda _:store)
    original=cos.write_file_object
    def replace(*args):
        original(*args)
        new=path.with_suffix('.replacement')
        new.write_bytes(body);new.replace(path)
    monkeypatch.setattr(cos,'write_file_object',replace)
    with pytest.raises(ValueError,match='changed during delivery'):
        cos.put_new_backup_verified(settings,key,path)


@pytest.mark.parametrize('mode',['remote','local','wrong_hash','short','manifest_failure','list_failure'])
def test_backup_command_one_local_hash_exact_readback_and_no_false_status(settings,monkeypatch,mode):
    assert psycopg.conninfo.conninfo_to_dict(settings.database_dsn)['dbname']=='peritus_test'
    body=b'fixture original database bytes'*(400000 if mode=='remote' else 10)
    settings=settings.model_copy(update={'cos_bucket':None if mode=='local' else 'fixture',
        'cos_region':'fixture','cos_secret_id':SecretStr('fixture'),'cos_secret_key':SecretStr('fixture')})
    if mode=='local':assert settings.missing_cos
    else:assert not settings.missing_cos
    archive=Archive(mode)
    monkeypatch.setattr(cos,'client',lambda _:archive)
    monkeypatch.setattr(shutil,'disk_usage',lambda _:shutil._ntuple_diskusage(100*1024**3,0,100*1024**3))
    commands=[]
    def run(args,**kwargs):
        commands.append(args[0])
        assert kwargs['check'] and kwargs['timeout']>0
        if args[0]=='/usr/bin/pg_dump':
            assert '--format=custom' in args and kwargs['env']['PGDATABASE']=='peritus'
            kwargs['stdout'].write(body)
        else:
            assert args[0]=='/usr/bin/pg_restore' and args[1]=='--list'
            if mode=='list_failure':raise subprocess.CalledProcessError(1,args)
    monkeypatch.setattr(subprocess,'run',run)
    hashes=[]
    digest=hashlib.file_digest
    def count(source,algorithm):
        hashes.append(source.name)
        return digest(source,algorithm)
    monkeypatch.setattr(hashlib,'file_digest',count)
    folder=settings.data_dir/'backups'
    if mode in ('wrong_hash','short','manifest_failure','list_failure'):
        error=subprocess.CalledProcessError if mode=='list_failure' else ValueError
        with pytest.raises(error):cli.backup(settings)
        assert not list(folder.glob('*.json'))
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute("SELECT count(*) FROM service_status WHERE name='backup'").fetchone()[0]==0
    else:
        cli.backup(settings)
        path,=folder.glob('*.json')
        manifest=json.loads(path.read_text())
        assert manifest['sha256']==hashlib.sha256(body).hexdigest() and manifest['size']==len(body)
        assert manifest['restore_tested'] is False and manifest['remote_verified']==(mode=='remote')
        assert (folder/manifest['file']).read_bytes()==body
        if mode=='remote':
            assert archive.objects[manifest['remote_key']]==body and archive.objects[manifest['remote_manifest_key']]==path.read_bytes()
            assert archive.readbacks==[manifest['remote_key'],manifest['remote_manifest_key']]
        else:assert not archive.objects
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute("SELECT state FROM service_status WHERE name='backup'").fetchone()[0]==('archived' if mode=='remote' else 'local_only')
    assert commands==['/usr/bin/pg_dump','/usr/bin/pg_restore']
    assert len(hashes)==(0 if mode=='list_failure' else 1)
