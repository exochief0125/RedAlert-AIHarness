"""One mining outpost or recovery of a lost yard. Never pack an existing yard."""
from math import dist

from base_route import BaseRoute, _vehicle
from battle_map import region
from defense_layout import GUNS
from economy import DOCKS
from mission_intel import MCVS, YARDS, is_mcv
from oil_claim import _danger as fire_zones, _safe
from player_tools import ready
from super_build import SuperBuild
from unit_roles import profile

PAIR={'GAREFN':'AMCV','NAREFN':'SMCV','YARIREFN':'PCV','FAREFN':'FMCV'}
BUILDER={'GACNST':'AMCV','NACNST':'SMCV','YACNST':'PCV','FACNST':'FMCV'}


def _survey(s):
    survey=s.get('survey') or {}
    if not 0<=s['frame']-survey.get('frame',s['frame'])<=240:
        return []
    explored={tuple(p) for p in survey.get('explored',())}
    return [r for r in survey.get('terrain',()) if len(r)>=11 and tuple(r[:2]) in explored
            and r[8] and not r[5] and not r[6] and type(r[10]) is int and 0<r[10]<65535]


def _danger(s,point):
    return any(u['side']==2 and u.get('hp',0)>0 and u.get('cell')
               and dist(u['cell'],point)<=19 and (u['type'] in GUNS or u['type'] in YARDS or
                   u['kind']!=3 and profile(u['type']).roles.intersection(('inf','armor','siege','special')))
               for u in s['objects'])


def _yards(s):
    return [u for u in s['objects'] if u['side']==0 and u['type'] in YARDS and
            not u.get('shared') and u.get('hp',0)>0 and not u.get('constructing')]


def sites(s,grid,plan):
    """Offer ore patches on the observed track network. Value is sampled ore,
    not a prediction of income. The deployment and placement previews are final.
    """
    if not grid or not ready(s) or plan.emergency or not (yards:=_yards(s)):
        return {}
    if s.get('_player_reserve') or any(f.get('type') in MCVS for f in s['factories'].values()):
        return {}
    docks=[u for u in s['objects'] if u['side'] in (0,1) and u['type'] in DOCKS and u.get('hp',0)>0]
    if not any(u['side']==0 for u in docks):
        return {}
    refs=[t for t in PAIR if t in plan.prices and plan.lanes.get(t)=='Building']
    if not refs:
        return {}
    free=SuperBuild._funds(s)
    rows=_survey(s)
    if not rows:
        return {}
    zones={r[10] for yard in yards for r in rows if dist(r[:2],yard['cell'])<=8}
    land=[r for r in rows if r[10] in zones]
    ore=[r for r in land if r[4]>0]
    if not ore:
        return {}
    rich=[]
    for r in ore:
        if any(dist(r[:2],u['cell'])<=17 for u in docks):
            continue
        cluster=[p for p in ore if p[10]==r[10] and dist(r[:2],p[:2])<=12]
        if len(cluster)>=2:
            rich.append((sum(p[4] for p in cluster),r))
    options={}
    for amount,r in sorted(rich,reverse=True):
        if any(dist(r[:2],p['ore'])<=19 for p in options.values()) or _danger(s,r[:2]):
            continue
        yard=min(yards,key=lambda u:dist(r[:2],u['cell']))
        local=dist(r[:2],yard['cell'])<=15
        ref=next((t for t in refs if local or PAIR[t] in plan.prices),None)
        if not ref:
            continue
        mcv=None if local else PAIR[ref]
        cost=plan.prices[ref]+plan.prices.get(mcv,0)
        if free<cost+4500:
            continue
        if mcv:
            if (plan.reserve['ground']<18 or plan.lanes.get(mcv)!='Vehicle' or
                    any(plan.stock[t] for t in MCVS)):
                continue
            # Do not occupy the ore, a bridge, a road through another base,
            # or a position on the opposite bank from the home yard.
            spots=[p[:2] for p in land if p[10]==r[10] and p[4]==0
                   and 5<=dist(p[:2],r[:2])<=10 and dist(p[:2],yard['cell'])>=18]
            site=min(spots,key=lambda p:dist(p,yard['cell']),default=None)
            if not site or _danger(s,site) or not _safe(yard['cell'],site,fire_zones(s)):
                continue
        else:
            site=yard['cell']
        pos=grid.percent(r[:2])
        options['矿'+str(len(options)+1)]=dict(ore=r[:2],site=list(site),mcv=mcv,ref=ref,
                yard=yard['id'] if local else None,home=list(yard['cell']),
                label=[region(pos),pos,'新车开分矿' if mcv else '就近补矿场',cost,amount])
        if len(options)>=2:
            break
    return options


