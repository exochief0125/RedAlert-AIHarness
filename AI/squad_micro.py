"""One-seat infantry cohesion. Only refines an existing group attack-move."""
from dataclasses import dataclass
from math import ceil, dist, sqrt

from battle_map import region
from player_tools import ready
from production import SPECIAL, SCOUTS

HELP = """
步兵协同已开启。远距离推进将同队至少4名常规步兵合发一条attack_move到最终目标，助手就近集结、有已探落点时分段攻移，八成到齐再走。即时.步兵协同列出阶段、到点人数、在队人数、途中点、目标和成员。现有队伍继续执行，勿重复下令。可改派个别成员。立即撤退、移动、停止或集火用retreat、move、stop或attack。协同不评估兵种克制，遇到劣势请主动改令。"""

MIN_TEAM = 4
STALL = 360
MAX_LEG = 720
MAX_MARCH = 3600
# MO336 infiltrators, airborne infantry and non-combat specialists.
EXCLUDED = SPECIAL | SCOUTS | set(
    'SPY ARMR SBTR INTRUDER CLAIR D_CLAIR CLAIRAI JUMPJET GYRO MOTHRA WASP URAGAN LUNR'.split())


def infantry(u):
    return (u.get('kind')==0 and not u.get('deployed') and u['type'] not in EXCLUDED
            and not u['type'].endswith('ENGINEER'))


def radius(size):
    return max(4,ceil(sqrt(size)))


def threshold(size):
    return ceil(size*.8)


@dataclass
class March:
    members: dict  # id -> original type, never recruit replacements
    goal: tuple
    point: tuple
    phase: str
    born: int
    since: int
    progress: int
    best: int = 0
    arrived: int = 0
    contact: bool = False
    regrouped: bool = False


class Field:
    """Candidate waypoints are revealed walkable samples, not a pathfinding oracle."""
    def __init__(self,s):
        survey=s.get('survey') or {}
        seen=set(map(tuple,survey.get('explored',())))
        self.floor={tuple(r[:2]) for r in survey.get('terrain',())
                    if len(r)>=8 and not r[6] and r[7] and tuple(r[:2]) in seen}
        self.enemies=[o['cell'] for o in s['objects'] if o['side']==2 and o.get('hp',0)>0]

    def next(self,positions,goal,arrived_at=None):
        # An actual soldier near the largest cluster avoids centroids in water.
        r=radius(len(positions))
        def score(c):
            return (-sum(dist(c,p)<=r for p in positions),sum(dist(c,p) for p in positions),c)
        center=arrived_at or min(positions,key=score)
        distance=dist(center,goal)
        gathered=sum(dist(center,p)<=r for p in positions)
        if gathered<threshold(len(positions)):
            # Fall back to the known occupied cell, never a guessed terrain cell.
            options=[p for p in self.floor if dist(center,p)<=3 and dist(p,goal)>=distance-1
                     and all(dist(p,e)>6 for e in self.enemies)]
            return '集结',min(options,key=score,default=center)
        if distance>16:
            # Keep each leg short on surveyed ground. Never invent a bridge in fog.
            options=[p for p in self.floor if max(7,r+3)<=dist(p,center)<=max(12,r+5)
                     and distance-dist(p,goal)>=6 and all(dist(p,e)>6 for e in self.enemies)]
            if options:
                return '推进',min(options,key=lambda p:(dist(p,goal)+abs(dist(p,center)-10),p))
        # Cohesive formation at the final approach or edge of surveyed terrain.
        return '冲锋',goal


class SquadMicro:
    def __init__(self,grid):
        self.grid=grid
        self.plans=[]
        self.pending={}

    def receipt(self,ack):
        # The next phase becomes active only after the mailbox accepts it.
        statuses=ack.get('statuses',[])
        for i,plan in self.pending.items():
            if i<len(statuses) and statuses[i]=='Ok':
                self.plans.append(plan)
        self.pending.clear()

    def batch(self,s,orders,scouts,routes):
        """Called at the driver's single write point. Preserve all non-micro orders."""
        self.pending.clear()
        if not ready(s):
            self.plans.clear()
            return orders,scouts
        if not self.plans and not any(a['op']=='attack_move' and len(a['units'])>=MIN_TEAM for a in orders):
            return orders,scouts
        frame=s['frame']
        own={u['id']:u for u in s['objects'] if u['side']==0 and u.get('hp',0)>0}
        field=None
        def issue(ids,goal,born,arrived_at=None,regrouped=False):
            nonlocal field
            if field is None:
                field=Field(s)
            phase,point=field.next([tuple(own[i]['cell']) for i in ids],goal,arrived_at)
            self.pending[len(out)]=March({i:own[i]['type'] for i in ids},goal,point,phase,born,frame,frame,
                                         regrouped=regrouped)
            out.append(dict(op='attack_move',units=list(ids),cell=list(point)))

        out,indices=[],[]
        for j,a in enumerate(orders):
            ids=a['units']
            eligible=(a['op']=='attack_move' and len(ids)>=MIN_TEAM and tuple(ids) not in routes
                      and all(i in own and infantry(own[i]) for i in ids))
            if eligible and any(set(ids)==p.members.keys() and tuple(a['cell'])==p.goal
                                and all(own[i]['type']==p.members[i] for i in ids) for p in self.plans):
                continue
            # A fresh order overrides this controller for just the addressed soldiers.
            for plan in self.plans:
                for i in ids:
                    plan.members.pop(i,None)
            if j in scouts:
                indices.append(len(out))
            if eligible and max(dist(own[i]['cell'],a['cell']) for i in ids)>10:
                issue(ids,tuple(a['cell']),frame)
            else:
                out.append(a)

        keep=[]
        for p in self.plans:
            p.members={i:t for i,t in p.members.items() if i in own and own[i]['type']==t and infantry(own[i])}
            size=len(p.members)
            if size<MIN_TEAM or frame-p.born>MAX_MARCH:
                continue
            team=[own[i] for i in p.members]
            p.arrived=sum(dist(u['cell'],p.point)<=radius(size) for u in team)
            p.contact=any(u.get('TargetInRange') and u.get('target') is not None for u in team)
            if frame-p.progress>STALL or frame-p.since>MAX_LEG:
                continue  # No blind charge on timeout.
            if p.arrived>p.best:
                p.best,p.progress=p.arrived,frame
            if p.arrived>=threshold(size) and frame-p.since>=8 and not p.contact:
                if p.phase=='冲锋':
                    continue
                if len(out)<32:
                    issue(p.members,p.goal,p.born,p.point,p.regrouped)
                    continue
            # At the fog boundary the only valid order may be a long final leg.
            # Recover a badly split formation once, never pull it out of a firefight.
            if (p.phase=='冲锋' and not p.regrouped and not p.contact and frame-p.since>=48
                    and len(out)<32 and not p.arrived):
                cells=[u['cell'] for u in team]
                if (min(dist(c,p.goal) for c in cells)>12 and
                    max(sum(dist(c,d)<=2*radius(size) for c in cells) for d in cells)<threshold(size)):
                    issue(p.members,p.goal,p.born,regrouped=True)
                    continue
            keep.append(p)
        self.plans=keep
        return out,indices

    def summary(self):
        def show(cell):
            xy=self.grid.percent(cell)
            return [region(xy),*xy]
        return [dict(阶段='接敌' if p.contact else p.phase,到点=p.arrived,在队=len(p.members),
                     途中点=show(p.point),目标=show(p.goal),成员=list(p.members))
                for p in self.plans[:6]]
