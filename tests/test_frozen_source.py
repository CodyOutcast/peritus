import asyncio
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import threading

import pytest

from peritus.research.files import checksum
from peritus.research.run import source_bundle
from peritus.research.sandbox import command
from peritus.research.source import restore_bundle,bundle_hashes


def project_copy(destination):
    destination.mkdir()
    for name in ('src','config'):shutil.copytree(name,destination/name,ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('pyproject.toml','uv.lock'):shutil.copy(name,destination/name)
    return destination


def test_frozen_worker_uses_pinned_source_instead_of_runtime_editable_checkout(tmp_path):
    project=project_copy(tmp_path/'original')
    probe=project/'src/peritus/engine/probe.py'
    # Only the frozen test source contains this marker. The host/runtime source
    # remains unchanged, so following its editable-install .pth would fail.
    probe.write_text(probe.read_text()+"\nif __name__=='__main__':(Path(sys.argv[2])/'frozen-marker').write_text('pinned source')\n")
    archive=tmp_path/'source.tar.gz';identity=source_bundle(project,archive)
    restored=restore_bundle(archive,identity,tmp_path/'restored',Path.cwd())
    assert (restored/'src/peritus/engine/probe.py').read_bytes()==probe.read_bytes()
    source=tmp_path/'input';target=tmp_path/'output';source.mkdir();target.mkdir()
    result=subprocess.run(command(restored,source,target,'peritus.engine.probe'),capture_output=True)
    assert result.returncode==0,result.stderr.decode()
    assert (target/'frozen-marker').read_text()=='pinned source'
    # Exercise the actual period worker against that restored source, not just
    # a shell path probe. Its input also binds the exact source-bundle hash.
    from test_evaluation import window,bundle,data
    from peritus.engine.evaluation import run
    spec=window(source_hash=identity);assigned=tmp_path/'assigned'
    bundle(assigned,spec,data(spec,minutes=40))
    expected=tmp_path/'expected';actual=tmp_path/'actual';expected.mkdir();actual.mkdir()
    run(assigned,expected)
    child=subprocess.run(command(restored,assigned,actual,'peritus.engine.evaluation'),capture_output=True)
    assert child.returncode==0,child.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):
        assert (expected/name).read_bytes()==(actual/name).read_bytes()
    with pytest.raises(FileExistsError):restore_bundle(archive,identity,restored,Path.cwd())


def test_source_hash_inspection_matches_every_restored_byte_without_filesystem_writes(tmp_path,monkeypatch):
    archive=tmp_path/'source.tar.gz';identity=source_bundle(Path.cwd(),archive)
    restored=restore_bundle(archive,identity,tmp_path/'restored',Path.cwd())
    def forbidden(*args,**kwargs):raise AssertionError('Hash-only inspection cannot create files or directories')
    with monkeypatch.context() as patch:
        patch.setattr(Path,'mkdir',forbidden)
        patch.setattr('os.fsync',forbidden)
        hashes=bundle_hashes(archive,identity,Path.cwd())
    assert hashes and all(checksum(restored/name)==digest for name,digest in hashes.items())


def archive_file(path,names):
    with tarfile.open(path,'w:gz') as target:
        for name,kind in names:
            entry=tarfile.TarInfo(name)
            if kind=='symlink':entry.type=tarfile.SYMTYPE;entry.linkname='/etc/passwd';target.addfile(entry)
            elif kind=='hardlink':entry.type=tarfile.LNKTYPE;entry.linkname='src/peritus/__init__.py';target.addfile(entry)
            else:
                data=b'x'*(4*1024**2+1) if kind=='oversize' else b'fixture'
                entry.size=len(data);target.addfile(entry,io.BytesIO(data))


@pytest.mark.parametrize('names',[[('../escape.py','file')],[('/tmp/absolute.py','file')],
    [('src/peritus/probe.py','symlink')],[('src/peritus/probe.py','hardlink')],
    [('.env','file')],[('config/keys.txt','file')],
    [('src/peritus/probe.py','file'),('src/peritus/probe.py','file')],
    [('src/peritus/probe.py','oversize')]])
