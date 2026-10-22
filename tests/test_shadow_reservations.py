import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import uuid

import pytest
from solders.pubkey import Pubkey

from peritus.execution import shadow
from peritus.execution.jupiter import canonical_pool
from peritus.research.spec import ReplaySpec

NOW=datetime.now(timezone.utc)


def fixture(**changes):
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    spec=ReplaySpec.model_validate(spec.model_dump()|{'top_n':5}|changes)
    manifest={'version':'shadow_book_native_sol_v1','id':str(uuid.uuid4()),'wallet':str(Pubkey.new_unique()),
        'source_run_id':str(uuid.uuid4()),'variant_id':str(uuid.uuid4()),'source_hash':'a'*64,'config_hash':spec.digest,
        'spec':spec.model_dump(),'created_at':(NOW-timedelta(seconds=10)).isoformat(),'scope':'shadow_reservations_only',
        'authorized_capital_lamports':'0','fill_authorized':False,'trading_authorized':False}
    book=manifest|{'book_hash':shadow.digest(manifest)}
    ranked=[]
    for rank in range(5):
        mint=str(Pubkey.new_unique());ranked.append(shadow.Ranked(mint=mint,pool=canonical_pool(mint),score=str(5-rank)))
    target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='b'*64,
        decision_at=NOW,available_at=NOW-timedelta(seconds=1),ranked=ranked[:spec.top_n])
    return book,target


def record(book,state,events,command,at=NOW):
    sequence=len(events)+1;previous=events[-1]['event_hash'] if events else book['book_hash'];identity=uuid.uuid4()
    projection=shadow.apply(book,state,command,at=at)
    event={'id':str(identity),'book_id':book['id'],'sequence':sequence,'previous_hash':previous,'command':command,
        'command_hash':shadow.digest(command),'projection':projection,'projection_hash':shadow.digest(projection),
        'at':at.isoformat(),'event_hash':shadow.event_identity(book,sequence,identity,previous,command,projection,at)}
    events.append(event)
    return projection


@pytest.mark.parametrize('normalization',['linear_rank','equal_weight','positive_score'])
def test_ranked_entries_share_exact_total_twenty_percent_and_reserve_all_operating_costs(normalization):
    book,target=fixture(normalization=normalization);state=shadow.initial(book);events=[]
    manifest=shadow.target_manifest(book,target,now=NOW)
    state=record(book,state,events,{'kind':'target','target':manifest})
    if normalization=='linear_rank':assert [row['budget_lamports'] for row in manifest['allocations']]==[
        '666666666','533333333','400000000','266666666','133333333']
    for row in manifest['allocations']:
        command=shadow.reserve_command(book,state,row['mint'],90,now=NOW)
        state=record(book,state,events,command)
        reservation=command['reservation'];order=reservation['quote_order']
        assert (order['amount']+int(reservation['network_fee_lamports'])+int(reservation['rent_lamports'])
            +int(reservation['uncertain_friction_lamports']))<=int(reservation['cap_lamports'])
        assert order['not_before']>order['decision_at'] and order['source_hash']==book['source_hash']
    assert int(state['reserved_lamports'])<=2_000_000_000
    assert int(state['available_lamports'])+int(state['reserved_lamports'])==10_000_000_000
    recovered=shadow.replay(book,events)
    assert recovered['state']==state and recovered['journal_verified']
    assert not recovered['quote_shadow_accepted'] and not recovered['fill_authorized']
    assert state['positions']==[] and state['cash_lamports']=='10000000000'


