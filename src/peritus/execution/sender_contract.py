"""The single supported Sender wire contract, never submission authority.

Public provider specification reviewed 2026-10-25:
https://www.helius.dev/docs/sending-transactions/sender-swqos-only
Use one designated recipient and HTTPS SWQOS-only, with preflight. Owner source,
fee envelope and original financial admission remain separate mandatory gates.
"""
from solders.pubkey import Pubkey
from solders.system_program import transfer
import base64

ENDPOINT='https://sender.helius-rpc.com/fast?swqos_only=true'
RECIPIENT='4ACfpUFoaSD9bfPdeu6DBt89gB6ENTeHBXCAi87NhDEE'
MINIMUM_TIP=5000
MAXIMUM_TIP=100000000


def instruction(order):
    if not order.sender_tip_lamports:return None
    if not MINIMUM_TIP<=order.sender_tip_lamports<=MAXIMUM_TIP or order.wallet==RECIPIENT:
        raise ValueError('sender_tip_contract')
    return transfer({'from_pubkey':Pubkey.from_string(order.wallet),'to_pubkey':Pubkey.from_string(RECIPIENT),
        'lamports':order.sender_tip_lamports})


def receipt_tip(receipt,wallet):
    """Observed successful tip in the original signed wire and native vectors.

    Consumers choose their versioned accounting contract. This does not mutate
    historical normalized receipt JSON, infer a tip from a ceiling, or turn a
    simulated transfer into a fill.
    """
    if receipt['failed']:return 0
    rows=receipt['instructions'];matches=[(index,row) for index,row in enumerate(rows)
        if row['program']=='11111111111111111111111111111111' and RECIPIENT in row['accounts']]
    if not matches:return 0
    if len(matches)!=1:raise ValueError('sender_receipt_unique_tip')
    index,row=matches[0];raw=base64.b64decode(row['data_base64'],validate=True)
    if (index!=len(rows)-1 or row['accounts']!=[wallet,RECIPIENT] or len(raw)!=12 or raw[:4]!=b'\x02\x00\x00\x00'):
        raise ValueError('sender_receipt_original_tip_instruction')
    amount=int.from_bytes(raw[4:],'little')
    target=next((value for value in receipt['accounts'] if value['address']==RECIPIENT),None)
    if (not MINIMUM_TIP<=amount<=MAXIMUM_TIP or target is None
        or int(target['after'])-int(target['before'])!=amount):raise ValueError('sender_receipt_tip_delta')
    return amount
