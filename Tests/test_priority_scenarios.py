"""Repeatable, headless integration tests for a player-directed expansion.

The queue adapter mirrors Factory::cancel_one_holder for vehicle products:
remove one matching queued copy before considering the unfinished head. A
receipt is not a delivery. Each observation is regenerated from engine state.
"""
from collections import Counter
from copy import deepcopy
from itertools import product
from random import Random
import unittest

from battle_map import Grid
from bot_rules import OutcomeTracker
from placement import anchor
from player_priority import Priority
from production import BotPlayer


GRID = Grid(126,4,3,118,110)
GOAL = GRID.raw([50,50])
START = GRID.raw([75,20])
EXPAND = '拉基地到中间发展'


def asset(uid, code, kind=3, cell=START, side=0):
    obj = dict(id=uid,type=code,kind=kind,cell=list(cell),hp=500,side=side)
    if code=='PCV':
        obj.update(moving=False,deployed=False,deployment=dict(
            into='YACNST',yard=True,site_ok=True,allowed=True,sites=[]))
    return obj


def offer(code,line='Vehicle'):
    return dict(type=code,lane=line,kind={'Infantry':0,'Vehicle':1,'Building':3}[line],cost=1000)


class Engine:
    def __init__(self, queue=(), ready=False, car=False):
        self.queue = list(queue)
        self.ready = ready and bool(queue)
        self.priority = Priority(GRID)
        self.player = BotPlayer()
        self.tracker = OutcomeTracker()
        self.seq = 0
        self.sent = []
        self.accepted = Counter()
        self.rejections = 0
        buildings = ['YACNST','YAPOWR','YARIREFN','YABRCK','YAWEAP','YAPSIS']
        own = [asset(i,t) for i,t in enumerate(buildings,1)]
        self.s = dict(session='demo',house=1,frame=100,seat='ally',money=30000,
                      bot=dict(active=True,slot=2,domains=15,human_house=0),
                      power=[600,200],ack=None,factories={},commitments=[],
                      objects=own+[asset(8,'DUNE',0),asset(9,'PCV',1,GOAL,1)],
                      buildable=[offer('PCV'),offer('YTNK'),offer('LTNK'),
                                 offer('DUNE','Infantry'),offer('YAPOWR','Building')])
        if car:
            self.spawn()
        self.refresh()
        self.old = deepcopy(self.s)
        self.priority.receive(1,EXPAND,self.s)

    def spawn(self):
        self.car = asset(70,'PCV',1)
        self.s['objects'].append(self.car)

    def refresh(self):
        self.s['factories'].pop('Vehicle',None)
        self.s['commitments'] = []
        if self.queue:
            head,*tail = self.queue
            self.s['factories']['Vehicle'] = dict(type=head,ready=int(self.ready),
                progress=100 if self.ready else 41,queued=len(self.queue))
            self.s['commitments'].append(dict(head=head,balance=0 if self.ready else 900,
                                               tail=[[t,500] for t in tail]))

    def tick(self, limit=32, frames=8):
        self.s['frame'] += frames
        self.refresh()
        self.tracker.observe(self.s)
        orders = self.priority.advance(self.s,self.player)
        self.priority.publish(self.s)
        if not orders:
            orders = self.player.advance(self.s)
            if orders:
                self.player.submitted()
        assert len(orders)<=32, orders
        if not orders:
            return []
        self.seq += 1
        self.sent.append(orders)
        self.tracker.issued(self.s,self.seq,orders)
        statuses = []
        for i,a in enumerate(orders):
            if i>=limit:
                self.rejections += 1
                statuses.append('refused')
                continue
            op,t = a['op'],a.get('product')
            self.accepted[op,t]+=1
            if op=='cancel':
                if t in self.queue[1:]:
                    self.queue.pop(self.queue.index(t,1))
                else:
                    assert self.queue and self.queue[0]==t and not self.ready, (a,self.queue,self.ready)
                    self.queue.pop(0)
            elif op=='queue' and t=='PCV':
                assert t not in self.queue
                self.queue.append(t)
            elif op=='move':
                assert a['units']==[70]
                self.car.update(moving=True,destination=a['cell'])
            elif op=='deploy':
                assert a['units']==[70] and not self.car['moving']
                assert self.car['deployment']['site_ok'] and self.car['deployment']['allowed']
                self.s['objects'].remove(self.car)
            statuses.append('Ok')
        self.s['ack'] = dict(seq=self.seq,frame=self.s['frame'],statuses=statuses)
        self.player.acknowledge(orders,self.s['ack'])
        return orders

    def release_head(self):
        assert self.ready
        code = self.queue.pop(0)
        self.ready = False
        if code=='PCV':
            self.spawn()

    def arrive(self):
        self.car.update(moving=False,cell=self.car.pop('destination'))


