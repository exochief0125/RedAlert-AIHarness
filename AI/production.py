"""Local bot only. Describe live capacity and deliver model-selected production lots."""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import re
from upgrade_slots import mo_rules
import struct

from bot_rules import LANE_NAMES,Options,STRUCTURES,PAD_AIRCRAFT,factory_snapshot
from economy import REFINERIES,VEHICLE_PLANTS,MINERS,POWER
from mission_intel import MCVS
from player_tools import Player,ready
from placement import Placement
from battle_map import translate

ROOT=Path(__file__).resolve().parents[1]
BATCH=5
FACTORY_KEYS={name:key for key,name in LANE_NAMES.items()}
SPECIAL=set(MINERS)|set(MCVS)|{'ENGINEER','SENGINEER','YENGINEER','FENGINEER'}
SCOUTS={'ADOG','DOG','YDOG'}
BARRACKS={'GAPILE','NAHAND','YABRCK','FABARR'}
# MO 3.3.6 radar, intermediate prerequisites and faction tech upgrades.
# Only present real offers, including the active subfaction's branch.
TECH={'GAAIRC','GAMERC','GASCEA','GASCPF','GATECH','NARADR','NATECHR','NATECHC','NATEK',
      'YAPSIS','YATECH','YAPVLT','YACVLT','YAGVLT','FACYBR','FACLDP','FANANO',
      'FACYBR_B','FACLDP_B','FANANO_B'}

@lru_cache(maxsize=1)
def labels():
    """Read local UI labels once. Only current offers enter the prompt; no new tools."""
    try:
        ini=mo_rules()
        blob=(ROOT/'Client'/'expandmo98.mix').read_bytes()
        if (ROOT/'Client/ra2md.csf').is_file():
            blob+=(ROOT/'Client/ra2md.csf').read_bytes()
        names={}
        for match in re.finditer(rb' LBL.{8}([A-Za-z0-9_:.-]{1,100})(?: RTS|WRTS)(....)',blob,re.S):
            n=int.from_bytes(match[2],'little')
            if 0<n<=48:
                raw=blob[match.end():match.end()+2*n]
                names[match[1].decode('ascii').lower()]=bytes(c^255 for c in raw).decode('utf-16le','replace').strip()
        result={}
        for key,row in ini.items():
            title=names.get(row.get('uiname'))
            single=row.get('engineer')=='yes' or row.get('harvester')=='yes' or row.get('buildlimit','0') not in ('0','')
            level=row.get('techlevel','')
            if title or single or level.isdigit():
                result[key.upper()]=(title,single,int(level) if level.isdigit() else None)
        return result
    except (OSError,ValueError,KeyError,struct.error):
        return {}

def single(product):
    return product in SPECIAL or labels().get(product,(None,False))[1]

def title(product):
    name=labels().get(product,(None,False))[0] or ''
    if product in SCOUTS:
        return (name or '近战')+'·侦察辅助'
    if product in VEHICLE_PLANTS:
        return '战车工厂'
    if product in MINERS:
        return '矿车'
    if product in REFINERIES:
        return '矿场'
    return name

def opportunities(p):
    options=p['当前操作']
    out={}
    for field in ('可新建建筑及价格','可生产部队及价格'):
        for line,items in options.get(field,{}).items():
            if items:
                out[line]=items
    return out

def lots(rows):
    # Earlier recorded observations stored just one [code, count] per line.
    return [rows] if rows and isinstance(rows[0],str) else rows

