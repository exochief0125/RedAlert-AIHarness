"""Independent allied-seat detachment. No engine process or server."""
from unittest import TestCase
from production import BotPlayer
from player_priority import Priority
from support_tasks import SupportTasks
from special_team import SpecialTeam, neutral_sites
from test_force_plan import seat,wave
from test_strike_wave import GRID,HOME,GOAL,obj
from upgrade_slots import mo_rules


class DetachmentTests(TestCase):
    def setUp(self):
        self.s=seat()
        self.s['objects'].append(obj(3,'YABRCK',3,HOME))
        self.s['objects'].extend(obj(20+i,'INIT') for i in range(35))
        self.t=SpecialTeam(GRID)
        self.p=Priority(GRID)
        self.b=BotPlayer()
        self.support=SupportTasks(GRID)

    def tick(self,protected=(),orders=(),limit=6,hold=False,report=None):
        self.s['frame']+=16
        self.s['_doctrine']={'special':report} if report else {}
        self.p.publish(self.s)
        self.support.observe(self.s,self.p)
        self.t.observe(self.s)
        return self.t.advance(self.s,self.p,self.b,self.support,set(protected),orders,limit,hold=hold)

    def site(self,t='CASLAB',engineer=True):
        goal=obj(8,t,3,(123,90),side=3)
        self.s['objects'].append(goal)
        if engineer:
            self.s['objects'].append(obj(7,'YENGINEER'))
        return goal

    def test_neutral_lab_escort_first_capture_only_after_approach(self):
        site=self.site()
        ids=[7,20,21]
        first=self.tick()
        self.assertEqual(first[0]['units'],ids)
        self.assertEqual(first[0]['op'],'move')
        self.assertEqual(self.t.reserved,set(ids))
        self.assertEqual(self.t.targets,{8})
        self.assertEqual(self.tick(),[])
        for u in self.s['objects']:
            if u['id'] in ids:
                u['cell']=first[0]['cell']
        capture=self.tick()
        self.assertEqual(capture,[dict(op='capture',target=8,units=[7])])
        self.t.receipt(capture,{'statuses':['Ok']},self.s['frame'])
        self.assertNotIn('最近结果',self.t.summary())
        self.s['objects'].pop()
        site['side']=0
        self.assertEqual(self.tick(),[dict(op='move',units=[20,21],cell=HOME)])
        self.assertFalse(self.t.reserved)
        self.assertIn('已确认占领',self.t.summary()['最近结果'])

    def test_site_rules_and_oil_do_not_double_book(self):
        self.assertTrue({'CAEXPS','CAOILD','CASLAB'}<=neutral_sites())
        self.assertNotIn('CAWASH07',neutral_sites())
        self.site('CAOILD')
        first=self.tick()
        self.assertEqual(self.t.targets,{8})
        self.assertFalse(self.support.oil.advance(self.s,protected=self.t.reserved|self.t.targets,
                                                  orders=first))
        self.setUp()
        self.site('CAOILD')
        self.support.oil.advance(self.s)
        self.assertFalse(self.tick())
        self.assertFalse(self.t.targets)

    def test_new_engineer_delivered_and_advance_same_snapshot(self):
        self.site(engineer=False)
        batch=self.tick()
        self.assertEqual(batch,[dict(op='queue',units=[],product='YENGINEER')])
        self.t.receipt(batch,dict(statuses=['Ok']),self.s['frame'])
        self.assertEqual(self.tick(),[])
        self.s['objects'].append(obj(7,'YENGINEER'))
        self.assertEqual(self.tick()[0]['units'],[7,20,21])

    def test_concurrent_column_over_one_hundred_does_not_reuse_escorts(self):
        from strike_wave import StrikeWave
        self.s=seat()
        wave(self.s,154)
        self.site('CAEXPS')
        orders=self.tick()
        self.assertEqual(orders[0]['op'],'move')
        col=StrikeWave(GRID)
        main=col.advance(self.s,self.p.book,self.t.targets|self.t.reserved)
        self.assertTrue(main)
        self.assertEqual(len(self.t.reserved),3)
        self.assertGreaterEqual(len(col.members),100)
        self.assertFalse(col.members & self.t.reserved)

    def test_affordability_and_known_tail_before_booking_a_single_engineer(self):
        self.site('CACOMN',engineer=False)
        self.s['money']=4087
        self.s['factories']['Infantry']=dict(type='INIT',queued=3)
        self.assertFalse(self.tick())
        self.s['frame']+=32
        self.s['commitments']=[dict(head='INIT',balance=138,tail=[['INIT',150],['INIT',150]]),
                               dict(head='YARAIL',balance=870),dict(head='LTNK',balance=440,
                               tail=[['LTNK',700],['YMIN',1400]])]
        self.assertFalse(self.tick())
        self.s['frame']+=32
        self.s['money']=6000
        self.assertEqual(self.tick(),[dict(op='queue',units=[],product='YENGINEER')])

    def test_no_capture_after_preemption_or_lost_escort(self):
        self.site()
        self.assertTrue(self.tick())
        self.p.reserved.add(7)
        retreat=self.tick()
        self.assertNotIn(7,retreat[0]['units'])
        self.assertFalse(self.t.reserved)
        self.setUp()
        self.site()
        self.assertTrue(self.tick())
        self.s['objects']=[u for u in self.s['objects'] if u['id'] not in (20,21)]
        self.assertEqual(self.tick(),[dict(op='move',units=[7],cell=HOME)])
        self.assertFalse(self.t.reserved)

    def test_stop_unsafe_or_ally_claimed_and_never_target_shared(self):
        for change in (dict(shared=True),dict(side=1),dict(side=2),dict(hp=0)):
            self.setUp()
            self.site().update(change)
            self.assertFalse(self.tick())
        self.setUp()
        self.site()
        self.s['objects'].append(obj(80,'ENGINEER',0,(122,90),side=1))
        self.assertFalse(self.tick())
        self.setUp()
        self.site()
        self.assertTrue(self.tick())
        self.s['objects'].append(obj(80,'HTNK',1,(114,90),side=2))
        self.assertEqual(self.tick(),[dict(op='move',units=[7,20,21],cell=HOME)])
        self.assertFalse(self.t.targets)

    def test_isolated_building_uses_ghost_secondary_attack_not_classic_plant(self):
        rules=mo_rules()
        self.assertNotEqual(rules['ghost'].get('c4'),'yes')
        secondary=rules['ghost']['secondary']
        self.assertEqual(rules[rules[secondary]['warhead']]['ivanbomb'],'yes')
        self.s['objects']+=[obj(6,'GHOST'),obj(7,'GHOST'),obj(8,'NAWEAP',3,GOAL,side=2)]
        self.assertEqual(self.tick(),[dict(op='attack',units=[6,7],target=8)])
        self.s['objects'].append(obj(9,'TESLA',3,(156,90),side=2))
        self.assertEqual(self.tick()[0]['op'],'move')
        self.assertFalse(self.t.reserved)

    def test_opportunity_to_train_one_seal_batch_only_when_directed(self):
        self.s['buildable'].append(dict(type='GHOST',kind=0,lane='Infantry',cost=600))
        self.s['objects'].append(obj(8,'NAWEAP',3,GOAL,side=2))
        self.assertFalse(self.tick())
        self.assertFalse(self.tick(report='特袭',limit=4))
        self.s['frame']+=48
        batch=self.tick(report='特袭')
        self.assertEqual(batch,[dict(op='queue',units=[],product='GHOST')]*5)
        self.assertFalse(self.tick(report='特袭'))
        self.s['objects'].append(obj(7,'GHOST'))
        self.assertEqual(self.tick(report='特袭'),[dict(op='attack',target=8,units=[7])])

    def test_isolated_infantry_player_control_and_lost_contact(self):
        self.s['objects']+=[obj(6,'GHOST'),obj(7,'GHOST'),obj(8,'E2',0,(115,90),side=2)]
        self.assertEqual(self.tick(protected={6}),[dict(op='attack',units=[7],target=8)])
        self.s['objects'][-1]['shared']=True
        self.assertEqual(self.tick(),[dict(op='move',units=[7],cell=HOME)])
        self.assertFalse(self.t.reserved)
        self.setUp()
        self.site()
        self.assertFalse(self.tick(hold=True))
        self.assertFalse(self.tick(report='留守'))
        self.assertFalse(self.tick(limit=0))

    def truck(self):
        self.s['objects']+=[obj(7,'DTRUCK',1,(146,90),iron_curtain_frames=0),
                            obj(8,'NAWEAP',3,GOAL,side=2)]
        self.s['superweapons']=[dict(type='IronCurtainSpecial',ready=1)]
        points=[[x,90] for x in range(102,159,4)]
        self.s['survey']=dict(stride=4,explored=points,
                              terrain=[p+[0,4,0,0,0,1,1,0,1] for p in points])
        return self.s['objects'][-2]

    def test_staging_uses_short_revealed_legs_no_curtain_at_home(self):
        truck=self.truck()
        truck['cell']=[106,90]
        for step in range(6):
            batch=self.tick(report='铁幕车')
            self.assertEqual(self.t.reserved,{7})
            self.assertEqual(len(batch),1)
            order=batch[0]
            if order['op']=='superweapon':
                self.assertEqual(order['cell'],truck['cell'])
                self.assertGreaterEqual(truck['cell'][0],140)
                break
            self.assertEqual(order['op'],'move')
            self.assertIn(order['cell'],self.s['survey']['explored'])
            self.assertLessEqual(order['cell'][0]-truck['cell'][0],12)
            truck['cell']=order['cell']
        else:
            self.fail('expected Iron Curtain only after reaching an isolated staging point')

    def test_no_truck_on_unknown_zone_change_cliff_or_busy_route(self):
        for column,value in [(3,9),(5,1),(6,1),(8,0),(10,3)]:
            self.setUp()
            truck=self.truck()
            truck['cell']=[106,90]
            self.s['survey']['terrain'][5][column]=value
            self.assertFalse(self.tick(report='铁幕车'))
        self.setUp()
        truck=self.truck()
        truck['cell']=[106,90]
        self.s['survey']['explored'].pop(5)
        self.assertFalse(self.tick(report='铁幕车'))
        self.setUp()
        truck=self.truck()
        self.assertFalse(self.tick(report='铁幕车',protected={7}))

    def test_iron_requires_opt_in_ack_and_observed_actual_effect(self):
        truck=self.truck()
        self.assertFalse(self.tick())
        self.s['frame']+=40
        cast=self.tick(report='铁幕车')
        self.assertEqual(cast,[dict(op='superweapon',units=[],cell=[146,90],product='IronCurtainSpecial')])
        self.t.receipt(cast,dict(statuses=['Ok']),self.s['frame'])
        self.s['superweapons'][0]['ready']=0
        self.assertFalse(self.tick(report='铁幕车'))
        truck['iron_curtain_frames']=300
        self.assertEqual(self.tick(report='铁幕车'),[dict(op='attack',units=[7],target=8)])
        truck['iron_curtain_frames']=0
        self.assertEqual(self.tick(report='铁幕车'),[dict(op='stop',units=[7])])

    def test_no_explicit_iron_fields_allied_presence_or_refused_cast(self):
        del self.truck()['iron_curtain_frames']
        self.assertFalse(self.tick(report='铁幕车'))
        for cell in ((145,90),(161,90)):
            self.setUp()
            self.truck()
            self.s['objects'].append(obj(9,'E1',0,cell,side=1))
            self.assertFalse(self.tick(report='铁幕车'))
        self.setUp()
        truck=self.truck()
        cast=self.tick(report='铁幕车')
        self.t.receipt(cast,dict(statuses=['Invalid']),self.s['frame'])
        truck['iron_curtain_frames']=400
        self.assertFalse(self.tick(report='铁幕车'))
        self.assertFalse(self.t.reserved)

    def test_iron_expiry_or_short_lifetime_never_grants_attack(self):
        for remaining in [0,2]:
            self.setUp()
            truck=self.truck()
            cast=self.tick(report='铁幕车')
            self.t.receipt(cast,dict(statuses=['Ok']),self.s['frame'])
            truck['iron_curtain_frames']=remaining
            for _ in range(4):
                self.assertFalse(self.tick(report='铁幕车'))
            self.assertFalse(self.t.reserved)

    def test_unrelated_order_does_not_abandon_a_moving_truck(self):
        truck=self.truck()
        cast=self.tick(report='铁幕车')
        self.t.receipt(cast,dict(statuses=['Ok']),self.s['frame'])
        truck['iron_curtain_frames']=400
        self.assertEqual(self.tick(report='铁幕车')[0]['op'],'attack')
        self.p.req=object()
        self.assertFalse(self.tick(limit=0))
        self.assertIn(truck['id'],self.t.reserved)
        self.assertEqual(self.tick(),[dict(op='stop',units=[truck['id']])])
        self.assertFalse(self.t.reserved)
