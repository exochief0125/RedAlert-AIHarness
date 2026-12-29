"""Player-directed field orders. Only fresh seat objects may receive real orders."""
import re
from math import dist
from statistics import median_low

from assault_roster import roster, assembly_points, airborne, is_naval
from column_route import surface, neighbors, connected
from raid_assets import ENGINEERS
from raid_target import TYPES

# Map-plane directions. VERA's row/column axes run diagonally on screen.
VECTORS = {
    '东': (1, -1), '西': (-1, 1), '南': (1, 1), '北': (-1, -1),
    '东北': (0, -1), '西北': (-1, 0), '东南': (1, 0), '西南': (0, 1),
}
DIR = re.compile(r'(?:朝|往|向|去)(东北|东南|西北|西南|东|西|南|北)(?:方向|面|边|方)?(?:走|移动|挪|去|靠|开|前进|撤|行军|$)')
LABEL = dict(follow='跟随玩家',come='靠拢玩家',retreat='撤回',direction='方向移动',
             bridge='过桥',kirov='基洛夫轰炸',hospital='占领医院',shock='清除磁暴兵后撤回')
HOSPITALS = {'CAFHOSP', 'CATHOSP'}


def _intent(text):
    text = re.sub(r'\s+', '', text.upper())
    if re.search(r'["“”「」]|比如|假如|如果|上局|之前说|我没让|不是让|假设|举例|刚才说|还记得', text):
        return None
    # A transport returning at the end of a raid is not a general recall.
    if re.search('工程师|工兵|偷车|偷基地|防空车|送兵|派辆车',text) and '医院' not in text:
        return None
    # An explicit order can follow a question ("听不懂吗？撤回来！").
    for t in reversed(re.split(r'[。!！；;]',text)):
        t = re.split('[?？]',t)[-1].strip('，,啊呀吧！!')
        if not t:
            continue
        if re.search(r'为什么|怎么|是否|能否|有没有|能不能|可不可以|[吗呢]|^(?:敌人|敌军|敌方|对面|对手|我先|我自己|我来)', t):
            continue
        if (re.search('磁暴(?:步)?兵',t) and re.search('打死|打掉|消灭|杀掉|干掉|清掉',t)
                and re.search(r'(?:再|然后|后|完|，|,).{0,4}撤',t) and not re.search('别|不|禁止|取消',t)):
            return 'shock', ''
        for c in reversed(re.split(r'[，,]',t)):
            c=re.sub(r'(?:不|不要|不准|不能|别)(?:主动)?(?:打人|开火|进攻|攻击|乱冲|冲锋)$','',c)
            if not c or re.search('不|别|禁止|取消|没让|没叫|暂缓|停止|撤销|^(?:我已|我要|我过|我撤|他们|对方|敌人|敌军|对面)',c):
                continue
            if re.search(r'造|生产|训练|建一|建个|放个|放一',c.replace('建造场','').replace('建造厂','')):
                continue
            if (re.search(r'基[洛罗劳]夫|KIROV|ZEP',c) and re.search(r'炸|轰|攻击|打掉|打击|拆',c)
                    and re.search(r'基地|建造场|建造厂|老家|主家|主城',c) and not re.search('炸我|打我|我方|我们|盟友|友军',c)):
                return 'kirov',''
            if '工程师' in c and '医院' in c and re.search('占|进|接管|拿下',c):
                return 'hospital',''
            if re.search(r'过(?:这|那|前面|一|座|大){0,4}桥(?!了)',c):
                return 'bridge',''
            match = DIR.search(c)
            if match:
                return 'direction', match[1]
            if re.search('跟(?:紧|随|着|上)?我|我旁边|我身边|贴着我|靠着我',c):
                return 'follow','海豹' if re.search('海豹.*跟.*我.*海豹',c) else ''
            if re.search('过来(?:集合|集结|帮我)?$|来我这|到我这|到我部队位置|过我这来|向我靠拢',c):
                return 'come',''
            if re.search(r'(?:撤回(?:来|去|基地|家)?|撤退|回防|回来|撤军|退回来|撤)$',c):
                return 'retreat',''
    return None


def _middle(group):
    return tuple(median_low(axis) for axis in zip(*(u['cell'] for u in group)))


def _active(u):
    return ((u.get('hp') or 0)>0 and u.get('cell') and not u.get('constructing')
            and not u.get('bunker_id') and not u.get('deployed')
            and not ('mission' in u and u['mission'] is None and u.get('moving') is None))


