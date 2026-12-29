"""Seat-local garrison missions. Only the building's live count confirms entry."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from math import dist

from cover_tactics import Cover
from defense_layout import GUNS
from economy import REFINERIES, VEHICLE_PLANTS
from mission_intel import YARDS
from player_tools import ready
from production import BARRACKS
from upgrade_slots import mo_rules


ANCHORS = YARDS | BARRACKS | VEHICLE_PLANTS | set(REFINERIES)


@lru_cache(maxsize=1)
def catalog():
    rules = mo_rules()
    allowed = {t.upper() for t, row in rules.items()
               if row.get('occupier') == 'yes' and row.get('buildlimit','0') == '0'
               and row.get('occupyweapon') and row.get('techlevel') == '1'}
    sites = {}
    for t, row in rules.items():
        cap = row.get('maxnumberoccupants','')
        if (row.get('canbeoccupied') != 'yes' or row.get('canoccupyfire') != 'yes'
                or not cap.isdigit() or int(cap) <= 0):
            continue
        specific = {k.strip().upper() for k in row.get('canbeoccupiedby','').split(',') if k.strip()}
        sites[t.upper()] = int(cap), (allowed & specific if specific else allowed)
    return sites, allowed


def seats(house, capacity):
    # Offline VERA exposes the occupant vector in PassengerCount after capture.
    # An unseen count on an owned building must never be interpreted as zero.
    count = house.get('PassengerCount')
    free = house.get('TransportSpaceLeft')
    if type(count) != int:
        if house['side'] == 3:
            count = 0
        elif type(free) == int:
            count = max(0,capacity-free)
        else:
            return 0,0
    free = free if type(free) == int else capacity-count
    return count,max(0,min(free,capacity-count))


def auto_aim(u,neutral_ids):
    # Freshly released infantry in Guard (5) can automatically shoot the
    # vacant house. This is distinct from an explicit attack or combat target.
    return (u.get('mission')==5 and not u.get('moving') and not u.get('deployed')
            and u.get('target') in neutral_ids and not u.get('destination'))


def idle(u,house):
    firing = house['side']==3 and auto_aim(u,(house['id'],))
    return (u.get('mission') in (None,5,11) and not u.get('moving')
            and (firing or not u.get('target') and not u.get('TargetInRange')) and not u.get('deployed')
            and not u.get('constructing') and not u.get('shared') and not u.get('mind_controlled')
            and not u.get('MindControlled') and u['hp']*2 >= (u.get('max') or 1)
            and (not u.get('destination') or dist(u['cell'],u['destination']) <= 2))


def clear(a,b,enemies):
    # Don't march a cheap crew through a known kill zone just to fill a house.
    dx,dy = b[0]-a[0],b[1]-a[1]
    for (x,y),r in enemies:
        k = min(1,max(0,((x-a[0])*dx+(y-a[1])*dy)/max(1,dx*dx+dy*dy)))
        if dist((x,y),(a[0]+dx*k,a[1]+dy*k)) <= r:
            return False
    return True


@dataclass
class Trip:
    kind: str
    site: int
    sent: int
    progress: int
    gap: float
    retries: int = 0


class UrbanGuard:
    def __init__(self):
        self.cover = Cover()
        self.key = None
        self.frame = -1
        self.trips = {}
        self.defer = {}
        self.next_train = self.next_scan = 0
        self.houses = {}
        self.occupied = {}
        self.idlers = {}
        self.born = {}
        self.last_order = None

    @property
    def reserved(self):
        return set(self.trips) | self.cover.posts.keys()

    @property
    def targets(self):
        return {job.site for job in self.trips.values()}

    def observe(self,s):
        now = s['frame']
        key = s.get('session'),s.get('house')
        if key != self.key or now < self.frame or not ready(s):
            self.__init__()
            self.key = key
            if not ready(s):
                return
        self.frame = now
        sites,troops = catalog()
        self.houses,self.occupied,self.idlers = {},{},{}
        self.homes,self.enemies,self.barracks = [],[],[]
        self.defer = {i:f for i,f in self.defer.items() if f>now}
        for u in s['objects']:
            t,i = u['type'],u['id']
            if (u.get('hp') or 0)<=0 or not u.get('cell'):
                continue
            if u['side']==2:
                radius = GUNS.get(t,(0,))[0] if u['kind']==3 else 5
                if radius:
                    self.enemies.append((u['cell'],radius+1))
            elif u['side']==0 and u['kind']==0 and t in troops:
                self.idlers[i] = u
            elif u['kind']==3 and u['side'] in (0,3) and not u.get('shared') and not u.get('constructing'):
                if u['side']==0 and (t in ANCHORS or u.get('yard')):
                    self.homes.append(u['cell'])
                    if t in BARRACKS:
                        self.barracks.append(u['cell'])
                if t not in sites:
                    continue
                cap,allowed = sites[t]
                count,free = seats(u,cap)
                if u['side']==0 and count:
                    self.occupied[i] = count
                # MO's red threshold is 35%. Keep a margin for incoming damage.
                if not free or u['hp']*2 < (u.get('max') or 0) or u['side']==3 and count:
                    continue
                # Secure useful cover, leave the bulk of the army in the field.
                need = min(free,(cap if t in ('NABNKR','NABNKRR') else min(cap,5))-count)
                if need>0:
                    self.houses[i] = (u,allowed,need)
        self.cover.observe(s,self.occupied)
        self.born = {i:self.born.get(i,now) for i in self.idlers}
        for i,job in list(self.trips.items()):
            soldier,house = self.idlers.get(i),self.houses.get(job.site)
            if not soldier or not house or soldier['type']!=job.kind:
                del self.trips[i]
                if not soldier and job.site in self.houses and job.site not in self.occupied:
                    self.defer[job.site] = now+144
                continue
            gap = dist(soldier['cell'],house[0]['cell'])
            if gap<job.gap-.75:
                job.gap,job.progress = gap,now

    def receipt(self,orders,ack,frame):
        self.cover.receipt(orders,ack,frame)
        statuses = ack.get('statuses') or ()
        if self.last_order and self.last_order[0]==frame:
            if not any(a['op']=='queue' and a.get('product')==self.last_order[1] and code=='Ok'
                       for a,code in zip(orders,statuses)):
                self.next_train=frame+144
                self.last_order=None
        for n,a in enumerate(orders):
            if a['op']=='unload':
                for i in a['units']:
                    self.defer[i] = frame+1800
            if a['op']=='capture' and (n>=len(statuses) or statuses[n]!='Ok'):
                for i in a['units']:
                    job = self.trips.get(i)
                    if job and job.sent==frame and job.site==a.get('target'):
                        job.progress = frame-160

    def _hire(self,s,house,allowed,need,orders,limit):
        if self.frame<self.next_train or s.get('_player_reserve') or not self.homes:
            return []
        if not any(dist(h,house['cell'])<=27 and clear(h,house['cell'],self.enemies)
                   for h in self.homes):
            return []
        q = s.get('factories',{}).get('Infantry',{})
        troops = catalog()[1]
        if (q.get('queued',0)>1 or q.get('ready') or q.get('paused')
                or q.get('type') in troops or (q.get('type') or '').endswith('ENGINEER')):
            return []
        prices = {a['type']:a.get('cost') for a in s.get('buildable',())}
        infantry = {a['type'] for a in s.get('buildable',()) if a.get('lane')=='Infantry' or a.get('kind')==0}
        usable = [(prices[t],t) for t in infantry & allowed if type(prices[t])==int and prices[t]>0]
        if not usable:
            return []
        cash = s.get('money',0)-3000
        for row in s.get('commitments') or ():
            for cost in [row.get('balance',0),*(p for _,p in row.get('tail',()))]:
                if type(cost)!=int or cost<0:
                    return []
                cash-=max(0,cost)
        for a in orders:
            if a.get('op') in ('queue','cancel','pause') and a.get('product') in infantry:
                return []
            if a.get('op')=='take_product' and a.get('factory')==2:
                return []
            if a.get('op')=='queue':
                price = prices.get(a['product'])
                if type(price)!=int:
                    return []
                cash-=price
        cost,t = min(usable)
        n = min(5,need)
        if n>limit or cash<cost*n:
            return []
        # A partial batch may have counted recruits walking out of the
        # barracks who eventually board a reactor. Recheck that shortfall
        # earlier, still accounting for queued, walking and assigned units.
        self.next_train = self.frame+(360 if n<5 else 1500)
        self.last_order = (self.frame,t,n)
        return [dict(op='queue',units=[],product=t) for _ in range(n)]

    def advance(self,s,protected=(),blocked=(),orders=(),limit=8):
        if self.frame!=s['frame'] or self.key!=(s.get('session'),s.get('house')):
            self.observe(s)
        if not ready(s):
            return []
        cover=self.cover.advance(s,protected,orders,limit)
        return cover+self._occupy(s,protected,blocked,list(orders)+cover,limit-len(cover))

    def _occupy(self,s,protected,blocked,orders,limit):
        limit = min(limit,32-len(orders))
        busy = set(protected)
        for a in orders:
            busy.update(a.get('units',()))
            if a.get('target'):
                busy.add(a['target'])
        for i,job in list(self.trips.items()):
            if i in busy or job.site in busy:
                del self.trips[i]
        if limit<=0 or self.frame<self.next_scan:
            return []
        self.next_scan = self.frame+24
        out = []
        for i,job in list(self.trips.items()):
            if self.frame-job.progress<208:
                continue
            u = self.idlers[i]
            dest = self.houses[job.site][0]['cell']
            if (job.retries or u.get('target') not in (None,0,job.site) or u.get('deployed')
                    or not clear(u['cell'],dest,self.enemies)):
                del self.trips[i]
                self.defer[i] = self.defer[job.site] = self.frame+600
            else:
                job.sent = job.progress = self.frame
                job.retries+=1
                out.append(dict(op='capture',units=[i],target=job.site))
                if len(out)>=limit:
                    return out
        incoming = Counter(j.site for j in self.trips.values())
        choices = []
        for site,(house,allowed,need) in self.houses.items():
            if site in busy or site in self.defer or incoming[site]>=need:
                continue
            pos = house['cell']
            nearest = min((dist(h,pos) for h in self.homes),default=999)
            if not clear(pos,pos,self.enemies):
                continue
            if len((self.occupied.keys()|incoming.keys())-{site})>=2 and house['type'] not in ('NABNKR','NABNKRR'):
                continue
            candidates = [(dist(u['cell'],pos),i) for i,u in self.idlers.items() if
                          i not in self.trips and i not in busy and i not in self.defer
                          and u['type'] in allowed and idle(u,house)
                          and dist(u['cell'],pos)<=(32 if nearest<=32 else 8)
                          and clear(u['cell'],pos,self.enemies)]
            if not candidates and nearest>32:
                continue
            choices.append((not candidates,house['side']!=0,nearest,site,sorted(candidates)))
        if not choices:
            return out
        empty,_,_,site,candidates = min(choices)
        house,allowed,need = self.houses[site]
        need -= incoming[site]
        if not empty:
            ids = [i for _,i in candidates[:min(5,need)]]
            for i in ids:
                u = self.idlers[i]
                self.trips[i] = Trip(u['type'],site,self.frame,self.frame,dist(u['cell'],house['cell']))
            out.append(dict(op='capture',units=ids,target=site))
        elif 'Infantry' not in blocked and not self.trips:
            # Factory egress is a short move (2), not idle. Don't override
            # that move or purchase its replacements during a one-frame gap.
            exiting = sum(1 for i,u in self.idlers.items() if i not in busy
                          and u['type'] in allowed and self.frame-self.born[i]<240
                          and u.get('mission')==2 and u.get('destination')
                          and any(dist(u['cell'],p)<=12 and dist(u['destination'],p)<=14
                                  for p in self.barracks)
                          and dist(u['destination'],house['cell'])<=32)
            if exiting<need:
                out.extend(self._hire(s,house,allowed,need-exiting,orders,limit-len(out)))
        return out

    def summary(self):
        status = self.cover.summary()
        if self.occupied:
            status['已驻楼数'] = len(self.occupied)
            status['实测驻军'] = sum(self.occupied.values())
        if self.trips:
            status['进楼途中'] = len(self.trips)
        if self.last_order and self.frame-self.last_order[0]<480:
            status['最近申请'] = list(self.last_order[1:])
        return status
