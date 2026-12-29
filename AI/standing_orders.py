"""Per-match player instructions. Replay the player's durable chat rows, never model text."""
from math import dist
import re

from direct_orders import DirectOrders
from economy import MINERS
from mission_intel import MCVS
from player_intent import ASK, Request, explicit_focus
from upgrade_slots import mo_rules

AGENTS=('SPY','SBTR','INTRUDER','CLAIR')
SPY=re.compile('间谍(?!卫星|飞机|卫星站|无人机)|破坏者|渗透者|渗透兵|千里眼(?:机器人)?|特工|(?<![A-Z])(?:SBTR|INTRUDER|SPY|CLAIR)(?![A-Z])',re.I)
BOMBER=re.compile('基[洛罗劳]夫|KIROV|ZEP',re.I)
NEG=r'(?:别|不要|不用|不让|不准|不许|不允许|禁止|不能|不可以|不可以再|不可|暂不|先不|不再|停止|暂停|取消|停下|停掉|中止|终止|不)'
OFFENSE=r'(?:攻击|进攻|出击|出动|总攻|开火|开打|动手|推进|出兵打|出兵进攻|上前|进军|冲锋|冲|压上|打|推|往前|乱动|乱跑|动|上|偷袭|轰炸|打仗|进犯|攻过去|发兵|进击|乱来|擅自行动)'
HOLD=re.compile(NEG+r'(?:给我|让你|你|你们|我方|全体|全部|全军|部队|主力|派兵|派部队|调兵|去|要|了|先|再|擅自|主动|继续|自行|随便|到处|乱|盲目|自己|私自|贸然|单独|独自|乱去|急着|急于|发动|发起|往前|出去|对外|向前|任何|进行|新的|一切|所有|自动|的|他妈)*'+OFFENSE+
                r'|等(?:待)?我(?:的)?(?:命令|指令|信号|口令|通知|说了算|让你|叫你)|按兵不动|原地(?:等|待命|别动|不动)|停止行动|全军停止|只守不攻|只(?:要|管)?防守|停攻|停火|停战|先防守|留在家里|进攻(?:先)?(?:停一下|停一停|暂停|停下|取消|先停)|(?:原地|先|全军|全体|部队|你)(?:停下|停手|待命|等着|别动)|(?:等我|等我的)(?:再打|再上|说进攻|说开火|开火|下令|发话)|没有我(?:的)?(?:命令|允许)|未经我(?:的)?(?:许可|同意)|防守为主别|^(?:停|停下|别动|不要动|待命|都停下|停手|守家|防守)$')
