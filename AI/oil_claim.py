"""Acquire known oil derricks with spare engineers, using this seat's sight only."""
from dataclasses import dataclass
from math import dist

from bot_rules import factory_snapshot, lane
from defense_layout import GUNS
from economy import MINERS
from mission_intel import YARDS
from player_tools import ready
from raid_assets import ENGINEERS, product
from raid_target import TargetBook

BARRACKS={'GAPILE','NAHAND','YABRCK','FABARR'}
MAX_PARTIES=3


@dataclass
class Trip:
    well:int
    best:float
    progress:int
    sent:int=-1000
    action:str=''
    tries:int=0


def _danger(s):
    for u in s['objects']:
        if u['side']!=2 or (u.get('hp') or 0)<=0 or u.get('constructing'):
            continue
        if u['kind']==3:
            ground=GUNS.get(u['type'],(0,))[0]
            if ground:
                yield u['cell'],ground+1
        elif u['type'] not in ENGINEERS and u['type'] not in MINERS:
            yield u['cell'],6


def _safe(start,end,threats):
    """Avoid crossing visible hostile fire, even with an unguarded endpoint."""
    dx,dy=end[0]-start[0],end[1]-start[1]
    size=max(1,dx*dx+dy*dy)
    for (x,y),reach in threats:
        a,b=x-start[0],y-start[1]
        t=min(1,max(0,(a*dx+b*dy)/size))
        if (a-dx*t)**2+(b-dy*t)**2<=reach**2:
            return False
    return True