def test_later_rankings_do_not_release_prior_reservations_reset_entry_clocks_or_create_fresh_twenty_percent():
    book,target=fixture();events=[];state=record(book,shadow.initial(book),events,
        {'kind':'target','target':shadow.target_manifest(book,target,now=NOW)})
    for row in target.ranked[:3]:state=record(book,state,events,shadow.reserve_command(book,state,row.mint,90,now=NOW))
    retained=copy.deepcopy(state['entries']);second=fixture()[1]
    second=second.model_copy(update={'book_hash':book['book_hash'],'decision_at':NOW+timedelta(seconds=1)})
    later=NOW+timedelta(seconds=1)
    state=record(book,state,events,{'kind':'target','target':shadow.target_manifest(book,second,now=later)},later)
    assert state['entries']==retained
    state=record(book,state,events,shadow.reserve_command(book,state,second.ranked[0].mint,90,now=later),later)
    assert len(state['entries'])==4 and int(state['reserved_lamports'])<=2_000_000_000
    assert state['entries'][:3]==retained
    with pytest.raises(shadow.ShadowError,match='allocation_limit'):
        shadow.reserve_command(book,state,second.ranked[1].mint,90,now=later)
    assert shadow.replay(book,events)['state']==state


def test_nonpositive_score_vector_does_not_fall_back_to_equal_or_rank_allocation():
    book,target=fixture(normalization='positive_score')
    target=target.model_copy(update={'ranked':[row.model_copy(update={'score':str(-index)}) for index,row in enumerate(target.ranked)]})
    state=shadow.apply(book,shadow.initial(book),{'kind':'target','target':shadow.target_manifest(book,target,now=NOW)},at=NOW)
    assert all(row['budget_lamports']=='0' for row in state['target']['allocations'])
    with pytest.raises(shadow.ShadowError,match='allocation_limit'):shadow.reserve_command(book,state,target.ranked[0].mint,90,now=NOW)


@pytest.mark.parametrize('changes,expected_cap',[
    ({'minimum_cash_units':9_900_000_000},100_000_000),
    ({'maximum_operation_lamports':10_000_000},10_000_000)])
def test_global_cash_floor_and_operation_ceiling_reduce_rank_budget_before_any_quote(changes,expected_cap):
    book,target=fixture(**changes)
    state=shadow.apply(book,shadow.initial(book),{'kind':'target','target':shadow.target_manifest(book,target,now=NOW)},at=NOW)
    command=shadow.reserve_command(book,state,target.ranked[0].mint,90,now=NOW)
    assert int(command['reservation']['cap_lamports'])==expected_cap
    assert command['reservation']['quote_order']['amount']<expected_cap
    state=shadow.apply(book,state,command,at=NOW)
    assert int(state['available_lamports'])>=book['spec']['minimum_cash_units']


def test_empty_new_ranking_does_not_cancel_or_change_old_pending_entry():
    book,target=fixture();state=shadow.apply(book,shadow.initial(book),
        {'kind':'target','target':shadow.target_manifest(book,target,now=NOW)},at=NOW)
    state=shadow.apply(book,state,shadow.reserve_command(book,state,target.ranked[0].mint,90,now=NOW),at=NOW)
    entries=copy.deepcopy(state['entries']);later=NOW+timedelta(seconds=1)
    empty=target.model_copy(update={'id':uuid.uuid4(),'decision_at':later,'ranked':[]})
    changed=shadow.apply(book,state,{'kind':'target','target':shadow.target_manifest(book,empty,now=later)},at=later)
    assert changed['entries']==entries and changed['reserved_lamports']==state['reserved_lamports']
    with pytest.raises(shadow.ShadowError,match='outside_target'):shadow.reserve_command(book,changed,target.ranked[1].mint,90,now=later)


def test_expiration_is_explicit_replayable_and_does_not_silently_unreserve_funds():
    book,target=fixture();events=[]
    state=record(book,shadow.initial(book),events,{'kind':'target','target':shadow.target_manifest(book,target,now=NOW)})
    state=record(book,state,events,shadow.reserve_command(book,state,target.ranked[0].mint,90,now=NOW))
    entry=state['entries'][0];command={'kind':'release','reservation_id':entry['id'],'reason':'expired'}
    with pytest.raises(shadow.ShadowError,match='not_expired'):shadow.apply(book,state,command,at=NOW)
    assert shadow.replay(book,events)['state']['reserved_lamports']==entry['cap_lamports']
    state=record(book,state,events,command,NOW+timedelta(seconds=121))
    assert not state['entries'] and state['reserved_lamports']=='0' and state['cash_lamports']=='10000000000'
    with pytest.raises(shadow.ShadowError,match='not_active'):shadow.apply(book,state,command,at=NOW+timedelta(seconds=122))


