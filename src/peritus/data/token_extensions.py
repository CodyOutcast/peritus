"""Bounded, fail-closed token semantics review of captured account bytes.

Only metadata-only mint extensions and immutable vault ownership are supported.
This is a technical compatibility check, never a trading/rug-risk endorsement.
See config/token_extensions_review.json for pinned official layout sources.
"""
import hashlib

from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022,DecodeError,account_bytes,token_mint

NAMES={1:'TransferFeeConfig',2:'TransferFeeAmount',3:'MintCloseAuthority',
    4:'ConfidentialTransferMint',5:'ConfidentialTransferAccount',6:'DefaultAccountState',
    7:'ImmutableOwner',8:'MemoTransfer',9:'NonTransferable',10:'InterestBearingConfig',
    11:'CpiGuard',12:'PermanentDelegate',13:'NonTransferableAccount',14:'TransferHook',
    15:'TransferHookAccount',16:'ConfidentialTransferFeeConfig',17:'ConfidentialTransferFeeAmount',
    18:'MetadataPointer',19:'TokenMetadata',20:'GroupPointer',21:'TokenGroup',
    22:'GroupMemberPointer',23:'TokenGroupMember',24:'ConfidentialMintBurn',
    25:'ScaledUiAmount',26:'Pausable',27:'PausableAccount',28:'PermissionedBurn'}


def extensions(data,program,kind):
    """Check account type, padding and the complete u16-type/u16-length TLV."""
    base=82 if kind=='mint' else 165
    if program not in (TOKEN,TOKEN_2022) or len(data)<base:raise DecodeError('invalid_token_layout')
    if len(data)==base:return []
    if program!=TOKEN_2022 or len(data)<166 or len(data)==355:raise DecodeError('invalid_token_layout')
    if kind=='mint' and any(data[82:165]):raise DecodeError('invalid_mint_padding')
    if data[165]!=(1 if kind=='mint' else 2):raise DecodeError('wrong_token_account_type')
    offset=166;seen=set();result=[]
    while offset<len(data):
        # Allocated but uninitialized tail is padding, never another extension.
        if int.from_bytes(data[offset:offset+2],'little')==0:
            if any(data[offset:]):raise DecodeError('invalid_extension_padding')
            break
        if offset+4>len(data):raise DecodeError('truncated_extension_header')
        tag=int.from_bytes(data[offset:offset+2],'little')
        size=int.from_bytes(data[offset+2:offset+4],'little');offset+=4
        if tag==0 or tag in seen:raise DecodeError('invalid_or_duplicate_extension')
        if offset+size>len(data):raise DecodeError('truncated_extension_value')
        seen.add(tag);result.append((tag,data[offset:offset+size]));offset+=size
    return result


def metadata(value,mint):
    if len(value)<80 or str(Pubkey.from_bytes(value[32:64]))!=mint:
        raise DecodeError('invalid_metadata_mint')
    offset=64
    def string():
        nonlocal offset
        if offset+4>len(value):raise DecodeError('truncated_metadata')
        size=int.from_bytes(value[offset:offset+4],'little');offset+=4
        if offset+size>len(value):raise DecodeError('truncated_metadata')
        value[offset:offset+size].decode('utf-8');offset+=size
    for _ in range(3):string()
    if offset+4>len(value):raise DecodeError('truncated_metadata')
    count=int.from_bytes(value[offset:offset+4],'little');offset+=4
    if count>(len(value)-offset)//8:raise DecodeError('invalid_metadata_pairs')
    for _ in range(count):string();string()
    if offset!=len(value):raise DecodeError('unexpected_metadata_tail')


def review_account(account,kind,mint=None):
    result={'supported':False,'extensions':[],'reasons':[]}
    try:
        data=account_bytes(account);program=account['owner']
        items=extensions(data,program,kind)
        result['account_sha256']=hashlib.sha256(data).hexdigest()
        result['program']=program
        for tag,value in items:
            result['extensions'].append({'type':tag,'name':NAMES.get(tag,'Unknown'),'length':len(value)})
            if kind=='mint' and tag==18:
                if len(value)!=64:raise DecodeError('invalid_metadata_pointer')
            elif kind=='mint' and tag==19:metadata(value,mint)
            elif kind=='vault' and tag==7:
                if value:raise DecodeError('invalid_immutable_owner')
            else:result['reasons'].append('unsupported_extension_'+str(tag))
        if kind=='mint':
            controls=token_mint(account)
            if controls['mint_authority'] is not None:result['reasons'].append('mint_authority_present')
            if controls['freeze_authority'] is not None:result['reasons'].append('freeze_authority_present')
        else:
            if data[108]!=1:result['reasons'].append('vault_not_initialized_unfrozen')
            delegate=int.from_bytes(data[72:76],'little')
            close=int.from_bytes(data[129:133],'little')
            if delegate not in (0,1) or close not in (0,1):raise DecodeError('invalid_vault_authority_option')
            if delegate or int.from_bytes(data[121:129],'little'):result['reasons'].append('vault_delegate_present')
            if close and data[133:165]!=data[32:64]:result['reasons'].append('external_vault_close_authority')
        result['supported']=not result['reasons']
    except (DecodeError,ValueError,KeyError,TypeError,IndexError):
        # No arbitrary metadata text or account content enters diagnostics.
        result['reasons'].append('malformed_or_missing_account')
    return result


def review_pool(accounts,mint,base_vault,quote_vault):
    review={'mint':review_account(accounts.get(mint),'mint',mint),
            'base_vault':review_account(accounts.get(base_vault),'vault'),
            'quote_vault':review_account(accounts.get(quote_vault),'vault')}
    if review['mint'].get('program')!=review['base_vault'].get('program'):
        review['base_vault']['supported']=False
        review['base_vault']['reasons'].append('mint_vault_program_mismatch')
    review['supported']=all(review[key]['supported'] for key in ('mint','base_vault','quote_vault'))
    return review
