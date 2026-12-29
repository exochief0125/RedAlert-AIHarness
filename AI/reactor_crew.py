"""Fill the local seat's MO bio reactors. Only observed passengers produce power."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil, dist

from bot_rules import lane
from player_tools import ready
from upgrade_slots import mo_rules
from urban_guard import auto_aim, catalog


@dataclass
class Entry:
    target: int
    sent: int
    progress: int
    distance: float
    attempts: int = 1


def _room(u, capacity):
    count = u.get('PassengerCount')
    if type(count) != int or not 0 <= count <= capacity:
        return 0
    free = capacity - count
    left = u.get('TransportSpaceLeft')
    return min(free, max(0, left)) if type(left) == int else free


def _idle(u):
    return (not u.get('moving') and not u.get('target') and not u.get('TargetInRange')
            and u.get('mission') in (None, 0, 5, 11, 13)
            and (not u.get('destination') or dist(u['cell'], u['destination']) <= 2))


class ReactorCrew:
    def __init__(self):
        # MO 3.3.6. The live object's free-space value always takes precedence.
        rules = mo_rules().get('yapowr', {})
        self.capacity = int(rules.get('passengers', 5))
        self.bonus = int(rules.get('extrapower', 50))
        self.seat = None
        self.frame = -1
        self.plants = {}
        self.people = {}
        self.jobs = {}
        self.denied = {}
        self.next_batch = 0
        self.born = {}
        self.loaded = self.margin = 0

    @property
    def reserved(self):
        return set(self.jobs)

    @property
    def targets(self):
        return {j.target for j in self.jobs.values()}

    def summary(self):
        if not self.plants:
            return {}
        return dict(在炉=self.loaded, 容量=len(self.plants)*self.capacity,
                    进炉途中=len(self.jobs), 额定增电=self.loaded*self.bonus, 全局电力余量=self.margin)

    def observe(self, s):
        seat = s.get('session'), s.get('house')
        now = s['frame']
        if self.seat != seat or now < self.frame:
            self.__init__()
        self.seat, self.frame = seat, now
        self.plants, self.people = {}, {}
        self.denied = {k:v for k,v in self.denied.items() if v > now}
        if not ready(s) or self.bonus <= 0 or self.capacity <= 0:
            self.jobs.clear()
            return
        for u in s['objects']:
            if (u.get('side') != 0 or u.get('shared') or u.get('constructing')
                    or (u.get('hp') or 0) <= 0 or not u.get('cell')):
                continue
            if (u['type'] == 'YAPOWR' and u['kind'] == 3 and u.get('Online', 1)
                    and u.get('mission') not in (16, 18, 19) and u['hp']*2 >= (u.get('max') or 1)):
                self.plants[u['id']] = u
            elif (u['type'] == 'INIT' and u['kind'] == 0 and not u.get('deployed')
                  and not u.get('Rank') and not u.get('PassengerCount')
                  and not u.get('mind_controlled') and not u.get('MindControlled')):
                self.people[u['id']] = u
        self.loaded = sum(u.get('PassengerCount') or 0 for u in self.plants.values())
        self.born = {i:self.born.get(i,now) for i in self.people}
        supply, demand = s.get('power') or (0, 0)
        self.margin = supply - demand
        room = {i:_room(u, self.capacity) for i,u in self.plants.items()}
        for i,j in list(self.jobs.items()):
            t = j.target
            if i not in self.people or not room.get(t):
                self.jobs.pop(i)
                continue
            room[t] -= 1
            distance = dist(self.people[i]['cell'], self.plants[t]['cell'])
            if distance < j.distance - .5:
                j.distance, j.progress = distance, now

    def receipt(self, orders, ack, frame):
        # Acknowledgment is admission only. A unit may die or fail to board.
        statuses = ack.get('statuses') or []
        for n,a in enumerate(orders):
            if a['op'] != 'enter' or n < len(statuses) and statuses[n] == 'Ok':
                continue
            for i in a['units']:
                j = self.jobs.get(i)
                if j and j.sent == frame and j.target == a.get('target'):
                    self.denied[i,j.target] = frame+96
                    self.jobs.pop(i)

    def _recruit(self, s, blocked, orders, need, limit):
        if (need <= 0 or 'Infantry' in blocked or self.frame < self.next_batch
                or s.get('_player_reserve', 0) > 0):
            return []
        offers = {a['type']:a for a in s.get('buildable', ())}
        spec = offers.get('INIT')
        if not spec or lane(spec) != 'Infantry' or type(spec.get('cost')) != int or spec['cost'] <= 0:
            return []
        q = s.get('factories', {}).get('Infantry', {})
        if (q.get('ready') or q.get('paused') or q.get('queued', 1) > 1 or q.get('type') == 'INIT'):
            return []
        budget = s['money'] - (300 if self.margin < 0 else 1600)
        for r in s.get('commitments') or ():
            debt = [r.get('balance', 0)] + [c for _,c in r.get('tail', ())]
            if any(type(c) != int or c < 0 for c in debt):
                return []
            budget -= sum(debt)
        for a in orders:
            if a['op'] == 'take_product' and a.get('factory') == 2:
                return []
            if a['op'] not in ('queue', 'pause', 'cancel'):
                continue
            t = a.get('product')
            row = offers.get(t)
            if t == 'INIT' or t == q.get('type') or row and lane(row) == 'Infantry':
                return []
            if a['op'] == 'queue':
                if not row or type(row.get('cost')) != int:
                    return []
                budget -= row['cost']
        n = min(need, 5, budget // spec['cost'])
        if n <= 0 or n > limit:
            return []
        self.next_batch = self.frame + 160
        return [dict(op='queue', product='INIT', units=[]) for _ in range(n)]

    def advance(self, s, protected=(), blocked=(), orders=(), limit=8):
        if self.seat != (s.get('session'), s.get('house')) or s['frame'] != self.frame:
            self.observe(s)
        if not self.plants or not ready(s):
            return []
        busy = set(protected) | {i for a in orders for i in a.get('units', ())}
        limit = min(limit, 32-len(orders))
        groups = defaultdict(list)
        for i,j in list(self.jobs.items()):
            if i in busy or j.target in busy:
                self.jobs.pop(i)
            elif self.frame - j.progress >= 120 and self.frame - j.sent >= 120:
                if j.attempts >= 3:
                    self.jobs.pop(i)
                    self.denied[i,j.target] = self.frame + 600
                elif j.target in groups or len(groups) < limit:
                    j.sent = self.frame
                    j.attempts += 1
                    groups[j.target].append(i)
        # Complete at least one reactor, then scale crew to the grid's reserve.
        # A full batch gives +250; don't divert the barracks to fill 20 idle plants.
        need = max(self.capacity - self.loaded, ceil((300-self.margin)/self.bonus), 0)
        inflight = Counter(j.target for j in self.jobs.values())
        slots = {t:_room(u, self.capacity)-inflight[t] for t,u in self.plants.items() if t not in busy}
        missing = min(need-len(self.jobs), sum(slots.values()))
        houses = catalog()[0]
        neutral = {u['id'] for u in s['objects'] if u['side']==3 and u['type'] in houses
                   and not u.get('shared') and u.get('hp',0)>0 and not u.get('PassengerCount')}
        free = {i for i,u in self.people.items() if i not in busy and i not in self.jobs
                and (_idle(u) or auto_aim(u,neutral))}
        # A distant low-ID power plant should not win over the one next to
        # the barracks. Finish partial loads first when both are reachable.
        def rank(t):
            gap = min((dist(self.people[i]['cell'],self.plants[t]['cell']) for i in free), default=0)
            return slots[t],gap,t
        for t in sorted(slots, key=rank):
            if missing <= 0:
                break
            if slots[t] <= 0:
                continue
            center = self.plants[t]['cell']
            near = sorted((dist(self.people[i]['cell'],center),i) for i in free
                          if (i,t) not in self.denied and dist(self.people[i]['cell'],center) <= 32)
            if not near:
                continue
            # No free mailbox slot: wait for the next tick instead of ordering duplicates.
            if t not in groups and len(groups) >= limit:
                return [dict(op='enter', units=ids, target=k) for k,ids in groups.items()]
            for d,i in near[:min(slots[t], missing)]:
                self.jobs[i] = Entry(t, self.frame, self.frame, d)
                free.remove(i)
                groups[t].append(i)
                missing -= 1
        result = [dict(op='enter', units=ids, target=t) for t,ids in groups.items()]
        # A just-produced initiate can spend several samples leaving the
        # barracks. Do not recruit its replacement before it can stand idle.
        missing -= sum(self.frame-self.born[i] <= 240 and u.get('mission') == 2
                       and i not in self.jobs and i not in busy
                       and any(dist(u['cell'],self.plants[t]['cell']) <= 32 for t in slots)
                       for i,u in self.people.items())
        if not any(i in free for i,t in self.denied):
            result += self._recruit(s, blocked, orders, missing, limit-len(result))
        return result
