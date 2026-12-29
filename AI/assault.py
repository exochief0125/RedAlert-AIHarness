"""Seat-level assault: select from the full observation, never from the short model roster."""
from collections import Counter,defaultdict
from math import dist
import re

from air_sortie import awaiting_reload,strike_candidate
from assault_roster import roster,is_naval
from battle_map import region
from mission_intel import YARDS
from player_intent import destination

ALL = re.compile(r'全体|全军|全员|全兵|全队|全上|全都|全力|总攻|倾巢|梭哈|所有(?:的)?(?:人|部队|战斗|战力|兵|单位|军队|兵力)|全部(?:部队|兵力|出动|压|进攻|都|上|冲|攻击|派)|一波推')
PUSH = re.compile(r'进攻|攻击|出击|出动|冲|压上|压过去|上啊|全上|都上|打过去|打他|打对面|全军上|全体上|打敌|往前|总攻|推|梭哈|攻打|A上|A过|A到|派出去|派出|出兵打|强攻|开打')
CANCEL = re.compile(r'取消(?:全军|全体|总攻|进攻|攻击|行动|任务)|停止(?:全体|全军|进攻|攻击|总攻)|撤退|撤军|回防|别进攻|不要进攻|停止推进')


def assault_command(text):
    t=re.sub(r'\s+','',text.upper()).strip('。！!')
    if re.search(r'没让|没有让|不是让|并非要|还没叫|没叫|(?:别|不要|不许|不用|不)(?:再|先|急着)?(?:取消|撤|回防|停止)|[?？吗呢]|为什么|怎么|假如|如果|例如|比如|上局|之前|上一次|刚才|上次|你说|我说|你觉得|“|”',t):
        return None
    if CANCEL.search(t):
        return 'retreat' if re.search(r'撤退|撤军|回防',t) else 'stop'
    if re.search(r'不要|不用|先别|别让|别全|停止|取消|禁止|不能|不许|别再|留守|留一|等我|等到|防止|小心|敌军要|^(?:对面|敌方|敌人|他们|对方|敌军)(?!基地)',t):
        return None
    if ALL.search(t) and PUSH.search(t):
        return ('go',destination(t))
    return None


def chunks(ids):
    for start in range(0,len(ids),64):
        yield ids[start:start+64]


