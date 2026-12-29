"""Resolve one model-selected building and screen direction into native place orders."""
from math import atan2, cos, dist, hypot, pi
from bot_rules import STRUCTURES
from upgrade_slots import Slots, mo_rules
from defense_layout import GUNS, choose_defense, home_sites
from tank_posts import fort
from factory_space import clear_sites, site_clearance
from mission_intel import YARDS
from economy import VEHICLE_PLANTS, MINERS

DIRECTIONS=('右','右下','下','左下','左','左上','上','右上')
LAND_PLANTS=VEHICLE_PLANTS|{'NAFIST','NAFISTB'}


def _growth(s):
    uid=s.get('growth_yard')
    if uid is not None:
        return next((u['cell'] for u in s['objects'] if u.get('id')==uid
                     and u['side']==0 and u['kind']==3 and (u.get('hp') or 0)>0
                     and not u.get('constructing') and (u.get('yard') or u['type'] in YARDS)),None)


def _default_anchor(s):
    buildings=[u for u in s['objects'] if u['side']==0 and u['kind']==3 and (u.get('hp') or 0)>0]
    yard=next((u for u in buildings if u.get('yard') or u['type'] in YARDS),None)
    return (yard or buildings[0])['cell'] if buildings else None


def anchor(s):
    return _growth(s) or _default_anchor(s)


def _ordinary(line,t,f):
    if line!='Building' or f.get('placement','building')!='building':
        return False
    rule=mo_rules().get(t.lower(),{})
    return (rule.get('buildcat') in ('power','tech','resource')
            and not rule.get('powersupbuilding') and rule.get('waterbound')!='yes'
            and rule.get('naval')!='yes')


def _sheltered(s,origin,cells,exposed,tight):
    """Keep an independent production line out of the same local firefight.

    Only compare legal, gate-cleared sites of the selected base. All five
    ground plants use a 5 by 3 foundation. Enemy ranges are measured from
    the closest edge, not the NW corner or the camera projection.
    """
    from unit_roles import profile
    from siege_supply import siege_range
    plants=[]
    fire=[]
    cover=[]
    for u in s.get('objects',()):
        p=u.get('cell')
        if not p or (u.get('hp') or 0)<=0 or dist(origin,p)>40:
            continue
        code=u.get('type')
        if u.get('kind')==3 and u.get('side')==0 and code in LAND_PLANTS:
            plants.append(p)
        if u.get('kind')==3 and code in GUNS and not u.get('constructing') and u.get('Online',1):
            reach=GUNS[code][0]
            if reach and u.get('side')==2:
                fire.append((p,reach+4))
            elif reach and u.get('side')==0:
                cover.append((p,reach))
        elif u.get('side')==2 and u.get('kind') in (0,1,2) and code not in MINERS:
            roles=profile(code).roles
            if roles & {'inf','armor','siege'} or code in ('BOREK','IVAN','ENGINEER','YENGINEER','SENGINEER'):
                fire.append((p,max(12,siege_range(code)+4)))
    if not (plants or fire or exposed):
        return None
    # Bound the work on large battlefields and do not count the same
    # stack of infantry dozens of times. Only the worst exposure matters.
    fire=sorted(set((tuple(p),r) for p,r in fire),key=lambda q:dist(origin,q[0])-q[1])[:32]
    narrow={tuple(c) for c in tight}
    def cost(c):
        x,y=c[0]+2,c[1]+1
        spacing=max((max(0,10-dist(c,p)) for p in plants),default=0)
        repeat=max((max(0,10-dist(c,p)) for p in exposed),default=0)
        danger=max((r-hypot(max(0,abs(x-p[0])-2),max(0,abs(y-p[1])-1))
                    for p,r in fire),default=0)
        defended=any(dist((x,y),p)<=reach for p,reach in cover)
        # A damaged neighbouring factory appears in both lists. Penalise
        # it once so its proximity cannot outweigh a direct firing arc.
        return (dist(c,origin)*.65+max(spacing*1.55,repeat*1.75)+max(0,danger)*2
                -1.5*defended+3*(tuple(c) in narrow))
    return min(cells,key=cost)


