"""Coordinate native skirmish orders with player tasks and the model mailbox."""
from math import dist

from assault import chunks
from area_combat import inside,PRODUCTION,armed
from defense_layout import GUNS
from battle_map import region
from start_scout import Search
from ground_probe import GroundProbe
from assault_roster import combat_crew,is_naval
from economy import MINERS
from high_ground import opportunity
from battle_strategy import public_choice
from front_intel import assess
from expansion import Expansion
from special_team import SpecialTeam
from force_plan import ForcePlan,regular
from production import BATCH,SCOUTS
from raid_assets import ENGINEERS
from strike_wave import StrikeWave,mobilizable,CONTROL
from super_build import LINES
from support_tasks import SupportTasks
from base_readiness import SectorGuard
from counterbattery import CounterBattery
from unit_roles import profile
from mass_assault import MassWave,ColumnPlan
from wing_support import WingSupport


# Match MO 3.3.6 [Countries] keys, including the original Headquaters spelling.
# Suggestions are conditional. Only a live sidebar offer can authorize an order.
DOCTRINES={
    'unitedstates':('美国','装甲护步兵，侦察防空空隙后空地同步拆产线，远炮先架好再压阵地。'),
    'europeans':('欧洲联盟','主力掩护远炮集火外层建筑，慢炮不带头，遇重甲先补反甲再推。'),
    'pacific':('太平洋阵线','检查要塞载员，空车不算满编。补反步护卫，等慢车跟上再突破。'),
    'ussr':('苏俄','装甲承伤，磁暴反甲。防空随队，重炮或空中攻城集中打产线。'),
    'latin':('拉丁同盟','早期步兵与快坦成群打薄弱侧。敌空军强则补防空，避免轻车冲重防。'),
    'chinese':('中国','先以麒麟等补装甲前排，慢重火力跟进。缩短补给线，抓稳一翼，不用慢车来回追兵。'),
    'psicorps':('心灵军团','用装甲护心控支援。遇免控或密集防线，改用常规反甲和远程攻城。'),
    'scorpioncell':('天蝎组织','快车和反甲突袭兵应对重装，正面有装甲掩护时集中攻城。根据敌防空评估空袭，控制部队不承担拆楼。'),
    'headquaters':('总部守卫','装甲稳住正面，保护远程输出，确认敌防空再用空军侧击产线。'),
    'guild1':('狂鲨先锋','近战重甲避开追逐，配远射和防空，把敌军压在狭口后再攻城。'),
    'guild2':('科洛尼亚侧翼','按敌情搭配对地和制空火力，打薄弱侧，范围火力须避开近战友军。'),
    'guild3':('最后堡垒','慢部队沿已探路集中，给攻城火力配前排，别让快兵先到先死。'),
}


