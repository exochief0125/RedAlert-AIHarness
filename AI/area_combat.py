"""A wave keeps a sector, even if its initial landmark disappears.

Only the visible local engagement can override a march. Shared sightings
guide movement and estimates; they never supply an attack ID.
"""
from collections import Counter,deque
from math import dist
from statistics import median_low

from assault_roster import is_naval
from column_route import surface,connected
from cover_tactics import _gun as ground_gun
from defense_layout import GUNS
from factory_space import building_cells
from raid_target import TYPES
from unit_roles import profile
from upgrade_slots import mo_rules


# A raid's capture list intentionally omits airfields. They are still useful
# military objectives. Do not add them to the engineer's target book.
PRODUCTION = TYPES['yard'] | TYPES['factory'] | TYPES['barracks'] | {
    'GAAIRC','GAHPAD','NAAIR','YAAIRF','NASAIR'}


def fire_sources(s, members):
    # The viewer never receives enemy orders. Damage and attacked can describe
    # the same shot; use a set, never count the events as separate hits.
    return {e['other'] for e in s.get('events',()) if e.get('other')
            and e.get('unit') in members and e.get('kind') in ('damage','attacked','killed')
            and 0<=s['frame']-e.get('frame',s['frame'])<=96}


def inside(area,cell):
    return bool(area and area.get('center') and dist(area['center'],cell)<=area.get('radius',18))


def other_owner(area,u):
    return area.get('owner') is not None and area['owner']!=u.get('owner')


def armed(u):
    if (u.get('side')!=2 or u.get('kind') not in (0,1,2) or not u.get('cell')
            or u.get('hp',0)<=0 or u.get('constructing')):
        return False
    return (bool(profile(u['type']).roles & {'armor','inf','siege'})
            or u['type'] in ('MIND','YURI','YURIPR')) and not is_naval(u['type'])


def field_contact(s,area,protected):
    """A real unit can guide a sweep where no building was ever spotted."""
    if not area:
        return None
    foe=min((u for u in s['objects'] if u['id'] not in protected and
             inside(area,u['cell']) and armed(u)),
            key=lambda u:(bool(u.get('shared')),other_owner(area,u),
                          dist(area['center'],u['cell']),u['id']),default=None)
    return dict(foe,current=not foe.get('shared'),last_seen=s['frame']) if foe else None