class Assault:
    def __init__(self,mid,where,grid):
        self.where=where
        self.mid=mid
        self.grid=grid
        self.start=None
        self.last=None
        self.home=None
        self.objective=None
        self.fallback=None
        self.visited=set()
        self.members=set()
        self.sent={}
        self.moved=set()
        self.stopped=set()
        self.status=f'#{mid} 全体进攻｜核对全军'
        self.cancel=''
        self.done=False
        self.tally={}

    def receipt(self,orders,ack,frame):
        # A rejected batch (e.g. one member just died) never started. Redo
        # its surviving members on the next observation without delaying
        # later batches or resending the batches VERA did accept.
        statuses=ack.get('statuses') or []
        for i,a in enumerate(orders):
            if i<len(statuses) and statuses[i]=='Ok':
                continue
            if self.cancel and frame==self.last and a['op'] in ('move','stop'):
                rejected=self.stopped.intersection(a.get('units',()))
                if rejected:
                    self.stopped.difference_update(rejected)
                    self.done=False
                    self.status=f'#{self.mid} 回防未确认，重试{len(rejected)}人'
                continue
            if a['op'] not in ('attack_move','attack'):
                continue
            for uid in a.get('units',()):
                if uid in self.sent and self.sent[uid][0]==frame:
                    del self.sent[uid]

    def aim(self,s,book,enemies,avoid):
        if self.where and not self.grid:
            return None
        alive={u['id']:u for u in s['objects'] if u.get('hp',0)>0}
        if self.objective:
            current=alive.get(self.objective['id'])
            if (current and current['side']!=2 or self.objective['id']==avoid or
                not current and self.objective['id'] not in book.contacts):
                self.objective=None
        if not self.objective:
            for kind in ('yard','factory','barracks','refinery','tech','power'):
                obj=book.choose(s,kind,self.where,self.home)
                if obj and obj['id']!=avoid:
                    self.objective=obj
                    break
        if self.objective:
            return self.objective['cell']
        if self.where:
            return self.grid.raw(list(self.where))
        if enemies:
            obj=min(enemies,key=lambda o:(o['kind']!=3,dist(o['cell'],self.home),o['id']))
            return obj['cell']
        if not self.fallback and self.grid:
            self.fallback=book.scout_cell(s,(),self.home,self.visited)
            if not self.fallback:
                x,y=self.grid.percent(self.home)
                self.fallback=self.grid.raw([100-x,100-y])
        return self.fallback

    def advance(self,s,book,busy,avoid=None,limit=32):
        frame=s['frame']
        if self.done or self.last==frame or limit<=0:
            return []
        self.last=frame
        if self.start is None:
            self.start=frame
        book._sync(s)
        army,excluded=roster(s,busy)
        own={u['id']:u for u in army}
        if self.cancel:
            ids=sorted((self.members & own.keys())-self.stopped)
            orders=[]
            for group in chunks(ids):
                if len(orders)>=limit:
                    break
                if self.cancel=='retreat' and self.home:
                    orders.append(dict(op='move',cell=self.home,units=group))
                else:
                    orders.append(dict(op='stop',units=group))
                self.stopped.update(group)
            self.done=not (set(ids)-self.stopped)
            self.status=f'#{self.mid} 已下令'+('回防' if self.cancel=='retreat' else '停止总攻')
            return orders
        if not army:
            self.status=f'#{self.mid} 总攻｜等待可作战部队'
            self.done=bool(self.sent) or frame-self.start>900
            return []
        if not self.home:
            self.home=next((u['cell'] for u in s['objects'] if u['side']==0 and u['type'] in YARDS),army[0]['cell'])
        self.members=set(own)
        foes=[u for u in s['objects'] if u.get('hp',0)>0 and u['side']==2 and u['id']!=avoid]
        aim=self.aim(s,book,foes,avoid)
        if not aim:
            self.status=f'#{self.mid} 总攻｜等待目标位置'
            return []
        targets=[u for u in foes if not u.get('shared') and
                 (not self.where or region(self.grid.percent(u['cell']))==region(self.where))]
        visible=min(targets,key=lambda u:(dist(aim,u['cell']),u['kind']!=3,u['id']),default=None)
        strikes={}
        sea=None
        if any(is_naval(u['type']) for u in army):
            water=[p[:2] for p in (s.get('survey') or {}).get('terrain',()) if len(p)>9 and p[9]==1 and not p[6]]
            sea=min(water,key=lambda pt:dist(pt,aim),default=None)
        # Use fresh, delayed and stuck buckets. A lost receipt or many
        # stragglers must not starve units beyond the first mailbox.
        groups=defaultdict(list)
        orders=[]
        waiting=Counter()
        committed=set()
        for uid,u in own.items():
            prior=self.sent.get(uid)
            cell=u['cell']
            if u['kind']==2:
                code=u['type']
                if code not in strikes:
                    strikes[code]=min((o for o in targets if strike_candidate(code,o)),
                        key=lambda o:(dist(aim,o['cell']),o['kind']!=3,o['id']),default=None)
                target=strikes[code]
                if awaiting_reload(u) or not target:
                    waiting['飞机待补弹或锁敌']+=1
                    continue
                op,value='attack',target['id']
            elif is_naval(u['type']):
                if visible and (is_naval(visible['type']) or u.get('CanFireAtTarget') and u.get('target')==visible['id']):
                    op,value='attack',visible['id']
                elif sea:
                    op,value='attack_move',tuple(sea)
                else:
                    waiting['舰艇待航路']+=1
                    continue
            else:
                op,value='attack_move',tuple(aim)
            if prior:
                sent,here,previous,attempts=prior
                dt=frame-sent
                progress=dist(cell,here)>=1
                firing=bool(u.get('target') and u.get('target')!=avoid)
                if progress or firing or (u.get('moving') and dt>8):
                    self.moved.add(uid)
                arrived=dist(cell,aim)<=7
                if firing or arrived or (progress and u.get('moving')):
                    committed.add(uid)
                if firing or u.get('moving') and dt<180 or (dt<72 and previous==value):
                    continue
                # Keep ground units on attack-move so each weapon can pick
                # a valid target (e.g. mind control cannot attack a yard).
                if dt<(180 if arrived else 72) and previous==value:
                    continue
                if not progress and not arrived and op=='attack_move' and not is_naval(u['type']) and attempts%3==2:
                    # Get a congested formation clear of a factory mouth before
                    # issuing the final advance again. Use observed passability.
                    cells=[p[:2] for p in (s.get('survey') or {}).get('terrain',())
                           if len(p)>8 and not p[6] and p[7 if u['kind']==0 else 8]==1 and 2<=dist(cell,p[:2])<=10]
                    if cells:
                        value=tuple(min(cells,key=lambda pt:dist(pt,aim)))
            groups[(bool(prior),op,value)].append(uid)
        for (_,op,value),ids in sorted(groups.items(),key=lambda row:row[0][0]):
            for group in chunks(ids):
                if len(orders)>=limit:
                    break
                a=dict(op=op,units=group)
                if op=='attack':
                    a['target']=value
                else:
                    a['cell']=list(value)
                orders.append(a)
                for uid in group:
                    prior=self.sent.get(uid)
                    self.sent[uid]=(frame,tuple(own[uid]['cell']),value,prior[3]+1 if prior else 1)
        total=len(army)
        sent=len(self.members & self.sent.keys())
        seen=len(self.members & self.moved)
        self.tally=dict(在场战力=total,已发令=sent,已见移动或交战=seen,当前推进交战或抵达=len(committed),
                        暂待=dict(waiting),未编入=excluded,目标原生格=list(aim))
        place=self.grid.percent(aim) if self.grid else aim
        skipped='、'.join(k+str(n) for k,n in (dict(waiting)|excluded).items())
        self.status=f'#{self.mid} 全体进攻→{place}｜已发{sent}/{total}，实动或交战{seen}'+('；'+skipped if skipped else '')
        if aim==self.fallback and any(dist(u['cell'],aim)<5 for u in army):
            self.visited.add(tuple(aim))
            self.fallback=None
        # A single attack wave. Follow the entire army through the march,
        # including reinforcements; never leave the seat permanently locked.
        if frame-self.start>=5400:
            self.status+='，本轮结束，余部交回战术层'
            self.done=True
        return orders
