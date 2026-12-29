"""One autonomous mixed ground force, formed and advanced from seat observations."""
from collections import Counter,deque
from functools import lru_cache
from math import ceil,dist,sqrt

from assault_roster import airborne,aircraft_targets,assembly_points,carrying_cargo,is_naval,roster
from area_combat import Front,armed,field_contact,inside,PRODUCTION
from base_readiness import Situation
from siege_supply import siege_range,standoff
from siege_front import SiegeFront
from column_route import ColumnRoute,MarchProgress,center as column_center,vicinity,rally_origin,surface
from defense_layout import GUNS
from factory_space import apron,building_cells
from high_ground import HighGround,approach
from player_tools import ready
from raid_assets import ENGINEERS
from raid_target import TYPES,eligible_structure
from unit_roles import profile
from upgrade_slots import mo_rules
from wave_muster import Muster,strength


ROLES={'inf':'反步兵','armor':'反装甲','siege':'攻城','aa':'防空','control':'心灵支援'}
CORE=('inf','armor','siege')
CONTROL={'YURI','YURIPR','MIND'}
ESCORT=CONTROL|{'TELE','DISK'}
MIN_FORCE=18
RELIEF_FORCE=13
REVIEW_FRAMES=4800
# Only verified direct-fire tanks, anti-structure infantry and walkers.
# A gun that merely *can* tickle a building is not a replacement.
BREACHERS=frozenset('MTNK KTNK ETNK HTNK JTNK CTNK LTNK QTNK ROACH DRACO KINGS FLAMER SHK'.split())


def _available(u):
    if (u['kind'] not in (0,1) or u.get('deployed') or carrying_cargo(u)
            or airborne(u) or is_naval(u['type']) or u['type'] in ('HTK','SCAR','AHMV','BOREK','ARMA')):
        return False
    p=profile(u['type'])
    if u['type'] in CONTROL or 'aa' in p.roles and 'support' in p.roles:
        return not p.air
    return (not p.air and bool(p.roles & ROLES.keys())
            and not p.roles.intersection(('miner','support','special','scout')))


def mobilizable(u):
    """Roster-qualified ground combatants plus mobile ground-attack airships."""
    # A converted or otherwise unavailable object may still have a friendly
    # position and health, but no command fields. One such ID vetoes a group.
    if u.get('bunker_id') or ('mission' in u and u['mission'] is None and u.get('moving') is None):
        return False
    if _available(u):
        return True
    p=profile(u['type'])
    if u['type'] in ('DISK','TELE'):
        return u['kind']==1 and not u.get('deployed') and not u.get('PassengerCount')
    return (p.air and u['kind']==1 and 'siege' in p.roles and not u.get('PassengerCount')
            and not u.get('deployed') and aircraft_targets(u['type'])[0]
            and mo_rules().get(u['type'].lower(),{}).get('airportbound')!='yes')


def _fighting(u):
    return u.get('TargetInRange') or u.get('CanFireAtTarget') and u.get('target') is not None


def _remaining_structures(s,home,protected):
    # The capture book is deliberately narrow. Never infer a surviving
    # building or a target ID from fog, shared intelligence or the scenario.
    for u in s['objects']:
        if (u['side']==2 and u['kind']==3 and u['id'] not in protected and not u.get('shared')
                and (u.get('hp') or 0)>0 and not u.get('constructing') and u.get('cell')
                and dist(home,u['cell'])>=18 and eligible_structure(u['type'])):
            yield dict(u,current=True,last_seen=s['frame'])


def _home_emergency(s,home,members):
    # The local reserve intercepts small incursions. A group of engineers
    # at an unguarded yard is urgent even though it has no direct firepower.
    intruders=guards=pressure=defense=engineers=0
    threats=Counter()
    cover=Counter()
    for u in s['objects']:
        side=u['side']
        if (side not in (0,2) or u['kind'] not in (0,1) or u.get('hp',0)<=0
                or u.get('constructing') or u['id'] in members
                or dist(u['cell'],home)>(12 if side==2 else 18)):
            continue
        if side==2 and u['type'] in ENGINEERS:
            engineers+=1
            continue
        p=profile(u['type'])
        if (p.air or is_naval(u['type']) or
                p.roles.isdisjoint(CORE) and u['type'] not in CONTROL):
            continue
        if side==2:
            intruders+=1
            pressure+=p.tier
            threats['inf' if u['kind']==0 else 'armor']+=1
        elif not u.get('shared') and mobilizable(u):
            guards+=1
            defense+=p.tier
            for role in ('inf','armor'):
                if role in p.roles:
                    cover[role]+=1
    if engineers>=3 and engineers>guards:
        return True
    # Keep a committed column fighting when local reserves already outnumber
    # the raid and can counter each threat. Never count the column itself.
    if (members and guards>=2*(intruders+engineers) and defense>=2*pressure
            and cover['inf']>=threats['inf']+engineers and cover['armor']>=threats['armor']):
        return False
    return intruders>=3 and (pressure>=8 or intruders>=6 or pressure>defense+2)


def _outmatched(s,goal,team):
    """A conservative veto, using only visible defenders near the objective."""
    weight=air=0
    for u in s['objects']:
        if u['side']!=2 or (u.get('hp') or 0)<=0 or dist(u['cell'],goal)>17:
            continue
        if u['kind']==3:
            if GUNS.get(u['type'],(0,))[0] and not u.get('constructing'):
                weight+=3
            continue
        p=profile(u['type'])
        if not p.roles.intersection(CORE):
            continue
        weight+=p.tier
        air+=int(p.air or u['kind']==2)
    if air>=4 and sum('aa' in profile(u['type']).roles for u in team)*3<air:
        return '缺防空掩护'
    if weight*4>5*sum(profile(u['type']).tier for u in team):
        return '目标守军过强'
    return ''


def _siege_supply(s):
    """Do not waive the actual siege requirement for cost or queue delays."""
    if 'buildable' not in s:
        return True  # unknown tech, not evidence that there is no siege
    offered={a['type'] for a in s['buildable'] if a.get('lane') in (None,'Vehicle','Infantry')
             and a.get('kind',0) in (0,1)}
    offered.update(f.get('type') for name,f in s.get('factories',{}).items()
                   if name in ('Infantry','Vehicle'))
    for row in s.get('commitments') or ():
        offered.update(t for t,_ in row.get('tail',()))
    return any(t and 'siege' in profile(t).roles and _available(dict(type=t,kind=1)) for t in offered)


