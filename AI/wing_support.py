"""Air assaults by factory-built aircraft. Run alongside, never instead of, pad sorties."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import dist
from statistics import median_low

from air_sortie import INDUSTRY, strike_candidate
from assault_roster import aircraft_targets
from bot_rules import PAD_AIRCRAFT
from defense_layout import GUNS
from economy import MINERS
from force_plan import building_hit
from player_tools import ready
from raid_target import TYPES, eligible_structure
from unit_roles import profile
from upgrade_slots import mo_rules


@lru_cache(maxsize=512)
def eligible(t):
    """The caller must also check this seat's live price, kind and vehicle lane."""
    rules=mo_rules()
    code=t.lower()
    r=rules.get(code,{})
    # DIVER dies via the DiverKill animation, not a conventional Suicide tag.
    return bool(r.get('consideredaircraft')=='yes' and code in rules.get('vehicletypes',{}).values()
                and r.get('techlevel','').isdigit() and 0<int(r['techlevel'])<=10
                and r.get('prerequisite') and 'ailock' not in r['prerequisite']
                and r.get('buildlimit','0') in ('','0') and r.get('passengers','0')=='0'
                and r.get('primary') and t not in PAD_AIRCRAFT and t!='DIVER'
                and not r.get('dock') and r.get('selectable')!='no' and not r.get('fakeof')
                and not any(r.get(k)=='yes' for k in ('suicide','airportbound','spawned','naval'))
                and not profile(t).roles & {'special','support','scout'}
                and aircraft_targets(t)[0] and profile(t).cost>0)


def _idle(u):
    # VERA can keep Mission::Move and moving=1 at the exact destination
    # for hovering units. Never take over an actual flight to another cell.
    if u.get('target') or u.get('Ammo')==0 or u['hp']*2<(u.get('max') or 1):
        return False
    if u.get('mission')==2 or u.get('moving'):
        return bool(u.get('destination') and tuple(u['destination'])==tuple(u['cell']))
    return u.get('mission') in (None,0,5,11,13,255)


def _risk(a,b,flak):
    """Visible flak on the approach, including guns passed before the target."""
    x,y=a
    dx,dy=b[0]-x,b[1]-y
    length=max(1,dx*dx+dy*dy)
    score=0
    for (u,v),radius,weight in flak:
        f=min(1,max(0,((u-x)*dx+(v-y)*dy)/length))
        if (x+dx*f-u)**2+(y+dy*f-v)**2 <= radius**2:
            score+=weight
    return score


def _aim(code,team,foes,plan,wave):
    center=tuple(median_low(u['cell'][axis] for u in team) for axis in range(2))
    anchor=wave.get('cell') or (plan.get('area') or {}).get('center')
    focus=wave.get('id') or plan.get('target')
    if not anchor and focus:
        anchor=next((u['cell'] for u in foes if u['id']==focus),None)
        if not anchor:return
    flak=[]
    for u in foes:
        t=u['type']
        if t in GUNS and GUNS[t][1]:
            flak.append((u['cell'],GUNS[t][1]+1,2))
        elif u['kind']!=3 and 'aa' in profile(t).roles:
            flak.append((u['cell'],9,1))
    siege='siege' in profile(code).roles
    choices=[]
    for e in foes:
        t=e['type']
        if not strike_candidate(code,e) or anchor and dist(anchor,e['cell'])>20:
            continue
        if e['kind']==3:
            if not eligible_structure(t):continue
            if code=='DISK' and t in TYPES['power']|TYPES['refinery']:
                value=10
            elif siege or building_hit(code)>=30:
                if t in TYPES['yard']|TYPES['factory']:value=10
                elif mo_rules()[t.lower()].get('superweapon'):value=9
                elif t in INDUSTRY|TYPES['tech']:value=8
                elif t in TYPES['power'] or t in GUNS:value=6
                else:continue
            else:continue
        elif siege or t in MINERS or profile(t).roles & {'special','scout'}:
            continue
        elif e['kind']==1 and not profile(t).air and ('armor' in profile(code).roles or code=='WOLF'):
            value=8 if profile(t).tier>=2 else 5
        elif e['kind']==0 and 'inf' in profile(code).roles and profile(t).tier>=2:
            value=5
        elif profile(t).air and 'aa' in profile(code).roles:
            value=8
        else:
            continue
        risk=_risk(center,e['cell'],flak)
        if risk>=min(6,len(team)):continue
        choices.append((risk,-int(e['id']==focus),-value,dist(center,e['cell']),e['id'],e))
    if choices:return min(choices)[-1]


