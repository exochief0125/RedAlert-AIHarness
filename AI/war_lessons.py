"""Bounded, seat-visible evidence from a sortie. Never persist cells or object IDs."""
from bisect import bisect_left
from collections import Counter
from math import dist
import re
from defense_layout import GUNS
from raid_target import TYPES

CODE = re.compile(r'[A-Z][A-Z0-9_]{0,23}')
REASONS = {'兵力损失过大','目标守军过强','关键兵种不足','队形分散或推进受阻',
           '基地遇袭','缺防空掩护','编队已不在场','目标已失效','产线失联后整队'}
TACTICS = {'两翼夹击','先歼敌群','突袭薄弱点','稳步推进'}
JOBS = {'反步兵','反装甲','攻城','防空','心灵支援','磁控与飞碟'}
PRODUCTION = TYPES['factory']|TYPES['barracks']|TYPES['yard']|{'GAAIRC','NAAIR','YAAIRF'}
PHASES={'集结','推进','攻坚'}


def _quality(src,n):
    """Carry only bounded numbers from the mustering snapshot. Never save positions or orders."""
    if not isinstance(src,dict) or type(n)!=int or not 0<n<10000 or src.get('人数')!=n:
        return {}
    maxima={'人数':n,'前排装甲':n,'地面车辆':n,'轻装占比':100,'实血率':100,
            '前排有效血量':100000000,'建议人数':10000,'目标战力':10000}
    out={k:src[k] for k,limit in maxima.items() if type(src.get(k))==int and 0<=src[k]<=limit}
    if not {'人数','前排装甲','轻装占比'}<=out.keys() or out['前排装甲']>out.get('地面车辆',n):
        return {}
    if type(src.get('折算战力')) in (float,int) and 0<src['折算战力']<=n*3:
        out['折算战力']=round(src['折算战力'],1)
    return out


class Campaign:
    """One sample per tactical observation, not per frame and not per kill."""
    def __init__(self):
        self.counts=Counter()
        self.previous=-1

    def observe(self,f,p):
        if f<=self.previous:
            return
        self.previous=f
        own=p.get('我方数量') or {}
        lane=(p.get('工厂和可放位置') or {}).get('Vehicle') or {}
        if (p.get('资金') or 0)>=45000 and lane.get('queued',0)>=3 and not lane.get('ready') and not lane.get('paused'):
            self.counts['资金足且车辆排队']+=1
            if sum(own.get(t,0) for t in TYPES['factory']) in (1,2):
                self.counts['其中至多两座车厂']+=1
        forces=p.get('混编与出击') or {}
        wave=forces.get('主力')
        if not any(v.get('type') in PRODUCTION and v.get('hp',0)>0
                   for v in p.get('已发现敌基地',()) if isinstance(v,dict)):
            if (not self.counts['发现敌产线'] and forces.get('公开出生候选_尚未探明')
                    and isinstance(wave,dict) and wave.get('阶段') in ('推进','攻坚')):
                self.counts['产线首次发现前盲攻观测']+=1
            return
        if not self.counts['发现敌产线']:
            self.counts['首次观测敌产线帧']=f
        self.counts['发现敌产线']+=1
        if not isinstance(wave,dict) or wave.get('阶段') not in ('推进','攻坚','集结'):
            return
        target=wave.get('目标')
        if not isinstance(target,list) or not target:
            return
        self.counts['有主攻目标']+=1
        initial=self.counts['有主攻目标']<=20
        if target[0] in PRODUCTION:
            self.counts['瞄准产线']+=1
            if initial:
                self.counts['前20次瞄准产线']+=1
        area=wave.get('作战区') or []
        if isinstance(area,list) and area and '机动群' in str(area[0]):
            self.counts['主攻机动区']+=1
            if initial:
                self.counts['前20次主攻机动区']+=1


def scout_note(stats):
    c=stats.get('执行对照') or {}
    n=c.get('产线首次发现前盲攻观测',0)
    if n>=6:
        seen=c.get('首次观测敌产线帧')
        end=f'，F{seen}才观测到敌产线' if seen else '，记录内始终未见敌产线'
        return (f'{n}次推进或攻坚观测仍有未探明出生候选且未见敌产线'+end,
                '尽早派侦察机或小队绕侧探出生候选，看见产线才算找到生产区')


def campaign_note(stats):
    c=stats.get('执行对照') or {}
    n=c.get('有主攻目标',0)
    m=c.get('主攻机动区',0)
    prod=c.get('瞄准产线',0)
    if n>=25 and c.get('前20次主攻机动区',0)>=10 and c.get('前20次瞄准产线',0)<10:
        later=n-20
        focus=prod-c.get('前20次瞄准产线',0)
        return (f"已见敌产线，前20次主攻观测中{c['前20次主攻机动区']}次主攻机动区，之后{later}次有{focus}次瞄准产线",
                '遇游兵分兵拦截，主力锁定产区，避免重复转向')
    if n>=5 and m>=3 and 2*m>=n and 2*prod<n:
        return (f'已见敌产线且有主攻的{n}次观测，{m}次主攻机动区，{prod}次瞄准产线',
                '守住基地后锁定一处生产区，护卫沿途清敌，未探通先引路')
    return None


def _top(counts, n=4):
    return dict(Counter({t:v for t,v in counts.items() if isinstance(t,str)
                         and CODE.fullmatch(t) and type(v)==int and 0<v<10000}).most_common(n))


