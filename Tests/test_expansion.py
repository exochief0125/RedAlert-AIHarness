"""Synthetic seat snapshots use real MCV travel and deployment code. No live I/O."""
from unittest import TestCase

from expansion import Expansion, sites
from force_plan import ForcePlan
from player_priority import Priority
from production import BotPlayer
from test_base_route import mcv, yard
from test_force_plan import seat
from test_strike_wave import obj, GRID, HOME


def terrain(x,amount=0,zone=3):
    return [x,90,0,4,amount,0,0,1,1,0,zone]


def scenario():
    s=seat()
    s['money']=18000
    s['buildable'].append(dict(type='YARIREFN',lane='Building',kind=3,cost=2000))
    s['objects'][1]['cell']=[92,90]
    s['objects'].extend(obj(i,'MARA',1) for i in range(20,42))
    s['objects'].append(obj(9,'YAWEAP',3,[102,94]))
    rows=[terrain(x) for x in range(100,139,4)]+[terrain(144,6),terrain(148,9)]
    s['survey']=dict(frame=s['frame'],stride=4,terrain=rows,explored=[r[:2] for r in rows])
    return s


class ExpansionTests(TestCase):
    def setUp(self):
        self.s=scenario()
        self.plan=ForcePlan()
        self.player=BotPlayer()
        self.priority=Priority(GRID)
        self.task=Expansion(GRID)

    def offered(self):
        self.plan.observe(self.s)
        return sites(self.s,GRID,self.plan)

    def choose(self):
        choice=self.offered()['矿1']
        self.s['_doctrine']={'version':1,'expansion':choice}
        return choice

    def step(self,dt=8,hold=False,busy=(),orders=(),limit=8):
        s=self.s
        for k in ('_outpost','_outpost_reserve'):
            s.pop(k,None)
        s['frame']+=dt
        self.plan.observe(s)
        self.task.observe(s,self.priority,hold)
        return self.task.advance(s,self.priority,self.player,self.plan,set(busy),list(orders),limit)

    def request_car(self):
        self.choice=self.choose()
        orders=self.step()
        self.assertEqual(orders,[dict(op='queue',product='PCV',units=[])])
        self.task.receipt(orders,dict(statuses=['Ok']),self.s['frame'])
        self.assertEqual(self.s['_outpost_reserve'],2000)
        self.assertFalse(self.step())
        self.assertFalse(self.task.route)

    def test_remote_deposit_spawns_a_new_mcv_before_refinery(self):
        self.request_car()
        site=self.choice['site']
        self.assertListEqual(site,[136,90])
        self.s['objects'].append(mcv(99,site,side=1))
        self.assertFalse(self.step())
        car=mcv(100,HOME)
        self.s['objects'].append(car)
        self.assertEqual(self.step(),[dict(op='move',units=[100],cell=site)])
        self.assertEqual(self.task.reserved,{100})
        car.update(cell=site,destination=site,moving=True)
        self.assertFalse(self.step())
        car.update(moving=False,destination=None)
        self.assertEqual(self.step(),[dict(op='deploy',units=[100])])
        self.s['objects'].remove(car)
        self.assertFalse(self.step())
        self.assertFalse(self.task.job['yard'])
        new=dict(yard(101,[site[0]-1,site[1]-1]),hp=0,constructing=True)
        self.s['objects'].extend([new,dict(yard(102,site),side=1)])
        self.assertFalse(self.step())
        self.assertFalse(self.task.job['yard'])
        new.update(hp=1500,constructing=False)
        self.assertFalse(self.step())
        self.assertEqual(self.task.job['yard'],101)
        self.assertFalse(self.task.reserved)
        self.assertEqual(self.step(),[dict(op='queue',product='YARIREFN',units=[])])
        self.assertFalse(self.step())
        self.assertEqual(self.s['_outpost'],('YARIREFN',self.choice['ore'],101))
        dock=obj(110,'YARIREFN',3,(140,90),constructing=True)
        self.s['objects'].append(dock)
        self.assertFalse(self.step())
        self.assertIsNotNone(self.task.job)
        dock['constructing']=False
        self.assertFalse(self.step())
        self.assertIsNone(self.task.job)
        self.assertIn('已确认',self.task.summary())
        self.assertFalse(self.step())
        self.assertFalse(self.offered())

    def test_near_deposit_uses_existing_yard_no_vehicle(self):
        rows=[terrain(100),terrain(112,8),terrain(116,4)]
        self.s['survey'].update(terrain=rows,explored=[r[:2] for r in rows])
        self.s['objects'][1]['cell']=[90,90]
        choice=self.choose()
        self.assertEqual(choice['yard'],1)
        self.assertIsNone(choice['mcv'])
        self.assertEqual(self.step(),[dict(op='queue',product='YARIREFN',units=[])])

    def test_no_expansion_when_deposits_owned_by_ally_or_us(self):
        for side in (0,1):
            self.s=scenario()
            self.s['objects'].append(obj(100,'GAREFN',3,(150,90),side=side))
            self.assertFalse(self.offered(),side)

    def test_new_ally_site_between_review_and_submission_cancels_expansion(self):
        self.choose()
        self.s['objects'].append(obj(116,'GAREFN',3,(148,92),side=1,hp=0,constructing=True))
        self.assertFalse(self.step())
        self.assertIsNone(self.task.job)
        self.assertFalse(self.task.reserved)

    def test_refinery_placement_uses_only_legal_outpost_preview_sites(self):
        choice=self.choose()
        self.s['objects'].append(yard(101,[135,89]))
        self.s['_doctrine']['expansion']=dict(choice,yard=101,mcv=None)
        self.assertEqual(self.step(),[dict(op='queue',product='YARIREFN',units=[])])
        home,remote=[95,95],[140,91]
        factory=dict(type='YARIREFN',ready=True,sites=[home])
        self.s['factories']={'Building':factory}
        self.assertFalse(self.step())
        placement=self.player.placement
        self.assertFalse(placement.advance(self.s))
        factory['sites'].append(remote)
        expected=[dict(op='place',units=[],product='YARIREFN',cell=remote)]
        self.assertEqual(placement.advance(self.s),expected)
        placement.observe(self.s,[dict(kind='place_result',product='YARIREFN',cell=remote)])
        self.assertFalse(self.step())
        self.assertEqual(placement.advance(self.s),expected)

    def test_reject_unexplored_disconnected_impassable_or_poor_patches(self):
        for column,value in ((4,0),(5,1),(6,1),(8,0),(10,8),(10,0),(10,65535)):
            self.s=scenario()
            for r in self.s['survey']['terrain'][-2:]:
                r[column]=value
            self.assertFalse(self.offered(),(column,value))
        self.s=scenario()
        self.s['survey']['explored'].pop()
        self.assertFalse(self.offered())
        self.s=scenario()
        self.s['frame']+=250
        self.assertFalse(self.offered())

    def test_no_mcv_race_low_reserve_or_credit_overdraw(self):
        for changes in [dict(_player_reserve=1),dict(money=3000),
                        dict(commitments=[dict(balance=9000,tail=[['MARA',7000]])]),
                        dict(factories={'Vehicle':dict(type='PCV',queued=1)})]:
            self.s=dict(scenario(),**changes)
            self.assertFalse(self.offered(),changes)
        self.s=scenario()
        self.s['objects'].append(mcv(77,HOME))
        self.assertFalse(self.offered())
        self.s['objects']=self.s['objects'][:10]
        self.assertFalse(self.offered())

    def test_player_priority_receives_car_and_prevents_automatic_restart(self):
        self.request_car()
        self.s['objects'].append(mcv(72,HOME))
        self.assertTrue(self.step())
        self.priority.req=object()
        self.assertFalse(self.step())
        self.assertFalse(self.task.reserved)
        self.assertIsNone(self.task.job)
        self.priority.req=None
        self.assertFalse(self.step())
        self.assertIsNone(self.task.job)

    def test_enemy_at_proposed_site_or_on_departure_cancels(self):
        self.s['objects'].append(obj(82,'HTNK',1,(148,99),side=2))
        self.assertFalse(self.offered())
        self.s['objects'].pop()
        self.request_car()
        self.s['objects'].append(mcv(83,HOME))
        self.assertEqual(self.step()[0]['op'],'move')
        self.s['objects'].append(obj(84,'HTNK',1,(140,98),side=2))
        self.assertEqual(self.step(),[dict(op='move',units=[83],cell=HOME)])
        self.assertFalse(self.task.reserved)
        self.assertIsNone(self.task.job)

    def test_line_reservations_and_refusal_never_bypass_prior_orders(self):
        self.choose()
        self.priority.locked={'Vehicle'}
        self.assertFalse(self.step())
        self.priority.locked.clear()
        self.assertFalse(self.step(limit=0))
        self.assertFalse(self.step(orders=[dict(op='queue',product='SCAV',units=[])]))
        self.s['money']=1000
        self.assertFalse(self.step())
        self.s['money']=18000
        batch=self.step()
        self.assertEqual(batch[0]['product'],'PCV')
        self.task.receipt(batch,dict(statuses=['Refused']),self.s['frame'])
        self.assertFalse(self.step(dt=64))
        self.assertEqual(self.step(dt=64),batch)