def _friend(s,origin,seals=False):
    """Pick an actual member near the human squad centre, never an AI ally."""
    human=(s.get('bot') or {}).get('human_house')
    friend=[u for u in s['objects'] if u.get('side')==1 and not u.get('computer_ally')
            and (human is None or u.get('owner') in (human,None))
            and (u.get('hp') or 0)>0 and u.get('cell') and u.get('kind') in (0,1)
            and not airborne(u) and not is_naval(u['type'])
            and (not seals or u['type']=='GHOST')]
    if not friend:
        return None
    # Prefer the player's fighting force over miners, idle MCVs or lone engineers.
    combat,_=roster({'objects':[dict(u,side=0,shared=False) for u in friend]})
    team=combat or friend
    middle=_middle(team)
    return tuple(min(team,key=lambda u:(dist(u['cell'],middle),dist(u['cell'],origin),u['id']))['cell'])


def _landing(s, origin):
    """Use connected, visible bridge deck cells and the opposing shore only."""
    tiles=surface(s,origin,56)
    decks={p for p,(_,kind) in tiles.items() if kind==2}
    if not decks:
        return None
    start=min(tiles,key=lambda p:(dist(origin,p),p))
    if dist(origin,start)>4:
        return None
    # Find the first accessible end. Don't cut across rivers between islands.
    pending=[start]
    reached={start}
    for p in pending:
        for q,_ in neighbors(p,tiles):
            if q not in reached and q not in decks:
                pending.append(q)
                reached.add(q)
    choices=[]
    while decks:
        span=[decks.pop()]
        for p in span:
            for q,_ in neighbors(p,tiles):
                if q in decks:
                    span.append(q)
                    decks.remove(q)
        bounds=[(min(p[i] for p in span),max(p[i] for p in span)) for i in range(2)]
        axis=max(range(2),key=lambda i:bounds[i][1]-bounds[i][0])
        low,high=bounds[axis]
        if low==high:
            continue
        for a,b,step in ((low,high,1),(high,low,-1)):
            for near in span:
                if near[axis]!=a:
                    continue
                before=list(near)
                before[axis]-=step
                before=tuple(before)
                if before not in reached or not connected(tiles[near],tiles[before]):
                    continue
                for far in span:
                    if far[axis]!=b:
                        continue
                    pos=far
                    land=None
                    for _ in range(5):
                        q=list(pos)
                        q[axis]+=step
                        q=tuple(q)
                        if q not in tiles or tiles[q][1]==2 or not connected(tiles[pos],tiles[q]):
                            break
                        pos=q
                        if tiles[q][1]==0:
                            land=q
                    if land:
                        choices.append((dist(origin,near),-dist(land,far),land))
    return min(choices)[-1] if choices else None


