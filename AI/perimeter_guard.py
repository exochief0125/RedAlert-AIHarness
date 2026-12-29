"""Spend surplus cash on missing firing arcs using the existing Defense lane."""
from collections import Counter
from math import dist

from build_policy import building_advice
from defense_layout import GUNS, _covers, _ring
from mission_intel import YARDS
from placement import relative
from player_tools import ready
from upgrade_slots import mo_rules

# Only guns whose primary job is direct damage. The smoke turret and warp
# node are not substitutes for interceptors, despite having weapon ranges.
INF = {'GAPILL','GACPIL','NALASR','NAFTUR','FASONI','YAGGUN','YABALL','ATESLA','YARAIL','TESLA','GAHYBR'}
HEAVY = {'GTGCAN','NAHAMM','YAHADE','FACOMP','GAHYBR'}
ARMOR = HEAVY | {'GAGUN','ATESLA','TESLA','YARAIL','YAPSYT','YABALL','FARAIL'}
AIR = {t for t,r in GUNS.items() if r[1]}
ROLES = (INF,ARMOR,AIR)
WEAPONS = INF | ARMOR | AIR
TITLES = ('反步','反甲','防空')


def _value(row,key,default=0):
    try:
        return int(row.get(key,default))
    except (TypeError,ValueError):
        return default


def _budget(s,player,orders,rules,offers):
    """Keep the entire current batch and replenishment plan affordable."""
    def cost(t):
        return _value(offers.get(t,{}),'cost',_value(rules.get(t.lower(),{}),'cost',2000))
    def draw(t):
        return max(0,-_value(rules.get(t.lower(),{}),'power'))
    cash=s.get('money',0)-s.get('_outpost_reserve',0)
    power=s.get('power')
    spare=power[0]-power[1] if power else 0
    for item in s.get('commitments') or ():
        quotes=[item.get('balance')]+[price for _,price in item.get('tail',())]
        if any(type(p)!=int or p<0 for p in quotes):
            return 0,0
        cash-=sum(quotes)
    for line,head in s.get('factories',{}).items():
        t=head.get('type')
        if t and line=='Building':
            spare-=draw(t)
        if t and s.get('commitments') is None and not head.get('ready'):
            cash-=cost(t)*max(1,head.get('queued',1))
    for a in orders:
        if a['op']=='queue':
            t=a['product']
            cash-=cost(t)*a.get('count',1)
            if offers.get(t,{}).get('lane')=='Building' or rules.get(t.lower(),{}).get('buildcat'):
                spare-=draw(t)
    waiting=player.staged if orders and getattr(player,'staged',None) else getattr(player,'tail',{})
    for rows in waiting.values():
        cash-=sum(cost(t)*n for t,n in rows)
    return cash,spare