class Capacity:
    """Consecutive decision observations. Durations are not simulation guarantees."""
    def __init__(self):
        self.since={}
        self.last=None

    def observe(self,p):
        if self.last==p['帧']:
            return
        self.last=p['帧']
        busy={LANE_NAMES.get(k,k) for k in p['工厂和可放位置']}
        busy.update(p.get('分批待送',{}))
        self.since={k:self.since.get(k,self.last) for k in opportunities(p) if k not in busy}

    def describe(self,p):
        self.observe(p)
        options=p['当前操作']
        lines=opportunities(p)
        eco=p.get('经济',{})
        cash=(p['资金']-eco.get('在产实际欠款',eco.get('在产已知剩余费用估算',0))
              -eco.get('排队按现价合计',0))
        incomplete=bool(eco.get('未计价排队件数'))
        waiting=0
        out={}
        if place:=list(options.get('可放置建筑和位置',{})):
            out['立即放置']=place
        if outstanding:=p.get('分批待送'):
            out['已下单待续送']=outstanding
            prices=p.get('可造及价格',{})
            cost=unknown=0
            slots=options.get('机场机位',{}).get('空余')
            for rows in outstanding.values():
                for t,n in lots(rows):
                    if slots is not None and t in PAD_AIRCRAFT:
                        waiting+=max(0,n-slots)
                        n=min(n,slots)
                        slots-=n
                        if not n:
                            continue
                    if type(prices.get(t))==int and prices[t]>=0:
                        cost+=prices[t]*n
                    else:
                        unknown+=n
            out['待送部队预计费用']=cost
            if unknown:
                out['待送未计价件数']=unknown
                incomplete=True
            if waiting:
                out['等机位暂未计入预算']=waiting
            cash-=cost
        if incomplete:
            out['预算不明']='有未计价订单，结余仅为上限'
            out['扣已知余款后资金上限']=cash
            cash=0
        else:
            out['扣已知余款后资金']=cash
            if cash<0:
                out['资金缺口']=-cash
        if not lines:
            return out
        if self.since:
            out['连续观察空闲帧数']={k:self.last-v for k,v in self.since.items()}
        main=lines.get('建筑',{})
        affordable=[k for k in options.get('可新建建筑及价格',{}) if k in self.since
                    and any(type(c)==int and c<=cash for c in lines[k].values())]
        if affordable:
            out['base本轮可负担的空闲线']=affordable
        # Present actionable gaps only; no action is generated here.
        gaps=[]
        def gap(reason,types,offers):
            choices=sorted(t for t,c in offers.items() if t in types and type(c)==int and c<=cash)
            if choices:
                gaps.append([reason,choices])
        own=p['我方数量']
        if eco.get('供电风险') or not p['电力产耗'][0]:
            gap('补电',POWER,main)
        if not any(own.get(t) for t in VEHICLE_PLANTS):
            gap('解锁车辆生产',VEHICLE_PLANTS,main)
        if not any(own.get(t) for t in BARRACKS):
            gap('解锁步兵生产',BARRACKS,main)
        if gaps:
            out['可立即补齐的能力']=gaps
        installed={t for row in p.get('建筑升级',{}).values() for t in row['已安装']}
        if tech:={t:c for t,c in main.items() if t in TECH and not own.get(t) and t not in installed}:
            out['可攀科技及预留价格']=tech
        units=options.get('可生产部队及价格',{})
        levels={}
        for items in units.values():
            for t in items:
                if single(t) or t in SCOUTS:
                    continue
                level=labels().get(t,(None,False,None))[2]
                if level is not None:
                    levels.setdefault(level,[]).append(t)
        if levels:
            out['可造战斗单位按科技等级']={str(k):levels[k] for k in sorted(levels,reverse=True)}
        if singles:=[t for items in units.values() for t in items if single(t)]:
            out['可单件生产']=singles
        available=[]
        for line,items in units.items():
            q=p['工厂和可放位置'].get(FACTORY_KEYS.get(line,line),{})
            if line in p.get('分批待送',{}) or q.get('queued',0)>1 or q.get('ready'):
                continue
            if any(type(c)==int and c*(1 if single(t) else BATCH)<=cash for t,c in items.items()):
                available.append(line)
            fits=[t for t,c in items.items() if not single(t) and t not in SCOUTS
                  and type(c)==int and c*BATCH<=cash]
            if fits:
                fits.sort(key=lambda t:labels().get(t,(None,False,None))[2] or 0,reverse=True)
                out.setdefault('按现款可负担5个的型号',{})[line]=fits[:8]
        accepted=Counter()
        for h in p.get('上次行动与反馈',[]):
            for a,status in zip(h.get('orders',[]),(h.get('ack') or {}).get('statuses',[])):
                if a['op']=='queue' and status=='Ok' and any(a['product'] in v for v in units.values()):
                    accepted[a['product']]+=1
        if accepted:
            out['近期部队排产受理数']=dict(accepted)
            if set(accepted)<=SCOUTS and out.get('按现款可负担5个的型号'):
                out['兵种缺口']='近期只排了侦察辅助，保障经济科技后补混编主力'
        basic=levels.get(1,[])
        if tech and (sum(own.get(t,0) for t in basic)>=5 or sum(accepted[t] for t in basic)>=5):
            out['发展提醒']='已有或近期已排基础兵。非紧急防守，先保供电，再推进可用科技，勿继续堆初级兵。'
        managed=p.get('混编与出击',{}).get('按缺口滚动补5',())
        available=[name for name in available if name not in managed]
        if available:
            out['并行指挥']='、'.join(available)+'可补单。预留经济科技费用后能负担就本轮排产，production与tactics同步，勿只调兵。'
        return out


