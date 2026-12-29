"""Optional armor support for an occupied house, using only current seat sight."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, dist

from assault_roster import is_naval
from factory_space import apron, building_cells
from placement import relative
from production import title
from unit_roles import profile
from upgrade_slots import mo_rules


@lru_cache(maxsize=512)
def _gun(code):
    """Nominal range for the tank's normal ground weapon, not targeting permission."""
    role=profile(code)
    if role.air or is_naval(code) or role.roles & {'miner','support','special','scout'}:
        return None
    rules=mo_rules()
    row=rules.get(code.lower(),{})
    weapon=rules.get(row.get('primary') or row.get('weapon1'),{})
    if rules.get(weapon.get('projectile'),{}).get('ag')=='no':
        return None
    try:
        lo,hi=float(weapon.get('minimumrange',0)),float(weapon.get('range',0))
        if float(weapon.get('damage',0))>1 and 4<=hi<=20:
            return max(3,lo+.5),hi
    except (TypeError,ValueError):
        pass


def _line(a,b,blocks):
    # Reject observed obstacles. The engine still decides whether a shot
    # is legal because the terrain survey doesn't contain every cell.
    steps=max(1,ceil(dist(a,b)*4))
    return not any((round(a[0]+(b[0]-a[0])*j/steps),round(a[1]+(b[1]-a[1])*j/steps))
                   in blocks for j in range(steps+1))


def _behind(p,centre,enemy):
    """Behind the house by projection, offset sideways so the house isn't in the shot."""
    dx,dy=enemy[0]-centre[0],enemy[1]-centre[1]
    x,y=p[0]-centre[0],p[1]-centre[1]
    return .2*dist(enemy,centre)<=-(x*dx+y*dy) and dist(p,centre)<=6


def _zone(row):
    return row[10] if row and len(row)>10 and row[10]!=65535 else None


def _fit(u):
    return (u['side']==0 and u['kind']==1 and not u.get('shared') and not u.get('constructing')
            and not u.get('deployed') and not u.get('PassengerCount') and not u.get('MindControlled')
            and not u.get('mind_controlled') and u.get('Ammo')!=0 and u.get('mission') is not None
            and (u.get('hp') or 0)*2>=(u.get('max') or 1) and _gun(u['type']))


@dataclass
class Post:
    site: int
    threat: int
    cell: tuple
    sent: int
    arrived: bool=False
    locked: bool=False


