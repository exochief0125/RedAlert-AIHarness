"""Route mixed columns over the observed ground surface, preserving VERA's local steering."""
from collections import Counter,deque
from heapq import heappop, heappush
from math import ceil,dist,sqrt
from statistics import median_low

from factory_space import building_cells, apron
from unit_roles import profile


def center(team):
    points=[u['cell'] for u in team if not profile(u['type']).air]
    return tuple(map(median_low,zip(*points))) if points else None


def surface(s,near=None,radius=0):
    survey=s.get('survey') or {}
    if 'roads' not in survey or not 0<=s['frame']-survey.get('frame',s['frame'])<=192:
        return {}
    tiles={}
    for y,left,right,z,kind in survey['roads']:
        if near is not None:
            if abs(y-near[1])>radius:
                continue
            left=max(left,near[0]-radius)
            right=min(right,near[0]+radius)
        if 0<=left<=right<512 and 0<=y<512:
            tiles.update(dict.fromkeys(((x,y) for x in range(left,right+1)),(z,kind)))
    for row in (() if survey.get('fog_memory') else survey.get('terrain',())):
        # Obstructed includes wall overlays and buildings on the lower layer.
        if len(row)>=7 and row[6] and not row[5]:
            tiles.pop(tuple(row[:2]),None)
    for u in s['objects']:
        if (u['kind']==3 and u.get('hp',0)>0 and u.get('cell')
                and (near is None or dist(near,u['cell'])<=2*radius+10)):
            for p in building_cells(u):
                tiles.pop(p,None)
    return tiles


def connected(a,b):
    # A level change needs a real ramp. High bridges use deck Z, never river Z.
    return a[0]==b[0] or abs(a[0]-b[0])==1 and (a[1]==1 or b[1]==1)


def neighbors(p,tiles):
    x,y=p
    for dx,dy in ((1,0),(0,1),(-1,0),(0,-1),(1,1),(-1,1),(-1,-1),(1,-1)):
        q=x+dx,y+dy
        if q not in tiles or not connected(tiles[p],tiles[q]):
            continue
        if dx and dy:
            sides=((x+dx,y),(x,y+dy))
            if any(c not in tiles or not connected(tiles[p],tiles[c])
                   or not connected(tiles[c],tiles[q]) for c in sides):
                continue
        yield q,14 if dx and dy else 10