def _group(foes,line):
    """Do not let one scout draw the whole wave off the main formation."""
    bins=Counter((u['cell'][0]//6,u['cell'][1]//6) for u in foes)
    def density(cell):
        x,y=cell
        return sum(bins[i,j] for i in range(x-1,x+2) for j in range(y-1,y+2))
    centre=max(bins,key=lambda c:(density(c),bins[c],-dist(line,(6*c[0]+3,6*c[1]+3))))
    return [u for u in foes if all(abs(u['cell'][j]//6-centre[j])<=1 for j in (0,1))]


def _crossfire(group,team,wings,line,sources):
    """Keep a small number of in-range hard counters on priority ground threats."""
    targets={}
    for role,kind in (('armor',1),('inf',0)):
        victim=min((u for u in group if u['kind']==kind and not profile(u['type']).air),
                   key=lambda u:(u['id'] not in sources,dist(u['cell'],line),u['hp']),default=None)
        if not victim:
            continue
        ready=[]
        for uid,u in team.items():
            if (uid in wings or uid in targets or role not in profile(u['type']).roles
                    or u.get('Ammo')==0 or not (gun:=ground_gun(u['type']))):
                continue
            gap=dist(u['cell'],victim['cell'])
            if gun[0]<=gap<=gun[1]:
                ready.append((gap,uid))
        for _,uid in sorted(ready)[:min(5,len(team)//5)]:
            targets[uid]=victim['id']
    return targets


def _flanks(s,line,pivot):
    """Two short, observed routes to either side of the same engagement."""
    survey=s.get('survey') or {}
    step=survey.get('stride') or 4
    if 'roads' in survey:
        step=1
    if step not in (1,2,4) or not 0<=s['frame']-survey.get('frame',s['frame'])<=240:
        return ()
    reach=dist(line,pivot)
    if not 5<=reach<=17:
        return ()
    # No guessed landings in shroud, across elevation jumps or through gates.
    known={tuple(p) for p in survey.get('explored',()) if dist(p,line)<=22}
    blocked=set()
    towers=[]
    for u in s['objects']:
        if u['kind']!=3 or u.get('hp',0)<=0 or dist(u['cell'],line)>40:
            continue
        blocked.update(building_cells(u))
        if u['side']==2 and GUNS.get(u['type'],(0,))[0]:
            towers.append((u['cell'],GUNS[u['type']][0]))
    known.difference_update(blocked)
    exact='roads' in survey
    if exact:
        ground=surface(s,line,21)
    else:
        ground={tuple(r[:2]):r for r in survey.get('terrain',())
                if len(r)>=11 and not any(r[5:7]) and r[7] and r[8] and 0<r[10]<65535
                and tuple(r[:2]) in known and dist(r[:2],line)<=20}
    start=min(ground,key=lambda p:dist(p,line),default=None)
    if not start or dist(start,line)>step:
        return ()
    dx,dy=((pivot[i]-line[i])/reach for i in (0,1))
    queue=deque([(start,0)])
    seen={start}
    choices={}
    while queue:
        p,length=queue.popleft()
        x,y=p[0]-line[0],p[1]-line[1]
        forward=x*dx+y*dy
        lateral=x*dy-y*dx
        if (2<=forward<=reach+1 and 4<=abs(lateral)<=9 and 4<=dist(p,pivot)<=10 and
                (not exact or ground[p][1]==0) and all(dist(p,t)>r for t,r in towers)):
            side=lateral>0
            cost=abs(forward-(reach-3))+abs(abs(lateral)-6)+.2*length
            if side not in choices or cost<choices[side][0]:
                choices[side]=(cost,p)
        if length+step>min(21,reach+9):
            continue
        for a,b in ((step,0),(-step,0),(0,step),(0,-step)):
            q=p[0]+a,p[1]+b
            if q in seen or q not in ground:
                continue
            if exact:
                if not connected(ground[p],ground[q]) or ground[q][1]==2:
                    continue
            elif abs(ground[p][3]-ground[q][3])>1 or ground[p][10]!=ground[q][10]:
                continue
            if any((p[0]+a*j//step,p[1]+b*j//step) in blocked for j in range(1,step)):
                continue
            if any(dist(q,t)<=r for t,r in towers):
                continue
            seen.add(q)
            queue.append((q,length+step))
    return tuple(v[1] for v in choices.values()) if len(choices)==2 else ()


class Front:
    def __init__(self,target,advice):
        area=advice.get('area')
        self.area=(dict(area) if inside(area,target['cell']) else
                   dict(center=list(target['cell']),radius=18,label='邻近战区'))
        self.maneuver=advice.get('maneuver','')
        self.adapt_flank=advice.get('adapt_flank') is True and advice.get('method')!='正面'
        self.switches=0
        self.pivot=None
        self.pressure=0
        self.line=None
        self.wings={}
        self.tried=False
        self.turn=0
        self.foes=set()
        self.focus={}
        self.sources=set()
        self.production=target['type'] in PRODUCTION
        self.owner=self.area.get('owner',target.get('owner'))

    def in_reach(self,u):
        """Allow the same base's production fringe, never an unbounded
        jump from one dying target to the next or to a distant enemy."""
        if inside(self.area,u['cell']):
            return True
        return bool(self.line and self.owner is not None and u.get('owner')==self.owner
                    and u['type'] in PRODUCTION
                    and dist(self.area['center'],u['cell'])<=self.area.get('radius',18)+16
                    and dist(self.line,u['cell'])<=18)

    def summary(self,project):
        return {'作战区':[self.area.get('label','战区'),project(self.area['center']),
                        self.area.get('radius',18)],
                '战法':('两翼夹击' if self.wings else '先歼敌群' if self.pivot else
                       '突袭薄弱点' if self.maneuver=='突袭' else '稳步推进'),
                '交战敌军':self.pressure,'两翼人数':len(self.wings),'区内转火':self.switches}

    def objective(self,s,book,target,protected):
        """Reacquire locally, never leapfrog to a remote base via adjacent IDs."""
        def possible(u):
            return (u and u['id'] not in protected and u['side']==2 and
                    u.get('hp',0)>0 and self.in_reach(u))
        if possible(target) and target.get('current') and target['type'] in PRODUCTION:
            self.production=True
            return target
        # A teammate's current factory sighting is an approach coordinate.
        # It must never become a direct attack ID through fog.
        choices=[u for u in book.contacts.values() if possible(u) and
                 (u.get('current') or (u['type'] in PRODUCTION and u['last_seen']==s['frame']))]
        for u in s['objects']:
            if (u['kind']==3 and not u.get('shared') and possible(u) and not u.get('constructing')
                    and u['id'] not in book.contacts):
                row=mo_rules().get(u['type'].lower(),{})
                if u['type'] in PRODUCTION or u['type'] in GUNS or row.get('superweapon') or row.get('superweapon2'):
                    choices.append(dict(u,current=True))
        # Keep the approach through a short lapse in direct visibility.
        # The book has already retired destroyed, captured or revisited sites.
        # Lost vision permits only attack-move to the last known cell.
        if (possible(target) and target['type'] in PRODUCTION
                and s['frame']-target.get('last_seen',-10000)<=144
                and not any(u['type'] in PRODUCTION and u.get('current') for u in choices)):
            return target
        if choices:
            def rank(u):
                gun=GUNS.get(u['type'],(0,))[0]
                core=u['type'] in PRODUCTION
                return (not core,other_owner(self.area,u),not u.get('current'),not gun,
                        not (target and u['id']==target['id']),
                        dist(self.line or self.area['center'],u['cell']),u['id'])
            choice=min(choices,key=rank)
            self.production |= choice['type'] in PRODUCTION
            return choice
        if possible(target) and target['kind']==3:
            return target
        if possible(target) and target.get('current') and armed(target):
            return target
        return field_contact(s,self.area,protected)

    def engage(self,s,team,jobs,target,protected):
        """Return true on a material target change, not each step of a runner."""
        line=tuple(median_low(u['cell'][i] for u in team.values()) for i in (0,1))
        self.line=line
        foes=[u for u in s['objects'] if u['id'] not in protected and not u.get('shared')
              and u['side']==2 and dist(line,u['cell'])<=17 and armed(u)]
        # Leave scattered stragglers to attack-move. A 100-unit column
        # should not wheel around to pursue the same three infantrymen.
        self.foes={u['id'] for u in foes}
        self.sources=fire_sources(s,team)
        changed=False
        threshold=max(2 if self.maneuver=='歼敌' else 3,min(8,len(team)//10))
        # A mobile landmark may be one of the last defenders, but never
        # swivel to chase a lone opponent half a map away from that front.
        final_sweep=target['kind']!=3 and target['id'] in self.foes
        under_fire=len(self.foes & self.sources)
        if not foes or (len(foes)<threshold and not final_sweep and under_fire<3):
            self.pressure=0
            if self.pivot:
                self.pivot=None
                self.wings.clear()
                self.focus.clear()
                self.tried=False
                changed=True
            return changed
        # Select an actual hostile cell in the main cluster, not the
        # midpoint of two unrelated enemy groups or an unseen map location.
        group=_group(foes,line)
        self.pressure=len(foes)
        mid=tuple(median_low(u['cell'][i] for u in group) for i in (0,1))
        pivot=tuple(min(group,key=lambda u:dist(u['cell'],mid))['cell'])
        if not self.pivot or dist(self.pivot,pivot)>4:
            self.wings.clear()
            self.pivot=pivot
            self.tried=False
            changed=True
        if self.wings:
            # Converge after reaching both sides. A blocked wing never
            # leaves the main body waiting for the rest of a fight.
            ready=sum(i in team and dist(team[i]['cell'],p)<=3 for i,p in self.wings.items())
            if ready*3>=len(self.wings)*2 or s['frame']-self.turn>=112:
                self.wings.clear()
                changed=True
        if not self.tried:
            self.tried=True
            fighters=[i for i,u in team.items() if jobs[i] in ('armor','inf') and
                      not u.get('TargetInRange') and not profile(u['type']).air]
            # On a retry, vary only the local approach. Keep the original
            # maneuver for contact thresholds and the committed objective.
            flank=self.maneuver in ('','夹击') or (self.adapt_flank and self.maneuver in ('稳推','歼敌'))
            if (flank and len(group)>=4 and
                    len(team)>=max(24,len(foes)*2) and len(fighters)>=8 and
                    any(not profile(u['type']).air for u in group)):
                flanks=_flanks(s,line,self.pivot)
                if flanks:
                    size=min(len(fighters)//3,len(team)//6)
                    for point in flanks:
                        candidates=[i for i in fighters if i not in self.wings]
                        for i in sorted(candidates,key=lambda i:(dist(team[i]['cell'],point),i))[:size]:
                            self.wings[i]=point
                    self.turn=s['frame']
        self.focus=_crossfire(group,team,self.wings,line,self.sources)
        return changed
