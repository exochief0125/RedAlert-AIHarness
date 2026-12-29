"""Player-directed field operations, advanced from observations, not admission ACKs."""
from dataclasses import dataclass,field
from math import ceil,dist
from pathlib import Path
import re

from assault_roster import is_naval,roster
from bot_rules import factory_snapshot
from mission_intel import YARDS
from raid_assets import ENGINEERS,CARRIERS,capacity,pick,product,prerequisite
from raid_intent import KINDS
from scout_contact import advance_route

SCOUT_DOGS={'DOG','ADOG','YDOG'}
SCOUTS=SCOUT_DOGS|{'E1','E2','INIT','KNIGHT','KINGS','GGI','FLAKT','HARP','COVE'}


def multi_engineer(wd):
    try:
        text=(Path(wd)/'spawn.ini').read_text(encoding='utf-8-sig',errors='replace')
    except OSError:
        return False
    return bool(re.search(r'(?im)^\s*MultiEngineer\s*=\s*(?:yes|on|true|1)\b',text))


def crew_size(target,multi):
    # MO 3.3.6 Ares: damage 34% of Strength until health <=35%.
    # At most three engineers per wave. Re-observe after repairs and losses.
    if not multi or target['type']=='CAOILD' or target.get('side')==3:
        return 1
    maximum=target.get('max') or 1
    damage=ceil(maximum*34/100)
    return max(1,min(3,1+ceil((100*target['hp']-35*maximum)/(100*damage))))


@dataclass
class Ride:
    uid:int
    start:list
    seats:int
    people:list=field(default_factory=list)
    aboard:list=field(default_factory=list)
    pending:int=0
    sent:int=-1
    tries:int=0
    pickup:list=None
    dest:list=None
    blocked:set=field(default_factory=set)
    unloading:int=-1
    dropped:bool=False
    home:bool=False
    lost:bool=False


