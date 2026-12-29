"""Station a few disguise detectors near vulnerable buildings on our own seat.

The engine's area guard scans decide whether to pursue a spy. No hidden
information, fake enemy IDs, forced attacks, or interruptions to a serial queue.
"""
from dataclasses import dataclass
from math import dist

from bot_rules import factory_snapshot, lane
from factory_space import apron, building_cells
from player_tools import ready
from upgrade_slots import mo_rules

# Live offers determine the faction. Huntress has a lethal weapon, Clairvoyant
# can immobilize an intruder. Do not draft heroes, decoys, or AI-only clones.
WATCH = ('ADOG', 'DOG', 'YDOG', 'HUNTR', 'CLAIR')
DOGS = frozenset(WATCH[:3])


def _radius(row):
    r = row.get('detectdisguiserange', '')
    return int(r) if row.get('detectdisguise') == 'yes' and r.isdigit() else 0


def _weight(row):
    if row.get('spyeffect.resetsuperweapons') == 'yes':
        return 6
    if row.get('spyeffect.stolenmoneyamount'):
        return 5
    if row.get('spyeffect.unitveterancy') == 'yes':
        return 4
    return 2


def _idle(u):
    return (u.get('mission') in (None, 0, 5, 11, 13) and not u.get('moving')
            and not u.get('target') and not u.get('TargetInRange')
            and (not u.get('destination') or dist(u['cell'], u['destination']) <= 2))


@dataclass
class Watcher:
    post: tuple
    sent: int
    progress: int
    gap: float


