"""Verify one assigned packet in the existing network-free compute sandbox.

Only a small verified manifest projection crosses back to the supervisor. The
complete original manifest, proofs and hashes remain untouched on disk.
"""
from pathlib import Path
import hashlib
import os
import sys

from peritus.research.files import canonical,checksum,write_json


def canonical_chunks(value):
    """Identical canonical JSON bytes without materializing another large copy."""
    # The large native manifests/catalogs hold proofs/records in top-level
    # lists. Serialize one bounded record at a time using the original C JSON
    # encoder (not millions of tiny iterencode tokens or a 50-MiB duplicate).
    if isinstance(value,dict) and all(isinstance(k,str) for k in value):
        yield b'{'
        for i,key in enumerate(sorted(value)):
            if i:yield b','
            yield canonical(key)+b':'
            item=value[key]
            if isinstance(item,list):yield from canonical_chunks(item)
            else:yield canonical(item)
        yield b'}'
    elif isinstance(value,list):
        yield b'['
        for i,item in enumerate(value):
            if i:yield b','
            yield canonical(item)
        yield b']'
    else:yield canonical(value)


def packet_digest(value):
    return packet_measure(value)[0]


def packet_measure(value):
    sha=hashlib.sha256();size=0
    for chunk in canonical_chunks(value):sha.update(chunk);size+=len(chunk)
    return sha.hexdigest(),size


def write_manifest(path,value,*,limit=None):
    """Atomically write and measure canonical bytes. The newline is framing."""
    temporary=path.with_suffix('.tmp')
    sha=hashlib.sha256();size=0
    stream=temporary.open('xb')
    try:
        with stream:
            for chunk in canonical_chunks(value):
                size+=len(chunk)
                if limit is not None and size>limit:raise ValueError('Original job catalog exceeds bound')
                sha.update(chunk);stream.write(chunk)
            stream.write(b'\n');stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return sha.hexdigest(),size


def reuse_plan(input_dir):
    """Compare two immutable catalogs and native dependencies, without bulk I/O."""
    from peritus.research.jobs import read_json,CATALOG_LIMIT
    from peritus.research.source import bundle_hashes
    from peritus.research.evaluate import audit_paths
    root=Path(input_dir);request=read_json(root/'reuse.json');fingerprints=[];proof_hash=None
    for label in ('current','original'):
        from peritus.research.catalog_stream import measure,NoncanonicalOrder
        meta=request[label];file=root/(label+'-catalog.json')
        try:
            identity=measure(file,CATALOG_LIMIT)
            catalog=identity.fields;catalog_hash=identity.sha256
            scope=identity.scope_sha256;proof=identity.proof_sha256
        except NoncanonicalOrder:
            # Legacy formatting is compatible only through the original exact
            # canonicalization and ambiguity checks.
            catalog=read_json(file,CATALOG_LIMIT);catalog_hash=packet_digest(catalog)
            scope=packet_digest({k:v for k,v in catalog.items() if k not in ('job_id','source_hash','config_hash')})
            proof=packet_digest([a for row in catalog['records'] for a in [row['raw'],*row['derived']]])
        if (catalog_hash!=meta['catalog_hash'] or catalog['job_id']!=meta['id']
            or catalog['source_hash']!=meta['source_hash'] or catalog['config_hash']!=meta['config_hash']
            or catalog['period']!='development'):raise ValueError('Reuse catalog identity rejected')
        if label=='original':
            proof_hash=proof
        else:intervals=catalog.get('evidence_windows',[])
        fingerprints.append(scope)
        del catalog
    if fingerprints[0]!=fingerprints[1]:return None
    old=bundle_hashes(root/'original/source.tar.gz',request['original']['source_hash'],root/'runtime')
    new=bundle_hashes(root/'current-source.tar.gz',request['current']['source_hash'],root/'runtime')
    names={str(p.relative_to('/code')) for p in audit_paths(Path('/code'))}|{
        'src/peritus/operations/integrity.py','src/peritus/engine/amm.py','pyproject.toml','uv.lock'}
    if any(old.get(name)!=new.get(name) or name not in old for name in names):return None
    return {'scope_hash':fingerprints[0],'proof_hash':proof_hash,
        'original_job_id':request['original']['id'],'original_dataset_hash':request['original']['dataset_hash'],
        'original_source_hash':request['original']['source_hash'],'current_source_hash':request['current']['source_hash']},intervals


