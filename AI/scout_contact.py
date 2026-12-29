"""Close, opportunistic fire for scouts. Never delegate the route to attack-move."""
from collections import defaultdict, deque
from functools import lru_cache
from math import dist

from defense_layout import GUNS
from unit_roles import profile
from upgrade_slots import mo_rules

DOGS={'DOG','ADOG','YDOG'}


def _air(u):
    return u['kind']==2 or profile(u['type']).air


def _health(u):
    return min(1,u['hp']/max(1,u.get('max') or u['hp']))


def _class(u):
    return 'aa' if _air(u) else 'inf' if u['kind']==0 else 'armor'


@lru_cache(maxsize=512)
def _weapon(code,air):
    """Unpromoted mobile weapon only. Don't count a scanner or deployed GI gun."""
    rules=mo_rules()
    row=rules.get((code or '').lower(),{})
    for k in ('primary','secondary','weapon1','weapon2'):
        name=row.get(k,'')
        gun=rules.get(name,{})
        if (not gun or gun.get('neveruse')=='yes' or name.endswith('scanner')
                or float(gun.get('damage') or 0)<=1):
            continue
        shot=rules.get(gun.get('projectile'),{})
        if (shot.get('aa')!='yes' if air else shot.get('ag')=='no'):
            continue
        return float(gun.get('range') or 0),float(gun.get('minimumrange') or 0)
    return 0,0


def _can(u,e):
    if u.get('Ammo')==0 or u.get('PassengerCount') or u.get('deployed'):
        return False
    if u['type'] in DOGS:
        return _class(e)=='inf' and e['type'] not in DOGS and not e.get('deployed')
    return _class(e) in profile(u['type']).roles


def _risk(e,air):
    t=e['type']
    if e['kind']==3:
        if e.get('Online')==0:
            return 0
        return GUNS.get(t,(7 if e.get('bunker_occupant') or e.get('Occupants') else 0,0))[int(air)]
    if t in DOGS:
        return 0 if air else 3
    reach=_weapon(t,air)[0]
    if not air and t in ('YURI','YURIPR','MIND','REPU','KAOS','DRON'):
        reach=max(reach,8)
    return reach


def _valid(u):
    return (u.get('cell') and u.get('type') and (u.get('hp') or 0)>0 and not u.get('shared')
            and u['kind'] in (0,1,2) and not u.get('Transport') and not u.get('bunker_id')
            and not u.get('constructing') and not u.get('deployed')
            and not ('mission' in u and u['mission'] is None and u.get('moving') is None))


def _command(ids,action):
    op,p=action
    order=dict(op=op,units=ids)
    if op=='attack':
        order['target']=p
    elif op=='move':
        order['cell']=list(p)
    return order