class FieldCommand:
    def __init__(self,grid,*,mass=False):
        self.mass=mass
        self.wave=MassWave(grid) if mass else StrikeWave(grid)
        self.search=Search()
        self.probe=GroundProbe()
        self.plan=ColumnPlan() if mass else ForcePlan()
        self.wings=WingSupport() if mass else None
        self.support=SupportTasks(grid)
        self.sector=SectorGuard()
        self.counterbattery=CounterBattery()
        self.special=SpecialTeam(grid)
        self.expansion=Expansion(grid)
        self.assess_after=0
        self.fronts={}
        self.balance={}
        self.last_chat=0
        self.hold=False
        self.scout_due=0
        self.requested_area=None
        self.scouts=set()  # refreshed from the same tracker as model scout orders
        self.recall=None
        self.returning=set()
        self.return_until=0
        self.gap=0
        self.screened=0
        self.intercepts={}
        self.defend_after=0
        self.high_offer={}
        self.terrain_due=0
        self.grid=grid

    @property
    def protected(self):
        return ((self.wings.reserved if self.wings else set())|self.wave.members|self.returning|self.support.reserved|set(self.intercepts)|self.probe.reserved
                |self.special.reserved|self.expansion.reserved|self.sector.reserved|self.counterbattery.reserved)

    def observe(self,s,priority,report=None):
        self.wave.history.sync(s)
        self.search.observe(s)
        advice=dict((report or {}).get('决策',{}))
        if advice:
            advice['version']=report['版本']
        s['_doctrine']=advice
        if self.requested_area and (priority.active or s['frame']>=self.requested_area['until']
                or advice.get('area') and advice.get('version',0)>self.requested_area['version']):
            self.requested_area=None
        if self.mass:
            s['_committed']=sorted(self.wave.members)
            s['_mass_assault']=True
            advice.pop('regroup',None)
        self.plan.observe(s)
        if self.mass and self.wave.next_scan:
            # The muster counts only units on hand. A remote garrison or an
            # escort on an engineering mission does not cover a missing role.
            self.plan.mix=self.wave.mix.copy()
        if s['frame']>=self.terrain_due:
            self.high_offer=opportunity(s,self.grid) if self.plan.own and (s.get('survey') or {}).get('terrain') else {}
            self.terrain_due=s['frame']+208
        if advice.get('method')=='高地':
            s['_high_offer']=advice.get('site',self.high_offer)
        if self.intercepts:
            seen={u['id'] for u in s['objects'] if u['side']==2 and not u.get('shared')
                  and u['type'] in ENGINEERS and u.get('hp',0)>0}
            self.intercepts={i:(t,f) for i,(t,f) in self.intercepts.items()
                             if i in self.plan.unit and t in seen and 0<=s['frame']-f<64}
        if not self.recall and s['frame']>=self.return_until:
            self.returning.clear()
        mid,cmd=priority.latest_assault
        if mid>self.last_chat:
            self.last_chat=mid
            if self.mass:
                self.hold=cmd in ('retreat','stop')
                if self.hold:
                    self.wings=WingSupport()
                    # Only a player's own stop can revoke an already committed wave.
                    serial=self.wave.serial
                    self.wave=MassWave(self.grid)
                    self.wave.serial=serial
                    self.returning.clear()
                    self.recall=None
                    s['_committed']=[]
                self.requested_area=None
                self.wave.hint=(self.grid.raw(list(cmd[1])) if self.grid and
                                isinstance(cmd,tuple) and cmd[1] else None)
            elif cmd in ('retreat','stop'):
                self.hold=True
                self.requested_area=None
                if self.wave.members:
                    self.returning=set(self.wave.members)
                    self.recall=(cmd,self.returning.copy(),list(self.wave.home))
                    self.return_until=s['frame']+480
                    priority.revision+=1
                    priority.last_army=self.returning.copy()
                self.wave.reset()
            elif isinstance(cmd,tuple):
                self.hold=False
                self.recall=None
                self.returning.clear()
        if not self.mass and priority.attack and not priority.attack.done:
            self.wave.reset()
            self.gap=s['frame']+480
        # A new snapshot has no flags from the previous frame. Set policy
        # before observing existing posts, or every moving escort is dropped.
        s['_urban_cover']=not (self.hold or priority.active) and advice.get('method') in (None,'驻楼')
        self.support.observe(s,priority)
        self.sector.observe(s)
        self.counterbattery.observe(s)
        self.special.observe(s)
        self.expansion.observe(s,priority,self.hold)
        self.probe.observe(s,self.search,self.hold or priority.active,
                           priority.reserved|priority.delivered|self.wave.members|self.returning)
        if s['frame']>=self.assess_after:
            failed=[r['cell'] for r in self.wave.lessons if r['failed'] and s['frame']-r['frame']<4800]
            self.fronts,self.balance=assess(s,priority.book,self.grid,failed)
            self.assess_after=s['frame']+144
        s['_balance']={k:v for k,v in self.balance.items() if k!='建议'}
        s['_post_busy']=sorted(self.protected|priority.reserved|priority.delivered|set(self.scouts))
        self.publish(s,priority)

    def recall_orders(self,s,priority,orders):
        if not self.recall:
            return []
        cmd,ids,home=self.recall
        ids.intersection_update(self.plan.unit)
        ids.difference_update(priority.reserved)
        if priority.returning:
            ids.difference_update(priority.returning.reserved)
        if not ids:
            self.recall=None
            return []
        busy={i for a in orders for i in a['units']}
        out=[]
        for group in chunks(sorted(ids-busy)):
            if len(out)+len(orders)>=32:
                break
            out.append(dict(op='move',units=group,cell=home) if cmd=='retreat'
                       else dict(op='stop',units=group))
        return out

    def receipt(self,orders,ack,frame):
        self.probe.receipt(orders,ack,frame,self.search)
        self.wave.receipt(orders,ack,frame)
        self.support.receipt(orders,ack,frame)
        self.sector.receipt(orders,ack,frame)
        self.counterbattery.receipt(orders,ack,frame)
        self.special.receipt(orders,ack,frame)
        self.expansion.receipt(orders,ack,frame)
        self.plan.receipt(orders,ack)
        if self.wings:self.wings.receipt(orders,ack,frame)
        if self.recall:
            cmd,ids,home=self.recall
            for a,status in zip(orders,ack.get('statuses',())):
                if status=='Ok' and ((cmd=='retreat' and a['op']=='move' and a.get('cell')==home)
                                     or (cmd=='stop' and a['op']=='stop')):
                    ids.difference_update(a['units'])
            if not ids:
                self.recall=None

    def publish(self,s,priority):
        info=self.wave.summary()
        if self.mass:
            info['后续出击暂停']=self.hold
        elif self.hold:
            info='遵令暂停主动进攻'
        elif priority.attack and not priority.attack.done:
            info='由玩家总攻接管'
        s['forces']=self.plan.report(info)
        if doctrine:=DOCTRINES.get(str(s.get('country_name','')).lower()):
            s['forces']['阵营打法参考']=' · '.join(doctrine)
        if readiness:=self.balance.get('基地态势'):
            s['forces']['基地态势']=readiness
        if guards:=self.sector.summary():
            s['forces']['侧翼预备队']=guards
        if battery:=self.counterbattery.summary():
            s['forces']['近基地拦截']=battery
        if s.get('_capacity_note'):
            s['forces']['建设研判']=dict(s['_capacity_note'])
        if setbacks:=self.wave.history.report(self.grid):
            s['forces']['本局攻势受挫']=setbacks
        if unknown:=self.search.report(self.grid):
            s['forces']['公开出生候选_尚未探明']=unknown
        if probe:=self.probe.summary(self.grid):
            s['forces']['结伴侦察']=probe
        if self.wave.lessons:
            last=self.wave.lessons[-1]
            s['forces']['上波结果']=last['summary']
            if last['stall']:
                s['forces']['上波受阻帧']=last['frame']
        if s.get('_doctrine'):
            s['forces']['战略采纳']=public_choice(s['_doctrine'])
        if self.fronts:
            s['forces']['战区动向']=[[v['area']['label'],v['建议']] for v in list(self.fronts.values())[:3]]
        if self.requested_area:
            pos=self.requested_area['area']['center']
            s['forces']['战术指定区']=[self.grid.percent(pos) if self.grid else pos,
                                    '待核实或集结，尚未出击']
        if task:=self.special.summary():
            s['forces']['特遣分队']=task
        if progress:=self.expansion.summary():
            s['forces']['分矿进度']=progress
        if self.plan.homes:
            busy=self.protected|priority.reserved
            s['forces']['基地附近未编入主力']=sum(
                1 for u in self.plan.unit.values() if u['kind'] in (0,1) and u['id'] not in busy
                and not u.get('shared') and not u.get('constructing') and mobilizable(u)
                and any(dist(h,u['cell'])<=36 for h in self.plan.homes))
            s['forces']['兵营与战车厂']=[sum(self.plan.own[t] for t in types) for types in LINES]
            if self.screened:
                s['forces']['上轮拦下拆队人数']=self.screened

    def operation_context(self,s,priority,player):
        busy=self.protected|priority.reserved|set(priority.delivered)|set(self.scouts)
        busy.update(self.support.targets|self.special.targets)
        if priority.operation and priority.operation.target:
            busy.add(priority.operation.target['id'])
        for group in player.routes:
            busy.update(group)
        if priority.returning:
            busy.update(priority.returning.reserved)
        s['_post_busy']=sorted(busy)
        if self.wave.members and self.wave.target and not self.wave.reason:
            s['_wave_target_cell']=list(self.wave.target['cell'])
            s['_wave_members']=sorted(self.wave.members)
        else:
            s.pop('_wave_target_cell',None)
            s.pop('_wave_members',None)

    def _crew_column(self,ids,busy):
        """A model may send a coherent armoured detachment, not isolated riders."""
        if self.hold or len(ids)<BATCH:
            return set()
        team={i:u for i in ids if i not in busy and (u:=self.plan.unit.get(i))
              and combat_crew(u) and mobilizable(u) and not u.get('shared')
              and not u.get('constructing') and u.get('cell')
              and u['hp']*2>=(u.get('max') or 1)}
        if len(team)<BATCH:
            return set()
        group=max(({i for i,u in team.items() if dist(u['cell'],v['cell'])<=12}
                   for v in team.values()),key=len)
        return group if len(group)>=BATCH else set()

    def screen(self,s,orders,scouts,player,old=None,errors=None):
        """Protect the army after translating the model's landmarks and groups.
        Direct player commands and engineer operations bypass this stage.
        """
        objects={u['id']:u for u in s['objects'] if u.get('cell')}
        self.screened=0
        targets=self.support.targets|self.special.targets
        boarding={a.get('target') for a in orders if a['op']=='enter'}
        busy=self.protected|boarding
        detached=(self.special.reserved|self.expansion.reserved|self.support.reserved
                  |self.sector.reserved|self.counterbattery.reserved|self.probe.reserved)
        if self.wings:detached.update(self.wings.reserved)
        kept,indices=[],[]
        proposals=[]
        for n,a in enumerate(orders):
            ids=a.get('units',[])
            op=a['op']
            if self.mass:
                if op.startswith('plan_') and any(
                        i in self.plan.unit and mobilizable(self.plan.unit[i]) for i in ids):
                    continue
                if op=='plan_commit':
                    continue
                if any(i in self.wave.locks for i in ids):
                    ids=[i for i in ids if i not in self.wave.locks]
                    if not ids:
                        continue
                    a=dict(a,units=ids)
            if old and old.get('forces',{}).get('协同机会'):
                from operation_options import stale_reason
                if reason:=stale_reason(old,s,a):
                    if errors is not None:
                        errors.append([n,reason])
                    continue
            if op=='repair':
                ids=[i for i in ids if not objects.get(i,{}).get('repairing')]
                if not ids:
                    continue
                a=dict(a,units=ids)
            if op=='enter' and 'bunker_occupant' in objects.get(a.get('target'),{}):
                # The post controller owns dock reservations, including the handshake.
                continue
            if op=='enter' and a.get('target') in self.wave.members:
                continue
            if op=='superweapon' and str(a.get('product')).lower()=='ironcurtainspecial' and (
                    self.special.kind=='铁幕车' and self.special.reserved or
                    s.get('_doctrine',{}).get('special')=='铁幕车' and '铁幕车' in self.special.offer):
                continue
            if ids and detached.intersection(ids):
                ids=[i for i in ids if i not in detached]
                if not ids:
                    continue
                a=dict(a,units=ids)
            if op in ('capture','enter','attack','plant_c4') and a.get('target') in targets:
                continue
            if op in ('attack','attack_move','move') and ids:
                target=objects.get(a.get('target'),{})
                dest=a.get('cell') or target.get('cell')
                remote=dest and self.plan.homes and all(dist(h,dest)>21 for h in self.plan.homes)
                column=self._crew_column(ids,busy) if not self.mass and remote and op=='attack_move' else set()
                if (column and n not in scouts and tuple(ids) not in player.routes and
                        self.wave.history.blocked(dict(cell=dest,owner=target.get('owner')),
                                                  self.wave.history.profile([self.plan.unit[i] for i in column]))):
                    column.clear()
                left=[]
                screened=0
                for i in ids:
                    u=self.plan.unit.get(i)
                    if not u or i in busy or ('mission' in u and u['mission'] is None
                                              and u.get('moving') is None and u.get('deployed') is None):
                        continue
                    t=u['type']
                    if t in MINERS and op!='move':
                        continue
                    if op=='attack' and target.get('kind')==3 and t in CONTROL|{'REPU'}:
                        continue
                    # Include mind controllers and slow airships in the reserve.
                    # Keep short-range focus fire, scouts and patrols intact.
                    if (remote and i not in column and n not in scouts and (self.mass or tuple(ids) not in player.routes)
                            and (self.mass or dist(u['cell'],dest)>12) and not is_naval(t) and
                            (mobilizable(u) or t in MINERS or t in ('REPU','KAOS')
                             or (u['kind'] in (0,1) and regular(t) and not profile(t).air))):
                        self.screened+=1
                        if mobilizable(u):
                            screened+=1
                        continue
                    left.append(i)
                # Keep a validated destination even when the detachment is
                # too small to leave by itself. Never redirect a live column.
                if (screened>=BATCH and not self.hold and not self.wave.members
                        and (op=='attack_move' or op=='attack' and target.get('kind')==3)):
                    proposals.append((screened,dest,a.get('target')))
                if not left:
                    continue
                if len(left)!=len(ids):
                    a=dict(a,units=left)
            if n in scouts:
                indices.append(len(kept))
            kept.append(a)
        if proposals:
            _,pos,uid=max(proposals,key=lambda item:item[0])
            label='战术指定'+(region(self.grid.percent(pos)) if self.grid else '区')
            self.requested_area=dict(area=dict(center=list(pos),radius=18,label=label),
                                     target=uid,until=s['frame']+1800,
                                     version=s.get('_doctrine',{}).get('version',0))
        return kept,indices

    def _intercept(self,s,busy,limit):
        """Use nearby defenders to stop engineers instead of recalling the column."""
        if limit<=0 or not self.plan.homes:
            return []
        visible=[u for u in s['objects'] if u['side']==2 and u['kind'] in (0,1)
                 and not u.get('shared') and (u.get('hp') or 0)>0 and u.get('cell')]
        if not visible:
            return []
        intruders=[u for u in visible if u['type'] in ENGINEERS]
        threats=[u for u in visible if u['type'] not in MINERS and not profile(u['type']).air
                 and (profile(u['type']).roles & {'armor','inf','siege'} or u['type'] in CONTROL)
                 and any(dist(h,u['cell'])<=15 for h in self.plan.homes)]
        if not intruders and (not threats or s['frame']<self.defend_after):
            return []
        assets=[u['cell'] for u in self.plan.unit.values() if u['kind']==3 and u.get('cell')
                and any(dist(h,u['cell'])<=22 for h in self.plan.homes)]
        def gap(u):
            return min((dist(c,u['cell']) for c in assets),default=999)
        guards={i:u for i,u in self.plan.unit.items() if i not in busy and i not in self.protected
                and not u.get('target') and not u.get('moving') and not u.get('shared')
                and u['kind'] in (0,1) and mobilizable(u)
                and ('inf' in profile(u['type']).roles or u['type'] in CONTROL)}
        assigned={t for t,_ in self.intercepts.values()}
        assigned.update(u.get('target') for u in self.plan.unit.values() if u['kind']!=3)
        out=[]
        for u in sorted(intruders,key=gap):
            if len(out)>=min(limit,3) or not guards or gap(u)>9:
                break
            if u['id'] in assigned:
                continue
            d,i=min((dist(g['cell'],u['cell']),i) for i,g in guards.items())
            if d<=12:
                del guards[i]
                self.intercepts[i]=(u['id'],s['frame'])
                out.append(dict(op='attack',units=[i],target=u['id']))
        if (threats and not self.sector.reserved and len(out)<limit and s['frame']>=self.defend_after
                and not (s.get('_urban_cover') and self.support.guard.cover.offer)):
            # A short counterattack by the reserve, never a long chase.
            front=min(threats,key=gap)
            eligible=[]
            assigned=busy|self.protected
            for i,u in self.plan.unit.items():
                if (i in assigned or u['kind'] not in (0,1) or u.get('target') or u.get('moving')
                        or u.get('shared') or not mobilizable(u)):
                    continue
                d=dist(u['cell'],front['cell'])
                if 4<d<=21:
                    eligible.append((d,i))
            ids=[i for _,i in sorted(eligible)[:min(12,2*len(threats)+3)]]
            if len(ids)>=3:
                out.append(dict(op='attack_move',units=ids,cell=list(front['cell'])))
                self.defend_after=s['frame']+120
        return out

    def _scout(self,s,book,memory,busy,requested=None):
        if s['frame']<self.scout_due or not self.plan.homes:
            return []
        contacts=[u for u in book.contacts.values() if u['side']==2 and u['type'] not in ('CAOILD','CABANK')]
        if len(self.scouts)>=2:
            return []
        self.scout_due=s['frame']+160
        candidates=[]
        for i,u in self.plan.unit.items():
            t=u['type']
            if (i not in busy and u['kind'] in (0,1) and not u.get('target') and not u.get('moving')
                    and not u.get('deployed') and not u.get('PassengerCount') and not u.get('constructing')
                    and not u.get('shared') and not u.get('destination') and not profile(t).air
                    and (t in SCOUTS or (regular(t) and self.plan.own[t]>=6
                         and profile(t).tier<=2 and profile(t).cost<=750
                         and ('siege' not in profile(t).roles or u['kind']==0)))):
                candidates.append((t not in SCOUTS,profile(t).cost,i))
        if not candidates:
            return []
        # A visible site on one flank does not reveal the others. Recheck
        # lost buildings only if we haven't just sent a scout to that spot.
        recent=list(memory.recent)[-6:]
        def fresh(c):
            return all(dist(c,p)>12 for p in recent)
        stale=[u for u in contacts if s['frame']-u['last_seen']>360 and fresh(u['cell'])]
        if requested and fresh(requested):
            dest=list(requested)
        elif (probe:=self.search.priority()) and fresh(probe):
            dest=list(probe)
            self.search.send(probe)
        elif stale and not self.wave.members:
            dest=list(max(stale,key=lambda u:u['last_seen'])['cell'])
        else:
            avoid=[u['cell'] for u in contacts]
            if self.wave.members and self.wave.target:
                avoid.append(self.wave.target['cell'])
            points=memory.frontiers(s,self.plan.homes[0],self.grid,avoid)
            if not points:
                return []
            dest=points[0]
            if any(dist(dest,p)<=18 for p in avoid):
                return []
        uid=min(candidates)[2]
        self.scout_due=s['frame']+480
        return [dict(op='move',units=[uid],cell=dest)]

    def advance(self,s,priority,player,micro,memory,orders,scouts):
        """Return only appended native orders. Model, scout and micro indexes
        already in the mailbox are final and must never change here.
        """
        busy={i for a in orders for i in a['units']}|priority.reserved|self.scouts
        busy.update(getattr(getattr(priority,"standing",None),"reserved",()))
        busy.update(a['target'] for a in orders if a['op']=='enter' and 'target' in a)
        if priority.returning:
            busy.update(priority.returning.reserved)
        if priority.operation and priority.operation.target:
            busy.add(priority.operation.target['id'])
        for ids in player.routes:
            busy.update(ids)
        if micro:
            for plan in micro.plans:
                busy.update(plan.members)
        busy.update(self.probe.reserved)
        limit=32-len(orders)
        method=s.get('_doctrine',{}).get('method')
        s['_urban_cover']=not (self.hold or priority.active) and method in (None,'驻楼')
        busy.update(self.intercepts)
        extra=self.wings.advance(s,priority,self,orders) if self.wings else []
        if self.wings:
            busy.update(self.wings.reserved)
            busy.update(i for a in extra for i in a['units'])
        if not self.hold and not priority.active:
            taken=(busy|priority.delivered|self.wave.members|self.returning|
                   self.special.reserved|self.support.reserved|self.expansion.reserved)
            extra.extend(self.counterbattery.advance(s,self.plan.homes,taken|self.protected,limit-len(extra)))
            interceptors=self.counterbattery.reserved|{i for a in extra for i in a['units']}
            busy.update(interceptors)
            extra.extend(self.sector.advance(s,taken|interceptors,orders+extra,min(2,limit-len(extra))))
            busy.update(self.sector.reserved)
            busy.update(i for a in extra for i in a['units'])
            extra.extend(self._intercept(s,busy|priority.delivered,limit-len(extra)))
            busy.update(self.intercepts)
        busy.update(self.sector.reserved|self.counterbattery.reserved)
        post=self.expansion.advance(s,priority,player,self.plan,busy|self.wave.members,orders+extra,limit-len(extra))
        extra.extend(post)
        busy.update(self.expansion.reserved)
        busy.update(i for a in extra for i in a['units'])
        detached_busy=busy|self.wave.members|self.returning
        if self.wave.members and self.wave.target and not self.wave.reason:
            detached_busy.add(self.wave.target['id'])
        elif (not self.special.targets and self.plan.reserve['ground']>=24 and self.fronts
              and not self.hold and s.get('_doctrine',{}).get('special') not in ('特袭','铁幕车')):
            main=s.get('_doctrine',{}).get('target',next(iter(self.fronts.values())).get('id'))
            if main is not None:
                detached_busy.add(main)
        special=self.special.advance(s,priority,player,self.support,detached_busy,
                    orders+extra,limit-len(extra),hold=self.hold)
        extra.extend(special)
        busy.update(self.special.reserved|self.special.targets)
        busy.update(i for a in special for i in a['units'])
        extra.extend(self.support.advance(s,priority,player,self.plan,
                                           busy|self.wave.members|self.returning,
                                           orders+extra,min(limit-len(extra),10)))
        busy.update(self.support.reserved)
        busy.update(self.support.targets)
        busy.update(i for a in extra for i in a['units'])
        if not self.hold and not priority.active and s['frame']>=self.gap:
            # Keep the detachment out of both the wave and the solo retreat
            # controller. Scout status alone must never promote a marker to a target.
            escort=self.probe.advance(s,self.search,self.plan.homes,busy|self.protected|priority.delivered,
                                      orders+extra,limit-len(extra))
            extra.extend(escort)
            busy.update(self.probe.reserved)
        can_launch=not self.hold and s['frame']>=self.gap and not (priority.attack and not priority.attack.done)
        if (self.mass and not self.hold) or can_launch:
            battle=s
            probe_at=None
            request=self.requested_area if not priority.active and not self.wave.members else None
            if request:
                area=request['area']
                # Never commit the army to a blind coordinate. Mark the
                # intended front only on current or recent site evidence.
                contact=any(u['side']==2 and u['id'] not in busy
                            and s['frame']-u['last_seen']<=2700 and u['type'] not in ('CAOILD','CABANK')
                            and inside(area,u['cell']) for u in priority.book.contacts.values())
                # Airfields, defences and enemy columns may not be in the
                # capture book. A stray infantryman alone is not a front.
                if not contact:
                    local=[u for u in s['objects'] if u['side']==2 and u.get('hp',0)>0
                           and u.get('cell') and u['id'] not in busy and inside(area,u['cell'])]
                    contact=any(u['kind']==3 and not u.get('shared') and not u.get('constructing')
                                and (u['type'] in PRODUCTION or u['type'] in GUNS) for u in local)
                    contact=contact or sum(armed(u) for u in local)>=6
                if contact:
                    d=dict(s.get('_doctrine') or {})
                    if d.get('area'):
                        d['next_area']=d['area']
                    d.update(area=area,target=request['target'],explicit_area=True)
                    battle=dict(s,_doctrine=d)
                else:
                    probe_at=area['center']
            if (battle is s and not self.wave.members and self.fronts and not s.get('_doctrine',{}).get('area')
                    and not s.get('_doctrine',{}).get('target')):
                # Do not invent a model decision. Acknowledge local fallback
                # only through the actual area that was chosen for assembly.
                areas=[v['area'] for v in self.fronts.values()]
                d=dict(s.get('_doctrine') or {},area=areas[0])
                if len(areas)>1:
                    d['next_area']=areas[1]
                battle=dict(s,_doctrine=d)
            if self.mass:
                busy.update(priority.delivered)
                before=self.wave.serial
                extra.extend(self.wave.advance(battle,priority.book,busy,min(limit-len(extra),8),
                                               launch=can_launch))
                if before!=self.wave.serial:
                    self.plan.rotation.launched(self.wave.columns[-1].types.values())
            else:
                extra.extend(self.wave.advance(battle,priority.book,busy,min(limit-len(extra),8)))
            if self.wave.members:
                self.requested_area=None
            if can_launch and len(extra)<limit and not priority.active and not scouts:
                taken=busy|self.protected|priority.delivered
                taken.update(i for a in extra for i in a['units'])
                probe=self._scout(s,priority.book,memory,taken,probe_at)
                if probe:
                    scouts.append(len(orders)+len(extra))
                    extra.extend(probe)
        army=self.plan.reinforce(s,player,priority.locked,orders+extra)
        self.support.note_army(orders+army,self.plan)
        extra.extend(army)
        self.publish(s,priority)
        return extra
