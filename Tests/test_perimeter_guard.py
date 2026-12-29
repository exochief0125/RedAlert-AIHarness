"""Exercise perimeter decisions, real rule costs and the normal auto-placement path."""
import unittest
from copy import deepcopy

from perimeter_guard import PerimeterGuard
from production import BotPlayer
from upgrade_slots import mo_rules


def unit(t,p=(100,100),kind=3,side=0,**kw):
    return dict(type=t,kind=kind,side=side,hp=500,cell=list(p),**kw)


def state(*offers,yard='GACNST'):
    rules=mo_rules()
    return dict(frame=100,session='test',house=0,seat='ally',money=100000,power=[800,80],
                bot=dict(active=True,domains=15,slot=2,human_house=1),
                factories={},objects=[unit(yard,id=1)],
                buildable=[dict(type=t,kind=3,lane='Defense',cost=int(rules[t.lower()]['cost']))
                           for t in offers])


class PerimeterTests(unittest.TestCase):
    def setUp(self):
        self.ai=PerimeterGuard()
        self.p=BotPlayer()

    def request(self,s,t,orders=()):
        result=self.ai.advance(s,self.p,(),orders)
        self.assertEqual(result,[dict(op='queue',product=t,units=[])])
        self.assertEqual(self.p.placement.plans['Defense'][0],t)
        return result

    def test_open_all_four_yards_with_their_available_guns(self):
        for yard,gun,aa in [('GACNST','GAPILL','NASAM'),('NACNST','NALASR','NAFLAK'),
                            ('YACNST','YAGGUN','YAGGUN'),('FACNST','FASONI','FAGUAR')]:
            with self.subTest(yard=yard):
                self.setUp()
                self.request(state(gun,aa,yard=yard),gun)

    def test_upriver_early_defense_then_mass_on_exposed_right(self):
        s=state('GAPILL','NASAM')
        s.update(frame=2792,power=[60,10],money=99500)
        s['objects']=[unit('GACNST',(45,137)),unit('GAPILE',(48,134))]
        self.request(s,'GAPILL')
        s.update(frame=6496,power=[60,50])
        s['objects']+=[unit('GAREFN',(48,141)),unit('GAPILL',(40,132))]
        s['objects']+=[unit('INIT',(53,129),0,2) for _ in range(23)]
        s['objects'].append(unit('YTNK',(52,133),1,2))
        self.p.placement.observe(s)
        self.ai.advance(s,self.p)
        s['frame']+=160
        self.request(s,'GAPILL')
        self.assertEqual(self.p.placement.plans['Defense'][1],'右')

    def test_match_role_then_add_long_range_against_a_column(self):
        for kind,t,gun in [(0,'INIT','GAPILL'),(1,'YTNK','GAGUN'),(2,'ORCA','NASAM'),(1,'ZEP','NASAM')]:
            with self.subTest(t=t):
                self.setUp()
                s=state('GAGUN','GTGCAN','GAPILL','NASAM')
                s['objects'].append(unit(t,(91,109),kind,2))
                self.request(s,gun)
                self.assertEqual(self.p.placement.plans['Defense'][1],'左')
        self.setUp()
        s=state('GAGUN','GTGCAN','GAPILL')
        s['objects'].append(unit('GAGUN',(93,106)))
        s['objects']+=[unit('YTNK',(110,90),1,2) for _ in range(6)]
        self.request(s,'GTGCAN')

    def test_guard_uses_real_placement_and_waits_for_readback(self):
        s=state('GAPILL')
        s['objects']+=[unit('GAPILE',(104,94),id=2),unit('INIT',(109,91),0,2,id=9)]
        s['power']=[50,55]
        batch=self.request(s,'GAPILL')
        ack={'statuses':['Ok']}
        self.p.acknowledge(batch,ack)
        self.ai.receipt(batch,ack,s['frame'])
        s['frame']+=16
        self.assertFalse(self.ai.advance(s,self.p))
        s['factories']['Defense']=dict(type='GAPILL',ready=False)
        self.assertFalse(self.ai.advance(s,self.p))
        s['frame']+=220
        s['factories']['Defense'].update(ready=True,sites=[[105,96],[108,94],[155,155]])
        self.assertEqual(self.p.advance(s),[dict(op='place',product='GAPILL',units=[],cell=[108,94])])
        self.assertFalse(self.ai.advance(s,self.p))

    def test_never_displace_an_existing_order_or_use_the_main_lane(self):
        s=state('GAPILL')
        for blocked in ({'Defense'},{'Infantry'}):
            self.assertFalse(self.ai.advance(s,self.p,blocked))
        for extra in (dict(_player_reserve=1),dict(_player_active=True),dict(locked=True),dict(defeated=True),
                      dict(reserved_buildings=['NASAM']),dict(factories={'Defense':dict(type='GAWALL')})):
            self.assertFalse(self.ai.advance(dict(s,**extra),self.p))
        for orders in ([dict(op='queue',product='GAPILL')],[dict(op='move')]*28):
            self.assertFalse(self.ai.advance(s,self.p,(),orders))
        s['buildable'][0]['lane']='Building'
        self.assertFalse(self.ai.advance(s,self.p))
        s['buildable'][0]['lane']='Defense'
        self.p.placement.plans['Defense']=('NASAM','左')
        self.assertFalse(self.ai.advance(s,self.p))
        self.assertEqual(self.p.placement.plans['Defense'],('NASAM','左'))

    def test_budget_preserves_expansion_and_production(self):
        s=state('GAPILL')
        s['money']=10000
        self.assertFalse(self.ai.advance(dict(s,money=5000),self.p))
        self.assertFalse(self.ai.advance(dict(s,_outpost_reserve=3000),self.p))
        self.assertFalse(self.ai.advance(dict(s,commitments=[dict(balance=1500,tail=[['MTNK',900]])]),self.p))
        self.p.tail={'Vehicle':[('MTNK',6)]}
        self.assertFalse(self.ai.advance(s,self.p))
        self.p.tail={}
        orders=[dict(op='queue',product='MTNK',units=[]) for _ in range(5)]
        self.assertFalse(self.ai.advance(s,self.p,(),orders))
        s['money']=100000
        before=deepcopy(orders)
        self.request(s,'GAPILL',orders)
        self.assertEqual(orders,before)

    def test_reserve_power_for_main_building_and_ignore_unfinished_generators(self):
        s=state('YAGGUN',yard='YACNST')
        s['power']=[100,30]
        for t in ('YARIREFN','YATECH'):
            self.assertFalse(self.ai.advance(dict(s,factories={'Building':dict(type=t)}),self.p))
        self.assertFalse(self.ai.advance(s,self.p,(),[dict(op='queue',product='YARIREFN')]))
        s['power']=[60,50]
        s['factories']['Building']=dict(type='YAPOWR')
        self.assertFalse(self.ai.advance(s,self.p))
        s['power']=[150,50]
        self.request(s,'YAGGUN')

    def test_no_spam_after_a_refusal_or_observation_gap(self):
        s=state('GAPILL')
        previous=[dict(op='move',units=[3],cell=[5,7])]
        orders=previous+self.request(s,'GAPILL',previous)
        ack=dict(statuses=['Ok','Refused'])
        self.p.acknowledge(orders,ack)
        self.ai.receipt(orders,ack,s['frame'])
        s['frame']+=120
        self.assertFalse(self.ai.advance(s,self.p))
        s['frame']+=125
        self.request(s,'GAPILL')
        s.update(session='next',frame=3)
        self.request(s,'GAPILL')

    def test_no_empty_spending_on_decoys_or_saturated_approaches(self):
        self.assertFalse(self.ai.advance(state('NAMORT','GAPOST'),self.p))
        s=state('GAPILL','NASAM')
        s['objects']+=[unit('GAPILL',p) for p in [(95,105),(105,95),(105,105)]]
        s['objects']+=[unit('NASAM',(98,100)),unit('INIT',(105,95),0,2,shared=True),
                       unit('ORCA',(155,100),2,2)]
        self.assertFalse(self.ai.advance(s,self.p))
        s['objects'].extend(unit('INIT',(95,95),0,2) for _ in range(12))
        self.request(s,'GAPILL')

    def test_remote_battery_does_not_hide_a_threat_to_the_second_yard(self):
        s=state('GAPILL','NASAM')
        s['objects'].extend(unit('GAPILL',(100+i,95),id=i+2) for i in range(9))
        s['objects']+=[unit('GACNST',(150,150),id=11),unit('INIT',(156,144),0,2,id=12)]
        self.request(s,'GAPILL')
        s['factories']['Defense']=dict(type='GAPILL',ready=True,
                                      sites=[[107,93],[154,146],[235,153]])
        self.assertEqual(self.p.advance(s)[0]['cell'],[154,146])

    def test_higher_firepower_needs_a_real_target_and_sufficient_power(self):
        for yard,basic,heavy in [('GACNST','GAGUN','GTGCAN'),('NACNST','TESLA','NAHAMM'),
                                 ('YACNST','YARAIL','YAHADE'),('FACNST','FARAIL','FACOMP')]:
            with self.subTest(yard=yard):
                self.setUp()
                s=state(basic,heavy,yard=yard)
                s['objects'].extend(unit(basic,(92+i,106)) for i in range(3))
                self.assertFalse(self.ai.advance(s,self.p))
                s['objects'].extend(unit('YTNK',(110,90),1,2) for _ in range(10))
                s['power']=[125,100]
                if basic=='GAGUN':  # Unpowered anti-tank gun remains usable.
                    self.request(s,basic)
                    self.setUp()
                else:
                    self.assertFalse(self.ai.advance(s,self.p))
                s['power']=[350,100]
                self.request(s,heavy)


if __name__=='__main__':
    unittest.main()