class BotPlayer(Player):
    """Each unit lane holds a rotating list of model-selected (type, remaining) lots."""
    def __init__(self):
        super().__init__()
        self.placement=Placement()
        self.tail={}
        self.staged={}
        self.session=None
        self.air_ack=-1

    def outstanding(self):
        # Preserve the single-type shape for existing replays and the ally panel.
        return {LANE_NAMES.get(line,line):list(rows[0]) if len(rows)==1 else [list(row) for row in rows]
                for line,rows in self.tail.items()}

    def _dispatch(self,line,orders,opts):
        # Rotate every five so a large first type cannot starve the squad's support.
        # Never send a partial combat group just to fill the last mailbox slots.
        (t,n),*rest=self.staged[line]
        size=min(n,BATCH)
        if line=='Aircraft' and t in PAD_AIRCRAFT:
            size=min(size,opts.air['空余'])
            if not size:
                return
        if len(orders)+size>32:
            return
        orders.extend(dict(op='queue',units=[],product=t) for _ in range(size))
        if n>size:
            rest.append((t,n-size))
        self.staged[line]=rest

    def compile(self,old,s,actions):
        opts=Options(s)
        actions,map_errors=translate(actions,old,s,self.groups)
        actions,proposed,deferred=self.placement.prepare(old,s,actions,opts)
        prepared=[]
        requested={}
        for idx,a in enumerate(actions):
            if isinstance(a,dict) and a.get('op')=='queue' and isinstance(a.get('product'),str):
                t=a['product']
                line=opts.lanes.get(t)
                n=a.get('count',1)
                if line and line not in STRUCTURES and type(n)==int and n>0:
                    if not single(t):
                        n=((n+BATCH-1)//BATCH)*BATCH
                    requested[idx]=(t,n)
                    a=dict(a,count=1)
            prepared.append(a)
        orders,errors,scouts=super().compile(old,s,prepared,squads=True)
        errors=[[i,map_errors.get(i,msg)] for i,msg in errors]
        if self.session!=s['session']:
            self.tail.clear()
            self.air_ack=-1
        self.session=s['session']
        self.staged=self.tail.copy()
        rejected={idx for idx,_ in errors}
        counts={t:(idx,n) for idx,(t,n) in requested.items() if idx not in rejected}
        plans={}
        sent=[]
        scout_ids=[]
        for i,a in enumerate(orders):
            t=a.get('product')
            if a['op'] in ('pause','cancel'):
                self.staged.pop(opts.active.get(t),None)
            if a['op']=='queue' and t in counts:
                line=opts.lanes[t]
                plans.setdefault(line,[]).append((t,counts[t][1]))
                continue
            if i in scouts:
                scout_ids.append(len(sent))
            sent.append(a)
        factories=factory_snapshot(s) if plans else {}
        for line,rows in plans.items():
            waiting=self.tail.get(line,[])
            pending={t for t,_ in waiting}
            q=factories.get(line,{})
            if q.get('queued',1)>1:
                pending.add(q.get('type'))
                pending.update(t for t,_ in q.get('排队明细',[]))
            additions=[]
            for t,n in rows:
                if t in pending:
                    errors.append([counts[t][0],t+' 已在排产，保留原计划'])
                else:
                    additions.append((t,n))
            if not additions:
                continue
            # A new request is not a cancellation. Old unsent lots go first.
            self.staged[line]=waiting+additions
            if not waiting and not q.get('ready'):
                self._dispatch(line,sent,opts)
        self.placement.stage(proposed,deferred,sent,errors)
        if not sent and plans:
            # A purely local append has no mailbox write and no future ACK.
            self._commit_tail()
        return sent,errors,scout_ids

    def submitted(self):
        self.placement.submitted()
        self._commit_tail()

    def _commit_tail(self):
        self.tail={k:rows for k,rows in self.staged.items() if rows}

    def acknowledge(self,orders,ack):
        self.placement.acknowledge(orders,ack)
        # The acknowledgement precedes simulation execution by one frame.
        if any(a['op']=='queue' and a['product'] in PAD_AIRCRAFT for a in orders):
            self.air_ack=ack.get('frame',-1)
        statuses=ack.get('statuses',[])
        failed={a['product'] for i,a in enumerate(orders) if a['op']=='queue'
                and (i>=len(statuses) or statuses[i]!='Ok')}
        if failed:
            self.tail={k:kept for k,rows in self.tail.items()
                       if (kept:=[row for row in rows if row[0] not in failed])}

    def advance(self,s):
        orders=self.placement.advance(s) if ready(s) else []
        orders.extend(super().advance(s,limit=32-len(orders)))
        if self.session!=s['session'] or not ready(s):
            self.tail.clear()
        if not self.tail:
            self.staged={}
            return orders
        opts=Options(s)
        self.tail={line:kept for line,rows in self.tail.items()
                   if (kept:=[row for row in rows if opts.lanes.get(row[0])==line
                              and (row[0] in opts.available or
                                   (line=='Aircraft' and row[0] in PAD_AIRCRAFT and not opts.air['空余']))])}
        self.staged=self.tail.copy()
        for line in self.tail:
            if s.get('_player_reserve',0)>0 and self.tail[line][0][0] not in MINERS:
                continue
            if line=='Aircraft' and s['frame']<=self.air_ack:
                continue
            q=s['factories'].get(line,{})
            if q.get('queued',1)>1 or q.get('ready') or s['money']<=0:
                continue
            self._dispatch(line,orders,opts)
        return orders
