"""Select the entire seat's combat force before any tactical prompt truncation."""
from collections import Counter
from functools import lru_cache

from economy import MINERS
from mission_intel import MCVS, YARDS
from raid_target import TYPES
from upgrade_slots import mo_rules


# These specialists have a positive Damage field on a scanner, disguise,
# support beam or effect trigger. They cannot be treated as ordinary shooters.
_SPECIAL = frozenset('SPY SBTR ARSO INTRUDER REPU HIJACKER CLAIR D_CLAIR CLAIRAI '
                     'MOTHRA DRACOD CTECH CTECHM'.split())
_SUPPORT = frozenset('AMEDIC SDRN REJU MSA MSAW BOID FDRON QUAD SWPR ORCIN '
                     'COYO COYOW CRYO CRYOAI HBIRD DUST EDRN RACC COON RUINER '
                     'MAGNET MWF MAD MADAI MADU'.split())
# Empty halftracks have independent weapons. Once carrying troops these APCs
# must not be pulled away from a delivery. A battle fortress, APC-based IFV,
# assault tank or walker with fighting crew remains a combat unit.
_APC = frozenset('HTK SCAR AHMV'.split())
_TRANSPORT = frozenset('LCRF SAPC YHVR SEAT DRIL SHAD'.split())
# MO 3.3.6. Open-topped fighting vehicles, built-in crews and the Opus
# (all its gunner modes are guns). Ordinary IFVs can switch to a repair
# weapon, and a headcount alone cannot tell which passenger boarded.
_COMBAT_CREW = frozenset('BFRT APOC CNTR JACKAL SHINBOT DRACO CYCL GHTNK STNK'.split())
_DUMMY = {'','none','<none>','notaweapon','virtualscanner','tankscanner',
          'beamunitscanner','stealthscanner','engineerscanner','makeupkit'}


def combat_crew(u):
    return (u.get('kind')==1 and u.get('type') in _COMBAT_CREW
            and (u.get('PassengerCount') or 0)>0 and not u.get('can_heal'))


def carrying_cargo(u):
    """The automatic column and reserve census must agree about seated troops."""
    return bool(u.get('PassengerCount')) and not combat_crew(u)


def assembly_points(s):
    """Keep a rally origin while a yard is packed or destroyed."""
    yards,producers=[],[]
    for u in s['objects']:
        if (u.get('side')!=0 or u.get('kind')!=3 or u.get('shared') or u.get('constructing')
                or not u.get('cell') or (u.get('hp') or 0)<=0):
            continue
        if u.get('yard') or u['type'] in YARDS:
            yards.append(u['cell'])
        elif u['type'] in TYPES['factory'] or u['type'] in TYPES['barracks']:
            producers.append(u['cell'])
    return yards or producers


def is_naval(type_code):
    """Use MO's naval flag, not movement zone: amphibious tanks stay on land."""
    return mo_rules().get(type_code.lower(),{}).get('naval')=='yes'


def airborne(u):
    return u['kind']==2 or mo_rules().get(u['type'].lower(),{}).get('consideredaircraft')=='yes'


@lru_cache(maxsize=64)
def aircraft_targets(code):
    """Projectile defaults in VERA are AG=yes, AA=no."""
    rules=mo_rules()
    row=rules.get(code.lower(),{})
    projectiles=[rules.get(rules.get(row[k],{}).get('projectile',''),{})
                 for k in ('primary','secondary') if row.get(k) not in _DUMMY and row.get(k)]
    return (not projectiles or any(p.get('ag')!='no' for p in projectiles),
            any(p.get('aa')=='yes' for p in projectiles))


@lru_cache(maxsize=1024)
def _role(code):
    row = mo_rules().get(code.lower(),{})
    if code in MINERS or code in ('SLAV','SMIN') or row.get('harvester')=='yes':
        return '采矿'
    if code.endswith('ENGINEER') or row.get('engineer')=='yes':
        return '工程师'
    if code in MCVS or code=='XPCV' or row.get('deploysinto','').upper() in YARDS:
        return '基地车'
    if (code in _SPECIAL or row.get('agent')=='yes' or row.get('infiltrate')=='yes'
            or row.get('primary')=='makeupkit' or row.get('category')=='civilian'):
        return '特殊任务'
    if (row.get('spawned')=='yes' or row.get('selectable')=='no'
            or row.get('immobile')=='yes' or row.get('speed')=='0'):
        return '不可独立调动'
    if code in _TRANSPORT or row.get('category')=='airlift':
        return '运输'
    if code in _SUPPORT:
        return '支援'
    # Category=Support includes dreadnoughts and air defense, while even
    # selectable human-controlled aircraft can have IsSelectableCombatant=no.
    # Check the full set of weapon slots, including gattling stages and IFVs.
    weapons = [w for k,w in row.items() if w not in _DUMMY and
               (k in ('primary','secondary') or k.startswith('weapon') and k[6:].isdigit())]
    if weapons:
        return ''
    if row.get('passengers','0')!='0':
        return '运输'
    return '无作战武器' if row else '未识别兵种'


def roster(s,reserved=()):
    """Return raw own objects and counts of excluded own mobile units.

    WeaponReady, TargetInRange, current ammunition and CanFireAtTarget are
    transient. A reloading unit can still advance. The caller handles stance
    changes for deployable infantry and target selection for aircraft.
    """
    busy = set(reserved)
    ready = []
    excluded = Counter()
    for u in s['objects']:
        if u.get('side')!=0 or u.get('kind') not in (0,1,2) or u.get('shared'):
            continue
        code = u.get('type','').upper()
        if ((u.get('hp') or 0)<=0 or u.get('constructing') or
                ('mission' in u and u['mission'] is None and u.get('moving') is None
                 and u.get('deployed') is None)):
            reason = '未在场或未就绪'
        elif u.get('bunker_id'):
            reason = '驻车待出堡'
        elif u['id'] in busy:
            reason = '任务占用'
        elif (u.get('deployment') or {}).get('yard'):
            reason = '基地车'
        elif code in _APC and (u.get('PassengerCount') or 0)>0:
            reason = '载客运输'
        elif u.get('can_heal') and u.get('PassengerCount'):
            reason = '支援'
        else:
            reason = _role(code)
            armed = u.get('armed',u.get('can_attack'))
            if not reason and armed is False:
                reason = '无作战武器'
            elif reason=='未识别兵种' and armed is True:
                reason = ''
        if reason:
            excluded[reason]+=1
        else:
            ready.append(u)
    return ready,dict(excluded)
