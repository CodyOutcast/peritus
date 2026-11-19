"""Bounded descriptive accounting of already-computed causal formations."""
from collections import Counter


class SampleFunnel:
    def __init__(self):
        self.decisions=0;self.reasons=Counter();self.exclusions=Counter();self.days=Counter()
        self.totals=Counter();self.measured=Counter();self.maximum={};self.traits={}
        self.mints=set();self.mints_bounded=False

    def observe(self,decision):
        self.decisions+=1
        if decision.get('reason'):self.reasons[decision['reason']]+=1
        self.exclusions.update(decision.get('excluded',{}));self.days[decision['decision_at'][:10]]+=1
        if not self.mints_bounded:
            self.mints.update(p['mint'] for p in decision['cohort'])
            if len(self.mints)>10000:self.mints.clear();self.mints_bounded=True
        diagnostic=decision.get('sample_diagnostics',{})
        for name,value in diagnostic.items():
            if type(value) is int:
                self.totals[name]+=value;self.measured[name]+=1
                self.maximum[name]=max(self.maximum.get(name,0),value)
        for name,value in diagnostic.get('pre_entry_traits',{}).items():
            aggregate=self.traits.setdefault(name,{'observations':0,'total':0,
                'minimum':value['minimum'],'maximum':value['maximum']})
            aggregate['observations']+=value['observations'];aggregate['total']+=value['total']
            aggregate['minimum']=min(aggregate['minimum'],value['minimum'])
            aggregate['maximum']=max(aggregate['maximum'],value['maximum'])

    def summary(self):
        return {'version':'sample_funnel_v1','decision_opportunities':self.decisions,
            'decision_reasons':dict(self.reasons),'exclusions':dict(self.exclusions),
            'measured_decisions':dict(self.measured),'name_observation_totals':dict(self.totals),
            'maximum_per_decision':dict(self.maximum),'pre_entry_traits':self.traits,
            'opportunities_by_utc_date':dict(self.days),
            'distinct_formed_mints':None if self.mints_bounded else len(self.mints),
            'distinct_mints_state':'exceeds_10000_tracking_bound' if self.mints_bounded else 'exact',
            'scope':'Repeated name observations and overlapping horizons are dependent; absent stages are unknown, not zero.'}