class Sortie:
    """Track one wave from muster to withdrawal, including contacts during model latency."""
    def __init__(self,s,wave):
        # The formation keeps its identity while reserve batches join the rally.
        # Snapshot the roster by ID so repeat observations cannot double count.
        self.formation=wave.types
        self.roster=dict(wave.types)
        self.start=s['frame']
        self.cash=s.get('money')
        self.key=s.get('session'),s.get('house')
        self.active=set(wave.members)
        self.foes={}
        self.under_fire={}
        self.damaged={}
        self.peak=Counter()
        self.losses={}
        self.kills={}
        self.low=self.outage=False
        self.methods=set()
        self.last=self.start

    def observe(self,s,wave,changes):
        now=s['frame']
        joined=wave.members-self.roster.keys()
        self.roster.update({i:wave.types[i] for i in joined})
        self.active.update(joined)
        self.last=now
        self.low |= s.get('money')==0
        power=s.get('power')
        self.outage |= bool(power and power[0]<power[1])
        front=wave.front
        if front:
            if front.wings:
                self.methods.add('两翼夹击')
            if front.pivot:
                self.methods.add('先歼敌群')
            center=front.area['center']
            line=front.line
        else:
            center=wave.target['cell']
            line=None
        # Only observed enemy units qualify for kill attribution. Keep one
        # snapshot of IDs, since a kill normally removes its subject immediately.
        seen={}
        health={}
        focused=set()
        nearby=Counter()
        for u in s.get('objects',()):
            if (u.get('side')==0 and u['id'] in self.active and u.get('target')
                    and (u.get('TargetInRange') or u.get('CanFireAtTarget'))):
                focused.add(u['target'])
            if u.get('side')!=2 or not u.get('cell'):
                continue
            t=u['type']
            seen[u['id']]=t
            hp=u.get('hp')
            if type(hp)==int:
                health[u['id']]=hp
                if (u['id'] in self.under_fire and self.foes.get(u['id'])==t
                        and hp<self.under_fire[u['id']]):
                    self.damaged[u['id']]=t
            if dist(u['cell'],center)<=18 or line and dist(u['cell'],line)<=17:
                nearby[t]+=1
        self.peak |= nearby
        for e in changes:
            if e.get('kind')!='killed' or not self.start<e['frame']<=now:
                continue
            victim=e['unit']
            if victim in self.active:
                self.losses[victim]=self.roster[victim]
            elif e.get('other') in self.active and victim in self.foes:
                self.kills[victim]=self.foes[victim]
        # The standard offline mailbox forwards own-house deaths only. A
        # health drop on a target in range is evidence of pressure, never
        # credit for the damage or a claimed kill. No interpolation over fog.
        self.under_fire={i:health[i] for i in focused if i in health}
        self.foes=seen
        self.active=set(wave.members)

    def finish(self,s,summary):
        reason=summary.get('原因')
        tactics=sorted(self.methods) or [summary.get('战法')]
        out=dict(frame=s['frame'],持续帧=s['frame']-self.start,出发=len(self.roster),
                 剩余=summary['出发与剩余'][1],编成=_top(Counter(self.roster.values())),
                 战区可见峰值=_top(self.peak,8),战法=[m for m in tactics if m in TACTICS],
                 原因=reason if reason in REASONS else '未判明',
                 确认损失=len(self.losses),损失型号=_top(Counter(self.losses.values())),
                 锁定期间可见掉血目标=_top(Counter(self.damaged.values())),
                 曾断资=self.low,曾缺电=self.outage)
        if self.kills:
            out.update(确认击毁=len(self.kills),击毁型号=_top(Counter(self.kills.values())))
        for key in ('同区累计受挫','出发远炮'):
            if key in summary:
                out[key]=summary[key]
        if summary.get('结束阶段') in PHASES:
            out['结束阶段']=summary['结束阶段']
        if quality:=_quality(summary.get('兵力质量'),out['出发']):
            out['兵力质量']=quality
        if type(self.cash)==int and type(s.get('money'))==int:
            out['出发和撤回资金']=[self.cash,s['money']]
        return out


def update(tracker,s,wave,changes):
    """An explicit player takeover or a timeline change discards the unfinished wave."""
    now=s['frame']
    if (tracker and (tracker.key!=(s.get('session'),s.get('house')) or now<tracker.last
                     or tracker.formation is not getattr(wave,'types',None))):
        tracker=None
    end=wave.lessons and wave.lessons[-1]['frame']==now
    marching=wave.members and wave.phase in ('集结','推进','攻坚')
    if not marching and not (end and tracker):
        return None,None
    if not tracker:
        tracker=Sortie(s,wave)
    tracker.observe(s,wave,changes)
    if end:
        return None,tracker.finish(s,wave.lessons[-1]['summary'])
    return tracker,None


def factor(wd):
    try:
        n=int((wd/'money-factor.txt').read_text(encoding='utf-8-sig'))
        if 1<=n<=10:
            return n
    except (OSError,ValueError):
        pass