@dataclass
class Flight:
    code:str
    target:tuple
    frame:int
    received:bool=False


class WingSupport:
    """Aircraft hold an object order while it is progressing. Never issue orbit moves."""
    def __init__(self):
        self.session=None
        self.frame=-1
        self.scan=-1
        self.flights={}
        self.retry={}

    @property
    def reserved(self):
        return set(self.flights)

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses') or []
        for n,a in enumerate(orders):
            if a.get('op')!='attack':continue
            for i in a.get('units',()):
                flight=self.flights.get(i)
                if not flight or flight.frame!=frame or flight.target[0]!=a.get('target'):continue
                if n<len(statuses) and statuses[n]=='Ok':
                    flight.received=True
                else:
                    self.flights.pop(i)
                    self.retry[i]=frame+32

    def advance(self,s,priority,field,orders,limit=4):
        session=s.get('session'),s.get('house')
        frame=s['frame']
        if self.session!=session or frame<self.frame:
            self.__init__()
            self.session=session
        self.frame=frame
        standing=getattr(priority,'standing',None)
        if not ready(s) or field.hold or getattr(standing,'hold',False):
            self.flights.clear()
            return []
        busy={i for a in orders for i in a.get('units',())}
        busy.update(priority.reserved)
        busy.update(getattr(standing,'reserved',()))
        busy.update(getattr(priority,'delivered',()))
        busy.update(getattr(priority.attack,'members',()))
        busy.update(getattr(priority.returning,'reserved',()))
        busy.update(field.wave.members)
        busy.update(getattr(field.wave,'locks',()))
        busy.update(s.get('_committed',()))
        if frame<self.scan:
            for i in busy:self.flights.pop(i,None)
            return []
        self.scan=frame+16
        self.retry={i:until for i,until in self.retry.items() if frame<until}
        avoid={a.get('target') for a in orders if a.get('op') in ('capture','enter','plant_c4')}
        for name in ('special','support'):
            avoid.update(getattr(getattr(field,name,None),'targets',()))
        if priority.operation and priority.operation.target:
            avoid.add(priority.operation.target['id'])
        own={}
        foes={}
        for u in s['objects']:
            i=u['id']
            if (not u.get('cell') or not (u.get('hp') or 0)>0 or u.get('shared')
                    or u.get('constructing')):continue
            if (u['side']==0 and i not in busy and u['kind']==1 and eligible(u['type'])
                    and not u.get('deployed') and not u.get('PassengerCount')
                    and not ('mission' in u and u['mission'] is None and u.get('moving') is None)):
                own[i]=u
            elif u['side']==2 and i not in avoid:
                foes[i]=u
        for i,flight in list(self.flights.items()):
            u=own.get(i)
            e=foes.get(flight.target[0])
            if (not u or u['type']!=flight.code or not e
                    or (e['id'],e['type'],e.get('owner'))!=flight.target
                    or not strike_candidate(flight.code,e)):
                self.flights.pop(i)
                self.retry[i]=frame+32
            elif (frame-flight.frame >= (180 if flight.received else 64)
                    and u.get('target')!=e['id'] and _idle(u)):
                self.flights.pop(i)
        limit=min(limit,32-len(orders))
        plan=s.get('_doctrine') or {}
        if (limit<=0 or not foes or priority.active or s.get('_player_active')
                or plan.get('regroup') or getattr(getattr(standing,'direct',None),'active',False)):
            return []
        groups=defaultdict(list)
        for i,u in own.items():
            if i in self.flights or i in self.retry or not _idle(u):continue
            groups[u['type']].append(u)
        out=[]
        for code,units in sorted(groups.items()):
            if len(out)>=limit:break
            if len(units)<3:continue
            # A scattered survivor across the map does not complete a flight.
            local=max(([u for u in units if dist(u['cell'],c['cell'])<=14] for c in units),key=len)
            if len(local)<3:continue
            e=_aim(code,local,list(foes.values()),plan,field.wave.target or {})
            if not e:continue
            for start in range(0,len(local),64):
                if len(out)>=limit:break
                ids=[u['id'] for u in local[start:start+64]]
                for i in ids:self.flights[i]=Flight(code,(e['id'],e['type'],e.get('owner')),frame)
                out.append(dict(op='attack',units=ids,target=e['id']))
        return out
