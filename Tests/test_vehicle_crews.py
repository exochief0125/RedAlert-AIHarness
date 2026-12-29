"""Match real MO crew weapons to local, uncontested, idle hardware."""
from unittest import TestCase
from vehicle_crews import PLATFORMS, VehicleCrews, pairings


def u(i,t,kind=0,**kw):
    row=dict(id=i,type=t,kind=kind,side=0,cell=[40,40],hp=200,max=200,mission=5)
    if kind==1:
        row.update(PassengerCount=0,TransportSpaceLeft=1)
    return dict(row,**kw)


def snapshot(*rows):
    return dict(session='A',frame=800,house=5,seat='ally',objects=list(rows),
                bot=dict(active=True,slot=2,human_house=0,domains=15))


class VehicleCrewTests(TestCase):
    def setUp(self):
        self.task=VehicleCrews()
        self.v=u(3,'BFRT',1,TransportSpaceLeft=4)
        self.p=u(1,'E1')
        self.s=snapshot(self.p,self.v)

    def test_native_weapon_modes_and_open_top_four_factions(self):
        for v,p in [('FV','GGI'),('AMC','ENFO'),('TENGU','E1'),('STNK','HARP'),
                    ('BFRT','SNIPE'),('APOC','SHK'),('CNTR','SHOCK'),('JACKAL','COVE')]:
            s=snapshot(u(3,v,1),u(1,p))
            self.assertEqual(VehicleCrews().advance(s),[dict(op='enter',units=[1],target=3)])
        self.assertTrue(pairings()['FV','GGI'][0])
        self.assertFalse(pairings()['FV','ENFO'][0])
        self.assertEqual({v for v,p in pairings()},PLATFORMS)

    def test_no_conscripting_specialists_or_ordinary_transport(self):
        for t in ('HTK','SCAR','BOREK','YHVR','STING','DRACO','CYCL','GHTNK','LCRF','STALKER'):
            self.assertFalse(VehicleCrews().advance(snapshot(self.p,u(3,t,1))))
        for t in ('ENGINEER','SPY','GHOST','AMEDIC','ADOG','SENGINEER','YENGINEER','YURI','HUNTR'):
            self.assertFalse(VehicleCrews().advance(snapshot(self.v,u(1,t))))

    def test_hold_both_until_observed_passenger_and_release(self):
        orders=self.task.advance(self.s)
        self.assertEqual(self.task.reserved,{1,3})
        self.assertEqual(self.task.targets,{3})
        self.task.receipt(orders,dict(statuses=['Ok']),800)
        self.assertEqual(self.task.summary()['实载'],0)
        self.s['frame']+=12
        self.s['objects'].append(u(2,'GGI'))
        self.assertFalse(self.task.advance(self.s))
        self.v.update(PassengerCount=1,TransportSpaceLeft=3)
        self.s['objects'].remove(self.p)
        self.s['frame']+=24
        self.task.observe(self.s)
        self.assertFalse(self.task.reserved)
        self.assertEqual(self.task.summary()['实载'],1)
        self.assertEqual(self.task.advance(self.s),[dict(op='enter',units=[2],target=3)])

    def test_explicit_orders_protection_inflight_and_mailbox(self):
        for i in (1,3):
            self.assertFalse(self.task.advance(self.s,protected={i}))
            self.assertFalse(self.task.advance(self.s,orders=[dict(op='move',units=[i])]))
        self.assertFalse(self.task.advance(self.s,orders=[dict(op='enter',units=[4],target=3)]))
        self.assertFalse(self.task.advance(self.s,orders=[dict(op='queue',units=[])]*32))
        self.assertFalse(self.task.advance(self.s,limit=0))
        self.assertTrue(self.task.advance(self.s))
        self.assertFalse(self.task.advance(self.s,protected={3}))
        self.assertFalse(self.task.reserved)

    def test_no_stealing_movers_damaged_or_occupied_vehicles(self):
        for v in (dict(moving=1),dict(destination=[50,40]),dict(target=8),dict(bunker_id=7),
                  dict(PassengerCount=4),dict(PassengerCount=None),dict(TransportSpaceLeft=None),
                  dict(TransportSpaceLeft=0),dict(side=1),dict(shared=1),dict(iron_curtain_frames=7),
                  dict(mind_controlled=True),dict(hp=90)):
            self.assertFalse(VehicleCrews().advance(snapshot(self.p,dict(self.v,**v))),v)
        for p in (dict(moving=1),dict(mission=2),dict(target=8),dict(Rank=1),dict(side=1),
                  dict(deployed=1),dict(mind_controlled=True),dict(cell=[40,49])):
            self.assertFalse(VehicleCrews().advance(snapshot(self.v,dict(self.p,**p))),p)

    def test_enemy_safety_and_anti_air(self):
        plane=u(150,'ORCA',2,side=2,cell=[80,80])
        s=snapshot(u(3,'FV',1),self.p,plane)
        self.assertFalse(self.task.advance(s))
        s['objects'].append(u(2,'GGI',cell=[42,41]))
        s['frame']+=8
        self.assertEqual(self.task.advance(s)[0]['units'],[2])
        plane['cell']=[46,42]
        s['frame']+=8
        self.assertFalse(self.task.advance(s))
        self.assertFalse(self.task.reserved)

    def test_pause_takeover_timeout_or_failed_delivery(self):
        for failed in (True,False):
            t=VehicleCrews()
            s=snapshot(self.p,self.v)
            orders=t.advance(s)
            if failed:
                t.receipt(orders,dict(statuses=['Refused']),800)
            s['frame']+=145
            self.assertFalse(t.advance(s))
            self.assertFalse(t.reserved)
            s.update(frame=33,session='B')
            self.assertTrue(t.advance(s))
            s.update(locked=True,frame=41)
            self.assertFalse(t.advance(s))
            self.assertFalse(t.reserved)

    def test_only_two_in_flight_and_never_double_book(self):
        s=snapshot(*[u(i,'GGI') for i in range(1,8)],*[u(i,'BFRT',1) for i in range(11,18)])
        orders=self.task.advance(s)
        self.assertEqual(len(orders),2)
        self.assertEqual(len(self.task.reserved),4)
        s['frame']+=8
        self.assertFalse(self.task.advance(s))