def _select(s,line,t,direction,cells,exposed=()):
    post=s.get('_outpost')
    if post and line=='Building' and post[0]==t and cells:
        viable=clear_sites(s,t,cells)
        return min(viable or cells,key=lambda c:dist(c,post[1]))
    # Explicit legal coordinates bypass _select.
    growth=_growth(s)
    factory=s['factories'].get(line,{})
    ordinary=_ordinary(line,t,factory)
    origin=growth if growth and ordinary else _default_anchor(s)
    if growth and ordinary:
        direction='就近'
    def rank(pool):
        return choose_defense(s,t,direction,pool) or choose(origin,direction,pool)
    best=rank(cells)
    if (len(cells)<2 or not best or factory.get('placement','building')!='building'
            or not ordinary and t not in GUNS and not fort(t)):
        return best
    # Never resolve a blocked gate by crossing the map to an allied outpost,
    # dropping an expansion or overriding the requested screen direction.
    alternatives=[c for c in cells if dist(c,best)<=12]
    protect=ordinary and t in LAND_PLANTS and origin and dist(origin,best)<=16
    if protect and direction=='就近':
        # A point across the yard can be near the base but far from best.
        # Do not expand the radius to a second base or an allied outpost.
        alternatives=[c for c in cells if dist(origin,c)<=16]
    if origin and direction in DIRECTIONS:
        sector=relative(origin,best)
        alternatives=[c for c in alternatives if relative(origin,c)==sector]
    if growth and ordinary:
        alternatives=[c for c in alternatives if dist(growth,c)<=dist(growth,best)+5]
    elif t in GUNS or fort(t):
        alternatives=home_sites(s,t,alternatives)
    if best not in alternatives:
        return best
    if protect:
        open_sites,tight,_=site_clearance(s,t,alternatives)
        # A tight turn may be worth shelter, but never sacrifice the gate
        # itself when a legal square keeps both production lines open.
        usable=open_sites+tight
        if len(usable)>1:
            safe=_sheltered(s,origin,usable,exposed,tight)
            if safe is not None:
                return safe
        clear=open_sites or tight or alternatives
    else:
        clear=clear_sites(s,t,alternatives)
    return best if best in clear else rank(clear)


def bearing(origin,cell):
    # VERA's isometric projection. On level ground sx=(dx-dy)*30, sy=(dx+dy)*15.
    dx,dy=cell[0]-origin[0],cell[1]-origin[1]
    return atan2(dx+dy,2*(dx-dy))


def relative(origin,point):
    if point==origin:
        return '就近'
    return DIRECTIONS[round(bearing(origin,point)*4/pi)%8]


def reference(s,foes,ore):
    origin=anchor(s)
    if not origin:
        return {}
    out={'中心':origin}
    for label,cells in [('最近已见敌军',[o['cell'] for o in foes]),
                        ('最近已见敌方建筑',[o['cell'] for o in foes if o.get('kind')==3]),
                        ('最近已探矿点',[r[:2] for r in ore])]:
        if cells:
            cell=min(cells,key=lambda c:dist(origin,c))
            out[label]=[relative(origin,cell),round(dist(origin,cell)),cell]
    return out


def preference(a,origin):
    direction=a.get('direction')
    if direction in DIRECTIONS or direction=='就近':
        return direction
    point=a.get('cell')
    if (origin and isinstance(point,list) and len(point)==2 and point!=origin
            and all(type(n)==int and 0<=n<512 for n in point)):
        return relative(origin,point)
    return '就近'


def choose(origin,direction,cells):
    if not cells:
        return None
    if not origin:
        return cells[0]
    # Prefer matching bearings near our own yard. Distant allied bases remain
    # available as a last resort. Preserve native clearance order for equal scores.
    if direction!='就近':
        radius=min(dist(origin,c) for c in cells)+12
        matching=[c for c in cells if dist(origin,c)<=radius and relative(origin,c)==direction]
        if matching:
            cells=matching
    def cost(cell):
        penalty=0 if direction=='就近' else 10*(1-cos(bearing(origin,cell)-DIRECTIONS.index(direction)*pi/4))
        return dist(origin,cell)+penalty
    return min(cells,key=cost)


