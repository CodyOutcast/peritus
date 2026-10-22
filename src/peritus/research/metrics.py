"""Net trade-return SQN diagnostics; no independence or confidence claim."""
from datetime import timezone
import math


class TradeStatistics:
    def __init__(self):
        self.n=0;self.mean=0.;self.m2=0.;self.mints=set();self.days={}

    def add(self,net,entry_notional,at,mint):
        if type(net) is not int or type(entry_notional) is not int or entry_notional<=0:
            raise ValueError('Invalid completed trade money')
        if at.tzinfo is None:raise ValueError('Naive trade clock')
        value=net/entry_notional
        if not math.isfinite(value):raise ValueError('Nonfinite trade return')
        self.n+=1;delta=value-self.mean;self.mean+=delta/self.n;self.m2+=delta*(value-self.mean)
        self.mints.add(mint)
        day=at.astimezone(timezone.utc).date().isoformat()
        self.days[day]=self.days.get(day,0.)+value

    def summary(self):
        deviation=math.sqrt(max(0.,self.m2)/(self.n-1)) if self.n>1 else None
        score=self.mean/deviation*math.sqrt(self.n) if deviation and deviation>0 else None
        days=len(self.days);positive=sum(x>0 for x in self.days.values())
        return {'version':'net_trade_return_sqn_v1','n':self.n,'mints':len(self.mints),
            'mean_net_return':self.mean if self.n else None,'sample_standard_deviation':deviation,
            'sqn':score,'utc_trade_days':days,'positive_trade_days':positive,
            'positive_trade_day_fraction':positive/days if days else None,
            'daily_sum_net_trade_returns':dict(sorted(self.days.items())),
            'definition':'sqrt(N) * mean(net completed-trade return) / sample standard deviation; return denominator is executed entry notional.',
            'limitations':'Correlated trades are not independent observations. This is a ranking diagnostic, not a confidence level. Open inventory and unfilled-attempt costs remain in account NAV and separate gates.'}


def validate_statistics(summary):
    stats=summary['trade_statistics'];n=stats['n'];mints=stats['mints']
    if (type(n) is not int or n<0 or n!=summary['counts'].get('round_trips',0)
        or type(mints) is not int or not 0<=mints<=n or mints!=summary['distinct_closed_mints']):
        raise ValueError('Trade statistics counts rejected')
    days=stats['daily_sum_net_trade_returns']
    if any(not math.isfinite(value) for value in days.values()):raise ValueError('Nonfinite daily trade return')
    positive=sum(x>0 for x in days.values())
    if (stats['utc_trade_days']!=len(days) or stats['positive_trade_days']!=positive
        or stats['positive_trade_day_fraction']!=(positive/len(days) if days else None)):
        raise ValueError('Trade-day distribution rejected')
    mean=stats['mean_net_return'];deviation=stats['sample_standard_deviation'];score=stats['sqn']
    if n==0:
        if mean is not None or deviation is not None or score is not None:raise ValueError('Empty trade score rejected')
        return
    if mean is None or not math.isfinite(mean):raise ValueError('Invalid trade mean')
    if not math.isclose(sum(days.values()),n*mean,rel_tol=1e-10,abs_tol=1e-10):raise ValueError('Daily trade means do not reconcile')
    if n==1:
        if deviation is not None or score is not None:raise ValueError('Single-trade score rejected')
        return
    if deviation is None or not math.isfinite(deviation) or deviation<0:raise ValueError('Invalid trade deviation')
    if deviation==0:
        if score is not None:raise ValueError('Zero-variance SQN must be unavailable')
    elif score is None or not math.isfinite(score) or not math.isclose(score,mean/deviation*math.sqrt(n),rel_tol=1e-12,abs_tol=1e-12):
        raise ValueError('SQN arithmetic rejected')
