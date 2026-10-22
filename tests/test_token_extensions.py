import base64
import copy
import json
from pathlib import Path

import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022,DecodeError
from peritus.data.token_extensions import extensions,review_account,review_pool

MINT=str(Pubkey.from_bytes(bytes([11])*32))
POOL=bytes([12])*32


def tlv(tag,value):return tag.to_bytes(2,'little')+len(value).to_bytes(2,'little')+value


def mint_data():
    data=bytearray(82);data[44]=6;data[45]=1
    return bytes(data)


def vault_data():
    data=bytearray(165);data[:32]=bytes(Pubkey.from_string(MINT));data[32:64]=POOL;data[108]=1
    return bytes(data)


def account(data,program=TOKEN_2022):
    return {'owner':program,'executable':False,'data':[base64.b64encode(data).decode(),'base64']}


def string(value):
    data=value.encode();return len(data).to_bytes(4,'little')+data


def metadata():
    return bytes(32)+bytes(Pubkey.from_string(MINT))+string('fixture')+string('T')+string('https://never-fetch.invalid')+bytes(4)


def extended_mint(*items):return mint_data()+bytes(83)+b'\x01'+b''.join(items)


def test_metadata_only_mint_and_immutable_vault_are_supported_without_fetching_uri():
    data=extended_mint(tlv(18,bytes(32)+bytes(Pubkey.from_string(MINT))),tlv(19,metadata()))
    mint=review_account(account(data),'mint',MINT)
    assert mint['supported'] and [e['name'] for e in mint['extensions']]==['MetadataPointer','TokenMetadata']
    assert 'never-fetch' not in json.dumps(mint)
    assert review_account(account(vault_data()+b'\x02'+tlv(7,b'')),'vault')['supported']
    assert review_account(account(mint_data(),TOKEN),'mint',MINT)['supported']
    assert review_account(account(vault_data(),TOKEN),'vault')['supported']


@pytest.mark.parametrize('tag',[1,3,6,9,10,12,14,25,26,999])
def test_transfer_or_unknown_extensions_never_inherit_metadata_approval(tag):
    result=review_account(account(extended_mint(tlv(18,bytes(64)),tlv(tag,bytes(16)))),'mint',MINT)
    assert not result['supported'] and 'unsupported_extension_'+str(tag) in result['reasons']


@pytest.mark.parametrize('data',[
    mint_data()+bytes(82)+b'\x01'+tlv(18,bytes(64)), # wrong padding/type position
    mint_data()+bytes(83)+b'\x02'+tlv(18,bytes(64)),
    extended_mint(tlv(18,bytes(64)),tlv(18,bytes(64))),
    extended_mint(tlv(18,bytes(63))),
    extended_mint(tlv(19,metadata()[:-1])),
    extended_mint(tlv(19,bytes(80))), # metadata belongs to a different mint
    extended_mint(b'\xff\x00\xff\xff'),
    extended_mint(tlv(18,bytes(64))+b'\x00\x00\x01'),
])
def test_malformed_extensions_fail_closed(data):
    result=review_account(account(data),'mint',MINT)
    assert not result['supported'] and 'malformed_or_missing_account' in result['reasons']


def test_vault_controls_and_mint_authorities_are_checked_in_addition_to_tlv():
    for offset,value in [(108,b'\x02'),(72,b'\x01\0\0\0'),(121,b'\x01')]:
        data=bytearray(vault_data());data[offset:offset+len(value)]=value
        assert not review_account(account(bytes(data)),'vault')['supported']
    data=bytearray(mint_data());data[:4]=b'\x01\0\0\0';data[4:36]=POOL
    assert review_account(account(bytes(data)),'mint',MINT)['reasons']==['mint_authority_present']
    data=bytearray(vault_data());data[129:133]=b'\x01\0\0\0';data[133:165]=bytes(32)
    assert not review_account(account(bytes(data)),'vault')['supported']
    assert not review_account(account(extended_mint(tlv(18,bytes(64))),TOKEN),'mint',MINT)['supported']


def test_mint_vault_program_mismatch_and_real_account_bytes_are_reviewed():
    accounts={MINT:account(mint_data()),'base':account(vault_data(),TOKEN),'quote':account(vault_data(),TOKEN)}
    result=review_pool(accounts,MINT,'base','quote')
    assert not result['supported'] and 'mint_vault_program_mismatch' in result['base_vault']['reasons']
    fixture=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    accounts={key:value for batch in fixture['batches'] for key,value in zip(batch['keys'],batch['response']['value'],strict=True)}
    for market in fixture['markets']:
        if market['mint'] in accounts:
            review=review_account(accounts[market['mint']],'mint',market['mint'])
            assert 'malformed_or_missing_account' not in review['reasons']