class OilClaim:
    def __init__(self,grid=None):
        self.grid=grid
        self.book=TargetBook(grid)
        self.trips={}
        self.retry={}
        self.recruit_after=-1
        self.expecting=None
        self.recruit=None
        self.info={}

    @property
    def reserved(self):
        return set(self.trips)

    @property
    def targets(self):
        return {trip.well for trip in self.trips.values()}

    def summary(self):
        return dict(self.info)

    def observe(self,s):
        if (s.get('session'),s.get('house'))!=self.book.seat or s['frame']<self.book.frame:
            self.__init__(self.grid)
        if self.book.frame!=s['frame']:
            self.book.observe(s)
        # New engineers can spend hundreds of frames on the barracks rally
        # route. Identify our own purchase at the exit before treating the
        # infantry lane as available for another request.
        if self.expecting:
            since,baseline=self.expecting
            doors=[u['cell'] for u in s['objects'] if u['side']==0 and u['type'] in BARRACKS]
            fresh=next((u for u in s['objects'] if u['side']==0 and u['type'] in ENGINEERS
                        and u['id'] not in baseline and (u.get('hp') or 0)>0
                        and any(dist(u['cell'],door)<=5 for door in doors)),None)
            if fresh:
                self.recruit=(fresh['id'],s['frame'])
                self.expecting=None
                self.recruit_after=s['frame']+240
            elif s['frame']-since>=3600:
                self.expecting=None
        self.retry={i:f for i,f in self.retry.items() if f>s['frame']}
        # Only a live ownership change counts, never a consumed engineer or an ACK.
        owned={u['id'] for u in s['objects'] if u['side']==0 and u['type']=='CAOILD'
               and u['kind']==3 and (u.get('hp') or 0)>0}
        known=[u for u in self.book.contacts.values() if u['type']=='CAOILD']
        self.info={'我方':len(owned)} if owned or known else {}
        if known:
            self.info.update(已知中立=sum(u['side']==3 for u in known),已知敌占=sum(u['side']==2 for u in known))
        if self.trips:
            self.info['已派工程师']=len(self.trips)

    def _approach(self,s,u,goal):
        # Move to the edge of a remembered or allied sighting; never attempt
        # to target a building by ID until the bot can lock it personally.
        blocked={tuple(r[:2]) for r in (s.get('survey') or {}).get('terrain',())
                 if len(r)>=9 and (r[6] or not r[8])}
        cells=[]
        for x in range(goal[0]-3,goal[0]+4):
            for y in range(goal[1]-3,goal[1]+4):
                if not (0<=x<512 and 0<=y<512 and 2<=dist(goal,(x,y))<=3) or (x,y) in blocked:
                    continue
                if self.grid and self.grid.raw(self.grid.percent([x,y]))!=[x,y]:
                    continue
                cells.append([x,y])
        return min(cells,key=lambda c:dist(c,u['cell']),default=None)

    def _issue(self,s,u,trip,well):
        now=s['frame']
        gap=dist(u['cell'],well['cell'])
        if gap<trip.best:
            trip.best,trip.progress=gap,now
        op='capture' if well['current'] else 'move'
        if trip.action==op and (now-trip.sent<112 or
                (u.get('moving') or u.get('target')==trip.well) and now-trip.progress<240):
            return None
        a=dict(op=op,units=[u['id']])
        if op=='capture':
            a['target']=trip.well
        else:
            site=self._approach(s,u,well['cell'])
            if site is None:
                return None
            a['cell']=site
        trip.action,trip.sent=op,now
        trip.tries+=1
        return a

    def _train(self,s,blocked,orders):
        if ('Infantry' in blocked or s.get('_player_reserve') or s['frame']<self.recruit_after):
            return None
        f=factory_snapshot(s).get('Infantry',{})
        # Use the existing serial queue. Do not cancel combat orders, or
        # mistake a ready unit at a blocked exit for an empty barracks.
        if (f.get('ready') or f.get('paused') or f.get('type') in ENGINEERS
                or any(t in ENGINEERS for t,n in f.get('排队明细',()) if n)
                or f.get('queued',0)>=10):
            return None
        if f.get('queued',0)>1 and '排队明细' not in f:
            return None  # incomplete ledger, do not pay twice
        code=product(s,'engineer')
        offers={a['type']:a for a in s.get('buildable',())}
        if not code or type(offers[code].get('cost'))!=int:
            return None
        cash=s.get('money',0)
        for row in s.get('commitments') or ():
            prices=[row.get('balance')]+[price for _,price in row.get('tail',())]
            if any(type(price)!=int or price<0 for price in prices):
                return None
            cash-=sum(prices)
        for a in orders:
            if a['op']=='take_product' and a.get('factory')==2:
                return None
            if a['op'] not in ('queue','pause','cancel'):
                continue
            t=a.get('product')
            if t in ENGINEERS or t==f.get('type') or t in offers and lane(offers[t])=='Infantry':
                return None
            if a['op']=='queue':
                price=offers.get(t,{}).get('cost')
                if type(price)!=int:
                    return None
                cash-=price
        if cash<offers[code]['cost']:
            return None
        self.recruit_after=s['frame']+160
        self.expecting=(s['frame'],{u['id'] for u in s['objects'] if u['side']==0 and u['type'] in ENGINEERS})
        return dict(op='queue',units=[],product=code)

    def advance(self,s,protected=(),blocked=(),orders=(),limit=8,suspend=False):
        if self.book.frame!=s['frame'] or self.book.seat!=(s.get('session'),s.get('house')):
            self.observe(s)
        if suspend or not ready(s):
            self.trips.clear()
            self.expecting=self.recruit=None
            self.info.pop('已派工程师',None)
            return []
        limit=min(limit,32-len(orders))
        if limit<=0:
            return []
        wells={i:u for i,u in self.book.contacts.items() if u['type']=='CAOILD'}
        if not wells and not self.trips:
            return []
        now=s['frame']
        busy=set(protected)
        for a in orders:
            busy.update(a.get('units',()))
            if a['op']=='capture':
                busy.add(a.get('target'))
        own={u['id']:u for u in s['objects'] if u['side']==0 and (u.get('hp') or 0)>0
             and not u.get('shared') and not u.get('constructing') and not u.get('deployed')}
        crew={i:u for i,u in own.items() if u['kind']==0 and u['type'] in ENGINEERS}
        bases=[u['cell'] for u in own.values() if u['type'] in BARRACKS]
        if not bases:
            bases=[u['cell'] for u in own.values() if u['type'] in YARDS]
        threats=list(_danger(s))
        out=[]
        for i,trip in list(self.trips.items()):
            u,well=crew.get(i),wells.get(trip.well)
            if i in busy or trip.well in busy or (u and u.get('target') and u['target']!=trip.well):
                del self.trips[i]
                busy.add(i)
                continue
            if not u:
                del self.trips[i]
                self.retry[trip.well]=now+160
                continue
            if len(out)>=limit:
                break
            unsafe=well and not _safe(u['cell'],well['cell'],threats)
            if (not well or unsafe or now-trip.progress>=480 or trip.tries>=6 and now-trip.sent>=112):
                del self.trips[i]
                busy.add(i)
                self.retry[trip.well]=now+(240 if unsafe else 720)
                if unsafe and bases:
                    out.append(dict(op='move',units=[i],cell=min(bases,key=lambda c:dist(c,u['cell']))))
                elif u.get('moving') or u.get('target')==trip.well:
                    out.append(dict(op='stop',units=[i]))
                continue
            if a:=self._issue(s,u,trip,well):
                out.append(a)
        # Exclude a target already approached by an independent friendly
        # engineer or already assigned by a player / another controller.
        busy.update(u['target'] for u in crew.values() if u.get('target'))
        allies=[u['cell'] for u in s['objects'] if u['side']==1 and u['type'] in ENGINEERS
                and (u.get('hp') or 0)>0]
        idle={i:u for i,u in crew.items() if i not in busy and i not in self.trips and
              not u.get('target') and not u.get('moving') and u.get('mission') in (None,0,5,11,13)
              and (not u.get('destination') or dist(u['cell'],u['destination'])<=2)}
        if self.recruit:
            uid,born=self.recruit
            u=crew.get(uid)
            if not u or uid in busy or u.get('target') or now-born>=240:
                self.recruit=None
            elif now-born>=16 and u.get('mission')==2:
                idle[uid]=u
        origins=bases+[u['cell'] for u in idle.values()]
        targets=self.targets
        def rank(well):
            return (well['side']!=3,not well['current'],
                    min((dist(c,well['cell']) for c in origins),default=0),well['id'])
        for well in sorted(wells.values(),key=rank):
            if len(out)>=limit or len(self.trips)>=MAX_PARTIES:
                break
            tid=well['id']
            if tid in targets or tid in self.retry or tid in busy:
                continue
            goal=well['cell']
            if any(dist(c,goal)<=4 for c in allies):
                continue
            candidates=(u for u in idle.values() if _safe(u['cell'],goal,threats))
            u=min(candidates,key=lambda u:(dist(u['cell'],goal),u['id']),default=None)
            if u:
                i=u['id']
                trip=Trip(tid,dist(u['cell'],goal),now)
                if a:=self._issue(s,u,trip,well):
                    self.trips[i]=trip
                    if self.recruit and self.recruit[0]==i:
                        self.recruit=None
                    idle.pop(i)
                    out.append(a)
            elif (len(idle)+len(self.trips)<MAX_PARTIES and any(_safe(c,goal,threats) for c in bases)
                  and not any(i not in busy and i not in self.trips and not u.get('target')
                              and any(dist(u['cell'],b)<=5 for b in bases) for i,u in crew.items())):
                if a:=self._train(s,blocked,orders):
                    out.append(a)
                    self.info['申请工程师']=a['product']
        if self.trips:
            self.info['已派工程师']=len(self.trips)
        else:
            self.info.pop('已派工程师',None)
        return out

    def receipt(self,orders,ack,frame):
        statuses=ack.get('statuses') or ()
        for n,a in enumerate(orders):
            if n<len(statuses) and statuses[n]=='Ok':
                continue
            if self.expecting and self.expecting[0]==frame and a.get('product') in ENGINEERS:
                self.expecting=None
            for uid in a.get('units',()):
                trip=self.trips.get(uid)
                if trip and trip.sent==frame:
                    trip.sent=frame-112
                    trip.action=''
