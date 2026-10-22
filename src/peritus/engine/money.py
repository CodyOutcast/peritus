"""Explicit account denomination for calculation and report boundaries.

Legacy frozen USDC configurations remain readable. New SOL books use lamports;
reference USD marks never convert their cash or create economic cashflows.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from functools import wraps
import re

_CURRENCY=ContextVar('peritus_account_currency',default='USDC')


def currency_of(value):
    if hasattr(value,'spec'):return currency_of(value.spec)
    if hasattr(value,'source_spec'):return currency_of(value.source_spec)
    if hasattr(value,'account_currency'):return value.account_currency
    if isinstance(value,dict):
        if value.get('account_currency') in ('SOL','USDC'):return value['account_currency']
        for key in ('summary','source_spec','candidate','baseline','books','cases'):
            if key in value:
                found=currency_of(value[key])
                if found:return found
        for item in value.values():
            if isinstance(item,dict):
                found=currency_of(item)
                if found:return found
    return None


@contextmanager
def account_scope(currency):
    token=_CURRENCY.set(currency)
    try:yield
    finally:_CURRENCY.reset(token)


def accounting(function):
    @wraps(function)
    def wrapped(*args,**kwargs):
        currency=next((c for value in (*args,*kwargs.values()) if (c:=currency_of(value))),None)
        with account_scope(currency or _CURRENCY.get()):return function(*args,**kwargs)
    return wrapped


def currency():return _CURRENCY.get()
def scale():return 10**9 if currency()=='SOL' else 10**6


def money(units):
    return format(Decimal(units)/scale(),'.9f' if currency()=='SOL' else '.6f')


def units(value):
    amount=Decimal(value)*scale()
    if not amount.is_finite() or amount!=amount.to_integral_value():
        raise ValueError('Nonintegral or nonfinite account money')
    return int(amount)


def current_report(value):
    """Render immutable legacy reports through the current neutral field names."""
    if isinstance(value,list):return [current_report(v) for v in value]
    if not isinstance(value,dict):return value
    result={re.sub(r'_micros(?=$|_)','_units',key.replace('micro_usdc_microseconds','units_microseconds').replace('_usdc','_account')):
            current_report(item) for key,item in value.items()}
    if any('_usdc' in key for key in value):result.setdefault('account_currency','USDC')
    return result