def vicinity(s,point,radius,parking=False):
    """Shortest local walks, so the other bank cannot count toward a quorum."""
    budget=radius*10 if parking else radius*14
    tiles=surface(s,point,budget//10)
    # Staging on the opposite bank requires completing the crossing.
    # Never treat the bottleneck itself as space for a waiting formation.
    tiles={p:v for p,v in tiles.items() if v[1]!=2}
    if parking:
        tiles={p:v for p,v in tiles.items() if not v[1]}
        for u in s['objects']:
            if u['kind']==3 and u.get('hp',0)>0 and dist(u['cell'],point)<radius+10:
                for p in apron(u):
                    tiles.pop(p,None)
    return _walks(tiles,tuple(point),budget)


def _walks(tiles,start,budget):
    if start not in tiles:
        return None
    best={start:0}
    todo=[(0,start)]
    while todo:
        cost,p=heappop(todo)
        if best[p]!=cost:
            continue
        for q,step in neighbors(p,tiles):
            new=cost+step
            if new<best.get(q,budget+1):
                best[q]=new
                heappush(todo,(new,q))
    return best


def rally_origin(s,tiles,team,goal,avoid=(),*,retry=False):
    """Validate the median soldier before using it for both routing and assembly.

    A packed base can enclose the median in a one-building courtyard. Choose
    by troop count on the connected ground, never by the size of the map.
    A bridge is a route, not an extension of a staging area.
    """
    ground=[tuple(u['cell']) for u in team if not profile(u['type']).air]
    if len(ground)<13 or not tiles:
        return None
    middle=tuple(map(median_low,zip(*ground)))
    positions=Counter(p for p in ground if p in tiles and tiles[p][1]!=2)
    if sum(positions.values())*2<=len(ground):
        return None
    # Local, cardinal flood: neighbors() permits a diagonal only with both
    # orthogonal paths available. There is no need to search the whole map.
    start=min(ground,key=lambda p:dist(p,middle))
    unassigned=set(positions)
    group=set()
    most=0
    while unassigned:
        root=min(unassigned,key=lambda p:(dist(p,middle),p))
        local={root}
        todo=[root]
        while todo:
            p=todo.pop()
            x,y=p
            for q in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
                if (q in local or q not in tiles or tiles[q][1]==2
                        or abs(q[0]-middle[0])>44 or abs(q[1]-middle[1])>44
                        or not connected(tiles[p],tiles[q])):
                    continue
                local.add(q)
                todo.append(q)
        count=sum(positions[p] for p in unassigned if p in local)
        unassigned.difference_update(local)
        if count>most:
            most,group=count,local
        if most*2>len(ground):
            break
    if most*2<=len(ground) or retry and most<ceil(len(ground)*.7):
        return None
    gates=set()
    for u in s['objects']:
        if u['kind']==3 and u.get('hp',0)>0:
            gates.update(apron(u))
    parking={p:tiles[p] for p in group if not tiles[p][1] and p not in gates}
    if not parking:
        return None
    radius=min(8,max(4,ceil(sqrt(len(ground)))-2))
    need=min(72,max(15,ceil(len(ground)*.7)))
    def room(p):
        return len(_walks(parking,p,radius*10) or ())
    def fresh(p):
        return not retry or all(dist(p,c)>=6 for c in avoid)
    if start in parking and fresh(start) and room(start)>=need:
        return start
    # Sample distinct nearby patches, biased towards the objective. Avoid
    # new contact: every candidate is on the same bank near a real soldier.
    threats=[u['cell'] for u in s['objects'] if u.get('side')==2 and u.get('hp',0)>0
             and u.get('cell') and dist(u['cell'],middle)<34]
    patches={}
    for p in sorted(positions):
        if p not in group:
            continue
        for x,y in ((0,0),(0,3),(0,-3),(3,0),(-3,0)):
            q=p[0]+x,p[1]+y
            if q not in parking or dist(q,middle)>22 or not fresh(q):
                continue
            score=(dist(q,middle)+.4*dist(q,goal)+sum(max(0,10-dist(q,c)) for c in avoid)
                   +max((max(0,12-dist(q,c))*2 for c in threats),default=0))
            key=(q[0]//4,q[1]//4)
            if key not in patches or score<patches[key][0]:
                patches[key]=(score,q)
    best=None
    for score,p in sorted(patches.values())[:16]:
        available=room(p)
        if available>=need:
            return p
        rank=(-available,score,p)
        if best is None or rank<best:
            best=rank
    return best[2] if best and not retry else None


def trace(tiles,start,goal,avoid=()):
    """Find an explored staging route. Don't reject an isolated goal foundation."""
    if not tiles or not start:
        return []
    x,y=goal
    if not any((a,b) in tiles and tiles[a,b][1]==0 and dist((a,b),goal)<=5
               for a in range(x-5,x+6) for b in range(y-5,y+6)):
        return []
    root=tuple(start)
    if root not in tiles:
        root=min(tiles,key=lambda q:dist(start,q))
        if dist(start,root)>5:
            return []
    cost={root:0}
    parent={root:None}
    todo=[(0,0,root)]
    while todo:
        _,g,p=heappop(todo)
        if cost[p]!=g:
            continue
        if dist(p,goal)<=5 and tiles[p][1]==0:
            path=[]
            while p is not None:
                path.append(p)
                p=parent[p]
            return path[::-1]
        for q,step in neighbors(p,tiles):
            total=g+step+sum(7 for c in avoid if dist(q,c)<6)
            if total<cost.get(q,10**9):
                cost[q]=total
                parent[q]=p
                heappush(todo,(total+int(dist(q,goal)*9.8),total,q))
    return []


def stops(path,tiles,gates):
    """Reserve the bridge and its ends for through traffic, including narrow ramps."""
    forbidden=set()
    for i,p in enumerate(path):
        if tiles[p][1] or p in gates:
            margin=5 if tiles[p][1]==2 else 2
            forbidden.update(range(i-margin,i+margin+1))
    out=[]
    last=0
    for i in range(12,len(path)-10):
        if i in forbidden or i-last < (20 if last else 12):
            continue
        p=path[i]
        if sum(1 for _ in neighbors(p,tiles))>=5:
            out.append(p)
            last=i
    return out


def approaches(s,homes,fronts,grid):
    """Summarise shared approaches once for a strategic review. Never send raw grids."""
    if not homes or not fronts or not grid:
        return {}
    tiles=surface(s)
    if not tiles:
        return {}
    origin=homes[0]
    start=min(tiles,key=lambda p:dist(origin,p))
    if dist(start,origin)>8:
        return {}
    # Four-direction flood is conservative. A missing corridor is unknown.
    todo=deque([start])
    parent={start:None}
    while todo:
        x,y=p=todo.popleft()
        for q in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
            if q in tiles and q not in parent and connected(tiles[p],tiles[q]):
                parent[q]=p
                todo.append(q)
    result={}
    for name,front in fronts.items():
        x,y=front['area']['center']
        cells=((a,b) for a in range(x-5,x+6) for b in range(y-5,y+6))
        pos=min((c for c in cells if c in parent),key=lambda c:dist(c,(x,y)),default=None)
        if not pos:
            result[name]='未探通地面路线，先侦察或考虑空运'
            continue
        path=[]
        while pos is not None:
            path.append(pos)
            pos=parent[pos]
        path.reverse()
        spans=[q for p,q in zip(path,path[1:]) if tiles[q][1]==2 and tiles[p][1]!=2]
        if spans:
            result[name]=dict(桥段=len(spans),入口=[grid.percent(p) for p in spans[:3]])
        elif len(path)>1.8*dist(start,(x,y)):
            result[name]='需绕行坡口或障碍'
        else:
            result[name]='已探通陆路'
    return result


class ColumnRoute:
    def __init__(self):
        self.gather=None
        self.path=[]
        self.targets=deque()
        self.legs=[]
        self.bridges=0
        self.first_bridge=None
        self.end=None
        self.checked=None
        self.retry_at=0
        self.complete=False

    def plan(self,s,team,goal,avoid=(),*,gather=False,regroup=None):
        self.__init__()
        self.checked=(s.get('survey') or {}).get('frame')
        self.retry_at=s['frame']+144
        tiles=surface(s)
        if 'roads' in (s.get('survey') or {}):
            self.end=tuple(goal)
        if not tiles:
            return
        if gather:
            self.gather=regroup or rally_origin(s,tiles,team,goal,avoid)
        origin=self.gather or center(team)
        self.path=trace(tiles,origin,goal,avoid)
        if not self.path:
            return
        gates=set()
        for u in s['objects']:
            if u['kind']==3 and u.get('hp',0)>0:
                gates.update(apron(u))
        self.targets=deque(stops(self.path,tiles,gates))
        self.legs=[self.path.index(p) for p in self.targets]
        self.bridges=sum(tiles[q][1]==2 and tiles[p][1]!=2 for p,q in zip(self.path,self.path[1:]))
        self.first_bridge=next((p for p in self.path if tiles[p][1]==2),None)
        self.complete=True

    def invalidated(self,s):
        # A bridge collapse, new structure or newly explored route warrants replanning.
        survey=s.get('survey') or {}
        stamp=survey.get('frame')
        if (stamp is None or self.checked==stamp or 'roads' not in survey
                or not 0<=s['frame']-stamp<=192):
            return False
        if not self.complete:
            # A scout may have revealed a missing bridge. The caller keeps
            # the current orders and stall clock if we still find no path.
            return self.end is None or s['frame']>=self.retry_at
        self.checked=stamp
        road=surface(s)
        if not road:
            return False
        # The next queued stop is *after* the one being pursued. Distances
        # between stops can exceed 40 cells on a long crossing.
        issued=len(self.legs)-len(self.targets)
        start=self.legs[issued-2] if issued>=2 else 0
        ahead=self.path[start:]
        for a,b in zip(ahead,ahead[1:]):
            if a not in road or b not in road or not connected(road[a],road[b]):
                return True
            if a[0]!=b[0] and a[1]!=b[1]:
                for q in ((a[0],b[1]),(b[0],a[1])):
                    if q not in road or not connected(road[a],road[q]) or not connected(road[q],road[b]):
                        return True
        return ahead[-1] not in road

    def summary(self,project):
        if self.end is None:
            return {}
        if not self.complete:
            return dict(路线='已探路段未连通，沿引擎寻路跟踪实际位移')
        info=dict(路线='沿已探通道推进',经过桥段=self.bridges,
                  后续集结点=[project(p) for p in list(self.targets)[:3]])
        if self.first_bridge:
            info['首座桥入口']=project(self.first_bridge)
        return info


class MarchProgress:
    """Count distinct ground units breaking new ground on this leg of the march."""
    def __init__(self):
        self.seen={}
        self.recent={}
        self.next=0
        self.steps=0

    def advanced(self,frame,team):
        if frame<self.next:
            return False
        self.next=frame+40
        walkers={u['id']:u for u in team if not profile(u['type']).air}
        if not walkers:
            return False
        # A majority waiting on the far bank can pin the median for minutes.
        # Track the trailing column by ID, allowing staggered moves at ramps.
        self.recent={i:f for i,f in self.recent.items() if i in walkers and frame-f<=120}
        for i,u in walkers.items():
            pos=tuple(u['cell'])
            path=self.seen.setdefault(i,[])
            if any(dist(pos,p)<3 for p in path):
                continue
            if path and u.get('moving'):
                self.recent[i]=frame
            path.append(pos)
        # Neither a scout nor repeated excursions by the same few units
        # can buy time for the rest. Consume the evidence after each step.
        n=len(walkers)
        needed=max((n+3)//4,min(6,(n+1)//2))
        if len(self.recent)<needed:
            return False
        self.recent.clear()
        self.steps+=1
        return True
