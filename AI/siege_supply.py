"""MO ground artillery, structure-only support and mobile air wings.

Use the branch's actual sidebar for supply. A long-ranged weapon is not
necessarily artillery (e.g. an AA gun or a targeting beacon).
"""
from functools import lru_cache

from assault_roster import is_naval
from unit_roles import profile
from upgrade_slots import mo_rules


@lru_cache(maxsize=1024)
def siege_range(code: str) -> float:
    """Longest non-elite attack against structures, in map cells."""
    if 'siege' not in profile(code).roles:
        return 0.0
    rules=mo_rules()
    row=rules.get(code.lower(),{})
    reach=0.0
    for key,name in row.items():
        if key not in ('primary','secondary') and not (key.startswith('weapon') and key[6:].isdigit()):
            continue
        w=rules.get(name,{})
        if rules.get(w.get('projectile'),{}).get('ag')=='no':
            continue
        try:
            radius=float(w.get('range',0))
            # V3 and VCARR fire spawned payloads. Ignore dummy rangefinders,
            # zero-damage debuffs and e.g. a commando's anti-infantry rifle.
            if not (w.get('spawner')=='yes' and row.get('spawns')):
                if float(w.get('damage',0))<=1:
                    continue
                verses=rules.get(w.get('warhead'),{}).get('verses','').split(',')
                if not any(float(v.strip().rstrip('%'))>0 for v in verses[6:9]):
                    continue
        except (ValueError,TypeError):
            continue
        if radius<=32:
            reach=max(reach,radius)
    return reach


@lru_cache(maxsize=1024)
def fire_group(code):
    """Only independent ground guns may fill ground artillery places."""
    if siege_range(code)<10 or is_naval(code):
        return None
    p=profile(code)
    if p.air:
        return 'air_siege'
    if 'support' in p.roles:
        return 'siege_support'
    return 'artillery'


def standoff(code: str) -> bool:
    return fire_group(code)=='artillery'