class Opening:
    """Keep the first group pressure on our own buildings, even without a sortie.

    Four contacts distinguish a group from a scout. The two reporting paths
    overlap; never add their counts or borrow defenders from a later frame.
    """
    buildings={'兵营':TYPES['barracks'],'车厂':TYPES['factory'],'炮塔':GUNS}

    def __init__(self):
        self.seen={}
        self.placed={}
        self.contacts=[]
        self.pre=[]

    def landed(self,frame,product):
        for name,types in self.buildings.items():
            if product in types:
                self.placed.setdefault(name,frame)

    def _contact(self,frame,plan):
        if type(n:=plan.get('基地附近地面主攻人数'))==int:
            self.pre.append((frame,n))
        alarms=(plan.get('基地态势') or {}).get('受压_区域设施来向敌兵估计可应对火力',())
        types=Counter()
        covered=0
        for row in alarms:
            if (len(row)==5 and str(row[0]).startswith('我') and row[2] in ('步','车','空')
                    and type(row[3])==type(row[4])==int and row[3]>0):
                types[row[2]]+=row[3]
                covered+=row[4]
        if sum(types.values())<4:
            return
        sample=dict(帧=frame,邻近威胁下限=sum(types.values()),威胁类别=dict(types),可应对火力估计=covered)
        if type(n)==int:
            sample['附近地面主攻']=n
        lines=plan.get('兵营与战车厂')
        if isinstance(lines,list) and len(lines)==2 and all(type(i)==int for i in lines):
            sample.update(兵营=lines[0],车厂=lines[1])
        return sample

    def observe(self,frame,p):
        own=p.get('我方数量') or {}
        present={k:sum(own.get(t,0) for t in types) for k,types in self.buildings.items()}
        for key,value in present.items():
            if value:
                self.seen.setdefault(key,frame)
        plan=p.get('混编与出击') or {}
        sample=self._contact(frame,plan)
        defense=(p.get('防御态势') or {}).get('主基地',{})
        total=sum((defense.get('邻近可见威胁数') or {}).values())
        if not sample and total<4:
            return
        sample=sample or dict(帧=frame)
        if own:
            sample.update(present)
        if type(n:=plan.get('基地附近地面主攻人数'))==int:
            sample['附近地面主攻']=n
        if total>=4:
            sample['主基地威胁下限']=total
        if '各向炮塔数' in defense:
            sample['主基地炮塔']=sum(defense['各向炮塔数'].values())
        # The lockable target list is truncated. Only describe nearby entries
        # explicitly present in that list, never the map-wide enemy inventory.
        yard=next((u[2:4] for u in p.get('我方',()) if len(u)>=4 and u[1] in TYPES['yard']),None)
        if yard:
            nearby=Counter(u[1] for u in p.get('可锁定敌方ID型号坐标血量',())
                           if len(u)>=5 and u[4]>0 and dist(u[2:4],yard)<=24)
            if nearby:
                sample['基地附近可见敌型样本']=_top(nearby)
        self.contacts.append(sample)

    def finish(self,records):
        out=dict(首次在场观测帧=self.seen,首次落地帧=self.placed)
        first=next(iter(self.contacts),None)
        last=-1
        for record in records:
            f=record.get('frame')
            if type(f)!=int or f<last:
                return out
            last=f
            if first and f>=first['帧']:
                break
            alarm=self._contact(f,record.get('plan') or {})
            if alarm:
                first=alarm
                break
        if not first:
            return out
        out['首次压家']=first
        prior=[(n,f) for f,n in self.pre if f<first['帧']]
        if prior:
            n,f=max(prior)
            out['压家前附近地面主攻峰值']=dict(帧=f,人数=n)
        # A later tactical packet may cover more directions than a field alarm.
        follow=next((s for s in self.contacts if s.get('主基地威胁下限')
                     and first['帧']<=s['帧']<=first['帧']+1800),None)
        if follow:
            out['主基地防守观测']=follow
        return out


def _legacy(rows):
    """Old logs prove formation size and withdrawal, never kills or deaths."""
    start=None
    last=-1
    result=[]
    for row in rows:
        frame=row.get('frame')
        if type(frame)!=int or frame<last:
            return []
        last=frame
        plan=(row.get('plan') or {}).get('主力')
        if not isinstance(plan,dict):
            start=None
            continue
        phase=plan.get('阶段')
        count=plan.get('兵力')
        if type(count)!=int:
            start=None
        elif phase=='集结' and not start:
            target=plan.get('目标')
            if isinstance(target,list) and target and isinstance(target[0],str) and CODE.fullmatch(target[0]):
                start=dict(出发=count,旧目标型号=target[0],
                           分工={k:n for k,n in plan.get('分工',{}).items()
                               if k in JOBS and type(n)==int and n>0})
        elif phase=='回撤' and start:
            reason=plan.get('撤回原因')
            if reason in REASONS and 0<=count<=start['出发']:
                result.append(dict(start,帧=frame,剩余=count,原因=reason))
            start=None
    return result


def _historical_quality(wd,rows,windows):
    """Reconstruct old formations from member IDs and first sight near joining.

    Never estimate the missing roster from the four most common types. A
    partial history can show a phase without revealing a reliable composition.
    """
    if not windows or not (wd/'combined_arms.jsonl').is_file():
        return
    from wave_muster import strength
    from unit_roles import _kinds
    ends=[wave['帧'] for start,wave in windows]
    if any(start<prev for prev,(start,_) in zip(ends,windows[1:])):
        return
    joined=[{} for _ in windows]
    units=[{} for _ in windows]
    phases={}
    for stream in ('combined_arms','movement'):
        prior=-1
        for row in rows(wd,stream):
            f=row.get('frame')
            if type(f)!=int:
                continue
            if f<prior:
                return
            prior=f
            i=bisect_left(ends,f)
            if i>=len(windows) or f<windows[i][0]:
                continue
            members=joined[i]
            if stream=='combined_arms':
                plan=(row.get('plan') or {}).get('主力')
                if isinstance(plan,dict) and plan.get('阶段') in PHASES:
                    phases[i]=plan['阶段']
                    for uid in row.get('members') or ():
                        if type(uid)==int:
                            members.setdefault(uid,f)
                continue
            if not members or len(units[i])>=len(members):
                continue
            for u in row.get('units') or ():
                if not isinstance(u,list) or len(u)<4:
                    continue
                uid,t,_,hp=u[:4]
                if (type(uid)!=int or uid not in members or uid in units[i] or not 0<=f-members[uid]<=96
                        or not isinstance(t,str) or not CODE.fullmatch(t) or type(hp)!=int or hp<=0):
                    continue
                kind={'infantrytypes':0,'vehicletypes':1,'aircrafttypes':2}.get(_kinds().get(t.lower()))
                if kind is not None:
                    units[i][uid]=dict(type=t,hp=hp,kind=kind)
    for i,phase in phases.items():
        w=windows[i][1]
        w.setdefault('结束阶段',phase)
        n=w['出发']
        if len(joined[i])==len(units[i])==n and '兵力质量' not in w:
            if q:=_quality(strength(units[i].values()),n):
                w.update(兵力质量=q,编成来源='入队附近观测')


