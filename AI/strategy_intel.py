"""Macro observations from the same seat-visible snapshots used by tactics."""
from collections import Counter,deque
from battle_map import Grid,region
from production import TECH,title
from economy import MINERS
from mission_intel import YARDS

def top(counts,n=5):
    return dict(Counter(counts).most_common(n))

def named(counts,n=5):
    return {(title(k) or k)[:18]+'('+k+')' if title(k) else k:v for k,v in top(counts,n).items()}

def diff(new,old):
    out={}
    for label,values in new.items():
        gain=Counter(values)-Counter(old.get(label,{}))
        if gain:
            out[label]=top(gain)
    return out

def situation(s,p,board):
    """Count only live objects delivered by VERA, never infer hidden forces or map control."""
    index=p.get('地图索引')
    grid=Grid(**index['bounds']) if index else None
    sides=('我方','玩家','可见敌军含共享','电脑盟友')
    troops={side:[0]*4 for side in sides}
    types={side:Counter() for side in sides}
    zones={side:Counter() for side in sides}
    tech=Counter()
    shared=0
    for u in s.get('objects',()):
        side=u['side']
        if side not in (0,1,2) or u.get('hp',0)<=0:
            continue
        key=sides[3 if side==1 and u.get('computer_ally') else side]
        kind=u['kind']
        if kind not in (0,1,2,3):
            continue
        if u.get('constructing'):
            continue
        troops[key][kind]+=1
        if side==2 and u.get('shared'):
            shared+=1
        if side==0 and u['type'] in TECH:
            tech[u['type']]+=1
        if kind!=3 and u['type'] not in MINERS:
            types[key][u['type']]+=1
            if grid:
                zones[key][region(grid.percent(u['cell']))]+=1
    forces={key:dict(兵车空建筑=counts,常见非矿车型号=named(types[key],5 if key in (sides[0],sides[2]) else 3),
                     主要分布=top(zones[key],2)) for key,counts in troops.items() if any(counts)}
    if shared:
        forces['敌方其中共享对象数']=shared
    sites={}
    for code,site in (board or {}).get('地标',{}).items():
        area=site[0]
        for prefix,label in (('BASE','我方基地'),('PLAYER','玩家基地'),('ENEMY','已见敌基地'),('MINE','已探矿区'),('OIL','油井')):
            if code.startswith(prefix):
                if prefix=='OIL':
                    area+=' '+str(site[-1]).split('油井')[0][:5]
                lst=sites.setdefault(label,[])
                if area not in lst and len(lst)<6:
                    lst.append(area)
                break
    sites.update(已探样点=p.get('已探点数'),待探样点=p.get('待探索点数'))
    for row in p.get('建筑升级',{}).values():
        tech.update(row['已安装'])
    offers={k:v for k,v in p.get('可造及价格',{}).items() if k in TECH}
    eco=p.get('经济',{})
    obs=dict(资金=p['资金'],矿车=eco.get('矿车数'),矿场=eco.get('矿场数'),电力余量=eco.get('电力余量'),
             击杀=s.get('kills'),损失=s.get('losses'),已探样点=p.get('已探点数'),
             己方非建筑=sum(troops['我方'][:3]),可见敌非建筑=sum(troops['可见敌军含共享'][:3]),
             建造厂=sum(v for k,v in p.get('我方数量',{}).items() if k in YARDS))
    return dict(当前={k:v for k,v in obs.items() if type(v) is int},兵力=forces,区域观测=sites,
                科技=dict(已建=named(tech,10),可建及价格=named(offers,6)),
                生产线当前产品及排队={k:[f['type'],f.get('queued')] for k,f in s.get('factories',{}).items() if f.get('type')})

def delta(a,b):
    return {k:v-b[k] for k,v in a.items() if k in b and v!=b[k]}

class Intel:
    def __init__(self):
        self.samples=deque(maxlen=90)
        self.current={}
        self.base=None
        self.feedback=deque(maxlen=4)
        self.failures=Counter()
        self.total={}
        self.last_alarm={}
        self.reason='初次研判'
        self.targets=None

    def sample(self,s,p,wire,now):
        snapshot=situation(s,p,wire.get('地图'))
        if wire.get('地图'):
            hits=wire.get('战场',{}).get('己方遇袭末帧区域中心受损对象数',[])
            if hits:
                snapshot['近期遇袭区域帧及对象数']=[[region(xy),t,n] for t,xy,n in hits[:3]]
            lost=wire.get('战场',{}).get('失联目标最后位置',[])
            if lost:
                snapshot['失联仅供再探']=list(dict.fromkeys(region(u[1:3]) for u in lost if len(u)>=3))[:3]
        current=snapshot['当前']
        past=self.current
        self.total=p.get('本局累计',{})
        while len(self.samples)>1 and self.samples[1][0]<=now-60:
            self.samples.popleft()
        self.samples.append((now,p['帧'],current))
        start,f,old=self.samples[0]
        if now-start>=1:
            snapshot['近期变化']=dict(经过秒=round(now-start),经过帧=p['帧']-f,净变化=delta(current,old),
                                 最低资金=min(a['资金'] for _,_,a in self.samples))
        targets=p.get('实时任务情报',{}).get('目标公告',[])
        signal=None
        if past:
            before=past['当前']
            if targets!=self.targets:
                signal='任务目标更新'
            elif current['建造厂']<before['建造厂']:
                signal='建造厂减少'
            elif current.get('损失',0)-before.get('损失',0)>=max(4,before['己方非建筑']//4):
                signal='近期损失较大'
            elif before.get('矿车') and not current.get('矿车'):
                signal='矿车不在场'
            elif set(snapshot['区域观测'].get('已见敌基地',[]))-set(past['区域观测'].get('已见敌基地',[])):
                signal='发现新敌基地位置'
            elif set(snapshot['科技']['已建'])-set(past['科技']['已建']):
                signal='科技设施变化'
            elif current['资金']==0 and before['资金']==0:
                signal='连续观测资金耗尽'
        self.targets=targets
        self.current=snapshot
        if signal and (signal in ('任务目标更新','建造厂减少','近期损失较大','矿车不在场')
                       or now-self.last_alarm.get(signal,-1000)>=30):
            self.last_alarm[signal]=now
            self.reason=signal
            return signal

    def accepted(self,frame):
        self.base=(frame,self.current.get('当前',{}),self.total)
        self.feedback.clear()
        self.failures.clear()
        self.reason='定期复核'

    def record(self,frame,result,errors):
        if result.get('error'):
            return
        out=result.get('output',{})
        row=dict(帧=frame,战术意图=result.get('goal','')[:40])
        if out.get('adjustment'):
            row['临场调整']=out['adjustment']
        if errors:
            row['校验未通过数']=len(errors)
        if self.feedback and all(self.feedback[-1].get(k)==row.get(k) for k in ('战术意图','临场调整','校验未通过数')):
            self.feedback.pop()
        self.feedback.append(row)

    def receipt(self,orders,ack):
        statuses=ack.get('statuses',[])
        for i,order in enumerate(orders):
            if i>=len(statuses) or statuses[i]!='Ok':
                self.failures[order['op']]+=1

    def progress(self):
        out={}
        if self.base:
            frame,base,totals=self.base
            out.update(自报告观测帧=frame,实际净变化=delta(self.current.get('当前',{}),base))
            out.update(diff(self.total,totals))
        if self.failures:
            out['未获确认或拒绝']=top(self.failures)
        if self.feedback:
            out['近期决策']=list(self.feedback)
        return out
