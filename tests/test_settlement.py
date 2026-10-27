"""Synthesized chain/account responses, never observed financial acceptance."""
from copy import deepcopy
from datetime import datetime,timezone
import hashlib

from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022
from peritus.execution import wallet_receipt
from peritus.execution.settlement import effects
from test_wallet_ledger import packet,WALLET,MINT,BLOCK


def test_version_two_fee_only_failure_does_not_require_an_unavailable_inner_trace_and_v1_stays_exact():
    raw=packet(wallet_before=893,wallet_after=888,units_before=50,units_after=50,rent_before=2,rent_after=2,failed=True)
    raw['meta']['innerInstructions']=None
    old=wallet_receipt.normalize(raw)
    new=wallet_receipt.normalize(raw,contract='actual_wallet_receipt_v2')
    assert old['issues']==['inner_instruction_trace_unavailable']
    assert not new['issues'] and new['failed'] and new['fee_lamports']=='5'
    assert old['raw_result_hash']==new['raw_result_hash']


def test_actual_native_trade_and_rent_are_separate_from_token_account_funding():
    receipt=wallet_receipt.normalize(packet())
    result=effects({'wallet':WALLET,'mint':MINT,'side':'buy'},receipt,BLOCK,datetime.now(timezone.utc).isoformat())
    assert result['inputUnits']=='100' and result['outputUnits']=='50'
    assert result['networkLamports']=='5' and result['rentLamports']=='2' and result['tipLamports']=='0'


