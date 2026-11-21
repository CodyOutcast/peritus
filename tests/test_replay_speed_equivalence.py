"""Cached immutable references preserve every scientific/book event exactly."""
import copy
import json
import os
from pathlib import Path

import pytest

from peritus.engine import replay,screen
from peritus.research import jobs,run
from peritus.research.evaluate import file_map
from peritus.research.files import canonical,checksum,write_json
from peritus.research.spec import ReplaySpec
from test_replay import rounds,specification,bundle

FEATURES=['momentum','residual_momentum','price_reversal','steady_return_fraction',
    'low_volatility','downside_resilience','trend_acceleration','price_path_efficiency',
    'range_position','physical_depth_growth','rank_blend']


def config(feature,currency):
    values=specification(feature='momentum' if feature=='rank_blend' else feature).model_dump()
    values['feature']=feature
    if feature=='rank_blend':
        values['components']=[{'feature':'physical_depth_growth','weight':1},{'feature':'price_reversal','weight':1}]
    if currency=='SOL':
        current=json.loads(Path('config/research/momentum_replay.json').read_text())
        values={**current,**{k:values[k] for k in ('feature','minimum_names','lookback_minutes','warmup_minutes','minimum_age_minutes','horizon_minutes','minimum_round_trips')}}
        if feature=='rank_blend':values['components']=[{'feature':'physical_depth_growth','weight':1},{'feature':'price_reversal','weight':1}]
    return ReplaySpec.model_validate(values)


@pytest.mark.parametrize('feature',FEATURES)
@pytest.mark.parametrize('currency',['SOL','USDC'])
def test_complete_replay_and_all_events_are_exactly_equal_to_uncached_history(monkeypatch,feature,currency):
    rows=rounds();spec=config(feature,currency)
    events=[];cached=replay.evaluate(rows,spec,events.append)
    original=screen.index_round
    monkeypatch.setattr(replay,'index_round',lambda row,**kwargs:original(row))
    expected=[];uncached=replay.evaluate(rows,spec,expected.append)
    assert canonical(cached)==canonical(uncached)
    assert canonical(events)==canonical(expected)


@pytest.mark.parametrize('change',['missing','zero_depth','nan','unreviewed','uncaptured_bad_price','marks','gap','policy'])
def test_invalid_or_discontinuous_history_keeps_original_exclusions_and_event_order(monkeypatch,change):
    rows=rounds()
    if change=='gap':rows.pop(12)
    elif change=='marks':rows[12]['marks']={'state':'unavailable'}
    elif change=='policy':rows[12]['policy_version']='labelled-changed-policy'
    elif change=='missing':rows[12]['observations'].pop()
    else:
        point=rows[12]['observations'][-1]
        point.update({'zero_depth':{'quote_reserve':'0'},'nan':{'spot_quote':'NaN'},
            'unreviewed':{'controls_reviewed':False},'uncaptured_bad_price':{'selected':False,'spot_quote':'invalid'}}[change])
    events=[];result=replay.evaluate(rows,specification(),events.append)
    original=screen.index_round;monkeypatch.setattr(replay,'index_round',lambda row,**kwargs:original(row))
    expected=[];baseline=replay.evaluate(rows,specification(),expected.append)
    assert canonical(result)==canonical(baseline) and canonical(events)==canonical(expected)


def test_reindexing_modified_frame_never_retains_a_previous_reference_cache():
    row=screen.index_round(rounds()[0],signal_currency='SOL')
    row['observations'][0]['spot_quote']='invalid'
    rebuilt=screen.index_round(row,signal_currency='SOL')
    assert '_signal_references' not in rebuilt
    with pytest.raises(ValueError):screen.signal_reference(rebuilt,'m00','SOL')


def packet(tmp_path):
    source=tmp_path/'input';spec,manifest=bundle(source)
    (source/'source.tar.gz').write_bytes(b'Labelled non-executable source-archive fixture')
    source_hash=checksum(source/'source.tar.gz');manifest['source_hash']=source_hash
    manifest.pop('dataset_hash');manifest['dataset_hash']=jobs.digest(manifest)
    (source/'manifest.json').unlink();write_json(source/'manifest.json',manifest)
    return source,spec,manifest,source_hash


@pytest.mark.parametrize('filename',run.INPUTS)
def test_each_original_input_still_requires_its_full_expected_hash(tmp_path,filename):
    source,spec,manifest,source_hash=packet(tmp_path);expected=file_map(source,run.INPUTS)
    assert jobs.verify_input(source,{'source_hash':source_hash},spec,expected,manifest['dataset_hash'])[1]==expected
    with (source/filename).open('ab') as f:f.write(b' ')
    with pytest.raises((ValueError,KeyError)):
        jobs.verify_input(source,{'source_hash':source_hash},spec,expected,manifest['dataset_hash'])


def test_packet_change_after_hashing_is_rejected_even_if_size_and_mtime_are_restored(tmp_path,monkeypatch):
    source,spec,manifest,source_hash=packet(tmp_path);original=jobs.read_json;changed=False
    def read(file,*args):
        nonlocal changed
        result=original(file,*args)
        if file.name=='manifest.json' and not changed:
            changed=True;target=source/'rounds.jsonl.gz';before=target.stat();raw=target.read_bytes()
            target.write_bytes(bytes([raw[0]^1])+raw[1:]);os.utime(target,ns=(before.st_atime_ns,before.st_mtime_ns))
        return result
    monkeypatch.setattr(jobs,'read_json',read)
    with pytest.raises(ValueError,match='changed during verification'):
        jobs.verify_input(source,{'source_hash':source_hash},spec,None,None)


@pytest.mark.parametrize('filename',run.INPUTS)
def test_missing_packet_file_keeps_the_original_invalid_evidence_disposition(tmp_path,filename):
    source,spec,manifest,source_hash=packet(tmp_path)
    (source/filename).unlink()
    with pytest.raises(ValueError):jobs.verify_input(source,{'source_hash':source_hash},spec,None,None)


@pytest.mark.parametrize('raw',[
    b'{"a":[0,1,-1,9007199254740993,18446744073709551615]}',
    b'{"a":[18446744073709551616,-18446744073709551617]}',
    b'{"a":[0.100000000000000005,-0.0,1e-200,2.2250738585072014e-308]}',
    b'{"a":NaN,"b":Infinity,"c":-Infinity}',
    b'{"a":"\\ud800","b":"\\u00e9"}',
    b'{"a":1,"a":2,"b":[true,null,false]}',
])
def test_accelerated_decoder_preserves_standard_numeric_and_legacy_value_semantics(raw):
    from peritus.engine.frames import decode_frame
    # dumps allows nonfinites only in this deliberately labelled parser fixture.
    assert json.dumps(decode_frame(raw),sort_keys=True)==json.dumps(json.loads(raw.decode('utf-8')),sort_keys=True)


def test_buffered_reader_preserves_blank_unicode_and_universal_newlines(tmp_path):
    import gzip
    from peritus.engine.frames import read_frames
    p=tmp_path/'rows.gz'
    with gzip.open(p,'wb') as f:f.write(b'{"x":1}\r{"x":2}\r\n\n'+ '\u2003\n'.encode()+b'{"x":3}\n')
    assert list(read_frames(p))==[{'x':1},{'x':2},{'x':3}]
