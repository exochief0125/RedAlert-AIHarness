"""Local ground traffic. Use actual movement, not the VERA moving flag, as progress."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from math import dist

from assault_roster import airborne, is_naval, roster
from battle_map import region
from factory_space import apron, building_cells, gate
from player_tools import ready
from upgrade_slots import mo_rules


def lane(u):
    return 'Infantry' if mo_rules().get(u['type'].lower(),{}).get('factory')=='infantrytype' else 'Vehicle'


def ground(u):
    return (u['kind'] in (0,1) and not airborne(u) and not is_naval(u['type']))


def held(u):
    return (u.get('deployed') or u.get('target') is not None or u.get('TargetInRange')
            or u.get('PassengerCount') or u.get('mission') not in (None,0,2,5,11,255))


def in_transit(u):
    return u.get('moving') or u.get('destination') and dist(u['cell'],u['destination'])>=2


@dataclass
class Jam:
    point: tuple
    factory: dict
    around: int
    stopped: list
    stuck: int
    on_exit: int
    waiting: int


@dataclass
class Diversion:
    frame: int
    start: tuple
    to: tuple
    resume: tuple = ()
    moved: bool = False


class Traffic:
    def __init__(self,grid=None):
        self.grid=grid
        self.key=None
        self.frame=self.scan=self.next=-1000
        self.still={}
        self.wait={}
        self.exits=[]
        self.jams=[]
        self.recent=deque()
        self.shifts=deque()
        self.rallies={}
        self.auto_points={}
        self.at_risk={}
        self.check_after={}
        self.jobs={}
        self.intents={}
        self.retry={}
        self.last={}
        self.danger={}
        self.early=set()
        self.visits={}
        self.intent_until={}
        self.avoid={}
        self.blocked=[]
        self.total=0

    def observe(self,s):
        frame=s['frame']
        key=s.get('session'),s.get('house')
        if not ready(s):
            if self.key is not None:
                self.__init__(self.grid)
            return
        if self.key!=key or frame<self.frame:
            self.__init__(self.grid)
            self.key=key
        if frame==self.frame:
            return
        self.frame=frame
        mobile={}
        self.exits=[]
        for u in s['objects']:
            if u.get('side')!=0 or u.get('shared') or (u.get('hp') or 0)<=0 or u.get('constructing'):
                continue
            if u['kind']==3:
                if (p:=gate(u)) is not None:
                    self.exits.append((u,p,apron(u)))
            elif ground(u):
                mobile[u['id']]=u
        self.total=len(mobile)
        for k in ('Infantry','Vehicle'):
            f=s.get('factories',{}).get(k,{})
            if f.get('ready') and f.get('type'):
                if self.wait.get(k,(None,))[0]!=f['type']:
                    self.wait[k]=(f['type'],frame)
            else:
                self.wait.pop(k,None)
        for e in s.get('events',()):
            uid=e.get('unit')
            if uid not in mobile:
                continue
            if e.get('kind') in ('attacked','damage'):
                self.danger[uid]=e.get('frame',frame)+96
            if e.get('kind')=='birth' and e.get('frame',frame)<=frame and uid not in self.still:
                u=mobile[uid]
                if any(lane(b)==('Infantry' if u['kind']==0 else 'Vehicle') and
                       dist(p,u['cell'])<=6 for b,p,_ in self.exits):
                    self.recent.append((frame,u['kind']))
        for rows in (self.recent,self.shifts):
            while rows and frame-rows[0][0]>600:
                rows.popleft()
        for uid in self.still.keys()-mobile.keys():
            for d in (self.still,self.jobs,self.intents,self.retry,self.danger,self.intent_until,self.avoid):
                d.pop(uid,None)
        for uid,u in mobile.items():
            point=tuple(u['cell'])
            if uid not in self.still or self.still[uid][:2]!=(point,u['type']):
                self.still[uid]=(point,u['type'],frame)
            job=self.jobs.get(uid)
            if uid in self.intents and (self.intent_until[uid]<frame or
                                        dist(point,self.intents[uid][1])<=3):
                self.intents.pop(uid)
                if job:
                    job.resume=()
            if job:
                if not job.moved and dist(job.start,point)>=2:
                    job.moved=True
                    self.shifts.append((frame,uid))
                if held(u) or frame-job.frame>=240 or (job.moved and not job.resume and
                        (dist(job.to,point)<=2 or not in_transit(u))):
                    self.jobs.pop(uid)
        if frame-self.scan>=24:
            self.scan=frame
            self._inspect_rallies(s)
            self.blocked=[]
            if self.exits:
                # A building on an infantry door is a different problem to
                # a stationary squad. War factories own their internal gate.
                fixed=set()
                for b in s['objects']:
                    if b['kind']==3 and (b.get('hp',0)>0 or b.get('constructing')):
                        fixed.update(building_cells(b))
                for b,p,_ in self.exits:
                    check=p if lane(b)=='Infantry' else (p[0]+1,p[1])
                    if check in fixed:
                        self.blocked.append(b['id'])
            self._find(mobile)

    def _inspect_rallies(self,s):
        self.at_risk.clear()
        if not self.auto_points:
            return
        factories={b['id']:b for b,_,_ in self.exits}
        for i in self.auto_points.keys()-factories.keys():
            self.auto_points.pop(i)
            self.check_after.pop(i,None)
            self.rallies.pop(i,None)
        from area_combat import armed
        contacts=[u['cell'] for u in s['objects'] if armed(u) and not u.get('shared')]
        for i,p in self.auto_points.items():
            if self.frame<self.check_after.get(i,0) or self.rallies.get(i) is None:
                continue
            nearby=[q for q in contacts if dist(q,p)<=14]
            if nearby and (len(nearby)>=2 or min(dist(q,p) for q in nearby)<=10):
                self.at_risk[i]=nearby

    def _find(self,mobile):
        self.jams=[]
        self.early.clear()
        if not mobile:
            return
        # All ground units count towards density. Protected units count but
        # will never be selected for movement.
        bins=defaultdict(list)
        fixed=set()
        slow=set()
        for i,u in mobile.items():
            x,y=u['cell']
            bins[x//5,y//5].append(i)
            duration=self.frame-self.still[i][2]
            moving=in_transit(u)
            if duration>=(96 if moving else 48):
                fixed.add(i)
                if moving and u.get('destination') and dist(u['cell'],u['destination'])>3:
                    slow.add(i)

        def nearby(p,r):
            x,y=p[0]//5,p[1]//5
            return [i for a in range(x-1,x+2) for b in range(y-1,y+2)
                    for i in bins.get((a,b),()) if dist(p,mobile[i]['cell'])<=r]

        for b,p,door in self.exits:
            near=nearby(p,5)
            # VERA can refund a blocked item and advance the queue immediately.
            # Don't wait for the first failed exit when a ring is already parked.
            parked=[i for i in near if not in_transit(mobile[i]) and not held(mobile[i])]
            if len(parked)>=6 and len({self.still[i][0] for i in parked}&door)>=3:
                self.early.update(parked)
            stopped=[i for i in near if i in fixed or i in self.early]
            on_exit=sum(self.still[i][0] in door for i in stopped)
            wait=self.frame-self.wait.get(lane(b),(None,self.frame))[1]
            if (on_exit and (wait>=32 or len(stopped)>=4 or on_exit>=2)
                    or len(stopped)>=8):
                self.jams.append(Jam(p,b,len(near),stopped,len(slow.intersection(stopped)),on_exit,wait))
        # Away from production buildings a stationary guard formation is
        # not evidence of a jam. Require multiple stalled journeys.
        seen=set()
        for i in sorted(slow):
            if i in seen:
                continue
            p=self.still[i][0]
            near=nearby(p,4)
            stopped=[j for j in near if j in fixed]
            stuck=len(slow.intersection(stopped))
            if stuck>=3 and len(stopped)>=5:
                self.jams.append(Jam(p,None,len(near),stopped,stuck,0,0))
                seen.update(stopped)
        self.jams.sort(key=lambda j:(j.waiting>=32 and bool(j.on_exit),bool(j.on_exit),
                                     j.on_exit,min(j.stuck,10),len(j.stopped)),reverse=True)
        selected=[]
        for j in self.jams:
            if all(dist(j.point,a.point)>4 for a in selected):
                selected.append(j)
        self.jams=selected

    def summary(self):
        """Use the same small, live report for tactical, chat and strategic requests."""
        if not (self.wait or self.jams or self.recent or self.shifts or self.blocked or
                self.last and self.frame-self.last['帧']<240):
            return {}
        out={'在场地面':self.total}
        if self.blocked:
            out['建筑占主出口的厂ID']=self.blocked[:6]
        if self.recent:
            out['近600帧厂旁新生']=dict(Counter('步兵' if k==0 else '车辆' for _,k in self.recent))
        if self.wait:
            out['待出厂型号及持续帧']=[[t,self.frame-f] for t,f in self.wait.values()]
        if self.shifts:
            out['近600帧让路后移出原位人数']=len({i for _,i in self.shifts})
        if self.jams:
            rows=[]
            for j in self.jams[:3]:
                place=self.grid.percent(j.point) if self.grid else list(j.point)
                item={'位置':([region(place),*place] if self.grid else place),
                      '周边':j.around,'持续未换格':len(j.stopped),'有目的地仍卡住':j.stuck}
                sample=[i for i in j.stopped if i in self.still and i not in self.jobs]
                item['样本ID']=sorted(sample,key=lambda i:dist(self.still[i][0],j.point))[:6]
                if j.factory:
                    item['厂']=['兵营' if lane(j.factory)=='Infantry' else '车厂',j.factory['id']]
                    item['出口区停驻']=j.on_exit
                else:
                    item['路段']='多队受阻'
                rows.append(item)
            out['拥堵点数']=len(self.jams)
            out['主要堵点']=rows
        if self.last and self.frame-self.last['帧']<240:
            out['最近疏导']=self.last
        return out

    def remember(self,s,orders):
        """A new command or patrol always supersedes a temporary detour."""
        for a in orders:
            for i in a.get('units',()):
                self.jobs.pop(i,None)
                self.intents.pop(i,None)
                if a['op'] in ('move','attack_move') and a.get('cell'):
                    self.intents[i]=(a['op'],tuple(a['cell']))
                    self.intent_until[i]=s['frame']+1200
                if a['op']=='rally':
                    self.rallies[i]=None  # a deliberate player/model choice
                    self.auto_points.pop(i,None)
                    self.at_risk.pop(i,None)

    def receipt(self,orders,ack):
        statuses=ack.get('statuses',[])
        for idx,a in enumerate(orders):
            if idx<len(statuses) and statuses[idx]=='Ok':
                if a['op']=='rally':
                    for i in a.get('units',()):
                        if self.rallies.get(i) is not None:
                            self.auto_points[i]=tuple(a['cell'])
                            self.check_after[i]=self.frame+96
                continue
            for i in a.get('units',()):
                if a['op']=='rally' and self.rallies.get(i) is not None:
                    if i in self.auto_points:
                        self.check_after[i]=self.frame+96
                    else:
                        self.rallies.pop(i,None)
                    self.avoid[i]=tuple(a['cell'])
                if a['op']=='move' and i in self.jobs and self.jobs[i].to==tuple(a['cell']):
                    self.avoid[i]=self.jobs[i].to
                    self.jobs.pop(i)
                    self.retry[i]=self.frame+48

    def assist(self,s,orders,priority,player,micro,protected=()):
        """Append only, so mailbox ACK, scout and micro indexes stay stable."""
        self.remember(s,orders)
        if not self.jobs and not self.jams and not self.at_risk:
            return []
        busy={i for a in orders for i in a.get('units',())}
        busy.update(priority.reserved)
        busy.update(protected)
        if priority.returning:
            busy.update(priority.returning.reserved)
        for ids in player.routes:
            busy.update(ids)
        if micro:
            for p in micro.plans:
                busy.update(p.members)
        # Only detour a stalled assault member if it has a real long-range
        # march to resume. Never replace fresh orders, combat or withdrawal.
        attack=priority.attack
        if attack and not attack.done:
            for i in attack.members:
                intent=self.intents.get(i)
                if (attack.cancel or not intent or intent[0]!='attack_move' or
                        any(dist(intent[1],j.point)<12 for j in self.jams)):
                    busy.add(i)
        return self.advance(s,busy,min(8,32-len(orders)))

    def advance(self,s,protected=(),limit=8):
        self.observe(s)
        if (not ready(s) or limit<=0 or self.frame<self.next or not (self.jams or self.jobs or self.at_risk)):
            return []
        self.next=self.frame+32
        busy=set(protected)
        army,_=roster(s,busy)
        free={u['id']:u for u in army if ground(u) and not held(u)
              and self.danger.get(u['id'],0)<=self.frame}
        orders=[]
        field=Space(s,self.exits,self.jams,self.jobs)
        # Only relocate an AI-set, acknowledged rally. A front can move over
        # it without ever producing a traffic jam at the exit.
        if self.at_risk:
            for factory,door,_ in self.exits:
                i=factory['id']
                near=self.at_risk.get(i)
                if not near or i in busy or self.rallies.get(i) is None or self.frame<self.check_after.get(i,0):
                    continue
                self.check_after[i]=self.frame+96
                dst=field.choose(door,door,int(lane(factory)=='Vehicle'),self.avoid.get(i),near)
                if not dst:
                    continue
                orders.append(dict(op='rally',units=[i],cell=list(dst)))
                self.rallies[i]=self.frame
                busy.add(i)
                self.last={'帧':self.frame,'改集结点':len(orders),'原因':'自动集结点已接敌，后续出兵改走安全侧'}
                if len(orders)>=limit:
                    return orders
        # Restore an actual long-range order once clear of the jam. Do not
        # feed units back to a clogged rally, building, or obsolete target.
        resume=defaultdict(list)
        for i,job in list(self.jobs.items()):
            if i in busy:
                del self.jobs[i]
                continue
            if (job.moved and job.resume and i in free and
                    dist(job.to,free[i]['cell'])<=2 and not free[i].get('target')):
                op,dest=job.resume
                if (field.danger(free[i]['cell']) or
                        op=='move' and (field.danger(dest) or dest in field.occupied) or
                        any(dist(dest,j.point)<5 for j in self.jams)):
                    del self.jobs[i]
                    self.intents.pop(i,None)
                    continue
                resume[job.resume].append(i)
        for (op,dest),ids in resume.items():
            if len(orders)>=limit:
                break
            orders.append(dict(op=op,units=ids[:64],cell=list(dest)))
            for i in ids[:64]:
                del self.jobs[i]
                busy.add(i)
        if not self.jams or len(orders)>=limit:
            return orders
        moved=0
        for j in sorted(self.jams,key=lambda row:self.visits.get(row.point,-1)):
            if len(orders)>=limit:
                break
            # No traffic order overrides combat, player assignments, flights,
            # specialized jobs, or a unit that has already started to leave.
            if field.danger(j.point):
                continue
            doors=apron(j.factory) if j.factory else set()
            def rank(i):
                a=free[i]
                return (self.retry.get(i,-1),tuple(a['cell']) not in doors,
                        dist(a['cell'],j.point),self.still[i][2],i)
            candidates=sorted((i for i in j.stopped if i in free and i not in busy and
                               self.retry.get(i,0)<=self.frame and
                               (self.frame-self.still[i][2]>=(96 if in_transit(free[i]) else 48)
                                or i in self.early and not in_transit(free[i])) and
                               not field.danger(free[i]['cell'])),key=rank)
            if not candidates:
                continue
            opened=0
            while candidates and len(orders)<limit and opened<4:
                lead=free[candidates.pop(0)]
                kind=lead['kind']
                unit=lead['id']
                old=self.jobs.get(unit)
                target=field.choose(lead['cell'],j.point,kind,old.to if old else self.avoid.get(unit))
                if not target:
                    candidates=[i for i in candidates if free[i]['kind']!=kind]
                    continue
                # A track cell fits one tank. Keep infantry groups small and
                # close enough to avoid crossing each other through the gate.
                ids=[unit]
                if kind==0:
                    ids.extend([i for i in candidates if free[i]['kind']==0
                                and dist(lead['cell'],free[i]['cell'])<=2][:3])
                    candidates=[i for i in candidates if i not in ids]
                orders.append(dict(op='move',units=ids,cell=list(target)))
                opened+=1
                moved+=len(ids)
                busy.update(ids)
                for i in ids:
                    intent=self.intents.get(i)
                    if intent and (dist(intent[1],j.point)<12 or intent[1] in field.occupied
                                   or any(dist(intent[1],z.point)<5 for z in self.jams)):
                        intent=None
                    self.jobs[i]=Diversion(self.frame,tuple(free[i]['cell']),target,intent)
                    self.avoid[i]=target
                    self.retry[i]=self.frame+144
            if not opened:
                continue
            self.visits[j.point]=self.frame
            if j.factory and len(orders)<limit:
                # Route the next products away from a persistent exit pileup.
                # Never replace a manually selected rally point.
                uid=j.factory['id']
                last=self.rallies.get(uid,-1200)
                if (last is not None and self.frame-last>=1200 and uid not in busy
                        and j.on_exit and lane(j.factory) in s.get('factories',{})):
                    k=0 if lane(j.factory)=='Infantry' else 1
                    p=field.choose(j.point,j.point,k,self.avoid.get(uid))
                    if p:
                        orders.append(dict(op='rally',units=[uid],cell=list(p)))
                        self.rallies[uid]=self.frame
            if moved>=18:
                break
        if moved:
            self.last={'帧':self.frame,'请求让路人数':moved,'改集结点':sum(a['op']=='rally' for a in orders)}
        return orders


class Space:
    """Rank sampled destinations. Native pathfinding remains authoritative."""
    def __init__(self,s,exits,jams,jobs):
        self.busy=Counter()
        self.occupied=set()
        self.enemies=defaultdict(list)
        self.unsafe={}
        rules=mo_rules()
        for u in s['objects']:
            if (u.get('hp') or 0)<=0 and not u.get('constructing'):
                continue
            p=tuple(u['cell'])
            if u['kind']==3:
                self.occupied.update(building_cells(u))
            elif ground(u):
                self.busy[p]+=1
                if u.get('destination'):
                    self.busy[tuple(u['destination'])]+=1
            if u.get('side')==2 and (u['kind']!=3 or rules.get(u['type'].lower(),{}).get('primary')):
                self.enemies[p[0]//10,p[1]//10].append(p)
        self.keep=set(self.occupied)
        for _,_,door in exits:
            self.keep.update(door)
        self.targets=[a.to for a in jobs.values()]
        self.centers=[j.point for j in jams]
        survey=s.get('survey') or {}
        known=set(map(tuple,survey.get('explored',())))
        self.floor={tuple(r[:2]):r for r in survey.get('terrain',())
                    if len(r)>=9 and tuple(r[:2]) in known and not any(r[4:7]) and (r[7] or r[8])}
        self.options={p:r for p,r in self.floor.items() if p not in self.keep and not self.busy[p]}

    def danger(self,p):
        p=tuple(p)
        if p not in self.unsafe:
            x,y=p[0]//10,p[1]//10
            self.unsafe[p]=any(dist(p,q)<=9 for a in range(x-1,x+2) for b in range(y-1,y+2)
                               for q in self.enemies.get((a,b),()))
        return self.unsafe[p]

    def choose(self,origin,center,kind,avoid,threats=()):
        near=[q for q in self.floor if dist(q,origin)<=5 and self.floor[q][7+kind]]
        src=self.floor[min(near,key=lambda q:dist(q,origin))] if near else None
        def zone(row):
            return row[10] if row and len(row)>10 and row[10]!=65535 else None
        z=zone(src)
        best=None
        for p,r in self.options.items():
            gap=dist(p,origin)
            if not r[7+kind] or not 4<=gap<=15 or p==avoid or dist(p,center)<6:
                continue
            if z is not None and zone(r) not in (None,z):
                continue
            if threats and min(dist(p,q) for q in threats)<max(15,min(dist(origin,q) for q in threats)):
                continue
            if (any(dist(p,q)<4 for q in self.targets) or any(dist(p,q)<5 for q in self.centers)
                    or self.danger(p)):
                continue
            x,y=p
            nearby=sum(self.busy[i,j] for i in range(x-2,x+3) for j in range(y-2,y+3))
            if nearby>3:
                continue
            # Penalize having to cut through a wall of buildings or tanks.
            length=round(gap)
            crossing=0
            for n in range(1,length):
                q=tuple(round(c+(d-c)*n/length) for c,d in zip(origin,p))
                if threats and any(dist(q,t)<min(10,dist(origin,t))-1 for t in threats):
                    crossing=24
                    break
                crossing+=6*(q in self.occupied)+min(self.busy[q],2)
            if crossing>=24:
                continue
            score=(5*nearby+2*crossing+abs(gap-8)+(4 if src and src[3]!=r[3] else 0),p)
            if best is None or score<best:
                best=score
        if best:
            self.targets.append(best[1])
            return best[1]
