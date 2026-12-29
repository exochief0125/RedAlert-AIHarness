"""One explicit player objective per seat. Advance only against fresh engine state."""
import re

from base_route import BaseRoute
from bot_rules import LANE_NAMES, STRUCTURES, factory_snapshot, lane
from economy import MINERS, POWER, REFINERIES
from mission_intel import MCVS, is_mcv
from player_intent import mentions, parse, Request
from player_tools import ready, WAYPOINT
from raid_intent import interpret, withdraw
from raid_target import TargetBook
from raid_task import Operation
from assault import Assault,assault_command
from standing_orders import StandingOrders, ECON

# First use live offers. The paths below only repair missing prerequisites.
PATHS = {
    'YACNST': ('PCV','YAPOWR','YARIREFN','YAWEAP','YAPSIS'),
    'GACNST': ('AMCV','GAPOWR','GAREFN','GAWEAP','GAAIRC'),
    'NACNST': ('SMCV','NAPOWR','NAREFN','NAWEAP','NARADR'),
    'FACNST': ('FMCV','FATRAP','FAREFN','FAWEAP','FACLDP'),
}


def cancel_batch(f, keep, limit):
    """VERA deletes one matching tail before the current item. Never cancel a finished head."""
    head = f.get('type')
    if not head or not limit:
        return []
    items = []
    for t,n in f.get('排队明细',()):
        if t not in keep:
            items.extend([t]*min(n,limit-len(items)))
    if head not in keep and not f.get('ready') and len(items)<limit:
        items.append(head)
    return [dict(op='cancel',units=[],product=t) for t in items]