def reuse(input_dir,output_dir):
    from peritus.research.jobs import read_json,verify_input
    from peritus.research.spec import ReplaySpec,StudySpec,EdgeScreenSpec
    root=Path(input_dir);request=read_json(root/'reuse.json');planned=reuse_plan(root)
    if planned is None:
        write_json(Path(output_dir)/'packet.json',{'version':'verified_input_reuse_v1','state':'incompatible'});return
    plan,intervals=planned
    registered=request['original'].get('inputs') is not None
    if request.get('plan_only') and registered:
        write_json(Path(output_dir)/'packet.json',{'version':'verified_input_reuse_v1','state':'compatible','receipt':plan});return
    try:
        configuration=read_json(root/'original/spec.json')
        model={'portfolio_replay':ReplaySpec,'replay_study':StudySpec,'factor_screen':EdgeScreenSpec}[configuration['kind']]
        spec=model.model_validate(configuration)
        if spec.digest!=request['original']['config_hash']:raise ValueError('Original cached configuration rejected')
        manifest,metadata=verify_input(root/'original',request['original'],spec,
            request['original']['inputs'],request['original']['dataset_hash'])
        if (manifest.get('schema_version')!=2 or manifest.get('scope')!='development_observed_cohort'
            or packet_digest(manifest['sources'])!=plan['proof_hash']):raise ValueError('Reuse native provenance rejected')
    except (ValueError,KeyError):
        if registered:raise
        # An unregistered interrupted preparation is only a candidate cache.
        # Never promote partial/corrupt bytes or consume a scientific attempt.
        write_json(Path(output_dir)/'packet.json',{'version':'verified_input_reuse_v1',
            'state':'unavailable_prepared_input'});return
    plan['original_dataset_hash']=manifest['dataset_hash']
    if request.get('plan_only'):
        write_json(Path(output_dir)/'packet.json',{'version':'verified_input_reuse_v1','state':'compatible',
            'receipt':plan,'verified_original':{'dataset_hash':manifest['dataset_hash'],'inputs':metadata}});return
    plan['original_input_metadata_state']=('verified_prepared_packet' if request['original'].get(
        'input_metadata_from_verified_prepared_packet') else 'registered_input')
    plan['original_job_state']=request['original'].get('original_job_state')
    manifest['source_hash']=request['current']['source_hash'];manifest.pop('dataset_hash')
    from peritus.research.historical_quality import POLICY,attach
    from peritus.research.source import bundle_hashes
    hashes=bundle_hashes(root/'current-source.tar.gz',request['current']['source_hash'],root/'runtime')
    # The original native bytes are reusable; the new quality receipt belongs
    # only to a source that explicitly includes the reviewed policy.
    manifest['acceptance'].pop('historical_quality',None)
    if POLICY in hashes:
        from peritus.research.historical_quality import configured_version,ELIGIBLE_VERSION
        quality_version=configured_version(Path(__file__).resolve().parents[3])
        if (not quality_version
            or hashes[POLICY]!=checksum(Path(__file__).resolve().parents[3]/POLICY)
            or any(hashes.get('src/peritus/research/'+name)!=checksum(Path(__file__).with_name(name))
                for name in ('historical_quality.py','history_exception.py','calendar.py'))):
            raise ValueError('Packet historical quality policy differs from reviewed source')
        # Reuse only the small date vector from the fully verified catalog;
        # parsing that multi-week catalog again duplicates the manifest in RAM.
        if len(intervals)==1 or quality_version==ELIGIBLE_VERSION:
            attach(manifest,'development',intervals,version=quality_version)
    manifest.pop('dataset_hash',None)
    manifest['dataset_hash']=packet_digest(manifest)
    write_manifest(Path(output_dir)/'manifest.json',manifest)
    write_json(Path(output_dir)/'packet.json',{'version':'verified_input_reuse_v1','state':'verified',
        'receipt':plan|{'dataset_hash':manifest['dataset_hash'],'rounds_sha256':manifest['rounds_sha256']}})


def inspect(input_dir,output_dir):
    from peritus.research.jobs import read_json,verify_input
    from peritus.research.spec import ReplaySpec,StudySpec,EdgeScreenSpec
    from peritus.research.revalidation_spec import RevalidationSpec
    original=Path(input_dir)
    configuration=read_json(original/'spec.json')
    model=(RevalidationSpec if configuration.get('version')=='fixed_library_revalidation_v1' else
        {'portfolio_replay':ReplaySpec,'replay_study':StudySpec,'factor_screen':EdgeScreenSpec}[configuration['kind']])
    spec=model.model_validate(configuration)
    manifest,metadata=verify_input(original,{'source_hash':checksum(original/'source.tar.gz')},spec,None,None)
    # sources are already part of the checked dataset identity. Report/gate
    # validation uses acceptance and identities, not a second copy of proofs.
    # The fixed-rule historical reader recomputes its shared-input hash from
    # every proof. Preserve that original reader contract and full manifest.
    if not isinstance(spec,RevalidationSpec):manifest.pop('sources',None)
    write_json(Path(output_dir)/'packet.json',{'version':'verified_job_packet_v1',
        'manifest':manifest,'metadata':metadata,'configuration':configuration})


if __name__=='__main__':
    try:
        if (Path(sys.argv[1])/'reuse.json').is_file():reuse(sys.argv[1],sys.argv[2])
        else:inspect(sys.argv[1],sys.argv[2])
    except (ValueError,KeyError):
        write_json(Path(sys.argv[2])/'packet.json',{'version':'verified_job_packet_v1','state':'invalid_evidence'})
