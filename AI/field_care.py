"""Local building wrench and retrieval of injured veterans. No friendly fire."""
from dataclasses import dataclass
from functools import lru_cache
from math import dist

from assault_roster import is_naval
from mission_intel import YARDS
from player_tools import ready
from unit_roles import profile
from upgrade_slots import mo_rules
from urban_guard import clear


@lru_cache(maxsize=None)
def _healer(t):
    # Rules tell us the kind of injury, never whether the weapon is active.
    # The engine's real-time can_heal remains mandatory even for IFV crews.
    rules=mo_rules()
    spec=rules.get(t.lower(),{})
    key='weapon2' if t in ('FV','AMC','TENGU','STING') else 'primary'
    weapon=rules.get(spec.get(key),{})
    warhead=rules.get(weapon.get('warhead'),{})
    if spec.get('harvester')=='yes' or warhead.get('affectsenemies')!='no':
        return None
    try:
        if int(weapon.get('damage',0))>=0:
            return None
        return {'organic':0,'repairmechanical':1,'repairmechanicalreju':1}.get(weapon.get('warhead'))
    except (TypeError,ValueError):
        return None


def _idle(u):
    return (u.get('mission') in (5,11) and not u.get('target') and not u.get('moving')
            and not u.get('TargetInRange') and not u.get('destination') and not u.get('deployed')
            and not u.get('bunker_id') and not u.get('iron_curtain_frames'))


def _elite(u):
    return (u.get('Rank') or 0)>=2 or (u.get('Experience') or 0)>=200


def _funds(s,orders):
    money=s.get('money') or 0
    for row in s.get('commitments') or ():
        prices=[row.get('balance')]+[v for _,v in row.get('tail',())]
        if any(type(v)!=int or v<0 for v in prices):
            return 0
        money-=sum(prices)
    if any(a.get('op')=='queue' for a in orders):
        costs={t['type']:t.get('cost') for t in s.get('buildable',())}
        for a in orders:
            if a.get('op')=='queue':
                price=costs.get(a.get('product'))
                if type(price)!=int or price<=0:
                    return 0
                money-=price*a.get('count',1)
    return money


@dataclass
class Care:
    unit:int
    target:int
    patient:int
    frame:int
    health:int
    progress:int