RESUME=re.compile(r'^(?:好[的吧]?|请|你们?|给我|那|行了|好了|现在|立刻|马上|都|可以|开始|允许|继续|恢复|重新|直接|发起|准备好就|全队|全体|所有人|全部|全军|大军|主力|让你|出发|向前|发动|再|自由|去|一起|跟我)*(?:进攻|攻击|总攻|出击|开打|进军|开火|打过去|打他|打对面|攻打|A上去|冲锋|冲|推过去|出动|打|上)(?:了|吧|啊|呀|去|起来|过去|对面|敌人|敌军|敌方|他们|他家|基地|左上|右上|左下|右下|中路|上路|下路|中间|的|家|[A-D][1-4])*$|^(?:解除(?:停攻|停火|待命|禁令|限制)|恢复自主(?:进攻|行动)|自由进攻|自由行动|听你指挥|你自己决定打不打)$',re.I)
RECALL=re.compile(r'^(?:快|赶紧|你们?|先|现在|立即|马上|给我|让|全军|所有人|全体|全部|主力|都|把|你的|部队|兵|坦克|全|往回)*(?:撤|撤兵|撤军|撤退|撤离|撤回(?:来|去|家|基地)?|回来|退回(?:来|去|家|基地)?|回防|回家|拉回来|拉回家|退回来|往回撤)(?:吧|啊|了|去)?$')
QUIET=re.compile(r'^(?:你|你们|全体|全军|我方)?(?:别|不要|不准|不用|不许|不能|禁止)(?:再|继续|给我|随便)?(?:停止|取消|暂停|撤|停火|停攻|停下|回防|等我)')
ECON={'queue','pause','cancel','place','repair','take_product','set_primary','harvest'}
# A stop cancels existing movement and attack commands. Native guard fire is still possible.
def directive(text):
    """Return the last clear order in a turn. Questions or reports never reopen combat."""
    t=re.sub(r'\s+','',text)
    if re.search(r'如果|假如|假设|比如|举例|上局|上一把|你说过|之前说|刚才说|还记得|[“”「」"]',t):
        return None
    result=None
    for clause in re.split(r'[，,。！!；;?？\n]+|然后|接着',t):
        if not clause or re.match(r'^(?:对面|对手|敌人|敌军|敌方|他们|我来|我自己|我先|我负责|我去|我方盟友)',clause):
            continue
        if QUIET.search(clause) or re.search('不是让你|没让你(?:停|撤)|我没说|没叫你(?:停|撤)|不让你停',clause):
            continue
        if re.search(r'(?:别|不要|不许|不能|禁止|不)(?:打(?:断|扰|字|折|算|开)|动(?:我|那|这|矿|产|员)|上(?:车|船|科技|限|飞机))',clause):
            continue
        if re.search('为什么|怎么|是否|你说|是不是|能不能|可以吗|了吗|要不要|有没有',clause) and not re.search('我说|我让|叫你|让你|告诉你|不是说了',clause):
            continue
        if re.fullmatch('(?:你们?|现在|我宣布)?解除(?:停攻|停火|待命|禁令|限制)(?:吧|了)?',clause) and not re.search('[?？吗呢]',t):
            result='go'
        elif HOLD.search(clause) or re.search('没(?:让|叫)你(?:进攻|攻击|出击|上|打)|不许你打',clause):
            result='stop'
        elif RECALL.fullmatch(clause):
            result='retreat'
        elif not re.search(r'[?？吗么呢]|应该|建议|要不要|说过|还没|等我|别|不让|不许|不要',t) and RESUME.fullmatch(clause):
            result='go'
    return result


