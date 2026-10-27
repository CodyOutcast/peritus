"""Normalize pinned RPC instruction representations and same-execution balances.

Parsed RPC instructions expose semantics, not the original complete wire/account
list. Reconstructed canonical bytes are explicitly distinguished from raw bytes.
Nothing in this module grants instruction, effect, fill or signing authority.
"""
import base64

from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from peritus.data.solana import TOKEN,TOKEN_2022,b58decode
from peritus.execution import accounts
from peritus.execution.instructions import SYSTEM,ASSOCIATED

U64=2**64-1


class EvidenceError(ValueError):
    pass


def fields(value,required,optional=()):
    if not isinstance(value,dict) or not set(required)<=set(value)<=set(required)|set(optional):
        raise EvidenceError('unreviewed_rpc_fields')


def key(value):return accounts.public_key(value)
def key_bytes(value):return bytes(Pubkey.from_string(key(value)))
def uint(value,size):return accounts.integer(value,0,2**(8*size)-1).to_bytes(size,'little')


def raw_amount(value):
    if (not isinstance(value,str) or not value.isascii() or not value.isdecimal()
        or len(value)>20 or str(int(value))!=value or int(value)>U64):
        raise EvidenceError('invalid_rpc_raw_amount')
    return value


def token_amount(value):
    fields(value,('amount','decimals'),('uiAmount','uiAmountString'))
    return {'amount':raw_amount(value['amount']),'decimals':accounts.integer(value['decimals'],0,255)}


def parsed_semantics(program,value):
    """Canonical semantic encoding only; never assert original raw bytes."""
    fields(value,('type','info'));kind=value['type'];info=value['info']
    if not isinstance(kind,str) or not isinstance(info,dict):raise EvidenceError('invalid_rpc_parsed_instruction')
    if program==SYSTEM:
        definitions={
            'createAccount':(('source','newAccount','lamports','space','owner'),('source','newAccount'),0),
            'assign':(('account','owner'),('account',),1),
            'transfer':(('source','destination','lamports'),('source','destination'),2),
            'createAccountWithSeed':(('source','newAccount','base','seed','lamports','space','owner'),('source','newAccount'),3),
            'allocate':(('account','space'),('account',),8)}
        if kind not in definitions:raise EvidenceError('unreviewed_rpc_system_operation')
        required,metas,tag=definitions[kind];fields(info,required);addresses=[key(info[name]) for name in metas]
        raw=uint(tag,4)
        if tag==3:
            seed=info['seed']
            if not isinstance(seed,str) or len(seed.encode())>32:raise EvidenceError('invalid_rpc_seed')
            seed=seed.encode();raw+=key_bytes(info['base'])+uint(len(seed),8)+seed
            if info['base']!=info['source']:addresses.append(key(info['base']))
        if tag in (0,2,3):raw+=uint(info['lamports'],8)
        if tag in (0,3,8):raw+=uint(info['space'],8)
        if tag in (0,1,3):raw+=key_bytes(info['owner'])
    elif program in (TOKEN,TOKEN_2022):
        definitions={
            'initializeAccount':(('account','mint','owner','rentSysvar'),('account','mint','owner','rentSysvar'),1),
            'transfer':(('source','destination','authority','amount'),('source','destination','authority'),3),
            'closeAccount':(('account','destination','owner'),('account','destination','owner'),9),
            'transferChecked':(('source','mint','destination','authority','tokenAmount'),('source','mint','destination','authority'),12),
            'initializeAccount2':(('account','mint','owner','rentSysvar'),('account','mint','rentSysvar'),16),
            'syncNative':(('account',),('account',),17),
            'initializeAccount3':(('account','mint','owner'),('account','mint'),18),
            'getAccountDataSize':(('mint',),('mint',),21),
            'initializeImmutableOwner':(('account',),('account',),22)}
        if kind not in definitions:raise EvidenceError('unreviewed_rpc_token_operation')
        required,metas,tag=definitions[kind]
        fields(info,required,('extensionTypes',) if tag==21 else ())
        addresses=[key(info[name]) for name in metas];raw=uint(tag,1)
        if tag==3:raw+=uint(int(raw_amount(info['amount'])),8)
        if tag==12:
            amount=token_amount(info['tokenAmount']);raw+=uint(int(amount['amount']),8)+uint(amount['decimals'],1)
        if tag in (16,18):raw+=key_bytes(info['owner'])
        if tag==21:
            extensions=info.get('extensionTypes',[])
            if extensions not in ([],['immutableOwner']):raise EvidenceError('unreviewed_rpc_account_extension')
            if extensions:raw+=uint(7,2)
    elif program==ASSOCIATED:
        if kind not in ('create','createIdempotent'):raise EvidenceError('unreviewed_rpc_associated_operation')
        names=('source','account','wallet','mint','systemProgram','tokenProgram');fields(info,names)
        addresses=[key(info[name]) for name in names];raw=bytes([kind=='createIdempotent'])
    else:raise EvidenceError('unreviewed_rpc_parsed_program')
    return addresses,raw,kind