def _formations(waves):
    """All matching waves count, even when only the last twelve examples fit.
    Repeated sorties can include the same soldiers. Count waves, not deaths."""
    groups={}
    for wave in waves:
        q=wave.get('兵力质量')
        if not q:
            continue
        light=q['轻装占比']>=60 and 10*q['前排装甲']<=q['人数']
        group=groups.setdefault('轻装少甲' if light else '其他编成',Counter())
        group['波次']+=1
        for k in ('人数','轻装占比','前排装甲'):
            group[k]+=q[k]
        phase=wave.get('结束阶段')
        reason=wave['原因']
        contact=bool(wave.get('确认击毁') or wave.get('确认损失') or wave.get('锁定期间可见掉血目标'))
        if wave.get('确认击毁'):
            group['确认击毁波次']+=1
            if PRODUCTION.intersection(wave.get('击毁型号',{})):
                group['确认摧毁产线波次']+=1
        if reason=='队形分散或推进受阻':
            group['集结受阻' if phase=='集结' else '推进受阻' if phase in ('推进','攻坚') else '受阻阶段未知']+=1
        elif reason=='兵力损失过大' and phase in ('推进','攻坚') and contact:
            group['交火重损撤回']+=1
        elif reason=='目标已失效' and not wave.get('确认击毁'):
            group['目标失效战果未知']+=1
    for counts in groups.values():
        counts['波均轻装占比']=round(counts.pop('轻装占比')/counts['波次'])
        counts['波均人数']=round(counts.pop('人数')/counts['波次'])
        counts['波均前排装甲']=round(counts.pop('前排装甲')/counts['波次'],1)
    return {key:dict(counts) for key,counts in groups.items()}


def formation_note(archive,*,facts_only=False):
    groups=archive.get('编成对照') or {}
    q=groups.get('轻装少甲') or {}
    if q.get('波次',0)<2:
        return
    clash=q.get('交火重损撤回',0)
    stuck=q.get('集结受阻',0)
    route=q.get('推进受阻',0)
    hits=q.get('确认摧毁产线波次',0)
    if not (clash or stuck or route or hits):
        return
    facts=[f"轻装少甲{q['波次']}波，平均{q['波均人数']}人，轻装{q['波均轻装占比']}%，前排装甲{q['波均前排装甲']:g}辆"]
    advice=[]
    if clash:
        facts.append(f'交火重损撤回{clash}波')
        advice.append('若仍轻装为主，按折算战力多集结并补装甲前排')
    if stuck:
        facts.append(f'集结受阻{stuck}波')
        advice.append('集结卡住先分组疏通')
    if route:
        facts.append(f'推进受阻{route}波')
        if not stuck:
            advice.append('行军受阻先探路绕行')
    if hits:
        facts.append(f'确认摧毁产线{hits}波')
        if not advice:
            advice.append('核对当前守军再沿用')
    return '，'.join(facts) if facts_only else '，'.join(facts)+'。'+'，'.join(advice)


def archive(wd,rows):
    """Accept one local review per frame. Retain a small sample for future decisions."""
    by_frame={}
    starts={}
    for r in rows(wd,'wave_reviews'):
        f=r.get('frame')
        if type(f)!=int or by_frame and f<max(by_frame):
            return {}
        if r.get('原因') not in REASONS or not all(type(r.get(k))==int and r[k]>=0
                for k in ('出发','剩余','确认损失')):
            continue
        if r['剩余']>r['出发'] or r['确认损失']>r['出发']:
            continue
        info={k:r[k] for k in ('出发','剩余','原因','确认损失')}
        info['帧']=f
        if r.get('结束阶段') in PHASES:
            info['结束阶段']=r['结束阶段']
        if q:=_quality(r.get('兵力质量'),r['出发']):
            info['兵力质量']=q
        if type(r.get('持续帧'))==int and 0<r['持续帧']<=f:
            starts[f]=f-r['持续帧']
        if type(r.get('确认击毁'))==int and r['确认击毁']>0:
            info['确认击毁']=r['确认击毁']
        for key in ('战区可见峰值','编成','损失型号','击毁型号','锁定期间可见掉血目标'):
            info[key]=_top(r.get(key,{}),8 if key=='战区可见峰值' else 4)
        info['战法']=[t for t in r.get('战法',[]) if t in TACTICS][:2]
        for key in ('同区累计受挫','出发远炮'):
            if type(r.get(key))==int and 0<=r[key]<10000:
                info[key]=r[key]
        for key in ('曾缺电','曾断资'):
            if r.get(key) is True:
                info[key]=True
        money=r.get('出发和撤回资金')
        if isinstance(money,list) and len(money)==2 and all(type(n)==int for n in money):
            info['出发和撤回资金']=money
        by_frame[f]=info
    waves=list(by_frame.values()) or _legacy(rows(wd,'combined_arms'))
    _historical_quality(wd,rows,[(starts[f],w) for f,w in by_frame.items()
                                  if f in starts and ('兵力质量' not in w or '结束阶段' not in w)])
    methods=Counter(t for w in waves for t in dict.fromkeys(w.get('战法',())))
    return dict(资金倍率=factor(wd),完整波次=len(waves),撤回原因=dict(Counter(x['原因'] for x in waves)),
                战法波数=dict(methods),编成版本=1,编成对照=_formations(waves),
                波次样本=waves[-12:])