class _RestoreYard:
    """Only command a new MCV ordered here, never an existing or a player's one."""
    def __init__(self):
        self.yard=self.lost=self.order=self.uid=None
        self.retry=0
        self.status=''

    def release(self,now,wait=0):
        self.order=self.uid=None
        self.retry=now+wait
        self.status=''

    def observe(self,s,priority,hold):
        now=s['frame']
        s.pop('_restore_mcv',None)
        s.pop('_restoring',None)
        if not ready(s):
            return
        own=[u for u in s['objects'] if u['side']==0 and not u.get('shared') and
             ((u.get('hp') or 0)>0 or u.get('constructing'))]
        yards=[u for u in own if u['kind']==3 and (u['type'] in YARDS or u.get('yard'))]
        if yards:
            live=next((u for u in yards if not u.get('constructing') and u['type'] in BUILDER),None)
            if live:
                self.yard=live['type']
            self.lost=None
            self.release(now)
            return
        if not self.yard:
            return
        if self.lost is None:
            self.lost=now
        if (priority.active or hold or 'Vehicle' in priority.locked or s.get('_player_reserve')
                or set(s.get('reserved_buildings',())) & YARDS):
            self.release(now,64)
            return
        if now<self.retry:
            return
        cars=[u for u in own if is_mcv(u) and u['type']!='XPCV']
        if self.order:
            code,frame=self.order
            s['_restoring']=code
            if self.uid is None:
                # Acknowledgements can precede the simulation by one tick.
                if self.accepted:
                    fresh=[u for u in cars if u['type']==code and _vehicle(u)]
                    if len(fresh)==1 and len(cars)==1:
                        self.uid=fresh[0]['id']
                        self.status='重建建造厂，核对基地车展开位置'
                    elif cars and not any(u.get('constructing') for u in cars):
                        self.release(now,144)
                if now-frame>3600 and not cars and not self.queued(s):
                    self.release(now,240)
            elif not any(u['id']==self.uid for u in cars):
                self.release(now,300)  # wait for the deployment animation
            return
        # Packing a yard can span several snapshots. Never commandeer an
        # existing MCV, even when it is idle, moving or waiting to deploy.
        if now-self.lost<64 or cars or self.queued(s) or s.get('deploy_pending'):
            self.status=''
            return
        offers={r['type'] for r in s.get('buildable',()) if r.get('lane')=='Vehicle'
                and r.get('kind')==1 and (r.get('cost') or 0)>0}
        code=next((t for t in (BUILDER[self.yard],*MCVS) if t in offers),None)
        if code:
            s['_restore_mcv']=code
            self.status='建造厂失守，预留下个车厂空档补一辆'+code
        else:
            self.status=''

    @staticmethod
    def queued(s):
        return (any(f.get('type') in MCVS for f in s['factories'].values()) or
                any(r.get('head') in MCVS or any(t in MCVS for t,_ in r.get('tail',()))
                    for r in s.get('commitments') or ()))

    def receipt(self,orders,ack,frame):
        if not self.order or self.order[1]!=frame:
            return
        self.accepted=any(a.get('op')=='queue' and a.get('product')==self.order[0] and result=='Ok'
                          for a,result in zip(orders,ack.get('statuses') or ()))
        if not self.accepted:
            self.release(frame,144)

    def advance(self,s,priority,player,plan,busy,orders,limit):
        now=s['frame']
        if (not ready(s) or now<self.retry or limit<1 or priority.active or 'Vehicle' in priority.locked
                or s.get('_player_active') or s.get('_player_reserve')):
            return []
        if self.uid is not None:
            if self.uid in busy or self.uid in priority.delivered or self.uid in s.get('deploy_pending',()):
                return []
            car=plan.unit.get(self.uid)
            if (not car or car.get('shared') or not _vehicle(car) or car['type']!=self.order[0]
                    or car.get('moving') or car.get('destination') or car.get('target')):
                return []
            cap=car['deployment']
            here=car['cell']
            zones=list(fire_zones(s))
            if (cap.get('site_ok') and cap.get('allowed') and self.uid not in s.get('deploy_stalled',())
                    and _safe(here,here,zones)):
                self.status='已请求重建，等待确认建造厂'
                self.retry=now+144
                return [dict(op='deploy',units=[self.uid])]
            # Use only the engine's legal deployment previews. Recheck the
            # actual cell, threats and deploy permission on arrival.
            sites=[p for p in cap.get('sites',()) if 0<dist(here,p)<=12 and _safe(here,p,zones)]
            if sites:
                self.retry=now+64
                site=min(sites,key=lambda p:dist(here,p))
                self.status='重建基地车驶往附近可展开空地'
                return [dict(op='move',units=[self.uid],cell=list(site))]
            return []
        code=s.get('_restore_mcv')
        q=s['factories'].get('Vehicle',{})
        if (not code or self.order or code not in plan.prices or plan.lanes.get(code)!='Vehicle'
                or 'Vehicle' in plan.paused or player.tail.get('Vehicle') or player.staged.get('Vehicle')
                or q.get('type') or q.get('queued') or q.get('ready') or q.get('paused')
                or any(a['op']=='take_product' or a['op'] in ('queue','pause','cancel')
                       and plan.lanes.get(a.get('product')) in (None,'Vehicle') for a in orders)):
            return []
        cost=sum(plan.prices.get(a.get('product'),0) for a in orders if a['op']=='queue')
        if SuperBuild._funds(s)-cost<plan.prices[code]:
            return []
        self.order=(code,now)
        self.accepted=False
        self.status='已申请一辆重建用基地车，等待出厂'
        return [dict(op='queue',units=[],product=code)]


