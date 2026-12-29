"""MO 3.3.6 production roles, independent of the local model and player.

These are the capabilities of an unloaded, non-elite product. Always use the
current VERA buildable list for branch availability, price and restrictions.
"""
from dataclasses import dataclass
from functools import lru_cache

from economy import MINERS
from upgrade_slots import mo_rules


@dataclass(frozen=True)
class UnitProfile:
    roles: frozenset[str]
    tier: int
    cost: int
    air: bool


# Overrides for effect weapons, unarmed specialists, passenger-dependent IFVs,
# spawned missiles and AA-only guns whose projectile also permits AG targets.
# Do not let a scanner, repair weapon or suicidal payload fill a combat quota.
_GROUPS = {
    'special': 'AMCV SMCV PCV XPCV FMCV MWF BOID RAVA LCRF SAPC YHVR SEAT SHAD DRIL '
               'SPY SBTR ARSO INTRUDER REPU IVAN KAOS BGGY DTRUCK DBOAT MAD MADAI ROADR FDRON',
    'scout': 'DOG ADOG YDOG',
    'scout support': 'CLAIR CLAIRAI MSA',
    'support special': 'YURI YURIPR MIND',
    'support': 'AMEDIC REJU CRYO CRYOAI HBIRD DUST SUPR EDRN CONF RACC COON SWPR ORCIN QUAD',
    'aa support': 'COYO HURR',
    'aa': 'YAHCR AERO SENT TERA MANTA AEGIS FV AMC TENGU',
    'inf aa': 'YTNK HTK SCAR BLZZ',
    'armor aa': 'HARP FLAKT GGI BANE',
    'inf': 'INIT E1 E2 STING',
    'armor': 'SCRG HTNK ETNK2 FOX MEGA SQD',
    'inf armor': 'SCAV',
    'inf siege': 'PLAG DUNE BASIL BASS ZEP GHOST',
    'inf siege aa': 'GOTTER',
    'armor siege': 'TARCHIA',
    'armor siege support': 'TELE',
    'armor siege aa': 'APOC CNTR',
    'siege': 'V2 V3 VCARR BSUB DRED AKULA CARRIER LEVI HCRUIS QUETZ SYNC',
}
_CALIBRATED = {code: frozenset(roles.split()) for roles, codes in _GROUPS.items()
               for code in codes.split()}


@lru_cache(maxsize=1)
def _kinds():
    rules = mo_rules()
    return {code: kind for kind in ('infantrytypes', 'vehicletypes', 'aircrafttypes')
            for code in rules.get(kind, {}).values()}


def _number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0


def _percent(text):
    return _number(text[:-1]) if text.endswith('%') else 100 * _number(text)


def _weapons(row):
    """Use all real gatling/weapon stages, excluding scanner and dummy damage."""
    rules = mo_rules()
    result = set()
    for key, name in row.items():
        if key not in ('primary', 'secondary') and not (key.startswith('weapon') and key[6:].isdigit()):
            continue
        weapon = rules.get(name, {})
        if _number(weapon.get('damage')) <= 1 or name.endswith('scanner'):
            continue
        projectile = rules.get(weapon.get('projectile'), {})
        if projectile.get('aa') == 'yes':
            result.add('aa')
        if projectile.get('ag') == 'no':
            continue
        warhead = rules.get(weapon.get('warhead'), {})
        bands = [_percent(v.strip()) for v in warhead.get('verses', '').split(',')]
        if len(bands) < 9:
            continue
        # None/Flak/Plate, Light/Medium/Heavy, Wood/Steel/Concrete. MO gives
        # many production buildings the *_b armor aliases with their own values.
        def versus(name, index):
            value = warhead.get('versus.'+name)
            return _percent(value) if value else bands[index]
        infantry = (bands[0]+versus('flak_t1',1)+bands[2])/3
        armor = sum(bands[3:6])/3
        structures = (versus('wood_b',6)+versus('steel_b',7)+versus('concrete_b',8))/3
        if infantry >= 60:
            result.add('inf')
        if armor >= 60:
            result.add('armor')
        if structures >= 65 or (structures >= 35 and _number(weapon.get('range')) >= 8):
            result.add('siege')
    return frozenset(result or {'special'})


@lru_cache(maxsize=2048)
def _profile(code):
    key = code.lower()
    row = mo_rules().get(key, {})
    kind = _kinds().get(key)
    level = _number(row.get('techlevel'))
    tier = 3 if level >= 8 else 2 if level >= 5 else 1
    air = (kind == 'aircrafttypes' or row.get('consideredaircraft') == 'yes'
           or row.get('movementzone') == 'fly')
    if code in MINERS or code in ('SLAV', 'SMIN') or row.get('harvester') == 'yes':
        roles = frozenset({'miner'})
    elif code in _CALIBRATED:
        roles = _CALIBRATED[code]
    elif (not kind or row.get('engineer') == 'yes' or code.endswith('ENGINEER')
          or row.get('agent') == 'yes' or row.get('spawned') == 'yes'
          or row.get('selectable') == 'no' or row.get('category') == 'civilian'
          or (kind == 'infantrytypes' and row.get('buildlimit') == '1')):
        roles = frozenset({'special'})
    else:
        roles = _weapons(row)
    return UnitProfile(roles, tier, max(0, int(_number(row.get('cost')))), air)


def profile(code):
    """Return a cached unit description. Unknown products fail closed as special."""
    return _profile((code or '').strip().upper())
