"""Pure seat-local permissions and observed outcomes. Never generates an order."""
from collections import Counter, deque
from math import dist
from agent import by_side
from mission_intel import is_mcv
from upgrade_slots import Slots
from build_policy import building_advice

STRUCTURES=('Building','Defense')
LANE_NAMES={'Building':'建筑','Defense':'防御','Infantry':'步兵','Vehicle':'车辆',
            'Aircraft':'飞机','Naval':'海军'}

# MO 3.3.6 Helipad/NumberOfDocks and [General] PadAircraft. VERA counts
# active aircraft (even in flight) plus production, not only parked aircraft.
AIRFIELDS={'GAAIRC','GAHPAD','NAAIR','YAAIRF','CAAIRP','NASAIR'}
PAD_AIRCRAFT={'ORCA','BEAG','STORM','FORTRESS','HBIRD','FOX','BLIGHT','VENOM','DUST','LIONH','SEIZER'}

def air_capacity(counts,factories):
    total=sum(counts.get(t,0)*4 for t in AIRFIELDS)
    active=sum(counts.get(t,0) for t in PAD_AIRCRAFT)
    factory=factories.get('Aircraft',{})
    queued=max(1,factory.get('queued',1)) if factory.get('type') in PAD_AIRCRAFT else 0
    return dict(总数=total,现役=active,在产及排队=queued,空余=max(0,total-active-queued))

def lane(spec):
    key=spec.get('lane')
    if key=='Ship':
        return 'Naval'
    return key or {0:'Infantry',1:'Vehicle',2:'Aircraft',3:'Building'}.get(spec.get('kind'),'Infantry')

def factory_snapshot(s):
    """Queued includes the head. Ready and progress refer to the head alone."""
    result={}
    for lane,f in s['factories'].items():
        result[lane]=dict(f)
        if lane in STRUCTURES or not f.get('type') or f.get('queued',0)<=1:
            continue
        # The wallet ledger has no lane ID. Never guess at an ambiguous match.
        tails=[row['tail'] for row in s.get('commitments') or []
               if row.get('head')==f['type'] and len(row['tail'])==f['queued']-1]
        if len(tails)!=1:
            continue
        runs=[]
        for t,_ in tails[0]:
            if runs and runs[-1][0]==t:
                runs[-1][1]+=1
            else:
                runs.append([t,1])
        result[lane]['排队明细']=runs
    return result

class Options:
    """Compute from the full state before reducing the observation for the model."""
    def __init__(self,s):
        own=by_side(s,0)
        self.owned=Counter(t['type'] for t in s['objects'] if t['side']==0 and t['kind']==3
                           and ((t.get('hp') or 0)>0 or t.get('constructing')))
        self.slots=Slots(s)
        self.holds=building_advice(s) if s.get('seat')=='ally' else {}
        self.factories=s['factories']
        self.active={f['type']:k for k,f in self.factories.items() if f.get('type')}
        self.place={}
        self.deploy={}
        self.builders=[]
        self.transforms={}
        self.toggle=set()
        self.pack=set()
        self.relocate={}
        self.air=air_capacity(Counter(u['type'] for u in own if not u.get('constructing')),self.factories)
        self.available={}
        self.products={}
        self.buildings={}
        self.lanes={}
        self.price={}
        reserved=set(s.get('reserved_buildings',()))
        # Real building counts remain unrestricted. An attachment needs a free slot.
        for k,f in self.factories.items():
            t=f.get('type')
            if (k in STRUCTURES and t and f.get('ready') and f.get('sites')
                and t not in reserved):
                excluded=s.get('blocked_sites',{}).get(t,[])
                cells=[c for c in f['sites'] if c not in excluded]
                if cells:
                    self.place[t]=cells
        for spec in s['buildable']:
            t=spec['type']
            line=lane(spec)
            self.lanes[t]=line
            if line=='Aircraft' and t in PAD_AIRCRAFT and not self.air['空余']:
                continue
            if spec.get('kind')==3 or line in STRUCTURES:
                if reason:=self.slots.blocked(t):
                    self.holds[t]=reason
                if t in self.holds or t in self.active or t in reserved or line in self.factories:
                    continue
                group=self.buildings
            else:
                group=self.products
            self.available[t]=spec
            self.price[t]=spec.get('cost')
            group.setdefault(LANE_NAMES.get(line,line),{})[t]=spec.get('cost')
        for u in own:
            uid=u['id']
            if u.get('can_undeploy') and not u.get('constructing'):
                self.pack.add(uid)
            cap=u.get('deployment')
            if not cap:
                continue
            if cap.get('toggle') and u['kind']==0:
                if cap.get('allowed'):
                    self.toggle.add(uid)
                continue
            into=cap.get('into')
            if into and (u.get('deployed') or into in self.active or into in reserved):
                continue
            if into and (u.get('moving') or u.get('destination') or uid in s.get('deploy_pending',())):
                continue
            if cap.get('allowed') and uid not in s.get('deploy_stalled',()):
                self.deploy[uid]=into
                if is_mcv(u):
                    self.builders.append(uid)
                else:
                    self.transforms.setdefault(u['type'],[]).append(uid)
            elif (into or is_mcv(u)) and (cap.get('site_ok') is False or uid in s.get('deploy_stalled',())):
                self.relocate[uid]=dict(当前位置=u['cell'],移动参考位置=cap.get('sites',[]))

    def prompt(self):
        fields=dict(可生产部队及价格=self.products,可新建建筑及价格=self.buildings,
                    可放置建筑和位置=self.place,可展开单位ID=sorted(self.builders),
                    非基地车变形ID按型号=self.transforms,
                    可切换部署ID=sorted(self.toggle),可收起建筑ID=sorted(self.pack),
                    展开需另选位置=self.relocate)
        if self.air['总数'] or PAD_AIRCRAFT.intersection(self.lanes):
            fields['机场机位']=self.air
        return {k:v for k,v in fields.items() if v}