class Operation:
    def __init__(self,plan,grid,multi):
        self.plan,self.grid,self.multi=plan,grid,multi
        self.kind=plan.kind
        self.name=('送工程师' if plan.kind=='drop' else '工程师夺取'+KINDS[plan.kind])
        self.status='核实目标和可用部队'
        self.phase='search'
        self.done=False
        self.success=False
        self.locked=set()
        self.reserved=set()
        self.home=None
        self.target=None
        self.scout=None
        self.scout_routes={}
        self.point=None
        self.visited=set()
        self.goal=None
        self.crew=[]
        self.rides=[]
        self.orders=[]
        self.assigned={}
        self.placed=set()
        self.attempt={}
        self.since=self.start=None
        self.march={}
        self.last_queue={}
        self.outcome=''
        self.stop=False

    def change(self,stage):
        self.phase=stage
        self.since=self.frame

    def finish(self,text,ok=False):
        self.done=True
        self.success=ok
        self.status=text

    def send(self,op,uid,**args):
        if uid in self.own and not any(uid in a['units'] for a in self.orders):
            self.orders.append(dict(op=op,units=[uid],**args))

    def walk(self,u,dest,within=2):
        """Do not restart a route every frame. Return True on persistent obstruction."""
        uid=u['id']
        gap=dist(u['cell'],dest)
        if gap<=within:
            if u.get('moving') or u.get('destination'):
                if self.frame-self.attempt.get(('stop',uid),-500)>64:
                    self.send('stop',uid)
                    self.attempt['stop',uid]=self.frame
            return False
        old=self.march.get(uid)
        if not old or old[0]!=dest:
            self.march[uid]=(list(dest),gap,self.frame,self.frame)
            self.send('move',uid,cell=list(dest))
            return False
        _,best,progress,last=old
        if gap<best:
            best,progress=gap,self.frame
        if self.frame-progress>240:
            self.march.pop(uid,None)
            return True
        if self.frame-last>=80 and (not u.get('moving') or self.frame-progress>=144):
            self.send('move',uid,cell=list(dest))
            last=self.frame
        self.march[uid]=(list(dest),best,progress,last)
        return False

    def near(self,point,origin,blocked=(),radius=5):
        """Select a ground approach on the near side, leaving space to disembark."""
        candidates=[]
        for dx in range(-radius-1,radius+2):
            for dy in range(-radius-1,radius+2):
                c=(point[0]+dx,point[1]+dy)
                if not radius-1<=dist(point,c)<=radius+1 or c in blocked or c in self.walls:
                    continue
                if self.grid and self.grid.raw(self.grid.percent(c))!=list(c):
                    continue
                if c in self.bad:
                    continue
                risk=sum(max(0,8-dist(c,e)) for e in self.danger)
                candidates.append((dist(c,origin)+risk*2,c))
        return list(min(candidates)[1]) if candidates else None

    def train_scout(self,s,player):
        """One inexpensive scout. Do not purge a whole combat queue to get one."""
        choices=[a for a in s.get('buildable',()) if a['type'] in SCOUTS and
                 a.get('lane','Infantry')=='Infantry' and a.get('kind',0)==0]
        line='Infantry'
        if choices:
            code=min(choices,key=lambda a:(a['type'] not in SCOUT_DOGS,
                     a.get('cost') or 9999,a['type']))['type']
        else:
            # Basic scouts and engineers use the same barracks.
            line='Building'
            code=prerequisite(s,'engineer')
        if not code:
            self.status='尚无可用侦察兵，等待兵营或兵种解锁'
            return
        f=s['factories'].get(line,{})
        if f.get('type') and f['type']!=code:
            self.status=f"等待{f['type']}出厂再确认侦察人选"
            return
        self.locked.add(line)
        if line=='Building':
            player.placement.sync(s)
            player.placement.plans[line]=(code,'就近')
        self.status=f'等待侦察兵或前置出厂：{code}'
        if (not f.get('type') and code not in s.get('reserved_buildings',())
                and s.get('money',0)>0 and self.frame-self.last_queue.get(code,-500)>=64):
            self.orders.append(dict(op='queue',units=[],product=code))
            self.last_queue[code]=self.frame

    def search(self,s,book,player):
        self.locked.clear()
        if self.kind=='drop':
            if not self.grid or not self.plan.region:
                self.finish('缺少可确认的送达位置')
                return
            self.goal=self.grid.raw(list(self.plan.region))
        else:
            self.target=book.choose(s,self.kind,self.plan.region,self.home)
            if self.target:
                self.goal=self.target['cell']
        if self.goal:
            self.scout=None
            self.change('assemble')
            return
        if self.frame-self.since>5400:
            self.finish('侦察未找到指定目标，未派工程师盲冲')
            return
        if self.scout not in self.own:
            scouts=[u for u in roster(s)[0] if u['kind'] in (0,1) and not u.get('target')
                    and u['type'] not in CARRIERS and not u.get('deployed')
                    and not u.get('PassengerCount') and not is_naval(u['type'])]
            u=min(scouts,key=lambda a:(a['type'] not in SCOUT_DOGS,a.get('moving') or 0,
                                       a.get('max',0),a['id']),default=None)
            if not u:
                u=pick(s,'carrier',near=self.home,preferred=self.plan.preferred)
            if not u:
                self.scout=None
                self.train_scout(s,player)
                return
            self.scout=u['id']
            self.scout_routes.clear()
        scout=self.own[self.scout]
        if self.point is None and self.grid:
            self.point=book.scout_cell(s,self.plan.region,self.home,self.visited)
        self.status='侦察目标方位，未确认建筑前不派工程师'
        if self.point:
            self.orders.extend(advance_route(s,self.scout_routes,[scout],self.point))
            route=self.scout_routes.get(self.scout)
            if not route or route.done or (route.mode=='侦察' and dist(scout['cell'],self.point)<=3):
                self.visited.add(tuple(self.point))
                self.point=None
                self.scout_routes.clear()
            elif route.mode!='侦察':
                self.status=f'前哨{route.mode}（{route.reason}），工程师留在后方'

    def recruit(self,s,player,cancel,needs):
        factories=factory_snapshot(s)
        wanted={}
        for role,count in needs:
            line='Vehicle' if role=='carrier' else 'Infantry'
            f=factories.get(line,{})
            allowed=CARRIERS if role=='carrier' else ENGINEERS
            code=f.get('type') if f.get('type') in allowed else product(s,role,self.plan.preferred)
            if code:
                n=ceil(count/capacity(code)) if role=='carrier' else count
                wanted[line]=(code,n,allowed)
                continue
            pre=prerequisite(s,role)
            if pre:
                wanted.setdefault('Building',(pre,1,{pre}))
        self.locked=set(wanted)
        if not wanted:
            self.status='缺少可用工程师或载具，等待科技与生产条件'
            return
        for line,(code,n,allowed) in wanted.items():
            player.tail.pop(line,None)
            player.staged.pop(line,None)
            f=factories.get(line,{})
            if line=='Building' and f.get('type') and f.get('ready'):
                player.placement.sync(s)
                player.placement.plans.setdefault(line,(f['type'],'就近'))
            # A carrier or engineer already in the queue counts. Cancel only the
            # conflicting items, reread the factory before issuing replacements.
            self.orders.extend(cancel(f,allowed,32-len(self.orders)))
        cancelling=bool(self.orders)
        for line,(code,n,allowed) in wanted.items():
            f=factories.get(line,{})
            if line=='Building' and (not f or f.get('type')==code):
                player.placement.sync(s)
                player.placement.plans[line]=(code,'就近')
            if f.get('type') or code in s.get('reserved_buildings',()) or s.get('money',0)<=0:
                continue
            if self.frame-self.last_queue.get(code,-500)<64:
                continue
            if len(self.orders)+n>32:
                continue
            self.orders.extend(dict(op='queue',units=[],product=code) for _ in range(n))
            self.last_queue[code]=self.frame
        self.status='等待出厂或前置建成：'+'、'.join(f'{code}×{n}' for code,n,_ in wanted.values())
        if cancelling:
            self.status='清理冲突订单，优先准备工程师与载具'
        if s.get('money',0)<=0:
            self.status='等待生产资金恢复'

    def assemble(self,s,player,cancel):
        if self.frame-self.since>6000:
            self.finish('人员或运力不足，未出发')
            return
        n=crew_size(self.target,self.multi) if self.target else 1
        self.crew=[i for i in self.crew if i in self.own]
        while len(self.crew)<n:
            u=pick(s,'engineer',near=self.home,exclude=self.crew)
            if not u:
                break
            self.crew.append(u['id'])
        self.crew=self.crew[:n]
        self.rides=[r for r in self.rides if r.uid in self.own and not self.own[r.uid].get('PassengerCount')]
        seats=sum(r.seats for r in self.rides)
        while self.plan.ride and seats<n:
            avoid={r.uid for r in self.rides}
            car=pick(s,'carrier',near=self.home,exclude=avoid,preferred=self.plan.preferred,
                     minimum=1 if self.plan.preferred else n-seats)
            car=car or pick(s,'carrier',near=self.home,exclude=avoid,preferred=self.plan.preferred)
            if not car:
                break
            space=min(capacity(car['type']),car.get('TransportSpaceLeft',capacity(car['type'])))
            if space<=0:
                break
            self.rides.append(Ride(car['id'],list(car['cell']),space))
            seats+=space
        needs=[]
        if len(self.crew)<n:
            needs.append(('engineer',n-len(self.crew)))
        if self.plan.ride and seats<n:
            needs.append(('carrier',n-seats))
        if needs:
            self.recruit(s,player,cancel,needs)
            return
        self.locked.clear()
        if not self.plan.ride:
            if self.kind!='drop':
                self.placed.update(self.crew)
            self.change('approach')
            return
        waiting=list(self.crew)
        for r in self.rides:
            r.people=waiting[:r.seats]
            del waiting[:r.seats]
            car=self.own[r.uid]
            r.start=list(car['cell'])
            if dist(r.start,self.home)>7 or dist(r.start,self.goal)<15:
                away=[2*h-g for h,g in zip(self.home,self.goal)]
                blocked={tuple(o.start) for o in self.rides if o is not r}
                r.start=self.near(self.home,away,blocked,4) or self.home
        self.rides=[r for r in self.rides if r.people]
        self.change('load')

    def load(self):
        if self.frame-self.since>1500:
            self.recall('登车受阻，未出发')
            return
        fetching=False
        for r in self.rides:
            car=self.own.get(r.uid)
            if not car:
                self.recall('载具损失，取消本轮出发')
                return
            count=car.get('PassengerCount') or 0
            if r.pending and count==len(r.aboard)+1 and r.pending not in self.own:
                r.aboard.append(r.pending)
                r.pending=0
                r.tries=0
            if count!=len(r.aboard):
                if self.frame-r.sent>80:
                    self.recall('乘员变化不符，未发车')
                return
            if len(r.aboard)>=len(r.people):
                continue
            uid=r.people[len(r.aboard)]
            unit=self.own.get(uid)
            if not unit:
                if self.frame-r.sent>48:
                    self.recall('工程师失联，未确认登车')
                continue
            # An empty carrier may have just scouted the far side of the map.
            # Fetch its passenger before enter, which otherwise sends the
            # engineer on foot all the way to the vehicle's current position.
            gap=dist(car['cell'],unit['cell'])
            if not r.pending and (gap>7 or r.pickup and gap>4):
                fetching=True
                if not r.pickup or dist(r.pickup,unit['cell'])>4:
                    occupied={tuple(o.pickup) for o in self.rides if o is not r and o.pickup}
                    r.pickup=self.near(unit['cell'],car['cell'],r.blocked|occupied,2)
                if r.pickup and self.walk(car,r.pickup,1):
                    r.blocked.add(tuple(r.pickup))
                    r.pickup=None
                continue
            r.pickup=None
            if car.get('moving') or car.get('destination'):
                if self.frame-r.sent>48:
                    self.send('stop',r.uid)
                    r.sent=self.frame
                continue
            if self.frame-r.sent<96 and r.pending:
                continue
            if r.tries>=2 or tuple(car['cell']) in self.walls:
                site=self.near(car['cell'],unit['cell'],radius=3)
                if site:
                    self.send('move',r.uid,cell=site)
                    r.tries=0
                    r.sent=self.frame
                    continue
            self.send('enter',uid,target=r.uid)
            r.pending=uid
            r.sent=self.frame
            r.tries+=1
        self.status=f'登车确认 {sum(len(r.aboard) for r in self.rides)}/{len(self.crew)}，共{len(self.rides)}辆车'
        if fetching:
            self.status='运输车前往接人，'+self.status
        if all(len(r.aboard)==len(r.people) for r in self.rides):
            self.change('approach')

    def recall(self,msg,ok=False):
        self.outcome=msg
        self.success=ok
        self.change('return')

    def homeward(self,r):
        if r.lost:
            return
        r.home=False
        car=self.own.get(r.uid)
        if not car:
            r.lost=True
            return
        if dist(car['cell'],r.start)<=1.5 and dist(car['cell'],self.home)<=7 and not car.get('moving') and not car.get('destination'):
            if car.get('PassengerCount'):
                if self.frame-r.sent>=80:
                    self.send('unload',r.uid)
                    r.sent=self.frame
                return
            r.home=True
            return
        if self.walk(car,r.start,0.25):
            r.blocked.add(tuple(r.start))
            r.start=self.near(self.home,car['cell'],r.blocked) or r.start

    def approach(self,visible):
        if self.frame-self.since>4500:
            self.recall('无法安全抵达或完成交付')
            return
        if self.kind=='drop' and not self.plan.ride:
            unit=self.own.get(self.crew[0])
            if not unit:
                self.recall('工程师途中损失，未确认送达')
            elif dist(unit['cell'],self.goal)<=2:
                self.placed.add(unit['id'])
                self.change('capture')
            else:
                self.status='工程师徒步前往目标位置'
                self.walk(unit,self.goal)
            return
        for r in self.rides:
            if r.dropped or r.lost:
                continue
            car=self.own.get(r.uid)
            if not car:
                r.lost=True
                continue
            count=car.get('PassengerCount') or 0
            if r.unloading>=0:
                here=[i for i in r.people if i in self.own and dist(self.own[i]['cell'],self.goal)<=12]
                self.placed.update(here)
                if count==0 and len(here)==len(r.people):
                    r.dropped=True
                    continue
                if count==0 and self.frame-r.unloading>72:
                    r.dropped=True
                    continue
                if self.frame-r.unloading<144:
                    continue
                r.blocked.add(tuple(car['cell']))
                r.dest=None
                r.unloading=-1
            if not count:
                self.recall('乘员途中失联，未确认送达')
                return
            if self.target and not visible and dist(car['cell'],self.goal)<=6:
                # At a stale contact keep everyone aboard until a closer
                # look reacquires the building or TargetBook retires it.
                site=self.near(self.goal,car['cell'],r.blocked,2)
                if site and self.walk(car,site,0.25):
                    r.blocked.add(tuple(site))
                self.status='目标暂时失联，车载复查原址'
                continue
            if not r.dest:
                occupied={tuple(o.dest) for o in self.rides if o.dest and o is not r}
                r.dest=self.near(self.goal,car['cell'],r.blocked|occupied,4 if self.kind!='drop' else 2)
            if not r.dest:
                continue
            if dist(car['cell'],self.goal)<=6 and tuple(car['cell']) not in r.blocked and not car.get('moving') and not car.get('destination'):
                self.send('unload',r.uid)
                r.unloading=r.sent=self.frame
            elif self.walk(car,r.dest,1):
                r.blocked.add(tuple(r.dest))
                r.dest=None
        if all(r.dropped or r.lost for r in self.rides):
            self.change('capture')
        self.status='接近目标并核实下车' if not self.placed else f'确认下车 {len(self.placed)}/{len(self.crew)}'

    def capture(self,visible):
        if self.kind=='drop':
            self.recall('工程师已送达' if self.placed else '未确认送达',bool(self.placed))
            return
        if self.frame-self.since>1000:
            self.recall('未确认占领，目标受阻或已失联')
            return
        live=[i for i in self.crew if i in self.placed and i in self.own]
        if not live:
            if self.frame-max([self.since,*self.assigned.values()])>64:
                self.recall('工程师已消耗或损失，未确认占领')
            return
        if not visible or visible.get('shared'):
            self.status='重新侦察目标，等待本席位视野'
            for uid in live:
                u=self.own[uid]
                site=self.near(self.goal,u['cell'],radius=3)
                if site:
                    self.walk(u,site,1)
            return
        if visible['side']!=2 and not (self.kind=='oil' and visible['side']==3):
            self.recall('目标已不是可占领的敌方或中立建筑')
            return
        for uid in live[:crew_size(visible,self.multi)]:
            if self.frame-self.assigned.get(uid,-500)>=256 and self.own[uid].get('target')!=visible['id']:
                self.send('capture',uid,target=visible['id'])
                self.assigned[uid]=self.frame
        self.status=f"工程师接管中，目标耐久{visible['hp']}/{visible.get('max','?')}，等待归属变更"
        if self.plan.back:
            for r in self.rides:
                self.homeward(r)

    def advance(self,s,book,player,cancel):
        self.frame=s['frame']
        if self.start is None:
            self.start=self.since=self.frame
        actual={u['id']:u for u in s['objects'] if (u.get('hp') or 0)>0}
        self.own={i:u for i,u in actual.items() if u['side']==0}
        self.orders=[]
        self.walls={tuple(u['cell']) for u in actual.values() if u['kind']==3}
        self.bad={tuple(r[:2]) for r in (s.get('survey') or {}).get('terrain',()) if len(r)>=9 and (r[6] or r[8]==0)}
        self.danger=[u['cell'] for u in actual.values() if u['side']==2 and u['kind'] in (0,1)]
        if self.home is None:
            home=next((o for o in self.own.values() if o['type'] in YARDS),None)
            home=home or pick(s,'carrier') or next(iter(self.own.values()),None)
            if not home:
                self.status='等待己方可用部队'
                return []
            self.home=list(home['cell'])
        obj=actual.get(self.target['id']) if self.target else None
        if self.stop and self.phase!='return':
            for uid in self.reserved:
                if uid in self.own and self.own[uid]['kind']==0:
                    self.send('stop',uid)
            self.recall('已撤回任务')
        if obj and self.phase!='return':
            if obj['side']==0 and obj['type']==self.target['type'] and obj['kind']==3:
                self.recall('已确认目标归我方',True)
            elif (obj['side']==1 or obj['kind']!=3 or obj['type']!=self.target['type']
                  or obj['side']==3 and self.kind!='oil'):
                self.recall('目标已易主或已改变')
            else:
                self.target=obj
        elif self.target and self.phase!='return':
            uid=self.target['id']
            if book.frame!=self.frame:
                book.observe(s)
            if (any(e.get('kind')=='killed' and e.get('unit')==uid for e in s.get('events',()))
                    or any(u['id']==uid and u.get('hp')==0 for u in s['objects'])):
                self.recall('目标已被摧毁，取消占领')
            elif uid not in book.contacts:
                self.recall('目标位置已复查为空或情报已过期，取消占领')
        if self.phase=='search':
            self.search(s,book,player)
            obj=actual.get(self.target['id']) if self.target else None
        if self.phase=='assemble':
            self.assemble(s,player,cancel)
        if self.phase=='load':
            self.load()
        if self.phase=='approach':
            self.approach(obj)
        if self.phase=='capture':
            self.capture(obj)
        if self.phase=='return':
            self.locked.clear()
            if self.plan.back or self.stop:
                for r in self.rides:
                    self.homeward(r)
            returned=sum(r.home for r in self.rides)
            lost=sum(r.lost for r in self.rides)
            if not self.rides or not self.plan.back and not self.stop:
                self.finish(self.outcome,self.success)
            elif returned+lost==len(self.rides):
                result='运输车已返家' if not lost else f'{returned}辆返家，{lost}辆损失'
                self.finish(self.outcome+'，'+result,self.success and not lost)
            elif self.frame-self.since>3200:
                self.finish(self.outcome+'，未确认全部车辆返家')
            else:
                self.status=self.outcome+f'，返家 {returned}/{len(self.rides)}'
        self.reserved=set(self.crew)|{r.uid for r in self.rides}
        if self.scout is not None:
            self.reserved.add(self.scout)
        return self.orders
