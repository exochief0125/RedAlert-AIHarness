"""Airport-bound aircraft need a real object to attack; a cell is only a flyby."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import dist

from assault_roster import aircraft_targets
from bot_rules import AIRFIELDS, PAD_AIRCRAFT
from defense_layout import GUNS
from economy import MINERS
from raid_target import TYPES
from unit_roles import profile
from upgrade_slots import mo_rules


SUPPORT={'HBIRD','DUST','SEIZER'}
RETURNING=(7,12)
TASKS={'attack_move','attack','move','move_to_object','guard','stop','scatter',
       'enter','force_attack','plan_waypoint','plan_connect'}
INDUSTRY=TYPES['yard']|TYPES['factory']|TYPES['barracks']|TYPES['refinery']|AIRFIELDS
SPECIAL_BUILDINGS=INDUSTRY|TYPES['tech']|TYPES['power']|set(GUNS)
# MO 3.3.6 ARTMO DockingOffset0..3 relative to each foundation's NW
# corner. Two adjacent fields can be closer to each other's parked planes.
STANDARD=((1,0),(1,3),(2,1),(2,4))
OFFSETS={'YAAIRF':((2,1),(2,3),(1,2),(1,4)),
         'GAHPAD':((0,0),(0,3),(1,1),(1,4))}


def _dock_distance(here,pad):
    x,y=pad['cell']
    return min(dist(here,(x+dx,y+dy)) for dx,dy in OFFSETS.get(pad['type'],STANDARD))


@lru_cache(maxsize=32)
def _data(code):
    r=mo_rules().get(code.lower(),{})
    return int(r.get('ammo',0)),{t.strip().upper() for t in r.get('dock','').split(',')}


def _foe(e):
    if (e.get('side')!=2 or e.get('shared') or not e.get('type') or not e.get('cell')
            or (e.get('hp') or 0)<=0 or e.get('constructing') or (e.get('iron_curtain_frames') or 0)>0):
        return False
    row=mo_rules().get(e['type'].lower(),{})
    return not (row.get('category')=='civilian' or row.get('fakeof')
                or row.get('spawned')=='yes' or row.get('selectable')=='no'
                or row.get('wall')=='yes')


def _fits(code,e):
    if e['kind']==3 and code in SUPPORT:
        return False
    air=e['kind']==2 or (e['kind']!=3 and profile(e['type']).air)
    return aircraft_targets(code)[int(air)]


def strike_candidate(code,e):
    """Total assault and autonomous sorties must agree before counting a launch."""
    return _foe(e) and _fits(code,e)


def awaiting_reload(u):
    if u.get('mission') in RETURNING or u.get('Ammo')==0:
        return True
    return (u['type'] in PAD_AIRCRAFT and not u.get('moving')
            and u.get('mission') in (0,5,11,255)
            and (u.get('Ammo') or 0)<_data(u['type'])[0])


def _pick(code,foes,aim,exclude=None):
    """Concentrate flights of the same type on one valuable, reachable object."""
    def rank(e):
        t=e['type']
        if e['kind']==3:
            value=(9 if t in TYPES['factory'] else 8 if t in TYPES['yard'] else
                   7 if t in INDUSTRY else 6 if t in GUNS else 4)
            if code=='FORTRESS':
                value+=6
        elif e['kind']==1:
            value=11 if code not in ('FORTRESS','VENOM') and t not in MINERS else 5
        else:
            value=10 if code=='VENOM' else 3
        gap=dist(e['cell'],aim) if aim else 0
        return (-value, gap, e['hp']/max(1,e.get('max') or e['hp']), e['id'])
    return min((e for i,e in foes.items() if i!=exclude and _fits(code,e)
                and (not aim or dist(e['cell'],aim)<=22)
                and (e['kind']!=3 or e['type'] in SPECIAL_BUILDINGS
                     or mo_rules().get(e['type'].lower(),{}).get('superweapon'))),
               key=rank,default=None)


@dataclass
class Flight:
    code:str
    op:str
    aim:tuple
    target:int
    dock:int
    issued:int
    ammo:int
    best:float
    progress:int
    diverted:bool=False
    probe:bool=False


class AirSortie:
    def __init__(self):
        self.active={}
        self.pending={}
        self.after={}
        self.visited={}
        self.denied={}
        self.session=None
        self.frame=-1
        self.probe_due=0
        self.probe_search=None

    def summary(self,grid=None):
        project=grid.percent if grid else list
        return [[i,a.code,{'move':'侦察','enter':'返航','attack':'攻击'}[a.op],
                 a.target if a.target is not None else project(a.aim)] for i,a in list(self.active.items())[:12]]

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses') or ()
        # The squad controller may split earlier ground commands. Match the
        # final command by plane and destination, not its old array index.
        index={(i,a['op'],a.get('target') or tuple(a.get('cell') or ())):n
               for n,a in enumerate(orders) for i in a.get('units',())}
        for flights in self.pending.values():
            for uid,f in flights:
                n=index.get((uid,f.op,f.target or f.aim))
                if n is None:
                    continue
                if n>=len(statuses) or statuses[n]!='Ok':
                    self.after[uid]=frame+32
                    if f.op=='attack':
                        self.denied[uid,f.target]=frame+160
                    continue
                self.active[uid]=f
                if f.op=='move':
                    self.visited[f.aim]=frame+960
                    if f.probe and self.probe_search:
                        # A flight may be refused or removed by another player
                        # command. Count only accepted orders, never a sighting.
                        self.probe_search.send(f.aim,air=True)
                        self.probe_due=frame+720
        self.pending.clear()
        self.probe_search=None

    def _plan(self,u,request,foes,bases,auto,hold,front,directed):
        uid,t,here=u['id'],u['type'],u['cell']
        now=self.frame
        mission=u.get('mission')
        ammo=u.get('Ammo')
        if ammo is None or mission is None:
            return
        full,docks=_data(t)
        pads=[p for p in bases.values() if p['type'] in docks]
        nearest=min(pads,key=lambda p:_dock_distance(here,p),default=None)
        near=bool(nearest and _dock_distance(here,nearest)<=4)
        parked=near and not u.get('moving') and mission in (0,5,11,255)
        a=self.active.get(uid)
        if a and a.probe and request:
            # A newer model or player request may pre-empt a volunteer.
            self.active.pop(uid,None)
            a=None
        if a and a.code!=t:
            del self.active[uid]
            a=None
        dock=(bases.get(a.dock) if a and not parked else None) or nearest
        def order(op,point,target=None,diverted=False):
            return Flight(t,op,tuple(point),target,dock['id'] if dock else None,
                          now,ammo,dist(here,point),now,diverted)
        def recall():
            if not parked and dock and (not a or a.op!='enter' or now-a.issued>=96):
                return order('enter',dock['cell'],dock['id'])
        if mission in RETURNING:
            # VERA may keep the old target ID throughout its landing manoeuvre.
            if a and a.op!='enter':
                a.issued=now
                a.op='enter'
                a.target=a.dock
            return
        if a and parked and (now-a.issued>=40 or (a.op=='enter' and directed)):
            if a.op=='attack' and a.ammo==ammo and a.target in foes:
                self.denied[uid,a.target]=now+240
            self.active.pop(uid,None)
            a=None
            if not (directed and request and request['op']=='attack' and ammo>=full):
                self.after[uid]=now+24
                return
        if not directed and now<self.after.get(uid,-1):
            return
        req=request or {}
        op=req.get('op')
        if hold or op in ('stop','enter','guard','scatter') or ammo<=0:
            return recall()
        if directed and op=='attack' and (not a or a.op!='enter'):
            chosen=foes.get(req.get('target'))
            if (chosen and _fits(t,chosen) and not awaiting_reload(u)
                    and (not a or a.target!=chosen['id'])):
                return order('attack',chosen['cell'],chosen['id'])
        if a:
            if a.op=='enter':
                return recall()
            if now-a.issued<24:
                return
            target=foes.get(a.target)
            point=target['cell'] if target else a.aim
            gap=dist(here,point)
            if gap+1<a.best or ammo<a.ammo:
                a.best,a.progress,a.ammo=gap,now,ammo
            if a.op=='move':
                if gap<=(3 if a.probe else 6) or now-a.progress>=80 or now-a.issued>1200:
                    return recall()
                return
            # Do not restart the same attack on every inference. Reassess on
            # loss of sight or when a plane circles without spending ordnance.
            if target and now-a.progress<144 and now-a.issued<1500:
                return
            self.denied[uid,a.target]=now+360
            if not directed and not a.diverted and t not in SUPPORT:
                other=_pick(t,foes,a.aim,a.target)
                if other and (uid,other['id']) not in self.denied:
                    return order('attack',other['cell'],other['id'],True)
            return recall()
        if mission==1 and u.get('target') in foes:
            # Adopt a still-locked strike after a lost receipt or controller
            # restart, so it also has a deadline if it never spends ammo.
            enemy=foes[u['target']]
            self.active[uid]=order('attack',enemy['cell'],enemy['id'])
            return
        if near and ammo<full:
            return
        if not request and (not parked or not auto or t in SUPPORT):
            if not near and mission in (1,2,5,11):
                return recall()
            return
        target=foes.get(req.get('target'))
        if target and (not _fits(t,target) or (uid,target['id']) in self.denied):
            target=None
        point=req.get('cell')
        if op=='attack' and not target:
            return recall()
        if not target and op in ('attack_move','force_attack',None) and t not in SUPPORT:
            options={k:e for k,e in foes.items() if (uid,k) not in self.denied}
            target=_pick(t,options,point or front)
            if not target and not point:
                target=_pick(t,options,None)
        if target:
            return order('attack',target['cell'],target['id'])
        # A position in the dark is not a target. Make one pass, never a patrol.
        if (point and dock and dist(point,dock['cell'])>6
                and all(dist(point,p)>4 for p in self.visited)):
            return order('move',point)
        if request:
            return recall()

    def _probe(self,s,search,planes,bases,foes,requests,reserved,orders):
        """One spare, fully refuelled strike aircraft. Only public starts
        or previously observed production cells. No inferred enemy slots."""
        from super_fire import recon_available
        if (self.frame<self.probe_due or len(orders)>=32 or not bases or
                any(f.op=='move' for f in self.active.values()) or
                any(a.get('op')=='superweapon' for a in orders) or
                any(r['op'] in ('move','attack_move','force_attack') for r in requests.values())):
            return
        # Don't trade a strike already available on a real producer for a
        # speculative second front. Ground scouts and radar remain free.
        if any(e['kind']==3 and e['type'] in INDUSTRY for e in foes.values()):
            return
        point=search.priority(air=True)
        if not point or any(dist(point,p)<=4 for p in self.visited):
            return
        if any(sw.get('ready') and recon_available(s,sw.get('type','').lower(),point)
               for sw in s.get('superweapons',())):
            return
        choices=[]
        for i,u in planes.items():
            t=u['type']
            if (i in reserved or i in self.active or i in requests or t in SUPPORT
                    or self.frame<self.after.get(i,0) or u.get('target') or u.get('moving')
                    or u.get('mission') not in (0,5,11,255) or u.get('hp',0)*2<(u.get('max') or 0)):
                continue
            full,docks=_data(t)
            if not full or (u.get('Ammo') or 0)<full:
                continue
            pad=next((p for p in bases.values() if p['type'] in docks
                      and _dock_distance(u['cell'],p)<=4 and dist(point,p['cell'])>6),None)
            if pad is None:
                continue
            # Even a lone fighter can scout. Keep it at home if a real,
            # attackable hostile threat has already reached the apron.
            if any(dist(e['cell'],pad['cell'])<=16 and _fits(t,e) for e in foes.values()):
                continue
            rule=mo_rules().get(t.lower(),{})
            choices.append((-int(rule.get('sight',0)),-int(rule.get('speed',0)),i))
        if choices:
            return min(choices)[-1],point

    def batch(self,s,orders,scouts,*,auto=True,hold=False,front=None,reserved=(),avoid=(),
              routes=None,directed=(),search=None):
        session=s.get('session'),s.get('house')
        if session!=self.session or s['frame']<self.frame:
            self.__init__()
            self.session=session
        self.frame=s['frame']
        self.pending.clear()
        self.probe_search=None
        for table in (self.after,self.denied,self.visited):
            for k in [k for k,until in table.items() if until<=self.frame]:
                del table[k]
        planes={u['id']:u for u in s['objects'] if u.get('kind')==2 and u.get('type')}
        managed={i:u for i,u in planes.items() if u['type'] in PAD_AIRCRAFT
                 and u.get('side')==0 and not u.get('shared') and (u.get('hp') or 0)>0 and u.get('cell')}
        self.active={i:a for i,a in self.active.items() if i in managed and i not in reserved}
        # Spawned fighters and missiles belong to their parent, not to a
        # player-defined patrol. Keep non-air members of mixed orders intact.
        split={i for i,u in planes.items() if u['type'] in PAD_AIRCRAFT or
               mo_rules().get(u['type'].lower(),{}).get('spawned')=='yes'}
        if not split:
            return
        if routes is not None:
            for ids in list(routes):
                if not split.isdisjoint(ids):
                    route=routes.pop(ids)
                    rest=tuple(i for i in ids if i not in split)
                    if rest:
                        routes.setdefault(rest,route)
        requests={}
        kept,marks=[],[]
        for n,act in enumerate(orders):
            units=act.get('units',[])
            if act['op'] in TASKS and not split.isdisjoint(units):
                req=act
                if act['op']=='plan_waypoint':
                    from player_tools import WAYPOINT
                    req=dict(act,op=WAYPOINT.get(act.get('waypoint'),'stop'))
                if n in scouts:
                    req=dict(act,op='move')
                for i in units:
                    if i in managed and act['op']!='plan_connect':
                        requests.setdefault(i,req)
                rest=[i for i in units if i not in split]
                if not rest:
                    continue
                act=dict(act,units=rest)
            if n in scouts:
                marks.append(len(kept))
            kept.append(act)
        orders[:],scouts[:]=kept,marks
        if not managed:
            return
        foes={e['id']:e for e in s['objects'] if _foe(e) and e['id'] not in avoid}
        bases={b['id']:b for b in s['objects'] if b.get('side')==0 and b.get('kind')==3
               and b.get('type') in AIRFIELDS and b.get('cell') and (b.get('hp') or 0)>0
               and not b.get('constructing') and not b.get('shared')}
        groups=defaultdict(list)
        probes=set()
        scout=None
        if auto and not hold and not directed and search and search.points:
            candidate=self._probe(s,search,managed,bases,foes,requests,reserved,orders)
            if candidate:
                scout,point=candidate
                self.probe_search=search
        for uid,u in managed.items():
            if uid in reserved:
                continue
            req=requests.get(uid)
            if uid==scout:
                req=dict(op='move',cell=list(point))
            f=self._plan(u,req,foes,bases,auto,hold,front,uid in directed)
            if f:
                if uid==scout and f.op=='move':
                    f.probe=True
                if f.op=='move' and req['op'] in ('attack_move','force_attack'):
                    # No visible lock: one scout is sufficient for a blind
                    # bombing order. A deliberate scout group stays intact.
                    if f.aim in probes:
                        continue
                    probes.add(f.aim)
                groups[f.op,f.target or f.aim].append((uid,f))
        def priority(key):
            return 0 if key[0]=='enter' else 1 if any(i in requests for i,_ in groups[key]) else 2
        for key in sorted(groups,key=priority):
            op,dest=key
            for start in range(0,len(groups[key]),64):
                if len(orders)>=32:
                    return
                flights=groups[key][start:start+64]
                arg={'cell':list(dest)} if op=='move' else {'target':dest}
                self.pending[len(orders)]=flights
                orders.append(dict(op=op,units=[i for i,_ in flights],**arg))

    def drive(self,s,orders,scouts,priority,field,player,urgent=False):
        reserved=priority.reserved.copy()
        if priority.returning:
            reserved.update(priority.returning.reserved)
        directed=set()
        if priority.attack and (urgent or not priority.attack.done):
            directed=priority.attack.members
        # Completed player production stays in delivered until the next
        # production request. It must still answer a subsequent all-out order.
        if priority.active:
            reserved.update(priority.delivered-directed)
        front=None
        avoid={a['target'] for a in orders if a['op'] in ('capture','enter') and 'target' in a}
        if priority.operation and priority.operation.target:
            avoid.add(priority.operation.target['id'])
        if field:
            reserved.update(field.protected)
            avoid.update(field.special.targets|field.support.targets)
            wave=field.wave
            if wave.members and wave.target and not wave.reason:
                front=wave.target['cell']
        halt=priority.latest_assault[1] in ('retreat','stop')
        self.batch(s,orders,scouts,auto=bool(field and not priority.active and not urgent),
                   hold=bool(field.hold if field else halt),front=front,
                   reserved=reserved,avoid=avoid,routes=player.routes,directed=directed,
                   search=getattr(field,'search',None))
