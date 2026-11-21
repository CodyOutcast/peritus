"""Finite reviewed causal calculations over complete assigned minute paths."""
import math

PATH_FEATURES=frozenset(('low_volatility','downside_resilience','trend_acceleration',
    'price_path_efficiency','range_position','physical_depth_growth'))


def path_score(feature,prices,depths):
    if feature not in PATH_FEATURES:raise ValueError('Unreviewed path primitive')
    if len(prices)<3 or any(not math.isfinite(p) or p<=0 for p in prices):
        raise ValueError('Complete positive causal price path required')
    if feature=='physical_depth_growth':
        if len(depths)!=len(prices) or any(not math.isfinite(d) or d<=0 for d in depths):
            raise ValueError('Complete positive causal physical depth path required')
        return math.log(depths[-1]/depths[0])
    returns=[math.log(b/a) for a,b in zip(prices,prices[1:])]
    if feature=='low_volatility':
        mean=math.fsum(returns)/len(returns)
        return -math.sqrt(math.fsum((r-mean)**2 for r in returns)/len(returns))
    if feature=='downside_resilience':return -math.sqrt(math.fsum(min(r,0.)**2 for r in returns)/len(returns))
    if feature=='trend_acceleration':
        split=len(returns)//2
        return math.fsum(returns[split:])/len(returns[split:])-math.fsum(returns[:split])/split
    if feature=='price_path_efficiency':
        travel=math.fsum(abs(r) for r in returns)
        return math.log(prices[-1]/prices[0])/travel if travel else 0.
    low,high=min(prices),max(prices)
    return 2.*math.log(prices[-1]/low)/math.log(high/low)-1. if high>low else 0.
