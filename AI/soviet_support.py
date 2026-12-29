"""MO Soviet powers. Use only own units, observed threats and explored terrain."""
from math import dist
from functools import lru_cache

from defense_layout import GUNS
from factory_space import apron,building_cells
from oil_claim import _safe
from operation_options import _denied
from raid_target import TYPES
from unit_roles import profile
from upgrade_slots import mo_rules


WALL='wallbusterspecial'
DRONE={'repairdronespecial','repairdronesspecial'}
SHELTER='instantshelterspecial'
PRISON='drakuvspecial'
VETERAN='elitereservesspecial'
SUPPORT=DRONE|{WALL,SHELTER,PRISON,VETERAN}
PROTECTED=TYPES['yard']|TYPES['factory']|{'NAMISL','NAIRON','NANRCT'}
ARMOR={'armor','inf','siege'}


def _health(u):
    return u['hp']/max(1,u.get('max') or u['hp'])


def _troop(u):
    return (u['kind'] in (0,1) and not profile(u['type']).air
            and profile(u['type']).roles & ARMOR)


def _center(b):
    cells=building_cells(b)
    return [sum(c[n] for c in cells)//len(cells) for n in (0,1)] if cells else b['cell']


def _own(friend):
    return [u for u in friend if u['side']==0 and not u.get('shared')
            and u.get('hp') and not u.get('constructing')]


def shield(s,rule,friend,foes,preferred):
    """The MO Protect mask explicitly excludes infantry. Other rulesets
    retain the original cautious protection policy in operation_options."""
    if (rule.get('type')!='ironcurtain' or rule.get('sw.range')!='3,3'
            or rule.get('sw.affectshouse')!='team'
            or rule.get('sw.affectstarget')!='units,buildings'
            or (s.get('_doctrine') or {}).get('special')=='铁幕车'
            or (s.get('forces',{}).get('特遣分队') or {}).get('任务')=='铁幕车'):
        return
    enemies={e['id']:e for e in foes if not e.get('shared')}
    threats=[e['cell'] for e in enemies.values() if _troop(e) or e['kind']==2]
    own=_own(friend)
    choices=[]
    for b in own:
        if (b['kind']!=3 or b['type'] not in PROTECTED or b.get('iron_curtain_frames')
                or _health(b)>.82):
            continue
        p=_center(b)
        if any(dist(c,p)<=12 for c in threats):
            # Rescue an exposed production line even before the next wave.
            urgency=5 if b['type'] in TYPES['yard'] or _health(b)<=.45 else 3
            choices.append((-urgency,_health(b),p))
    tanks=[u for u in own if u['kind']==1 and u.get('iron_curtain_frames')==0
           and not u.get('bunker_id') and not u.get('Transport') and _troop(u)]
    active=set()
    for u in tanks:
        if ((u.get('target') in enemies and (u.get('TargetInRange') or u.get('CanFireAtTarget')))
                or (_health(u)<=.8 and any(dist(c,u['cell'])<=11 for c in threats))):
            active.add(u['id'])
    if active:
        cells={}
        for u in tanks:
            cells.setdefault(tuple(u['cell']),[]).append(u)
        for (x,y),stack in cells.items():
            nearby=[v for i in range(x-1,x+2) for j in range(y-1,y+2) for v in cells.get((i,j),())]
            if not any(v['id'] in active for v in nearby):
                continue
            damage=min(_health(v) for v in nearby)
            if len(nearby)>=2 or (damage<=.7 and 'siege' in profile(stack[0]['type']).roles):
                choices.append((-min(4,len(nearby)),damage,[x,y]))
    for _,_,p in sorted(choices,key=lambda k:(k[2]!=preferred,*k)):
        if not _denied(rule,p,foes):
            return p


@lru_cache(maxsize=512)
def _wall_percent(code):
    rules=mo_rules()
    armor=rules.get(code.lower(),{}).get('armor','')
    weapon=rules.get('wallbuster',{})
    wh=rules.get(weapon.get('warhead',''),{})
    try:
        return float(wh.get('versus.'+armor,'0').rstrip('%'))
    except ValueError:
        return 0


def _wall(rule,own,foes,preferred,avoid,impacts,paths):
    # The Atomheart shot deals 310% to common defences versus just 5-10%
    # to ordinary structures. A distant enemy HQ is not a good fallback.
    launch=[u['cell'] for u in own if u['type']=='NATEK' and u.get('Online',1)]
    if not launch or rule.get('type')!='empulse':
        return
    candidates=[u for u in foes if u['kind']==3 and not u.get('shared')
                and not u.get('constructing') and u['id'] not in avoid and _wall_percent(u['type'])>=100]
    def rank(u):
        p=u['cell']
        return (p!=preferred,-sum(_wall_percent(v['type']) for v in candidates
                if dist(p,v['cell'])<=6),_health(u),u['id'])
    for u in sorted(candidates,key=rank):
        p=u['cell']
        if not any(float(rule.get('sw.rangeminimum',4))<=dist(p,c)<=float(rule.get('sw.rangemaximum',384))
                   for c in launch):
            continue
        if (any(dist(p,c)<=r+8 for _,c,r in impacts) or _denied(rule,p,foes)
                or any(e['id'] in avoid and dist(p,e['cell'])<=8 for e in foes)
                or any(not _safe(a,b,[(p,8)]) for a,b in paths)):
            continue
        return list(p)


def nuclear_edge(s,rule,avoid,impacts,paths):
    """If the yard is occupied, seek a second cluster on the *safe* edge.
    Use visible buildings and surveyed cells only. No reduced safety radius."""
    rules=mo_rules()
    payload=rules.get('nukepayload',{})
    if (rule.get('weapontype')!='nukecarrier' or payload.get('warhead')!='nuke'
            or rules.get('nuke',{}).get('cellspread')!='10'):
        return
    foes=[u for u in s['objects'] if u['side']==2 and u.get('cell') and u.get('hp')]
    targets=[]
    for u in foes:
        if (u['kind']!=3 or u.get('shared') or u.get('constructing') or u['id'] in avoid
                or rules.get(u['type'].lower(),{}).get('fakeof')):
            continue
        t=u['type']
        if t in PROTECTED or t in TYPES['tech'] or t in TYPES['barracks']:
            weight=4
        elif t in TYPES['refinery'] or t in TYPES['power']:
            weight=2
        elif t in GUNS:
            weight=1
        else:
            continue
        targets.append((_center(u),weight))
    if not targets:
        return
    surface=s.get('survey') or {}
    points={tuple(p) for p,_ in targets}
    if 0<=s['frame']-surface.get('frame',-9999)<=240:
        points.update(tuple(p[:2]) for p in surface.get('terrain',()) if len(p)>=2)
    ranked=[]
    for p in points:
        hits=[(dist(p,q),weight) for q,weight in targets if dist(p,q)<=8]
        if not hits or (len(hits)<2 and hits[0][1]<4):
            continue
        # Bias towards a productive installation inside the high-damage core.
        ranked.append((-sum((10-d)*weight for d,weight in hits),p))
    danger=list(paths)
    protected=[u['cell'] for u in foes if u['id'] in avoid]
    radius=max(13,float(rule.get('range',9))+4)
    for _,p in sorted(ranked):
        if (any(dist(c,p)<=r+radius for _,c,r in impacts)
                or any(dist(c,p)<=radius for c in protected)
                or any(not _safe(a,b,[(p,radius)]) for a,b in danger)
                or _denied(rule,p,foes)):
            continue
        return list(p)


def _landing(s,objects,orders,impacts):
    survey=s.get('survey') or {}
    if not 0<=s['frame']-survey.get('frame',-9999)<=240:
        return []
    used=set()
    for u in objects:
        if u['kind']==3:
            used.update(building_cells(u))
            used.update(apron(u))
        else:
            used.add(tuple(u['cell']))
        if u.get('destination'):
            used.add(tuple(u['destination']))
    for a in orders:
        if a.get('cell'):
            used.add(tuple(a['cell']))
            if a['op']=='place' and a.get('product'):
                used.update(building_cells(dict(type=a['product'],cell=a['cell'])))
    points=[]
    for t in survey.get('terrain',()):
        if len(t)<10 or not (t[7] and t[8]) or t[4] or t[5] or t[6] or t[9]:
            continue
        p=tuple(t[:2])
        if p in used or any(dist(p,c)<=r for _,c,r in impacts):
            continue
        points.append(p)
    return points


def support(s,key,rule,objects,friend,foes,orders,preferred,avoid,impacts,paths):
    own=_own(friend)
    if key==WALL:
        return _wall(rule,own,foes,preferred,avoid,impacts,list(paths))
    online={u['type'] for u in own if u['kind']==3 and u.get('Online',1)}
    aux=set(rule.get('sw.auxbuildings','').upper().split(','))-{''}
    if aux and not aux & online:
        return
    if key==VETERAN:
        if (rule.get('deliver.types')!='f_eresb' or rule.get('sw.aitargeting')!='self'
                or 'F_ERESB' in online):
            return
        eligible=set(mo_rules().get('f_eresb',{}).get('academy.types','').upper().split(','))
        count=sum(1 for line in s.get('commitments') or ()
                  for t in [line.get('head')]+[t for t,_ in line.get('tail',())] if t in eligible)
        if count>=3 or (count and preferred):
            return next((list(u['cell']) for u in own if u['type'] in aux and u.get('Online',1)),None)
        return
    threats=[u['cell'] for u in foes if not u.get('shared') and _troop(u)]
    defenders=[u['cell'] for u in own if u['kind']==3 and u['type'] in PROTECTED]
    if key==PRISON:
        if (rule.get('deliver.types')!='rava' or rule.get('sw.designators')!='napris'
                or 'RAVA' in {u['type'] for u in own}):
            return
        anchors=[u for u in own if u['type']=='NAPRIS' and u.get('Online',1)]
        if not anchors or not (preferred or any(dist(u['cell'],c)<=24 for u in anchors for c in threats)):
            return
        radius=float(mo_rules()['napris'].get('designatorrange',0))
        sites=[(u['cell'],_center(u)) for u in anchors]
    elif key==SHELTER:
        if rule.get('deliver.types')!='nabnkrr' or not defenders:
            return
        threats=[c for c in threats if any(dist(c,b)<=24 for b in defenders)]
        if not threats:
            return
    elif key in DRONE:
        if rule.get('paradrop.types')!='sdrn':
            return
        hurt=[u for u in own if u['kind']==1 and _troop(u) and _health(u)<=.85
              and not u.get('bunker_id') and not u.get('Transport')]
        if not hurt:
            return
    else:
        return
    points=[]
    for p in _landing(s,objects,orders,impacts):
        if key==PRISON:
            if not any(dist(p,c)<=radius and dist(p,center)<=radius for c,center in sites):
                continue
            if any(dist(p,c)<5 for c in threats):
                continue
            rank=min(dist(p,c) for c in threats) if threats else dist(p,preferred)
        elif key==SHELTER:
            near=min(dist(p,b) for b in defenders)
            if not 4<=near<=12:
                continue
            gap=min(dist(p,c) for c in threats)
            if not 4<=gap<=8 or any(u['type'] in ('NABNKR','NABNKRR') and dist(p,u['cell'])<=5 for u in own):
                continue
            rank=abs(gap-6)+abs(near-8)
        else:
            close=[u for u in hurt if dist(p,u['cell'])<=6]
            if not close or any(u['type']=='SDRN' and dist(p,u['cell'])<=7 for u in own):
                continue
            if any(dist(p,e['cell'])<=5 or (dist(p,e['cell'])<=14 and
                     (GUNS.get(e['type'],(0,0))[1] or 'aa' in profile(e['type']).roles)) for e in foes):
                continue
            rank=min(dist(p,u['cell']) for u in close)-sum(6*(1-_health(u)) for u in close)
        points.append((p!=tuple(preferred or ()),rank,p))
    for _,_,p in sorted(points):
        if not _denied(rule,p,foes):
            return list(p)
