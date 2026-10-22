"""Frozen positive portfolio weights and integer cash reservations."""
from decimal import Decimal
from fractions import Fraction


def normalized_weights(points,method):
    """Inputs are already ordered by strategy rank; no future data is consulted."""
    count=len(points)
    if method=='linear_rank':raw=[Fraction(count-i) for i in range(count)]
    elif method=='equal_weight':raw=[Fraction(1)]*count
    elif method=='positive_score':
        raw=[Decimal(str(p['score'])) for p in points]
        if any(not x.is_finite() for x in raw):raise ValueError('Nonfinite allocation score')
        raw=[max(Fraction(0),Fraction(x)) for x in raw]
    else:raise ValueError('Unknown allocation normalization')
    total=sum(raw)
    # A nonpositive score vector has no allocation, rather than an implicit
    # fallback that changes the registered strategy.
    return [x/total if total else Fraction(0) for x in raw]


def allocate(points,method,total):
    if type(total) is not int or total<0:raise ValueError('Invalid portfolio allocation')
    # Floor individual reservations. Dust remains in SOL; never exceed the cap.
    return [int(total*w) for w in normalized_weights(points,method)]