class Patrol:
    """One member's route and firing leash. Never recruit a replacement by ID."""
    def __init__(self,u,goal,now):
        self.code=u['type']
        self.goal=tuple(goal)
        self.start=now
        self.trail=deque([tuple(u['cell'])],maxlen=10)
        self.mode='侦察'
        self.focus=None
        self.last=-1000
        self.sent=None
        self.arrived=None
        self.escape=None
        self.cancel=None
        self.hp=u['hp']
        self.reason=''
        self.done=False
        self.best=dist(u['cell'],goal)
        self.moved=now

    def _back(self,s,u,danger):
        # Prefer the proven approach. With no trail, use only revealed,
        # compatible terrain on the safe side of the contact.
        here=u['cell']
        def margin(p):
            return min((dist(p,c)-r for c,r in danger),default=0)
        def safer(p):
            if dist(here,p)<3:
                return False
            return all(dist(p,c)>min(dist(here,c)+1,r+2) for c,r in danger)
        recent=[p for p in self.trail if safer(p)]
        if recent:
            return min(recent,key=lambda p:abs(dist(here,p)-9))
        survey=s.get('survey') or {}
        naval=mo_rules().get(self.code.lower(),{}).get('naval')=='yes'
        explored=set(map(tuple,survey.get('explored',())))
        pts=[tuple(row[:2]) for row in survey.get('terrain',())
             if len(row)>=10 and tuple(row[:2]) in explored and (_air(u) or (not row[6] and
                (row[9] if naval else row[7+u['kind']])))
             and 3<=dist(here,row[:2])<=13 and safer(row[:2])]
        return max(pts,key=lambda p:margin(p)-.4*abs(dist(p,here)-8),default=None)

    def _escape(self,s,u,danger,why):
        now=s['frame']
        self.mode='脱离'
        self.reason=why
        self.escape=self._back(s,u,danger)
        self.until=now+144
        return ('move',self.escape) if self.escape else ('stop',None)

    def decide(self,s,u,party,enemies,avoid):
        now,here=s['frame'],u['cell']
        lost=(self.hp-u['hp'])/max(1,u.get('max') or self.hp)
        self.hp=u['hp']
        if self.mode=='脱离':
            move=('move',self.escape) if self.escape else ('stop',None)
            if self.sent!=move:
                # A full mailbox, failed send or negative ACK is not a retreat.
                # "moving" may still describe the original advance.
                self.until=now+144
                return move
            if now>=self.until:
                self.done=True
                return
            if self.escape and dist(here,self.escape)>2:
                if now-self.last>=40 and (u.get('target') or not u.get('moving')):
                    return 'move',self.escape
            elif u.get('target') and now-self.last>=32:
                return 'stop',None
            return
        local=[(d,e) for e in enemies if (d:=dist(here,e['cell']))<=19]
        friends=[f for f in party if dist(here,f['cell'])<=6 and _health(f)>.4]
        danger=[]
        threats=[]
        targets=[]
        reason=''
        air=_air(u)
        for d,e in local:
            t=e.get('type') or ''
            if not t:
                if d<7 and e['kind']!=3:
                    reason='近处未知单位'
                    danger.append((e['cell'],6))
                continue
            reach=_risk(e,air)
            if t in DOGS and u['kind']!=0:
                reach=0
            # Leave a reaction margin for the next bot snapshot. Include shared
            # vision defensively, never as a direct target lock.
            toward=dist(self.goal,e['cell'])<dist(self.goal,here)
            if reach and d<=reach+(3 if toward or self.focus else 1.5):
                danger.append((e['cell'],reach))
                if e['kind']==3:
                    reason='防御火力'
                else:
                    threats.append(e)
                    if (not _can(u,e) or not any(_can(f,e) for f in friends) or
                            t in DOGS and u['type'] in DOGS):
                        reason='兵种不利'
                    elif d<=reach and _weapon(self.code,_air(e))[0]+1<d:
                        reason='敌军射程占优'
            if (e['kind']==3 or e.get('shared') or e['id'] in avoid or
                    not _can(u,e) or mo_rules().get(t.lower(),{}).get('category')=='civilian'):
                continue
            weapon,minimum=_weapon(self.code,_air(e))
            if not weapon or d<minimum:
                continue
            # A dog can finish a short pounce. A ranged scout must never walk
            # into the opponent's position just to acquire a shot.
            if d>weapon+(.8 if self.code in DOGS else 0):
                continue
            if self.focus and dist(e['cell'],self.anchor)>2.5:
                continue
            targets.append((e['id']!=self.focus,not reach,_health(e),d,e['id'],e))
        if threats:
            capable=[f for f in friends if any(_can(f,e) for e in threats)]
            if (len(threats)>len(capable) or
                    sum(_health(e) for e in threats)>sum(_health(f) for f in capable)+.1):
                reason='附近敌军占优'
            elif len(threats)==len(capable) and any(self._outmatched(u,e) for e in threats):
                reason='火力不利'
            elif self.code in DOGS and any(e['type'] not in DOGS and
                    dist(here,e['cell'])>2.6 for e in threats):
                reason='近战不冲火线'
        if (danger or targets) and (_health(u)<=.4 or lost>=.28):
            reason='损伤过重'
        if not targets and u.get('target') and (u.get('moving') or u.get('destination')):
            # A native auto-acquisition may happen at or even beyond the
            # waypoint. Don't follow an out-of-range target into the fog.
            chasing=next((e for d,e in local if e['id']==u['target']),None)
            if chasing:
                reason='中断自动追击'
                danger.append((chasing['cell'],3))
        if reason:
            return self._escape(s,u,danger,reason)
        if self.focus:
            current=next((e for _,e in local if e['id']==self.focus and not e.get('shared')),None)
            if current:
                if current['hp']<self.last_hp:
                    self.last_hp,self.progress=current['hp'],now
                if (not targets or min(targets)[4]!=self.focus or
                        dist(here,self.origin)>3 or now-self.progress>=96 or now-self.began>=192):
                    return self._escape(s,u,danger or [(current['cell'],3)],'停止追击')
            else:
                self.focus=None
        if targets:
            e=min(targets)[-1]
            if not self.focus:
                self.focus=e['id']
                self.anchor=tuple(e['cell'])
                self.origin=tuple(here)
                self.began=self.progress=now
                self.last_hp=e['hp']
            self.mode='交火'
            self.reason=e['type']
            if self.sent!=('attack',self.focus) or (u.get('target')!=self.focus and now-self.last>=40):
                return 'attack',self.focus
            return
        if lost>=.28:
            return self._escape(s,u,danger,'未知火力')
        if not danger and dist(here,self.trail[-1])>=2:
            self.trail.append(tuple(here))
        resume=self.mode=='交火'
        self.mode='侦察'
        self.reason=''
        if dist(here,self.goal)<=2 or self.arrived is not None:
            if self.arrived is None:
                self.arrived=now
            if now-self.arrived>=120:
                self.done=True
            if (u.get('target') or dist(here,self.goal)>3) and now-self.last>=24:
                return self._escape(s,u,danger,'到点不追击')
            return
        if self.best-dist(here,self.goal)>=1 or resume:
            self.best=dist(here,self.goal)
            self.moved=now
        if now-self.start>=1800 or now-self.moved>=360:
            self.done=True
            return 'stop',None
        if resume or self.sent!=('move',self.goal) or (now-self.last>=80 and
                (not u.get('moving') or u.get('target'))):
            return 'move',self.goal

    def _outmatched(self,u,e):
        if self.code in DOGS and dist(u['cell'],e['cell'])<=2.6 and e['type'] in (
                'E1','E2','INIT','ENGINEER','YENGINEER','SENGINEER','FENGINEER'):
            return False
        profile_e=profile(e['type'])
        return ((e['kind']==u['kind'] and e['hp']>u['hp']*1.5)
                or (profile_e.cost>2*max(100,profile(self.code).cost)
                    and _health(e)>.5 and _class(u) in profile_e.roles)
                or _risk(e,_air(u))>_weapon(self.code,_air(e))[0]+1)


