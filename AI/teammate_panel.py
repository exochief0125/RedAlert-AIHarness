"""Small public projections of the ally seat. No input injection or game writes."""
from collections import Counter,deque
import time
import sqlite3
from chat_store import Store
from economy import DOCKS,MINERS
from production import title,lots
from bot_rules import LANE_NAMES,STRUCTURES,factory_snapshot

OPS={'queue':'排产','place':'放置','move':'移动','attack_move':'推进','attack':'集火','deploy':'展开',
     'stop':'停止','retreat':'撤退','harvest':'采矿','guard':'警戒','repair':'维修','cancel':'取消',
     'pause':'暂停','unload':'下车','enter':'登车或进入','capture':'占领或进入','scatter':'散开','sell':'出售','toggle_deploy':'切换姿态'}

def describe(orders):
    groups=Counter()
    for a in orders:
        op=a['op']
        t=a.get('product','')
        verb=OPS.get(op,op)
        label=(title(t) or t) if t else ''
        if a.get('units'):
            label=f"{len(a['units'])} 个单位"
            if op in ('enter','unload','capture'):
                label='、'.join('#'+str(i) for i in a['units'])
        if a.get('cell'):
            label+=' → '+','.join(map(str,a['cell']))
        elif a.get('target') is not None:
            label+=f" → #{a['target']}"
        groups[verb+' '+label]+=1
    return ' · '.join(k+(f' ×{n}' if n>1 else '') for k,n in groups.items())

# VERA sim/ext_state/order_types.rs and sim/command.rs (CommandRefusal).
REFUSALS={(3,1):'集火单位已失效',(4,1):'推进单位已失效',(3,3):'集火目标已失效',
          (9,4):'生产条件不满足或没有可用工厂',(9,6):'生产队列已满或达到数量上限',
          (12,7):'建筑无法放置',(19,0):'超武未生效，未提供具体原因',(27,7):'单位暂时无法出厂'}

def refusal_messages(changes):
    counts=Counter((e.get('frame'),e.get('value'),e.get('value2')) for e in changes if e['kind']=='refused')
    for (_,order,reason),n in counts.items():
        label=REFUSALS.get((order,reason),'引擎拒绝')
        yield f'{label} ({order}/{reason})'+(f' ×{n}' if n>1 else '')

def queue_rows(s,outstanding):
    summary=[]
    details=[]
    for lane,f in factory_snapshot(s).items():
        t=f.get('type')
        if not t:
            continue
        name=LANE_NAMES.get(lane,lane)
        progress=str(f.get('progress',0))+'%'
        if f.get('ready'):
            progress='待放置' if lane in STRUCTURES else '×1 待出厂'
        behind=max(0,f.get('queued',1)-1)
        suffix=f' · 另排{behind}' if behind else ''
        summary.append(f'{name} {title(t) or t} {progress}{suffix}')
        if tail:=f.get('排队明细'):
            details.append(name+'排队  '+'、'.join(f'{title(u) or u}×{n}' for u,n in tail))
    for name,rows in outstanding.items():
        details.append(name+'待送  '+'、'.join(f'{title(t) or t}×{n}' for t,n in lots(rows)))
    return summary+details

class Panel:
    def __init__(self,wd,sid):
        self.wd=wd
        self.sid=sid
        self.db=Store(wd)
        self.db.bind(sid)
        self.db.db.execute('PRAGMA busy_timeout=10')
        self.events=deque(maxlen=100)
        self.view=dict(status='正在观察',goal='等待首次决策',metrics={})
        self.last=0
        self.requested=0
        self.counts=None
        self.frame=0

    def note(self,kind,text):
        if text:
            self.events.append((self.frame,kind,str(text)[:1200]))

    def status(self,text):
        self.view.update(status=text,since=time.time())

    def decision(self,result,errors):
        if 'metrics' in result:
            self.view['metrics']=result['metrics']
        if result.get('error'):
            self.status('请求异常，稍后重试')
            self.note('异常',result['error'])
            return
        self.status('执行与观察')
        self.view['goal']=result.get('goal') or '延续原令'
        self.note('意图',self.view['goal'])
        squad=[f"{title(a['product']) or a['product']}×{a['count']}"
               for a in result.get('output',{}).get('production',[])
               if isinstance(a,dict) and a.get('op')=='queue' and isinstance(a.get('product'),str)
               and type(a.get('count'))==int and a['count']>0]
        if squad:
            self.note('计划','、'.join(squad))
        for reason in errors:
            self.note('拦截',reason[-1] if isinstance(reason,list) else reason)
        if result.get('metrics',{}).get('memory_error'):
            self.note('异常','跨局记忆暂不可用，本轮只用本局情报')
        if result.get('chat_error'):
            self.note('异常','聊天暂不可用，本轮仅发送战况')
        if result.get('metrics',{}).get('chat_gap'):
            self.note('异常','摘要暂未完成，先发送近期消息')

    def receipt(self,pending):
        ack=pending['ack']
        accepted=[]
        for i,a in enumerate(pending['orders']):
            statuses=ack.get('statuses') or []
            status=statuses[i] if len(statuses)>i else ack.get('error','未确认')
            if status=='Ok':
                accepted.append(a)
            else:
                self.note('未确认' if len(statuses)<=i else '拒绝',describe([a])+' '+str(status))
        if accepted:
            self.note('受理',describe(accepted))

    def complete(self,result):
        m=result['metrics']
        pending=m.get('chat_pending',[])
        try:
            self.db.complete(self.sid,result.get('chat_upto',0),result['input_frame'],
                             result['output'].get('necessary_reply'),m.get('chat_gap',0),
                             parent=pending[-1] if pending else 0)
        except sqlite3.Error:
            self.note('异常','聊天库忙，保留未读消息')

    def tick(self,s,own,changes,player,plan):
        self.frame=s['frame']
        for e in changes:
            if e['kind'].endswith('_result'):
                t=e.get('product') or ''
                self.note('结果',(title(t) or t)+' '+str(e.get('value','')))
        for message in refusal_messages(changes):
            self.note('拒绝',message)
        now=time.monotonic()
        if now-self.last<.25:
            return False
        self.last=now
        counts=Counter(t['type'] for t in own)
        if self.counts is not None:
            added=counts-self.counts
            if added:
                self.note('在场',' · '.join(f'{title(k) or k} +{n}' for k,n in added.items()))
        self.counts=counts
        queues=queue_rows(s,player.outstanding())
        self.view.update(frame=self.frame,stamp=time.time(),plan=plan,money=s['money'],power=s['power'],
                         mines=sum(counts[t] for t in DOCKS),miners=sum(counts[t] for t in MINERS),queues=queues)
        try:
            self.db.publish(self.sid,self.view,list(self.events))
            self.events.clear()
            num=self.db.unread(self.sid)
            if num>self.requested:
                self.requested=num
                return True
        except sqlite3.Error:
            pass
        return False

    def close(self):
        self.db.close()
