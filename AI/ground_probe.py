"""An escort for unsuccessful solo ground scouts, not a second strike wave."""
from math import dist

from area_combat import armed
from economy import MINERS
from force_plan import ground_roles, regular
from player_tools import ready
from production import SCOUTS
from unit_roles import profile
from upgrade_slots import mo_rules


def _free(u):
    return (u.get('side')==0 and u.get('kind') in (0,1) and u.get('cell')
            and (u.get('hp') or 0)>0 and not any(u.get(k) for k in (
                'shared','deployed','constructing','bunker_id','PassengerCount','Transport',
                'Storage','storage','MindControlled','mind_controlled')))


def _team(objects,home,busy):
    """Detach 3-4 nearby healthy light units, leaving a real local reserve."""
    options=[]
    reserve=0
    for u in objects:
        if (u['id'] in busy or not _free(u) or u.get('moving') or u.get('destination')
                or u.get('target') or u.get('TargetInRange') or u.get('CanFireAtTarget')
                or u.get('mission') not in (0,5,11,255) or dist(home,u['cell'])>24
                or u['hp']*10<(u.get('max') or u['hp'])*7):
            continue
        t=u['type']
        p=profile(t)
        dog=t in SCOUTS
        roles=ground_roles(t)
        if not dog:
            if t in MINERS or not regular(t) or not roles & {'inf','armor'}:
                continue
            reserve+=1
            if p.tier>2 or not 0<p.cost<=900 or 'siege' in p.roles:
                continue
        row=mo_rules().get(t.lower(),{})
        speed=row.get('speed','')
        if not speed.isdigit() or int(speed)<6 or row.get('passengers','0')!='0':
            continue
        options.append((int(speed),dog,roles,u))
    size=min(4,reserve-12)
    if size<3 or len(options)<3:
        return []
    options.sort(key=lambda x:(x[1],-x[0],dist(x[3]['cell'],home),x[3]['id']))
    best=()
    team=[]
    # Sort around a bounded number of leaders. A dog alone never leads.
    for speed,dog,roles,lead in options[:12]:
        if dog:
            break
        group=[lead]
        cover=set(roles)
        nearby=[o for o in options if o[3]!=lead and dist(lead['cell'],o[3]['cell'])<=10]
        for fast,spotter,role,u in sorted(nearby,key=lambda o:(
                o[1],not (o[2]-roles),abs(speed-o[0]),dist(lead['cell'],o[3]['cell']))):
            if spotter and len(group)<2:
                break
            group.append(u)
            cover.update(role)
            if len(group)>=size or spotter:
                break
        quality=(len(group)>=3,{'inf','armor'}<=cover,speed,len(group))
        if len(group)>=3 and quality>best:
            team,best=group,quality
    return team


def _flank(s,start,goal,side):
    """Only stage on surveyed passable ground. The engine paths into the shroud."""
    length=dist(start,goal)
    if length<36:
        return None
    dx,dy=(goal[0]-start[0])/length,(goal[1]-start[1])/length
    threats=[u['cell'] for u in s['objects'] if armed(u)]
    best=None
    for row in (s.get('survey') or {}).get('terrain',()):
        if len(row)<9 or row[5] or row[6] or not row[7] or not row[8]:
            continue
        x,y=row[0]-start[0],row[1]-start[1]
        along,lateral=x*dx+y*dy,y*dx-x*dy
        if not .2*length<=along<=.7*length or not 8<=abs(lateral)<=min(32,length*.5):
            continue
        pos=tuple(row[:2])
        cost=abs(along-.4*length)+abs(abs(lateral)-18)+(15 if side*lateral<0 else 0)
        if best is not None and cost>=best[0]:
            continue
        if any(dist(pos,e)<12 for e in threats):
            continue
        best=(cost,pos)
    return best and best[1]