def _show(counts):
    return '、'.join(f'{t}×{n}' for t,n in list(counts.items())[:3])


def describe(w):
    parts=[f"{w['出发']}人出发，撤回时仍在编{w['剩余']}人"]
    if w.get('编成'):
        parts.append('主力'+_show(w['编成']))
    elif w.get('分工'):
        parts.append('分工含'+_show(w['分工']))
    if w.get('战法'):
        parts.append('及'.join(w['战法']))
    if w.get('同区累计受挫',0)>=3:
        parts.append(f"当局同一敌方据点已受挫{w['同区累计受挫']}次，出发远炮{w.get('出发远炮',0)}")
    if '确认损失' in w:
        parts.append(f"确认损失{w['确认损失']}（下限）")
        if w.get('确认击毁'):
            parts.append(f"确认击毁{w['确认击毁']}")
            parts.append('击毁含'+_show(w['击毁型号']))
        if w.get('锁定期间可见掉血目标'):
            parts.append('锁定期间掉血（归因未知）'+_show(w['锁定期间可见掉血目标']))
        if w.get('曾缺电') or w.get('曾断资'):
            parts.append('期间'+'、'.join(k for k in ('曾缺电','曾断资') if w.get(k)))
    else:
        parts.append('旧记录，伤亡战果未知')
    parts.append('目标失效未确认摧毁' if w['原因']=='目标已失效' else w['原因'])
    return '，'.join(parts)


# Consequences are deliberately expressed as tests for a future situation.
# None of these strings can specify a build code, a previous position or an order.
ADJUST={
    '兵力损失过大':'先小队探火力，损失快就换线',
    '目标守军过强':'先试探侧翼，避开密集守军',
    '关键兵种不足':'先核实缺口，补齐对应火力再进',
    '队形分散或推进受阻':'分批过窄口，重整后再进',
    '基地遇袭':'留机动队守家，警报解除再进',
    '缺防空掩护':'先配防空掩护再推进',
    '编队已不在场':'核实在场兵力后重新编队',
    '目标已失效':'先复侦，确认新目标再转火',
    '产线失联后整队':'先核实增援能否到位再进',
}
PRESSURE={
    '有矿场无车':'先查在产和矿路，再补采矿能力',
    '出厂失败':'先疏通出口，再核对厂旁新生',
    '出口拥堵':'分散集结点，复查实际出厂',
    '移动受阻迹象':'分批绕行，复查是否接近目标',
    '缺电':'先留供电余量，再扩建',
    '零资金':'先核算在产欠款，再加单',
}


def _adjust(w):
    if w.get('同区累计受挫',0)>=3:
        return ('先补远程攻坚或换线' if w.get('出发远炮')==0 else '换线试探，避免连攻同一据点')
    return ADJUST[w['原因']]


def _foes(w):
    enemies=_top(w.get('战区可见峰值',{}),8)
    old=w.get('旧目标型号')
    if not enemies and isinstance(old,str) and CODE.fullmatch(old):
        enemies[old]=1
    return enemies


def _problems(stats):
    result=dict(stats.get('瓶颈观测次数',{}))
    for key in ('缺电','零资金'):
        if stats.get(key+'次数'):
            result[key]=stats[key+'次数']
    return {k:result[k] for k in PRESSURE if result.get(k)}


def _proof(w):
    # Zero logged kills/losses is not evidence that no one died.
    observed=[]
    for key in ('确认击毁','确认损失'):
        if w.get(key):
            observed.append(f'{key}至少{w[key]}')
    if not w.get('确认击毁') and w.get('锁定期间可见掉血目标'):
        observed.append('目标掉血归因未知')
    return '、'.join(observed) or '伤亡战果未知'


def _method(w):
    return '、'.join(t for t in w.get('战法',()) if t in TACTICS) or '主力出击'


def _reason(w):
    return '目标失效未确认摧毁' if w['原因']=='目标已失效' else w['原因']


def _pressure_report(sample):
    items=[]
    if n:=sample.get('主基地威胁下限'):
        items.append(f'主基地可见威胁至少{n}')
    elif types:=sample.get('威胁类别'):
        names={'步':'步兵','车':'车辆','空':'空中目标'}
        items.append('首见'+ '、'.join(f'{names[k]}×{n}' for k,n in types.items())+'压家')
    for key,label in (('附近地面主攻','附近主攻'),('主基地炮塔','塔'),('车厂','车厂')):
        if key in sample:
            items.append(label+str(sample[key]))
    return f"F{sample['帧']}"+'，'.join(items)


def _hold(sample):
    types=sample.get('威胁类别') or {}
    role=max(types,key=types.get) if types else None
    response={'步':'反步','空':'防空','车':'反装甲'}.get(role,'对口')
    return '提前保兵营、补'+response+'火力'+('，核查车厂进度' if sample.get('车厂')==0 else '')