def _sector(yard,buildings,threats,options):
    """Measure local shortfalls at incoming contacts and across the yard ring."""
    guns=[u for u in buildings if u['type'] in WEAPONS]
    active=[u for u in guns if u.get('Online',1) and not u.get('constructing')]
    if len(guns)>=min(11,6+(len(threats)+4)//5):
        return
    pressure=Counter()
    for role,p in threats:
        direction=relative(yard,p)
        cover=sum(u['type'] in ROLES[role] and _covers(GUNS[u['type']],u['cell'],p,int(role==2))
                  for u in active)
        pressure[role,direction]+=1/(1+cover)
    counts=Counter(u['type'] for u in guns)
    missing=[]
    for role,types in enumerate(ROLES):
        n=sum(counts[t] for t in types)
        gaps=[d for d,p in _ring(yard) if not any(
            u['type'] in types and _covers(GUNS[u['type']],u['cell'],p,int(role==2))
            for u in active)]
        need,direction=max(((v,d) for (r,d),v in pressure.items() if r==role),default=(0,'就近'))
        # First cover multiple ground approaches before committing to a high
        # power battery. Escalate on actual contacts, not the size of our bank.
        extra=1+int(need/4) if need>=1 else 0
        target=(3,1,1)[role]+min((4,3,2)[role],extra)
        if (not gaps and need<2) or n>=target:
            continue
        if not need and n:
            direction=gaps[0]
        score=(45,28,24)[role]-10*n+min(150,need*30)
        for t,(cost,power) in options.items():
            if t not in types:
                continue
            heavy=t in HEAVY
            if heavy and (not n and any(k in ARMOR-HEAVY for k in options)
                          or sum(counts[k] for k in HEAVY)>=2):
                continue
            bonus=0
            if need>=2 and t in INF & ARMOR:
                bonus+=10
            if role==1 and n and heavy:
                bonus+=16
            if role==2 and need>=2 and t=='GAHYPE':
                bonus+=12
            missing.append((score+bonus-cost/250-power/30-3*counts[t],t,direction,role))
    if missing:
        return max(missing)


def _select(s,rules,options):
    buildings=[u for u in s['objects'] if u['side']==0 and u['kind']==3 and u.get('cell')
               and not u.get('shared') and (u.get('hp',0)>0 or u.get('constructing'))]
    yards=[]
    for u in buildings:
        if ((u.get('yard') or u['type'] in YARDS) and not u.get('constructing')
                and all(dist(u['cell'],p)>20 for p in yards)):
            yards.append(u['cell'])
    candidates=[]
    for yard in yards:
        def local(p):
            return dist(p,yard)<=20 and min(yards,key=lambda y:dist(y,p))==yard
        nearby=[u for u in buildings if local(u['cell'])]
        assets=[yard]+[u['cell'] for u in nearby if
                        rules.get(u['type'].lower(),{}).get('factory')
                        or rules.get(u['type'].lower(),{}).get('refinery')=='yes']
        contacts=[]
        for u in s['objects']:
            if (u['side']!=2 or u['kind'] not in (0,1,2) or not u.get('cell')
                    or u.get('hp',0)<=0 or u.get('shared')):
                continue
            row=rules.get(u['type'].lower(),{})
            role=2 if row.get('consideredaircraft')=='yes' else u['kind']
            if min(dist(u['cell'],p) for p in assets)<=24:
                contacts.append((role,u['cell']))
        choice=_sector(yard,nearby,contacts,options)
        if choice:
            candidates.append(choice)
    return max(candidates,default=None)


class PerimeterGuard:
    def __init__(self):
        self.session=None
        self.frame=-1
        self.pending=None
        self.retry={}
        self.status=''

    def receipt(self,orders,ack,frame):
        if not self.pending or self.pending[0]!=frame:
            return
        _,t,direction=self.pending
        statuses=ack.get('statuses',[])
        if not any(a['op']=='queue' and a.get('product')==t and status=='Ok'
                   for a,status in zip(orders,statuses)):
            self.retry[t]=frame+240
            self.pending=None

    def advance(self,s,player,blocked=(),orders=()):
        now=s['frame']
        seat=s.get('session'),s.get('house')
        if seat!=self.session or now<self.frame:
            self.__init__()
            self.session=seat
        self.frame=now
        self.status=''
        if (not ready(s) or blocked or s.get('_player_active') or s.get('_player_reserve') or len(orders)>=28
                or s.get('money',0)<8000):
            return []
        placement=player.placement
        placement.sync(s)
        head=s.get('factories',{}).get('Defense',{}).get('type')
        if self.pending:
            start,t,direction=self.pending
            if head==t:
                placement.plans.setdefault('Defense',(t,direction))
            elif not head and now-start<96:
                return []
            elif not head:
                self.retry[t]=now+144
            self.pending=None
        if head or 'Defense' in placement.plans or 'Defense' in placement.staged:
            return []
        offers={o['type']:o for o in s.get('buildable',())}
        def defensive(t):
            return t in GUNS or offers.get(t,{}).get('lane')=='Defense'
        if any(defensive(t) for t in s.get('reserved_buildings',())) or any(
                a['op'] in ('queue','cancel','pause','place') and defensive(a.get('product')) for a in orders):
            return []
        pool={t for t,o in offers.items() if t in WEAPONS and o.get('lane')=='Defense'
              and o.get('kind',3)==3 and self.retry.get(t,0)<=now}
        if not pool:
            return []
        rules=mo_rules()
        cash,spare=_budget(s,player,orders,rules,offers)
        if cash<8000:
            return []
        options={}
        for t in pool-building_advice(s).keys():
            row=rules.get(t.lower(),{})
            cost=_value(offers[t],'cost',_value(row,'cost'))
            draw=max(0,-_value(row,'power'))
            if row and cost>0 and cash-cost>=7500 and (not draw or spare>=draw):
                options[t]=(cost,draw)
        choice=_select(s,rules,options) if options else None
        if not choice:
            return []
        _,t,direction,role=choice
        placement.plans['Defense']=(t,direction)
        self.pending=(now,t,direction)
        self.status=f'{direction}补{TITLES[role]}防御 {t}'
        return [dict(op='queue',product=t,units=[])]
