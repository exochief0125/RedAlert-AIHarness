"""Board existing nearby riflemen into idle combat platforms. Own skirmish seat only."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from math import dist

from capabilities import enabled, items, manual_carrier
from player_tools import ready
from upgrade_slots import mo_rules


# Gunner modes and open-top passenger weapon slots are distinct in MO.
# STING's only alternate weapon is its engineer's repair beam. Keep engineers
# for oil/capture tasks and leave pure transports to the raid controller.
PLATFORMS = frozenset('FV AMC TENGU STNK BFRT CNTR APOC JACKAL'.split())
RIFLES = frozenset('E1 GGI ENFO SNIPE E2 FLAKT SHK SHOCK FLAMER INIT HARP DUNE KNIGHT COVE'.split())


@lru_cache(maxsize=1)
def pairings():
    rules = mo_rules()
    available = {}
    for code in sorted(PLATFORMS):
        vehicle = rules.get(code.lower(), {})
        if not manual_carrier(vehicle) or vehicle.get('initialpayload.types'):
            continue
        allowed = items(vehicle, 'passengers.allowed')
        for troop in sorted(RIFLES):
            p = rules.get(troop.lower(), {})
            if (not p or allowed and troop.lower() not in allowed
                    or int(p.get('size',1)) != 1 or int(vehicle.get('sizelimit',0)) < 1):
                continue
            if enabled(vehicle,'gunner') and p.get('ifvmode','').isdigit():
                weapon = vehicle.get('weapon'+str(1+int(p['ifvmode'])))
            elif enabled(vehicle,'opentopped'):
                weapon = p.get('secondary' if p.get('opentransportweapon')=='1' else 'primary')
            else:
                continue
            w = rules.get(weapon,{})
            if not w.get('damage','').isdigit() or int(w['damage']) < 2 or enabled(w,'suicide'):
                continue
            air = enabled(rules.get(w.get('projectile'), {}), 'aa')
            available[code,troop] = (air, int(w['damage']), float(w.get('range',0)))
    return available


def available(u):
    return (u.get('side') == 0 and not u.get('shared') and not u.get('constructing')
            and u.get('cell') and (u.get('hp') or 0) > 0 and u['hp']*2 >= (u.get('max') or 1)
            and not u.get('bunker_id') and not u.get('deployed')
            and not u.get('MindControlled') and not u.get('mind_controlled')
            and not u.get('target') and not u.get('TargetInRange')
            and not u.get('iron_curtain_frames'))


def idle(u):
    return (not u.get('moving') and u.get('mission') in (None,5,11)
            and not u.get('destination'))


def space(u):
    used, free = u.get('PassengerCount'), u.get('TransportSpaceLeft')
    if type(used) is not int or type(free) is not int or used < 0 or free <= 0:
        return 0
    maximum = int(mo_rules().get(u['type'].lower(),{}).get('passengers',0))
    return max(0,min(maximum-used,free))


@dataclass
class Boarding:
    passenger: int
    previous: int
    frame: int


class VehicleCrews:
    def __init__(self):
        self.jobs = {}   # One in-flight order per platform. Observe before topping up.
        self.boarding = {}  # Explicit enter orders may have several passengers.
        self.defer = {}
        self.key = None
        self.frame = -1
        self.vehicles = {}
        self.people = {}
        self.danger = []
        self.need = Counter()

    @property
    def targets(self):
        return set(self.jobs)|set(self.boarding)

    @property
    def reserved(self):
        return self.targets | {job.passenger for job in self.jobs.values()} | {
            i for _,ids in self.boarding.values() for i in ids}

    def summary(self):
        counts = [u.get('PassengerCount') for u in self.vehicles.values()]
        if not counts:
            return {}
        return dict(可观察战车=len(counts),实载=sum(c for c in counts if type(c)==int and c>0),
                    登车途中=len(self.jobs)+len(self.boarding))

    def _release(self, tid, delay):
        self.jobs.pop(tid, None)
        self.defer[tid] = self.frame+delay

    def observe(self, s):
        key = s.get('session'),s.get('house')
        if self.key != key or s['frame'] < self.frame:
            self.__init__()
        self.key,self.frame = key,s['frame']
        self.vehicles,self.people,self.danger,self.need = {},{},[],Counter()
        self.defer = {i:n for i,n in self.defer.items() if n>self.frame}
        if not ready(s):
            self.jobs.clear()
            self.boarding.clear()
            return
        rules = mo_rules()
        for u in s['objects']:
            if u.get('side')==2 and u.get('cell') and (u.get('hp') or 0)>0:
                spec = rules.get(u['type'].lower(),{})
                air = u['kind']==2 or enabled(spec,'consideredaircraft') or spec.get('movementzone')=='fly'
                self.need[2 if air else u['kind']] += 1
                self.danger.append(u['cell'])
            elif (u.get('side')==0 and not u.get('shared') and not u.get('constructing')
                  and (u.get('hp') or 0)>0):
                if u['kind']==1 and u['type'] in PLATFORMS:
                    self.vehicles[u['id']] = u
                if u['kind']==0 and u['type'] in RIFLES and available(u) and not u.get('Rank'):
                    self.people[u['id']] = u
        if self.boarding:
            outside={u['id'] for u in s['objects'] if u['side']==0 and u['kind']==0
                     and not u.get('Transport') and u.get('hp',0)>0 and u.get('cell')}
            for tid,(sent,ids) in tuple(self.boarding.items()):
                ids.intersection_update(outside)
                v=self.vehicles.get(tid)
                if (not ids or not v or not space(v) or not idle(v) or self.frame-sent>=144):
                    del self.boarding[tid]
        for tid,job in tuple(self.jobs.items()):
            v = self.vehicles.get(tid)
            if v and type(v.get('PassengerCount'))==int and v['PassengerCount']>job.previous:
                self.jobs.pop(tid)    # More passengers now. Do not infer the passenger's identity.
            elif (not v or not available(v) or not idle(v) or not space(v)
                  or self.frame-job.frame >= 144 or job.passenger not in self.people
                  or not self._safe(v)):
                self._release(tid,240)

    def _safe(self, u):
        return all(dist(u['cell'],xy)>14 for xy in self.danger)

    def receipt(self,orders,ack,frame):
        statuses = ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if a['op']!='enter':
                continue
            tid = a.get('target')
            job = self.jobs.get(tid)
            if (not job and n<len(statuses) and statuses[n]=='Ok' and tid in self.vehicles
                    and a.get('units')):
                self.boarding[tid]=(frame,set(a['units']))
            if (job and job.frame==frame and a.get('units')==[job.passenger]
                    and (n>=len(statuses) or statuses[n]!='Ok')):
                self._release(tid,240)

    def advance(self,s,protected=(),blocked=(),orders=(),limit=8):
        if (s.get('session'),s.get('house'))!=self.key or s['frame']!=self.frame:
            self.observe(s)
        if not ready(s):
            return []
        busy = set(protected)
        for order in orders:
            busy.update(order.get('units',()))
            if type(order.get('target'))==int:
                busy.add(order['target'])
        for tid,job in tuple(self.jobs.items()):
            if tid in busy or job.passenger in busy:
                self._release(tid,96)
        limit = min(limit,32-len(orders),2-len(self.jobs))
        if limit<=0 or not self.vehicles or not self.people:
            return []
        busy.update(self.reserved)
        troops = [u for i,u in self.people.items() if i not in busy and idle(u)]
        if not troops:
            return []
        match = pairings()
        choices = []
        for tid,v in self.vehicles.items():
            if (tid in busy or tid in self.defer or not available(v)
                    or not idle(v) or not space(v) or not self._safe(v)):
                continue
            for p in troops:
                weapon = match.get((v['type'],p['type']))
                if not weapon:
                    continue
                gap = dist(p['cell'],v['cell'])
                if gap>8 or not self._safe(p):
                    continue
                aa,damage,reach = weapon
                # Keep missile IFVs' anti-air option against visible aircraft.
                if self.need[2] and v['type'] in ('FV','TENGU','AMC') and not aa:
                    continue
                if self.need[2]:
                    counter = aa
                elif self.need[1]>self.need[0]:
                    counter = p['type'] in ('GGI','HARP','COVE','SHOCK','SHK')
                else:
                    counter = p['type'] in ('SNIPE','DUNE','FLAMER','KNIGHT','E1','E2')
                choices.append((not counter,gap,-reach,-damage,tid,p['id']))
        extra = []
        for *_,tid,pid in sorted(choices):
            if tid in busy or pid in busy:
                continue
            self.jobs[tid] = Boarding(pid,self.vehicles[tid]['PassengerCount'],self.frame)
            extra.append(dict(op='enter',units=[pid],target=tid))
            busy.update((tid,pid))
            if len(extra)>=limit:
                break
        return extra
