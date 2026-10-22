"""Same-simulation auxiliary rent observation without changing the v0 message."""
import math
import struct

from peritus.execution import accounts

RENT='SysvarRent111111111111111111111111111111111'
SYSVAR='Sysvar1111111111111111111111111111111111111'


def profile(candidate):
    addresses=candidate.observation_addresses[:]
    if RENT not in addresses:addresses.append(RENT)
    # Agave permits a same-bank auxiliary address but limits the total number
    # of requested post accounts to the transaction's resolved account count.
    if len(addresses)>min(64,len(candidate.resolved_accounts)):
        raise ValueError('auxiliary_observation_account_bound')
    return {'version':'unsigned_post_accounts_with_rent_v1','candidate_hash':candidate.digest,
        'addresses':addresses,'rent_address':RENT}


def parameters(value):
    value=accounts.normalized(value)
    if (value is None or value['owner']!=SYSVAR or value['executable'] or value['space']!=17
        or value['lamports']==0):raise ValueError('invalid_rent_sysvar')
    rate,threshold,burn=struct.unpack('<QdB',accounts.data(value))
    if not math.isfinite(threshold) or threshold<0 or burn>100:raise ValueError('invalid_rent_parameters')
    return rate,threshold,burn


def minimum_balance(value,space):
    rate,threshold,_=parameters(value);accounts.integer(space,0,10*1024**2)
    annual=(space+128)*rate
    if annual>2**64-1:raise ValueError('rent_product_overflow')
    # This binary64 conversion/multiplication and truncation are prescribed by
    # solana-rent 3.0.0. Do not substitute an assumed rate or integer ceiling.
    minimum=float(annual)*threshold
    if not math.isfinite(minimum) or not 0<=minimum<2**64:raise ValueError('rent_minimum_overflow')
    return int(minimum)


def split(value,candidate):
    """Separate auxiliary bytes before the unchanged v1 candidate normalizer."""
    spec=profile(candidate)
    if not isinstance(value,dict) or 'err' not in value:raise ValueError('invalid_simulation_observation')
    rows=value.get('accounts');succeeded=value['err'] is None
    if rows is None and not succeeded:rent=None;core=None
    else:
        if not isinstance(rows,list) or len(rows)!=len(spec['addresses']):raise ValueError('observation_account_arity')
        rent=accounts.normalized(rows[spec['addresses'].index(RENT)]) if succeeded else None
        core=rows[:len(candidate.observation_addresses)]
    if rent is None:
        report={'version':'same_simulation_rent_v1','state':'unavailable','account':None,'account_hash':None}
    else:
        rate,threshold,burn=parameters(rent)
        report={'version':'same_simulation_rent_v1','state':'observed','account':rent,'account_hash':accounts.digest(rent),
            'lamports_per_byte_year':str(rate),'exemption_threshold_bits':accounts.data(rent)[8:16].hex(),'burn_percent':burn}
    return value|{'accounts':core},report,spec