def advance_route(s,routes,team,goal):
    """Legacy commander and single engineer scout have no bot batch ACK.
    Check progress from the next snapshot and retry only on a stalled route.
    """
    enemies=[u for u in s['objects'] if u['side']==2 and (u.get('hp') or 0)>0
             and u.get('cell') and not u.get('constructing')]
    grouped=defaultdict(list)
    for u in team:
        i=u['id']
        run=routes.get(i)
        if not _valid(u):
            continue
        if not run or run.goal!=tuple(goal) or run.code!=u['type']:
            routes[i]=run=Patrol(u,goal,s['frame'])
        if not run.done and (act:=run.decide(s,u,team,enemies,())):
            grouped[act].append(i)
            run.last,run.sent=s['frame'],act
    return [_command(ids,act) for act,ids in grouped.items()]


class Recon:
    """Bot mailbox adapter. Keep the order positions of all other controllers."""
    def __init__(self):
        self.active={}
        self.pending={}
        self.towers={}
        self.last_command=0

    def drive(self,s,orders,scouts,priority,player,field,micro=None):
        stamp,cmd=priority.latest_assault
        halt=cmd if stamp>self.last_command and cmd in ('retreat','stop') else None
        self.last_command=stamp
        if not scouts and not self.active:
            return
        busy=priority.reserved.copy()
        busy.update(getattr(priority,'sentries',()))
        busy.update(getattr(getattr(priority,'standing',None),'reserved',()))
        if priority.returning:
            busy.update(priority.returning.reserved)
        if priority.attack and not priority.attack.done:
            busy.update(priority.attack.members)
        for group in player.routes:
            busy.update(group)
        avoid=set()
        if priority.operation and priority.operation.target:
            avoid.add(priority.operation.target['id'])
        if field:
            busy.update(field.protected)
            avoid.update(field.support.targets|field.special.targets)
        home=field.plan.homes[0] if field and field.plan.homes else None
        self.batch(s,orders,scouts,busy,avoid,halt,home,micro=micro)

    @property
    def members(self):
        return set(self.active)

    def summary(self,grid=None):
        groups=defaultdict(list)
        for i,p in self.active.items():
            groups[p.goal,p.mode,p.reason].append(i)
        project=grid.percent if grid else list
        return [[ids[:8],project(goal),mode,why] for (goal,mode,why),ids in list(groups.items())[:5]]

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses',[])
        for n,batch in self.pending.items():
            ok=n<len(statuses) and statuses[n]=='Ok'
            for i,act in batch.items():
                run=self.active.get(i)
                if run is None:
                    continue
                if ok:
                    run.last,run.sent=frame,act
                    if run.cancel==act:
                        del self.active[i]
                elif run.cancel or run.mode=='脱离':
                    run.sent=None
                elif run.sent is None:
                    del self.active[i]
                else:
                    run.sent=None
                    # A refused target or a missed retreat must not leave the
                    # engine free to chase. Reassess from a fresh snapshot.
                    if act[0]=='attack':
                        run.focus=None
        self.pending.clear()

    def batch(self,s,orders,scouts,reserved=(),avoid=(),halt=None,home=None,limit=32,micro=None):
        """Called once per writable snapshot after all explicit orders."""
        now=s['frame']
        self.pending.clear()
        incoming={n:orders[n] for n in scouts}
        if not incoming and not self.active:
            return
        own={u['id']:u for u in s['objects'] if u['side']==0 and _valid(u)}
        blocked=set(reserved)
        blocked.update(i for n,a in enumerate(orders) if n not in incoming for i in a['units'])
        # A priority operation can take over a scout between compilation
        # and this write. Never put its participants back into a move.
        if incoming:
            kept,remap=[],{}
            claimed=set()
            for n,a in enumerate(orders):
                if n in incoming:
                    ids=[i for i in a['units'] if i in own and i not in blocked and i not in claimed]
                    if not ids:
                        continue
                    claimed.update(ids)
                    a=dict(a,units=ids)
                remap[n]=len(kept)
                kept.append(a)
            if micro and len(kept)!=len(orders):
                micro.pending={remap[n]:v for n,v in micro.pending.items() if n in remap}
            orders[:]=kept
            incoming={remap[n]:orders[remap[n]] for n in incoming if n in remap}
        self.active={i:p for i,p in self.active.items() if i in own and i not in blocked
                     and own[i]['type']==p.code and not p.done}
        first={}
        for n,a in incoming.items():
            for i in a['units']:
                first[i]=n
                p=self.active.get(i)
                if not p or (tuple(a['cell'])!=p.goal and p.mode!='脱离'):
                    self.active[i]=Patrol(own[i],a['cell'],now)
        enemies=[u for u in s['objects'] if u['side']==2 and (u.get('hp') or 0)>0
                 and u.get('cell') and not u.get('constructing')]
        # Remember revealed fixed guns only as hazards, never as live targets.
        for u in s['objects']:
            self.towers.pop(u['id'],None)
        for e in s.get('events',()):
            if e.get('kind')=='killed':
                self.towers.pop(e.get('unit'),None)
        for uid,(seen,tower) in list(self.towers.items()):
            if now-seen>1200 or any(dist(tower['cell'],u['cell'])<=3 for u in own.values()):
                del self.towers[uid]
            else:
                enemies.append(tower)
        for e in enemies:
            if e.get('type') in GUNS and e['id'] not in self.towers:
                self.towers[e['id']]=(now,dict(e,shared=True))
        parties=defaultdict(list)
        for i,p in self.active.items():
            if p.mode!='脱离':
                parties[p.goal].append(own[i])
        batches=defaultdict(lambda:defaultdict(list))
        for i,p in self.active.items():
            if halt:
                p.cancel=('move',tuple(home)) if halt=='retreat' and home else ('stop',None)
            if p.cancel:
                act=p.cancel
            else:
                act=p.decide(s,own[i],parties[p.goal],enemies,avoid)
            if i in first:
                # Repeated model routes must not displace a fight or withdrawal.
                act=act or p.sent or ('stop',None)
            if act:
                batches[first.get(i)][act].append(i)
        def send(n,act,ids):
            order=_command(ids,act)
            if n==len(orders):
                orders.append(order)
            else:
                orders[n]=order
            self.pending[n]=dict.fromkeys(ids,act)
        scouts.clear()
        for n,a in incoming.items():
            parts=batches[n]
            if len(orders)+len(parts)-1>limit:
                send(n,('stop',None),a['units'])
                continue
            for idx,(act,ids) in enumerate(parts.items()):
                slot=len(orders) if idx else n
                send(slot,act,ids)
                if act==('move',tuple(a['cell'])):
                    scouts.append(slot)
        for act,ids in sorted(batches[None].items(),key=lambda v:v[0][0]=='attack'):
            for offset in range(0,len(ids),64):
                if len(orders)>=limit:
                    return
                send(len(orders),act,ids[offset:offset+64])
