"""Optional short high-ground flank, using only revealed VERA survey samples.

Samples are sparse. Zone.Normal can veto a position, not prove a route or
an unobstructed shot. Let the live unit confirm both; never add bonus range.
"""
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop,heappush
from math import dist

from battle_map import region
from defense_layout import GUNS
from factory_space import building_cells,apron
from player_tools import ready
from production import title
from raid_assets import ENGINEERS
from raid_target import KNOWN
from unit_roles import profile
from upgrade_slots import mo_rules


@lru_cache(maxsize=256)
def _gun(t):
    # Only ground, arcing, independently firing anti-structure guns.
    # A one-damage dummy targeting beam and deployed launchers don't qualify.
    p=profile(t)
    if 'siege' not in p.roles or p.air:
        return None
    rules=mo_rules()
    unit=rules.get(t.lower(),{})
    w=rules.get(unit.get('primary') or unit.get('weapon1'),{})
    proj=rules.get(w.get('projectile'),{})
    try:
        if proj.get('arcing')=='yes' and proj.get('ag')!='no' and float(w['damage'])>1:
            return float(w.get('minimumrange',0)),float(w['range'])
    except (KeyError,TypeError,ValueError):
        pass
    return None


def _operative(u):
    return (u['side']==0 and u['kind'] in (0,1) and u.get('cell') and u.get('hp',0)>0
            and not u.get('shared') and not u.get('deployed') and not u.get('PassengerCount')
            and not u.get('constructing') and u.get('Ammo')!=0
            and ('mission' not in u or u['mission'] is not None) and _gun(u['type']))


def _visible(u):
    return (u['side']==2 and u.get('cell') and u.get('hp',0)>0 and not u.get('shared')
            and not u.get('constructing') and u.get('current',True))


def _inf(u):
    return (u['kind']==0 and u['type'] not in ENGINEERS and not profile(u['type']).air
            and 'scout' not in profile(u['type']).roles)


def _line(start,end):
    n=max(abs(start[0]-end[0]),abs(start[1]-end[1]))
    for step in range(1,n):
        yield tuple(round(a+(b-a)*step/n) for a,b in zip(start,end))


