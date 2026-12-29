"""Counter-infiltration regression with real MO detector and spyability flags."""
import unittest

from counterspy import CounterSpy
from factory_space import apron, building_cells


def unit(i, code, cell, kind=0, **kw):
    return dict(dict(id=i, side=0, type=code, kind=kind, cell=list(cell), hp=100,
                     moving=0, mission=5, target=None), **kw)


def base(i=1, code='NAHAND', x=40, **kw):
    return unit(i, code, (x,40), 3, **kw)


def seat(*units, dog='DOG', sites=((37,40),(45,40),(52,40),(68,40),(83,40))):
    return dict(frame=100, session='trial', house=1, seat='ally', money=9000,
                bot=dict(active=True,slot=2,domains=15,human_house=0),
                objects=list(units), factories={}, commitments=[],
                survey=dict(explored=[list(p) for p in sites],
                            terrain=[[*p,0,0,0,0,0,1,1,0,1] for p in sites]),
                buildable=[dict(type=dog,kind=0,lane='Infantry',
                                cost=800 if dog=='HUNTR' else 400 if dog=='CLAIR' else 100)])


def queues(code, n):
    return [dict(op='queue',product=code,units=[]) for _ in range(n)]


class CounterSpyTests(unittest.TestCase):
    def test_real_faction_offers_and_non_detectors(self):
        for barracks,code in [('GAPILE','ADOG'),('NAHAND','DOG'),('YABRCK','YDOG'),
                              ('FABARR','HUNTR'),('FABARR','CLAIR')]:
            with self.subTest(code=code):
                task = CounterSpy()
                self.assertEqual(task.ranges.get(code),7)
                self.assertEqual(task.advance(seat(base(code=barracks), dog=code)), queues(code,1))
        for code in ['DUNE','GHOST','SHK','DOG2','D_CLAIR','SPY','CHITZ']:
            self.assertEqual(CounterSpy().advance(seat(base(),dog=code)),[])

    def test_grouping_and_cap_scale_with_coverage_not_building_count(self):
        s = seat(base(1,'NAHAND'),base(2,'NAWEAP',43),sites=((41,36),(43,39),(52,38)))
        self.assertEqual(CounterSpy().advance(s),queues('DOG',1))
        b = [base(i+1,'NAREFN',40+15*i) for i in range(9)]
        sites = [(39+15*i,40) for i in range(9)]
        task = CounterSpy()
        s = seat(*b,sites=sites)
        self.assertEqual(task.advance(s),queues('DOG',3))
        self.assertEqual(len(task.posts),6)
        self.assertEqual(task.advance(s),[])
        s['frame'] += 120
        self.assertEqual(task.advance(s),[])
        s = seat(*b,sites=sites,dog='HUNTR')
        task = CounterSpy()
        self.assertEqual(task.advance(s),queues('HUNTR',1))
        self.assertEqual(len(task.posts),2)

    def test_no_unknown_targets_or_unseen_impassable_exit_cells(self):
        for b in [base(side=1),base(side=2),base(shared=1),base(hp=0),
                  base(constructing=True),base(code='NACNST')]:
            self.assertFalse(CounterSpy().advance(seat(b)))
        building = base()
        bad = building_cells(building) | apron(building)
        s = seat(building, sites=[*bad,(37,40),(38,40)])
        s['survey']['terrain'][-2][7] = 0
        s['survey']['explored'].pop()
        self.assertFalse(CounterSpy().advance(s))
        s['survey']['explored'].append([38,40])
        task = CounterSpy()
        self.assertEqual(task.advance(s),queues('DOG',1))
        self.assertEqual(task.posts,[(38,40)])

    def test_online_sensor_replaces_guard(self):
        s = seat(base(),base(2,'NASCOM',44, Online=1))
        task = CounterSpy()
        self.assertFalse(task.advance(s))
        self.assertEqual(task.summary()['预计已覆盖'],1)
        s['objects'][1]['Online']=0
        s['frame'] += 40
        self.assertEqual(task.advance(s),queues('DOG',1))

    def test_player_task_cash_serial_queue_and_mailbox(self):
        s = seat(base())
        for opts in [dict(blocked={'Infantry'}),dict(orders=queues('DOG',1)),
                     dict(orders=[dict(op='take_product',factory=2,units=[])]),
                     dict(limit=0),dict(orders=[dict(op='stop',units=[77])]*32)]:
            self.assertFalse(CounterSpy().advance(s,**opts))
        for changes in [dict(_player_active=True),dict(_player_reserve=500),
                        dict(money=1610),dict(_outpost_reserve=8900),dict(locked=True),
                        dict(defeated=True),dict(seat='player'),
                        dict(commitments=[dict(head='E2',balance=100,tail=[['E2',None]])])]:
            self.assertFalse(CounterSpy().advance(dict(s,**changes)))
        for q in [dict(type='DOG',queued=1),dict(type='E2',ready=1),
                  dict(type='E2',paused=1),dict(type='E2',queued=3)]:
            self.assertFalse(CounterSpy().advance(dict(s,factories={'Infantry':q})))
        s['factories']['Infantry']=dict(type='E2',queued=2)
        s['commitments']=[dict(head='E2',balance=80,tail=[['DOG',100]])]
        self.assertFalse(CounterSpy().advance(s))
        s['commitments'][0]['tail']=[['E2',100]]
        self.assertEqual(CounterSpy().advance(s),queues('DOG',1))

    def test_guard_receipt_movement_combat_and_release(self):
        dog = unit(3,'DOG',(49,48))
        task = CounterSpy()
        s = seat(base(),dog)
        orders = task.advance(s)
        self.assertEqual(orders,[dict(op='guard',units=[3],cell=list(task.posts[0]))])
        self.assertEqual(task.reserved,{3})
        self.assertFalse(task.targets)
        task.receipt(orders,dict(statuses=['Ok']),100)
        s['frame'] += 80
        dog.update(moving=1,cell=[46,42])
        self.assertFalse(task.advance(s))
        self.assertEqual(task.summary()['在岗'],0)
        s['frame'] += 200
        dog.update(target=900,mission=1)
        self.assertFalse(task.advance(s))
        self.assertEqual(task.reserved,{3})
        s['frame'] += 100
        dog.update(cell=orders[0]['cell'],target=None,moving=0,mission=11)
        self.assertFalse(task.advance(s))
        self.assertEqual(task.summary()['在岗'],1)
        s['frame'] += 100
        self.assertFalse(task.advance(s,protected={3}))
        self.assertFalse(task.reserved)
        s['session']='other'
        s['objects']=[]
        self.assertFalse(task.advance(s))
        self.assertFalse(task.summary())

    def test_reject_or_stall_switches_cell_without_creating_a_new_dog(self):
        for refused in (True,False):
            task = CounterSpy()
            s = seat(base(),unit(3,'DOG',(50,47)))
            orders = task.advance(s)
            if refused:
                task.receipt(orders,dict(statuses=['Refused']),100)
            s['frame'] += 208
            if not refused:
                self.assertFalse(task.advance(s))
                s['frame'] += 32
            other = task.advance(s)
            self.assertEqual(len(other),1)
            self.assertEqual(other[0]['op'],'guard')
            self.assertNotEqual(orders[0]['cell'],other[0]['cell'])

    def test_never_redirect_owned_or_busy_units(self):
        for flags in [dict(side=1),dict(side=2),dict(shared=1),dict(moving=1),
                      dict(target=5),dict(deployed=1),dict(MindControlled=True)]:
            s = seat(base(),unit(11,'DOG',(39,45),**flags))
            task = CounterSpy()
            self.assertFalse(task.advance(s,blocked={'Infantry'}))
            self.assertFalse(task.reserved)
        s = seat(base(),unit(11,'DOG',(39,45)))
        self.assertFalse(CounterSpy().advance(s,orders=[dict(op='move',units=[11],cell=[34,50])]))

    def test_distant_scout_does_not_replace_a_local_watch(self):
        s = seat(base(),unit(11,'DOG',(145,145)))
        self.assertEqual(CounterSpy().advance(s,protected={11}),queues('DOG',1))
        s['objects'].extend([unit(12,'DOG',(148,148)),unit(13,'DOG',(149,149))])
        self.assertFalse(CounterSpy().advance(s))
