"""Share the local skirmish seat's barracks and infantry without double tasking."""
from oil_claim import OilClaim
from reactor_crew import ReactorCrew
from urban_guard import UrbanGuard
from raid_assets import ENGINEERS
from tank_posts import TankPosts
from vehicle_crews import VehicleCrews
from field_care import FieldCare
from player_tools import ready
from counterspy import CounterSpy


class SupportTasks:
    def __init__(self,grid):
        self.oil=OilClaim(grid)
        self.power=ReactorCrew()
        self.guard=UrbanGuard()
        self.posts=TankPosts()
        self.crews=VehicleCrews()
        self.care=FieldCare()
        self.counterspy=CounterSpy(grid)
        self.tasks=(self.oil,self.power,self.guard,self.posts,self.crews,self.care,self.counterspy)
        self.last_batch=None
        self.wait_for_army=False
        self.issued=[]
        self.seat=None
        self.frame=-1
        self.grid=grid

    @property
    def reserved(self):
        return set().union(*(task.reserved for task in self.tasks))

    @property
    def targets(self):
        return set().union(*(task.targets for task in self.tasks))

    def observe(self,s,priority):
        key=(s['session'],s['house'])
        if key!=self.seat or s['frame']<self.frame:
            if self.seat is not None:
                self.__init__(self.grid)
            self.seat=key
        self.frame=s['frame']
        self.issued=[]
        self.oil.book=priority.book
        for task in self.tasks:
            task.observe(s)
        self.publish(s)

    def publish(self,s):
        s['support']={k:data for k,t in zip(('油井','生化反应炉','驻军','坦克碉堡','战车配员','战地维修','反间警戒'),self.tasks)
                      if (data:=t.summary())}

    def receipt(self,orders,ack,frame):
        for task in self.tasks:
            task.receipt(orders,ack,frame)
        if self.last_batch and self.last_batch[0]==frame:
            if not any(a['op']=='queue' and a.get('product')==self.last_batch[1] and code=='Ok'
                       for a,code in zip(orders,ack.get('statuses',()))):
                self.wait_for_army=False

    def advance(self,s,priority,player,plan,protected,orders,limit):
        if not ready(s):
            return []
        # Task-local reservations persist until a fresh snapshot, not a queue ACK.
        busy=set(protected)|priority.delivered
        busy.update(a['target'] for a in orders if a['op'] in ('capture','enter')
                    and type(a.get('target'))==int)
        blocked=priority.locked|set(plan.paused)
        if (s.get('_player_reserve') or player.tail.get('Infantry') or
                any(a['op'] in ('queue','pause','cancel') and plan.lanes.get(a.get('product'))=='Infantry'
                    or a['op']=='take_product' and a.get('factory')==2 for a in orders)):
            blocked.add('Infantry')
        if priority.req and priority.req.line in ('Infantry','Vehicle'):
            busy.update(i for i,u in plan.unit.items() if u['type']==priority.req.product)
        suspend=bool(priority.operation or priority.returning or
                     priority.req and priority.req.product in ENGINEERS)
        if priority.attack and not priority.attack.done:
            busy.update(priority.attack.members)
        # Replenishment must still get openings when many plants and houses
        # want volunteers. A lone oil engineer may join an existing combat queue.
        if self.last_batch and s['frame']-self.last_batch[0]>=1200:
            self.wait_for_army=False
        power_first=(self.power.margin<=0 or self.power.loaded<self.power.capacity or not self.last_batch
                     or self.last_batch[2]!='power')
        order=(self.power,self.guard) if power_first else (self.guard,self.power)
        extra=[]
        assault=bool(priority.attack and not priority.attack.done)
        for task in (self.posts,self.care,self.oil,self.counterspy,self.crews,*order):
            other=set().union(*(x.reserved|x.targets for x in self.tasks if x is not task))
            if task is self.care:
                # A stationary crew doesn't own the wrench. Keep the tank
                # reserved and the entrance free for anyone still travelling.
                other.difference_update(self.posts.loaded.values())
            if task in (self.crews,self.counterspy) and (assault or priority.active):
                continue
            if len(extra)>=limit:
                break
            options={}
            unavailable=blocked.copy()
            if task is self.posts:
                options['assault']=assault and not getattr(priority.attack,'cancel',None)
            elif task is self.oil:
                options['suspend']=suspend
            elif self.wait_for_army and plan.active and 'Infantry' in plan.options.values():
                unavailable.add('Infantry')
            if task is not self.oil and priority.attack and not priority.attack.done:
                unavailable.add('Infantry')
                other.update(i for i,u in plan.unit.items() if u['kind']==0)
            batch=task.advance(s,protected=busy|other,blocked=unavailable,
                               orders=orders+extra,limit=limit-len(extra),**options)
            extra.extend(batch)
            busy.update(i for a in batch for i in a.get('units',()))
            if product:=next((a['product'] for a in batch if a['op']=='queue'),None):
                blocked.add('Infantry')
                if task is not self.oil:
                    self.last_batch=(s['frame'],product,'power' if task is self.power else 'guard')
                    self.wait_for_army=True
        self.issued=extra.copy()
        self.publish(s)
        return extra

    def note_army(self,orders,plan):
        if any(a['op']=='queue' and plan.lanes.get(a['product'])=='Infantry'
               and a.get('product') not in ENGINEERS for a in orders):
            self.wait_for_army=False