class StandingOrders:
    def __init__(self,grid):
        self.direct=DirectOrders(grid)
        self.hold=''
        self.since=0
        self.stop_ids=set()
        self.retry_stop={}
        self.split_stop=set()
        self.rejected_once=set()
        self.issued=[]
        self.focus=''
        self.spy=False
        self.spy_code=''
        self.spy_id=self.target=None
        self.spy_status=''
        self.spy_frame=-1000
        self.allow_direct=False
        self.version=0
        self.reset=False
        self.last_order=''
        self.mid=0

    @property
    def reserved(self):
        return set(self.direct.reserved)|({self.spy_id} if self.spy_id else set())

    def _stop(self,mid,s,reason,preserve_direct=False):
        self.since=mid
        self.retry_stop.clear()
        self.split_stop.clear()
        self.rejected_once.clear()
        self.hold=reason
        self.stop_ids={u['id'] for u in s['objects'] if u.get('side')==0 and not u.get('shared')
            and u.get('hp',0)>0 and u.get('kind') in (0,1,2) and not u.get('bunker_id')
            and not u.get('constructing') and u.get('type') not in MINERS and u.get('type') not in MCVS
            and not ('mission' in u and 'moving' in u and u['mission'] is None and u['moving'] is None and u.get('target') is None)}
        self.reset=True
        self.spy=False
        self.spy_status=''
        self.spy_id=None
        self.allow_direct=False
        if not preserve_direct:self.direct.clear()

    def read(self,mid,text,s,assault=None):
        """Only the human row can change permissions. A specific mission never implies free attack."""
        t=text.strip()
        if SPY.search(t) and not re.search(r'防间谍|防止|反间谍|敌方间谍|敌人间谍|抓间谍|杀间谍|防.*间谍',t):
            self.focus='间谍'
        elif BOMBER.search(t):
            self.focus='基洛夫'
        elif focus:=explicit_focus(t,s):
            self.focus=focus
        cmd=directive(t)
        if cmd is None and isinstance(assault,tuple) and not re.search('别|不|禁止|假设|等你|等到|暂缓|问你',t):cmd='go'
        if cmd is None and assault in ('stop','retreat') and not re.search("取消任务|取消行动",t):cmd=assault
        # A finite attack-then-withdraw is one named objective.
        combo=bool(re.search('打死.*磁暴.*撤',t))
        if combo:
            cmd=None
        if cmd=='retreat' and re.search('工程师|工兵|偷车|偷基地|防空车|送兵|派辆车',t):
            cmd=None
        if cmd in ('stop','retreat'):
            self._stop(mid,s,'撤回后待命' if cmd=='retreat' else '停止主动进攻，原地待命')
            if cmd=='retreat':
                self.direct.receive(mid,'撤回来')
            elif self.direct.receive(mid,t) and self.direct.kind in ('kirov','shock'):
                self.direct.clear()
        elif cmd=='go':
            self.hold=''
            self.stop_ids.clear()
            self.direct.clear()
            self.reset=True
        elif self.direct.receive(mid,t):
            kind=self.direct.kind
            if kind in ('follow','come','retreat','direction','bridge'):
                self._stop(mid,s,'按玩家指定移动，禁止自主进攻',preserve_direct=True)
                cmd='stop'
            else:
                self.allow_direct=self.direct.kind in ('kirov','shock')
                cmd='task'
        elif SPY.search(t) and self.focus=='间谍' and not ASK.search(t) and not re.search(
                r'防|敌人派|对面派|别|不要|取消|不许|停止|撤销|我自己|上局|之前|假设|不是让',t) and re.search(
                r'派|去他|去对面|偷|渗透|潜入|送到|混进|进他',t):
            self.spy=True
            self.spy_id=self.target=None
            self.spy_frame=-1000
            self.spy_status='已接到间谍任务，核对本席位兵种'
            self.spy_code=self.agent_type(s)
            cmd='spy'
        elif self.spy and re.search(r'(?:取消|别派|不用|停止|撤回|不要派).*(?:渗透|间谍|特工|破坏者)',t):
            self.spy=False
            if self.spy_id:
                self.stop_ids.add(self.spy_id)
            self.spy_id=None
            self.spy_status='已取消间谍任务'
            cmd='task'
        if cmd:
            self.issued=[]
            self.mid=mid
            self.version+=1
            self.last_order=t[:112]
        return cmd

    def agent_type(self,s):
        owned={u['type'] for u in s['objects'] if u['side']==0 and u.get('hp',0)>0}
        offered={a['type'] for a in s.get('buildable',())}
        return next((t for t in AGENTS if t in owned),None) or next((t for t in AGENTS if t in offered),'')

    def spy_request(self,s):
        if not self.spy:return None
        self.spy_code=self.agent_type(s)
        if not self.spy_code:
            self.spy_status='当前没有可用或可生产的间谍类兵种，原因未确认'
            return None
        if any(u['side']==0 and u['type']==self.spy_code and u.get('hp',0)>0 for u in s['objects']):
            return None
        self.spy_status=f'间谍任务，优先补一名{self.spy_code}，出厂后派遣'
        return Request(self.spy_code,'Infantry',1)

    def _dispatch_spy(self,s,avoid):
        if not self.spy:return []
        code=self.spy_code or self.agent_type(s)
        candidates=[u for u in s['objects'] if u['side']==0 and u.get('hp',0)>0 and u['type']==code
                    and u.get('cell') and not u.get('shared') and u['id'] not in avoid]
        if self.spy_id and not any(u['id']==self.spy_id for u in candidates):
            self.spy_status='间谍已离开可控名单，未确认渗透结果'
            self.spy=False
            self.spy_id=None
            return []
        if not candidates:return []
        spy=next((u for u in candidates if u['id']==self.spy_id),candidates[0])
        self.spy_id=spy['id']
        rules=mo_rules()
        targets=[u for u in s['objects'] if u.get('kind')==3 and u['side']==2 and u.get('hp',0)>0
                 and u.get('cell') and not u.get('constructing') and not u.get('shared')
                 and rules.get(u['type'].lower(),{}).get('spyable')=='yes'
                 and not rules[u['type'].lower()].get('fakeof') and (not self.target or self.target==u['id'])]
        if not targets:
            self.spy_status='间谍已在场，未看见可直接渗透的敌方建筑'
            return []
        alarms=[(u['cell'],int(float(r.get('detectdisguiserange','7')))) for u in s['objects']
                if u['side']==2 and u.get('cell') and u.get('hp',0)>0 and not u.get('shared')
                and (r:=rules.get(u['type'].lower(),{})).get('detectdisguise')=='yes'
                and re.fullmatch(r'\d+(?:\.\d+)?',r.get('detectdisguiserange','7'))]
        target=min(targets,key=lambda u:(sum(dist(u['cell'],c)<=rad for c,rad in alarms),dist(spy['cell'],u['cell']),u['id']))
        if self.target and (spy.get('moving') or s['frame']-self.spy_frame<180):return []
        self.target=target['id']
        self.spy_status=f'{code}尝试渗透{target["type"]}，等待回执'
        self.spy_frame=s['frame']
        return [dict(op='capture',units=[self.spy_id],target=self.target)]

    def advance(self,s,reserved,limit=32):
        self.issued=[]
        if self.stop_ids:
            self.stop_ids.intersection_update(u['id'] for u in s['objects'] if u['side']==0
                                              and u.get('hp',0)>0 and not u.get('shared'))
            ids=sorted(self.stop_ids-self.split_stop)
            self.issued=[dict(op='stop',units=ids[i:i+64]) for i in range(0,min(limit*64,len(ids)),64)]
            # Isolate a repeatedly rejected passenger instead of pinning its whole group.
            eligible=[uid for uid in sorted(self.stop_ids & self.split_stop) if s['frame']>=self.retry_stop.get(uid,0)]
            for uid in eligible[:limit-len(self.issued)]:
                self.issued.append(dict(op='stop',units=[uid]))
            if self.issued:return self.issued
        self.issued=self.direct.advance(s,reserved=reserved,limit=min(8,limit),hold=bool(self.hold) and not self.allow_direct) if self.direct.active else []
        if len(self.issued)<limit:self.issued.extend(self._dispatch_spy(s,reserved))
        return self.issued

    def receipt(self,orders,ack,frame):
        self.direct.receipt(orders,ack,frame)
        for a,code in zip(orders,ack.get('statuses',())):
            if not any(a is action for action in self.issued):continue
            if a['op']=='stop' and code=='Ok':
                self.stop_ids.difference_update(a['units'])
            elif a['op']=='stop':
                self.split_stop.update(self.rejected_once.intersection(a['units']))
                self.rejected_once.update(a['units'])
                if len(a['units'])==1:self.retry_stop[a['units'][0]]=frame+48
            if a['op']=='capture' and self.spy_id in a['units']:
                self.spy_status='间谍渗透命令已受理，未确认成功' if code=='Ok' else '间谍命令被拒，等新情报重新核对'

    def context(self):
        parts=[]
        if self.hold:
            parts.append(f'玩家#{self.since} {self.hold}。仅玩家明确恢复进攻才能解除。可发展生产和就地自卫。')
        if self.stop_ids:parts.append(f'待确认停止{len(self.stop_ids)}人')
        if self.spy and self.hold:parts.append('玩家点名渗透，其他部队继续待命。')
        if self.direct.active and self.allow_direct and self.hold:parts.append('只允许本次明确点名的目标，其他部队继续待命。')
        if self.direct.status:parts.append(self.direct.status)
        if self.spy_status:parts.append(self.spy_status)
        if self.last_order:parts.append(f'最近指令#{self.mid} {self.last_order}')
        return ' '.join(parts)

    def final(self,orders,scouts,authorized=(),controllers=()):
        """Last gate after every producer. Whitelist by object identity, never model fields."""
        if not self.hold and not self.reserved and not self.issued:return orders,scouts
        trusted={id(a) for a in (*self.issued,*authorized)}
        taken=self.reserved|{i for a in self.issued for i in a.get('units',())}
        clean=[]; positions=[]; remap={}
        for pos,a in enumerate(orders):
            if id(a) not in trusted:
                if self.hold and a['op'] not in ECON:continue
                people=a.get('units',[])
                if taken.intersection(people):
                    free=[i for i in people if i not in taken]
                    if not free:continue
                    a=dict(a,units=free)
            if pos in scouts:positions.append(len(clean))
            remap[pos]=len(clean)
            clean.append(a)
        if len(clean)!=len(orders):
            for ctrl in controllers:
                if ctrl and ctrl.pending:
                    ctrl.pending={remap[i]:v for i,v in ctrl.pending.items() if i in remap}
        return clean,positions