class OutcomeTracker:
    """Reserve the issue-to-observation gap; an Ok receipt does not prove success."""
    def __init__(self):
        self.pending={}
        self.stalled={}
        self.blocked={}
        self.before_upgrades={}
        self.placement_results=deque(maxlen=4)
        self.exits=deque()
        self.new_units={}
        self.previous_ids=None
        self.destinations={}

    def issued(self,s,seq,orders):
        own={u['id']:u for u in by_side(s,0)}
        existing={i for i,u in own.items() if u['kind']==3}
        buildings={o['type'] for o in s['buildable'] if o.get('kind')==3}
        for n,a in enumerate(orders):
            op=a['op']
            if not op.startswith('plan_'):
                for uid in a['units']:
                    prior=self.destinations.pop(uid,None)
                    if op in ('move','attack_move') and uid in own:
                        # Repeating an order must not restart its progress clock.
                        if prior and prior[1]==a['cell']:
                            self.destinations[uid]=prior
                        else:
                            self.destinations[uid]=(s['frame'],a['cell'],dist(own[uid]['cell'],a['cell']))
            if op=='deploy':
                for uid in a['units']:
                    u=own[uid]
                    product=(u.get('deployment') or {}).get('into')
                    if product:
                        self.pending[seq,n,uid]=(s['frame'],op,product,u['cell'],existing)
            elif op=='place' or (op=='queue' and a['product'] in buildings):
                key=(seq,n,None)
                self.pending[key]=(s['frame'],op,a['product'],a.get('cell'),existing)
                if op=='place':
                    self.before_upgrades[key]={i:u.get('upgrades',[]).count(a['product'])
                        for i,u in own.items() if u['kind']==3 and u['cell']==a['cell']}

    def _progress(self,s,own,changes):
        frame=s['frame']
        # TakeProduct / CannotPlace is asynchronous and carries no factory ID.
        for e in changes:
            if e['kind']=='refused' and e.get('value')==27 and e.get('value2')==7:
                self.exits.append(e['frame'])
        while self.exits and frame-self.exits[0]>600:
            self.exits.popleft()
        if self.previous_ids is not None:
            for i in own.keys()-self.previous_ids:
                if own[i]['kind']!=3:
                    self.new_units[i]=frame
        self.previous_ids=set(own)
        self.new_units={i:t for i,t in self.new_units.items() if i in own and frame-t<=600}
        stalled=[]
        for uid,(start,cell,before) in list(self.destinations.items()):
            if uid not in own or frame-start>900:
                del self.destinations[uid]
                continue
            u=own[uid]
            distance=dist(u['cell'],cell)
            if distance<=3:
                del self.destinations[uid]
            elif frame-start>=144 and not u.get('target') and distance>=before-1:
                stalled.append(uid)
        s['parallel_feedback']=dict(近600帧出厂失败次数=len(self.exits),
            近600帧新增在场单位=list(self.new_units),未明显接近移动目标=stalled)

    def observe(self,s,changes=()):
        own={u['id']:u for u in by_side(s,0)}
        self._progress(s,own,changes)
        active={f['type'] for f in s['factories'].values()}
        frame=s['frame']
        ack=s.get('ack') or {}
        ready={f['type'] for f in s['factories'].values() if f.get('ready')}
        refused=[e['frame'] for e in changes if e['kind']=='refused'
                 and (e.get('value'),e.get('value2'))==(12,7)]
        # CannotPlace carries no product. Only attribute a refusal when exactly
        # one accepted placement still has its product waiting in the sidebar.
        statuses=ack.get('statuses',[])
        waiting=[key for key,(start,op,product,_,_) in self.pending.items()
                 if op=='place' and product in ready and key[0]==ack.get('seq')
                 and any(t>=max(start,ack.get('frame',start)) for t in refused)
                 and key[1]<len(statuses) and statuses[key[1]]=='Ok']
        changes=[]
        for uid,cell in list(self.stalled.items()):
            if uid not in own or own[uid]['cell']!=cell:
                del self.stalled[uid]
        for key,(start,op,product,cell,existing) in list(self.pending.items()):
            seq,n,uid=key
            status=ack.get('statuses',[]) if ack.get('seq')==seq else []
            constructed=next((u for i,u in own.items() if u['kind']==3 and u['type']==product
                              and i not in existing and (not cell or dist(u['cell'],cell)<=5)),None)
            invalid=False
            if op=='place' and any(i in own and own[i]['cell']==cell
                    and own[i].get('upgrades',[]).count(product)>count
                    for i,count in self.before_upgrades.get(key,{}).items()):
                result='已安装升级'
            elif op=='place' and any(w['product']==product and w['cell']==cell
                                    for w in s.get('placed_walls',[])):
                result='围墙已建成'
            elif constructed:
                result='已落地'
            elif op=='queue' and product in active:
                result='已进入生产'
            elif (n<len(status) and status[n]!='Ok') or (ack.get('seq')==seq and ack.get('error')):
                invalid=op=='place' and n<len(status) and status[n]=='invalid site'
                result='位置已失效，请另选位置' if invalid else '引擎拒绝'
            elif waiting==[key]:
                invalid=True
                result='引擎拒绝放置，请另选位置'
            elif frame-start < (144 if op=='deploy' else 64):
                continue
            elif op=='deploy' and uid in own and own[uid]['cell']==cell and not own[uid].get('moving'):
                self.stalled[uid]=cell
                result='原地展开未生效，可另选位置'
            elif op=='place' and product in ready:
                invalid=True
                result='仍待放置，请另选位置'
            else:
                result='未确认完成'
            if op=='place' and product in ready and (invalid or result=='引擎拒绝'):
                if product in s.get('auto_place',{}):
                    result='放置未生效，自动换点'
                self.blocked[product,tuple(cell)]=frame+300
            self.before_upgrades.pop(key,None)
            if result=='引擎拒绝' and op=='deploy' and uid in own and own[uid]['cell']==cell:
                self.stalled[uid]=cell
            changes.append(dict(frame=frame,kind=op+'_result',unit=uid,product=product,
                                value=result,cell=cell))
            if op=='place':
                changes[-1]['completed']=result in ('已安装升级','围墙已建成','已落地')
                self.placement_results.append([frame,product,cell,result])
            del self.pending[key]
        self.blocked={k:end for k,end in self.blocked.items() if frame<end}
        s['blocked_sites']={}
        for product,cell in self.blocked:
            s['blocked_sites'].setdefault(product,[]).append(list(cell))
        s['placement_results']=[row for row in self.placement_results if frame-row[0]<=600]
        s['reserved_buildings']=sorted({v[2] for v in self.pending.values()})
        s['deploy_pending']=[k[2] for k in self.pending if k[2] is not None]
        s['deploy_stalled']=list(self.stalled)
        return changes