class GroundProbe:
    def __init__(self):
        self.now=-1
        self.session=None
        self.solo={}
        self.attempts={}
        self.members={}
        self.goal=self.pending=None
        self.next=0
        self.paused=False

    @property
    def reserved(self):
        return set(self.members)

    def _release(self,search):
        if search.ground_goal==self.goal:
            search.ground_goal=None
        self.goal=self.pending=None
        self.members.clear()
        self.next=self.now+1200

    def observe(self,s,search,paused=False,claimed=()):
        session=(s.get('session'),s.get('house'))
        if session!=self.session or s['frame']<self.now:
            self.__init__()
            search.ground_goal=None
            self.session=session
        self.now=s['frame']
        self.paused=paused or not ready(s)
        if search.sites:
            self.solo.clear()
        if not self.goal:
            return
        if (self.paused or self.reserved.intersection(claimed)
                or self.now-self.start>2400 or self.pending and self.now-self.pending[0]>256):
            self._release(search)
            return
        self.members={u['id']:u['type'] for u in s['objects']
                      if self.members.get(u['id'])==u['type'] and _free(u)}
        if not self.members:
            self._release(search)

    def receipt(self,orders,ack,frame,search):
        for a,status in zip(orders,ack.get('statuses',())):
            if self.pending and self.pending==(frame,a):
                self.pending=None
                if status!='Ok' or self.phase=='返程':
                    self._release(search)
                continue
            if (status!='Ok' or a.get('op')!='move' or len(a.get('units',()))!=1
                    or not a.get('cell') or search.sites):
                continue
            p=tuple(a['cell'])
            if p in search.points and search.sent.get(p)==(frame,False):
                times=self.solo.setdefault(p,[])
                if not times or frame>times[-1]:
                    times.append(frame)
                    del times[:-2]

    def _choose(self,s,search,orders):
        air=None
        power=s.get('power')
        if (not power or power[0]>=power[1]) and s.get('superweapons'):
            from super_fire import RECON
            if any(sw.get('ready') and sw.get('type','').lower() in RECON for sw in s['superweapons']):
                air=search.priority(air=True)
        options=[]
        for p,times in self.solo.items():
            if (len(times)<2 or p not in search.points or p in search.checked or p in search.home
                    or self.now-times[0]<2400 or self.now-times[1]<1000 or p==air
                    or any(a.get('cell') and dist(a['cell'],p)<=5 for a in orders)):
                continue
            last,flight=search.sent.get(p,(-1,False))
            if self.now-last>=(2100 if flight else 1000):
                options.append((self.attempts.get(p,0),last,p))
        return min(options)[2] if options else None

    def _move(self,phase,dest,team):
        self.phase=phase
        self.dest=tuple(dest)
        self.best=min(dist(self.dest,u['cell']) for u in team)
        self.progress=self.now
        order=dict(op='move',units=sorted(self.members),cell=list(self.dest))
        self.pending=(self.now,order)
        return [order]

    def advance(self,s,search,homes,busy,orders,limit):
        if self.paused or self.now!=s['frame'] or self.now<self.next or limit<=0:
            return []
        if self.goal:
            if any(self.reserved.intersection(a.get('units',())) for a in orders):
                self._release(search)
                return []
            if self.pending:
                return []
            team=[u for u in s['objects'] if u['id'] in self.members]
            gap=min(dist(self.dest,u['cell']) for u in team)
            if gap<self.best-1:
                self.best,self.progress=gap,self.now
            stuck=self.now-self.progress>=300
            if (self.goal in search.checked or search.sites or len(team)<2
                    or self.now-self.start>2000 or stuck and self.phase!='绕行'
                    or sum(u['hp'] for u in team)*2<sum(u.get('max') or u['hp'] for u in team)):
                return self._move('返程',self.origin,team)
            if self.phase=='绕行' and (gap<=5 or stuck):
                return self._move('核实',self.goal,team)
            return []
        if self.now<7200 or not homes or search.sites or not self.solo:
            return []
        self.next=self.now+80
        goal=self._choose(s,search,orders)
        if not goal or s.get('forces',{}).get('基地态势',{}).get('重损设施'):
            return []
        home=min(homes,key=lambda h:dist(h,goal))
        if sum(1 for u in s['objects'] if armed(u) and dist(home,u['cell'])<=20)>=4:
            return []
        taken={i for a in orders for i in a.get('units',())}
        taken.update(a.get('target') for a in orders if a.get('op')=='enter')
        team=_team(s['objects'],home,busy|taken)
        if not team:
            return []
        self.origin=tuple(team[0]['cell'])
        flank=_flank(s,self.origin,goal,1 if self.attempts.get(goal,0)%2==0 else -1)
        self.attempts[goal]=self.attempts.get(goal,0)+1
        self.start=self.next=self.now
        self.members={u['id']:u['type'] for u in team}
        self.goal=search.ground_goal=goal
        return self._move('绕行' if flank else '核实',flank or goal,team)

    def summary(self,grid):
        if self.goal:
            return dict(阶段=self.phase,人数=len(self.members),
                        待核实候选=grid.percent(self.goal) if grid else list(self.goal))