@pytest.mark.parametrize('fault',['sequence','previous','event_hash','command_hash','projection_hash','projection','command','clock','book','missing_event','reorder'])
def test_journal_recovery_rejects_changed_quantities_authority_hashes_order_or_missing_predecessors(fault):
    book,target=fixture();events=[]
    state=record(book,shadow.initial(book),events,{'kind':'target','target':shadow.target_manifest(book,target,now=NOW)})
    record(book,state,events,shadow.reserve_command(book,state,target.ranked[0].mint,90,now=NOW))
    events=copy.deepcopy(events)
    if fault=='sequence':events[-1]['sequence']+=1
    if fault=='previous':events[-1]['previous_hash']='0'*64
    if fault in ('event_hash','command_hash','projection_hash'):events[-1][fault]='0'*64
    if fault=='projection':events[-1]['projection']['fill_authorized']=True
    if fault=='command':events[-1]['command']['reservation']['cap_lamports']='1'
    if fault=='clock':events[-1]['at']=(NOW-timedelta(seconds=1)).isoformat()
    if fault=='book':events[-1]['book_id']=str(uuid.uuid4())
    if fault=='missing_event':events=events[1:]
    if fault=='reorder':events.reverse()
    with pytest.raises((shadow.ShadowError,ValueError)):shadow.replay(book,events)


@pytest.mark.parametrize('fault',['future_feature','future_decision','old_decision','foreign_book','foreign_pool','foreign_mint','scores','duplicates','too_many','same_clock','legacy','root_hash'])
def test_noncausal_foreign_legacy_or_changed_target_cannot_reserve_cash(fault):
    book,target=fixture();state=shadow.initial(book)
    if fault=='future_feature':target=target.model_copy(update={'available_at':NOW+timedelta(seconds=1)})
    if fault=='future_decision':target=target.model_copy(update={'decision_at':NOW+timedelta(seconds=1)})
    if fault=='old_decision':target=target.model_copy(update={'decision_at':NOW-timedelta(seconds=1000),'available_at':NOW-timedelta(seconds=1001)})
    if fault=='foreign_book':target=target.model_copy(update={'book_hash':'0'*64})
    if fault=='foreign_pool':target.ranked[0]=target.ranked[0].model_copy(update={'pool':str(Pubkey.new_unique())})
    if fault=='foreign_mint':target.ranked[0]=target.ranked[0].model_copy(update={'mint':shadow.SOL})
    if fault=='scores':target=target.model_copy(update={'ranked':target.ranked[::-1]})
    if fault=='duplicates':target=target.model_copy(update={'ranked':[target.ranked[0],target.ranked[0]]})
    if fault=='too_many':book['spec']['top_n']=1
    if fault=='legacy':book['spec']['cost_model']='reference_conversion_fixed_costs_v1'
    if fault=='root_hash':book['source_hash']='0'*64
    with pytest.raises(ValueError):
        if fault in ('too_many','legacy','root_hash'):shadow.initial(book)
        else:
            manifest=shadow.target_manifest(book,target,now=NOW)
            state=shadow.apply(book,state,{'kind':'target','target':manifest},at=NOW)
            if fault=='same_clock':shadow.apply(book,state,{'kind':'target','target':manifest},at=NOW)


@pytest.mark.parametrize('kind',['settle','fill','transfer','deposit','withdraw','activate','diagnostic_success'])
def test_unsigned_diagnostics_cannot_create_inventory_debit_cash_or_grant_fill_authority(kind):
    book,_=fixture()
    with pytest.raises(shadow.ShadowError,match='not_supported'):
        shadow.apply(book,shadow.initial(book),{'kind':kind,'amount':100,'fill_authorized':True},at=NOW)
