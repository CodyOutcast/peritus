"""One audited depth/cost hurdle for native entry preparation and shadow work."""
from datetime import timedelta

from peritus.data.execution import quote_inputs
from peritus.data.solana import Decoder
from peritus.engine.amm import buy_with_budget,sell_exact_base
from peritus.engine.screen import index_round
from peritus.research.dataset import extract_round


def minimum(settings,record,mint,pool,spec,amount,at,*,network,rent,friction,slippage=100):
    if not timedelta()<=at-record['decided_at']<=timedelta(seconds=spec.observation_max_age_seconds):
        raise ValueError('entry_native_stale')
    row,_,_=extract_round(settings.data_dir,record,Decoder(settings.config_file.parent));row=index_round(row)
    point=row['_points'].get(mint)
    if point is None or not point['selected'] or not point['valid'] or not point['controls_reviewed'] or point['pool']!=pool:
        raise ValueError('entry_outside_verified_universe')
    reserves,schedule=quote_inputs(row,point)
    if amount>reserves.real_quote*spec.maximum_pool_participation_bps//10000:raise ValueError('entry_depth_limit')
    buy=buy_with_budget(reserves,schedule,amount)
    output=max(1,buy.base_amount*(10000-slippage)//10000)
    # Do not count the modeled purchase itself as an improved liquidation price.
    proceeds=min(sell_exact_base(bank,schedule,output).user_quote for bank in (reserves,buy.after))
    total=amount+network+rent+friction
    recovered=proceeds-(proceeds*spec.uncertain_friction_bps+9999)//10000
    if (total+spec.network_fee_lamports-recovered)*10000>total*spec.maximum_entry_cost_bps:
        raise ValueError('entry_cost_hurdle')
    return output