class DirectOrders:
    """One player mission. Timers throttle resends, never expire the instruction."""
    def __init__(self,grid):
        self.grid=grid
        self.mid=0
        self.clear()

    def clear(self):
        self.kind=''
        self.detail=''
        self.status=''
        self.reserved=set()
        self.goal=None
        self.target=None
        self.shocks={}
        self.origin=None
        self.members=None
        self.returning=False
        self.sent={}
        self.progress={}
        self.rejected={}
        self.probe_at=-1
        self.pending={}

    @property
    def active(self):
        return bool(self.kind)

    def receive(self,mid,text):
        if mid<=self.mid:
            return False
        intent=_intent(text)
        if not intent:
            return False
        self.clear()
        self.mid=mid
        self.kind,self.detail=intent
        self._note('等待核实部队与目标')
        return True

    def _note(self,body,done=False):
        text=f'#{self.mid} {LABEL[self.kind]}{self.detail}｜{body}'
        if done:
            self.clear()
        self.status=text
        return []

    def _commands(self,team,op,dest,limit):
        """Split failed groups on retry. Never interrupt a progressing march."""
        groups={}
        for u in team:
            i=u['id']
            pos=tuple(u['cell'])
            prev=self.sent.get(i)
            if prev and prev[0]==op and prev[1]==dest:
                if self.frame-prev[2]<96:
                    continue
                if op=='move':
                    if pos!=self.progress[i][0]:
                        self.progress[i]=(pos,self.frame)
                    if self.frame-self.progress[i][1]<240:
                        continue
                elif u.get('target')==dest or self.frame-prev[2]<192:
                    continue
            failures,deadline=self.rejected.get(i,(0,0))
            if deadline<=self.frame:
                groups.setdefault(failures,[]).append(i)
        result=[]
        for failures,ids in sorted(groups.items()):
            cap=max(1,64>>min(failures,6))
            for base in range(0,len(ids),cap):
                if len(result)>=limit:
                    return result
                chunk=ids[base:base+cap]
                a=dict(op=op,units=chunk)
                if op=='move':
                    a['cell']=list(dest)
                else:
                    a['target']=dest
                result.append(a)
                for i in chunk:
                    self.sent[i]=(op,dest,self.frame)
                    self.progress[i]=(self.pos[i],self.frame)
                    self.pending[i]=self.sent[i]
        return result

    def receipt(self,orders,ack,frame):
        statuses=(ack or {}).get('statuses') or []
        for n,a in enumerate(orders):
            action=(a['op'],tuple(a['cell']) if a.get('cell') else a.get('target'),frame)
            for i in a.get('units',()):
                if self.pending.get(i)!=action:
                    continue
                del self.pending[i]
                if n<len(statuses) and statuses[n]=='Ok':
                    self.rejected.pop(i,None)
                else:
                    count=self.rejected.get(i,(0,0))[0]+1
                    self.rejected[i]=(count,frame+min(80,8*count))
                    self.sent.pop(i,None)
        if self.active and self.rejected:
            self._note(f'{len(self.rejected)}人指令未获接受，拆组重试')

    def advance(self,s,reserved=(),limit=8,hold=False):
        if not self.active:
            return []
        self.frame=s['frame']
        live={u['id']:u for u in s['objects'] if (u.get('hp') or 0)>0 and u.get('cell')}
        own={i:u for i,u in live.items() if u.get('side')==0 and not u.get('shared')}
        self.pos={i:tuple(u['cell']) for i,u in own.items()}
        unavailable=set(reserved)
        self.reserved.clear()
        if self.kind in ('kirov','shock') and hold and not self.returning:
            return self._note('停攻令生效，未派出攻击')
        if self.kind=='hospital':
            force=[u for i,u in own.items() if i not in unavailable and u['type'] in ENGINEERS and _active(u)]
        else:
            eligible,_=roster(s,unavailable)
            force=[u for u in eligible if _active(u) and not is_naval(u['type']) and
                   (u['type']=='ZEP' if self.kind=='kirov' else
                    u['kind'] in (0,1) and not airborne(u))]
            if self.detail=='海豹':
                force=[u for u in force if u['type']=='GHOST']
        if self.members is not None:
            force=[u for u in force if u['id'] in self.members]
        if self.target and not self.returning:
            uid,owner,code=self.target
            obj=live.get(uid)
            if self.kind=='hospital' and obj and obj['side'] in (0,1):
                return self._note('医院已归我方或队友，任务结束',True)
            if (not obj or obj.get('type')!=code or obj.get('owner')!=owner or
                    (self.kind=='shock' and obj.get('shared')) or
                    (obj['side']!=2 and not (self.kind=='hospital' and obj['side']==3))):
                if self.kind!='shock':
                    return self._note('原目标已失去视野、消失或变更归属，未转攻其他目标',True)
                # Only finish the initially observed enemy squad. Don't chase
                # a replacement platoon across the map instead of withdrawing.
                remaining=[u for i,code in self.shocks.items() if (u:=live.get(i))
                           and u['side']==2 and u.get('owner')==owner
                           and u['type']==code and not u.get('shared')]
                if remaining:
                    obj=remaining[0]
                    self.target=(obj['id'],owner,obj['type'])
                else:
                    self.returning=True
                    self.goal=None
        if not force:
            if self.members is not None and not self.members.intersection(own):
                return self._note('本次出动人员已不在场，任务结束',True)
            return self._note({'kirov':'没有可调动的基洛夫，等待已有产线交付',
                               'hospital':'尚无空闲工程师'}.get(self.kind,'未发现可调动的地面作战单位'))
        if self.members is None and self.kind!='follow':
            self.members={u['id'] for u in force}
        self.reserved={u['id'] for u in force}
        center=_middle(force)
        limit=min(32,max(limit,0))
        if self.kind in ('kirov','hospital','shock') and not self.returning:
            if not self.target:
                if self.kind=='kirov':
                    sites=[u for u in live.values() if u.get('kind')==3 and u['side']==2
                           and u['type'] in TYPES['yard'] and not u.get('constructing')]
                elif self.kind=='hospital':
                    sites=[u for u in live.values() if u.get('kind')==3 and u['side'] in (2,3)
                           and u['type'] in HOSPITALS and not u.get('shared') and not u.get('constructing')]
                else:
                    sites=[u for u in live.values() if u.get('kind')==0 and u['side']==2
                           and u['type'] in ('SHK','SHOCK') and not u.get('shared')]
                if not sites:
                    return self._note({'kirov':'尚未发现敌军建造场，等待目标，不盲炸',
                                       'hospital':'没有可见且可占领的医院',
                                       'shock':'未看到可锁定的磁暴兵，未攻击'}[self.kind])
                obj=min(sites,key=lambda u:(bool(u.get('shared')),dist(center,u['cell']),u['id']))
                self.target=(obj['id'],obj.get('owner'),obj['type'])
                if self.kind=='shock':
                    self.origin=center
                    self.shocks={u['id']:u['type'] for u in sites if u.get('owner')==obj.get('owner')
                                 and dist(u['cell'],obj['cell'])<=4}
            if self.kind=='kirov' and obj.get('shared'):
                self._note('队友发现敌方建造场，基洛夫接近侦察，亲眼确认后再轰炸')
                return self._commands([u for u in force if dist(u['cell'],obj['cell'])>4],
                                      'move',tuple(obj['cell']),limit)
            if obj.get('shared'):
                return self._note('目前只有共享视野，不下达目标攻击')
            op='attack'
            if self.kind=='hospital':
                force=[min(force,key=lambda u:(dist(u['cell'],obj['cell']),u['id']))]
                self.members=self.reserved={force[0]['id']}
                op='capture'
            count=sum(u.get('target')==obj['id'] for u in force)
            desc='占领' if op=='capture' else '攻击'
            self._note(f'指定{desc}{obj["type"]} #{obj["id"]}，已锁定{count}/{len(force)}')
            return self._commands(force,op,obj['id'],limit)
        if self.kind=='direction':
            if self.goal is None:
                dx,dy=VECTORS[self.detail]
                tiles=surface(s,center,16)
                for length in range(9,0,-1):
                    xy=(center[0]+dx*length,center[1]+dy*length)
                    if not all(0<=n<512 for n in xy):
                        continue
                    if self.grid and self.grid.raw(self.grid.percent(xy))!=list(xy):
                        continue
                    if not tiles or (xy in tiles and tiles[xy][1]==0):
                        self.goal=xy
                        break
                if self.goal is None:
                    return self._note('该方向未找到可走的落点')
        elif self.kind=='bridge':
            if self.goal is None:
                if self.frame>=self.probe_at:
                    self.goal=_landing(s,center)
                    self.probe_at=self.frame+48
                if self.goal is None:
                    return self._note('视野里没有可确认通往对岸的完整桥段，等待侦察')
        elif self.goal is None or self.kind=='follow':
            anchor=_friend(s,center,self.detail=='海豹')
            if not anchor and (self.kind=='retreat' or self.returning):
                anchor=self.origin or min(assembly_points(s),key=lambda c:dist(c,center),default=None)
            if not anchor:
                return self._note('尚未看到真人队友部队，等待可确认的位置')
            if self.goal is None or dist(anchor,self.goal)>=4:
                self.goal=tuple(anchor)
        radius=5 if self.kind=='follow' else 1 if self.kind=='direction' else 3
        need=[]
        for u in force:
            # A soldier passing close to the player on an earlier attack route
            # still needs a new order, even when inside the arrival radius.
            previous=u.get('destination')
            leaving=(previous and dist(previous,self.goal)>radius+2 and u.get('moving'))
            if dist(u['cell'],self.goal)>radius or leaving or (u.get('target') and u['id'] not in self.sent):
                need.append(u)
        if not need and self.kind!='follow':
            return self._note(f'{len(force)}人已到达指定位置',True)
        action='撤回中' if self.returning else '跟随中' if self.kind=='follow' else '移动中'
        self._note(f'{action}，到位{len(force)-len(need)}/{len(force)}，目标{list(self.goal)}')
        return self._commands(need,'move',self.goal,limit)
