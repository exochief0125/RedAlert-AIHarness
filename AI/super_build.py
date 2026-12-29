"""Share the building lane between military recovery, technology and superweapons."""
import json
from collections import Counter, deque
from math import dist
from pathlib import Path

from defense_layout import GUNS,defense_summary
from economy import DOCKS, VEHICLE_PLANTS
from player_tools import ready
from unit_roles import profile
from upgrade_slots import Slots, mo_rules
from bot_rules import AIRFIELDS,air_capacity


# Main, minor, power plants, then prerequisite stages (one of each tuple).
# Branches are resolved from VERA's offers, never from the human player's Side.
PATHS = {
    'GACNST': ('GAWEAT','GACSPH',('GAPOWR',),
               (('GAAIRC',),('GAMERC','GASCEA','GASCPF'),('GATECH',))),
    'NACNST': ('NAMISL','NAIRON',('NANRCT','NAPOWR'),
               (('NARADR',),('NATECHR','NATECHC','NATEK'))),
    'YACNST': ('YAPPET','YAGNTC',('YAPOWR',),
               (('YAPSIS',),('YATECH',),('YACVLT','YAPVLT','YAGVLT'))),
    'FACNST': ('FAELEV','FABLST',('FATRAP',),
               (('FANANO',),('FACYBR',),('FACLDP',),('FACYBR_B','FACLDP_B','FANANO_B'))),
}
GOALS = {t for a,b,_,_ in PATHS.values() for t in (a,b)}
LINES = ({'GAPILE','NAHAND','YABRCK','FABARR'}, VEHICLE_PLANTS)
LANES = (('Infantry','兵营','步兵',LINES[0]),('Vehicle','车厂','车辆',LINES[1]))
PROJECTS = {'NACLON','YAVULT'}
RECOVERY = set().union(*LINES)
GENERATORS = {t for _,_,plants,_ in PATHS.values() for t in plants}
_RELATED = GOALS | PROJECTS | {t for _,_,plants,steps in PATHS.values() for stage in (*steps,plants) for t in stage}
_SETTINGS = {'SETTINGS','BASIC','GENERAL','MULTIPLAYERSDEFAULTS'}
# Only real MO starting structures. The yard and the live sidebar must agree.
FOUNDATION = {
    'GACNST': ('GAPILE','GAREFN','GAWEAP'),
    'NACNST': ('NAHAND','NAREFN','NAWEAP'),
    'YACNST': ('YABRCK','YARIREFN','YAWEAP'),
    'FACNST': ('FABARR','FAREFN','FAWEAP'),
}
STARTERS = {t for path in FOUNDATION.values() for t in path} | GENERATORS
FLIGHT={'NACNST':'NAAIR','YACNST':'YAAIRF','GACNST':'GAAIRC'}
ENABLERS={'NAPRIS','GAHPAD'}|set(FLIGHT.values())
_RELATED.update(ENABLERS)


def _room(wd):
    # The launcher merges SWMinor.ini / SWNone.ini as *per-building*
    # TechLevel=11 overrides into spawnmap.ini. Ignore unrelated map sections.
    settings = {}
    for name in ('spawn.ini','spawnmap.ini'):
        try:
            with (wd/name).open(encoding='utf-8-sig',errors='replace') as src:
                section = ''
                for line in src:
                    line = line.partition(';')[0].strip()
                    if line.startswith('[') and line.endswith(']'):
                        section = line[1:-1].strip().upper()
                    elif section in _RELATED or section in _SETTINGS:
                        key,sep,value = line.partition('=')
                        if sep:
                            settings.setdefault(section,{})[key.strip().lower()] = value.strip().lower()
        except FileNotFoundError:
            pass
    return settings