class Expansion:
    def __init__(self,grid):
        self.grid=grid
        self.job=None
        self.route=None
        self._reserved=set()
        self.recovery=_RestoreYard()
        self.seat=None
        self.last=-1
        self.version=None
        self.message=''
        self.until=0
        self.sent=None
        self.retry=0

    @property
    def reserved(self):
        uid=self.recovery.uid
        return self._reserved if uid is None else self._reserved|{uid}

    def finish(self,now,text):
        self.message=text
        self.until=now+900
        self.job=self.route=self.sent=None
        self._reserved.clear()
        return []

    def summary(self):
        if self.job:
            return dict(位置=self.job['label'][:2],进展=self.message)
        return self.recovery.status or self.message

    def observe(self,s,priority,hold):
        now=s['frame']
        seat=(s.get('session'),s.get('house'))
        if self.seat!=seat or now<self.last:
            self.__init__(self.grid)
        self.seat,self.last=seat,now
        self.recovery.observe(s,priority,hold or self.job is not None)
        if not self.job and now>=self.until:
            self.message=''
        choice=s.get('_doctrine') or {}
        if priority.active or hold or not ready(s):
            if self.job:
                self.finish(now,'已让出分矿任务，优先玩家或席位状态')
            return
        if not self.job and choice.get('expansion') and choice.get('version')!=self.version and _yards(s):
            self.version=choice['version']
            self.job=choice['expansion'].copy()
            self.start=now
            self.ref_cost=0
            self.retry=0
            self.message='核对矿区及建设条件'
        j=self.job
        if not j:
            return
        if now-self.start>7200 or not _yards(s):
            return self.finish(now,'分矿停滞或本部失守，停止扩张')
        if not (self.sent and self.sent[0]==j['ref']) and any(
                u['side'] in (0,1) and u['type'] in DOCKS and (u.get('hp',0)>0 or u.get('constructing'))
                and dist(u['cell'],j['ore'])<18 for u in s['objects']):
            return self.finish(now,'矿区已有我方或盟方矿场，取消重复投资')
        if j['yard'] is not None:
            if not any(u['id']==j['yard'] for u in _yards(s)):
                return self.finish(now,'分基地已失守')
            if any(u['side']==0 and u['type'] in DOCKS and u.get('hp',0)>0
                   and not u.get('constructing') and dist(u['cell'],j['ore'])<18 for u in s['objects']):
                return self.finish(now,'已确认新矿区有己方矿场')
            if self.sent and self.sent[0]==j['ref']:
                s['_outpost']=(j['ref'],j['ore'],j['yard'])
        elif self.sent and self.route is None:
            car=next((u for u in s['objects'] if u['type']==j['mcv'] and u['id'] not in self.before
                      and not u.get('shared') and _vehicle(u)),None)
            if car:
                self._reserved.add(car['id'])
                self.route=BaseRoute(self.grid.percent(j['site']))
                self.route.uid,self.route.into,self.route.first=car['id'],car['deployment']['into'],now
                self.message='新基地车已出厂'
        if j['yard'] is None:
            s['_outpost_reserve']=self.ref_cost

    def receipt(self,orders,ack,frame):
        self.recovery.receipt(orders,ack,frame)
        if not self.sent or self.sent[1]!=frame:
            return
        for n,a in enumerate(orders):
            if a['op']=='queue' and a.get('product')==self.sent[0]:
                codes=ack.get('statuses') or []
                if n>=len(codes) or codes[n]!='Ok':
                    self.sent=None
                    self.retry=frame+120
                    self.message='排产未获受理，等待复核'

    def advance(self,s,priority,player,plan,busy,orders,limit):
        j=self.job
        now=s['frame']
        if not j:
            return self.recovery.advance(s,priority,player,plan,busy,orders,limit)
        if priority.active or not ready(s) or limit<1 or now<self.retry:
            return []
        uid=next(iter(self.reserved),None)
        start=plan.unit[uid]['cell'] if uid in plan.unit else j['home']
        if not (self.route and self.route.placed) and (
                plan.emergency or _danger(s,j['ore']) or _danger(s,j['site'])
                or j['yard'] is None and not _safe(start,j['site'],fire_zones(s))):
            self.finish(now,'矿区或本部有敌情，停止扩张')
            if uid is not None and uid not in busy and uid in plan.unit:
                return [dict(op='move',units=[uid],cell=j['home'])]
            return []
        if self.route:
            if self.reserved & busy:
                return []
            result=self.route.advance(s,self.grid)
            self.message=self.route.status
            if self.route.failed:
                return self.finish(now,self.message)
            if self.route.done:
                j['yard']=self.route.yard_id
                self.sent=self.route=None
                self._reserved.clear()
            return result
        if self.sent:
            if now-self.sent[1]>3000:
                return self.finish(now,'未确认分矿生产结果，交回常规指挥')
            return []
        car=j['yard'] is None
        line='Vehicle' if car else 'Building'
        t=j['mcv'] if car else j['ref']
        q=s['factories'].get(line,{})
        if (line in priority.locked or line in player.tail or line in plan.paused
                or q.get('ready') or q.get('paused') or q.get('type') and (not car or q.get('queued',1)>1)
                or any(a.get('op') in ('queue','pause','cancel','place','take_product') and (
                    plan.lanes.get(a.get('product'))==line or a.get('op')=='take_product') for a in orders)):
            self.message='等待空闲产线'
            return []
        if t not in plan.prices or j['ref'] not in plan.prices or s.get('_player_reserve'):
            return []
        self.ref_cost=plan.prices[j['ref']]
        committed=sum(plan.prices.get(a.get('product'),0) for a in orders if a.get('op')=='queue')
        if SuperBuild._funds(s)-committed<plan.prices[t]+(self.ref_cost if car else 0)+2500:
            self.message='等待分矿预算'
            return []
        if not any(r[4]>0 and dist(r[:2],j['ore'])<=10 for r in _survey(s)):
            return self.finish(now,'矿区情报失效，等待重新勘察')
        if car:
            if any(plan.stock[m] for m in MCVS) or plan.reserve['ground']<18:
                return self.finish(now,'已有基地车或本部兵力不足，放弃重复开车')
            self.before=set(plan.unit)
            s['_outpost_reserve']=self.ref_cost
            self.message='已申请一辆分矿基地车'
        else:
            player.placement.sync(s)
            player.placement.plans[line]=(t,'就近')
            self.message='已申请新矿区矿场'
        self.sent=(t,now)
        return [dict(op='queue',product=t,units=[])]
