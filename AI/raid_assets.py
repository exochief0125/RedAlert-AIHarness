"""MO 3.3.6 engineering parties. Read only the bot's assets and live sidebar."""
from math import dist

from upgrade_slots import mo_rules


ENGINEERS = frozenset(('ENGINEER','SENGINEER','YENGINEER','FENGINEER'))

# Seats for size-1 engineers, verified against the MO rules. Keep this allowlist
# narrow: Passengers alone includes prison cells, crew slots, flying vehicles
# and loaded transports. DRACO/CYCL accept private drivers, GHTNK starts full.
# Gunner=yes IFVs do admit ordinary passengers and can unload them again.
_SEATS = {
    'FV':1, 'AMC':1, 'TENGU':1, 'BFRT':4,
    'HTK':2, 'SCAR':3, 'BOREK':6, 'ARMA':8, 'CNTR':3, 'APOC':1,
    'STING':1, 'STNK':1, 'DRIL':3,
    'JACKAL':1,
}
CARRIERS = frozenset(_SEATS)

# Construction yard, power, processing, infantry, vehicles. VERA decides which
# actual subfaction and tech branch is available, including captured facilities.
_BASES = (
    ('GACNST','GAPOWR','GAREFN','GAPILE','GAWEAP'),
    ('NACNST','NAPOWR','NAREFN','NAHAND','NAWEAP'),
    ('YACNST','YAPOWR','YARIREFN','YABRCK','YAWEAP'),
    ('FACNST','FATRAP','FAREFN','FABARR','FAWEAP'),
)
_POWER = {'GAPOWR','NAPOWR','NANRCT','YAPOWR','YAPOWRB','FATRAP','CAPOWR','CANRCT'}
_PROC = {'GAREFN','NAREFN','YARIREFN','FAREFN','CAREFN','YAMREF','GAOREP'}
_BARRACKS = {base[3]+suffix for base in _BASES for suffix in ('','B')}


def capacity(code):
    """Empty carrier seats, not the remaining space of an observed vehicle."""
    return _SEATS.get(code,0)


def _eligible(t,role,minimum):
    if role=='engineer':
        return t in ENGINEERS
    return role=='carrier' and capacity(t)>=max(1,minimum)


def pick(s,role,near=None,exclude=(),preferred=None,minimum=1):
    """Return a live own object, or None. near is a raw cell; exclude holds IDs.

    A delivery must start with an empty vehicle: unload ejects ALL occupants,
    and the seat has no passenger identity list to distinguish other missions.
    """
    def usable(u):
        if (u['side']!=0 or u['id'] in exclude or (u.get('hp') or 0)<=0
                or u.get('constructing') or u.get('deployed') or u.get('shared')
                or not _eligible(u['type'],role,minimum)):
            return False
        if role=='engineer':
            return u['kind']==0
        return (u['kind']==1 and not u.get('PassengerCount')
                and (u.get('TransportSpaceLeft',capacity(u['type'])) or 0)>=max(1,minimum))

    def rank(u):
        distance = dist(u['cell'],near) if near is not None else 0
        return (u['type']!=preferred, bool(u.get('target')), bool(u.get('moving')),
                distance, -u['hp'], u['id'])
    return min((u for u in s['objects'] if usable(u)),key=rank,default=None)


def product(s,role,preferred=None,minimum=1):
    """One legal unit TYPE. This does not imply cash, a free lane or delivery."""
    kind,line = (0,'Infantry') if role=='engineer' else (1,'Vehicle')
    candidates = [spec for spec in s.get('buildable',())
                  if spec.get('lane',line)==line and spec.get('kind',kind)==kind
                  and _eligible(spec['type'],role,minimum)]
    def rank(spec):
        t = spec['type']
        row = mo_rules().get(t.lower(),{})
        cost = spec.get('cost')
        if type(cost)!=int:
            cost = int(row.get('cost',99999))
        return (t!=preferred,cost,-int(row.get('speed',0)),t)
    return min(candidates,key=rank)['type'] if candidates else None


def prerequisite(s,role,minimum=1):
    """Next missing, currently offered or in-production structure, not a build order.

    Do not repeatedly request a factory while waiting for its offer to refresh.
    For a three-engineer party, some branches have no suitable single carrier.
    Return None rather than inventing a technology path for that subfaction.
    """
    if role not in ('engineer','carrier') or product(s,role,minimum=minimum):
        return None
    have = {u['type'] for u in s['objects'] if u['side']==0 and u['kind']==3
            and ((u.get('hp') or 0)>0 or u.get('constructing'))}
    available = {a['type'] for a in s.get('buildable',()) if a.get('kind',3)==3
                 and a.get('lane','Building')=='Building'}
    current = s.get('factories',{}).get('Building',{}).get('type')
    if current:
        available.add(current)
    if role=='engineer' and have & _BARRACKS:
        return None
    paths = []
    for yard,power,proc,infantry,vehicle in _BASES:
        if yard not in have:
            continue
        if role=='engineer':
            paths.append((infantry,))
            continue
        if minimum>{'GACNST':4,'NACNST':8,'YACNST':3,'FACNST':1}[yard]:
            continue
        plants = {vehicle,vehicle+'B'}
        if yard=='NACNST':
            plants.add('NAFIST')
        if have.isdisjoint(plants):
            paths.append((vehicle,power if have.isdisjoint(_POWER) else None,
                          proc if have.isdisjoint(_PROC) else None))
            continue
        if minimum>1:
            if yard=='NACNST':
                paths.append(('NARADR',))
            elif yard=='YACNST':
                paths.append(('YAPSIS',))
            elif yard=='GACNST' and ('GASCPF' in have or 'GASCPF' in available):
                paths.append(('GASCPF','GAAIRC','GATECH'))
    choices = [t for path in paths for t in path if t and t not in have and t in available]
    return current if current in choices else next(iter(choices),None)