def instruction(value,resolved):
    if not isinstance(value,dict):raise EvidenceError('invalid_rpc_inner_instruction')
    indexes={meta['pubkey']:i for i,meta in enumerate(resolved)}
    if len(indexes)!=len(resolved):raise EvidenceError('ambiguous_rpc_account_resolution')
    parsed=None
    if 'programIdIndex' in value:
        fields(value,('programIdIndex','accounts','data','stackHeight'))
        program=accounts.integer(value['programIdIndex'],0,len(resolved)-1);metas=value['accounts']
        if not isinstance(metas,list) or len(metas)>64:raise EvidenceError('invalid_rpc_inner_accounts')
        for index in metas:accounts.integer(index,0,len(resolved)-1)
        metas=metas[:]
        encoding='compiled_wire'
    else:
        program_key=key(value['programId'])
        if program_key not in indexes:raise EvidenceError('foreign_rpc_program_address')
        program=indexes[program_key]
        if 'parsed' in value:
            fields(value,('program','programId','parsed','stackHeight'))
            expected={SYSTEM:'system',TOKEN:'spl-token',TOKEN_2022:'spl-token',ASSOCIATED:'spl-associated-token-account'}
            if expected.get(program_key)!=value['program']:raise EvidenceError('rpc_program_label_mismatch')
            addresses,raw,parsed=parsed_semantics(program_key,value['parsed']);encoding='parsed_semantics'
        else:
            fields(value,('programId','accounts','data','stackHeight'))
            addresses=value['accounts'];encoding='partially_decoded_wire'
        if not isinstance(addresses,list) or len(addresses)>64:raise EvidenceError('invalid_rpc_inner_accounts')
        if any(key(address) not in indexes for address in addresses):raise EvidenceError('foreign_rpc_account_address')
        metas=[indexes[address] for address in addresses]
    if encoding!='parsed_semantics':
        encoded=value['data']
        if not isinstance(encoded,str) or len(encoded)>22500:raise EvidenceError('invalid_rpc_inner_data')
        raw=b58decode(encoded)
        if len(raw)>16384:raise EvidenceError('rpc_inner_data_bound')
    return {'programIdIndex':program,'accounts':metas,'data_base64':base64.b64encode(raw).decode(),
        'stackHeight':accounts.integer(value['stackHeight'],2,8),'source_encoding':encoding,
        'original_wire_verified':encoding!='parsed_semantics','parsed_type':parsed}


