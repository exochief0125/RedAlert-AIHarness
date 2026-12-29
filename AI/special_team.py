"""One autonomous detachment alongside the main skirmish force.

The target must remain visible, engineer capture is confirmed by ownership,
and the player and existing support tasks keep their claims. Uses the same
seat-local objects, command queue and status receipts as the rest of the bot.
"""
from math import dist
from functools import lru_cache
from heapq import heappush, heappop

from assault_roster import assembly_points
from battle_map import TECH, region
from bot_rules import factory_snapshot
from expansion import _survey
from factory_space import building_cells
from high_ground import _line
from oil_claim import _danger, _safe
from player_tools import ready
from production import title
from raid_assets import ENGINEERS, product
from raid_target import TYPES
from super_build import SuperBuild
from unit_roles import profile
from upgrade_slots import mo_rules


INDUSTRY=TYPES['factory']|TYPES['tech']|TYPES['refinery']|TYPES['barracks']
POWER={'CAPOWR','CAPOWR2','CANRCT'}
IRON='ironcurtainspecial'
ASSAULT='特袭'
CLAIM='夺点'
TRUCK='铁幕车'


@lru_cache(maxsize=1)
def neutral_sites():
    rules=mo_rules()
    yes=('yes','true')
    return {t for t in TECH|{'CAOILD'}
            if all(rules.get(t.lower(),{}).get(k) in yes for k in ('capturable','needsengineer'))}


def _idle(u):
    return (not u.get('target') and not u.get('moving') and not u.get('deployed')
            and not u.get('PassengerCount') and u.get('mission',5) in (0,5,11,13)
            and u['hp']*3>=(u.get('max') or 1)*2
            and (not u.get('destination') or dist(u['destination'],u['cell'])<=2))


def _escort(u):
    return (u['kind']==0 and u['type']!='GHOST' and profile(u['type']).roles & {'inf','armor'}
            and not profile(u['type']).roles & {'support','special','scout'})


def _iron(s):
    return next((sw for sw in s.get('superweapons',()) if sw['type'].lower()==IRON),{})


def _clear_blast(objects,truck,goal,cast=True):
    # DemoBombWH spreads over eight cells. No friendly units or buildings
    # near the intended detonation or another ally on the truck's approach.
    return all(u['id']==truck['id'] or u['side'] not in (0,1)
               or (dist(u['cell'],goal)>11 and dist(u['cell'],truck['cell'])>9
                   and (not cast or not u.get('destination') or
                        dist(u['destination'],truck['cell'])>4))
               for u in objects)


def _truck(u):
    return u['type']=='DTRUCK' and u['kind']==1 and u.get('iron_curtain_frames')==0


def _approach(s,truck,goal,objects):
    """Return an observed launch position and the next short, safe leg.

    A connected sample chain is a prerequisite, never proof of an exact
    driveable route. Re-evaluate from the actual position after each leg.
    """
    step=(s.get('survey') or {}).get('stride')
    if step not in (1,2,4):
        return
    start,finish=truck['cell'],goal['cell']
    if any(u['side'] in (0,1) and u['id']!=truck['id'] and
           dist(u['cell'],finish)<=11 for u in objects):
        return
    blocked={p for u in objects if u['kind']==3 for p in building_cells(u)}
    cells={tuple(r[:2]):r for r in _survey(s) if tuple(r[:2]) not in blocked}
    source=min(cells,key=lambda p:dist(start,p),default=None)
    if source is None or dist(source,start)>step or any(p in blocked for p in _line(start,source)):
        return
    # Search only same-zone, connected, revealed vehicle samples. No bridges,
    # unknown joins, climbing a cliff, or long detours to speculative sites.
    zone=cells[source][10]
    costs=[(0,0,source,None)]
    parents={}
    threats=list(_danger(s))
    while costs:
        _,cost,p,prev=heappop(costs)
        if p in parents or cost>dist(start,finish)*1.5+step:
            continue
        parents[p]=prev
        if dist(p,finish)<=step+1:
            break
        x,y=p
        for q in ((x-step,y),(x+step,y),(x,y-step),(x,y+step)):
            if (q in parents or q not in cells or cells[q][10]!=zone
                    or abs(cells[p][3]-cells[q][3])>1 or any(v in blocked for v in _line(p,q))):
                continue
            if dist(p,finish)>18 and not _safe(p,q,threats):
                continue
            heappush(costs,(cost+step+dist(q,finish),cost+step,q,p))
    else:
        return
    path=[]
    while p is not None:
        path.append(p)
        p=parents[p]
    path.reverse()
    # Launch only at rest and outside friendly splash range. The last leg
    # must be short, including any bends around the factory perimeter.
    if dist(start,finish)<=20 and len(path)*step<=24 and _clear_blast(objects,truck,finish):
        return (tuple(start),None)
    for n,p in enumerate(path):
        if (not 12<=dist(p,finish)<=18 or (len(path)-n)*step>24 or dist(p,start)<2 or
                not _clear_blast(objects,dict(truck,cell=p),finish)):
            continue
        # Never shortcut an unseen corner. Only combine consecutive
        # collinear samples into a single order.
        leg=1
        while leg<min(3,n) and all(2*path[leg][k]==path[leg-1][k]+path[leg+1][k] for k in (0,1)):
            leg+=1
        if not _safe(start,path[min(leg,n)],threats):
            return
        return (p,path[min(leg,n)])


