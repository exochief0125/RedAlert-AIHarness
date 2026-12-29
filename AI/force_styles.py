"""Soft preferences for an unlocked ground column. No orders or roster additions."""

from collections import Counter
from math import sqrt

from unit_roles import profile


# Complementary formations keyed by actual MO 3.3.6 products. Either side
# can be unlocked first. Only an existing escort / payload creates demand for
# its counterpart; a captured factory or a mission restriction needs no override.
_PAIRS = (
    ('ETNK ABRM', 'BASS RIOT'), ('MTNK CHRTNK', 'SREF AMC'),
    ('KTNK BFRT', 'VCARR GGI'),
    ('JTNK', 'E2 MOTOR'), ('APOC', 'BURA'), ('HTNK TTNK', 'SHOCK V3'),
    ('CTNK EMPR', 'FLAMER DESOR FLAKT'),
    ('LTNK MARA', 'YURIPR HARP'), ('STNK SHADOW DEVO', 'STALKER YTNK'),
    ('QTNK SCAV BRUTE', 'PLAG YTNK HARP'),
    ('CYCL MEGA', 'TERA SHRAY'), ('DRACO ZORB', 'TERA TARCHIA'),
    ('ROACH PROME', 'GHTNK BANE'),
)
_PAIRS = tuple((a.split(),b.split()) for a,b in _PAIRS)
_PRESSURE = {'aa':'防空','inf':'反步','armor':'反甲','fort':'远炮'}


def style_weights(plan, pool, batch):
    """Weight a *legal, affordable* pool using the current uncommitted wave.

    Use the active front when observed. A handful of sightings should not
    erase all other jobs, and the same sightings should matter less once
    enough counters are already available.
    """
    stock = plan.uncommitted
    pressure = plan.local if plan.local and not plan.emergency else plan.threat
    gaps = {role: max(0, pressure[role] - plan.mix[cover])
            for role,cover in _PRESSURE.items()}
    scale = 2*batch + sum(gaps.values())
    synergy = Counter()
    for left,right in _PAIRS:
        a = sum(stock[t] for t in left)
        b = sum(stock[t] for t in right)
        if a == b:
            continue
        # A new complement gets a small edge. Never force equal numbers of
        # transports, infantry, artillery, and tanks.
        bonus = .45 * abs(a-b) / (batch+a+b)
        for t in (right if a>b else left):
            synergy[t] = max(synergy[t],bonus)
    result = {}
    for t in pool:
        roles = profile(t).roles
        response = sum(gap for role,gap in gaps.items()
                       if ('siege' if role=='fort' else role) in roles)
        result[t] = 1 + synergy[t] + 3*response/scale
    return result


def composition_score(share, deficit, advanced, weight, need):
    # Do not let a fractional gap or an extra role permanently outrank
    # counterplay. 'share' already includes tier, price and per-type dilution.
    return (sqrt(max(0,share)) * (1 + .38*deficit + .25*advanced)
            * weight * (1 + .45*need))
