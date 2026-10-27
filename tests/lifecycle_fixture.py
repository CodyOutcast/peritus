"""Synthetic causal prices for local lifecycle mechanics, never native acceptance.

Empty minutes are explicit observations, not inferred coverage. The synthetic
native-acceptance envelope in rehearsal_packet is a labelled input-boundary stub;
all portfolio arithmetic, study cases, numerical gates and loaders remain real.
"""
from datetime import timedelta
import math


def rounds(start,days,*,active_minutes=210,selection_minutes=160):
    for day in range(days):
        begin=start+timedelta(days=day)
        for minute in range(1440):
            due=begin+timedelta(minutes=minute);now=due+timedelta(seconds=2);points=[]
            if minute<active_minutes:
                for i in range(25):
                    quote=int((500+(i*11)%23*50)*10**9*math.exp((.001+i*.00005+math.sin(i)*.0004)*minute));base=10**12
                    points.append({'mint':f'fixture-d{day}-m{i}','pool':f'fixture-d{day}-p{i}',
                        'selected':minute<selection_minutes,'valid':True,'controls_reviewed':True,'slot':day*1440+minute+1,
                        'available_at':now.isoformat(),'base_reserve':str(base),'quote_reserve':str(quote),'virtual_quote_reserve':'0',
                        'spot_quote':str(quote/base/10**9),'graduated_at':(begin-timedelta(hours=1,minutes=i*3)).isoformat(),
                        'execution':{'state':'supported','reason':None,'protocol_fees':'0','creator_fees':'0','mint_supply':str(10**15),'fee_basis_supply':str(10**15),'creator_present':True,'creator_override':None}})
            yield {'due_at':due.isoformat(),'available_at':now.isoformat(),'observations':points,'selected_pools':[p['pool'] for p in points if p['selected']],
                'candidate_count':len(points),'policy_version':'labeled-no-live-acceptance-fixture',
                'execution_program':{'state':'supported','disable_flags':0,'fee_tiers':[{'threshold':0,'lp':20,'protocol':5,'creator':5}]}}
