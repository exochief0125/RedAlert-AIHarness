"""Offline MCV priority route with the real VERA grid and outcome tracker."""
import unittest

from base_route import BaseRoute
from battle_map import Grid
from bot_rules import OutcomeTracker
from placement import anchor, reference
from production import BotPlayer


GRID = Grid(124,3,6,118,108)
TARGET = [25,75]
GOAL = GRID.raw(TARGET)


def mcv(uid, cell, side=0):
    cap = dict(into='YACNST',yard=True,allowed=True,site_ok=True,sites=[])
    return dict(id=uid,side=side,kind=1,type='PCV',hp=300,cell=cell,deployment=cap)


def yard(uid,cell):
    return dict(id=uid,side=0,kind=3,type='YACNST',hp=500,cell=cell,yard=True)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.route = BaseRoute(TARGET)
        self.car = mcv(3,GRID.raw([45,50]))
        self.s = dict(session='a',house=1,seat='ally',frame=100,buildable=[],factories={},
                      bot=dict(slot=2,active=True,human_house=0,domains=15),objects=[
                          mcv(1,GOAL,side=1),mcv(2,GRID.raw([80,10])),self.car,
                          yard(4,[GOAL[0]+18,GOAL[1]])])

    def advance(self, delta=8, issue=True):
        self.s['frame']+=delta
        return self.route.advance(self.s,GRID,issue=issue)

    def test_target_native_coordinates_then_deploy_and_confirm_new_yard(self):
        tracker = OutcomeTracker()
        self.assertEqual(self.advance(issue=False),[])
        self.assertEqual(self.route.uid,3)
        orders = self.advance()
        self.assertEqual(orders,[dict(op='move',units=[3],cell=GOAL)])
        tracker.issued(self.s,1,orders)
        self.car.update(moving=True,destination=GOAL)
        self.assertEqual(self.advance(),[])
        self.car['cell'] = GOAL
        self.assertEqual(self.advance(),[])
        self.car.update(moving=False,destination=None)
        tracker.observe(self.s)
        self.assertEqual(self.advance(issue=False),[])
        orders = self.advance()
        self.assertEqual(orders,[dict(op='deploy',units=[3])])
        tracker.issued(self.s,2,orders)
        self.s['ack'] = dict(seq=2,statuses=['Ok'])
        tracker.observe(self.s)
        self.assertEqual(self.advance(),[])
        self.s['objects'].remove(self.car)
        self.assertEqual(self.advance(160),[])
        self.assertFalse(self.route.done or self.route.failed)
        new = yard(5,[GOAL[0]-1,GOAL[1]-1])
        new.update(constructing=True,hp=0)
        self.s['objects'].append(new)
        self.assertEqual(self.advance(180),[])
        self.assertFalse(self.route.done or self.route.failed)
        self.assertIsNone(self.route.yard_id)
        new.update(constructing=False,hp=1500)
        self.assertEqual(self.advance(issue=False),[])
        self.assertTrue(self.route.done)
        self.assertEqual(self.route.yard_id,5)
        self.s['growth_yard'] = self.route.yard_id
        self.assertEqual(anchor(self.s),new['cell'])

    def test_existing_or_remote_yards_do_not_count_as_success(self):
        self.car['cell'] = GOAL
        self.s['objects'].append(yard(10,GOAL))
        self.assertEqual(self.advance()[0]['op'],'deploy')
        self.s['objects'].remove(self.car)
        self.s['objects'].extend([yard(11,[GOAL[0]+18,GOAL[1]]),dict(yard(12,GOAL),side=1)])
        self.assertEqual(self.advance(300),[])
        self.assertTrue(self.route.failed)
        self.assertFalse(self.route.done)

    def test_preview_only_near_goal_and_deploy_rechecked(self):
        self.car['deployment'].update(allowed=False,site_ok=False,sites=[[90,90]])
        self.assertEqual(self.advance()[0]['cell'],GOAL)
        self.car['cell'] = GOAL
        alt = [GOAL[0]+2,GOAL[1]]
        self.car['deployment']['sites'] = [[GOAL[0]+5,GOAL[1]],alt]
        self.assertEqual(self.advance(),[dict(op='move',units=[3],cell=alt)])
        self.car['cell'] = alt
        self.car['deployment'].update(allowed=False,site_ok=True)
        self.assertEqual(self.advance(),[])
        self.car['deployment']['allowed'] = True
        self.assertEqual(self.advance(),[dict(op='deploy',units=[3])])
        self.s['deploy_stalled'] = [3]
        order = self.advance()[0]
        self.assertEqual(order['op'],'move')
        self.assertNotEqual(order['cell'],alt)

    def test_no_movement_or_rejection_changes_destination(self):
        self.assertEqual(self.advance()[0]['cell'],GOAL)
        self.car.update(moving=True,destination=GOAL)
        self.assertEqual(self.advance(120),[])
        order = self.advance(24)[0]
        self.assertEqual(order['op'],'move')
        self.assertNotEqual(order['cell'],GOAL)
        self.assertEqual(self.advance(),[])

    def test_obstructed_target_prefers_passable_survey_point(self):
        alt = [GOAL[0]+3,GOAL[1]]
        self.s['survey'] = dict(terrain=[[*GOAL,0,0,0,0,1,0,0],[*alt,0,0,0,0,0,1,1]])
        self.assertEqual(self.advance()[0]['cell'],alt)

    def test_never_control_allied_decoy_or_transferred_vehicle(self):
        self.s['objects'] = [mcv(1,GOAL,1),dict(mcv(2,GOAL),type='XPCV')]
        self.assertEqual(self.advance(),[])
        self.assertIsNone(self.route.uid)
        self.s['objects'].append(self.car)
        self.assertEqual(self.advance()[0]['units'],[3])
        self.car['side'] = 1
        self.s['objects'].append(mcv(6,GOAL))
        self.assertEqual(self.advance(),[])
        self.assertEqual(self.advance(64),[])
        self.assertTrue(self.route.failed)

    def test_single_move_request_never_deploys_and_rollback_aborts(self):
        self.route = BaseRoute(TARGET,deploy=False)
        self.assertEqual(self.route.advance(self.s,dict(bounds=vars(GRID)))[0]['cell'],GOAL)
        self.car['cell'] = GOAL
        self.assertEqual(self.advance(),[])
        self.assertTrue(self.route.done)
        self.route = BaseRoute(TARGET)
        self.assertEqual(self.advance(issue=False),[])
        self.assertEqual(self.advance(-8),[])
        self.assertTrue(self.route.failed)

    def test_growth_yard_must_be_owned_live_and_complete(self):
        old = anchor(self.s)
        new = yard(5,GOAL)
        self.s['growth_yard'] = 5
        for change in (dict(side=1),dict(hp=0),dict(constructing=True),
                       dict(type='YAPOWR',yard=False),dict(kind=1)):
            with self.subTest(change=change):
                self.s['objects'].append(dict(new,**change))
                self.assertEqual(anchor(self.s),old)
                self.s['objects'].pop()
        self.s['objects'].append(new)
        self.assertEqual(reference(self.s,[],[])['中心'],GOAL)
        self.s['objects'].pop()
        self.assertEqual(anchor(self.s),old)

    def test_growth_preference_for_immediate_and_queued_buildings(self):
        self.s['objects'] = [yard(4,[108,92]),yard(5,[100,100])]
        self.s['growth_yard'] = 5
        old,near = [109,91],[99,101]
        for t in ('YAPOWR','YATECH','YARIREFN'):
            with self.subTest(product=t):
                bot = BotPlayer()
                self.s['factories'] = {}
                self.s['buildable'] = [dict(type=t,kind=3,lane='Building',cost=1000)]
                order = dict(op='queue',product=t,direction='右')
                self.assertTrue(bot.compile(self.s,self.s,[order])[0])
                bot.submitted()
                self.s['factories']['Building'] = dict(type=t,placement='building',ready=1,sites=[old,near])
                self.assertEqual(bot.advance(self.s)[0]['cell'],near)
                manual = BotPlayer()
                placed,errors,_ = manual.compile(self.s,self.s,[dict(order,op='place')])
                self.assertFalse(errors)
                self.assertEqual(placed[0]['cell'],near)
                explicit = dict(op='place',product=t,cell=old)
                self.assertEqual(manual.compile(self.s,self.s,[explicit])[0][0]['cell'],old)
                self.s['blocked_sites'] = {t:[near]}
                self.assertEqual(bot.advance(self.s)[0]['cell'],old)

    def test_growth_does_not_redirect_special_or_defensive_placements(self):
        self.s['objects'] = [yard(4,[130,130]),yard(5,[70,70])]
        for line,t,kind in [('Building','YAYARD','building'),('Building','YACVLT','upgrade'),
                            ('Defense','YAGGUN','building'),('Defense','GAWALL','wall')]:
            with self.subTest(product=t):
                self.s['factories'] = {line:dict(type=t,placement=kind,ready=1,
                                                 sites=[[135,130],[70,73]])}
                result = []
                for growth in (None,5):
                    self.s['growth_yard'] = growth
                    bot = BotPlayer()
                    bot.placement.sync(self.s)
                    bot.placement.plans[line] = (t,'就近')
                    result.append(bot.advance(self.s))
                self.assertTrue(result[0])
                self.assertEqual(result[0],result[1])


if __name__=='__main__':
    unittest.main()