class _Map:
    def __init__(self,s):
        survey=s.get('survey') or {}
        self.cells={}
        self.targets={}
        self.blocked=set()
        self.occupied={}
        self.bins={}
        self.cache={}
        self.danger=[]
        if s['frame']-survey.get('frame',s['frame']) not in range(241):
            return
        # x y land height ore bridge blocked foot track float zone
        for r in survey.get('terrain',()):
            if len(r)>=11 and type(r[3])==int and r[5]==0:
                self.cells[tuple(r[:2])]=r
                self.bins.setdefault((r[0]//8,r[1]//8),[]).append(r)
                if r[6]:
                    self.blocked.add(tuple(r[:2]))
        for u in s['objects']:
            if not u.get('cell') or u.get('hp',0)<=0:
                continue
            if u['kind']==3:
                self.blocked.update(building_cells(u))
                self.blocked.update(apron(u))
            else:
                self.occupied.setdefault(tuple(u['cell']),set()).add(u['id'])
            if _visible(u):
                self.targets[u['id']]=u
                if u['kind']!=3 or u['type'] in GUNS:
                    self.danger.append((u['cell'],max(3,GUNS.get(u['type'],(0,))[0])))

    def sample(self,cell):
        # Never invent a height by extrapolating from the far side of a cliff.
        x,y=cell
        return min((self.cells[p] for i in range(x-2,x+3) for j in range(y-2,y+3)
                    if (p:=(i,j)) in self.cells and dist(p,cell)<=2),
                   key=lambda t:dist(t[:2],cell),default=None)

    def sites(self,target,gun,foot):
        key=(target['id'],gun,foot)
        if key not in self.cache:
            self.cache[key]=list(self._sites(target,gun,foot))
        return self.cache[key]

    def _sites(self,target,gun,foot):
        cells=building_cells(target)
        center=tuple(round(sum(p[d] for p in cells)/len(cells)) for d in (0,1)) if cells else tuple(target['cell'])
        below=self.sample(center)
        if not below:
            return
        low,high=gun
        x,y=center
        rows=(row for i in range(int(x-high)//8,int(x+high)//8+1)
              for j in range(int(y-high)//8,int(y+high)//8+1)
              for row in self.bins.get((i,j),()))
        for row in rows:
            point=tuple(row[:2])
            if (row[3]-below[3]<2 or row[6]!=0 or row[7 if foot else 8]!=1 or
                    type(row[10])!=int or not 0<row[10]<65535 or point in self.blocked):
                continue
            gap=dist(point,center)
            if not max(4,low+1)<=gap<=high-.5:
                continue
            if any(dist(point,enemy)<=radius for enemy,radius in self.danger):
                continue
            if any((p in self.blocked and p not in cells) or
                   (p in self.cells and self.cells[p][3]>row[3]) for p in _line(point,center)):
                continue
            yield point,row[3]-below[3],gap

    def near(self,origin,point):
        if dist(origin,point)>6:
            return False
        a,b=self.sample(origin),self.cells[point]
        return (a and a[10]==b[10] and abs(a[3]-b[3])<=1 and
                all(p not in self.blocked for p in _line(origin,point)))


def opportunity(s,grid=None):
    """One strategic clue for the model, never a guarantee of a firing line."""
    if not ready(s):
        return {}
    guns={}
    for u in s['objects']:
        if _operative(u):
            guns.setdefault(u['type'],[]).append(u)
    if not guns:
        return {}
    m=_Map(s)
    rank=None
    result={}
    for foe in m.targets.values():
        if foe['kind']==3 and foe['type'] not in KNOWN and foe['type'] not in GUNS:
            continue
        if foe['kind']!=3 and not _inf(foe):
            continue
        nearby=sum(1 for u in m.targets.values() if _inf(u) and dist(u['cell'],foe['cell'])<=4)
        for t,units in guns.items():
            if foe['kind']==0 and 'inf' not in profile(t).roles:
                continue
            for p,drop,gap in m.sites(foe,_gun(t),units[0]['kind']==0):
                travel=min(dist(u['cell'],p) for u in units)
                key=(travel>6,foe['kind']!=3,nearby<2,travel,-nearby,-drop,-gap)
                if rank is not None and key>=rank:
                    continue
                rank=key
                result={'高地候选':grid.percent(p) if grid else list(p),
                        '目标':[foe['type'],grid.percent(foe['cell']) if grid else foe['cell']],
                        '估计高差':drop,'可试兵种':t,'距最近该兵种格':round(travel),
                        '兵种名称':title(t) or t,'目标附近步兵数':nearby,
                        '条件':'抵近后核验通行与射界'}
                if grid:
                    result['区域']=region(result['高地候选'])
    return result


def _corridor(m,home,site,goal,guns,step,margin):
    """Veto isolated ledges and long switchbacks on the revealed sample grid."""
    zone=m.cells[site][10]
    if any(not (r:=m.sample(p)) or r[10]!=zone for p in (home,goal)):
        return False
    heights={p:r[3] for p,r in m.cells.items() if r[10]==zone and r[7]==r[8]==1
             and p not in m.blocked}
    if site not in heights:
        return False
    # A yard itself is blocked. Start on its apron edge or where one of
    # the guns is actually standing, never on the far side of a ravine.
    starts={p:dist(home,p) for p in heights if dist(home,p)<=step or
            dist(home,p)<=16 and any(dist(p,u['cell'])<=2 for u in guns)}
    ends={p:dist(goal,p) for p in heights if dist(goal,p)<=8}
    if not starts or not ends:
        return False

    def walk(seeds):
        costs={}
        queue=[]
        for p,cost in seeds.items():
            heappush(queue,(cost,p))
        while queue:
            cost,p=heappop(queue)
            if p in costs:
                continue
            costs[p]=cost
            x,y=p
            for dx in (-step,0,step):
                for dy in (-step,0,step):
                    q=(x+dx,y+dy)
                    if q in costs or q not in heights or abs(heights[q]-heights[p])>1:
                        continue
                    if dx and dy and ((x+dx,y) not in heights or (x,y+dy) not in heights):
                        continue
                    if not any(c in m.blocked for c in _line(p,q)):
                        heappush(queue,(cost+dist(p,q),q))
        return costs

    outbound=walk(starts)
    if site not in outbound:
        return False
    direct=min((outbound[p]+ends[p] for p in ends if p in outbound),default=None)
    if direct is None:
        return False
    onward=walk(ends)
    return site in onward and outbound[site]+onward[site]<=direct+margin


def approach(s,grid,home,goal,hint):
    """Convert a reviewed screen-space offer to an optional raw assault waypoint."""
    if not hint or not ready(s) or not home or not goal:
        return None
    step=(s.get('survey') or {}).get('stride',4)
    if step not in (1,2,4):
        return None
    try:
        raw=grid.raw if grid else tuple
        site=tuple(raw(hint['高地候选']))
        name,pos=hint['目标']
        observed=raw(pos)
    except (KeyError,TypeError,ValueError):
        return None
    direct=dist(home,goal)
    margin=min(20,direct*.15)
    if dist(home,site)+dist(site,goal)>direct+margin or dist(home,site)>=direct:
        return None
    guns=[u for u in s['objects'] if _operative(u) and dist(u['cell'],home)<=36]
    gun=next((u for u in guns if u['type']==hint.get('可试兵种')),None)
    if len(guns)<3 or not gun:
        return None
    m=_Map(s)
    # Infantry can move while strategy is thinking. Only retain the ledge
    # when the offered shot is still plausible against a visible target.
    if site in m.occupied or not any(
            point==site for u in m.targets.values() if u['type']==name and dist(u['cell'],observed)<=2
            for point,_,_ in m.sites(u,_gun(gun['type']),gun['kind']==0)):
        return None
    if _corridor(m,home,site,goal,guns,step,margin):
        return site
    return None


@dataclass
class Trial:
    site:tuple
    foe:int
    sent:int
    kind:str
    lock:bool=False
    attack:int=-1


class HighGround:
    """One optional flank per assault target. The parent owns all units."""
    def __init__(self):
        self.trials={}
        self.used=set()
        self.next_scan=0
        self.key=None

    def summary(self):
        if not self.trials:
            return {}
        return {'尝试高地':len(self.trials),'已锁定且在射程内':sum(j.lock for j in self.trials.values())}

    def receipt(self,orders,ack,frame):
        codes=ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if n<len(codes) and codes[n]=='Ok':
                continue
            for i in a.get('units',()):
                job=self.trials.get(i)
                if job and frame in (job.sent,job.attack):
                    self.trials.pop(i)

    def orders(self,s,target,own,ids,limit):
        if not target or not ready(s) or not _visible(target):
            self.trials.clear()
            return [],set()
        key=(s.get('session'),s.get('house'),target['id'])
        if key!=self.key:
            self.__init__()
            self.key=key
        now=s['frame']
        guns={i:own[i] for i in ids if i in own and _operative(own[i])}
        # Keep at least two siege guns with the column and finish wounded
        # structures before entertaining any side trip.
        if (len(guns)<3 or (target.get('max') or 0)*.35>=target['hp']
                or len(self.trials)>len(guns)-2):
            self.trials.clear()
            return [],set()
        visible={u['id']:u for u in s['objects'] if _visible(u)}
        if target['id'] not in visible:
            self.trials.clear()
            return [],set()
        out=[]
        for i,j in list(self.trials.items()):
            u,foe=guns.get(i),visible.get(j.foe)
            if not u or not foe or u['type']!=j.kind or now-j.sent>216:
                self.trials.pop(i)
                continue
            low,high=_gun(j.kind)
            if foe['kind']==0 and not low+1<=dist(j.site,foe['cell'])<=high-.5:
                self.trials.pop(i)
                continue
            if dist(u['cell'],j.site)>1:
                if now-j.sent>=80 or j.attack>=0 or u.get('TargetInRange'):
                    self.trials.pop(i)
                continue
            if j.attack<0:
                # A mobile target may have left. Do not chase it downhill.
                if u.get('target')==j.foe and u.get('TargetInRange'):
                    j.lock=True
                    j.attack=now
                    continue
                if len(out)>=limit or u.get('TargetInRange'):
                    self.trials.pop(i)
                    continue
                j.attack=now
                out.append(dict(op='attack',units=[i],target=j.foe))
            else:
                j.lock=bool(u.get('target')==j.foe and u.get('TargetInRange'))
                if not j.lock and (now-j.attack>=32 or u.get('moving')):
                    self.trials.pop(i)
        if now>=self.next_scan and len(out)<limit and len(self.used)<min(2,len(guns)-2):
            self.next_scan=now+48
            m=_Map(s)
            # A blocking infantry screen can be well ahead of the building.
            # Only cover it when doing so keeps the gun on the column's route.
            focus=[target]+[u for u in visible.values() if _inf(u)]
            choices=[]
            for enemy in focus:
                for i,u in guns.items():
                    if (i in self.used or u.get('TargetInRange') or u.get('CanFireAtTarget')
                            or dist(u['cell'],enemy['cell'])>_gun(u['type'])[1]+6
                            or enemy['kind']==0 and 'inf' not in profile(u['type']).roles):
                        continue
                    for site,_,gap in m.sites(enemy,_gun(u['type']),u['kind']==0):
                        if enemy['kind']==0 and dist(site,target['cell'])>dist(u['cell'],target['cell'])+2:
                            continue
                        if m.near(u['cell'],site) and not m.occupied.get(site,set())-{i}:
                            choices.append((enemy['id']!=target['id'],dist(u['cell'],site),-gap,i,site,enemy['id']))
            occupied={t.site for t in self.trials.values()}
            for _,_,_,i,site,foe in sorted(choices):
                if len(out)>=limit or len(self.used)>=min(2,len(guns)-2):
                    break
                if i in self.used or site in occupied:
                    continue
                self.trials[i]=Trial(site,foe,now,guns[i]['type'])
                self.used.add(i)
                occupied.add(site)
                if tuple(guns[i]['cell'])==site:
                    self.trials[i].attack=now
                    out.append(dict(op='attack',units=[i],target=foe))
                else:
                    out.append(dict(op='move',units=[i],cell=list(site)))
        return out,set(self.trials)
