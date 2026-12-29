"""A skirmish column has a fixed destination and a permanent per-unit order lease."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import dist
from statistics import median_low

from assault_roster import roster,assembly_points,airborne
from bot_rules import lane
from column_route import surface
from force_plan import ForcePlan,hull,BATCH,regular,SPECIALISTS,building_hit,CONTROL
from column_mix import Mix,pressures,demand
from wing_support import eligible as wing_type
from raid_target import TYPES,eligible_structure
from siege_supply import standoff
from strike_wave import StrikeWave,mobilizable
from unit_roles import profile
from upgrade_slots import mo_rules
from war_lessons import Sortie
from wave_muster import strength


SIZE=200
CHUNKS=(SIZE+63)//64
# Preferred shares only. A single missing tank must never veto a full column.
NEED={'装甲':48,'远炮':25,'反步':20,'反甲':25,'防空':18,'中高科技':60}


@lru_cache(maxsize=512)
def roles(t):
    p=profile(t)
    flags=set()
    if hull(t): flags.add('装甲')
    if standoff(t): flags.add('远炮')
    if p.tier>=2 and t!='SYNC': flags.add('中高科技')
    for key,name in [('inf','反步'),('armor','反甲'),('aa','防空')]:
        if key in p.roles: flags.add(name)
    return frozenset(flags)


@lru_cache(maxsize=512)
def fits(t,kind):
    u=dict(id=1,side=0,kind=kind,type=t,hp=1)
    rule=mo_rules().get(t.lower(),{})
    primary=rule.get('primary') or rule.get('weapon1')
    return (kind in (0,1) and rule.get('preventattackmove') not in ('yes','true','1')
            and primary not in (None,'','none','<none>') and not airborne(u)
            and mobilizable(u) and bool(roster({'objects':[u]})[0]))


def counts(units):
    return Counter(r for u in units for r in roles(u['type']))


def producible(a):
    """A capped gun may join, but must never impose a 12-gun minimum."""
    t=a['type']
    return (a.get('kind') in (0,1) and lane(a) in ('Infantry','Vehicle')
            and type(a.get('cost'))==int and a['cost']>0 and t not in SPECIALISTS
            and regular(t) and fits(t,a['kind'])
            and mo_rules().get(t.lower(),{}).get('buildlimit','0') in ('0',''))


class ColumnPlan(ForcePlan):
    """Keep serial lanes busy while the reserve is assembling, even during regroup."""
    def __init__(self):
        super().__init__()
        self.rotation=Mix()
        self.previous=Counter()
        self.last_style=''
        self.wings=set()
        self.since={}

    def report(self,wave):
        info=super().report(wave)
        if self.active and (selection:=self.rotation.report(self)):
            info['本波选兵']=selection
        return info

    def receipt(self,orders,ack):
        self.rotation.accept(self,orders,ack)
        super().receipt(orders,ack)
        self.since={t:f for t,f in self.since.items() if t in self.prefer}

    def _screen(self,s,cash):
        # Outside a real home defence crisis let the same planner compare tanks,
        # batteries and escort requests. The opening still has a front row.
        return super()._screen(s,cash) if self.emergency else None

    def steer(self,s,player,actions,formed=()):
        kept=super().steer(s,player,actions,formed)
        # Do not forget a model request before the current serial lot
        # drains. ForcePlan.receipt consumes it on an approved queue order.
        for a in actions:
            if isinstance(a,dict) and a.get('op')=='queue' and isinstance(a.get('product'),str):
                t=a['product']
                if t in self.prefer and t in self.rotation.candidates:
                    self.since.setdefault(t,self.frame)
                    self.prefer[t]=self.frame+2200
        return kept

    def observe(self,s):
        previous=(self.previous,self.last_style) if self.key is None else None
        super().observe(s)
        if previous is not None:self.previous,self.last_style=previous
        self.since={t:f for t,f in self.since.items() if t in self.prefer}
        self.hold=''
        self.kinds={a['type']:a.get('kind') for a in s['buildable']}
        self.candidates={a['type'] for a in s['buildable'] if producible(a)}
        self.wings={t for t,k in self.options.items() if k=='Vehicle'
                    and self.kinds[t]==1 and wing_type(t)}
        committed=set(s.get('_committed',()))
        reserve=[u for u in self.unit.values() if u.get('kind') in (0,1)
                 and u['id'] not in committed and not u.get('shared')
                 and mobilizable(u) and fits(u['type'],u['kind'])]
        self.mix=counts(reserve)
        self.uncommitted=Counter(u['type'] for u in reserve)
        self.rotation.observe(self,s)
        s['_column_escort']=tuple(dict.fromkeys((*self.doctrine.get('prefer',()),*self.rotation.package)))

    def _air_lot(self,p,budget):
        # Independent factory wings must not starve the ground offensive.
        # Count live and already queued aircraft, not just one sighting.
        if (not self.wings or self.emergency or self.mix['装甲']<BATCH or
                sum(self.uncommitted.values())<20 or p['flak']>=5 or
                self.doctrine.get('regroup') or self.threat['aa']>self.mix['防空']):return
        history=self.rotation.recent['Vehicle']
        if any(t in self.wings for t in list(history)[-3:]):return
        ground=sum(self.uncommitted.values())
        if self.artillery and self.mix['远炮']<BATCH and ground>=40:return
        # After arming the ground column, fund a larger wing on a clear front.
        air_focus=bool(self.wings.intersection(self.rotation.package))
        expand=air_focus and self.assault and p['flak']<2 and self.mix['装甲']>=20 and budget>20000
        capacity=BATCH*(1+int(p['flak']<3)+int(expand)+int(expand and ground>=100))
        if sum(self.stock[t] for t in self.wings)>=capacity:return
        available=[t for t in self.wings if self.prices[t]*BATCH<=budget
                   and (self.stock[t]<3 or expand and t in self.rotation.package)]
        if not available:return
        def key(t):
            return (t in self.prefer or t in self.doctrine.get('prefer',()),
                    self.rotation.issued[t]==0,-self.stock[t],'siege' in profile(t).roles and (self.assault or not p['armor']),
                    t in self.rotation.package,demand(t,p),building_hit(t),t)
        return max(available,key=key)

    def _choose(self,line,rates,budget,army):
        from force_styles import composition_score,style_weights
        pool=[t for t in self.candidates if self.options[t]==line
              and self.prices[t]*BATCH<=budget and (t!='SYNC' or self.uncommitted[t]<BATCH)]
        if not pool:
            if line=='Infantry' and self.uncommitted['SYNC']>=BATCH and 'SYNC' in self.options:
                return None
            return super()._choose(line,rates,budget,army)
        pressure=pressures(self)
        history=self.rotation.recent[line]
        factors=self.rotation.bias(self,line,pool,pressure)
        weights=style_weights(self,pool,BATCH)
        garrison=sum(self.uncommitted.values())
        # Size each specialist group against the current force. A missing
        # structure weapon is a reason to escort it, not discard its request.
        control=sum(self.uncommitted[t] for t in CONTROL)
        control_goal=min(20,5+5*(garrison//75)+5*int(pressure['armor']>=15))
        can_breach=any(building_hit(t)>=12 for t in pool)
        def requested(t):
            return t in self.doctrine.get('prefer',()) and t not in self.filled or t in self.prefer
        if line=='Vehicle' and (fly:=self._air_lot(pressure,budget)):
            if requested(fly) or (history and not any(requested(t) and not self.rotation.issued[t] for t in pool)):
                return fly
        def rank(t):
            perks=roles(t)
            deficit=sum(max(0,1-self.mix[k]/NEED[k]) for k in perks if k!='中高科技')
            advanced=profile(t).tier
            screen='装甲' in perks
            gun='远炮' in perks
            need=0
            if line=='Vehicle':
                if screen and self.mix['装甲']<max(NEED['装甲'],self.mix['远炮']*1.4):
                    need=3
                if gun and self.mix['远炮']<max(NEED['远炮'],self.mix['装甲']*.4):
                    need=4 if self.mix['装甲']>=10 else 2
            if '防空' in perks:
                if self.threat['aa']>self.mix['防空']:
                    need=5
                elif self.mix['防空']<NEED['防空']:
                    need=max(need,1)
            wanted=requested(t)
            share=(1+rates[t]+15*advanced+12*wanted)/(BATCH+self.uncommitted[t])
            if line=='Vehicle' and screen:
                # High hit points and building damage per production frame.
                share*=min(3,(hull(t)+building_hit(t)*12)/max(1,self.prices[t])+.45)
            if line=='Infantry' and self.uncommitted[t]>=40:
                share*=.2/(1+(self.uncommitted[t]-40)/10)
            if t=='SYNC':
                share*=.12
            advanced_gap=advanced>=2 and self.mix['中高科技']<NEED['中高科技']
            score=composition_score(share,deficit,advanced_gap,weights[t],need)*factors[t]
            if t in CONTROL:
                score*=.06 if control>=control_goal else 2.8 if garrison>=15 else .25
            elif line=='Infantry' and can_breach:
                if building_hit(t)>=12:score*=1.35
                elif self.uncommitted[t]>=20 and demand(t,pressure)<.45:score*=.32
            if t=='TELE' and self.mix['装甲']>=BATCH and (self.assault or pressure['armor']):
                score*=1.8
            if gun and not self.emergency and self.mix['远炮']<BATCH and self.mix['装甲']>=10:score*=1.8
            if not building_hit(t) and not gun and not screen and t not in CONTROL:
                # Virus, desolators and terror drones are excellent against
                # their targets but not substitutes for the breaching line.
                targets=sum(pressure[r] for r in ('inf','armor','aa') if r in profile(t).roles)
                useful=BATCH+min(20,targets/3)
                score*=min(1,useful/max(1,self.uncommitted[t]))**2
            if t=='DRON' and self.mix['装甲']<max(10,self.uncommitted[t]*2):
                score*=.4
            # A first legitimate model request receives a real lot. Repeated
            # mentions cannot monopolise a serial line or displace counters.
            fresh=wanted and not self.rotation.issued[t]
            if wanted and t not in list(history)[-2:]:score*=1.6
            if t in CONTROL and control>=control_goal:fresh=False
            if t in CONTROL and garrison<10:fresh=False
            urgent=3 if need==5 else 2 if line=='Vehicle' and screen and self.mix['装甲']<BATCH else int(fresh)
            return (urgent,-self.since.get(t,self.frame) if fresh and urgent==1 else 0,score,advanced,t)
        return max(pool,key=rank)


@dataclass(frozen=True)
class OrderLock:
    serial:int
    cell:tuple


class Column:
    front=None
    def __init__(self,s,serial,team,target):
        self.target=dict(target,cell=list(target['cell']))
        self.order=OrderLock(serial,tuple(target['cell']))
        self.types={u['id']:u['type'] for u in team}
        self.members=set(self.types)
        self.quality=strength(team)
        self.tracker=Sortie(s,self)
        self.seen=s['frame']


class MassWave(StrikeWave):
    def __init__(self,grid):
        super().__init__(grid)
        self.columns=[]
        self.locks={}
        self.serial=0
        self.targets={}
        self.available=0
        self.mix=Counter()
        self.gathered=0
        self.regather={}
        self.progress={}
        self.hint=None
        self.pending_launch=False
        self.issued=[]

    def _choose_target(self,s,book,center,protected):
        # Only the next wave is allowed to read refreshed strategy/contacts.
        candidates={i:u for i,u in book.contacts.items() if u.get('side')==2}
        candidates.update({u['id']:dict(u,current=True) for u in s['objects']
                           if u['side']==2 and u.get('kind')==3 and u.get('cell') and u.get('hp',0)>0
                           and not u.get('constructing')})
        sites=[u for i,u in candidates.items() if i not in protected and eligible_structure(u['type'])]
        if not sites:
            return
        plan=s.get('_doctrine') or {}
        area=self.hint or (plan.get('area') or {}).get('center')
        main=TYPES['yard']|TYPES['factory']|TYPES['barracks']
        bases=[u for u in sites if u['type'] in main]
        def key(u):
            p=u['cell']
            desired=(area and dist(p,area)<=18) or u['id']==plan.get('target')
            close=sum(1 for v in bases if dist(v['cell'],p)<=12 and v.get('owner')==u.get('owner'))
            # Adjacent enemy bases often lie in the same 18-cell sector.
            # Follow the model's actual anchor within that sector.
            return (not bool(desired),not u.get('current'),dist(p,area) if desired and area else 0,-close,
                    u['type'] not in TYPES['yard'],u['type'] not in TYPES['factory'],
                    dist(center,p),u['id'])
        return min(bases or sites,key=key)

    def _assemble(self,s,book,busy,limit):
        pool,_=roster(s,busy|self.locks.keys())
        free={u['id']:u for u in pool if u.get('cell') and fits(u['type'],u['kind']) and mobilizable(u)}
        self.available=len(free)
        self.gathered=0
        self.mix=Counter()
        self.waiting='集结中'
        if not free:
            return []
        # The median follows a distributed rally. No idle, target or 36-cell
        # yard test: soldiers leaving a door and firing guards still count.
        middle=tuple(median_low(axis) for axis in zip(*(u['cell'] for u in free.values())))
        centers=[middle]+[tuple(c) for c in assembly_points(s)]
        # A median between distant outposts may be unoccupied or even water.
        centers.append(tuple(min(free.values(),key=lambda u:dist(u['cell'],middle))['cell']))
        center=max(centers,key=lambda c:sum(dist(c,u['cell'])<=30 for u in free.values()))
        local=[u for u in free.values() if dist(center,u['cell'])<=30]
        self.gathered=len(local)
        self.mix=counts(local)
        if len(local)<SIZE:
            if len(free)>=SIZE//2 and len(free)>len(local):
                return self._rally(s,center,free,limit)
            return []
        target=self._choose_target(s,book,center,busy)
        if not target:
            self.waiting='侦察敌方基地'
            return []
        if limit<CHUNKS:
            self.waiting='等待整批下令'
            return []
        # Preserve tanks and guns, then prefer actual structural firepower
        # over a high-tech rifle or control weapon with zero building damage.
        def rank(u):
            t=u['type']
            return (not (hull(t) or standoff(t)),building_hit(t)<12,
                    -min(60,building_hit(t)),-profile(t).tier,-u['hp'],dist(u['cell'],center),u['id'])
        local.sort(key=rank)
        chosen={}
        mix=Counter()
        for k,n in NEED.items():
            for u in local:
                if mix[k]>=n or len(chosen)>=SIZE: break
                if k in roles(u['type']) and u['id'] not in chosen:
                    chosen[u['id']]=u
                    mix.update(roles(u['type']))
        # Carry the new composition onto the battlefield too. Otherwise a
        # surplus of high structure damage infantry strands all the escorts.
        selected=Counter(u['type'] for u in chosen.values())
        for code in s.get('_column_escort',()):
            if len(chosen)>=SIZE:break
            for u in local:
                if selected[code]>=BATCH or len(chosen)>=SIZE:break
                if u['type']==code and u['id'] not in chosen:
                    chosen[u['id']]=u
                    selected[code]+=1
        # Keep the same firepower bands. Within each one prefer the least
        # represented combat type to the hundredth copy of a single rifle.
        remaining=defaultdict(list)
        for u in local:
            if u['id'] not in chosen:remaining[u['type']].append(u)
        by_type={t:iter(team) for t,team in remaining.items()}
        while len(chosen)<SIZE and by_type:
            code=min(by_type,key=lambda t:(not (hull(t) or standoff(t)),building_hit(t)<12,
                                             selected[t]//BATCH,-profile(t).tier,-building_hit(t),t))
            u=next(by_type[code],None)
            if u is None:
                del by_type[code]
                continue
            chosen[u['id']]=u
            selected[code]+=1
        self.serial+=1
        col=Column(s,self.serial,list(chosen.values()),target)
        self.columns.append(col)
        self.targets[self.serial]=col.target
        self.locks.update(dict.fromkeys(chosen,col.order))
        self.members.update(chosen)
        self.waiting='集结下一波'
        self.available-=SIZE
        self.gathered-=SIZE
        self.mix.subtract(counts(chosen.values()))
        self.target=col.target
        self.phase='推进'
        self.hint=None
        self.pending_launch=True
        return [self._issue(ids,col.order) for ids in _split(list(chosen),64)]

    def _rally(self,s,center,free,limit):
        now=s['frame']
        away=[i for i,u in free.items() if dist(u['cell'],center)>30
              and not u.get('target') and not u.get('TargetInRange')
              and now>=self.regather.get(i,0)]
        if not away or limit<1:
            return []
        tiles=surface(s,center,20)
        points=sorted(c for c,v in tiles.items() if not v[1] and 10<=dist(c,center)<=18)
        if not points:
            # A frame with no road survey still has known occupied ground
            # cells. Use dispersed friendly positions around the main group.
            points=sorted({tuple(u['cell']) for u in free.values() if dist(center,u['cell'])<=18})
            if not points:
                return []
        out=[]
        for ids in _split(away,10):
            if len(out)>=min(4,limit): break
            dest=points[(ids[0]*37)%len(points)]
            out.append(dict(op='move',units=ids,cell=list(dest)))
            self.regather.update(dict.fromkeys(ids,now+400))
        return out

    def _issue(self,ids,order):
        for i in ids:
            self.sent[i]=(self.frame,order.cell)
            self.progress.pop(i,None)
        action=dict(op='attack_move',units=ids,cell=list(order.cell))
        self.issued.append(action)
        return action

    def protect(self,orders,scouts=None,controllers=()):
        """Remove conflicting suborders, never rewrite an attack as a move."""
        if not self.locks:
            return orders
        safe=[]
        indexes=[]
        remap={}
        for n,a in enumerate(orders):
            ids=a.get('units',())
            if a.get('op')=='enter' and a.get('target') in self.locks:
                continue
            if ids and any(i in self.locks for i in ids):
                issued=(a['op']=='attack_move' and any(a is own for own in self.issued)
                        and all(i in self.locks and self.locks[i].cell==tuple(a['cell']) for i in ids))
                if not issued:
                    keep=[i for i in ids if i not in self.locks]
                    if not keep:
                        continue
                    a=dict(a,units=keep)
            if scouts and n in scouts:
                indexes.append(len(safe))
            remap[n]=len(safe)
            safe.append(a)
        if scouts is not None:
            scouts[:]=indexes
        if len(safe)!=len(orders):
            for ctrl in controllers:
                if ctrl and ctrl.pending:
                    ctrl.pending={remap[i]:v for i,v in ctrl.pending.items() if i in remap}
        return safe

    def _reissue(self,own,limit):
        # Keep the engine's native attack move while firing or progressing.
        # Only a rejected, interrupted or stalled march needs the same order.
        batches=defaultdict(list)
        for i in sorted(self.members):
            u=own[i]
            if not mobilizable(u) or self.defer.get(i,-1)>self.frame or not u.get('cell'):
                continue
            order=self.locks[i]
            if i in self.sent:
                position=tuple(u['cell'])
                if i not in self.progress or self.progress[i][0]!=position:
                    self.progress[i]=(position,self.frame)
                if self.frame-self.sent[i][0]<192 or u.get('TargetInRange') or u.get('CanFireAtTarget'):
                    continue
                if dist(position,order.cell)<=3 or (u.get('moving') and self.frame-self.progress[i][1]<480):
                    continue
            level=min(self.retry.get(i,0),6)
            batches[level,order].append(i)
        out=[]
        # Pending fresh sends first. A dead ID in one group cannot starve others.
        for (level,order),ids in sorted(batches.items(),key=lambda x:x[0][0]):
            for part in _split(ids,64>>level):
                if len(out)>=limit: return out
                out.append(self._issue(part,order))
        return out

    def advance(self,s,book,protected=(),limit=8,*,launch=True):
        self.frame=s['frame']
        self.issued=[]
        self.pending_launch=False
        own={u['id']:u for u in s['objects'] if u.get('side')==0 and not u.get('shared')
             and u.get('hp',0)>0 and u['id'] in self.locks}
        # Missing IDs remain locked, even through mind control or a gap in
        # observations. Never put a returning old member into a new column.
        self.members=set(own)
        for col in self.columns:
            col.members=col.types.keys() & self.members
            if col.members: col.seen=self.frame
        latest=max((self.locks[i].serial for i in self.members),default=None)
        self.target=self.targets.get(latest)
        self.phase='推进' if self.members else ''
        out=self._reissue(own,limit)
        if launch and self.frame>=self.next_scan:
            self.next_scan=self.frame+48
            out+=self._assemble(s,book,set(protected),limit-len(out))
        return out

    def reviews(self,s,changes):
        for col in list(self.columns):
            col.tracker.observe(s,col,changes)
            if col.members or s['frame']-col.seen<192:
                continue
            # A later column can already be on a different front. Keep the
            # original engine cell for analysis and project only for the model.
            cell=col.order.cell
            pos=self.grid.percent if self.grid else list
            summary={'出发与剩余':[len(col.types),0],'原因':'编队已不在场','结束阶段':'推进',
                     '兵力质量':col.quality,'目标':[col.target['type'],pos(cell)]}
            self.lessons.append(dict(frame=s['frame'],cell=cell,point=cell,swept=None,
                                     summary=summary,failed=False,stall=False))
            self.columns.remove(col)
            result=col.tracker.finish(s,summary)
            result['固定攻移波次']=col.order.serial
            yield result

    def summary(self):
        project=self.grid.percent if self.grid else list
        info={'阶段':self.phase or '补强','本波目标人数':SIZE,'下一波已到位':self.gathered,
              '待编人数':self.available,'补兵':self.waiting,'到位编成':dict(self.mix)}
        if self.members:
            info.update(兵力=len(self.members),战法='锁定攻移，绝不撤退',
                        目标=[self.target['type'],project(self.target['cell'])],
                        各波锁定=[[n,k,project(self.targets[n]['cell'])]
                                 for n,k in sorted(Counter(self.locks[i].serial for i in self.members).items())])
        return info


def _split(ids,n):
    for index in range(0,len(ids),n):
        yield ids[index:index+n]
