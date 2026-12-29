"""Decide which *new* construction offers to defer on the local MO seat.

The engine still owns prerequisites, production and placement. Never remove
an existing order or count allied structures towards the bot's defences.
"""
from collections import Counter
from math import dist

from upgrade_slots import mo_rules
from defense_layout import GUNS, _covers, _ring
from tank_posts import fort, room


_YES = {'yes', 'true', '1'}
_DECOYS = {'YACXST', 'YATXCH', 'YAPPXT'}
_YARDS = {'GACNST', 'NACNST', 'YACNST', 'FACNST'}
_AA = {t for t, (_, air, _) in GUNS.items() if air}
_LAND = {t for t, (ground, _, _) in GUNS.items() if ground}
_SUPPORT = {'YAMPSI', 'YAGRND', 'YAVULT', 'GAGAP', 'NADRON', 'NAHOSP', 'FACOAT', 'NASCOM', 'YARIFT'}


def _power(row):
    try:
        return int(row.get('power', 0))
    except (TypeError, ValueError):
        return 0


def _coverage(s, buildings, rules):
    """Scale the perimeter with distinct bases, assets and nearby attackers."""
    centres = []
    assets = []
    towers = Counter()
    for u in buildings:
        t = u['type']
        row = rules.get(t.lower(), {})
        if t in GUNS:
            towers[t] += 1
        elif u.get('yard') or t in _YARDS:
            if u.get('cell') and all(dist(u['cell'], c) > 22 for c in centres):
                centres.append(u['cell'])
        elif (row.get('factory') or row.get('refinery') in _YES
              or row.get('upgrades') or row.get('radar') in _YES):
            # A field of generators feeding new turrets should not itself
            # justify another round of towers and generators.
            if row.get('buildcat') != 'power' and u.get('cell'):
                assets.append(u['cell'])
    bases = max(1, len(centres))
    air = ground = 0
    targets = centres + assets
    for u in s.get('objects', ()):
        if (u.get('side') != 2 or u.get('kind') not in (0, 1, 2)
                or not u.get('cell') or (u.get('hp') or 0) <= 0):
            continue
        if any(dist(c, u['cell']) <= 18 for c in targets):
            if u['kind'] == 2 or rules.get(u['type'].lower(),{}).get('consideredaircraft') in _YES:
                air += 1
            else:
                ground += 1
    # Start with four directions. Large bases can cover the diagonals too.
    sectors = 4*bases + min(4*bases, len(assets)//3)
    return towers, sectors, bases, air, ground, centres


def _home_reserve(centres, buildings, towers, sectors):
    """Use the same eight approach points and weapon arcs as the prompt."""
    # Outer guard for old games with a large remote battery. This is NOT a
    # new normal target: 8 directions x 2 roles x 2 layers per distinct base.
    if sum(towers.values()) >= 32*len(centres):
        return set()
    reserve = set()
    guns = [(u['type'], u['cell'], u.get('Online', 1) and not u.get('constructing'))
            for u in buildings if u['type'] in GUNS and u.get('cell')]
    for centre in centres:
        for air, role in enumerate((_LAND, _AA)):
            if all(any(active and _covers(GUNS[t], site, point, air)
                       for t, site, active in guns) for _, point in _ring(centre)):
                continue
            # A distant army of towers must not preclude the first two
            # local counters. Once established, only allow two additional
            # emplacements per base to close gaps in the ordinary budget.
            local = sum(t in role and dist(site, centre) <= 12 for t, site, _ in guns)
            if local < 2 or sum(towers[t] for t in role) < sectors + 2*len(centres):
                reserve.update(role)
    return reserve


def building_advice(s):
    """Return only catalog codes and short reasons. No stored caps or orders."""
    offers = [o['type'] for o in s.get('buildable', ())
              if o.get('type') and (o.get('kind') == 3 or o.get('lane') in ('Building', 'Defense'))]
    if not offers:
        return {}
    rules = mo_rules()
    own = [u for u in s.get('objects', ()) if u.get('side') == 0 and u.get('kind') == 3
           and ((u.get('hp') or 0) > 0 or u.get('constructing'))]
    towers, sectors, bases, air, ground, centres = _coverage(s, own, rules)
    reserve = _home_reserve(centres, own, towers, sectors)
    counts = Counter(u['type'] for u in own)
    aa = sum(towers[t] for t in _AA)
    land = sum(towers[t] for t in _LAND)
    power = s.get('power')
    spare = power[0]-power[1] if power and len(power) == 2 else None
    if spare is not None:
        head = s.get('factories', {}).get('Building', {}).get('type')
        if head:
            spare += max(0, _power(rules.get(head.lower(), {})))
    result = {}
    for code in offers:
        row = rules.get(code.lower(), {})
        if fort(code):
            if reason:=room(s,[b for b in own if fort(b['type'])],centres):
                result[code]=reason
        elif code in _DECOYS or row.get('name', '').startswith('fake '):
            result[code] = '假建筑，不提供真实功能'
        elif row.get('wall') in _YES or row.get('armor') == 'gate':
            # Only a direction is supported. Random isolated gates/wall cells
            # cannot form a connected barrier and can seal friendly exits.
            result[code] = '无连续围墙及通道规划'
        elif (row.get('buildcat') == 'combat' and row.get('powered') in _YES
              and spare is not None and _power(row) < 0 and spare < -_power(row)):
            if not (code in GUNS and not towers[code] and
                    ((air and code in _AA and not aa) or (ground and code in _LAND and not land))):
                result[code] = f'预计余电{spare}，需{-_power(row)}，先补电'
        elif (counts[code] >= 2*bases and not row.get('factory') and not row.get('upgrades')
              and (code in _SUPPORT or row.get('radar') in _YES)):
            result[code] = f'已有{counts[code]}座同类辅助设施，优先扩充作战产能'
        elif code in GUNS:
            # Do not cut off the first counters to a different threat type.
            if code in _AA and aa < 2*bases:
                continue
            if code in _LAND and land < 2*bases:
                continue
            if towers[code] < 2*bases:
                continue
            if code in reserve:
                continue
            pressure = (air if code in _AA else 0) + (ground if code in _LAND else 0)
            reinforcement = min(4*bases, (pressure+3)//4)
            if towers[code] >= sectors + reinforcement:
                result[code] = f'已有{towers[code]}座同型防御，优先补其他火力'
            elif sum(towers.values()) >= 2*sectors + reinforcement:
                result[code] = '现有固定防御密集，优先机动部队'
    return result
