"""Causal physical-SOL depth deficit and fixed, without-replacement pairs.

Reserve changes are observations, never proof of LP withdrawal, volume or flow.
All controls, groups and pairs are fixed before entry and before any return label.
"""
import math
from statistics import median

import numpy as np


def form(cohort,paths,protocol,minimum_names,top_n,diagnostics=None):
    """Return matched members and original pair diagnostics, or a finite refusal."""
    diagnostics=diagnostics if diagnostics is not None else {}
    required=max(protocol.minimum_pairs,(minimum_names+1)//2,top_n)
    diagnostics.update(version='depth_sample_funnel_v1',eligible_names=len(cohort),minimum_pairs_required=required)
    if len(cohort)<minimum_names:return None,'insufficient_cross_section'
    # A median from only the first half is an original within-path reference.
    # Current cross-sectional controls use no future endpoint or held return.
    rows=[]
    for point in sorted(cohort,key=lambda row:row['mint']):
        path=paths[point['mint']]
        if len(path)<16 or any(not math.isfinite(d) or d<=0 for d in path):
            return None,'invalid_depth_history'
        start=median(path[:len(path)//2]);tail=path[-max(3,len(path)//3):]
        rows.append(dict(point,initial_physical_depth_sol=start,
            depth_log_change=math.log(path[-1]/start),_tail=tail))
    diagnostics.setdefault('pre_entry_traits',{})
    for label,key in (('age_minutes','age_minutes'),('initial_physical_depth_sol','initial_physical_depth_sol'),
        ('price_log_change','log_momentum')):
        values=[p[key] for p in rows]
        diagnostics['pre_entry_traits'][label]={'observations':len(values),'total':sum(values),
            'minimum':min(values),'maximum':max(values)}
    controls=np.array([[math.log1p(p['age_minutes']),math.log(p['initial_physical_depth_sol'])] for p in rows])
    scale=controls.std(axis=0)
    if np.any(scale<1e-12):return None,'rank_deficient_depth_controls'
    design=np.column_stack([np.ones(len(rows)),(controls-controls.mean(axis=0))/scale])
    y=np.array([p['depth_log_change'] for p in rows]);beta,_,rank,_=np.linalg.lstsq(design,y,rcond=None)
    if rank!=3 or np.linalg.cond(design)>1e8:return None,'rank_deficient_depth_controls'
    stable=[];deficits=[];price_excluded=0;unclassified=0
    for point,expected in zip(rows,design@beta,strict=True):
        log_baseline=math.log(point['initial_physical_depth_sol'])+float(expected)
        if not math.isfinite(log_baseline) or abs(log_baseline)>700:
            return None,'invalid_depth_adjustment'
        baseline=math.exp(log_baseline)
        residuals=[math.log(d/baseline) for d in point.pop('_tail')]
        point.update(age_depth_expected_sol=baseline,score=residuals[-1],
            depth_group='unmatched',depth_persistence_observations=len(residuals))
        if point['log_momentum']<math.log(protocol.minimum_pre_entry_price_ratio):
            price_excluded+=1;continue
        if max(residuals)<=math.log(protocol.deficit_ratio):
            point['depth_group']='deficit';deficits.append(point)
        elif min(residuals)>=math.log(protocol.stable_ratio):
            point['depth_group']='stable';stable.append(point)
        else:unclassified+=1
    diagnostics.update(price_excluded=price_excluded,unclassified_names=unclassified,
        stable_names=len(stable),deficient_names=len(deficits))
    pairs=[];remaining={p['mint']:p for p in deficits};members=[];compatible_edges=0
    caliper_rejections=[0,0,0]
    for point in sorted(stable,key=lambda p:(-p['score'],p['mint'])):
        possible=[]
        for other in remaining.values():
            distances=(abs(math.log1p(point['age_minutes'])-math.log1p(other['age_minutes'])),
                abs(math.log(point['initial_physical_depth_sol']/other['initial_physical_depth_sol'])),
                abs(point['log_momentum']-other['log_momentum']))
            calipers=(protocol.log_age_caliper,protocol.log_initial_depth_caliper,protocol.log_price_change_caliper)
            for index,(distance,caliper) in enumerate(zip(distances,calipers,strict=True)):
                if distance>caliper:caliper_rejections[index]+=1
            if all(d<=c for d,c in zip(distances,calipers,strict=True)):
                possible.append((sum(d/c for d,c in zip(distances,calipers,strict=True)),other['mint'],distances))
        compatible_edges+=len(possible)
        if not possible:continue
        distance,mint,distances=min(possible);other=remaining.pop(mint)
        point['matched_mint']=other['mint'];other['matched_mint']=point['mint']
        members.extend((point,other))
        pairs.append({'stable_mint':point['mint'],'deficit_mint':other['mint'],
            'log_age_distance':distances[0],'log_initial_depth_distance':distances[1],
            'log_price_change_distance':distances[2],'standardized_distance':distance})
    diagnostics.update(matched_pairs=len(pairs),compatible_edges_during_greedy_matching=compatible_edges,
        unmatched_stable_names=len(stable)-len(pairs),unmatched_deficient_names=len(deficits)-len(pairs))
    diagnostics.update({name:value for name,value in zip(('age_caliper_rejections','depth_caliper_rejections',
        'price_caliper_rejections'),caliper_rejections,strict=True)})
    diagnostics['caliper_count_scope']='Overlapping rejected comparisons against remaining names during the fixed greedy match; not additive exclusions.'
    if len(pairs)<required:return None,'insufficient_causal_depth_pairs'
    return {'cohort':members,'depth_matching':{'version':protocol.version,'pairs':pairs,
        'minimum_pairs_required':required,'eligible_before_matching':len(rows),
        'stable_before_matching':len(stable),'deficit_before_matching':len(deficits),
        'protocol':protocol.model_dump(),'scope':'pre_entry_observational_pairs_not_causal_identification'}},None
