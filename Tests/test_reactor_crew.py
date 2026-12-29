"""Bio reactor admission, budget, progress and release against VERA seat rows."""
import unittest

from reactor_crew import ReactorCrew


def plant(uid=1, n=0, **kw):
    return dict(dict(id=uid, kind=3, type='YAPOWR', side=0, hp=750, max=750, Online=1,
                     cell=[102,82], PassengerCount=n, TransportSpaceLeft=5-n), **kw)


def soldier(uid, **kw):
    return dict(dict(id=uid, kind=0, type='INIT', side=0, hp=150, max=150, mission=5,
                     cell=[100,78], moving=0, Rank=0, target=None), **kw)


def game(*objects):
    return dict(frame=80,session='trial', house=2, seat='ally', money=8000, power=[300,180],
                bot=dict(active=True,slot=2,domains=15,human_house=1),
                objects=list(objects), factories={}, commitments=[],
                buildable=[dict(type='INIT', kind=0, lane='Infantry', cost=150),
                           dict(type='SCRG', kind=0, lane='Infantry', cost=1050),
                           dict(type='YAWEAP', kind=3, lane='Building', cost=2000)])


def train(n):
    return [dict(op='queue',product='INIT',units=[]) for _ in range(n)]


class CrewTests(unittest.TestCase):
    def setUp(self):
        self.c=ReactorCrew()

    def test_native_entry_ack_is_not_a_passenger(self):
        s=game(plant(),soldier(6))
        orders=self.c.advance(s)
        self.assertEqual(orders,[dict(op='enter',units=[6],target=1)]+train(4))
        self.assertEqual(self.c.reserved,{6})
        self.assertEqual(self.c.targets,{1})
        self.c.receipt(orders,dict(statuses=['Ok']*5),s['frame'])
        self.assertEqual(self.c.summary()['在炉'],0)
        s['frame']+=8
        s['objects']=[plant(n=1)]
        s['power']=[350,180]
        self.assertEqual(self.c.advance(s),[])
        self.assertFalse(self.c.reserved)
        self.assertEqual(self.c.summary()['在炉'],1)
        self.assertEqual(self.c.summary()['额定增电'],50)
        self.assertEqual(self.c.summary()['全局电力余量'],170)

    def test_idle_unprotected_initiates_only(self):
        s=game(plant(),soldier(2),soldier(3),soldier(4,side=1),soldier(5,type='YENGINEER'),
               soldier(6,type='SCRG'),soldier(7,Rank=1),soldier(8,target=90),
               soldier(9,mission=7),soldier(10,moving=1,mission=2),soldier(11,deployed=1),
               soldier(12,cell=[180,121]),soldier(13,mission=25),soldier(14))
        expected=[dict(op='enter',units=[2],target=1)]
        self.assertEqual(self.c.advance(s,protected={3},blocked={'Infantry'},
                         orders=[dict(op='move',units=[14],cell=[98,69])]),expected)
        s['frame']+=8
        self.assertFalse(self.c.advance(s,protected={1}))
        self.assertFalse(self.c.reserved)

    def test_full_offline_lost_and_other_buildings(self):
        s=game(plant(1,5),plant(2,constructing=1),plant(3,side=1),plant(4,hp=0),
               plant(5,type='YAGRND'),plant(6,Online=0),plant(7,mission=19),
               plant(8,TransportSpaceLeft=0),soldier(20))
        self.assertFalse(self.c.advance(s))
        s['objects']=[plant(9,n=4),soldier(20),soldier(21)]
        s['frame']+=8
        self.assertEqual(self.c.advance(s),[dict(op='enter',target=9,units=[20])])
        s['objects'][0]['side']=2
        s['frame']+=8
        self.c.observe(s)
        self.assertFalse(self.c.reserved)
        self.assertFalse(self.c.summary())

    def test_retry_no_progress_only_and_retarget_on_refusal(self):
        s=game(plant(),plant(2),soldier(6,cell=[92,77]))
        first=self.c.advance(s,blocked=['Infantry'])
        s['frame']+=112
        s['objects'][-1].update(mission=7,moving=1,cell=[98,80])
        self.assertFalse(self.c.advance(s,blocked=['Infantry']))
        s['frame']+=32
        self.assertFalse(self.c.advance(s,blocked=['Infantry']))
        s['frame']+=96
        self.assertEqual(self.c.advance(s,blocked=['Infantry']),first)
        self.c.receipt(first,dict(statuses=['Refused']),s['frame'])
        self.assertFalse(self.c.reserved)
        s['frame']+=8
        s['objects'][-1].update(mission=5,moving=0)
        self.assertEqual(self.c.advance(s,blocked=['Infantry']),[dict(op='enter',target=2,units=[6])])
        s['session']='next'
        self.c.observe(s)
        self.assertFalse(self.c.reserved)

    def test_bounded_retry_when_accepted_unit_cannot_reach(self):
        s=game(plant(n=4),soldier(6))
        for _ in range(3):
            self.assertEqual(self.c.advance(s),[dict(op='enter',target=1,units=[6])])
            s['frame']+=128
        self.assertFalse(self.c.advance(s))
        self.assertFalse(self.c.reserved)
        s['frame']+=640
        self.assertEqual(self.c.advance(s),[dict(op='enter',target=1,units=[6])])

    def test_backup_margin_and_charge_first_even_at_surplus(self):
        s=game(plant(),plant(2))
        s['power']=[600,100]
        self.assertEqual(self.c.advance(s),train(5))
        s['frame']+=400
        s['objects'][0]=plant(n=5)
        self.assertFalse(self.c.advance(s))
        s['power']=[600,410]
        s['frame']+=8
        self.assertEqual(self.c.advance(s),train(3))
        self.assertFalse(self.c.advance(s))

    def test_new_infantry_leaves_barracks_before_recruiting_more(self):
        s=game(plant(1,cell=[122,80]),plant(2),soldier(8,moving=1,mission=2))
        self.assertEqual(self.c.advance(s),train(4))
        s['frame']+=32
        s['objects'][-1].update(moving=0,mission=5)
        self.assertEqual(self.c.advance(s),[dict(op='enter',target=2,units=[8])])

    def test_last_three_leaving_factory_are_not_missing(self):
        s=game(plant(n=2),*(soldier(i,moving=1,mission=2) for i in (2896,3021,3144)))
        s['frame']=360
        self.c.observe(s)
        s['frame']=480
        self.assertFalse(self.c.advance(s))
        s['frame']=608
        self.assertEqual(self.c.advance(s),train(3))

    def test_guard_auto_targeting_neutral_house_is_releasable(self):
        s=game(plant(n=4),soldier(3144,target=1761,TargetInRange=1,CanFireAtTarget=1),
               plant(1761,type='CAWASH07',side=3))
        self.assertFalse(self.c.advance(s,protected={3144},blocked={'Infantry'}))
        s['frame']+=8
        s['objects'][2]['side']=2
        self.assertFalse(self.c.advance(s,blocked={'Infantry'}))
        s['frame']+=8
        s['objects'][2]['side']=3
        s['objects'][1]['mission']=1
        self.assertFalse(self.c.advance(s,blocked={'Infantry'}))
        s['frame']+=8
        s['objects'][1]['mission']=5
        self.assertEqual(self.c.advance(s),[dict(op='enter',units=[3144],target=1)])

    def test_no_duplicate_queue_no_overspend_or_player_theft(self):
        s=game(plant())
        self.assertFalse(self.c.advance(s,blocked=['Infantry']))
        self.assertFalse(self.c.advance(s,orders=[dict(op='queue',product='SCRG',units=[])]))
        self.assertFalse(self.c.advance(s,orders=[dict(op='stop',units=[2])]*28))
        self.assertFalse(self.c.advance(dict(s,_player_reserve=100)))
        for f in [dict(type='SCRG',queued=2),dict(type='INIT',queued=1),
                  dict(type='SCRG',queued=1,ready=1)]:
            self.assertFalse(self.c.advance(dict(s,factories={'Infantry':f})))
        s['money']=3500
        s['commitments']=[dict(head='SCRG',balance=1050,tail=[['SCRG',1050]])]
        self.assertFalse(self.c.advance(s))
        s['power']=[150,270]
        s['frame']+=8
        self.assertEqual(self.c.advance(s),train(5))

    def test_disabled_seat_and_rewind(self):
        s=game(plant(),soldier(3))
        self.c.advance(s)
        self.assertTrue(self.c.reserved)
        self.c.observe(dict(s,locked=True,frame=88))
        self.assertFalse(self.c.reserved)
        s.update(frame=16,objects=[plant()])
        self.assertEqual(self.c.advance(s),train(5))
