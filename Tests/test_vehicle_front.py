"""Actual branch unit rules and synthetic tactical states. No engine or network."""
import unittest

from force_plan import ForcePlan, hull
from production import BotPlayer
from test_force_plan import china, order
from test_strike_wave import HOME, GOAL, obj
from unit_roles import profile


class VehicleFrontTests(unittest.TestCase):
    def setUp(self):
        self.p=ForcePlan()
        self.player=BotPlayer()
        self.s=china()
        self.s['objects']+=[obj(201+i,'HTNK',1,GOAL,side=2) for i in range(12)]

    def supply(self,**kw):
        self.s['frame']+=120
        self.p.observe(self.s)
        orders=self.p.reinforce(self.s,self.player,**dict({'blocked':{'Infantry'}},**kw))
        return [a['product'] for a in orders]

    def test_weapons_are_not_tank_bodies(self):
        self.assertFalse(any(map(hull,['FLAKT','SHK','DRON','TRIKE','HOWI','V3','CNTR','TELE',
                                      'ZEP','FOX','YMIN','SENT','HTK','SREF','ETNK_MISSING'])))
        self.assertTrue(all(map(hull,['APOC','HTNK','EMPR','QTNK','MARA','LTNK','CYCL','ETNK'])))

    def test_all_four_factions_replace_a_screen_before_slow_specialists(self):
        for tank,codes in [('CTNK','CTNK EMPR CNTR DRON'),('QTNK','QTNK SCAV TRIKE PLAG'),
                           ('ETNK','ETNK ABRM BASS'),('CYCL','CYCL DEVO TARCHIA')]:
            with self.subTest(tank=tank):
                self.s['buildable']=[dict(type=t,kind=1,lane='Vehicle',cost=profile(t).cost)
                                     for t in codes.split()]
                self.assertEqual(self.supply(),[tank]*5)

    def test_actual_prices_and_rollover_back_to_artillery(self):
        self.assertEqual(self.supply(),['CTNK']*5)
        self.assertFalse(self.p.steer(self.s,self.player,[order('CNTR')]))
        self.s['objects']+=[obj(400+i,'CTNK',1,HOME) for i in range(6)]
        self.assertEqual(self.supply(),['CNTR'])
        self.s['objects']=[u for u in self.s['objects'] if u['type']!='CTNK']
        next(t for t in self.s['buildable'] if t['type']=='EMPR')['cost']=760
        self.assertEqual(self.supply(),['EMPR']*5)

    def test_real_vehicle_queue_or_distant_damaged_bodies_are_counted_once(self):
        self.s['objects']+=[obj(i+300,'CTNK',1,GOAL) for i in range(10)]
        self.s['objects']+=[obj(i+400,'CTNK',1,HOME,hp=20) for i in range(10)]
        self.s['factories']['Vehicle']=dict(type='CTNK',queued=3,progress=52)
        self.s['commitments']=[dict(head='CTNK',balance=420,tail=[['CTNK',900],['DRON',500]])]
        self.assertEqual(self.supply(),[])
        self.assertEqual(self.p.reserve['hulls'],0)
        self.assertEqual(self.p.army['hulls'],2)
        self.assertEqual(self.p.report({})['装甲前排_可用在产目标'][:2],[0,2])

    def test_priority_is_bounded_and_acks_are_per_batch(self):
        batch=[dict(op='queue',product='CTNK',units=[]) for _ in range(5)]
        self.assertEqual(self.supply(),['CTNK']*5)
        self.p.receipt(batch,dict(statuses=['Refused']*5))
        self.assertEqual(self.p.screen_lots,0)
        for i in (1,2):
            self.assertEqual(self.supply(),['CTNK']*5)
            self.p.receipt(batch,dict(statuses=['Ok']*4+['Refused']))
            self.assertEqual(self.p.screen_lots,i)
        self.assertEqual(self.supply(),['CNTR'])

    def test_locks_player_task_budgets_aa_and_assembly_intent(self):
        self.assertFalse(self.supply(blocked={'Infantry','Vehicle'}))
        self.assertFalse(self.supply(orders=[order('CTNK')]))
        self.assertFalse(self.supply(orders=[dict(op='stop')]*28))
        self.s['_player_active']=True
        self.assertNotIn('CTNK',self.supply())
        self.assertEqual(self.p.steer(self.s,self.player,[order('CNTR')]),[order('CNTR',1)])
        self.s.pop('_player_active')
        self.s['_restore_mcv']='SMCV'
        self.assertFalse(self.supply())
        self.s.pop('_restore_mcv')
        self.s['money']=1000
        self.assertFalse(self.supply())
        self.s['money']=65000
        self.s['objects']=[u for u in self.s['objects'] if u['type']!='FLAKT']
        self.s['objects']+=[obj(i+500,'ZEP',1,GOAL,side=2) for i in range(8)]
        batch=self.supply()
        self.assertEqual(len(batch),5)
        self.assertTrue(set(batch)<={'SENT','HTK'})

    def test_no_forced_tank_when_all_known_pressure_has_expired(self):
        self.assertEqual(self.supply(),['CTNK']*5)
        self.s['objects']=[u for u in self.s['objects'] if u['side']==0]
        self.s['frame']+=1250
        self.assertEqual(self.supply(),['CNTR'])
        self.assertEqual(self.p.screen_goal,0)