class SuperBuild:
    def __init__(self,wd):
        self.status = ''
        self.locked = set()
        self.seat = self.pending = None
        self.seen_plants = set()
        self.industry = {}
        self.note_until = -1
        self.losses = {}
        self.troops = {}
        self.growth = {}
        self.load = {line:deque() for line,*_ in LANES}
        self.rollouts = deque()
        self.reserved_cash = 0
        self.blocked_lines = ()
        self.opening = False
        self.failures = Counter()
        self.frame = -1
        self.last_power=None
        self.blackout=False
        wd = Path(wd)
        try:
            path=wd/'money-factor.txt'
            self.factor=int(path.read_text(encoding='utf-8-sig')) if path.is_file() else 1
        except (OSError,ValueError):
            self.factor=1
        try:
            mission = json.loads((wd/'mission.json').read_bytes())
            self.skirmish = mission.get('skirmish') is True and not mission.get('scenario')
        except (OSError,ValueError,AttributeError):
            self.skirmish = False
        self.disabled = False
        self.minor = False
        try:
            self.room = _room(wd)
            self.level = int(self.room.get('SETTINGS',{}).get('techlevel','10'))
            for section in _SETTINGS:
                cfg = self.room.get(section,{})
                for k in ('superweapons','superweapon','allowsuperweapons','swmode'):
                    self.disabled |= cfg.get(k) in ('false','no','off','0','none','disabled')
                    self.minor |= cfg.get(k)=='minor'
        except (OSError,ValueError):
            self.disabled = True
        self.rules = mo_rules()

    def _number(self,t,k,default):
        value = self.room.get(t,{}).get(k,self.rules.get(t.lower(),{}).get(k,default))
        try:
            return int(value)
        except (ValueError,TypeError):
            return default

    def _allowed(self,t):
        return 0<=self._number(t,'techlevel',10)<=min(self.level,10)

    def _observe_lines(self,s):
        # Count confirmed casualties only. A troop boarding a building, moving
        # out of our camera or becoming mind-controlled is not a lost order.
        now=s['frame']
        self.losses={i:data for i,data in self.losses.items() if now-data[0]<600}
        for e in s.get('events',()):
            i=e.get('unit')
            if e.get('kind')=='killed' and i in self.troops:
                self.losses.setdefault(i,(e.get('frame',now),self.troops[i]))
        previous=self.troops
        self.troops={u['id']:u['kind'] for u in s['objects']
                     if u['side']==0 and u['kind'] in (0,1) and not u.get('shared')
                     and u.get('hp',0)>0 and profile(u['type']).roles & {'inf','armor','siege','aa'}}
        # The player seat may omit birth events. Require new ground vehicles
        # observed at a live plant, not a generic change in total army size.
        while self.rollouts and now-self.rollouts[0][0]>1200:
            self.rollouts.popleft()
        if self.load['Vehicle']:
            plants=[u['cell'] for u in s['objects'] if u['side']==0 and u.get('cell')
                    and u['type'] in VEHICLE_PLANTS and not u.get('shared') and u.get('hp',0)>0]
            for u in s['objects']:
                if (self.troops.get(u['id'])==1 and u['id'] not in previous and u.get('cell')
                        and not profile(u['type']).air
                        and any(dist(u['cell'],p)<=7 for p in plants)):
                    self.rollouts.append((now,u['id']))
        # The player mailbox need not contain kill events. Use changes in
        # field strength as a separate signal, never as confirmed casualties.
        stock=Counter(self.troops.values())
        for kind,(line,*_) in enumerate(LANES):
            history=self.load[line]
            while history and now-history[0][0]>1200:
                history.popleft()
            if history and now-history[-1][0]<32:
                continue
            q=s['factories'].get(line,{})
            product=q.get('type')
            busy=bool(product and q.get('queued',0)>=2 and not q.get('paused') and not q.get('ready')
                      and not product.endswith('ENGINEER') and not profile(product).roles & {'miner','scout'})
            history.append((now,busy,product,q.get('progress'),stock[kind]))

    def _load(self,line):
        # Elapsed frames, not driver callbacks. Don't credit unobserved gaps,
        # frozen heads or a lone sample of a long queue as sustained demand.
        history=self.load[line]
        if len(history)<5 or history[-1][0]-history[0][0]<480:
            return 0,0
        busy=changes=0
        for a,b in zip(history,list(history)[1:]):
            span=b[0]-a[0]
            if a[1] and span<=192:
                busy+=span
                if b[1] and b[3] is not None and a[2:4]!=b[2:4]:
                    changes+=1
        percent=busy*100//(history[-1][0]-history[0][0]) if changes>=3 else 0
        drop=max(row[4] for row in history)-history[-1][4]
        return percent,drop

    def _step_gain(self,s,line,t,n,factor):
        # VERA Ares: integer build time, each additional same-category
        # factory multiplies it again. The resulting 54 steps cannot fall
        # below one frame each. Predict a benefit, not a delivery deadline.
        general=self.room.get('GENERAL',{})
        row=self.rules.get(t.lower(),{})
        country=self.rules.get((s.get('country_name') or '').lower(),{})
        key='buildtimeinfantrymult' if line=='Infantry' else 'buildtimeunitsmult'
        default=.65 if line=='Infantry' else 1
        try:
            speed=float(row.get('buildtime.speed',general.get('buildspeed',self.rules['general']['buildspeed'])))
            cost=int(row.get('buildtime.cost',row['cost']))
            duration=int(int(speed*cost/1000*900)*float(country.get(key,default)))
            duration=int(duration*float(row.get('buildtimemultiplier',1)))
        except (KeyError,TypeError,ValueError,OverflowError):
            return 0
        for _ in range(n-1):
            duration=int(duration*factor)
        return min(255,max(1,duration//54))-min(255,max(1,int(duration*factor)//54))

    @staticmethod
    def _funds(s):
        funds=s.get('money',0)
        for row in s.get('commitments') or ():
            prices=[row.get('balance')]+[p for _,p in row.get('tail',())]
            if any(type(p)!=int or p<0 for p in prices):
                return 0
            funds-=sum(prices)
        return funds

    def _project(self,s,t,offers,have,*,prepare_power=False):
        if t in have:
            return '已有设施'
        if t not in offers or not self._allowed(t):
            return '当前未解锁'
        if not have & LINES[0]:
            return '先建兵营'
        if t=='NACLON':
            enabled=self.room.get(t,{}).get('cloning',self.rules.get('naclon',{}).get('cloning'))
            if 'YACNST' not in have or enabled not in ('yes','true','1'):
                return '没有可用的克隆设施'
        cost=offers[t].get('cost',self._number(t,'cost',0))
        if type(cost)!=int or cost<=0 or self._funds(s)<cost+5000:
            return '预留补兵与维修经费'
        power=s.get('power')
        if not power or (power[0]-power[1]<max(0,-self._number(t,'power',-200))
                         and not (prepare_power and t=='NACLON' and 'YAPOWR' in offers)):
            return '供电不足'
        return ''

    def _opening(self,s,player,have,buildings,offers):
        """Bridge a slow first tactical turn. Do not invent prices or unlocks."""
        if not self.skirmish or s['frame']>12000 or not s.get('power'):
            return None
        yard=next((u for u in buildings if u['type'] in FOUNDATION and not u.get('constructing')),None)
        if not yard:
            return None
        funds=self._funds(s)-s.get('_outpost_reserve',0)
        for rows in getattr(player,'tail',{}).values():
            for code,n in rows:
                cost=self._number(code,'cost',0)
                if cost<=0:
                    return None
                funds-=cost*n
        if funds<20000:
            return None
        key=yard['type']
        plants=PATHS[key][2]
        barracks,refinery,factory=FOUNDATION[key]
        available={t for t in (*plants,barracks,refinery,factory) if t in offers and offers[t].get('kind')==3
                   and offers[t].get('lane')=='Building'
                   and type(offers[t].get('cost'))==int and 0<offers[t]['cost']<=funds-8000}
        if not available:
            return None
        self.opening=True
        supply,load=s['power']
        alarm=any(u['side']==2 and u['kind']!=3 and u.get('hp',0)>0 and u.get('cell')
                  and yard.get('cell') and dist(u['cell'],yard['cell'])<=24 for u in s['objects'])
        # A supported barracks can arm the base before a generator in an actual rush.
        if alarm and not have & LINES[0] and barracks in available and supply-load>=-self._number(barracks,'power',-10):
            return barracks,plants,'守家先开兵营'
        if supply<load or not have.intersection(plants):
            if not any(u['type'] in plants and u.get('constructing') for u in buildings):
                if generator:=next((t for t in plants if t in available),None):
                    return generator,plants,'恢复供电' if supply<load else '开局供电'
        if not have & LINES[0] and barracks in available:
            return barracks,plants,'开局兵营'
        if not have & DOCKS and refinery in available:
            return refinery,plants,'开局采矿'
        if not have & VEHICLE_PLANTS:
            if alarm and have & DOCKS and barracks in available:
                if extra:=self._expand(s,{barracks:offers[barracks]},have,rush=True):
                    return extra,plants,'守家加速补员'
            if factory in available:
                return factory,plants,'开局车厂'
        return None

    def _surplus(self,s):
        # A rich treasury is useful only after all queued and player costs.
        funds=self._funds(s)-self.reserved_cash
        return funds>=45000 and (funds>=150000 or (s.get('starting_factor') or self.factor)>=5)

    def _power_risk(self,s):
        """Reserve for the loss of one captured power site, not for the whole map."""
        if not self.skirmish or s.get('money',0)<45000 or not s.get('power') or not s['power'][0]:
            return 0
        sites=[u for u in s['objects'] if u.get('side')==0 and u.get('kind')==3
               and not u.get('shared') and u.get('hp') and not u.get('constructing')]
        have={u['type'] for u in sites}
        if not (have & VEHICLE_PLANTS and have & DOCKS and have & LINES[0]):
            return 0
        exposure=max((self._number(t,'power',0) for t in have & {'CANRCT','CAPOWR','CAPOWR2'}),default=0)
        # Permit early technology before fully duplicating a 1000 MW reactor.
        radar=any(y in have and any(have.intersection(span) for span in stages)
                  for y,(_,_,_,stages) in PATHS.items())
        return min(exposure,s['power'][0],1000 if radar else 300)

    def _enable(self,s,offers,have):
        if not self._surplus(s) or not (have & DOCKS and have & VEHICLE_PLANTS and have & LINES[0]):
            return
        if 'NACNST' in have and 'NAPRIS' in offers and 'NAPRIS' not in have:
            return 'NAPRIS'
        if not have & AIRFIELDS:
            return next((t for yard,t in FLIGHT.items() if yard in have and t in offers),None)

    def _expand(self,s,offers,have,*,rush=False):
        """One decision for all extra producers. More factories shorten one
        queue; they cannot fix absent tech, blocked exits or idle reserves.
        """
        doctrine=s.get('_doctrine') or {}
        project=doctrine.get('project')
        # NACLON creates extra infantry at its own exit. This one-off unlock
        # does not depend on a request for duplicate barracks or on whether
        # the current reinforcement batch is paused. VERA's actual sidebar
        # resolves ANYPLUG, including upgrades installed on a YATECH.
        if ('NACLON' in offers and 'NACLON' not in have and 'YACNST' in have
                and not (project=='YAVULT' and 'YAVULT' in offers and 'YAVULT' not in have)):
            project='NACLON'
        force=s.get('forces') or {}
        infantry,armor,air=force.get('近期敌兵车空') or (0,0,0)
        actives=[u for u in s['objects'] if u['side']==0 and u.get('hp',0)>0 and not u.get('shared')]
        fighters=Counter(u['kind'] for u in actives if u['kind'] in (0,1)
                         and profile(u['type']).roles & {'inf','armor','siege','aa'})
        counters=Counter(r for u in actives if u['kind'] in (0,1) for r in profile(u['type']).roles)
        gaps={r:label for r,label,n in [('inf','反步',infantry),('armor','反甲',armor),('aa','防空',air)]
              if n>=4 and n>2*counters[r]}
        if (not project and not doctrine and armor>=6 and 'armor' in gaps and 'YAVULT' in offers
                and 'YAVULT' not in have and 'YACNST' in have and have & DOCKS and have & VEHICLE_PLANTS):
            project='YAVULT'
        if project in PROJECTS and not rush:
            why=self._project(s,project,offers,have,prepare_power=True)
            reason=('克隆缸，增援步兵' if project=='NACLON' else
                    '战略指定' if doctrine else '敌装甲密集，解锁狂兽人')
            self.industry['项目']=project+' '+(why or reason)
            if not why:
                return project
        if not (have & DOCKS and (have & VEHICLE_PLANTS or rush) and have & LINES[0]):
            return None
        plan=doctrine.get('capacity')
        funds=self._funds(s)-self.reserved_cash
        tech=any(have.intersection(stage) for y,(_,_,_,steps) in PATHS.items()
                 if y in have for stage in steps[1:])
        traffic=s.get('traffic') or {}
        blocked=traffic.get('建筑占主出口的厂ID',())
        reserve=force.get('基地附近未编入主力',force.get('基地附近地面主攻人数',sum(fighters.values())))
        wave=force.get('主力')
        stalled=isinstance(wave,dict) and wave.get('撤回原因')=='队形分散或推进受阻'
        losses=Counter(k for _,k in self.losses.values())
        choices=[]
        for kind,(line,label,unit,types) in enumerate(LANES):
            existing=[u for u in actives if u['kind']==3 and u['type'] in types]
            n=len(existing)
            q=s['factories'].get(line,{})
            roles=profile(q.get('type')).roles
            helps=next((name for role,name in gaps.items() if role in roles),None)
            queue=q.get('queued',0)
            trained=traffic.get('近600帧厂旁新生',{}).get(unit,0)
            missing=losses[kind]>trained
            utilization,drop=self._load(line)
            # Let a busy tank line grow even with a large *infantry* stock.
            # A deficit also needs observed enemy pressure or real losses.
            danger=infantry+armor+air
            depleted=drop>=(5,2)[kind] and 3*drop>=fighters[kind]
            thin=fighters[kind]<(12,6)[kind] and danger>=12
            # On a funded front the tank line can be at capacity long before
            # we take losses. Scale by real time saved, never by cash alone.
            # An infantry jam elsewhere must not freeze a tank line that is
            # continuously delivering tanks. Require observed factory output.
            productive=(kind==1 and utilization>=75 and len({uid for _,uid in self.rollouts})>=2
                        and not q.get('ready') and not q.get('paused') and queue>=2
                        and not (s.get('parallel_feedback') or {}).get('近600帧出厂失败次数'))
            mobilizing=(productive and s.get('_mass_assault') and self._surplus(s)
                        and n<10 and fighters[1]<90 and not s.get('_player_active')
                        and not doctrine.get('regroup') and bool(roles & {'armor','inf','siege','aa'}))
            flowing=mobilizing or (productive and utilization>=80 and
                     not traffic.get('待出厂型号及持续帧') and not traffic.get('拥堵点数'))
            # Half a column of armour at the front and another in training
            # when our last attacks failed. A stock of light units is not
            # evidence that the front is holding.
            size=(wave.get('兵力质量') or {}).get('建议人数',0) if isinstance(wave,dict) else 0
            depleted_front=flowing and (drop>=4 or force.get('本局攻势受挫'))
            mass=wave.get('本波目标人数',0) if isinstance(wave,dict) and flowing else 0
            need=max(24,armor,min(64,max(40,size)) if depleted_front else 0,mass//3)
            armor_backlog=(kind==1 and self._surplus(s) and utilization>=80 and
                           fighters[1]<need and bool(roles & {'armor','inf','siege','aa'}))
            stressed=(utilization>=75 and funds>=25000 and (missing or
                      danger>=6 and (depleted or thin) or armor_backlog) and not force.get('暂缓常规补兵')
                      and not doctrine.get('regroup') and not traffic.get('拥堵点数')
                      and not (s.get('parallel_feedback') or {}).get('近600帧出厂失败次数'))
            training=(kind==0 and 0<n<3 and s.get('_mass_assault') and self._surplus(s)
                      and tech and utilization>=80 and queue>=3 and not s.get('_player_active')
                      and not doctrine.get('regroup') and not q.get('paused') and not q.get('ready')
                      and not (s.get('parallel_feedback') or {}).get('近600帧出厂失败次数')
                      and sum(u['type'] in VEHICLE_PLANTS for u in actives)>=3
                      and (trained>=2 or fighters[0]>=self.load[line][0][4]+2)
                      and bool(roles & {'armor','inf','siege','aa'}))
            if mobilizing:
                armor_backlog=stressed=True
            if training:
                stressed=True
            focus=plan==line or mobilizing or training
            early=self.opening and n==1 and not doctrine.get('regroup') and not force.get('暂缓常规补兵')
            doors=sum(u['id'] in blocked for u in existing)
            jam=(doors and not (flowing and armor_backlog and n>doors)) or any(
                (j.get('厂') or [''])[0]==label and j.get('出口区停驻',0)>0
                for j in traffic.get('主要堵点',()))
            # A large infantry reserve shouldn't prevent a needed vehicle
            # line when the army lacks armored firepower or AA coverage.
            surplus=reserve>=max(24,infantry+armor+air) and (not fighters or fighters[kind]>=max(6,reserve//5))
            if not (mobilizing or training) and (plan=='hold' or plan in ('Vehicle','Infantry') and not focus):
                reason='战略暂缓'
            elif not mobilizing and (jam or (not training and traffic.get('拥堵点数',0)>=3 and reserve>=18)):
                reason='先疏通出口和道路'
            elif surplus and not (stressed and (depleted or armor_backlog or training)) or stalled and not missing:
                reason='先整队出击或换线'
            elif not n or line in self.blocked_lines or any(u.get('constructing') for u in existing):
                reason='在建或任务占用'
            elif queue<(2 if early or stressed else 3) or q.get('paused') or q.get('ready') or not q.get('type'):
                reason='无持续排队需求'
            elif roles & {'miner','scout'} or (q.get('type') or '').endswith('ENGINEER'):
                reason='非主力队列，无需扩产'
            elif n>=2 and not tech:
                reason='先解锁科技'
            elif n>=4 and not (armor_backlog and stressed):
                reason='已有四座，留通道和军费'
            elif n>=12:
                reason='保留通路和建筑用地'
            elif n>=2 and not (stressed or missing and trained>0 and queue>=5):
                reason='现有产能跟得上补员'
            elif n>=2 and (s['frame']-self.growth.get(line,-600)<600
                           or s['frame']-max(self.growth.values(),default=-600)<240):
                reason='先观察扩产后的出兵'
            else:
                reason=''
            if reason:
                self.industry[label]=reason
                continue
            row=self.rules.get((q.get('type') or '').lower(),{})
            general=self.rules.get('general',{})
            fac=self.room.get('GENERAL',{}).get('multiplefactory',general.get('multiplefactory',1))
            try:
                factor=float(row.get('buildtime.multiplefactory',fac))
            except (TypeError,ValueError):
                factor=1
            if not 0<factor<1 or ((1-factor)*factor**(n-1)<.055 and not armor_backlog):
                self.industry[label]='额外提速有限'
                continue
            # Old mission snapshots without progress only support the
            # original second-factory heuristic. Modern lanes report it.
            gain=self._step_gain(s,line,q['type'],n,factor)
            # Rounding the factory timer to whole frames can hide the
            # next speedup (e.g. DUNE costs 3,3,2 frames per step).
            # Never bridge a plateau for an idle line or past the soft cap.
            pair=gain==0 and ((mobilizing and n+2<=10) or (training and n+2<=3))
            if pair:
                gain=self._step_gain(s,line,q['type'],n+1,factor)
            if gain<=0 and (n>=2 or q.get('progress') is not None):
                self.industry[label]=q['type']+' 已达当前生产节拍下限'
                continue
            if n>=4 and gain*54*max(queue,5)<270:
                self.industry[label]='预计本批收益不够'
                continue
            self.industry[label]='暂无可扩建型号'
            for t in sorted(types & have & offers.keys()):
                rule=self.rules.get(t.lower(),{})
                if rule.get('excludefrommultiplefactorybonus')=='yes':
                    continue
                cost=offers[t].get('cost',self._number(t,'cost',0))
                if type(cost)!=int or cost<=0 or funds<cost+8000:
                    self.industry[label]='先支付在产订单并保留军费'
                    continue
                if n>=2 and (not s.get('power') or
                             s['power'][0]-s['power'][1]<50-self._number(t,'power',-100)):
                    self.industry[label]='先保现有生产供电'
                    continue
                why=('总攻补车，' if mobilizing else '总攻补兵，' if training else '战略指定，' if focus else '')+(
                    f'近600帧损失{losses[kind]}高于出厂{trained}' if missing else f'缺主力且排队{queue}个')
                if helps:
                    why+='，补'+helps+'缺口'
                if stressed:
                    horizon='增两座后' if pair else ''
                    why+=f'，忙碌{utilization}%，在场较峰值少{drop}，{q["type"]}{horizon}预计每步省{gain}帧'
                self.industry[label]='本轮先补更紧缺的产线'
                choices.append((not focus,not helps,not missing,n,-queue,line!='Vehicle',t,label,why))
        if choices:
            t,label,why=min(choices)[-3:]
            self.industry[label]=why
            return t
        return None

    def steer(self,s,actions):
        """Preserve tower placement logic. Spend on actual gaps, not idle queues."""
        if not self.skirmish:
            return actions
        keep=[]
        power=s.get('power')
        margin=power[0]-power[1] if power else None
        have={u['type'] for u in s['objects'] if u['side']==0 and u['kind']==3
              and not u.get('shared') and (u.get('hp',0)>0 or u.get('constructing'))}
        ordered=set(s.get('reserved_buildings',()))
        ordered.add(s.get('factories',{}).get('Building',{}).get('type'))
        if self.pending:
            ordered.add(self.pending[0])
        # A power request made here is optional. Tech, superweapons, expansion
        # and emergency recovery each request their own supply when needed.
        coverage=None
        for a in actions:
            t=a.get('product') if isinstance(a,dict) and a.get('op')=='queue' else None
            if not isinstance(t,str):
                keep.append(a)
                continue
            t=t.strip().upper()
            # The tactical model may open a lane. Extra plants are handled
            # only by _expand. Player orders skip this method altogether.
            if t in RECOVERY:
                _,label,_,types=next(row for row in LANES if t in row[3])
                if types & (have|ordered):
                    self.note_until=s['frame']+600
                    self.industry['未采纳']=t+' '+('已安排' if types & ordered else
                        self.industry.get(label,'已有产线，按补员需求扩建'))
                    continue
                ordered.add(t)
            if t in PROJECTS:
                offers={a['type']:a for a in s.get('buildable',()) if a.get('lane','Building')=='Building'
                        and a.get('kind',3)==3}
                why=self._project(s,t,offers,have|ordered)
                if why:
                    self.note_until=s['frame']+600
                    self.industry['未采纳']=t+' '+why
                    continue
                ordered.add(t)
            if t in GENERATORS and (self.blackout or
                    margin is not None and margin>=max(250,self._power_risk(s))):
                continue
            if t in GUNS:
                if coverage is None:
                    coverage=defense_summary(s)
                gaps=('对地缺口','防空缺口')
                if coverage and not any(base['邻近可见威胁数'] or
                        any(GUNS[t][i] and base[label]!='无' for i,label in enumerate(gaps))
                        for base in coverage.values()):
                    continue
            keep.append(a)
        return keep

    def _next(self,s,offers,have,owned):
        extra=None
        if self.skirmish:
            # A model turn spans many engine ticks. Keep the explanation
            # long enough for the next prompt instead of one observation.
            self.industry={k:v for k,v in self.industry.items() if k=='未采纳' and s['frame']<self.note_until}
            for _,label,_,line in LANES:
                if not have.intersection(line) and self.seen_plants.intersection(line):
                    options=sorted(line.intersection(offers))
                    if options:
                        self.industry[label]='恢复缺失的生产线'
                        plants=next((p for y,(_,_,p,_) in PATHS.items() if y in have),())
                        return options[0],plants
            if unlock:=self._enable(s,offers,have):
                return unlock,next((p for y,(_,_,p,_) in PATHS.items() if y in have),())
            # A repeated barracks request must not keep the only offered
            # Epsilon tech attachment from unlocking the cloning vat.
            if ('YACNST' in have and 'YATECH' in have and 'NACLON' not in have
                    and 'NACLON' not in offers and self._allowed('NACLON')
                    and not have.intersection(PATHS['YACNST'][3][-1])):
                for plug in PATHS['YACNST'][3][-1]:
                    if plug in offers and not Slots(s).blocked(plug):
                        return plug,PATHS['YACNST'][2]
            if t:=self._expand(s,offers,have):
                if t=='NACLON':
                    return t,PATHS['YACNST'][2]
                if t in PROJECTS:
                    return t,next((p for y,(_,_,p,_) in PATHS.items() if y in have),())
                extra=t
        # Fully unlocked weapons outrank technology projects. A mission may
        # grant a weapon with no normal tree: trust its sidebar and never
        # pursue unrelated prerequisites there.
        for idx in (0,1):
            for path in PATHS.values():
                t = path[idx]
                if not self.disabled and t in offers and t not in owned and not (idx==0 and self.minor):
                    return t,path[2]
        if not self.skirmish:
            return None,()
        for yard,(main,minor,plants,steps) in PATHS.items():
            if yard not in have:
                continue
            # Unit technology shares the construction chain. SWNone and
            # SWMinor restrict weapons, not the faction's military upgrades.
            # Do not displace the first refinery and vehicle factory in an
            # opening. An existing technology installation also proves that
            # the player has already progressed beyond that opening.
            if not (have & DOCKS and have & VEHICLE_PLANTS or
                    any(have.intersection(stage) for stage in steps)):
                continue
            for stage in steps:
                if have.intersection(stage):
                    continue
                for t in stage:
                    if t in offers:
                        if self.rules.get(t.lower(),{}).get('powersupbuilding') and Slots(s).blocked(t):
                            continue
                        return t,plants
        if extra:
            return extra,next((p for y,(_,_,p,_) in PATHS.items() if y in have),())
        if self._surplus(s) and have & AIRFIELDS and (s.get('_doctrine') or {}).get('capacity')!='hold':
            counts=Counter(u['type'] for u in s['objects'] if u['side']==0 and not u.get('shared')
                           and u.get('hp',0)>0 and not u.get('constructing'))
            pads=air_capacity(counts,s.get('factories',{}))
            if (pads['总数']==4 and pads['现役']>=4 and not any(u.get('side')==0 and
                    u.get('type') in AIRFIELDS and u.get('constructing') for u in s['objects'])):
                for y,t in FLIGHT.items():
                    if y in have and t in have:
                        pad='GAHPAD' if y=='GACNST' and 'GAHPAD' in offers else t
                        if pad in offers:
                            return pad,PATHS[y][2]
        return None,()

    def _power_interrupted(self,s,buildings):
        """A sudden zero with intact generators isn't evidence for another generator."""
        values=s.get('power')
        if not values or not self.skirmish:
            return False
        supply,load=values
        online={u['id']:(u['type'],u['hp']) for u in buildings
                if u['type'] in GENERATORS|{'CANRCT','CAPOWR','CAPOWR2'}
                and u.get('hp') and not u.get('constructing')}
        if supply>0:
            self.last_power=(self.frame,supply,online)
            return False
        if not self.last_power or not load:
            return False
        frame,normal,previous=self.last_power
        return (len(previous)>=2 and normal>=load+250 and 0<=self.frame-frame<1800
                and all(i in online and online[i][0]==t and online[i][1]*10>=hp*9
                        for i,(t,hp) in previous.items()))

    def advance(self,s,player,blocked=()):
        self.locked.clear()
        self.blackout=False
        self.opening=False
        self.blocked_lines=blocked
        self.status = ''
        if (self.disabled and not self.skirmish) or not ready(s) or 'Building' in blocked or s.get('_player_reserve'):
            return []
        seat = (s.get('session'),s.get('house'))
        now = s['frame']
        if seat!=self.seat or now<self.frame:
            self.last_power=None
            self.pending = None
            self.seen_plants.clear()
            self.industry.clear()
            self.note_until = -1
            self.troops.clear()
            self.rollouts.clear()
            self.losses.clear()
            self.growth.clear()
            for history in self.load.values():
                history.clear()
            self.failures.clear()
        self.frame,self.seat = now,seat
        if self.skirmish:
            self._observe_lines(s)
        buildings = [u for u in s['objects'] if u['side']==0 and u['kind']==3 and not u.get('shared')
                     and ((u.get('hp') or 0)>0 or u.get('constructing'))]
        have = {u['type'] for u in buildings}
        self.blackout=self._power_interrupted(s,buildings)
        self.seen_plants.update(have & RECOVERY)
        have.update(t for u in buildings for t in (u.get('upgrades') or ()))
        granted = {sw['type'].lower() for sw in s.get('superweapons',()) if sw.get('type')}
        owned = have | {t for t in GOALS if self.rules.get(t.lower(),{}).get('superweapon') in granted}
        head = s.get('factories',{}).get('Building',{}).get('type')
        if head:
            if head in GOALS or head=='NACLON' or self.pending and head==self.pending[0]:
                self._manage(player,s,head)
                previous = self.pending[2] if self.pending and self.pending[0]==head else set()
                self.pending = (head,now,previous)
                self.status = f'{head} 建造或等待放置'
            elif (self.skirmish and head in STARTERS and head not in s.get('reserved_buildings',())
                    and not s.get('_player_active') and not s.get('_model_ready')
                    and s['frame']<=12000 and self._funds(s)>=20000):
                # Recover a missing placement plan without taking ownership of a model order.
                player.placement.sync(s)
                player.placement.plans.setdefault('Building',(head,'就近'))
            return []
        if self.pending:
            t,start,previous = self.pending
            delivered = t in owned and (not previous or any(
                u['type']==t and u['id'] not in previous for u in buildings))
            if delivered and previous and t in RECOVERY:
                self.growth[next(name for name,_,_,types in LANES if t in types)]=now
            if not delivered and now-start<96:
                self.locked.add('Building')
                self.status = f'等待{t}回读'
                return []
            if delivered:
                self.failures.pop(t,None)
            elif t in STARTERS:
                self.failures[t]+=1
            self.pending = None
        if s.get('_model_ready') or s.get('_player_active') or 'Building' in s.get('factories',{}):
            return []
        reserved = set(s.get('reserved_buildings',()))
        if reserved & (_RELATED|STARTERS):
            return []
        offers = {a['type']:a for a in s.get('buildable',()) if a.get('lane','Building')=='Building'
                  and a.get('kind',3)==3 and a['type'] in (_RELATED|STARTERS) and self._allowed(a['type'])}
        self.reserved_cash=s.get('_outpost_reserve',0)+sum(
            n*self._number(t,'cost',2000) for rows in getattr(player,'tail',{}).values() for t,n in rows)
        opening=self._opening(s,player,have,buildings,offers)
        if opening:
            t,plants,why=opening
        else:
            t,plants=self._next(s,offers,have,owned)
        power = s.get('power')
        if self.blackout:
            self.status='供电突降为零，原有电厂仍完好，待复电或确认缺口'
            return []
        reserve=self._power_risk(s) if self._funds(s)-self.reserved_cash>=20000 else 0
        if reserve:
            self.industry['外部供电风险']=f'丢一座预计余电{power[0]-power[1]-reserve}，优先保产线和防空'
            if not plants:
                plants=next((p for y,(_,_,p,_) in PATHS.items() if y in have),())
        if not t:
            # A completed installation may be knocked offline by power loss.
            if not power or power[0]>=power[1]+reserve:
                return []
            plants = next((p for a,b,p,_ in PATHS.values() if a in have or b in have),())
            if not plants:
                return []
        needed = -self._number(t,'power',-400 if t in GOALS else 0) if t else 0
        if power and power[0]-power[1]<needed+(reserve if t not in GENERATORS else 0):
            # Wait for an observed generator to come online before another one.
            if any(u.get('constructing') and u['type'] in plants for u in buildings):
                self.status = '等待供电恢复'
                return []
            possible = [x for x in plants if x in offers]
            generator = next((x for x in possible if self._number(x,'cost',0)<=s.get('money',0)),
                             next(iter(possible),None))
            if not generator and power[0]-power[1]>=needed:
                # An unavailable backup plant cannot block an already powered project.
                if not t:
                    return []
                generator=t
            if not generator:
                self.status = '超武余电不足，暂无可建电厂'
                return []
            t = generator
        cost = offers[t].get('cost')
        if type(cost)!=int:
            cost = self._number(t,'cost',5000)
        if s.get('money',0)<cost:
            self.status = f'{t} 等待资金 {cost}'
            return []
        if self.opening and self.failures[t]>=3:
            self.status=t+' 多次未回读，交还模型'
            return []
        self._manage(player,s,t)
        self.pending = (t,now,{u['id'] for u in buildings if u['type']==t})
        self.status = ('扩充产能' if t in RECOVERY and t in have else
                       '恢复生产线' if t in RECOVERY else '超武建设请求' if t in GOALS else '科技或供电请求')+t
        if opening:
            self.status=(why if t==opening[0] else '先补供电')+' '+t
        elif t in RECOVERY:
            self.status+=' '+self.industry[next(label for _,label,_,types in LANES if t in types)]
        elif t in PROJECTS:
            self.status=self.industry['项目']
        return [dict(op='queue',product=t,units=[])]

    def _manage(self,player,s,t):
        self.locked.add('Building')
        player.placement.sync(s)
        plan = player.placement.plans.get('Building')
        if not plan or plan[0]!=t:
            player.placement.plans['Building'] = (t,'就近')