class ChainFixture:
    """A fresh independent mock node packet stream; no production fill helper.

    Amounts are controlled from existing synthetic diagnostics solely to exercise
    the adapter. The runtime fetches/parses them independently over mock RPC.
    """
    def __init__(self,final,signed,proof,*,failed=False,confirmed=False,network_fee=None,unlanded=False,landing_slot=None,height=None):
        from test_signer_admission import fixture_landing
        from peritus.execution.wallet_receipt import normalize
        self.raw=fixture_landing(final,signed['wire']);self.raw['blockTime']=int(datetime.now(timezone.utc).timestamp())
        if landing_slot is not None:self.raw['slot']=landing_slot
        self.bank_time=self.raw['blockTime']
        self.signature=normalize(self.raw)['signature'];self.slot=self.raw['slot'];self.confirmed=confirmed
        self.bank_base=self.slot+9;self.height=height
        self.block=str(Pubkey.from_bytes(bytes([10])*32));self.prior=str(Pubkey.from_bytes(bytes([11])*32))
        self.custom_slots=landing_slot is not None
        if self.custom_slots:self.block=self.block_at(self.slot);self.prior=self.block_at(self.slot-1)
        self.failed=failed;self.calls=[];self.counts={TOKEN:0,TOKEN_2022:0};self.orphaned=False
        self.bank=dict(zip(proof['core']['keys'],deepcopy(proof['core']['response']['value']),strict=True))
        if unlanded:pass
        elif failed:
            meta=self.raw['meta'];meta['err']={'InstructionError':[2,{'Custom':1}]}
            meta['postBalances']=meta['preBalances'].copy();meta['postBalances'][0]-=meta['fee']
            meta['postTokenBalances']=deepcopy(meta['preTokenBalances']);meta['innerInstructions']=None
            self.bank[proof['wallet']]['lamports']-=meta['fee']
        else:
            post=dict(zip(final['prepared'].observation_addresses,final['diagnostic']['result']['post_accounts'],strict=True))
            self.bank.update({key:deepcopy(post[key]) for key in self.bank if key in post})
            if network_fee is not None:
                extra=network_fee-self.raw['meta']['fee'];self.raw['meta']['fee']=network_fee
                self.raw['meta']['postBalances'][0]-=extra;self.bank[proof['wallet']]['lamports']-=extra
        self.owned={key:self.bank[key] for key in proof['history'] if key!=proof['wallet']}

    @staticmethod
    def block_at(slot):return str(Pubkey.from_bytes(hashlib.sha256(('chain-fixture-block:'+str(slot)).encode()).digest()))

    def response(self,method,params):
        self.calls.append(method)
        if method=='getGenesisHash':
            from peritus.execution.accounts import GENESIS
            return GENESIS
        if method=='getSignatureStatuses':
            assert params==[[self.signature],{'searchTransactionHistory':True}]
            value=None if self.orphaned else {'slot':self.slot,'confirmationStatus':'confirmed' if self.confirmed else 'finalized',
                'confirmations':1 if self.confirmed else None,'err':self.raw['meta']['err']}
            return {'context':{'slot':self.bank_base},'value':[value]}
        if method=='getTransaction':
            assert params[0]==self.signature and params[1]['encoding']=='base64'
            return deepcopy(self.raw)
        if method=='getBlock':
            slot=params[0]
            result={'blockhash':self.prior if slot!=self.slot or self.orphaned else self.block,
                'previousBlockhash':self.block if slot!=self.slot else self.prior,'parentSlot':slot-1,
                'blockTime':self.raw['blockTime'] if slot==self.slot else self.bank_time,'signatures':[] if self.orphaned else [self.signature]}
            if self.custom_slots:
                offset=10**9 if self.orphaned else 0
                result.update(blockhash=self.block_at(slot+offset),previousBlockhash=self.block_at(slot-1+offset))
            if self.height is not None:result['blockHeight']=self.height+slot-self.slot
            return result
        if method=='getTokenAccountsByOwner':
            program=params[1]['programId'];self.counts[program]+=1
            turn=(self.counts[program]-1)//2
            return {'context':{'slot':self.bank_base-1+2*turn+(0 if self.counts[program]%2 else 2)},'value':[
                {'pubkey':key,'account':deepcopy(value)} for key,value in self.owned.items() if value['owner']==program]}
        if method=='getMultipleAccounts':
            slot=self.bank_base+2*((max(self.counts.values())-1)//2)
            return {'context':{'slot':slot},'value':[deepcopy(self.bank[key]) for key in params[0]]}
        if method=='getSignaturesForAddress':
            if params[1].get('before'):return []
            return [{'signature':self.signature,'slot':self.slot,'err':self.raw['meta']['err'],
                'confirmationStatus':'finalized','blockTime':self.raw['blockTime'],'memo':None}]
        raise AssertionError(method)


class ExpiryFixture(ChainFixture):
    """Explicitly absent signature and unchanged bank, never simulation-as-fill."""
    def __init__(self,final,signed,proof,mode):
        super().__init__(final,signed,proof,unlanded=True)
        self.last_valid=final['prepared'].last_valid_block_height;self.mode=mode
        self.bank_base=max(1010,self.last_valid+20)
        self.expiring=False;self.provisional=False;self.status_checks=0;self.transaction_checks=0;self.height_checks=0

    def response(self,method,params):
        if self.provisional:return super().response(method,params)
        if method=='getBlockHeight':
            self.calls.append(method)
            if self.mode=='expiry_replacement' and params[0]['commitment']=='confirmed':return self.last_valid+11
            self.height_checks+=1
            assert params[0]['commitment']=='finalized' and 'minContextSlot' in params[0]
            if self.height_checks>1 and self.mode=='expiry_impossible_bank_height':return self.bank_base+5
            if self.height_checks>1 and self.mode=='expiry_impossible_context_height':return self.bank_base+200
            return self.last_valid if self.mode=='expiry_height' else self.last_valid+10
        if method=='getSignatureStatuses':
            self.status_checks+=1
            result=super().response(method,params)
            result['context']['slot']=1 if self.mode=='expiry_lagging_status' and self.status_checks>1 else self.bank_base+100
            if self.mode!='expiry_signature' and not (self.mode=='expiry_late_signature' and self.status_checks>1):result['value']=[None]
            return result
        if method=='getTransaction':
            self.calls.append(method);self.transaction_checks+=1
            if self.mode=='expiry_transaction' or (self.mode=='expiry_late_transaction' and self.transaction_checks>1):return deepcopy(self.raw)
            if self.mode=='expiry_history' and max(self.counts.values())>0:return deepcopy(self.raw)
            return None
        if method=='getSignaturesForAddress' and self.mode!='expiry_history':
            self.calls.append(method);return []
        result=super().response(method,params)
        if method=='getBlock':
            result['blockHeight']=self.last_valid if self.mode=='expiry_bank_height' else self.last_valid+10
            if self.mode=='expiry_impossible_bank_height':result['blockHeight']=self.bank_base+1
            if self.mode=='expiry_bank_height_missing':result.pop('blockHeight')
        if method=='getMultipleAccounts' and self.mode=='expiry_source_failed':result['value']=[None]*len(params[0])
        return result
