"""Rank VERA's legal tower sites using seat-visible contacts and firing arcs."""
from collections import Counter
from math import atan2, cos, dist, pi, sin

from mission_intel import YARDS
from upgrade_slots import mo_rules
from tank_posts import fort

DIRECTIONS=('右','右下','下','左下','左','左上','上','右上')
# MO 3.3.6 effective ranges in cells (ground, air, minimum). Only gun
# emplacements participate. Walls, fake buildings and support fields do not.
GUNS={
    'GAPILL':(6,0,0),'GACPIL':(6,0,0),'GAGUN':(7.5,0,0),
    'NASAM':(0,12,0),'GAHYPE':(0,15,0),'ATESLA':(8,0,0),
    'GTGCAN':(14,0,4),'GAPOST':(9,0,1),'GAHYBR':(14,0,0),
    'NALASR':(6,0,0),'NAFTUR':(6.5,0,0),'NAMORT':(12,0,2),
    'NAFLAK':(0,12,0),'TESLA':(8,0,0),'NAHAMM':(14,0,4),
    'YAGGUN':(6,12,0),'YARAIL':(8,0,0),'YAPSYT':(8,0,0),
    'YAHADE':(14,0,4),'YABALL':(11,0,0),
    'FASONI':(6.5,0,0),'FARAIL':(8,0,0),'FACOMP':(14,0,3),'FAGUAR':(0,12,0)
}


def _angle(origin,cell):
    # Same isometric projection as placement.bearing. Do not use the
    # compressed screen distance to estimate weapon ranges.
    x,y=cell[0]-origin[0],cell[1]-origin[1]
    return atan2(x+y,2*(x-y))


def _sector(origin,cell):
    return DIRECTIONS[round(_angle(origin,cell)*4/pi)%8]


def _ring(origin):
    for i,direction in enumerate(DIRECTIONS):
        # Inverse projection onto a circle of constant map radius.
        a=i*pi/4
        dx,dy=cos(a)+2*sin(a),2*sin(a)-cos(a)
        scale=8/(dx*dx+dy*dy)**.5
        yield direction,(origin[0]+dx*scale,origin[1]+dy*scale)


def _covers(gun,site,target,air):
    radius=gun[air]
    return radius>0 and gun[2]<=dist(site,target)<=radius


class _Base:
    def __init__(self,s):
        rules=mo_rules()
        self.yards=[]
        self.assets=[]
        self.guns=[]
        self.exits=[]
        self.threats=[]
        units=[]
        for u in s.get('objects',()):
            if not u.get('cell') or u.get('hp',1)<=0:
                continue
            t=u['type']
            point=u['cell']
            if u['side']==2:
                if u['kind']!=3 or t in GUNS:
                    units.append(u)
                continue
            if u['side']!=0 or u['kind']!=3:
                continue
            if fort(t):
                # Empty shells don't provide fire. Only use a ground arc when
                # the linked tank has a real ground weapon.
                occupant=u.get('bunker_occupant')
                if occupant:
                    from unit_roles import profile
                    crew=next((v for v in s['objects'] if v['side']==0 and v['id']==occupant),None)
                    if crew:
                        roles=profile(crew['type']).roles
                        reach=(7 if roles & {'inf','armor','siege'} else 0,7 if 'aa' in roles else 0,0)
                        self.guns.append((point,reach,not u.get('constructing')))
                continue
            if t in GUNS:
                self.guns.append((point,GUNS[t],u.get('Online',1)!=0 and not u.get('constructing')))
                continue
            if t in YARDS or u.get('yard'):
                self.yards.append(point)
                self.assets.append((point,3))
                continue
            row=rules.get(t.lower(),{})
            if row.get('wall')=='yes' or row.get('buildcat')=='combat':
                continue
            production=row.get('factory') in ('infantrytype','unittype','aircrafttype')
            if production or row.get('refinery')=='yes' or row.get('exitcoord'):
                self.exits.append(point)
                importance=2
            else:
                importance=1
            self.assets.append((point,importance))
        if not self.yards and self.assets:
            self.yards=[self.assets[0][0]]
        for u in units:
            p=u['cell']
            near=min((dist(p,q) for q,_ in self.assets),default=999)
            if near>22:
                continue
            row=rules.get(u['type'].lower(),{})
            air=int(u['kind']==2 or row.get('consideredaircraft')=='yes')
            self.threats.append((p,air,min(1.0,(24-near)/14)))

    def coverage(self,p,air):
        return sum(active and _covers(gun,q,p,air) for q,gun,active in self.guns)

    def needs(self,gun):
        # Protect approaches to each MCV and the economy, not a single
        # ever-expanding chain of remote emplacements.
        for air in (0,1):
            if not gun[air]:
                continue
            for x,y in self.yards:
                # Sample the *map* uniformly for scoring. Equal screen
                # sectors would oversample the north/south inclines.
                for i in range(24):
                    a=i*pi/12
                    p=(x+9*cos(a),y+9*sin(a))
                    yield p,air,1.0/(1+4*self.coverage(p,air))
            for p,weight in self.assets:
                yield p,air,weight/(1+3*self.coverage(p,air))