def debrief(stats,result):
    """Short, inspectable account. Never train on model narrative or receipt counts."""
    a=stats.get('战役复盘') or {}
    waves=a.get('波次样本',[])
    first=stats.get('首次观测帧',{})
    issues=_problems(stats)
    methods=a.get('战法波数') or Counter(t for w in waves for t in w.get('战法',()))
    starts=[f'F{first[k]}见{k}' for k in sorted(('矿场','三辆矿车','战车工厂'),
            key=lambda k:first.get(k,0)) if k in first]
    if waves:
        starts.append(f"完整出击{a['完整波次']}波")
        if methods:
            starts.append('战法可重叠，'+'、'.join(f'{k}{n}波' for k,n in Counter(methods).most_common(3)))
    positives=[]
    limits=[]
    if note:=formation_note(a):
        limits.append(note)
    if note:=scout_note(stats):
        limits.append(note[0]+'。下局可'+note[1])
    if note:=campaign_note(stats):
        limits.append(note[0]+'。下局可'+note[1])
    achieved=stats.get('目标结果',{})
    for key in ('已落地','已安装升级','围墙已建成'):
        if achieved.get(key):
            positives.append(key+'含'+_show(_top(achieved[key])))
    for key,frame in stats.get('首次恢复观测帧',{}).items():
        positives.append(f'曾{key}，F{frame}见恢复')
    if issues:
        limits.append('观测到'+'、'.join(f'{k}{n}/{stats["观测次数"]}次' for k,n in issues.items()))
    if achieved.get('放置或展开未生效'):
        limits.append('放置或展开未生效含'+_show(_top(achieved['放置或展开未生效'])))
    if waves:
        reasons=Counter(a.get('撤回原因',{}))
        limits.append('撤回记录'+'、'.join(f'{k}{n}波' for k,n in reasons.most_common(3)))
        if reasons.get('目标已失效'):
            limits.append('目标失效未确认摧毁')
        hit=max(waves,key=lambda w:w.get('确认击毁',0))
        if hit.get('确认击毁'):
            positives.append((f"F{hit['帧']}" if '帧' in hit else '局部')+_method(hit)+_proof(hit))
        # Mark the representative example, not the sum of overlapping rosters.
        w=max(reversed(waves),key=lambda x:(x.get('同区累计受挫',0)>=3,
              reasons[x['原因']],x.get('确认损失',0),x.get('确认击毁',0)))
        example=(f"F{w['帧']} " if '帧' in w else '旧样本 ')+_method(w)
        if w.get('编成'):
            example+='，含'+_show(w['编成'])
        example+=f"，{w['出发']}人出发，撤回时在编{w['剩余']}人，{_reason(w)}，{_proof(w)}"
        if w.get('同区累计受挫',0)>=3:
            example+=f"，同区受挫{w['同区累计受挫']}次"
            if '出发远炮' in w:
                example+=f"，出发远炮{w['出发远炮']}"
        enemies=list(_foes(w))
        when='再见'+'、'.join(enemies[:2]) if enemies else '再遇类似撤回风险'
        change=_adjust(w)
    else:
        example='无完整波次，局部战果未知'
        if issues:
            key=max(issues,key=issues.get)
            when,change='再次观测到'+key,PRESSURE[key]
        elif achieved.get('放置或展开未生效'):
            when,change='放置或展开未生效','换点后核实是否落地'
        else:
            when,change='同条件开局','先核实产线与敌情，证据不足以沿用旧打法'
    home=stats.get('开局防守') or {}
    if contact:=home.get('首次压家'):
        starts.extend(f'F{frame}{name}落地' for name,frame in home['首次落地帧'].items())
        if peak:=home.get('压家前附近地面主攻峰值'):
            starts.append(f"压家前附近主攻峰值{peak['人数']}人（F{peak['帧']}）")
        entry=_pressure_report(contact)
        if (follow:=home.get('主基地防守观测')) and follow['帧']>contact['帧']:
            entry+='。'+_pressure_report(follow)
        if follow and follow.get('基地附近可见敌型样本'):
            entry+='，近基地可见样本含'+_show(follow['基地附近可见敌型样本'])
        limits.insert(0,entry)
        if not waves or result=='负' and contact['帧']<=12000:
            when,change='同图开局若侦察到类似集结，来袭时间不固定',_hold(contact)
    return dict(整局结果=result+('，胜负未知' if result in ('退出','未结算') else '，胜负原因未判明'),
                本局打法='，'.join(starts) or '无足够观测判断打法',
                局部成效='。'.join(positives) or '缺少可核实成效',
                受挫与未知='。'.join(limits) or '未记录明确瓶颈',
                交战样本=example,适用条件=when,下局尝试=change)


def _pressure(packet):
    power=packet.get('电力产耗')
    if isinstance(power,(list,tuple)) and len(power)==2 and power[0]<power[1]:
        return '缺电'
    if packet.get('资金')==0:
        return '零资金'


REVIEW_FIELDS=('开局防守','资金记录','观测次数','零资金次数','缺电次数','观测峰值','首次观测帧',
               '战役复盘','目标结果','瓶颈观测次数','首次恢复观测帧','赛后经验')


def supported(stats,keys):
    """Exact keys or paths only. Never match substrings in a narrative or chat."""
    if not isinstance(keys,list) or not 1<=len(keys)<=3 or not all(isinstance(k,str) for k in keys):
        return False
    names=set()
    def visit(value,path):
        if isinstance(value,list):
            for i,item in enumerate(value):
                visit(item,f'{path}[{i}]')
        elif isinstance(value,dict):
            for key,item in value.items():
                if key in ('适用条件','下局尝试') or item in (None,'',{},[]):
                    continue
                full=path+'.'+key if path else key
                names.update((key,full))
                visit(item,full)
    visit({key:stats[key] for key in REVIEW_FIELDS if key in stats},'')
    return all(k.strip().removeprefix('统计.').replace('/','.') in names for k in keys)