def test_source_restore_rejects_links_traversal_secrets_duplicates_and_unbounded_members(tmp_path,names):
    archive=tmp_path/'source.tar.gz';archive_file(archive,names)
    with pytest.raises(ValueError,match='Unapproved source'):
        restore_bundle(archive,checksum(archive),tmp_path/'restored',Path.cwd())
    with pytest.raises(ValueError,match='Unapproved source'):
        bundle_hashes(archive,checksum(archive),Path.cwd())
    assert not (tmp_path/'escape.py').exists()


def test_source_checksum_dependency_drift_and_old_missing_evaluator_fail_closed(tmp_path):
    project=project_copy(tmp_path/'original')
    (project/'uv.lock').write_text((project/'uv.lock').read_text()+'\n# different frozen runtime\n')
    archive=tmp_path/'source.tar.gz';identity=source_bundle(project,archive)
    with pytest.raises(ValueError,match='checksum'):restore_bundle(archive,'0'*64,tmp_path/'wrong',Path.cwd())
    with pytest.raises(ValueError,match='checksum'):bundle_hashes(archive,'0'*64,Path.cwd())
    with pytest.raises(ValueError,match='dependencies differ'):restore_bundle(archive,identity,tmp_path/'drift',Path.cwd())
    with pytest.raises(ValueError,match='dependencies differ'):bundle_hashes(archive,identity,Path.cwd())
    old=tmp_path/'old.tar.gz';archive_file(old,[('src/peritus/__init__.py','file')])
    with pytest.raises(ValueError,match='does not support chronological'):
        restore_bundle(old,checksum(old),tmp_path/'old',Path.cwd())
    with pytest.raises(ValueError,match='does not support chronological'):
        bundle_hashes(old,checksum(old),Path.cwd())


def test_hidden_tar_metadata_cannot_bypass_the_decompression_bound(tmp_path,monkeypatch):
    from peritus.research import source
    archive=tmp_path/'pax.tar.gz'
    with tarfile.open(archive,'w:gz',format=tarfile.PAX_FORMAT) as target:
        member=tarfile.TarInfo('src/peritus/example.py');member.size=1
        member.pax_headers={'comment':'x'*32768}
        target.addfile(member,io.BytesIO(b'x'))
    monkeypatch.setattr(source,'MAX_UNCOMPRESSED',1024)
    monkeypatch.setattr(source,'MAX_FILES',2)
    with pytest.raises(ValueError,match='Decompressed source archive'):
        restore_bundle(archive,checksum(archive),tmp_path/'restored',Path.cwd())
    with pytest.raises(ValueError,match='Decompressed source archive'):
        bundle_hashes(archive,checksum(archive),Path.cwd())


@pytest.mark.asyncio
@pytest.mark.parametrize('restore_failure',[False,True])
async def test_cancelled_kernel_waits_for_restoration_thread_before_removing_private_scratch(tmp_path,monkeypatch,restore_failure):
    from peritus.research import source
    from peritus.research.run import pinned_kernel
    started=threading.Event();release=threading.Event();finished=threading.Event()
    def slow_restore(bundle,identity,destination,runtime):
        destination.mkdir();started.set()
        try:
            if not release.wait(3):raise RuntimeError('Test restoration release timed out')
            # This must finish before TemporaryDirectory removes the parent.
            (destination/'last-write').write_text('bounded restoration finished')
            if restore_failure:raise ValueError('Synthetic archive failure during cancellation')
            return destination
        finally:finished.set()
    monkeypatch.setattr(source,'restore_bundle',slow_restore)
    context=pinned_kernel(Path.cwd(),tmp_path/'source.tar.gz','a'*64,tmp_path)
    task=asyncio.create_task(context.__aenter__())
    try:
        assert await asyncio.to_thread(started.wait,2)
        task.cancel();await asyncio.sleep(.01)
        task.cancel();await asyncio.sleep(.01)
        assert not task.done() and list(tmp_path.glob('.kernel-*')) and not finished.is_set()
    finally:release.set()
    with pytest.raises(asyncio.CancelledError):await task
    assert finished.is_set() and not list(tmp_path.glob('.kernel-*'))