class Priority:
    def __init__(self,grid,multi=False):
        self.grid = grid
        self.book = TargetBook(grid)
        self.multi = multi
        self.operation = None
        self.returning = None
        self.req = self.route = self.growth = None
        self.cursor = self.mid = self.revision = 0
        self.primary = ''
        self.attack = None
        self.last_army = set()
        self.locked = set()
        self.clear = False
        self.last = None
        self.remember = {}
        self.baseline = set()
        self.reserved = set()
        self.released = set()
        self.delivered = set()
        self.stuck = self.cancelled = None
        self.latest_text = ''
        self.latest_player = 0
        self.latest_assault = (0,None)
        self.mass=False
        self.standing=StandingOrders(grid)
        self.sentries=set()

    @property
    def active(self):
        return self.req is not None or bool(self.standing.stop_ids or self.returning or self.attack and not self.attack.done)

    @property
    def status(self):
        parts = []
        if self.attack and (not self.attack.done or self.attack.mid>=self.mid):
            parts.append(self.attack.status)
        if self.primary and (self.req or not parts):
            parts.append(self.primary)
        if self.returning:
            parts.append('上批车组撤回中')
        if persistent:=self.standing.context():parts.insert(0,persistent)
        return ' / '.join(parts)

    def recall_previous(self):
        if self.operation and self.operation.reserved:
            self.operation.stop = True
            self.returning = self.operation
        self.operation = None
        self.reserved.clear()

    def note(self,msg):
        self.primary = f'#{self.mid} {self.label}｜{msg}'

    def finish(self,msg):
        self.note(msg)
        self.released.update(self.locked)
        self.req = self.route = None
        self.operation = None
        self.locked.clear()
        self.reserved.clear()
        self.revision += 1
        return []

    def receive(self,mid,text,s,memo='',*,production_only=False):
        if mid<=self.mid:
            return
        if self.attack and self.attack.done:
            self.attack=None
        human=not (memo or production_only)
        command=assault_command(text) if human else None
        standing=self.standing
        kind=standing.read(mid,text,s,command) if human else None
        explicit=None
        if kind in ('stop','retreat'):
            self.last_army=set(standing.stop_ids)
            self.latest_assault=(mid,kind)
            self.mid=mid
            self.revision+=1
            self.returning=None
            if self.operation:
                self.finish('已停止外派')
            if not self.req:self.primary=''
            if kind=='retreat' and self.attack and not self.attack.done:
                # The co-op controller knows the original detachment and airfields.
                self.attack.mid=mid
                self.attack.cancel='retreat'
                standing.stop_ids.clear()
                standing.direct.clear()
            else:
                self.attack=None
            # Allow a separate order in the same message to keep production running.
            for part in re.split('[,，。；;]',text):
                if re.search(r'造|生产|训练|建造',part) and not re.search(r'不|别|禁止|取消|停止',part):
                    explicit=parse(part,s,self.req)
                    if explicit:break
            if not explicit:return
            command=None
        elif kind in ('task','spy'):
            self.mid=mid
            self.revision+=1
            if kind=='spy':explicit=standing.spy_request(s)
            if not self.req:self.primary=''
            if not explicit:return
            command=None
        elif kind=='go':
            self.latest_assault=(mid,command if isinstance(command,tuple) else ('go',()))
            if self.mass or not isinstance(command,tuple):
                self.mid=mid
                self.revision+=1
                if not self.req:self.primary='已恢复自主行动'
                return
        elif standing.hold:
            command=None
        if command and (self.attack or isinstance(command,tuple)):
            self.mid=mid
            self.revision+=1
            if isinstance(command,tuple):
                self.attack=Assault(mid,command[1],self.grid)
            else:
                self.attack.mid=mid
                self.attack.cancel=command
            return
        if human and self.operation and withdraw(text):
            self.mid = mid
            self.revision += 1
            self.operation.stop = True
            self.note('撤回任务，准备撤离')
            return
        plan = None if explicit or standing.hold or production_only else interpret(text,memo)
        if plan:
            self.mid = mid
            self.revision += 1
            if not self.operation or self.operation.plan!=plan:
                self.recall_previous()
                self.operation = Operation(plan,self.grid,self.multi)
                self.released.update(self.locked)
                self.locked.clear()
                self.reserved.clear()
            self.req = Request('FIELD','')
            self.route = self.cancelled = None
            self.clear = False
            self.label = self.operation.name
            self.note(self.operation.status)
            return
        if memo:
            return
        req = explicit or parse(text,s,self.req)
        if not req:
            return
        if self.operation:
            if req.product=='FIELD':
                return
            self.recall_previous()
            self.req = None
        if req.product and kind!='spy' and not memo:
            standing.focus={'ZEP':'基洛夫','SPY':'间谍','SBTR':'间谍','INTRUDER':'间谍','CLAIR':'间谍'}.get(req.product,req.product)
        prev = self.req
        self.mid = mid
        self.revision += 1
        self.cancelled = prev if not req.product and not req.clear else None
        if self.cancelled:
            self.req = req
            self.note('撤回中，核对未完成订单')
            return
        self.req = req
        self.clear = req.clear or (self.clear and bool(prev))
        self.locked = set(LANE_NAMES) if self.clear else {req.line}
        self.released.clear()
        self.stuck = None
        self.last = None
        if not prev or req.product!=prev.product:
            self.delivered.clear()
            self.remember.clear()
            self.baseline = {u['id'] for u in s['objects'] if u['side']==0}
        if not prev or (req.target,req.deploy)!=(prev.target,prev.deploy):
            self.route = BaseRoute(req.target,req.deploy) if req.target else None
            self.reserved.clear()
        self.label = ('基地车' if req.product=='MCV' else f'{req.product}×{req.count}' if req.product else '清空队列')
        if req.target:
            dest = '地图中间' if req.target==(50,50) else str(req.target)
            self.label += '→'+dest+('展开' if req.deploy else '停驻')
        head = s.get('factories',{}).get(req.line,{})
        if req.product and req.product!='MCV' and head.get('type') and head['type']!=req.product:
            self.note('已接管，等已完工首件交付后优先排产' if head.get('ready') else
                      '已接管，将自动撤销同线冲突订单再优先排产，无需确认')
        else:
            self.note('已接管，等待核对产线')

    def poll(self,panel,s):
        for mid,role,body,*_ in panel.db.rows(panel.sid,self.cursor):
            if role=='玩家':
                self.latest_player,self.latest_text = mid,body
                self.receive(mid,body,s)
            elif role=='AI' and self.latest_player>self.mid:
                # A late assistant explanation cannot reinstate an old task.
                for parent,_,brief in panel.db.agreements(panel.sid):
                    if parent==self.latest_player:
                        if brief.startswith('工程行动|'):
                            self.receive(parent,self.latest_text,s,brief)
                        elif self.semantic(brief,s):
                            self.receive(parent,brief,s,production_only=True)
            self.cursor = mid

    def semantic(self,brief,s):
        # Only accept a grounded production handoff for the newest player turn.
        # Never let generated text widen a cancellation to unrelated lanes.
        from player_intent import ASK, BASE, destination
        text = self.latest_text.upper()
        if ASK.search(text) or re.search(r'不|别|取消|停止|撤|假设|没让|[“”]|上局|原来|我自己',text):
            return False
        if not brief.startswith('优先生产') or not re.search(r'你|请|帮|来|搞|整|急|先|给|需要|想要|准备|安排|马上',text):
            return False
        task = parse(brief,s,self.req)
        if not task or task.clear or not task.product:
            return False
        if task.product=='MCV':
            return bool(re.search(BASE,text) and (not task.target or task.target==destination(text)))
        return mentions(text,task.product,{a['type'] for a in s.get('buildable',())})

    def progress(self,s,key):
        if self.stuck is None or self.stuck[0]!=key:
            self.stuck = (key,s['frame'])
        return s['frame']-self.stuck[1]

    def publish(self,s,panel=None):
        if self.book.frame!=s['frame']:
            self.book.observe(s)
        if self.growth is not None:
            s['growth_yard'] = self.growth
        if self.status:
            s['player_priority'] = self.status
            if panel:
                panel.view['priority'] = self.status
        if getattr(self.req,"product","") not in ('','MCV','FIELD'):
            s['_priority_product'] = self.req.product
        else:
            s.pop('_priority_product',None)
        s['_priority_revision'] = self.revision
        s['_order_version']=self.standing.version
        s['standing_orders']=self.standing.context()
        s['order_focus']=self.standing.focus
        s['_player_order']=dict(mid=self.standing.mid,hold=bool(self.standing.hold),
                                kind=self.standing.direct.kind,spy=self.standing.spy)

    def protect(self,old,s,player,actions,managed=()):
        # A model request can return after a priority task started or finished.
        stale = old.get('_priority_revision',0)!=self.revision
        lines = self.locked | set(managed) | (self.released if stale else set())
        if self.standing.hold:
            actions=[a for a in actions if isinstance(a,dict) and a.get('op') in ECON|{'stop'}]
        protected=self.reserved | self.standing.reserved | self.sentries | (self.attack.members if self.attack and not self.attack.done else set())
        if self.returning:
            protected |= self.returning.reserved
        if stale:
            protected=protected|self.last_army
        if not lines and not protected:
            return actions,[]
        lookup = {a['type']:lane(a) for state in (old,s) for a in state.get('buildable',())}
        lookup.update({f['type']:k for state in (old,s) for k,f in state['factories'].items() if f.get('type')})
        clean,errors = [],[]
        for i,a in enumerate(actions):
            if not isinstance(a,dict):
                clean.append(a)
                continue
            op = a.get('op')
            if op=='plan_waypoint' and type(a.get('waypoint'))==int:
                op = WAYPOINT.get(a['waypoint'],op)
            line = lookup.get(str(a.get('product','')).upper())
            if op=='take_product':
                line = {2:'Infantry',3:'Vehicle',4:'Naval',5:'Aircraft'}.get(a.get('factory')) if type(a.get('factory'))==int else None
            conflict = op in ('queue','pause','cancel','place','take_product') and line in lines
            if self.operation:
                if op=='enter' and type(a.get('target'))==int and a['target'] in self.reserved:
                    conflict = True
                target = self.operation.target
                if target and op in ('attack','capture','plant_c4') and a.get('target')==target['id']:
                    conflict = True
            if op=='queue' and s.get('_player_reserve',0)>0:
                product = str(a.get('product','')).upper()
                if product not in MINERS and product not in POWER and product not in REFINERIES:
                    conflict = True
            units = a.get('units') or player.groups.get(str(a.get('group')),[])
            if isinstance(units,list) and any(type(uid)==int and uid in protected for uid in units):
                left = [uid for uid in units if type(uid)==int and uid not in protected]
                if left:
                    a = dict(a,units=left)
                    a.pop('group',None)
                else:
                    conflict = True
            if conflict:
                errors.append([i,'自动建设正使用该产线' if line in managed else '玩家优先任务已接管该产线、部队或目标'])
            else:
                clean.append(a)
        return clean,errors

    def advance(self,s,player):
        s.pop('_player_reserve',None)
        if not ready(s):
            return []
        issued=self.standing.advance(s,self.reserved)
        if issued:return list(issued)
        if not self.active:return []
        # Production may preempt a mission immediately. Let occupied cars
        # finish the return trip before assigning them to a new pickup.
        orders=self._primary(s,player) if self.req and not (self.operation and self.returning) else []
        busy=self.reserved.copy()
        if self.returning:
            busy.update(self.returning.reserved)
            if len(orders)+len(self.returning.reserved)<=32:
                orders.extend(self.returning.advance(s,self.book,player,cancel_batch))
                if self.returning.done:
                    self.returning=None
        if self.attack and not self.attack.done:
            avoid=self.operation.target['id'] if self.operation and self.operation.target else None
            extra=self.attack.advance(s,self.book,busy,avoid,32-len(orders))
            for group in list(player.routes):
                if self.attack.members.intersection(group):
                    del player.routes[group]
            orders.extend(extra)
            if self.attack.done:
                self.revision+=1
                self.last_army=self.attack.members.copy()
        return orders

    def _primary(self,s,player):
        stamp = (self.revision,s['frame'])
        if self.last==stamp:
            return []
        self.last = stamp
        if self.operation:
            task = self.operation
            orders = task.advance(s,self.book,player,cancel_batch)
            self.released.update(self.locked-task.locked)
            self.locked = task.locked.copy()
            self.reserved = task.reserved.copy()
            for group in list(player.routes):
                if self.reserved.intersection(group):
                    del player.routes[group]
            self.note(task.status)
            if task.done:
                self.finish(task.status)
            return orders
        req = self.req
        if self.cancelled:
            # A withdrawal must also reach the engine, not just hide the task.
            prev = self.cancelled
            products = set(MCVS) if prev.product=='MCV' else {prev.product}
            f = factory_snapshot(s).get(prev.line,{})
            in_line = {t for t,_ in f.get('排队明细',())} | {f.get('type')}
            cancellations = cancel_batch(f,in_line-products,31)
            if self.route and self.route.uid and any(u['side']==0 and u['id']==self.route.uid
                    and u.get('moving') and is_mcv(u) for u in s['objects']):
                cancellations.insert(0,dict(op='stop',units=[self.route.uid]))
            if cancellations:
                return cancellations
            self.cancelled = None
            self.clear = False
            return self.finish('已撤回，未继续排产或展开')
        own = [u for u in s['objects'] if u['side']==0 and (u.get('hp',0)>0 or u.get('constructing'))]
        have = {u['type'] for u in own}
        offers = {a['type']:a for a in s.get('buildable',())}
        factories = factory_snapshot(s)
        line = req.line
        f = factories.get(line,{})
        base = req.product=='MCV'
        cars = [u for u in own if is_mcv(u) and u['type']!='XPCV' and not u.get('deployed')]
        moving = base and (cars or self.route and self.route.uid is not None)
        wanted = {req.product} if not base else set(MCVS)
        path = next((p for y,p in PATHS.items() if y in have),())
        code = req.product
        repair = None
        if base:
            code = next((t for t in (*path[:1],*MCVS) if t in offers),None)
            if not moving and not code and f.get('type') not in wanted:
                repair = next((t for t in path[1:] if t not in have and (t in offers or
                               t==factories.get('Building',{}).get('type'))),None)
        # When cash is short, let the priority head finish before feeding more
        # autonomous batches. Do not prevent restoration of power or income.
        if not moving:
            product = repair or (f.get('type') if f.get('type') in wanted else code)
            price = offers.get(product,{}).get('cost') or 0
            balance = next((r['balance'] for r in s.get('commitments') or []
                           if r.get('head')==product and type(r.get('balance'))==int),price)
            if balance>s.get('money',0):
                s['_player_reserve'] = balance
        self.locked = set(LANE_NAMES) if self.clear else {line}
        if repair:
            self.locked.add('Building')
        for k in self.locked:
            player.tail.pop(k,None)
            player.staged.pop(k,None)
        if base:
            self.reserved = {u['id'] for u in cars}
            if self.route and self.route.uid:
                self.reserved.add(self.route.uid)
            for key in list(player.routes):
                if self.reserved.intersection(key):
                    del player.routes[key]
        # An existing MCV can leave immediately, even with a full 32-order batch.
        orders = self.route.advance(s,self.grid) if moving and self.route else []
        route_count = len(orders)
        for k in dict.fromkeys([line,*LANE_NAMES]):
            if k not in self.locked:
                continue
            q = factories.get(k,{})
            keep = wanted if k==line else {repair} if k=='Building' and repair else set()
            orders.extend(cancel_batch(q,keep,32-len(orders)))
            if k in STRUCTURES and q.get('ready') and q.get('type') and q['type'] not in s.get('reserved_buildings',()):
                player.placement.sync(s)
                player.placement.plans.setdefault(k,(q['type'],'就近'))
        if len(orders)>route_count:
            queue_key = tuple((k,f.get('type'),f.get('queued')) for k,f in factories.items() if k in self.locked)
            stalled = self.progress(s,('cancel',queue_key))
            if stalled>240:
                self.note('撤销未生效，等待生产线更新，保留玩家优先权')
                if s['frame']-self.remember.get('cancel',-1000)<96:
                    return orders[:route_count]
                self.remember['cancel'] = s['frame']
            else:
                self.note(f'正在撤销冲突订单×{len(orders)-route_count}，等待引擎确认')
            return orders
        if self.clear:
            self.clear = False
            self.released = self.locked.copy()
            self.locked = {line} if line else set()
            if repair:
                self.locked.add('Building')
            self.revision += 1
        if not req.product:
            return self.finish('未完工队列已清空')
        if moving:
            if not self.route:
                return self.finish('已确认己方有可用基地车')
            self.note(self.route.status)
            if self.route.done:
                if self.route.yard_id is not None:
                    self.growth = self.route.yard_id
                return self.finish(self.route.status)
            if self.route.failed:
                if not cars and '不在可控列表' in self.route.status and path:
                    self.route = BaseRoute(req.target,req.deploy)
                    self.note('原基地车已损失，重新组织生产')
                    return []
                return self.finish('未完成，'+self.route.status)
            return orders
        self.delivered.update(u['id'] for u in own if u['id'] not in self.baseline
                              and u['type']==code and not u.get('constructing'))
        produced = len(self.delivered)
        if not base and produced>=req.count:
            s.pop('_player_reserve',None)
            return self.finish(f'已确认新增{produced}件')
        head = f.get('type')
        stalled = self.progress(s,(head,f.get('progress'),f.get('queued'),f.get('ready'),repair))
        if head and stalled>=240:
            self.note(f'{head}已完工，出厂或放置受阻，请疏通出口或腾地' if f.get('ready')
                      else f'{head}生产停滞，请检查资金、电力和工厂状态')
            return []
        if head and head not in wanted:
            self.note(f'等待已完工的{head}出厂或放置')
            return []
        if head in wanted:
            if line in STRUCTURES:
                player.placement.sync(s)
                player.placement.plans.setdefault(line,(head,'就近'))
            self.note(f'{LANE_NAMES[line]}队首{head}，'+('已完工，等待交付' if f.get('ready') else f"进度{f.get('progress',0)}%"))
            return []
        if repair:
            building = factories.get('Building',{})
            if building.get('type') and building['type']!=repair:
                self.note('等待已完工建筑放置')
                return []
            player.placement.sync(s)
            player.placement.plans['Building'] = (repair,'就近')
            if building.get('type') or repair in s.get('reserved_buildings',()):
                self.note(f'补齐前置{repair}，等待建成')
                return []
            code = repair
        if not code or code not in offers:
            self.note('等待基地车生产条件，检查车厂和科技建筑' if base else '等待恢复生产条件')
            return []
        if s.get('money',0)<=0:
            self.note('等待资金恢复')
            return []
        if code in s.get('reserved_buildings',()):
            self.note(f'{code}等待放置确认')
            return []
        if not base and line in STRUCTURES and code in have and any(
                u['type']==code and u['id'] not in self.baseline for u in own):
            self.note(f'等待{code}建成')
            return []
        key = ('queue',code)
        if stalled>=480 and not repair:
            self.note(f'尚未观察到{code}开工，检查工厂和生产条件')
            if s['frame']-self.remember.get(key,-1000)<144:
                return []
        if s['frame']-self.remember.get(key,-1000)<48:
            self.note(f'等待{code}队首回读')
            return []
        self.remember[key] = s['frame']
        count = 1 if base else min(5,req.count-produced)
        self.note(f'已请求{code}×{count}，等待队首确认')
        return [dict(op='queue',units=[],product=code) for _ in range(count)]