class FieldCare:
    def __init__(self):
        self.key=None
        self.frame=-1
        self.jobs={}
        self.wait={}
        self.wrench={}
        self.next_scan=0
        self.own={}
        self.recoveries=0
        self.damage=[]
        self.repairing=0

    @property
    def reserved(self):
        return {i for j in self.jobs.values() for i in (j.unit,j.patient)}

    @property
    def targets(self):
        return {j.target for j in self.jobs.values()}

    def summary(self):
        if not (self.damage or self.repairing or self.jobs or self.recoveries):
            return {}
        return dict(待修建筑=len(self.damage),实测维修中=self.repairing,
                    伤员照护中=len(self.jobs),照护期间实测恢复满血=self.recoveries)

    def observe(self,s):
        key=s.get('session'),s.get('house')
        now=s['frame']
        if key!=self.key or now<self.frame or not ready(s):
            self.__init__()
            if not ready(s):
                return
        self.key,self.frame=key,now
        self.own={u['id']:u for u in s['objects'] if u.get('side')==0 and not u.get('shared')
                  and not u.get('constructing') and not u.get('MindControlled')
                  and not u.get('mind_controlled') and u.get('cell') and (u.get('hp') or 0)>0
                  and (u.get('max') or 0)>0}
        self.wait={i:t for i,t in self.wait.items() if t>now}
        self.wrench={i:t for i,t in self.wrench.items() if i in self.own and t>now}
        self.damage=[]
        self.repairing=0
        for u in self.own.values():
            if u['kind']!=3 or u['hp']>=u['max'] or u.get('mission') in (16,18,19):
                continue
            if u.get('repairing') is True:
                self.repairing+=1
            elif u.get('can_repair') is True and u.get('repairing') is False:
                self.damage.append(u)
        for i,j in list(self.jobs.items()):
            patient=self.own.get(j.patient)
            if not patient or j.unit not in self.own or j.target not in self.own:
                self.jobs.pop(i)
            elif patient['hp']>=patient['max']:
                self.recoveries+=1
                self.jobs.pop(i)
            elif patient['hp']>j.health:
                j.progress=now
                j.health=patient['hp']
            elif now-j.progress>=320 or now-j.frame>=960 or patient.get('bunker_id'):
                self.jobs.pop(i)
                self.wait[j.unit]=self.wait[j.patient]=now+480

    def receipt(self,orders,ack,frame):
        codes=ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if n<len(codes) and codes[n]=='Ok':
                continue
            for i in a.get('units',()):
                if a.get('op')=='repair' and i in self.wrench:
                    self.wrench[i]=max(self.wrench[i],frame+240)
                j=self.jobs.get(i)
                if j and j.frame==frame and j.target==a.get('target'):
                    self.jobs.pop(i)
                    self.wait[i]=self.wait[j.patient]=frame+240

    def advance(self,s,protected=(),blocked=(),orders=(),limit=8):
        if self.frame!=s['frame'] or self.key!=(s.get('session'),s.get('house')):
            self.observe(s)
        if not ready(s):
            return []
        busy=set(protected)
        for a in orders:
            busy.update(a.get('units',()))
            if a.get('target') is not None:
                busy.add(a['target'])
        for i,j in list(self.jobs.items()):
            if j.unit in busy or j.target in busy:
                self.jobs.pop(i)
        limit=min(limit,32-len(orders),3)
        if limit<=0 or self.frame<self.next_scan or not self.own:
            return []
        self.next_scan=self.frame+24
        extra=[]
        cash=0 if s.get('_player_reserve') else _funds(s,orders)
        # The repair command toggles. Only an explicitly idle, repairable,
        # damaged building may be clicked. Never repeat on command acceptance.
        budget=min(2, max(0,cash//200-self.repairing))
        if budget:
            damaged=sorted((u for u in self.damage if u['id'] not in busy and u['id'] not in self.wrench),
                           key=lambda u:(u['type'] not in YARDS,u['hp']/u['max'],u['id']))
            ids=[u['id'] for u in damaged[:budget]]
            if ids:
                extra.append(dict(op='repair',units=ids))
                self.wrench.update({i:self.frame+160 for i in ids})
        if len(extra)>=limit or len(self.jobs)>=3:
            return extra
        busy.update(self.reserved|self.targets|self.wait.keys())
        available=[u for i,u in self.own.items() if i not in busy]
        bays=[u for u in available if u['kind']==3 and u['type']=='NADPT' and u.get('Online',1)
              and u.get('mission') not in (16,18,19) and cash>=600]
        idle=[u for u in available if u['kind'] in (0,1) and _idle(u)]
        helpers=[u for u in idle if u.get('can_heal') is True and _healer(u['type']) is not None
                 and u.get('Ammo',-1)!=0]
        homes=[u for u in available if u['kind']==3 and u['type'] in YARDS
               and u.get('mission') not in (16,18,19)]
        if not (helpers or bays or homes):
            return extra
        hazards=[(u['cell'],7) for u in s['objects'] if u.get('side')==2
                 and u.get('cell') and (u.get('hp') or 0)>0]
        patients=[u for u in idle if u['hp']<u['max'] and not u.get('PassengerCount')
                  and (_elite(u) or u['hp']*4<=3*u['max'])
                  and not u.get('can_heal') and not profile(u['type']).air
                  and not is_naval(u['type']) and 'miner' not in profile(u['type']).roles
                  and (u['kind']==0 or 'special' not in profile(u['type']).roles)]
        patients.sort(key=lambda u:(not _elite(u),u['hp']/u['max'],-profile(u['type']).cost))
        for p in patients:
            if len(extra)>=limit or len(self.jobs)>=3:
                break
            candidates=[]
            for h in helpers+(bays if p['kind']==1 else []):
                if h['id'] in busy or h['kind']!=3 and _healer(h['type'])!=p['kind']:
                    continue
                gap=dist(p['cell'],h['cell'])
                if gap<=(24 if h['kind']==3 else 12) and clear(p['cell'],h['cell'],hazards):
                    candidates.append((gap,h['id'],h))
            if not candidates:
                # Retrieve only a badly wounded, idle veteran. Don't divert
                # a member of the main column, an elite on duty or a scout.
                if not _elite(p) or p['hp']*3>p['max']:
                    continue
                home=min((h for h in homes if h['id'] not in busy
                          and clear(p['cell'],h['cell'],hazards)),
                         key=lambda h:dist(p['cell'],h['cell']),default=None)
                if not home or not 10<dist(p['cell'],home['cell'])<=40:
                    continue
                op,unit,target='move_to_object',p['id'],home['id']
            else:
                _,_,helper=min(candidates)
                if helper['kind']==3:
                    op,unit,target='enter',p['id'],helper['id']
                else:
                    op,unit,target='heal',helper['id'],p['id']
            self.jobs[unit]=Care(unit,target,p['id'],self.frame,p['hp'],self.frame)
            extra.append(dict(op=op,units=[unit],target=target))
            busy.update((unit,target))
        return extra