class CounterSpy:
    def __init__(self, grid=None):
        rules = mo_rules()
        self.ranges = {t: r for t in WATCH if (r := _radius(rules.get(t.lower(), {})))}
        self.grid = grid
        self.seat = self.last_batch = None
        self.frame = -1
        self.jobs = {}
        self.avoid = {}
        self.people = {}
        self.sites = {}
        self.posts = []
        self.next_layout = self.next_train = self.next_scan = 0
        self.signature = None
        self.covered = self.detectors = 0

    @property
    def reserved(self):
        return set(self.jobs)

    @property
    def targets(self):
        # Watching a building must not lock it against repair or entry.
        return set()

    def summary(self):
        if not self.sites or not (self.posts or self.detectors):
            return {}
        return dict(易受渗透=len(self.sites), 预计已覆盖=self.covered,
                    反间哨位=len(self.posts), 已派=len(self.jobs),
                    在岗=sum(dist(self.people[i]['cell'], j.post) <= 2 for i,j in self.jobs.items()))

    def observe(self, s):
        frame = s['frame']
        seat = s.get('session'), s.get('house')
        if self.seat != seat or frame < self.frame:
            self.__init__(self.grid)
        self.seat, self.frame = seat, frame
        self.people, self.sites = {}, {}
        if not ready(s):
            self.jobs.clear()
            self.posts = []
            self.signature = None
            return
        rules = mo_rules()
        sensors = []
        for u in s.get('objects', ()):
            if (u.get('side') != 0 or u.get('shared') or (u.get('hp') or 0) <= 0
                    or u.get('constructing') or not u.get('cell') or u.get('mind_controlled')
                    or u.get('MindControlled')):
                continue
            t = u['type']
            if (u['kind'] == 0 and t in self.ranges and not u.get('deployed')
                    and not ('mission' in u and u['mission'] is None and u.get('moving') is None)):
                self.people[u['id']] = u
            if u['kind'] != 3 or u.get('mission') in (16, 18, 19):
                continue
            row = rules.get(t.lower(), {})
            if row.get('spyable') == 'yes':
                self.sites[u['id']] = u
            if (radius := _radius(row)) and u.get('Online', 1):
                sensors.append((tuple(u['cell']), radius))
        self.detectors = len(sensors)
        offers = {a['type'] for a in s.get('buildable', ()) if a.get('type') in self.ranges
                  and lane(a) == 'Infantry'}
        types = offers | {a['type'] for a in self.people.values()}
        self.avoid = {p:f for p,f in self.avoid.items() if f > frame}
        signature = (tuple((i, u['type'], tuple(u['cell'])) for i,u in self.sites.items()),
                     tuple(sensors), frozenset(types))
        if signature != self.signature or frame >= self.next_layout:
            self.signature = signature
            self.next_layout = frame + 240
            self.posts = self._layout(s, sensors, types)
        for i,j in list(self.jobs.items()):
            if i not in self.people or j.post not in self.posts:
                self.jobs.pop(i)
                continue
            u = self.people[i]
            gap = dist(u['cell'], j.post)
            if gap > 35:
                self.jobs.pop(i)
            elif gap <= 2 or gap < j.gap - .5 or u.get('target'):
                j.gap, j.progress = gap, frame
            elif frame - j.progress >= 200:
                self._release(i)
        active = sensors + [(self.people[i]['cell'], self.ranges[self.people[i]['type']])
                            for i in self.jobs]
        self.covered = sum(any(dist(u['cell'], p) <= r for p,r in active) for u in self.sites.values())

    def _layout(self, s, sensors, types):
        if not types or not self.sites:
            return []
        # Use sampled, explored walkable cells. Do not post a guard on a
        # factory's exit, on a new foundation, or on unseen ground.
        survey = s.get('survey') or {}
        known = set(map(tuple, survey.get('explored', ())))
        floor = {tuple(row[:2]) for row in survey.get('terrain', ())
                 if len(row) >= 8 and row[7] and not any(row[4:7]) and tuple(row[:2]) in known}
        occupied = set(self.avoid)
        for u in s['objects']:
            if u.get('cell') and u.get('kind') == 3:
                occupied.update(building_cells(u) | apron(u))
        floor.difference_update(occupied)
        pending = {}
        radius = min(self.ranges[t] for t in types)
        rules = mo_rules()
        for i,u in self.sites.items():
            cells = building_cells(u) or {tuple(u['cell'])}
            if any(all(dist(c,p) <= r-1 for c in cells) for p,r in sensors):
                continue
            pending[i] = (_weight(rules[u['type'].lower()]), cells)
        # Prioritize posts that cover multiple exposed facilities. Keep the
        # old posts when they still do the job, even as new buildings appear.
        cap = 6 if types & DOGS else 2
        posts = []
        for p in self.posts:
            if p not in floor or len(posts) >= cap:
                continue
            served = [i for i,(_,cells) in pending.items() if all(dist(p,c) <= radius-1 for c in cells)]
            if served:
                posts.append(p)
                for i in served:
                    del pending[i]
        choices = {}
        for i,(weight,cells) in pending.items():
            x,y = self.sites[i]['cell']
            for a in range(x-radius+1,x+radius):
                for b in range(y-radius+1,y+radius):
                    p = (a,b)
                    if p not in floor:
                        continue
                    far = max(dist(p,c) for c in cells)
                    if far <= radius-1:
                        choices.setdefault(p, {})[i] = weight + (radius-far)/10
        while len(posts) < cap and pending:
            picks = [(sum(v for i,v in rows.items() if i in pending), p)
                     for p,rows in choices.items() if all(dist(p,q) >= 3 for q in posts)]
            if not picks or max(picks)[0] <= 0:
                break
            _, p = max(picks)
            posts.append(p)
            for i in choices[p]:
                pending.pop(i, None)
        return posts

    def _release(self, i):
        post = self.jobs.pop(i).post
        self.avoid[post] = self.frame + 400
        self.next_layout = 0

    def receipt(self, orders, ack, frame):
        statuses = ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if a.get('op') != 'guard' or n < len(statuses) and statuses[n] == 'Ok':
                continue
            for i in a['units']:
                j = self.jobs.get(i)
                if j and j.sent == frame and tuple(a.get('cell') or ()) == j.post:
                    self._release(i)
        if self.last_batch and frame == self.last_batch[0]:
            if not any(a.get('product') == self.last_batch[1] and a['op'] == 'queue' and code == 'Ok'
                       for a,code in zip(orders, statuses)):
                self.next_train = frame + 96

    def _train(self, s, orders, need, limit):
        q = factory_snapshot(s).get('Infantry', {})
        if (q.get('paused') or q.get('ready') or q.get('queued', 0) >= 8
                or q.get('queued', 0) > 1 and '排队明细' not in q or q.get('type') in self.ranges
                or any(t in self.ranges for t,_ in q.get('排队明细', ()))):
            return []
        specs = {a['type']:a for a in s.get('buildable', ())}
        budget = s.get('money', 0) - 1600 - s.get('_outpost_reserve', 0)
        for row in s.get('commitments') or ():
            debt = [row.get('balance', 0)] + [v for _,v in row.get('tail', ())]
            if any(type(c) != int or c < 0 for c in debt):
                return []
            budget -= sum(debt)
        for a in orders:
            if a['op'] == 'take_product' and a.get('factory') == 2:
                return []
            if a['op'] in ('queue','pause','cancel'):
                spec = specs.get(a.get('product'))
                if not spec or lane(spec) == 'Infantry' or type(spec.get('cost')) != int:
                    return []
                if a['op'] == 'queue':
                    budget -= spec['cost']
        for t in WATCH:
            spec = specs.get(t)
            if t not in self.ranges or not spec or lane(spec) != 'Infantry':
                continue
            cost = spec.get('cost')
            if type(cost) != int or cost <= 0:
                continue
            amount = min(3 if t in DOGS else 1, need, limit, budget // cost, 8-q.get('queued', 0))
            if amount > 0:
                self.next_train = self.frame + 300
                self.last_batch = (self.frame, t)
                return [dict(op='queue', product=t, units=[]) for _ in range(amount)]
        return []

    def advance(self, s, protected=(), blocked=(), orders=(), limit=8):
        if self.seat != (s.get('session'),s.get('house')) or self.frame != s['frame']:
            self.observe(s)
        busy = set(protected) | {i for a in orders for i in a.get('units', ())}
        for i in busy & self.reserved:
            self.jobs.pop(i)
        limit = min(limit, 32-len(orders))
        if (not self.posts or not ready(s) or s.get('_player_active') or limit <= 0
                or self.frame < self.next_scan):
            return []
        self.next_scan = self.frame + 32
        used = {j.post for j in self.jobs.values()}
        result = []
        for p in self.posts:
            if len(result) >= limit:
                break
            if p in used or p in self.avoid:
                continue
            candidates = [(dist(u['cell'], p),i) for i,u in self.people.items()
                          if i not in busy and i not in self.jobs and _idle(u)]
            if not candidates:
                break
            gap,i = min(candidates)
            if gap > 35:
                continue
            self.jobs[i] = Watcher(p, self.frame, self.frame, gap)
            result.append(dict(op='guard',units=[i],cell=list(p)))
        # Bound the live force, including new arrivals, scouts and player-owned
        # specialists, even when a guard assignment has been refused.
        # A distant scout cannot cover the barracks. Allow a replacement
        # while keeping the total bounded if all dogs are out on patrol.
        distant = sum(i not in self.jobs and all(dist(u['cell'], p) > 35 for p in self.posts)
                      for i,u in self.people.items())
        need = len(self.posts) + min(2, distant) - len(self.people)
        if (need > 0 and 'Infantry' not in blocked and self.frame >= self.next_train
                and not s.get('_player_reserve') and len(result) < limit):
            result += self._train(s, orders, need, limit-len(result))
        return result
