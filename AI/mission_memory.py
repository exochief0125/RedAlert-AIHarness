"""One battle's observations. Never promotes a remembered contact to a live target."""
from collections import Counter, deque
from math import dist

BASES = {'NACNST':'建造厂','GACNST':'建造厂','NAWEAP':'战车工厂','GAWEAP':'战车工厂',
         'NAREFN':'矿厂','NAPOWR':'电厂','NARADR':'雷达','NAHAND':'兵营','NAFLAK':'防空炮',
         'NALASR':'激光防御塔','SMCV':'基地车'}
CORE = ('NACNST','GACNST','YACNST','FACNST','NAWEAP','GAWEAP','YAWEAP','FAWEAP','SMCV','NAREFN','NAHAND','NARADR','NAPOWR')


class MissionMemory:
    def __init__(self):
        self.history=deque(maxlen=16)
        self.sightings={}
        self.previous={}
        self.missing=Counter()
        self.recent=deque(maxlen=20)
        self.seen=set()
        self.present=set()

    def observe(self,s,force,foes):
        current={u['id']:u for u in force}
        self.missing.update(self.previous[i] for i in self.previous.keys()-current.keys())
        self.previous={i:u['type'] for i,u in current.items()}
        self.present={o['id'] for o in foes}
        for o in foes:
            if o['type'] in CORE:
                self.sightings[o['id']]=dict(type=o['type'],cell=o['cell'],hp=o['hp'],frame=s['frame'])
        survey=s.get('survey') or {}
        self.seen.update(map(tuple,survey.get('explored',[])))
        if not self.history:
            return
        event=self.history[-1]
        event['新增探索点']=len(self.seen)-event['起始探索点']
        if event['行动']=='scout':
            scouts=[current[i] for i in event['派遣'] if i in current]
            event['仍在编']=len(scouts)
            if scouts and min(dist(u['cell'],event['位置']) for u in scouts)<=6:
                event['到达']=True
            if event['派遣'] and not scouts:
                event['侦察队失联']=True
            nearby={o['type'] for o in foes if dist(o['cell'],event['位置'])<=18}
            if nearby:
                event['附近发现']=sorted(nearby)[:6]
        elif event['行动']=='strike':
            obj=next((o for o in foes if o['id']==event['目标']),None)
            event['目标血量']=obj['hp'] if obj else '已不可见，未确认摧毁'

    def accept(self,plan,frame):
        event={'帧':frame,'行动':plan['mode'],'位置':plan['cell'],'起始探索点':len(self.seen)}
        if plan['mode']=='scout':
            self.recent.append(plan['cell'])
            event.update(派遣=[],到达=False)
        if plan['mode']=='strike':
            event.update(目标=plan['target'],类型=plan['target_type'])
        self.history.append(event)

    def issued(self,orders):
        if self.history and self.history[-1]['行动']=='scout':
            sent=self.history[-1]['派遣']
            for order in orders:
                sent.extend(i for i in order['units'] if i not in sent)

    def lost_sites(self,frame):
        return sorted((v for k,v in self.sightings.items() if k not in self.present
                       and 0<=frame-v['frame']<=5400),key=lambda o:-o['frame'])[:4]

    def summary(self,s):
        survey=s.get('survey') or {}
        return dict(当前帧=s['frame'],近期行动=list(self.history)[-4:],累计离队估计=dict(self.missing),
                    已探采样点=len(self.seen),未探采样点=len(survey.get('unknown',[])),
                    最后发现待复查=self.lost_sites(s['frame']))

    def frontiers(self,s,origin,grid=None,avoid=()):
        survey=s.get('survey') or {}
        known=set(map(tuple,survey.get('explored',[])))
        stride=survey.get('stride',8)
        blocked={tuple(t[:2]) for t in survey.get('terrain',()) if len(t)>=9 and (t[6] or not t[7])} if grid else set()
        edge=known-blocked
        visited=list(self.recent)[-6:]
        def fresh(p):
            return all(dist(p,q)>12 for q in visited)
        points=[]
        for x,y in survey.get('unknown',[]):
            if not fresh((x,y)) or dist((x,y),origin)<9:
                continue
            # Survey the fog border, not an arbitrary point deep in the shroud.
            if any((x+dx,y+dy) in edge for dx,dy in ((stride,0),(-stride,0),(0,stride),(0,-stride))):
                points.append([x,y])
        if not points:
            return []
        if grid:
            from battle_map import region
            def zone(p):
                return region(grid.percent(p))
            # Explore the least surveyed reachable border first. Avoid the
            # current column and recently checked directions when possible.
            total=Counter(map(zone,known))
            missing=Counter(map(zone,survey.get('unknown',())))
            recent=set(map(zone,list(self.recent)[-3:]))
            def rank(p):
                z=zone(p)
                return (any(dist(p,c)<=18 for c in avoid), z in recent,
                        total[z]/(total[z]+missing[z]), dist(p,origin),tuple(p))
            points.sort(key=rank)
        else:
            if s.get('bot') and known:
                samples=known.union(map(tuple,survey.get('unknown',[])))
                mid=[(min(p[i] for p in samples)+max(p[i] for p in samples))/2 for i in range(2)]
            else:
                mid=[104,104] if s['seat']=='ally' else [113,110]
            points.sort(key=lambda p:dist(p,origin)+0.75*dist(p,mid))
        picks=[]
        for point in points:
            if all(dist(point,q)>=24 for q in picks):
                picks.append(point)
                if len(picks)==2:
                    break
        return picks