class SpecialTeam:
    def __init__(self,grid=None):
        self.grid=grid
        self.seat=None
        self.frame=-1
        self.next_scan=0
        self.team={}
        self.objective=None
        self.pending=None
        self.retry={}
        self.offer={}
        self.phase=''
        self.kind=''
        self.recent=''
        self.sent=-999
        self.failures=0
        self.shield=False

    @property
    def reserved(self):
        return set(self.team)

    @property
    def targets(self):
        return {self.objective} if self.objective is not None else set()

    def summary(self):
        out={}
        if self.offer:
            out['可选']=list(self.offer)
            out['机会']=dict(self.offer)
        if self.objective is not None:
            out.update(任务=self.kind,阶段=self.phase,目标=self.name,人数=len(self.team))
        if self.recent:
            out['最近结果']=self.recent
        return out

    def _label(self,u):
        place=region(self.grid.percent(u['cell'])) if self.grid else str(u['cell'])
        return place+' '+(title(u['type']) or u['type'])

    def observe(self,s):
        seat=(s.get('session'),s.get('house'))
        if seat!=self.seat or s['frame']<self.frame:
            self.__init__(self.grid)
            self.seat=seat
        self.frame=s['frame']
        self.retry={i:t for i,t in self.retry.items() if t>self.frame}
        self.live={u['id']:u for u in s['objects'] if u.get('cell') and (u.get('hp') or 0)>0
                   and not u.get('constructing')}
        self.own={i:u for i,u in self.live.items() if u['side']==0 and not u.get('shared')
                  and u['kind'] in (0,1)}
        self.orders=(s.get('_doctrine') or {}).get('special')
        if self.objective is not None or not ready(s):
            self.offer={}
            return
        if self.frame<self.next_scan:
            return
        self.offer={}
        self.next_scan=self.frame+48
        self.homes=assembly_points(s)
        if not self.homes:
            return
        # Don't break up the opening force. A large deployed column need
        # not return home before a few available soldiers can take a site.
        fighters=sum(bool(profile(u['type']).roles & {'inf','armor','siege','aa'})
                     for u in self.own.values())
        if fighters<24 and self.orders not in (CLAIM,ASSAULT,TRUCK):
            return
        self.sites={i:u for i,u in self.live.items() if i not in self.retry and not u.get('shared')
                    and u['kind']==3 and u['side']==3 and u['type'] in neutral_sites()}
        idle=[u for u in self.own.values() if _idle(u)]
        if self.sites and sum(bool(_escort(u)) for u in idle)>=2 and (
                any(u['type'] in ENGINEERS for u in idle) or product(s,'engineer')):
            self.offer[CLAIM]=[self._label(u) for u in list(self.sites.values())[:3]]
        hostile=[u for u in self.live.values() if u['side']==2 and not u.get('shared') and
                 u['id'] not in self.retry]
        self.factories=[u for u in hostile if u['kind']==3 and u['type'] in INDUSTRY]
        self.infantry=[u for u in hostile if u['kind']==0 and 'inf' in profile(u['type']).roles]
        if (self.factories or self.infantry) and (any(u['type']=='GHOST' for u in idle)
                or any(t['type']=='GHOST' for t in s['buildable'])):
            self.offer[ASSAULT]='海豹打击落单步兵或薄弱生产设施'
        if self.factories and _iron(s).get('ready'):
            for truck in (u for u in idle if _truck(u)):
                goals=sorted(self.factories,key=lambda f:dist(truck['cell'],f['cell']))
                candidate=next((f for f in goals[:3] if _approach(s,truck,f,self.live.values())),None)
                if candidate:
                    self.offer[TRUCK]='现车与铁幕就绪，已探通道至'+self._label(candidate)
                    self.truck_ids=truck['id'],candidate['id']
                    break

    def _start(self,kind,target,team,home):
        self.kind=kind
        self.objective=target['id']
        self.name=self._label(target)
        self.code=target['type']
        self.enemy_house=target.get('owner') if target['side']==2 else None
        self.home=list(home)
        self.team={u['id']:u['type'] for u in team}
        self.started=self.progress=self.frame
        self.sent=-999
        self.closest=999
        self.phase='集结'
        self.pending=None
        self.failed=False
        self.failures=0
        self.shield=False
        self.offer={}

    def _finish(self,reason,withdraw=True):
        self.recent=self.name+' '+reason
        self.retry[self.objective]=self.frame+600
        self.next_scan=self.frame+120
        self.objective=None
        self.pending=None
        self.phase=''
        ids=[i for i in self.team if i in self.own]
        self.team.clear()
        if withdraw and ids:
            if self.kind==TRUCK:
                return [dict(op='stop',units=ids)]
            return [dict(op='move',units=ids,cell=self.home)]
        return []

    def _buy(self,s,priority,player,orders,code,n):
        if ('Infantry' in priority.locked or player.tail.get('Infantry') or s.get('_player_reserve') or
            any(a['op'] in ('queue','take_product','cancel','pause') for a in orders)):
            return []
        # Replenishment tops up the line while one item is still underway.
        # A short, known queue is safe to append to. Never cancel or treat
        # an opaque queue as empty, even when the head is almost ready.
        f=factory_snapshot(s).get('Infantry',{})
        if (f.get('ready') or f.get('paused') or f.get('queued',0)>5 or
                f.get('queued',0)>1 and '排队明细' not in f or
                f.get('type') in ENGINEERS|{code} or
                any(t in ENGINEERS|{code} for t,count in f.get('排队明细',()) if count)):
            return []
        price=next((a['cost'] for a in s['buildable'] if a['type']==code and
                    a.get('lane','Infantry')=='Infantry'),None)
        reserve=1500 if code in ENGINEERS else 4500
        if type(price)!=int or price<=0 or SuperBuild._funds(s)<price*n+reserve:
            return []
        return [dict(op='queue',product=code,units=[]) for _ in range(n)]

    def _form(self,s,priority,player,support,busy,orders,limit):
        if not self.offer:
            return []
        if self.frame-getattr(self,'last_search',-999)<32:
            return []
        self.last_search=self.frame
        idle=[u for i,u in self.own.items() if i not in busy and _idle(u)]
        threats=list(_danger(s))
        def home(p):
            return min(self.homes,key=lambda h:dist(p,h))
        origin=lambda u:dist(u['cell'],home(u['cell']))
        def candidates(items,side):
            return sorted((self.live[o['id']] for o in items if o['id'] in self.live
                        and self.live[o['id']]['type']==o['type'] and self.live[o['id']]['side']==side
                        and not self.live[o['id']].get('shared') and o['id'] not in busy),
                        key=origin)
        # A charged Iron Curtain is a shared, scarce resource. Only an
        # explicit review may combine it with an existing demolition truck.
        if self.orders==TRUCK and TRUCK in self.offer and _iron(s).get('ready') and not any(
                a['op']=='superweapon' for a in orders):
            uid,tid=self.truck_ids
            goal=next((f for f in candidates(self.factories,2) if f['id']==tid),None)
            u=next((o for o in idle if _truck(o) and o['id']==uid),None)
            if goal and u:
                self._start(TRUCK,goal,[u],home(u['cell']))
                self.phase='前往铁幕预备点'
                return self._step(s,limit)
        if CLAIM in self.offer and self.orders in (None,CLAIM):
            escorts=[u for u in idle if _escort(u)]
            engineers=[u for u in idle if u['type'] in ENGINEERS]
            allies=[u for u in self.live.values() if u['type'] in ENGINEERS and u['side'] in (0,1)]
            power=s.get('power') or [0,0]
            sites=candidates(self.sites.values(),3)
            sites.sort(key=lambda u:(not (power[0]<power[1] and u['type'] in POWER),
                                     u['type'] not in ('CAOILD','CAEXPS','CABANK','CASLAB')))
            for goal in sites:
                if len(escorts)<2:
                    break
                if any(u.get('target')==goal['id'] or u['side']==1 and dist(u['cell'],goal['cell'])<=5
                       for u in allies):
                    continue
                end=goal['cell']
                base=home(end)
                available=[u for u in engineers if _safe(u['cell'],end,threats)]
                if available:
                    eng=min(available,key=lambda u:dist(u['cell'],end))
                    pair=sorted((u for u in escorts if dist(u['cell'],eng['cell'])<=14
                                 and _safe(u['cell'],end,threats)),key=lambda u:dist(u['cell'],eng['cell']))
                    if len(pair)<2:
                        continue
                    self._start(CLAIM,goal,[eng,*pair[:2]],base)
                    self.phase='护送'
                    self.engineer=eng['id']
                    self.rally=support.oil._approach(s,eng,end)
                    if self.rally is None:
                        return self._finish('无可用接近点',False)
                    return self._step(s,limit)
                if (not engineers and not support.oil.expecting and not support.oil.recruit
                        and _safe(base,end,threats) and not any(u['type'] in ENGINEERS for u in self.own.values())):
                    code=product(s,'engineer')
                    if code and (orders_out:=self._buy(s,priority,player,orders,code,1)):
                        self._start(CLAIM,goal,[],base)
                        self.pending=(code,self.frame)
                        self.phase='待出厂'
                        return orders_out
        if ASSAULT in self.offer and self.orders in (None,ASSAULT):
            seals=[u for u in idle if u['type']=='GHOST']
            if not seals and self.orders!=ASSAULT:
                return []
            for goal in candidates(self.factories,2)+candidates(self.infantry,2):
                end=goal['cell']
                danger=[(p,r) for p,r in threats if p!=end]
                base=home(end)
                team=sorted((u for u in seals if _safe(u['cell'],end,danger)),
                            key=lambda u:dist(u['cell'],end))[:2]
                if team:
                    self._start(ASSAULT,goal,team,base)
                    self.phase='渗透'
                    return self._step(s,limit)
                if (not seals and limit>=5 and _safe(base,end,danger) and
                        not any(u['type']=='GHOST' for u in self.own.values())
                        and self.orders==ASSAULT and self.frame>=getattr(self,'last_seals',-1)
                        and (orders_out:=self._buy(s,priority,player,orders,'GHOST',5))):
                    self.last_seals=self.frame+1800
                    self._start(ASSAULT,goal,[],base)
                    self.pending=('GHOST',self.frame)
                    self.phase='待出厂'
                    return orders_out
        return []

    def _step(self,s,limit):
        target=self.live.get(self.objective)
        if self.failed or self.failures>=2:
            return self._finish('引擎拒绝，结束任务',self.kind!=TRUCK)
        if self.kind==CLAIM and target and target['side']==0 and target['type']==self.code:
            return self._finish('已确认占领')
        if (not target or target['type']!=self.code or target['side']!=(3 if self.kind==CLAIM else 2)
                or target.get('shared') or self.enemy_house is not None and self.enemy_house!=target.get('owner')):
            killed=any(e['kind']=='killed' and e.get('unit')==self.objective for e in s.get('events',()))
            return self._finish('目标已消灭' if killed else '目标失联或已易主')
        if self.pending:
            return self._finish('未等到出厂',False) if self.frame-self.pending[1]>1200 else []
        if not self.team or self.kind==CLAIM and self.engineer not in self.team:
            return self._finish('队员损失')
        if any(self.own[i]['hp']*2<(self.own[i].get('max') or 1) for i in self.team):
            return self._finish('队员受损，脱离接触')
        goal=target['cell']
        gap=min(dist(self.own[i]['cell'],goal) for i in self.team)
        if gap<self.closest:
            self.closest=gap
            self.progress=self.frame
        if self.frame-self.progress>=480 or self.frame-self.started>=1800:
            return self._finish('推进受阻')
        active=[self.own[i] for i in self.team]
        if self.kind==TRUCK:
            truck=active[0]
            if self.phase=='前往铁幕预备点':
                if (not _truck(truck) or not _iron(s).get('ready') or truck.get('target') or
                        self.failures or not _safe(truck['cell'],truck['cell'],_danger(s))):
                    return self._finish('预备条件变化，停止接近')
                if truck.get('moving') or self.frame-self.sent<16:
                    return []
                route=_approach(s,truck,target,self.live.values())
                if not route:
                    return self._finish('通道不可用，停止接近')
                site,leg=route
                self.sent=self.frame
                if leg:
                    return [dict(op='move',units=[truck['id']],cell=list(leg))]
                self.phase='等待铁幕实际生效'
                return [dict(op='superweapon',units=[],product=_iron(s)['type'],cell=list(site))]
            if not _clear_blast(self.live.values(),truck,goal,False):
                return self._finish('友军接近，取消突击')
            remaining=truck.get('iron_curtain_frames') or 0
            if self.phase=='等待铁幕实际生效':
                if self.frame-self.sent>48:
                    return self._finish('铁幕未确认',False)
                if not self.shield or remaining<=0:
                    return []
                if remaining<gap*4:
                    return self._finish('铁幕余时不足',False)
                self.phase='铁幕生效，突击中'
                return [dict(op='attack',units=[truck['id']],target=self.objective)]
            if remaining<=0:
                return self._finish('铁幕失效，停止突击')
            return []
        threats=list(_danger(s))
        if self.kind==CLAIM:
            escorts=[i for i in self.team if i!=self.engineer]
            if not escorts or any(not _safe(u['cell'],goal,threats) for u in active):
                return self._finish('护送路线受威胁')
            eng=self.own[self.engineer]
            if self.phase=='护送' and any(dist(self.own[i]['cell'],goal)<=6 for i in escorts):
                self.phase='占领'
                self.sent=-999
            if self.phase=='占领':
                if any(u['side']==1 and u['type'] in ENGINEERS and dist(u['cell'],goal)<=4
                       for u in self.live.values()):
                    return self._finish('让出盟军正在接管的据点')
                if eng.get('target')==self.objective or self.frame-self.sent<112:
                    return []
                self.sent=self.frame
                return [dict(op='capture',units=[self.engineer],target=self.objective)]
            if self.frame-self.sent<112 or all(u.get('moving') for u in active):
                return []
            self.sent=self.frame
            return [dict(op='move',units=sorted(self.team),cell=self.rally)]
        # MO's GHOST has MP5 + SealC4 (IvanBomb). It has no C4=yes. VERA
        # chooses the right weapon on attack; plant_c4 requires native C4.
        if any(not _safe(u['cell'],goal,[(p,r) for p,r in threats if p!=goal]) for u in active):
            return self._finish('目标增援，撤回')
        if self.frame-self.sent>=112 and not all(u.get('target')==self.objective for u in active):
            self.sent=self.frame
            self.phase='打击步兵' if target['kind']==0 else '爆破生产设施'
            return [dict(op='attack',units=list(self.team),target=self.objective)]
        return []

    def advance(self,s,priority,player,support,protected,orders,limit,hold=False):
        if s['frame']!=self.frame or self.seat!=(s.get('session'),s.get('house')):
            self.observe(s)
        busy=set(protected)|support.reserved|support.targets|priority.delivered|priority.reserved
        if support.oil.recruit:
            busy.add(support.oil.recruit[0])
        for order in orders:
            busy.update(order.get('units',()))
            if order.get('target'):
                busy.add(order['target'])
        self.team={i:t for i,t in self.team.items() if i in self.own and self.own[i]['type']==t}
        limit=min(limit,32-len(orders))
        if (not ready(s) or priority.active or hold or self.orders=='留守' or self.objective in busy
                or busy.intersection(self.team) or self.phase=='等待停驶'):
            if self.objective is not None:
                self.team={i:t for i,t in self.team.items() if i not in busy}
                # Don't drop a moving demolition truck just because a player
                # wants a different production order. Explicit unit control wins.
                if self.kind==TRUCK and self.team:
                    if not ready(s) or limit<=0:
                        self.phase='等待停驶'
                        return []
                    return self._finish('任务中断，停止突击')
                return self._finish('听从玩家或让出任务',bool(limit>0 and ready(s) and not priority.active))
            return []
        if limit<=0:
            return []
        if (self.pending and not self.failed and self.objective in self.live and
                any(i not in busy and u['type']==self.pending[0] and _idle(u) for i,u in self.own.items())):
            # Re-read the route and eligibility in the same frame that a
            # fresh recruit is idle, before the main column can select it.
            self.pending=None
            self.objective=None
            self.next_scan=self.last_search=-999
            self.observe(s)
        if self.objective is not None:
            return self._step(s,limit)
        return self._form(s,priority,player,support,busy,orders,limit)

    def receipt(self,orders,ack,frame):
        if self.objective is None:
            return
        codes=ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if n<len(codes) and codes[n]=='Ok':
                if (self.kind==TRUCK and a.get('op')=='superweapon' and
                        a.get('product','').lower()==IRON and self.sent==frame):
                    self.shield=True
                continue
            if self.pending and a.get('product')==self.pending[0] and self.pending[1]==frame:
                self.failed=True
            elif self.kind==TRUCK and (self.sent==frame and a.get('op')=='superweapon'
                                       or self.reserved.intersection(a.get('units',()))):
                self.failed=True
            elif self.reserved.intersection(a.get('units',())):
                self.failures+=1
                self.sent=-999