class Cover:
    """A single local pair. Never pull a vehicle from a march or chase a retreat."""
    def __init__(self):
        self.posts={}
        self.offer={}
        self.suggestions=[]
        self.next_scan=0
        self.defer={}
        self.survey_stamp=None
        self.tiles={}

    def _terrain(self,survey,centres):
        """Cache the revealed lattice. At stride four only 81 samples around a house matter."""
        stamp=survey.get('frame')
        stride=survey.get('stride')
        if stamp is None or stamp!=self.survey_stamp:
            known=set(map(tuple,survey.get('explored',())))
            self.tiles={tuple(r[:2]):r for r in survey.get('terrain',()) if len(r)>=9
                        and tuple(r[:2]) in known}
            self.survey_stamp=stamp
        if stride not in (4,8):
            return self.tiles
        rows={}
        for x,y in centres:
            x0=ceil((x-17-stride//2)/stride)*stride+stride//2
            y0=ceil((y-17-stride//2)/stride)*stride+stride//2
            for a in range(x0,int(x+18),stride):
                for b in range(y0,int(y+18),stride):
                    if (a,b) in self.tiles:
                        rows[a,b]=self.tiles[a,b]
        return rows

    def observe(self,s,occupied):
        frame=s['frame']
        if not occupied:
            if self.posts or self.offer or self.defer:
                self.__init__()
            return
        objects={u['id']:u for u in s['objects'] if u.get('cell') and (u.get('hp') or 0)>0}
        sites={i:objects[i] for i in occupied if i in objects and objects[i].get('PassengerCount')
               and objects[i]['hp']*2>=(objects[i].get('max') or 1) and objects[i].get('Online',1)}
        foes={i:u for i,u in objects.items() if u['side']==2 and u['kind'] in (0,1)
              and not u.get('shared') and not profile(u['type']).air and not is_naval(u['type'])
              and profile(u['type']).roles & {'inf','armor','siege'}}
        self.defer={i:t for i,t in self.defer.items() if t>frame}
        self.offer={}
        self.suggestions=[]
        for i,job in list(self.posts.items()):
            u=objects.get(i)
            enemy=foes.get(job.threat)
            age=frame-job.sent
            job.arrived=bool(u and not u.get('moving') and dist(u['cell'],job.cell)<=1.5)
            job.locked=bool(job.arrived and u.get('target')==job.threat and u.get('TargetInRange'))
            if (not s.get('_urban_cover') or job.site not in sites or not enemy or not u or not _fit(u)
                    or age>240 or (age>120 and not job.arrived)
                    or dist(enemy['cell'],job.cell)>_gun(u['type'])[1]+1
                    or u.get('destination') and dist(u['destination'],job.cell)>2):
                del self.posts[i]
                self.defer[i]=frame+96
        if self.posts or not sites or not foes:
            return
        near=[]
        for i,h in sites.items():
            footprint=building_cells(h)
            centre=tuple(sum(p[j] for p in footprint)/len(footprint) for j in (0,1))
            for j,e in foes.items():
                d=dist(centre,e['cell'])
                if 2<=d<=9:
                    near.append((h.get('target')!=j,d,i,j,centre))
        if not near:
            return
        candidates=[u for i,u in objects.items() if i not in self.defer and _fit(u)
                    and u['mission'] in (0,5,11,13) and not u.get('moving')
                    and not u.get('target') and not u.get('TargetInRange')
                    and not u.get('destination')]
        if not candidates:
            return
        survey=s.get('survey') or {}
        nearby=sorted(near)[:4]
        centres={p[-1] for p in nearby}
        rows=self._terrain(survey,centres)
        solid={p for p,r in rows.items() if r[6]}
        avoid=set()
        for u in objects.values():
            x,y=u['cell']
            if not any(abs(x-cx)<=25 and abs(y-cy)<=25 for cx,cy in centres):
                continue
            if u['kind']==3:
                solid.update(building_cells(u))
                avoid.update(apron(u))
            else:
                avoid.add(tuple(u['cell']))
                if u.get('destination'):
                    avoid.add(tuple(u['destination']))
        floor={p:r for p,r in rows.items() if r[8] and not any(r[4:7]) and p not in solid}
        for _,_,site,tid,centre in nearby:
            enemy=foes[tid]
            goal=enemy['cell']
            role='inf' if enemy['kind']==0 else 'armor'
            flank=[p for p in floor if p not in avoid and _behind(p,centre,goal)
                   and _line(p,goal,solid) and all(dist(p,v['cell'])>=3 for v in foes.values())]
            if not flank:
                continue
            offers=[]
            for u in candidates:
                start=tuple(u['cell'])
                lo,hi=_gun(u['type'])
                if (dist(start,centre)>13 or role not in profile(u['type']).roles
                        or dist(start,goal)<=hi and _line(start,goal,solid)):
                    continue
                source=min((p for p in floor if dist(p,start)<=4),key=lambda p:dist(p,start),default=None)
                if not source:
                    continue
                for p in flank:
                    if (not lo<=dist(p,goal)<=hi or dist(p,start)>12 or not _line(start,p,solid)
                            or _zone(floor[source])!=_zone(floor[p])
                            or floor[source][3]!=floor[p][3]):
                        continue
                    offers.append((dist(p,start),u['id'],p))
            if offers:
                self.suggestions=sorted(offers)
                self.offer={'据点':site,'敌人':tid,'来向':relative(centre,goal),
                            '兵种':title(enemy['type']) or enemy['type'],
                            '可用车':len({i for _,i,_ in offers})}
                return

    def advance(self,s,protected,orders,limit):
        busy=set(protected)
        for a in orders:
            busy.update(a.get('units',()))
            if a.get('target'):
                busy.add(a['target'])
        if not s.get('_urban_cover'):
            self.posts.clear()
            return []
        for i,p in list(self.posts.items()):
            if i in busy or p.site in busy:
                del self.posts[i]
        now=s['frame']
        if (self.posts or not self.offer or self.offer['据点'] in busy or now<self.next_scan
                or limit<=0 or len(orders)>=32):
            return []
        out=[]
        for _,i,cell in self.suggestions:
            if i in busy or i in self.posts or any(dist(cell,p.cell)<2 for p in self.posts.values()):
                continue
            self.posts[i]=Post(self.offer['据点'],self.offer['敌人'],cell,now)
            out.append(dict(op='move',units=[i],cell=list(cell)))
            if len(out)>=min(limit,32-len(orders),2):
                break
        if out:
            self.next_scan=now+64
        return out

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses') or ()
        for j,a in enumerate(orders):
            if a['op']=='move' and (j>=len(statuses) or statuses[j]!='Ok'):
                for i in a['units']:
                    p=self.posts.get(i)
                    if p and p.sent==frame and tuple(a['cell'])==p.cell:
                        del self.posts[i]
                        self.defer[i]=frame+120

    def summary(self):
        if self.posts:
            arrived=sum(p.arrived for p in self.posts.values())
            return {'侧后支援途中':len(self.posts)-arrived,'已就位支援车':arrived,
                    '已锁定射程内来敌':sum(p.locked for p in self.posts.values())}
        if self.offer:
            return {'驻楼侧后支援机会':self.offer.copy()}
        return {}