@lru_cache(maxsize=512)
def _structural_hit(code,target):
    """Base hit against the *actual* target armor, including MO aliases."""
    if code not in BREACHERS:
        return 0
    rules=mo_rules()
    weapon=rules.get(rules.get(code.lower(),{}).get('primary'),{})
    warhead=rules.get(weapon.get('warhead'),{})
    armor=rules.get(target.lower(),{}).get('armor')
    bands={'wood':6,'steel':7,'concrete':8}
    for _ in range(8):
        if not armor:
            break
        modifier=warhead.get('versus.'+armor)
        try:
            if modifier is None and armor in bands:
                modifier=warhead['verses'].split(',')[bands[armor]]
            if modifier is not None:
                value=modifier.strip()
                ratio=float(value.rstrip('%'))/(100 if value.endswith('%') else 1)
                return float(weapon['damage'])*ratio if ratio>=.30 else 0
        except (KeyError,ValueError,IndexError):
            return 0
        armor=rules.get('armortypes',{}).get(armor)
    return 0


def _select(pool,home,substitute_for=None,minimum=MIN_FORCE,field_only=False,muster=None):
    """Count each dual-purpose unit only once. Fill the rarest jobs first."""
    size=(muster or Muster()).places(len(pool),minimum)
    if size<minimum:
        return {}
    profiles={i:profile(u['type']) for i,u in pool.items()}
    # If escorts outnumber the shooters, cap against how many can actually
    # fill the three ground roles, not the count on the whole battlefield.
    shooters=sum(not p.roles.isdisjoint(CORE) and pool[i]['type'] not in ESCORT for i,p in profiles.items())
    escorts=min(size//8,shooters//6)
    controllers=min(size//5,shooters//4) if muster and muster.ready else escorts
    def rank(i):
        p=profiles[i]
        return (-p.tier,-p.cost,-(pool[i].get('PassengerCount') or 0),dist(pool[i]['cell'],home),i)
    order=sorted(pool,key=rank)
    selected={}
    groups={role:[i for i in order if role in profiles[i].roles and pool[i]['type'] not in ESCORT]
            for role in ROLES}
    groups['control']=[i for i in order if pool[i]['type'] in ESCORT]
    # Do not fill the two opening siege slots with short-range infantry
    # while artillery waits in the reserve or is consumed as anti-infantry.
    groups['siege'].sort(key=lambda i:(not standoff(pool[i]['type']),-siege_range(pool[i]['type'])))
    if muster and muster.ready:
        # Select the actual line vehicles before filling every anti-armour
        # position with fragile infantry. Artillery retains its first picks.
        from force_plan import hull
        groups['armor'].sort(key=lambda i:-(pool[i]['hp'] if pool[i]['kind']==1
                                            and hull(pool[i]['type']) else 0))
    groups['control'].sort(key=lambda i:pool[i]['type']!='TELE')
    if substitute_for and len(groups['siege'])<2:
        # Retain every real siege unit. Assign only the missing places, and
        # never take the last three anti-tank or anti-infantry shooters.
        hits={i:_structural_hit(pool[i]['type'],substitute_for) for i in order}
        inf,armor=set(groups['inf']),set(groups['armor'])
        for i in sorted(order,key=hits.get,reverse=True):
            if len(groups['siege'])==2:
                break
            if hits[i]<18 or i in groups['siege']:
                continue
            used={i,*groups['siege']}
            if min(len(inf-used),len(armor-used))>=3 and len((inf|armor)-used)>=6:
                groups['siege'].append(i)
    for role in sorted(CORE[:2] if field_only else CORE,
                       key=lambda r:(r!='siege' or not any(standoff(pool[i]['type']) for i in groups[r]),
                                     len(groups[r]))):
        needed=2 if role=='siege' else 3
        choices=[i for i in groups[role] if i not in selected]
        if len(choices)<needed:
            return {}
        for i in choices[:needed]:
            selected[i]=role
    # Take additional roles in turn. Leave room for a small air screen,
    # never fill the remaining places with pure anti-air units.
    filled=Counter(selected.values())
    pending={role:iter(group) for role,group in groups.items()}
    while len(selected)<size:
        before=len(selected)
        for role in ('aa','control','armor','inf','siege'):
            if len(selected)==size:
                break
            if (role=='aa' and filled[role]>=escorts or role=='control' and filled[role]>=controllers):
                continue
            i=next((i for i in pending[role] if i not in selected),None)
            if i is not None:
                selected[i]=role
                filled[role]+=1
        if len(selected)==before:
            break
    return selected if len(selected)>=minimum else {}


def _point(s,origin,goal,assembly,team,avoid=()):
    """A revealed intermediate cell, never a guessed path across shroud."""
    d=dist(origin,goal)
    if not assembly and (d<=11 or d<=24 and not avoid):
        return tuple(goal)
    leg=min(15,d*.35) if assembly else 20
    occupied=set()
    for u in s['objects']:
        if u.get('kind')==3 and u.get('hp',0)>0:
            occupied.update(building_cells(u))
            occupied.update(apron(u))
    candidates=[]
    for row in (s.get('survey') or {}).get('terrain',()):
        if len(row)<9 or row[6] or not row[7] or not row[8]:
            continue
        point=tuple(row[:2])
        travel=dist(origin,point)
        if not 7<=travel<=leg+5 or point in occupied:
            continue
        left=dist(goal,point)
        if left<=d-6 and (not assembly or left>=12):
            detour=sum(max(0,16-dist(point,p))*2 for p in avoid)
            candidates.append((left+abs(travel-leg)*1.5+detour,point))
    if candidates:
        point=min(candidates)[1]
        # Do not park in weapon range of the objective waiting to be shot.
        return tuple(goal) if not assembly and dist(point,goal)<=8 else point
    if not assembly:
        return tuple(goal)
    # No terrain sample: gather at an actual combatant, away from factory gates.
    here=[tuple(u['cell']) for u in team]
    return min((p for p in here if p not in occupied),
               key=lambda p:sum(dist(p,q) for q in here),default=here[0])


def march_slots(s,point,team):
    """One common objective, multiple nearby stopping cells for a large column."""
    if len(team)<40:
        return {}
    survey=s.get('survey') or {}
    radius=min(8,max(4,ceil(sqrt(len(team)))-2))
    if 'roads' in survey:
        near=vicinity(s,point,radius,parking=True) or {}
        cells=[]
        for p in sorted(near,key=near.get):
            if all(dist(p,c)>=4 for c in cells):
                cells.append(p)
        return _spread(team,cells)
    step=survey.get('stride',4)
    if step not in (1,2,4) or not 0<=s['frame']-survey.get('frame',s['frame'])<=240:
        return {}
    known={tuple(p) for p in survey.get('explored',())}
    if not known:
        return {}
    blocked=set()
    for u in s['objects']:
        if u['kind']==3 and u.get('hp',0)>0 and dist(u['cell'],point)<radius+10:
            blocked.update(building_cells(u))
            blocked.update(apron(u))
    terrain={tuple(r[:2]):r for r in survey.get('terrain',())
             if len(r)>=11 and not any(r[5:7]) and r[7] and r[8] and 0<r[10]<65535
             and dist(point,r[:2])<=radius and tuple(r[:2]) in known and tuple(r[:2]) not in blocked}
    start=tuple(point)
    if start not in terrain:
        return {}
    seen={start}
    todo=deque([start])
    cells=[]
    while todo:
        p=todo.popleft()
        if all(dist(p,c)>=4 for c in cells):
            cells.append(p)
        for x,y in ((step,0),(0,step),(-step,0),(0,-step)):
            q=p[0]+x,p[1]+y
            if q in seen or q not in terrain or terrain[q][10]!=terrain[p][10]:
                continue
            if abs(terrain[q][3]-terrain[p][3])>1 or any(
                    (p[0]+x*k//step,p[1]+y*k//step) in blocked for k in range(1,step)):
                continue
            seen.add(q)
            todo.append(q)
    return _spread(team,cells)


def _spread(team,cells):
    n=min(len(cells),5,ceil(len(team)/24))
    if n<2:
        return {}
    # Pick opposite sides first. Balance nearby units across those lanes.
    chosen=[cells.pop(0)]
    while len(chosen)<n:
        chosen.append(max((c for c in cells if c not in chosen),
                          key=lambda c:min(dist(c,d) for d in chosen)))
    load=Counter()
    slots={}
    for i,u in sorted(team.items()):
        c=min(chosen,key=lambda c:dist(c,u['cell'])+.85*load[c])
        slots[i]=c
        load[c]+=1
    return slots


class AttackHistory:
    """Remember repelled assaults by enemy and *actual* site for this match.

    T numbers, sector labels, individual building IDs and doctrine titles can
    all change between two assaults on the same base. None is a site key.
    """
    SETBACKS={'兵力损失过大','目标守军过强','关键兵种不足','缺防空掩护','队形分散或推进受阻'}
    def __init__(self):
        self.key=None
        self.frame=-1
        self.sites=[]

    def sync(self,s):
        key=(s.get('session'),s.get('house'))
        if key!=self.key or s['frame']<self.frame:
            self.sites.clear()
            self.key=key
        self.frame=s['frame']

    @staticmethod
    def profile(team):
        from force_plan import unique_gun
        types=Counter(u['type'] for u in team)
        n=max(1,len(team))
        q=strength(team)
        return dict(n=n,guns=sum(q for t,q in types.items() if standoff(t)),
                    escorted=any(unique_gun(t) for t in types) and n>=18 and
                             all(sum(q for t,q in types.items() if r in profile(t).roles
                                     and not standoff(t))>=3 for r in ('inf','armor')),
                    aa=sum(q for t,q in types.items() if 'aa' in profile(t).roles),
                    armor=q['前排装甲']/n,power=q['折算战力'],front_hp=q['前排有效血量'],
                    core=dict(types.most_common(3)),roster=tuple(sorted(types)))

    def site(self,target):
        owner=target.get('owner')
        cell=target['cell']
        return min((r for r in self.sites if (owner is None or r['owner'] in (None,owner))
                    and dist(cell,r['cell'])<=18),key=lambda r:dist(cell,r['cell']),default=None)

    def record(self,target,p,reason,frame):
        if reason not in self.SETBACKS:
            return 0
        site=self.site(target)
        if site is None:
            site=dict(owner=target.get('owner'),cell=tuple(target['cell']),losses=deque(maxlen=3),count=0)
            self.sites.append(site)
        if site['owner'] is None:
            site['owner']=target.get('owner')
        site['count']+=1
        site['frame']=frame
        site['losses'].append((p,reason))
        return site['count']

    def blocked(self,target,p):
        site=self.site(target)
        if not site or site['count']<3:
            return False
        # Do not retry on a timer, a renamed doctrine or fresh unit IDs.
        # Compare to the best of the last three failed forces. A new attempt
        # that fails becomes part of the baseline, not a permanent unlock.
        recent=site['losses']
        prior=[old for old,_ in recent]
        power=max(old.get('power',0) for old in prior)
        front=max(old.get('front_hp',0) for old in prior)
        size=max(old['n'] for old in prior)
        # More of the same composition can be a genuinely stronger army.
        # Do not unlock on a head count of wounded replacements alone.
        if power and p.get('power',0)>=power+max(6,.2*power):
            if (p['n']>=size+max(5,ceil(size*.15))
                    or p.get('front_hp',0)>=front+max(600,.4*front)):
                return False
        guns=max(old['guns'] for old in prior)
        # An escorted build-limit-one gun is a new capability, even where
        # the sidebar cannot ever supply four more pieces.
        if p.get('escorted') and not any(old.get('escorted') for old in prior):
            return False
        if p['guns']>=guns+max(4,ceil(guns*.5)):
            return False
        if any(reason=='缺防空掩护' for _,reason in recent):
            if p['aa']>=max(old['aa'] for old in prior)+4:
                return False
        if p['armor']>=max(old['armor'] for old in prior)+.2:
            return False
        # A fourth existing product can enter the top three on a tie. It
        # only represents a new composition if it was genuinely absent.
        if any(q>=p['n']*.25 and all(t not in old.get('roster',old['core']) for old in prior)
               for t,q in p['core'].items()):
            return False
        return True

    def failed_rallies(self,target):
        site=self.site(target)
        if not site or site['count']<3:
            return ()
        last,reason=site['losses'][-1]
        if reason!='队形分散或推进受阻' or not last.get('trapped'):
            return ()
        return tuple(old['trapped'] for old,_ in site['losses'] if old.get('trapped'))

    def report(self,grid):
        pos=grid.percent if grid else list
        def row(site):
            p,_=site['losses'][-1]
            return dict(敌=site['owner'],地点=pos(site['cell']),受挫=site['count'],
                        近因=[why for _,why in site['losses']],上次主力=p['core'],上次远炮=p['guns'],
                        上次战力=p.get('power'),上次前排血量=p.get('front_hp'),
                        对策='换可达集结点、扩大有效战力或换战区' if site['count']>=3 else '复核火力与进路')
        return [row(site) for site in sorted(self.sites,key=lambda r:(r['count']>=3,r['frame']),
                                           reverse=True)[:3]]


class StrikeWave:
    def __init__(self,grid):
        self.grid=grid
        self.history=AttackHistory()
        self.reset()

    def reset(self):
        self.members=set()
        self.air=set()
        self.jobs={}
        self.key=None
        self.phase=''
        self.target=None
        self.reason=''
        self.frame=-1
        self.next_scan=0
        self.sent={}
        self.arrived=0
        self.waiting=''
        self.muster=Muster()
        self.reinforced=0
        self.retry={}
        self.defer={}
        self.lessons=deque(maxlen=4)
        self.high=HighGround()
        self.avoid=[]
        self.slots=None
        self.route=ColumnRoute()
        self.motion=MarchProgress()
        self.vantage=None
        self.front=None
        self.departure=None
        self.breach=SiegeFront()
        self.screening=False
        self.screen_until=self.last_contact=-1000

    @property
    def _pivot(self):
        # Keep the raw contact in Front for danger checks, even if it has
        # no permission to redirect the column.
        return self.front.pivot if self.front and not self.screening else None

    def _engage(self,s,team,target,protected):
        previous=self._pivot
        changed=self.front.engage(s,team,self.jobs,target,protected)
        self.screening=bool(self.front.pivot and target['type'] in PRODUCTION
                            and dist(self.front.line,target['cell'])>24)
        if not self.screening:
            return changed or previous!=self.front.pivot
        # One short window for in-range escorts, independent of the runners'
        # IDs and cells. The column keeps its route, including its waypoints.
        if self.frame-self.last_contact>192:
            self.screen_until=self.frame+96
        self.last_contact=self.frame
        self.front.wings.clear()
        guards={}
        if self.frame<self.screen_until:
            for i,victim in self.front.focus.items():
                if i not in self.air and self.jobs[i] in ('armor','inf') and not standoff(self.types[i]):
                    guards[i]=victim
                    if len(guards)>=len(team)//5:
                        break
        self.front.focus=guards
        return bool(previous)

    def _front_summary(self,project):
        info=self.front.summary(project)
        if self.screening:
            info['战法']='近卫掩护推进' if self.front.focus else '继续向产线推进'
        return info

    def summary(self):
        if not self.members:
            info={'阶段':'补强','原因':self.waiting} if self.waiting else {}
            if info and self.muster.quality:
                info['兵力质量']=dict(self.muster.quality)
            return info
        counts=Counter(self.jobs[i] for i in self.members)
        point=self.grid.percent if self.grid else list
        info={'阶段':self.phase,'兵力':len(self.members),'到位':self.arrived,
              '分工':{ROLES[r]:n for r,n in counts.items()},'当前点':point(self.point)}
        if self.muster.quality:
            info['兵力质量']=dict(self.muster.quality)
        info.update(self.high.summary())
        if self.reinforced:
            info['集结中增编']=self.reinforced
        info.update(self.route.summary(point))
        if self.motion.steps:
            info['实际推进段数']=self.motion.steps
        if self.slots and not self._pivot:
            info['分流落点数']=len(set(self.slots.values()))
        if self.front:
            info.update(self._front_summary(point))
        info.update(self.breach.summary(point,self.phase))
        if self.vantage:
            info['途经高地']=point(self.vantage)
        if special:=sum(self.types[i] in ('TELE','DISK') for i in self.members):
            info['分工']['心灵支援']-=special
            info['分工']['磁控与飞碟']=special
        substitutes=Counter(self.types[i] for i in self.members if self.jobs[i]=='siege'
                            and 'siege' not in profile(self.types[i]).roles)
        if substitutes:
            info['攻城代打']=dict(substitutes)
        if self.air & self.members:
            info['空中支援']=len(self.air & self.members)
        if self.reason:
            info['撤回原因']=self.reason
        else:
            info['目标']=[self.target['type'],point(self.target['cell'])]
            if self.target.get('sweep'):
                info['接触状态']='机动目标失联，前往已知区域核实'
        return info

    def receipt(self,orders,ack,frame):
        self.high.receipt(orders,ack,frame)
        statuses=ack.get('statuses') or []
        for index,a in enumerate(orders):
            code=statuses[index] if index<len(statuses) else None
            for i in a.get('units',()):
                if i not in self.sent or self.sent[i][0]!=frame:
                    continue
                if code=='Ok':
                    self.retry.pop(i,None)
                    continue
                self.sent.pop(i)
                if code is None:
                    continue
                # Repeatedly bisect the refused orders only. Healthy groups
                # continue immediately instead of retrying the same bad ID.
                n=self.retry.get(i,0)+1
                self.retry[i]=n
                if n>=2 and len(a['units'])==1:
                    self.defer[i]=frame+480

    def _stage(self,phase,point):
        self.phase=phase
        self.slots=None
        self.arrival_key=None
        self.motion=MarchProgress()
        self.point=tuple(point)
        self.since=self.progress=self.frame
        self.arrived=self.best=0
        self.distance=None
        self.finish_until=None
        self.sent.clear()
        self.retry.clear()
        if phase in ('集结','回撤'):
            self.high=HighGround()
            self.screening=False
            self.screen_until=self.last_contact=-1000
            if self.front:
                self.front.pivot=None
                self.front.wings.clear()

    def _arrivals(self,s,own,radius,distances):
        survey=s.get('survey') or {}
        nearby={i for i,d in distances.items() if d<=radius}
        if not nearby or self.phase=='攻坚' or 'roads' not in survey:
            return nearby
        key=(self.point,radius,survey.get('frame'))
        if key!=self.arrival_key:
            self.arrival_key=key
            self.local=vicinity(s,self.point,radius)
        if self.local is None:
            return nearby
        return {i for i in nearby if i in self.air or tuple(own[i]['cell']) in self.local}

    def _review(self):
        if not self.target:
            return
        pos=self.grid.percent if self.grid else list
        cell=self.target['cell']
        stall=self.reason=='队形分散或推进受阻'
        summary={'目标':[self.target['type'],pos(cell)],'出发与剩余':[self.initial,len(self.members)],
                 '结束阶段':self.phase,'原因':self.reason or '编队已不在场','末段位置':pos(self.point)}
        if self.muster.quality:
            summary['兵力质量']=dict(self.muster.quality)
        if self.front:
            summary.update(self._front_summary(pos))
        if self.departure:
            departure=self.departure
            if stall and self.phase=='集结' and self.best*2<self.initial:
                departure=dict(departure,trapped=tuple(self.point))
            count=self.history.record(self.target,departure,self.reason,self.frame)
            if count:
                summary['同区累计受挫']=count
                summary['出发远炮']=self.departure['guns']
        swept=None
        if (self.reason=='目标已失效' and self.target['kind']!=3
                and self.front and not self.front.production):
            swept=tuple(self.front.area['center'])
        self.lessons.append(dict(frame=self.frame,cell=tuple(cell),point=self.point,summary=summary,
                                 swept=swept,stall=stall,failed=stall or self.reason in ('兵力损失过大','目标守军过强')))

    def _pool(self,own,homes=None):
        free={i:u for i,u in own.items() if not _fighting(u) and not u.get('target')
              and (not u.get('moving') or (profile(u['type']).air and u.get('destination')==u['cell']))
              and (not u.get('destination') or dist(u['cell'],u['destination'])<=2)
              and u['hp']*2>=(u.get('max') or 1)}
        if homes:
            self.home=max(homes,key=lambda h:sum(dist(h,u['cell'])<=36 for u in free.values()))
        pool={i:u for i,u in free.items() if dist(self.home,u['cell'])<=36}
        if not homes:
            # Keep existing assignments while the column moves to its rally.
            pool={i:u for i,u in pool.items() if i not in self.jobs}
            pool.update({i:own[i] for i in self.members})
        # Airships form a wing, not a substitute for a ground column.
        wings=sorted((i for i,u in pool.items() if profile(u['type']).air),
                     key=lambda i:(dist(pool[i]['cell'],self.home),i))
        slots=min(len(wings),(len(pool)-len(wings))//3) if len(wings)>=2 else 0
        for i in wings[slots:]:
            if i not in self.members:
                del pool[i]
        return pool,set(wings)

    def _join(self,s,own):
        # Never send a trickle of replacements through contested ground.
        # Accumulate a group while the rally is still near home, then seal it.
        if (self.phase!='集结' or not self.muster.ready or self.frame<self.join_after
                or self.frame-self.since>288 or dist(self.point,self.home)>22
                or len(self.members)!=self.initial or _home_emergency(s,self.home,self.members)):
            return
        self.join_after=self.frame+64
        pool,wings=self._pool(own)
        self.muster.assess(s,self.home,pool)
        room=self.muster.places(len(pool),MIN_FORCE)-self.initial
        if room<5 or not self.muster.ready:
            return
        roster=_select(pool,self.home,self.target['type'],field_only=self.target['kind']!=3,muster=self.muster)
        batch=[i for i in roster if i not in self.jobs][:room]
        if len(batch)<5:
            return
        self.members.update(batch)
        self.air.update(wings.intersection(batch))
        self.types.update({i:own[i]['type'] for i in batch})
        self.jobs.update({i:roster[i] for i in batch})
        self.muster.enlist(own[i] for i in batch)
        self.departure=self.history.profile(list(self.muster.roster.values()))
        self.initial+=len(batch)
        self.reinforced+=len(batch)
        self.slots=None

    def _form(self,s,book,own,protected):
        self.waiting=''
        self.muster.quality={}
        homes=assembly_points(s)
        if not homes:
            return False
        pool,wings=self._pool(own,homes)
        self.muster.assess(s,self.home,pool)
        minimum=(RELIEF_FORCE if self.muster.age>=480 and len(pool)<MIN_FORCE+6 else MIN_FORCE)
        if len(pool)<minimum+(3 if minimum==RELIEF_FORCE else 6):
            if 'buildable' in s:
                self.waiting=f'基地可集结{len(pool)}人，等混编主力'
            return False
        order={t:n for n,k in enumerate(('yard','factory','barracks','tech','refinery','power'))
               for t in TYPES[k]}
        choices=[u for u in book.contacts.values() if u['type'] in order and u['side']==2
                 and u['id'] not in protected and self.frame-u['last_seen']<=2700
                 and dist(self.home,u['cell'])>=18]
        advice=s.get('_doctrine',{})
        areas=[a for a in (advice.get('area'),advice.get('next_area')) if a and a.get('center')]
        def sector(u):
            return next((n for n,a in enumerate(areas) if inside(a,u['cell'])),len(areas))
        # Non-book defences and superweapons require personal line of sight.
        for u in s['objects']:
            if (u['side']!=2 or u['kind']!=3 or u['id'] in protected or u.get('shared')
                    or not u.get('hp') or u.get('constructing') or dist(self.home,u['cell'])<18
                    or u['id'] in book.contacts):
                continue
            row=mo_rules().get(u['type'].lower(),{})
            if (u['type'] in PRODUCTION or u['type'] in GUNS
                    or (row.get('superweapon') or row.get('superweapon2')) and eligible_structure(u['type'])):
                choices.append(dict(u,current=True,last_seen=self.frame))
        if not choices:
            choices.extend(_remaining_structures(s,self.home,protected))
        recent=[r for r in self.lessons if self.frame-r['frame']<REVIEW_FRAMES]
        for area in areas:
            if not any(inside(area,u['cell']) for u in choices):
                contact=field_contact(s,area,protected)
                if contact and dist(self.home,contact['cell'])>=18:
                    # A new patrol ID does not justify repeating an empty sweep.
                    # Reopen the sector for real forces or an uncovered base.
                    if any(r.get('swept') and (inside(area,r['swept']) or inside(area,r['cell']))
                           for r in recent):
                        foes={u['id'] for u in s['objects'] if u['id'] not in protected
                              and armed(u) and inside(area,u['cell'])}
                        if len(foes)<6 and not foes.intersection(Situation(s).gaps):
                            continue
                    choices.append(contact)
        self.avoid=[r['point'] for r in recent if r['stall']]
        if not choices:
            if 'buildable' in s:
                self.waiting=f'可集结{len(pool)}人，侦察敌方生产基地'
            return False
        if _home_emergency(s,self.home,set()):
            self.waiting='优先迎击基地近敌'
            return False
        team=_select(pool,self.home,minimum=minimum,muster=self.muster)
        # Both strategic advice and the two automatic front suggestions can
        # point at a patrol. A thin spot elsewhere does not make it a relief
        # mission. Match a substantial uncovered raid to its actual sector.
        relief=set()
        if any(u['kind']!=3 for u in choices):
            for alert in Situation(s).alarms:
                if alert['gap']>=3:
                    relief.update(n for n,a in enumerate(areas)
                                  if inside(a,alert['enemy']['cell']))
        towers=[(u['cell'],GUNS[u['type']][0]) for u in s['objects']
                if u['side']==2 and u['kind']==3 and u.get('hp',0)>0 and not u.get('constructing')
                and GUNS.get(u['type'],(0,))[0]]
        guns=[siege_range(own[i]['type']) for i in team if standoff(own[i]['type'])]
        def hardened(u):
            local=[reach for cell,reach in towers if dist(cell,u['cell'])<=17]
            return len(local)>=3 and sum(r>max(local) for r in guns)<2

        plants={sector(u) for u in choices if u['type'] in PRODUCTION}
        def route_rank(u):
            zone=sector(u)
            blocked=any((dist(u['cell'],r['cell'])<=16 or
                         zone<len(areas) and inside(areas[zone],r['cell'])) and
                        (r['failed'] or advice.get('method')=='换线') for r in recent)
            # Rejecting one approach must not exclude the only known target.
            production=u['type'] in PRODUCTION
            raid=(advice.get('maneuver')=='突袭' and zone<len(areas) and u['current']
                  and u['type'] in (PRODUCTION-TYPES['yard'] | TYPES['refinery']))
            mismatch=zone<len(areas) and areas[zone].get('owner') is not None and (
                     areas[zone]['owner']!=u.get('owner'))
            # Honour direct orders. Otherwise keep a recent factory ahead of
            # patrols and outlying utilities, favouring a thinner approach if
            # the chosen column cannot outrange overlapping ground defences.
            explicit=bool(advice.get('explicit_area') and zone==0)
            # A personally sighted defence/superweapon on a designated
            # front, or a requested refinery raid, remains a valid mission.
            military=(zone<len(areas) and zone not in plants and u['current']
                      and u['kind']==3 and (u['type'] not in order or raid))
            priority=(0 if zone in relief and u['kind']!=3 else
                      1 if military or production and self.frame-u['last_seen']<=480 else 2)
            return (not explicit,blocked,priority,production and hardened(u),zone,
                    mismatch,not raid,not production,u['id']!=advice.get('target'),not u['current'],
                    (self.frame-u['last_seen'])//360,order.get(u['type'],6),dist(self.home,u['cell']),u['id'])
        choices.sort(key=route_rank)
        # Do not stare at a heavily defended yard if a known factory or
        # refinery on the other flank is within reach of the same force.
        need_siege=_siege_supply(s)
        if not team and 'buildable' in s:
            self.waiting=f'可集结{len(pool)}人，待补反步、反甲或攻城兵'
        unsafe={}
        paused=False
        retries={}
        for target in choices:
            zone=sector(target)
            if zone in unsafe:
                self.waiting=unsafe[zone]
                continue
            if target['kind']!=3:
                self.jobs=team or _select(pool,self.home,minimum=minimum,field_only=True,muster=self.muster)
            elif not team and need_siege:
                continue
            else:
                self.jobs=team or _select(pool,self.home,target['type'],minimum,muster=self.muster)
            if not self.jobs:
                continue
            team_units=[own[i] for i in self.jobs]
            departure=self.history.profile(team_units)
            regroup=None
            if self.history.blocked(target,departure):
                # A local assembly failure is not evidence that the enemy
                # beat this army. Require a *different*, verified rally for
                # the quorum on the same bank before repeating this mission.
                trapped=self.history.failed_rallies(target)
                if trapped:
                    key=(trapped,tuple(self.jobs))
                    if key not in retries:
                        retries[key]=rally_origin(s,surface(s),team_units,target['cell'],trapped,retry=True)
                    regroup=retries[key]
                if not regroup:
                    paused=True
                    continue
            area=areas[zone] if zone<len(areas) else None
            if area and (danger:=_outmatched(s,area['center'],team_units)):
                self.waiting=unsafe[zone]=danger
                continue
            self.waiting=_outmatched(s,target['cell'],team_units)
            if not self.waiting:
                break
        else:
            if paused:
                self.waiting='同区三次受挫，暂停同案，扩大有效战力、换战区或改进集结点'
            return False
        self.waiting=self.muster.hold(s,self.jobs,target,area,recent)
        if self.waiting:
            return False
        self.target=target
        self.departure=departure
        self.front=Front(target,dict(advice,area=area,adapt_flank=bool(self.history.site(target))))
        self.breach=SiegeFront()
        self.direct=target['id'] not in book.contacts
        self.reinforced=0
        self.join_after=self.frame+64
        self.vantage=None
        if advice.get('method')=='高地' and s.get('_high_offer'):
            self.vantage=approach(s,self.grid,self.home,target['cell'],s['_high_offer'])
        self.members=set(self.jobs)
        self.air=set(wings)&self.members
        self.initial=len(self.members)
        self.types={i:own[i]['type'] for i in self.members}
        self.rally=_point(s,self.home,target['cell'],True,[own[i] for i in self.jobs],self.avoid)
        self.route.plan(s,team_units,self.vantage or target['cell'],self.avoid,gather=True,regroup=regroup)
        if self.route.end is not None:
            start=column_center(team_units) or self.home
            if regroup:
                self.rally=regroup
            elif self.route.targets and dist(start,self.route.targets[0])<=20:
                self.rally=self.route.targets.popleft()
            else:
                # Do not marshal on the river bank merely because it faces a base.
                self.rally=self.route.gather or min((tuple(u['cell']) for u in team_units),key=lambda p:dist(start,p))
        self._stage('集结',self.rally)
        return True

    def _end(self):
        self.members.clear()
        self.muster=Muster()
        self.sent.clear()
        self.reason=self.phase=''
        self.next_scan=self.frame+192
        return []

    def _orders(self,own,arrived,limit,held=()):
        orders=[]
        groups={}
        contact=self._pivot if self.phase in ('推进','攻坚') else None
        # The sector landmark is for navigation. A second, independent
        # structure order would split one volley between the yard and a gun.
        mark=self.breach.mark
        for i in self.jobs:
            if i not in self.members or i in held:
                continue
            u=own[i]
            focus=(not contact and self.phase=='攻坚' and self.target['current'] and self.target['kind']==3
                   and (not mark or mark['id']==self.target['id'])
                   and self.target['id'] not in self.breach.blocked
                   and self.jobs[i]!='control' and (self.jobs[i]=='siege' or 'siege' in profile(u['type']).roles)
                   and (i in self.air or dist(u['cell'],self.point)<=14))
            breach=(self.phase in ('推进','攻坚') and i in self.breach.assigned
                    and self.breach.mark and (i not in self.air or self.frame-self.since>=80 or contact))
            if (_fighting(u) and self.phase!='回撤' and not focus and not breach
                    and (not contact or u.get('target') in self.front.foes)):
                continue
            destination=self.point
            if self.phase in ('集结','回撤'):
                if i in arrived:
                    continue
                op='move'
            elif breach:
                op='attack'
                destination=self.breach.mark['id']
                if u.get('target')==destination and (_fighting(u) or u.get('moving')):
                    continue
            elif self.screening and i in self.front.focus:
                op='attack'
                destination=self.front.focus[i]
            elif contact:
                if i in self.front.focus:
                    op='attack'
                    destination=self.front.focus[i]
                else:
                    op='attack_move'
                    destination=self.front.wings.get(i,contact)
            elif i in self.air and self.frame-self.since<80:
                # Do not let the fast Basilisks outrun their armor screen.
                continue
            elif focus:
                op='attack'
                destination=self.target['id']
                if u.get('target')==self.target['id']:
                    continue
            else:
                op='attack_move'
                if (self.phase!='攻坚' and i in arrived
                        and not (i in self.sent and self.sent[i][1]=='attack')):
                    continue
            if (not contact and self.slots and op in ('move','attack_move')
                    and self.phase in ('集结','推进','回撤')):
                destination=self.slots.get(i,destination)
            prev=self.sent.get(i)
            if prev and prev[1]==op and prev[3]==destination:
                if self.frame-prev[0]<112 or u.get('moving') and dist(prev[2],u['cell'])>=2:
                    continue
            failures=self.retry.get(i,0)
            groups.setdefault((op,failures,destination),[]).append(i)
        # If other subsystems consumed most slots, maintain the breach first.
        primary=self.breach.mark and self.breach.mark['id']
        for op,failures,destination in sorted(groups,key=lambda key:not (key[0]=='attack' and key[2]==primary)):
            ids=groups[op,failures,destination]
            if not ids or len(orders)>=limit:
                continue
            # Bound the size even when several refused subgroups coalesce.
            chunk=min(64,ceil(len(ids)/2),64 >> min(6,failures-1)) if failures>=2 else 64
            for start in range(0,len(ids),chunk):
                if len(orders)>=limit:
                    break
                group=ids[start:start+chunk]
                order=dict(op=op,units=group)
                if op=='attack':
                    order['target']=destination
                else:
                    order['cell']=list(destination)
                orders.append(order)
                for i in group:
                    self.sent[i]=(self.frame,op,tuple(own[i]['cell']),destination)
        return orders

    def _finishing(self,own,target):
        # One bounded extension, not renewed on each hit. Only count guns
        # physically at the objective with a confirmed firing solution.
        if (self.phase!='攻坚' or self._pivot or not target or not target['current']
                or not target.get('max') or not 0<target['hp']<=target['max']*.35
                or len(self.members)<max(8,ceil(self.initial*.4))):
            return False
        guns=sum(1 for i in self.members if own[i].get('target')==target['id']
                 and self.jobs[i]!='control' and (self.jobs[i]=='siege' or 'siege' in profile(self.types[i]).roles)
                 and _fighting(own[i]) and dist(own[i]['cell'],target['cell'])<=14)
        if guns<2:
            return False
        if self.finish_until is None:
            self.finish_until=self.frame+192
        return self.frame<self.finish_until

    def advance(self,s,book,protected=(),limit=8):
        frame=s['frame']
        self.history.sync(s)
        key=(s.get('session'),s.get('house'))
        if key!=self.key or frame<self.frame:
            self.reset()
            self.key=key
        if not ready(s):
            self.reset()
            return []
        if frame==self.frame or frame<self.next_scan:
            return []
        self.frame=frame
        protected=set(protected)
        book._sync(s)
        self.defer={i:end for i,end in self.defer.items() if end>frame}
        own={u['id']:u for u in roster(s,protected)[0] if u['id'] not in self.defer and mobilizable(u)}
        # Unarmed AA escorts are omitted from the direct-attack roster.
        for u in s['objects']:
            if (u['type'] in ('COYO','HURR') and u['id'] not in protected
                    and u['side']==0 and not u.get('shared') and not u.get('constructing')
                    and u.get('hp',0)>0 and u['id'] not in self.defer and mobilizable(u)):
                own[u['id']]=u
        if not self.members:
            if limit<=0:
                return []
            if not self._form(s,book,own,protected):
                self.next_scan=frame+48
                return []
        self.members={i for i in self.members if i in own and own[i]['type']==self.types[i]}
        if not self.members:
            if self.phase!='回撤':
                self._review()
            return self._end()
        if limit>0:
            self._join(s,own)
        target=book.contacts.get(self.target['id'])
        if self.direct:
            target=next((dict(u,current=True) for u in s['objects'] if u['id']==self.target['id']
                         and u['type']==self.target['type'] and u['side']==2 and u.get('hp',0)>0
                         and not u.get('shared')),None)
        if self.phase!='回撤':
            target=self.front.objective(s,book,target,protected)
            if not target and self.target['kind']==3:
                # Finish a second exposed structure without a round trip
                # home. Do not follow a chain of sites across the map.
                local=(u for u in _remaining_structures(s,self.home,protected)
                       if inside(self.front.area,u['cell'])
                       and (self.front.owner is None or u.get('owner')==self.front.owner))
                target=min(local,key=lambda u:dist(u['cell'],self.target['cell']),default=None)
            if not target and self.target['kind']!=3 and not self.front.production:
                # Only a newly sighted local producer can replace a lost patrol.
                # A distant or recently repelled attack must go through muster.
                owner=self.front.area.get('owner',self.target.get('owner'))
                producers=[u for u in book.contacts.values() if u['side']==2
                           and u['id'] not in protected and u['type'] in PRODUCTION
                           and u.get('current') and (owner is None or u.get('owner')==owner)
                           and dist(u['cell'],self.home)>=18
                           and not self.history.blocked(u,self.departure)
                           and dist(u['cell'],self.front.area['center'])<=self.front.area.get('radius',18)+16
                           and not any(r['failed'] and frame-r['frame']<REVIEW_FRAMES
                                       and dist(u['cell'],r['cell'])<=16 for r in self.lessons)]
                if producers:
                    target=min(producers,key=lambda u:dist(u['cell'],self.target['cell']))
                    self.front=Front(target,dict(maneuver=self.front.maneuver,adapt_flank=self.front.adapt_flank))
                    self.vantage=None
                    self.route.plan(s,[own[i] for i in self.members],target['cell'],self.avoid)
                    if self.phase!='集结':
                        self._stage('推进',self.route.targets.popleft() if self.route.targets else target['cell'])
            # A contact slipping out of sight en route does not invalidate
            # the whole front. Sweep its last position once, never shoot a
            # lost ID or follow a runner outside the assigned area.
            if (not target and not self.front.production and self.target['kind'] in (0,1,2)
                    and self.target['id'] not in protected
                    and inside(self.front.area,self.target['cell'])
                    and not any(u['id']==self.target['id'] and u['side']!=2 for u in s['objects'])
                    and sum(i not in self.air and dist(own[i]['cell'],self.target['cell'])<=8
                            for i in self.members)<min(3,len(self.members))):
                target=dict(self.target,current=False,sweep=True)
                if self.phase=='攻坚' and not self.target.get('sweep'):
                    self._stage('攻坚',target['cell'])
            if (target and target['id']!=self.target['id'] and self.departure
                    and self.history.blocked(target,self.departure)):
                target=None
            if target and target['id']!=self.target['id']:
                self.front.switches+=1
                self.direct=target['id'] not in book.contacts
                if self.phase=='攻坚' and (target['kind']==3 or dist(self.point,target['cell'])>6):
                    self._stage('攻坚',target['cell'])
            if target and self.phase in ('推进','攻坚'):
                team={i:own[i] for i in self.members}
                if self._engage(s,team,target,protected):
                    # A moving infantry cluster can redirect escorts but must
                    # not interrupt a salvo which was just ordered.
                    for i in self.members:
                        if i not in self.breach.assigned or not self._pivot:
                            self.sent.pop(i,None)
                self.breach.observe(s,self.front,team,self.jobs,target,protected,self.phase)
                if self.breach.gain==frame:
                    self.progress=frame
        if target:
            if (self.phase=='攻坚' and target['id']==self.target['id']
                    and (target.get('hp') or 0)<(self.target.get('hp') or 0)):
                self.progress=frame
            self.target=target
        if self.phase in ('集结','推进','攻坚'):
            team=[own[i] for i in self.members]
            if self.motion.advanced(frame,team):
                self.progress=frame
            if target and not self._pivot and self.phase!='集结' and self.route.invalidated(s):
                was_complete=self.route.complete
                self.route.plan(s,team,self.vantage or target['cell'],self.avoid)
                if self.route.targets:
                    self._stage('推进',self.route.targets.popleft())
                elif self.phase=='推进' and (was_complete or self.route.complete):
                    self._stage('推进' if self.vantage else '攻坚',self.vantage or target['cell'])
        radius=max(5,ceil(sqrt(len(self.members))))
        distances={i:dist(own[i]['cell'],self.point) for i in self.members}
        arrived=self._arrivals(s,own,radius,distances)
        # Trucks, cliffs and choke points slow a column. Track its physical
        # progress before the first member reaches the waypoint's radius.
        middle=sorted(distances.values())[len(distances)//2]
        if self.distance is None:
            self.distance=middle
        elif middle<=self.distance-2:
            self.distance=middle
            self.progress=frame
        self.arrived=len(arrived)
        if self.arrived>self.best:
            self.best=self.arrived
            self.progress=frame
        quorum=ceil(len(self.members)*(.7 if frame-self.since>=200 else .8))
        if self.phase=='集结' and len(self.members)>=40 and self.frame-self.since<360:
            quorum=ceil(len(self.members)*(.8 if frame-self.since>=200 else .9))
        def covers(group):
            # A DUNE assigned as anti-infantry can still demolish buildings
            # when a dedicated gunner goes down. Reassess actual capabilities.
            return all(any(self.jobs[i]==role or self.jobs[i]!='control' and role in profile(self.types[i]).roles
                           for i in group) for role in (CORE if self.target['kind']==3 else CORE[:2]))
        if self.phase=='回撤':
            if (self.arrived>=quorum and not self.breach.cover) or frame-self.since>900:
                return self._end()
        else:
            present={i:own[i] for i in self.members}
            engaged=bool(target and self.breach.sustaining(frame,present,target))
            # A player task, a loaded garrison or a temporary order rejection
            # can remove IDs from the column without causing casualties.
            missing=set(self.jobs)-self.members
            if missing:
                missing.difference_update(u['id'] for u in s['objects'] if u['side']==0 and u.get('hp'))
            depleted=(len(missing)*3>=self.initial or len(self.members)<12)
            if not target or target['id'] in protected or target['side']!=2:
                self.reason='目标已失效'
            elif not engaged and (danger:=_outmatched(s,target['cell'],[own[i] for i in self.members])):
                self.reason=danger
            elif not engaged and self.front.pivot and (danger:=_outmatched(s,self.front.pivot,[own[i] for i in self.members])):
                self.reason=danger
            elif not engaged and (frame-self.progress>480 or frame-self.since>max(1200,min(5400,1200+self.motion.steps*240))):
                self.reason='队形分散或推进受阻'
            elif _home_emergency(s,self.home,self.members):
                self.reason='基地遇袭'
            elif (depleted and self.breach.hit_factory and target['type'] not in PRODUCTION
                  and not any(u['type'] in PRODUCTION and u['side']==2 and self.front.in_reach(u)
                              and u['id'] not in protected and frame-u['last_seen']<=480
                              for u in book.contacts.values())):
                self.reason='产线失联后整队'
            elif not engaged and depleted:
                if not self._finishing(own,target):
                    self.reason='兵力损失过大'
            elif not engaged and not covers(self.members) and not self._finishing(own,target):
                self.reason='关键兵种不足'
            if self.reason:
                self.breach.screen(frame,{i:own[i] for i in self.members},self.reason)
                self._review()
                self._stage('回撤',self.rally)
                arrived=self._arrivals(s,own,radius,{i:dist(own[i]['cell'],self.point) for i in self.members})
                self.arrived=len(arrived)
            elif (not self._pivot and self.phase!='攻坚' and frame>self.since and len(arrived)>=quorum
                  and covers(arrived)
                  and (self.phase!='集结' or self.muster.ahead(present,arrived,frame-self.since))
                  and sum(bool(_fighting(own[i])) for i in self.members)<=len(self.members)//5):
                goal=tuple(target['cell'])
                if self.vantage and (dist(self.point,self.vantage)<=radius or
                                     dist(self.point,goal)<dist(self.vantage,goal)):
                    self.vantage=None
                dest=self.vantage or goal
                if self.route.end is not None and dist(dest,self.route.end)>12:
                    self.route.plan(s,team,dest,self.avoid)
                if self.route.end is not None:
                    # A partial survey cannot disprove the engine's longer route.
                    point=self.route.targets.popleft() if self.route.targets else tuple(dest)
                else:
                    point=_point(s,self.point,dest,False,(),self.avoid)
                self._stage('攻坚' if point==goal else '推进',point)
                arrived=set()
        extra,held=[],set()
        if self.phase=='回撤':
            held=set(self.breach.holding(frame,own))
        elif (not self._pivot and self.phase in ('推进','攻坚') and target and target['kind']==3 and target.get('current')
                and (not self.breach.mark or self.breach.mark['id']==target['id'])
                and target['id'] not in self.breach.blocked
                and s.get('_doctrine',{}).get('method') in (None,'高地','换线')
                and s.get('survey') and limit>1):
            extra,held=self.high.orders(s,target,own,self.members,min(2,limit-1))
            for i in held:
                self.sent.pop(i,None)
        elif self.high.trials:
            self.high=HighGround()
        if self.slots is None and self.phase in ('集结','推进','回撤'):
            self.slots=march_slots(s,self.point,{i:own[i] for i in self.members})
        return extra+self._orders(own,arrived,limit-len(extra),held)
