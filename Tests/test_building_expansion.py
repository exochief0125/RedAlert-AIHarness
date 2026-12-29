"""Offline checks for repeated construction on the local AI seat."""
import unittest
from bot_rules import Options, OutcomeTracker
from production import BotPlayer, Capacity


def seat(t, lane='Building'):
    return dict(session='test', frame=100, seat='ally', house=1,
                bot=dict(active=True, slot=2, domains=15, human_house=0),
                objects=[dict(id=i, side=0, kind=3, type=t, hp=500, cell=[90+i,100])
                         for i in (1,2)],
                buildable=[dict(type=t, kind=3, cost=2000, lane=lane)],
                factories={}, money=20000, power=[200,30], ack=None)


class ExpansionTests(unittest.TestCase):
    def test_multiple_existing_buildings_do_not_block_new_order_or_placement(self):
        for t in ('GAWEAP','YAWEAP','NAWEAP','FAWEAP','YABRCK','GAAIRC',
                  'GAYARD','YATECH','GAPILL'):
            with self.subTest(t=t):
                lane='Defense' if t=='GAPILL' else 'Building'
                s=seat(t,lane)
                bot=BotPlayer()
                prompt=Options(s).prompt()['可新建建筑及价格']
                self.assertIn(t,prompt['防御' if lane=='Defense' else '建筑'])
                order=dict(op='queue',product=t,direction='右')
                sent,errors,_=bot.compile(s,s,[order,order])
                self.assertEqual(sent,[dict(op='queue',product=t,units=[])])
                self.assertTrue(errors)
                bot.submitted()
                s['factories'][lane]=dict(type=t,ready=0,sites=[])
                self.assertNotIn(t,Options(s).available)
                s['factories'][lane].update(ready=1,sites=[[100,100]])
                self.assertIn(t,Options(s).place)
                self.assertNotIn(t,Options(s).available)
                self.assertEqual(bot.advance(s),[dict(op='place',product=t,cell=[100,100],units=[])])

    def test_reservations_and_engine_catalog_still_control_queue(self):
        s=seat('YAWEAP')
        for change in (dict(buildable=[]),dict(reserved_buildings=['YAWEAP']),
                       dict(factories={'Building':dict(type='YAPOWR',ready=0)})):
            orders,errors,_=BotPlayer().compile(s,dict(s,**change),[dict(op='queue',product='YAWEAP')])
            self.assertFalse(orders)
            self.assertTrue(errors)

    def test_existing_copy_cannot_confirm_new_placement(self):
        s=seat('YAWEAP')
        tracker=OutcomeTracker()
        tracker.issued(s,1,[dict(op='place',product='YAWEAP',units=[],cell=[93,100])])
        s['frame']+=8
        self.assertEqual(tracker.observe(s),[])
        self.assertIn('YAWEAP',s['reserved_buildings'])
        s['objects'].append(dict(s['objects'][0],id=3,cell=[93,100]))
        self.assertTrue(tracker.observe(s)[0]['completed'])
        self.assertIn('YAWEAP',Options(s).available)

    def test_deploy_checks_current_site_instead_of_owned_count(self):
        s=seat('DEPLOYED')
        cap=dict(into='DEPLOYED',allowed=True,site_ok=True)
        s['objects'].append(dict(id=3,side=0,type='TRUCK',kind=1,hp=100,
                                 cell=[90,93],deployment=cap))
        self.assertIn(3,Options(s).deploy)
        cap.update(allowed=False,site_ok=False)
        self.assertNotIn(3,Options(s).deploy)

    def test_tech_reminder_distinguishes_expansion_from_unlock(self):
        s=seat('YATECH')
        packet=dict(帧=100,资金=20000,电力产耗=s['power'],工厂和可放位置={},
                    当前操作=Options(s).prompt(),我方数量={'YATECH':2})
        self.assertNotIn('可攀科技及预留价格',Capacity().describe(packet))
        packet['我方数量']={}
        self.assertIn('YATECH',Capacity().describe(packet)['可攀科技及预留价格'])


if __name__=='__main__':
    unittest.main()
