"""Scout public lobby start markers in skirmishes, never the slot assignments."""
from math import dist
from pathlib import Path

from area_combat import PRODUCTION
from mission_intel import is_mcv,YARDS


def markers(path,grid):
    """Read just the public [Basic] player count and numbered lobby waypoints."""
    if not grid:
        return ()
    section=''
    points={}
    count=0
    try:
        with Path(path).open(encoding='utf-8-sig',errors='replace') as f:
            for line in f:
                text=line.partition(';')[0].strip()
                if text.startswith('['):
                    section=text.strip('[]').lower()
                    continue
                if section not in ('basic','waypoints'):
                    continue
                k,_,v=text.partition('=')
                k,v=k.strip().lower(),v.strip()
                if not v.isascii() or not v.isdigit() or len(v)>7:
                    continue
                if section=='basic' and k=='maxplayer':
                    count=int(v)
                if section=='waypoints' and k in '0 1 2 3 4 5 6 7'.split():
                    y,x=divmod(int(v),1000)
                    a=x-y+grid.width-2*grid.left
                    b=x+y-grid.width-2*grid.top
                    if 0<=a<=2*grid.w and 0<=b<=2*grid.h:
                        points[int(k)]=(x,y)
    except OSError:
        return ()
    if not 2<=count<=8 or not all(i in points for i in range(count)):
        return ()
    return tuple(dict.fromkeys(points[i] for i in range(count)))


class Search:
    def __init__(self,points=()):
        self.points=points
        self.home=set()
        self.checked={}
        self.sites={}
        self.sent={}
        self.ground_goal=None
        self.attempts={}
        self.now=0

    def observe(self,s):
        self.now=s['frame']
        if not self.points:
            return
        armies=[u for u in s['objects'] if u.get('cell') and (u.get('hp') or 0)>0]
        # A first sighting or checked waypoint needs observation. Sending a
        # command, an acknowledgement or a missing scout proves neither.
        for u in armies:
            t=u.get('type')
            if u['side'] in (0,1) and (t in YARDS or u.get('yard') or
                                      (self.now<=1500 and u.get('kind')==1 and is_mcv(u))):
                self.home.update(p for p in self.points if dist(p,u['cell'])<=16)
            if u['side']==2 and u.get('kind')==3 and t in PRODUCTION:
                p=tuple(u['cell'])
                self.sites[p]=self.now
            if u.get('side')==0 and u.get('kind')!=3:
                for p in self.points:
                    if dist(p,u['cell'])<=5:
                        self.checked[p]=self.now
        known=(s.get('survey') or {}).get('explored',())
        for p in self.points:
            if p not in self.checked and any(dist(cell,p)<=3 for cell in known):
                self.checked[p]=self.now
        self.sites={p:t for p,t in self.sites.items() if self.now-t<12000}

    def priority(self,air=False):
        current=[p for p,t in self.sites.items() if self.now-t<=280]
        def due(p):
            if p==self.ground_goal or p in self.home or any(dist(p,found)<17 for found in current):
                return False
            last=self.sent.get(p)
            return (last is None or self.now-last[0]>=(720 if air and not last[1] else 1740))
        # Verify a recently lost producer for a real attack. Rotate unverified
        # markers independently of camera, combat groups and the tactical T keys.
        lost=[p for p in self.sites if due(p) and self.now-self.sites[p]>280
              and self.checked.get(p,-1)<self.sites[p]]
        if air and lost:
            return max(lost,key=self.sites.get)
        options=[p for p in self.points if due(p) and
                 (p not in self.checked or self.now-self.checked[p]>7200 and not current)]
        if not options:
            return None
        return min(options,key=lambda p:(p in self.checked,self.attempts.get(p,0),
              self.sent.get(p,(-1,False))[0],min((dist(h,p) for h in self.home),default=0),p))

    def send(self,p,air=False):
        self.sent[tuple(p)]=(self.now,air)
        self.attempts[tuple(p)]=self.attempts.get(tuple(p),0)+1

    def report(self,grid):
        return [grid.percent(p) for p in self.points if p not in self.checked and p not in self.home
                and not any(dist(p,q)<=17 for q in self.sites)] if grid else []