def ready_for_retry(s,line,t,before):
    now=s['factories'].get(line,{})
    return (before.get('type')==now.get('type')==t and before.get('ready') and now.get('ready')
            and t not in s.get('reserved_buildings',()))


class Placement:
    """One live intent per construction lane. No production is invented on refresh."""
    def __init__(self):
        self.plans={}
        self.attempts={}
        self.staged={}
        self.session=None
        self.remote={}
        self.stranded={}
        self.retry_after={}
        self.exposed={}
        self.sample_frame=-1

    def sync(self,s):
        if s['session']!=self.session:
            self.session=s['session']
            self.plans.clear()
            self.attempts.clear()
            self.staged.clear()
            self.remote.clear()
            self.stranded.clear()
            self.retry_after.clear()
            self.exposed.clear()
            self.sample_frame=-1

    def _check_upgrades(self,s):
        # Never infer an impossible build from a failed placement or a missing preview.
        # Inspect each fresh observation, even while the model or mailbox is busy.
        now=s['frame']
        stuck={}
        slots=None
        for line in STRUCTURES:
            f=s['factories'].get(line,{})
            if f.get('placement')!='upgrade' or f.get('type') in s.get('reserved_buildings',()):
                continue
            slots=slots or Slots(s)
            reason=slots.stranded(f)
            if not reason:
                continue
            t=f['type']
            start,prior=self.stranded.get(t,(now,reason))
            if start>now or prior!=reason:
                start=now
            stuck[t]=(start,reason)
        self.stranded=stuck
        self.retry_after={k:v for k,v in self.retry_after.items() if k in stuck}
        s['upgrade_wait']={t:[now-start,why] for t,(start,why) in stuck.items()}

    def observe(self,s,results=()):
        self.sync(s)
        # Retain real heavy damage through the rebuild delay. A missing
        # object alone could have been sold or captured, so it is no proof.
        now=s['frame']
        if now!=self.sample_frame:
            self.sample_frame=now
            self.exposed={p:f for p,f in self.exposed.items() if 0<=now-f<3600}
            for u in s.get('objects',()):
                if (u.get('side')==0 and u.get('kind')==3 and u.get('type') in LAND_PLANTS
                        and u.get('cell') and not u.get('constructing') and u.get('max')
                        and 0<(u.get('hp') or 0)*4<=u['max']*3):
                    self.exposed[tuple(u['cell'])]=now
        self._check_upgrades(s)
        completed=set()
        for event in results:
            if event['kind']!='place_result':
                continue
            t=event['product']
            if event.get('completed'):
                completed.add(t)
            elif event.get('cell'):
                self.attempts.setdefault(t,{})[tuple(event['cell'])]=s['frame']
        active={}
        for line,(product,direction) in list(self.plans.items()):
            f=s['factories'].get(line,{})
            if product in completed:
                del self.plans[line]
                continue
            if f.get('type')!=product:
                # Allow the short gap between mailbox submission and production.
                if f.get('type') or product not in s.get('reserved_buildings',()):
                    del self.plans[line]
                continue
            if product not in self.stranded:
                active[product]=direction
        self.attempts={t:tried for t,tried in self.attempts.items() if t in active}
        self.remote={t:start for t,start in self.remote.items() if t in active}
        s['auto_place']=active

    def prepare(self,old,s,actions,opts):
        self.sync(s)
        self.staged={}
        origin=_default_anchor(s)
        growth=_growth(s)
        prepared=[]
        proposed={}
        deferred={}
        for idx,a in enumerate(actions):
            product=a.get('product') if isinstance(a,dict) else None
            if isinstance(product,str) and a.get('op') in ('place','queue'):
                line=opts.active.get(product) or opts.lanes.get(product)
                if line in STRUCTURES:
                    local=growth and _ordinary(line,product,s['factories'].get(line,{}))
                    direction=preference(a,growth if local else origin)
                    if a['op']=='place' and product in opts.available:
                        # Old prompts sometimes ask to place before construction.
                        # Player.compile still checks BOTH snapshots and lane availability.
                        a=dict(a,op='queue')
                    elif a['op']=='place':
                        cells=opts.place.get(product,[])
                        cell=a.get('cell')
                        if cell not in cells or 'direction' in a:
                            cell=_select(s,line,product,direction,cells,self.exposed)
                        if cell is not None:
                            a=dict(a,cell=cell)
                        # The entire preview can disappear during inference.
                        # Keep only a direction for an already completed item.
                        before=old['factories'].get(line,{})
                        if (not cells and ready_for_retry(s,line,product,before)
                                and not a.get('units') and line not in self.plans):
                            deferred[idx]=(line,product,direction)
                    proposed[idx]=(line,product,direction)
            prepared.append(a)
        return prepared,proposed,deferred

    def stage(self,proposed,deferred,orders,errors):
        # Player.compile has checked the session, seat and snapshot age. A lost
        # preview needs no mailbox write until a replacement site is available.
        for idx,(line,t,direction) in deferred.items():
            if line not in self.plans and not any(a.get('product')==t for a in orders):
                self.plans[line]=(t,direction)
                errors[:]=[item for item in errors if item[0]!=idx]
        rejected={idx for idx,_ in errors}
        sent={a['product'] for a in orders if a['op'] in ('queue','place')}
        self.staged={line:(product,direction) for idx,(line,product,direction) in proposed.items()
                     if idx not in rejected and product in sent}

    def submitted(self):
        self.plans.update(self.staged)
        self.staged.clear()

    def acknowledge(self,orders,ack):
        statuses=ack.get('statuses',[])
        for i,a in enumerate(orders):
            ok=i<len(statuses) and statuses[i]=='Ok'
            if (a['op']=='queue' and not ok) or (a['op']=='cancel' and ok):
                for line,(t,_) in list(self.plans.items()):
                    if t==a['product']:
                        del self.plans[line]

    def advance(self,s):
        self.observe(s)
        self.staged.clear()
        orders=[]
        # A full slot or a lost host plus repeated empty legal previews for
        # 64 simulation frames. Recheck again before any retry after a refusal.
        for t,(start,_) in self.stranded.items():
            if s['frame']-start>=64 and s['frame']>=self.retry_after.get(t,0):
                orders.append(dict(op='cancel',product=t,units=[]))
                self.retry_after[t]=s['frame']+96
        for line,(t,direction) in list(self.plans.items()):
            f=s['factories'].get(line,{})
            if f.get('type')!=t or not f.get('ready') or t in s.get('reserved_buildings',()):
                continue
            blocked=s.get('blocked_sites',{}).get(t,[])
            cells=[c for c in f.get('sites',[]) if c not in blocked
                   and all(c!=a.get('cell') for a in orders)]
            nearby=home_sites(s,t,cells)
            post=s.get('_outpost')
            if post and line=='Building' and post[0]==t:
                yard=_growth(dict(s,growth_yard=post[2]))
                # Only score previous attempts within the destination base.
                # A never-attempted square back home is irrelevant here.
                nearby=[c for c in nearby if yard and dist(c,post[1])<18 and dist(c,yard)<=16]
                if not nearby:
                    continue
            if cells and not nearby:
                # Give the preview time to refresh. If only distant allied sites
                # remain, return the choice to the model instead of auto-building.
                start=self.remote.setdefault(t,s['frame'])
                if s['frame']-start>=96:
                    self.plans.pop(line,None)
                    s.get('auto_place',{}).pop(t,None)
                continue
            self.remote.pop(t,None)
            cells=nearby
            attempted=self.attempts.get(t,{})
            if cells and attempted:
                oldest=min(attempted.get(tuple(c),-1) for c in cells)
                cells=[c for c in cells if attempted.get(tuple(c),-1)==oldest]
            cell=_select(s,line,t,direction,cells,self.exposed)
            if cell is not None:
                orders.append(dict(op='place',product=t,cell=cell,units=[]))
        return orders
