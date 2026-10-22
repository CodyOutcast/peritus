"""Read-only decoding against reviewed official IDL subsets; no signing imports."""
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from solders.pubkey import Pubkey

PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
AMM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
TOKEN = 'TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA'
TOKEN_2022 = 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'
FEE_PROGRAM = 'pfeeUxB6jkeY1Hxd7CsFCAjcbHA9rWtchMGdZ6VojVZ'
GLOBAL_CONFIG = str(Pubkey.find_program_address([b'global_config'],Pubkey.from_string(AMM))[0])
FEE_CONFIG = str(Pubkey.find_program_address([b'fee_config',bytes(Pubkey.from_string(AMM))],Pubkey.from_string(FEE_PROGRAM))[0])
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(text: str) -> bytes:
    number = 0
    for character in text:
        number = number*58 + ALPHABET.index(character)
    return bytes(len(text)-len(text.lstrip("1")))+number.to_bytes((number.bit_length()+7)//8,"big")


class DecodeError(ValueError):
    pass


class Decoder:
    def __init__(self, config: Path):
        self.pump = json.loads((config/"idl/pump.json").read_text())
        self.amm = json.loads((config/"idl/pump_amm.json").read_text())
        if self.pump["address"]!=PUMP or self.amm["address"]!=AMM:
            raise DecodeError("Unexpected program identity")
        self.version = hashlib.sha256(json.dumps([self.pump,self.amm],sort_keys=True).encode()+Path(__file__).read_bytes()).hexdigest()

    def struct(self, schema, name, data: bytes, minimum_fields=None):
        fields = next(t["type"]["fields"] for t in schema["types"] if t["name"]==name)
        offset, result = 0, {}
        for index, field in enumerate(fields):
            kind = field["type"]
            if offset==len(data) and minimum_fields is not None and index>=minimum_fields:
                result[field["name"]] = False if kind=="bool" else 0
                continue
            if isinstance(kind,dict) or kind not in ("pubkey","bool","u8","u16","u32","u64","i64","i128","string"):
                raise DecodeError("Unsupported field schema")
            if kind=="string":
                if offset+4>len(data): raise DecodeError("Truncated string length")
                size=int.from_bytes(data[offset:offset+4],"little");offset+=4
                if size>256: raise DecodeError("Unexpected event string length")
            else:
                size={"pubkey":32,"bool":1,"u8":1,"u16":2,"u32":4,"u64":8,"i64":8,"i128":16}[kind]
            raw=data[offset:offset+size]
            if len(raw)!=size: raise DecodeError("Truncated program data")
            if kind=="pubkey": value=str(Pubkey.from_bytes(raw))
            elif kind=="string": value=raw.decode("utf-8")
            elif kind=="bool":
                if raw[0] not in (0,1): raise DecodeError("Invalid boolean")
                value=bool(raw[0])
            else: value=int.from_bytes(raw,"little",signed=kind.startswith("i"))
            result[field["name"]]=value
            offset+=size
        return result

    def events(self, transaction: dict, wanted=None) -> list[dict]:
        meta=transaction.get("meta") or {}
        if meta.get("err") is not None: return []
        stack, events = [], []
        schemas={PUMP:self.pump,AMM:self.amm}
        for log_index,line in enumerate(meta.get("logMessages") or []):
            invocation=re.fullmatch(r"Program (\w+) invoke \[(\d+)\]",line)
            if invocation:
                depth=int(invocation[2]);stack=stack[:depth-1]+[invocation[1]]
            elif re.fullmatch(r"Program \w+ (?:success|failed:.*)",line):
                if stack: stack.pop()
            elif line.startswith("Program data: ") and stack and stack[-1] in schemas:
                data=base64.b64decode(line[14:],validate=True)
                schema=schemas[stack[-1]]
                event=next((item for item in schema["events"] if bytes(item["discriminator"])==data[:8]),None)
                if event:
                    name=event["name"]
                    if wanted is not None and name not in wanted:continue
                    # Missing event fields are unknown evidence, not zero fees.
                    decoded=self.struct(schema,name,data[8:])
                    events.append({"program":stack[-1],"event":name,"ordinal":log_index,"values":decoded})
        return events

    def compiled_instructions(self, transaction):
        version=transaction.get('version','legacy')
        if version not in ('legacy',0,1) or isinstance(version,bool):raise DecodeError('Unsupported transaction version')
        message=transaction["transaction"]["message"]
        keys=message["accountKeys"][:]
        if not all(isinstance(key,str) for key in keys): raise DecodeError("Expected raw JSON account keys")
        loaded=(transaction.get("meta") or {}).get("loadedAddresses") or {}
        if version==1 and (loaded.get('writable') or loaded.get('readonly')):
            raise DecodeError('V1 transaction unexpectedly uses lookup-table addresses')
        keys+=loaded.get("writable",[])+loaded.get("readonly",[])
        instructions=list(message["instructions"])
        for group in (transaction.get("meta") or {}).get("innerInstructions") or []:
            instructions.extend(group["instructions"])
        return keys,instructions

    def migration_mints(self, transaction):
        keys,instructions=self.compiled_instructions(transaction)
        result=[]
        for ix in instructions:
            if keys[ix['programIdIndex']]!=PUMP:continue
            data=b58decode(ix['data'])
            method=next((m for m in self.pump['instructions'] if m['name'] in ('migrate','migrate_v2') and bytes(m['discriminator'])==data[:8]),None)
            if method:
                accounts=dict(zip(method['accounts'],[keys[i] for i in ix['accounts']]))
                mint=accounts.get('mint',accounts.get('base_mint'))
                if mint and mint not in result:result.append(mint)
        return result

    def migration_authority(self, account):
        data=account_bytes(account,PUMP)
        discriminator=next(a['discriminator'] for a in self.pump['accounts'] if a['name']=='Global')
        if data[:8]!=bytes(discriminator):raise DecodeError('Wrong global discriminator')
        fields=next(t['type']['fields'] for t in self.pump['types'] if t['name']=='Global')
        end=next(i for i,f in enumerate(fields) if f['name']=='withdraw_authority')+1
        schema={'types':[{'name':'Global','type':{'fields':fields[:end]}}]}
        return self.struct(schema,'Global',data[8:])['withdraw_authority']

    def creation_events(self, transaction):
        events=self.events(transaction,wanted={'CreatePoolEvent'})
        keys,_=self.compiled_instructions(transaction)
        event=next(e for e in self.amm['events'] if e['name']=='CreatePoolEvent')
        authority=str(Pubkey.find_program_address([b'__event_authority'],Pubkey.from_string(AMM))[0])
        # Anchor emit_cpi: successful self CPI, authenticated event-authority PDA,
        # event instruction tag, then the IDL event discriminator and payload.
        for group in transaction['meta'].get('innerInstructions') or []:
            for ix in group['instructions']:
                if keys[ix['programIdIndex']]!=AMM or not ix.get('accounts') or keys[ix['accounts'][0]]!=authority:continue
                data=b58decode(ix['data'])
                if data[:8]!=bytes.fromhex('e445a52e51cb9a1d') or data[8:16]!=bytes(event['discriminator']):continue
                events.append({'program':AMM,'event':'CreatePoolEvent','ordinal':group['index'],
                    'values':self.struct(self.amm,'CreatePoolEvent',data[16:])})
        return events

    def graduation(self, transaction, mint):
        if not transaction or not transaction.get("meta") or transaction["meta"].get("err") is not None:
            raise DecodeError("Missing or failed migration transaction")
        if transaction.get("blockTime") is None: raise DecodeError("Migration has no chain time")
        keys,instructions=self.compiled_instructions(transaction)
        migrate_methods=[item for item in self.pump["instructions"] if item["name"] in ("migrate","migrate_v2")]
        candidate=None
        for instruction in instructions:
            if keys[instruction["programIdIndex"]]!=PUMP: continue
            data=b58decode(instruction["data"])
            method=next((m for m in migrate_methods if bytes(m["discriminator"])==data[:8]),None)
            if not method: continue
            accounts=dict(zip(method["accounts"],[keys[index] for index in instruction["accounts"]]))
            if accounts.get("mint",accounts.get("base_mint"))==mint:
                candidate=accounts
                break
        if candidate is None: raise DecodeError("No matching Pump migration instruction")
        authority=str(Pubkey.find_program_address([b"pool-authority",bytes(Pubkey.from_string(mint))],Pubkey.from_string(PUMP))[0])
        for event in self.creation_events(transaction):
            if event["program"]!=AMM or event["event"]!="CreatePoolEvent": continue
            value=event["values"]
            if value["pool"]!=candidate.get("pool") or value["base_mint"]!=mint: continue
            if value["index"]!=0 or value["creator"]!=authority or value["quote_mint"] not in (SOL,USDC):
                raise DecodeError("Noncanonical or unsupported graduation pool")
            expected=str(Pubkey.find_program_address([b"pool",bytes(2),bytes(Pubkey.from_string(authority)),
                bytes(Pubkey.from_string(mint)),bytes(Pubkey.from_string(value["quote_mint"]))],Pubkey.from_string(AMM))[0])
            if expected!=value["pool"]: raise DecodeError("Canonical pool PDA mismatch")
            return {"mint":mint,"pool":expected,"quote_mint":value["quote_mint"],
                    "creator":value.get("coin_creator"),"slot":transaction["slot"],
                    "graduated_at":datetime.fromtimestamp(transaction["blockTime"],timezone.utc),
                    "decoder_version":self.version}
        raise DecodeError("Authenticated canonical pool creation event is missing")

    def pool(self, data: bytes):
        discriminator=next(item["discriminator"] for item in self.amm["accounts"] if item["name"]=="Pool")
        if data[:8]!=bytes(discriminator): raise DecodeError("Wrong pool account discriminator")
        return self.struct(self.amm,"Pool",data[8:],minimum_fields=11)


def account_bytes(account, owner=None):
    if not account or account.get('executable') or (owner and account.get('owner')!=owner):
        raise DecodeError('Missing or unexpected account owner')
    data=account.get('data')
    if not isinstance(data,list) or len(data)!=2 or data[1]!='base64':
        raise DecodeError('Expected base64 account data')
    return base64.b64decode(data[0],validate=True)


def token_account(account,mint,authority):
    if not isinstance(account,dict) or account.get('owner') not in (TOKEN,TOKEN_2022):raise DecodeError('Missing vault or unsupported token program')
    data=account_bytes(account)
    if len(data)<165 or str(Pubkey.from_bytes(data[:32]))!=mint or str(Pubkey.from_bytes(data[32:64]))!=authority:
        raise DecodeError('Vault identity mismatch')
    if data[108] not in (1,2):raise DecodeError('Uninitialized vault')
    return {'amount':str(int.from_bytes(data[64:72],'little')),'frozen':data[108]==2,'token_program':account['owner']}


def token_mint(account):
    if not isinstance(account,dict) or account.get('owner') not in (TOKEN,TOKEN_2022):raise DecodeError('Missing mint or unsupported token program')
    data=account_bytes(account)
    if len(data)<82 or data[45]!=1:raise DecodeError('Uninitialized mint')
    for offset in (0,46):
        if int.from_bytes(data[offset:offset+4],'little') not in (0,1):raise DecodeError('Invalid mint option')
    return {'decimals':data[44],'supply':str(int.from_bytes(data[36:44],'little')),
            'mint_authority':str(Pubkey.from_bytes(data[4:36])) if int.from_bytes(data[:4],'little') else None,
            'freeze_authority':str(Pubkey.from_bytes(data[50:82])) if int.from_bytes(data[46:50],'little') else None,
            'token_program':account['owner'],'extensions_present':len(data)>82}