def review_basis(stats,lesson,keys):
    """A named enemy or withdrawal must be grounded in combat, not unrelated counters."""
    if not supported(stats,keys):
        raise ValueError('缺少复盘依据')
    codes=set(re.findall(r'(?<![A-Z0-9_])[A-Z][A-Z0-9_]*(?![A-Z0-9_])',lesson.upper()))
    reasons={k for k in REASONS if k in lesson}
    home=stats.get('开局防守') or {}
    if home.get('首次压家') and reasons<={'基地遇袭'}:
        samples=[home['首次压家'],home.get('主基地防守观测',{})]
        known_frames={f"F{x['帧']}" for x in samples if '帧' in x}
        identifiers=codes-known_frames
        if (codes or re.search('压家|守家|保兵营|车厂|防守|基地遇袭|反步',lesson)) and any(
                identifiers<=set(x.get('基地附近可见敌型样本',{})) for x in samples):
            return ['开局防守']
    if not codes and not reasons:
        return keys
    a=stats.get('战役复盘') or {}
    if any(not a.get('撤回原因',{}).get(k) for k in reasons):
        raise ValueError('未记录该撤回原因')
    if codes:
        # Require a single observed encounter, not a combination from unrelated waves.
        for w in a.get('波次样本',()):
            seen=set(_foes(w)) | set(w.get('击毁型号',{})) | set(w.get('锁定期间可见掉血目标',{}))
            if codes<=seen and (not reasons or w['原因'] in reasons):
                break
        else:
            raise ValueError('未观测到所述敌型与交战情形')
    return ['战役复盘']


def experience(games,current_map,country,multiplier,packet,*,unsettled=()):
    """Select short, conditional reminders. Model opinions and raw orders never enter here."""
    foes=packet.get('敌方数量') or {}
    ours=packet.get('我方数量') or {}
    opening=(packet.get('帧') or 0)<=1800
    issue=_pressure(packet)
    candidates=[]
    # Imported timeout observations live outside the settled match library.
    # They can supply one factual comparison, never a verdict or recommendation.
    for item in unsettled:
        if (item['country']==country and item['mapkey']==current_map and multiplier
                and item['factor']==multiplier and (text:=formation_note(item,facts_only=True))):
            candidates.append(((8.25,item['day']),'同阵营编成',
                               '同图同阵营未结算，仅完整波次。'+text,None))
    for g in games:
        stats=g['stats']
        a=stats.get('战役复盘') or {}
        same=g['mapkey']==current_map
        faction=g['country']==country
        money=bool(multiplier and a.get('资金倍率')==multiplier)
        day=g['day']
        date=f'{day[4:6]}/{day[6:8]} {day[9:11]}:{day[11:13]}' if re.match(r'^\d{8}-\d{6}',day) else '往局'
        tag=date+('同图' if same else '异图')+('' if faction else '异阵营')+g['result']
        if not money:
            tag+=('异倍率' if multiplier and a.get('资金倍率') else '倍率未知')
        if (faction and country not in (None,'','-1','random') and money and g['result'] in ('胜','负')
                and (note:=formation_note(a))):
            # Keep one pertinent composition example even before the first enemy
            # is seen. The tactical projection retains only the first reminder.
            candidates.append(((8.5 if same else 7.5,day),'同阵营编成',f'{tag}，同阵营{note}',None))
        review=stats.get('模型复盘') or {}
        suggestion=review.get('建议')
        keys=review.get('依据')
        opinion=None
        if (same and faction and money and review.get('版本')==1 and isinstance(suggestion,str)
                and supported(stats,keys)
                and g.get('review')==suggestion+'（依据：'+'、'.join(keys)+'）'):
            opinion=f'{tag}，往局建议待核验，{suggestion}'
        home=stats.get('开局防守') or {}
        contact=home.get('首次压家')
        if same and contact and (packet.get('帧') or 0)<=contact['帧']+1800:
            early=contact['帧']<=12000
            tier=9 if early and g['result']=='负' else 8 if early else 4
            line=f'{tag}，{_pressure_report(contact)}。若再集结可{_hold(contact)}'
            candidates.append(((tier,day,faction,money) if early else (4,faction,money,0,0,day),
                               '首波预警',line,opinion if keys and '开局防守' in keys else None))
            if early and (follow:=home.get('主基地防守观测')) and follow['帧']>contact['帧']:
                text=f'{tag}，{_pressure_report(follow)}'
                if enemies:=follow.get('基地附近可见敌型样本'):
                    text+='，附近见'+'、'.join(list(enemies)[:2])
                candidates.append(((7,g['result']=='负',day),'防守实测',text,None))
        # A different army or multiplier can only transfer a general tactic.
        for w in reversed(a.get('波次样本',[])):
            enemies=_foes(w)
            match=[t for t in enemies if foes.get(t)]
            # A single passing dog is not evidence of the same army.
            match=[t for t in match if t not in {'DOG','ADOG','YDOG'} or
                   min(foes[t],enemies[t])>=4]
            match.sort(key=lambda t:(t not in PRODUCTION,-min(foes[t],enemies[t])))
            if not match and not opening:
                continue
            fallback=not (match or same or faction)
            if fallback and not (w.get('确认损失') or w.get('确认击毁')):
                continue
            reason=w['原因']
            if reason=='目标已失效' and not (w.get('确认击毁') or w.get('确认损失')
                    or w.get('锁定期间可见掉血目标')):
                continue
            shared=sum(1 for t in w.get('编成',{}) if ours.get(t))
            # Prefer current encounters, then opening on this map, then transferable cases.
            tier=6 if same and match else 4 if same else 3 if match and faction else 2 if match else 1 if faction else 0
            count=a.get('撤回原因',{}).get(reason,0)
            score=(tier,faction,money,len(match),min(shared,2),g['day'],
                   w.get('同区累计受挫',0)>=3,count,bool(w.get('确认击毁')),w.get('确认损失',0))
            foe=next(iter(match or enemies),'')
            when='再见'+foe if foe and len(foe)<=12 else '再遇类似战况'
            local=_method(w).split('、')[0]
            if w.get('同区累计受挫',0)>=3:
                local+=f"同区受挫{w['同区累计受挫']}次"
            proof=_proof(w).split('、目标掉血')[0]
            text=f'{tag}，一波{local}，{reason}，{proof}。{when}可{_adjust(w)}'
            candidates.append((score,(reason,foe),text,opinion))
        if same:
            unresolved=(packet.get('混编与出击') or {}).get('公开出生候选_尚未探明')
            if ((opening or unresolved) and not any(foes.get(t) for t in PRODUCTION)
                    and not any(v.get('type') in PRODUCTION and v.get('hp',0)>0
                                for v in packet.get('已发现敌基地',()) if isinstance(v,dict))
                    and (note:=scout_note(stats))):
                candidates.append(((6.75,faction,money,1,1,day,False,0,False,0),
                                   '探明产线',f'{tag}，{note[0]}。可{note[1]}',None))
            if (note:=campaign_note(stats)) and (opening or any(foes.get(t) for t in PRODUCTION)):
                candidates.append(((6.5,faction,money,1,1,day,False,0,False,0),
                                   '主攻对照',f'{tag}，{note[0]}。可{note[1]}',None))
            c=stats.get('执行对照') or {}
            backed=c.get('资金足且车辆排队',0)
            small=c.get('其中至多两座车厂',0)
            q=(packet.get('当前生产队列') or packet.get('工厂和可放位置') or {}).get('Vehicle') or {}
            if (money and backed>=12 and 2*small>=backed and (packet.get('资金') or 0)>=45000
                    and q.get('queued',0)>=3):
                text=f'{tag}，{backed}次资金足且车辆排队，{small}次仅一两座车厂。先查出口、供电与实际提速，再考虑扩车'
                candidates.append(((5,True,money,1,0,day),'车辆积压',text,None))
            problems=_problems(stats)
            if not (faction and money):
                problems={k:n for k,n in problems.items() if k in ('出口拥堵','移动受阻迹象')}
            if problems and (opening or issue in problems):
                key=issue if issue in problems else max(problems,key=problems.get)
                line=f'{tag}，{stats["观测次数"]}次观测中{problems[key]}次见{key}。若再出现可{PRESSURE[key]}'
                candidates.append(((5 if issue==key else 4,faction,money,0,0,day),key,line,opinion))
            elif opening and faction and money and not a.get('波次样本') and stats.get('首次观测帧'):
                first=stats['首次观测帧']
                key=next((k for k in ('战车工厂','三辆矿车','矿场','矿车') if k in first),None)
                if key:
                    line=f'{tag}，F{first[key]}首次见{key}。同条件开局可对照进度，先核对当前产线'
                    candidates.append(((4,True,True,0,0,day),'开局',line,opinion))
    seen=set()
    result=[]
    included_review=False
    seen_foes=set()
    for score,kind,text,opinion in sorted(candidates,key=lambda item:item[0],reverse=True):
        if not score[0] and result:
            break
        foe=None
        if isinstance(kind,tuple):
            kind,foe=kind
            if foe and foe in seen_foes:
                continue
        if kind not in seen:
            if foe:
                seen_foes.add(foe)
            seen.add(kind)
            result.append(text)
            if opinion and not included_review and len(result)<3:
                result.append(opinion)
                included_review=True
            if len(result)==3:
                break
    return result