class PriorityScenarios(unittest.TestCase):
    def complete(self,e,blocked=False):
        self.assertTrue(e.priority.active)
        self.assertEqual(e.car['destination'],GOAL)
        self.assertFalse(e.tick())
        e.arrive()
        if blocked:
            alt = [GOAL[0]+3,GOAL[1]]
            e.car['deployment'].update(allowed=False,site_ok=False,sites=[alt])
            self.assertEqual(e.tick(),[dict(op='move',units=[70],cell=alt)])
            e.arrive()
            e.car['deployment'].update(allowed=True,site_ok=True)
        self.assertEqual(e.tick(),[dict(op='deploy',units=[70])])
        self.assertFalse(e.tick(frames=160))
        self.assertTrue(e.priority.active)
        new = asset(99,'YACNST',cell=e.car['cell'])
        new.update(constructing=True,hp=0)
        e.s['objects'].append(new)
        self.assertFalse(e.tick())
        self.assertTrue(e.priority.active)
        new.update(constructing=False,hp=1000)
        self.assertFalse(e.tick())
        self.assertFalse(e.priority.active,e.priority.status)
        self.assertFalse(e.priority.locked)
        self.assertFalse(e.priority.reserved)
        self.assertEqual(e.s.get('growth_yard'),99)
        self.assertEqual(anchor(e.s),new['cell'])
        action = dict(op='queue',product='YTNK')
        self.assertEqual(e.priority.protect(e.s,e.s,e.player,[action]),([action],[]))
        self.assertEqual(e.priority.protect(e.old,e.s,e.player,[action])[0],[])

    def test_mixed_random_queues_through_growth(self):
        for size,ready,pcv,partial in product((0,1,2,5,31,32,33,65), (False,True),
                                              ('none','head','tail','field'),(False,True)):
            if not size and (ready or pcv in ('head','tail')) or size==1 and pcv=='tail':
                continue
            seed = size*100+int(ready)*20+int(partial)
            rng = Random(seed)
            q = rng.choices(['LTNK','YTNK'],k=size)
            if pcv in ('head','tail'):
                q[0 if pcv=='head' else rng.randrange(1,size)] = 'PCV'
            with self.subTest(size=size,ready=ready,pcv=pcv,partial=partial,seed=seed):
                e = Engine(q,ready,pcv=='field')
                for tick in range(80):
                    limit = rng.randrange(1,9) if partial else 32
                    if e.accepted['move',None] and e.car['moving']:
                        # Give the car normal progress while later batches drain.
                        for k,x in enumerate(e.car['cell']):
                            e.car['cell'][k] += (x<GOAL[k])-(x>GOAL[k])
                    e.tick(limit)
                    self.assertEqual(e.priority.locked,{'Vehicle'})
                    self.assertEqual(e.accepted['cancel','PCV'],0)
                    if e.ready and len(e.queue)<=2 and tick>=4:
                        e.release_head()
                    elif e.queue==['PCV']:
                        e.ready = True
                    if e.accepted['move',None] and not e.queue:
                        break
                self.assertEqual(e.accepted['move',None],1,e.priority.status)
                self.assertEqual(e.accepted['queue','PCV'],int(pcv=='none'))
                self.complete(e,blocked=partial)

    def test_existing_pcv_immediate_move_and_cancel_conflicts(self):
        e = Engine(['YTNK']*48,car=True)
        first = e.tick()
        self.assertIn(dict(op='move',units=[70],cell=GOAL),first)
        self.assertEqual(e.accepted['cancel','YTNK'],31)
        e.tick()
        self.assertFalse(e.queue)
        self.assertFalse(e.accepted['queue','PCV'])
        self.complete(e)

    def test_only_vehicle_locked_and_group_conflict_filtered(self):
        e = Engine(car=True)
        e.player.session = e.s['session']
        e.player.tail = {'Vehicle':[('YTNK',10)],'Infantry':[('DUNE',15)]}
        e.player.staged = e.player.tail.copy()
        e.player.routes[(70,)] = [[90,100]]
        e.player.groups['main'] = [70,8]
        e.tick()
        self.assertEqual(e.player.tail,{'Infantry':[('DUNE',15)]})
        self.assertNotIn('Vehicle',e.player.staged)
        self.assertNotIn((70,),e.player.routes)
        actions = [dict(op='queue',product='YTNK'),dict(op='queue',product='DUNE'),
                   dict(op='queue',product='YAPOWR'),dict(op='deploy',units=[70]),
                   dict(op='move',group='main',cell=[30,40]),dict(op='cancel',product='PCV'),
                   dict(op='take_product',factory=3),dict(op='take_product',factory=2)]
        kept,errors = e.priority.protect(e.old,e.s,e.player,actions)
        self.assertEqual(kept,[actions[1],actions[2],dict(op='move',units=[8],cell=[30,40]),actions[7]])
        self.assertEqual([r[0] for r in errors],[0,3,5,6])

    def test_ready_exit_blocked_then_released(self):
        for head in ('YTNK','PCV'):
            with self.subTest(head=head):
                e = Engine([head,'YTNK','LTNK'],ready=True)
                e.tick()
                self.assertEqual(e.queue,[head])
                for _ in range(10):
                    self.assertFalse(e.tick(frames=48))
                self.assertTrue(e.priority.active)
                e.release_head()
                e.tick()
                if head!='PCV':
                    self.assertEqual(e.queue,['PCV'])
                    e.ready = True
                    e.release_head()
                    e.tick()
                self.complete(e)

    def test_repair_factory_before_queue_then_release_building_lane(self):
        e = Engine()
        e.s['objects'] = [o for o in e.s['objects'] if o['type']!='YAWEAP']
        e.s['buildable'] = [offer('YAWEAP','Building'),offer('DUNE','Infantry')]
        self.assertEqual(e.tick(),[dict(op='queue',units=[],product='YAWEAP')])
        self.assertEqual(e.priority.locked,{'Vehicle','Building'})
        e.s['factories']['Building'] = dict(type='YAWEAP',ready=0,queued=1,sites=[])
        self.assertFalse(e.tick())
        e.s['factories']['Building'].update(ready=1,sites=[[START[0]+5,START[1]]])
        order = e.tick()[0]
        self.assertEqual((order['op'],order['product']),('place','YAWEAP'))
        del e.s['factories']['Building']
        e.s['objects'].append(asset(35,'YAWEAP',cell=order['cell']))
        e.s['buildable'].append(offer('PCV'))
        e.tick()
        self.assertEqual(e.queue,['PCV'])
        self.assertEqual(e.priority.locked,{'Vehicle'})
        e.ready = True
        e.release_head()
        e.tick()
        self.complete(e)

    def test_no_duplicate_during_ack_gap_and_retry_after_partial_loss(self):
        e = Engine()
        self.assertTrue(e.tick(limit=0))
        self.assertEqual(e.rejections,1)
        self.assertFalse(e.queue)
        self.assertFalse(e.tick(frames=32))
        self.assertTrue(e.tick(frames=16))
        self.assertEqual(e.queue,['PCV'])
        self.assertFalse(e.tick(frames=96))
        self.assertEqual(e.accepted['queue','PCV'],1)

    def test_money_and_seat_interruptions_restart_only_on_fresh_frame(self):
        e = Engine()
        e.s['money'] = 0
        self.assertFalse(e.tick())
        e.s['money'] = 15000
        e.s['locked'] = True
        self.assertFalse(e.tick())
        e.s['locked'] = False
        self.assertEqual(e.tick(),[dict(op='queue',product='PCV',units=[])])
        self.assertFalse(e.priority.advance(e.s,e.player))
        self.assertEqual(e.accepted['queue','PCV'],1)

    def test_car_lost_en_route_then_rebuilt_and_redirected(self):
        e = Engine(car=True)
        self.assertEqual(e.tick()[0]['op'],'move')
        e.s['objects'].remove(e.car)
        self.assertFalse(e.tick())
        self.assertFalse(e.tick(frames=64))
        self.assertTrue(e.priority.active)
        e.tick()
        self.assertEqual(e.queue,['PCV'])
        e.ready = True
        e.release_head()
        e.tick()
        self.complete(e)

    def test_clear_all_adds_infantry_to_cancel_set_only_when_requested(self):
        e = Engine(['YTNK']*31)
        e.s['factories']['Infantry'] = dict(type='DUNE',ready=0,queued=1,progress=20)
        before = deepcopy(e.s)
        regular = e.priority.advance(before,e.player)
        self.assertEqual({a['product'] for a in regular},{'YTNK'})
        e.priority.receive(2,'取消其他订单',e.s)
        both = e.priority.advance(e.s,e.player)
        self.assertEqual(len(both),32)
        self.assertEqual(Counter(a['product'] for a in both),Counter(YTNK=31,DUNE=1))

    def test_vehicle_queue_is_not_restarted_when_reading_existing_commitment(self):
        e = Engine(['YTNK','PCV','YTNK','LTNK'])
        self.assertEqual(len(e.tick(limit=1)),3)
        self.assertEqual(e.queue,['YTNK','PCV','LTNK'])
        self.assertEqual(len(e.tick()),2)
        self.assertEqual(e.queue,['PCV'])
        self.assertFalse(e.tick(frames=320))
        self.assertEqual(e.accepted['queue','PCV'],0)


if __name__=='__main__':
    unittest.main()