def defense_summary(s):
    """Short bearings, no precise coordinates, hidden targets or unit IDs."""
    base=_Base(s)
    if not base.yards:
        return {}
    out={}
    for n,yard in enumerate(base.yards[:3]):
        towers=Counter(_sector(yard,p) for p,_,_ in base.guns
                       if min(base.yards,key=lambda y:dist(y,p))==yard)
        threats=Counter(_sector(yard,p) for p,_,_ in base.threats if dist(yard,p)<=24)
        row={'各向炮塔数':dict(towers),'邻近可见威胁数':dict(threats.most_common(4))}
        for air,label in enumerate(('对地缺口','防空缺口')):
            gaps=[name for name,p in _ring(yard) if not base.coverage(p,air)]
            row[label]='全部' if len(gaps)==8 else '、'.join(gaps) or '无'
        out['主基地' if n==0 else '分基地'+str(n)]=row
    return out


def home_sites(s,product,cells):
    # Narrow the retry pool *before* sorting by past failures. Otherwise one
    # failed home placement can send a gun to the far end of an allied base.
    if (product not in GUNS and not fort(product)) or not cells:
        return cells
    yards=[u['cell'] for u in s.get('objects',()) if u.get('side')==0 and u.get('cell')
           and (u.get('hp') or 0)>0 and (u.get('yard') or u.get('type') in YARDS)]
    if not yards:
        return cells
    local=[c for c in cells if any(dist(c,y)<=20 for y in yards)]
    if local:
        return local
    # A genuine forward factory or refinery can also need protection.
    assets=_Base(s).assets
    return [c for c in cells if any(dist(c,p)<=8 for p,w in assets if w==2)]


def choose_defense(s,product,direction,cells):
    """Return a supplied legal cell or None to defer to normal placement."""
    gun=(7,0,0) if fort(product) else GUNS.get(product)
    if not gun or not cells:
        return None
    base=_Base(s)
    if not base.yards:
        return None
    needs=list(base.needs(gun))
    # Once most approaches are covered, explicitly close the remaining
    # bearings reported to the model instead of chasing tiny marginal gains.
    gaps=[]
    for yard in base.yards:
        for air in (0,1):
            if gun[air]:
                missing=[p for _,p in _ring(yard) if not base.coverage(p,air)]
                if len(missing)<=3:
                    gaps.extend((p,air) for p in missing)
    threats=[(p,a,w/(1+base.coverage(p,a))) for p,a,w in base.threats if gun[a]]
    wanted=DIRECTIONS.index(direction)*pi/4 if direction in DIRECTIONS else None

    def score(c):
        yard=min(base.yards,key=lambda p:dist(p,c))
        angle=_angle(yard,c)
        preference=0 if wanted is None else 1.2*cos(angle-wanted)+2.5*(_sector(yard,c)==direction)
        # Saturate a crowded sector. A mass of enemies can justify another
        # tower but should never justify blocking the vehicle factory door.
        pressure=0
        for p,air,weight in threats:
            if dist(yard,p)>32 and dist(c,p)>gun[air]+5:
                continue
            if _covers(gun,c,p,air):
                pressure+=9*weight
            elif dist(c,p)<dist(yard,p) and dist(c,p)>gun[air]:
                pressure+=4*weight*max(0,cos(_angle(yard,p)-angle))
        gain=0
        for p,air,v in needs:
            distance=dist(c,p)
            if gun[2]<=distance<=gun[air]:
                gain+=v*min(1,.25+(gun[air]-distance)*.5)
        if gun[0] and gun[1]:
            gain*=.65
        overlap=sum(max(0,7-dist(c,p))*(1.6 if any(gun[a] and g[a] for a in (0,1)) else .5)
                    for p,g,_ in base.guns)
        gap=min(dist(c,p) for p,_ in base.assets)
        door=min((dist(c,p) for p in base.exits),default=99)
        # Actual threat and new firing arcs outweigh the model's preferred
        # bearing when that bearing is already defended.
        closed=sum(_covers(gun,c,p,air) for p,air in gaps)
        return (min(16,gain)+min(18,pressure)+preference-overlap+7*closed
                -max(0,4.5-door)*10-max(0,gap-6)*1.4
                -max(0,dist(c,yard)-12)*.25)

    # Some map rules enable building off allies. Do not develop their base
    # while legal firing positions remain around any of our own yards.
    local=[c for c in cells if any(dist(c,y)<=20 for y in base.yards)]
    return max(local or cells,key=score)