def choose(games,current_map,multiplier,packet):
    """Rank by comparable observations. Never carry target IDs, locations or live orders."""
    foes=packet.get('敌方数量') or {}
    ours=packet.get('我方数量') or {}
    options=[]
    issue=_pressure(packet)
    economy=None
    for game_no,g in enumerate(games):
        a=g['evidence']
        if not a or not multiplier or multiplier!=a.get('资金倍率'):
            continue
        same=g['mapkey']==current_map
        label=('同图' if same else '异图')+'同阵营同倍率，'+g['result']
        stats=g.get('stats') or {}
        if issue and same and not economy and stats.get(issue+'次数') and g['result']!='退出':
            evidence=f"曾有{stats[issue+'次数']}/{stats['观测次数']}次观测{issue}"
            if stats.get('放置受理'):
                evidence+='，放置受理含'+_show(_top(stats['放置受理'],3))
            economy=dict(条件=label,经济情形=issue,记录=evidence+'，因果未确认')
        for w in reversed(a.get('波次样本',[])):
            opposition=w.get('战区可见峰值') or {w.get('旧目标型号'):1}
            match=[t for t in opposition if t and foes.get(t)]
            shared=sum(bool(ours.get(t)) for t in w.get('编成',{}))
            if not match or not same and (not shared or len(match)<2):
                continue
            # A vanished target is weak evidence, not proof of an effective attack.
            contact=bool(w.get('确认击毁') or w.get('锁定期间可见掉血目标'))
            if w['原因']=='目标已失效' and not (w.get('确认损失') or contact):
                continue
            confidence='确认损失' in w
            points=int(same)*3+min(len(match),4)+min(shared,2)+int(confidence)*3
            frequency=a.get('撤回原因',{}).get(w['原因'],0)
            row=dict(条件=label,相同敌型=match[:3],记录=describe(w))
            if frequency>1:
                row['该局同原因撤回波数']=frequency
            options.append((points,row,w['原因'],contact,game_no))
    options.sort(key=lambda x:-x[0])
    out=[]
    if options:
        out.append(options[0][1])
        # Prefer contrasting outcomes to repeated warnings about the same stall.
        alt=next((r for r in options if r[3]!=options[0][3]),None)
        alt=alt or next((r for r in options if r[2]!=options[0][2]),None)
        if alt:
            item=alt[1]
            if alt[4]==options[0][4]:
                item=dict(item,条件='同一局的另一波')
            out.append(item)
    return out[:1]+[economy] if economy else out


def relevant(context,packet):
    """Strategic requests occur after the tactical snapshot. Revalidate matches."""
    foes=packet.get('敌方数量',{})
    return [r for r in (context or {}).get('可比往局',()) if
            (r.get('经济情形') and r['经济情形']==_pressure(packet))
            or any(foes.get(t) for t in r.get('相同敌型',()))][:2]
