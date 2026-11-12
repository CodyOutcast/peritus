"""Unavailable paid search remains explicit without stopping local research."""
from pathlib import Path
from peritus.research.context import capabilities
from peritus.research.search_contract import load


def test_operator_search_exposes_quota_policy_and_depth_without_a_charge_ceiling():
    value=capabilities(Path('config'))
    assert value['local_development_tools']
    assert value['external_search']==dict(provider='unifuncs',model='s3-pro',dispatch_allowed=True,
        max_depth=3,billing_policy='operator_request_quota',reason=None)
    assert not load(Path('config')).reviewed
    assert 'conjectures' in value['hypothesis_rule'] and 'never invent citations' in value['hypothesis_rule']


def test_original_unreviewed_search_stays_blocked_without_disabling_local_tools(monkeypatch):
    from peritus.research import search_contract
    from test_web_sources import legacy_contract
    monkeypatch.setattr(search_contract,'load',lambda _:legacy_contract())
    value=capabilities(Path('config'))
    assert value['local_development_tools'] and not value['external_search']['dispatch_allowed']
    assert value['external_search']['reason']=='unifuncs_reviewed_charge_contract_missing'