def balances(value,candidate):
    """Preserve only raw values; missing metadata never becomes zero proof."""
    names=('fee','preBalances','postBalances','preTokenBalances','postTokenBalances','loadedAddresses')
    present=[name for name in names if value.get(name) is not None];missing=[name for name in names if name not in present]
    count=len(candidate.resolved_accounts);result={}
    fee=value.get('fee');result['fee_lamports']=str(accounts.integer(fee)) if fee is not None else None
    for source,target in (('preBalances','pre_lamports'),('postBalances','post_lamports')):
        rows=value.get(source)
        if rows is not None:
            if not isinstance(rows,list) or len(rows)!=count:raise EvidenceError('rpc_native_balance_arity')
            rows=[str(accounts.integer(amount)) for amount in rows]
        result[target]=rows
    for source,target in (('preTokenBalances','pre_tokens'),('postTokenBalances','post_tokens')):
        rows=value.get(source);normalized=None
        if rows is not None:
            if not isinstance(rows,list) or len(rows)>count:raise EvidenceError('rpc_token_balance_arity')
            normalized=[];seen=set()
            for row in rows:
                fields(row,('accountIndex','mint','uiTokenAmount'),('owner','programId'))
                index=accounts.integer(row['accountIndex'],0,count-1)
                if index in seen:raise EvidenceError('duplicate_rpc_token_balance')
                seen.add(index);owner=row.get('owner');program=row.get('programId')
                if owner is not None:owner=key(owner)
                else:missing.append(source+'.owner')
                if program is not None:
                    program=key(program)
                    if program not in (TOKEN,TOKEN_2022):raise EvidenceError('foreign_rpc_token_balance_program')
                else:missing.append(source+'.programId')
                normalized.append({'account_index':index,'mint':key(row['mint']),'owner':owner,'program':program,
                    **token_amount(row['uiTokenAmount'])})
            normalized.sort(key=lambda row:row['account_index'])
        result[target]=normalized
    loaded=value.get('loadedAddresses')
    if loaded is not None:
        fields(loaded,('writable','readonly'))
        message=VersionedTransaction.from_bytes(base64.b64decode(candidate.transaction_base64)).message
        static=len(message.account_keys);writes=sum(len(table.writable_indexes) for table in getattr(message,'address_table_lookups',[]))
        expected={'writable':[meta['pubkey'] for meta in candidate.resolved_accounts[static:static+writes]],
            'readonly':[meta['pubkey'] for meta in candidate.resolved_accounts[static+writes:]]}
        if loaded!=expected:raise EvidenceError('rpc_loaded_address_mismatch')
        loaded={name:addresses[:] for name,addresses in loaded.items()}
    result['loaded_addresses']=loaded
    return {'version':'same_execution_balances_v1','state':'unavailable' if not present else 'partial' if missing else 'complete',
        'missing':sorted(set(missing)),**result}


def check_post_accounts(metadata,observed,candidate):
    """Cross-check provided post facts; never infer failed-node zero balances."""
    indices={meta['pubkey']:i for i,meta in enumerate(candidate.resolved_accounts)}
    post={key:value for key,value in zip(candidate.observation_addresses,observed,strict=True)}
    native=metadata['post_lamports']
    if native is not None:
        for address,value in post.items():
            if int(native[indices[address]])!=(value['lamports'] if value else 0):raise EvidenceError('rpc_post_native_mismatch')
    for token in metadata['post_tokens'] or []:
        address=candidate.resolved_accounts[token['account_index']]['pubkey']
        if address not in post:continue
        value=post[address]
        if value is None or value['executable'] or value['owner'] not in (TOKEN,TOKEN_2022):raise EvidenceError('rpc_post_token_account_missing')
        raw=accounts.data(value)
        if (len(raw)<165 or raw[108] not in (1,2) or (len(raw)>165 and (value['owner']!=TOKEN_2022 or raw[165]!=2))):
            raise EvidenceError('rpc_post_token_layout')
        if (str(Pubkey.from_bytes(raw[:32]))!=token['mint'] or str(int.from_bytes(raw[64:72],'little'))!=token['amount']
            or (token['owner'] is not None and str(Pubkey.from_bytes(raw[32:64]))!=token['owner'])
            or (token['program'] is not None and value['owner']!=token['program'])):
            raise EvidenceError('rpc_post_token_metadata_mismatch')
        mint=post.get(token['mint'])
        if mint is not None:
            mint_raw=accounts.data(mint)
            if mint['owner']!=value['owner'] or len(mint_raw)<82 or mint_raw[44]!=token['decimals']:
                raise EvidenceError('rpc_post_token_decimals_mismatch')
