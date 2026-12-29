"""Regression cases from the PsiCorps seat on Snow Snow Snow."""
import unittest
from unittest.mock import patch

from assault_roster import roster
from field_command import FieldCommand
from player_priority import Priority
from production import BotPlayer
from test_force_plan import seat,wave
from test_strike_wave import obj, GRID, GOAL, HOME
from test_super_build import room, state, building


class ArmyProduction(unittest.TestCase):
    def setUp(self):
        self.player=BotPlayer()
        self.b=room()
        self.s=state(['YACNST','YARIREFN','YAWEAP','YABRCK','YATECH','YAPOWR'],
                     ['YAWEAP','YABRCK','YAPOWR'])
        self.s.update(money=427204,power=[3210,3040],factories={
            'Infantry':dict(type='REPU',queued=8),
            'Vehicle':dict(type='BASIL',queued=8)})

    def request(self):
        return [a['product'] for a in self.b.advance(self.s,self.player)]

    def test_saturated_lanes_alternate_with_observed_capacity(self):
        self.assertEqual(self.request(),['YAWEAP'])
        self.s['frame']+=8
        self.assertEqual(self.request(),[])
        self.s['objects'].append(building(9,'YAWEAP'))
        self.s['frame']+=8
        self.assertEqual(self.request(),['YABRCK'])
        self.s['objects'].append(building(10,'YABRCK'))
        self.s['power']=[3210,3190]
        self.s['frame']+=16
        self.assertEqual(self.request(),[])
        self.assertIn('补员',self.b.industry['兵营'])

    def test_power_for_needed_second_lane(self):
        self.s['power']=[3210,3190]
        self.assertEqual(self.request(),['YAPOWR'])

    def test_preserve_money_player_tech_and_real_queues(self):
        for changes in (dict(money=8000),dict(commitments=[dict(balance=425000)]),
                        dict(factories={}),dict(factories={'Infantry':dict(type='REPU',queued=9,paused=1)}),
                        dict(_player_reserve=100),dict(factories={'Vehicle':dict(type='MARA',queued=8,ready=1)})):
            self.assertEqual(self.b.advance(dict(self.s,**changes),self.player),[],changes)
        self.assertFalse(self.b.advance(self.s,self.player,{'Infantry','Vehicle'}))
        self.assertFalse(room(mission=True).advance(self.s,self.player))
        self.assertFalse(room(extra='[General]\nMultipleFactory=1\n').advance(
            dict(self.s,factories={'Infantry':dict(type='DUNE',queued=8)}),self.player))
        self.s['objects']=[b for b in self.s['objects'] if b['type']!='YATECH']
        self.s['objects']+=[building(7,'YAWEAP'),building(8,'YABRCK')]
        self.s['buildable'].append(dict(type='YAPSIS',kind=3,lane='Building'))
        self.assertEqual(self.request(),['YAPSIS'])

    def test_twilight_frost_tactical_orders_cannot_bypass_expansion(self):
        self.s.update(frame=58864,forces={'基地附近未编入主力':262},
                      traffic={'拥堵点数':13},money=427204)
        self.s['objects']+=[building(i,'YABRCK' if i<38 else 'YAWEAP') for i in range(7,42)]
        barracks,plant=[dict(op='queue',product=t) for t in ('YABRCK','YAWEAP')]
        order=dict(op='move',units=[70],cell=[40,40])
        self.assertFalse(self.request())
        self.assertIn('疏通',self.b.industry['兵营'])
        self.assertEqual(self.b.steer(self.s,[barracks,order,plant]),[order])
        self.assertIn('YAWEAP',self.b.industry['未采纳'])
        self.s['traffic']={}
        self.assertFalse(self.request())
        self.assertIn('整队',self.b.industry['车厂'])
        self.assertIn('YAWEAP',self.b.industry['未采纳'])
        self.s['frame']+=610
        self.assertFalse(self.request())
        self.assertNotIn('未采纳',self.b.industry)
        for u in self.s['objects']:
            if u['type']=='YABRCK':
                u['shared']=True
        self.s['_doctrine']={'capacity':'hold'}
        self.assertEqual(self.b.steer(self.s,[barracks,barracks]),[barracks])
        self.assertEqual(self.request(),['YABRCK'])  # must restore a destroyed line
        self.assertFalse(self.b.steer(self.s,[barracks]))
        self.assertEqual(room(mission=True).steer(self.s,[plant]),[plant])

    def test_strategy_picks_the_line_but_cannot_fix_a_jam_by_building(self):
        for plan,want in [('hold',[]),('Infantry',['YABRCK']),('Vehicle',['YAWEAP'])]:
            self.b=room()
            self.s['_doctrine']={'capacity':plan}
            self.assertEqual(self.request(),want)
        self.b=room()
        self.s['traffic']={'主要堵点':[{'厂':['车厂',3],'出口区停驻':4}]}
        self.assertFalse(self.request())
        self.s['_doctrine']={}
        self.assertEqual(self.request(),['YABRCK'])
        self.assertFalse(self.b.steer(self.s,[dict(op='queue',product='YABRCK')]))

    def test_choose_the_queue_that_addresses_enemy_contact(self):
        self.s['factories']['Infantry']['type']='HARP'
        self.s['forces']={'近期敌兵车空':[0,0,8]}
        self.assertEqual(self.request(),['YABRCK'])
        self.assertIn('防空',self.b.status)
        self.b=room()
        self.s['forces']['近期敌兵车空']=[8,0,0]
        self.assertEqual(self.request(),['YAWEAP'])
        self.assertIn('反步',self.b.status)
        self.b=room()
        self.s['factories']['Infantry']['type']='YENGINEER'
        self.s['factories']['Vehicle']['type']='YMIN'
        self.assertFalse(self.request())

    def test_confirmed_losses_above_output_allow_more_than_two(self):
        self.s['_doctrine']={'capacity':'Infantry'}
        self.s['objects'].append(building(7,'YABRCK'))
        self.s['traffic']={'近600帧厂旁新生':{'步兵':1}}
        self.s['objects']+=[building(i,'DUNE',kind=0) for i in (101,102)]
        self.assertFalse(self.request())
        del self.s['objects'][-2:]
        self.s.update(frame=108,events=[dict(frame=105,kind='killed',unit=i) for i in (101,102)])
        self.assertEqual(self.request(),['YABRCK'])
        self.assertIn('损失2',self.b.status)
        self.s['objects'].append(building(8,'YABRCK'))
        self.s['frame']=140
        self.assertFalse(self.request())
        self.assertIn('观察',self.b.industry['兵营'])
        self.s['frame']=760
        self.assertFalse(self.request())
        self.assertFalse(self.b.losses)

    def test_projects_honor_actual_offers_budget_power_and_existing_facilities(self):
        self.s.update(power=[2000,700],factories={})
        for t in ('YAVULT','NACLON'):
            self.b=room()
            self.s.update(_doctrine={'project':t,'capacity':'hold'},buildable=[])
            self.assertFalse(self.request())
            self.s['buildable'].append(dict(type=t,lane='Building',kind=3))
            act=dict(op='queue',product=t)
            for changes in (dict(power=[500,500]),dict(money=1000),
                            dict(commitments=[dict(balance=423000)]),dict(reserved_buildings=[t])):
                s=dict(self.s,**changes)
                self.assertFalse(self.b.advance(s,self.player))
                self.assertFalse(self.b.steer(s,[act]))
            self.assertEqual(self.b.steer(self.s,[act,act]),[act])
            self.assertEqual(self.request(),[t])
            self.assertFalse(self.b.steer(self.s,[act]))
            self.s['objects'].append(building(10,t))
            self.assertFalse(self.request())
            self.assertFalse(self.b.steer(self.s,[act]))
            self.s['objects'].pop()

    def test_synthesis_only_for_an_observed_armor_gap(self):
        self.s.update(factories={},forces={'近期敌兵车空':[0,0,6]})
        self.s['buildable'].append(dict(type='YAVULT'))
        self.assertFalse(self.request())
        self.s['forces']['近期敌兵车空']=[1,8,0]
        self.s['_doctrine']={'capacity':'hold'}
        self.assertFalse(self.request())
        self.s['_doctrine']={}
        self.assertEqual(self.request(),['YAVULT'])
        self.assertIn('装甲',self.b.status)

    def test_power_and_tower_surplus_do_not_affect_real_gaps(self):
        gen,tower,tech=[dict(op='queue',product=t) for t in ('YAPOWR','YAGGUN','YATECH')]
        self.s['power']=[3210,2700]
        data={'主基地':{'邻近可见威胁数':{},'防空缺口':'无','对地缺口':'无'}}
        with patch('super_build.defense_summary',return_value=data):
            self.assertEqual(self.b.steer(self.s,[gen,tower,tech]),[tech])
            data['主基地']['防空缺口']='左'
            self.s['power']=[3210,3100]
            self.assertEqual(self.b.steer(self.s,[gen,tower,tech]),[gen,tower,tech])
            data['主基地'].update(防空缺口='无',邻近可见威胁数={'左':2})
            self.assertEqual(self.b.steer(self.s,[tower]),[tower])


class ArmyControl(unittest.TestCase):
    def setUp(self):
        self.s=seat()
        self.field=FieldCommand(GRID)
        self.p=Priority(GRID)
        self.player=BotPlayer()
        self.s['objects']+=[obj(5,'NACNST',3,GOAL,side=2)]
        self.s['objects']+=[obj(i,t,k) for i,(t,k) in enumerate([
            ('YURIPR',0),('REPU',0),('MIND',1),('YMIN',1),('DUNE',0),('BASIL',1),
            ('MARA',1),('ORCA',2),('YENGINEER',0),('YDOG',0)],10)]
        self.field.observe(self.s,self.p)

    def screen(self,actions,scouts=()):
        return self.field.screen(self.s,actions,scouts,self.player)

    def test_distant_base_commands_cannot_bleed_out_the_reserve(self):
        bad=[dict(op='attack',units=[i],target=5) for i in range(10,17)]
        plane=dict(op='attack',units=[17],target=5)
        scout=dict(op='move',units=[19],cell=GOAL)
        actions=bad+[plane,scout]
        self.assertEqual(self.screen(actions,[8]),([plane,scout],[1]))
        self.assertGreater(self.field.screened,0)
        self.assertEqual(self.screen([dict(op='attack_move',units=list(range(10,17)),cell=GOAL)]),([],[]))

    def test_local_focus_fire_and_invalid_object_in_a_mixed_order(self):
        self.field.plan.unit[14].update(cell=[155,90])
        self.field.plan.unit[16].update(cell=[155,90],mission=None,moving=None,deployed=None)
        self.assertNotIn(16,[u['id'] for u in roster(self.s)[0]])
        self.assertEqual(self.screen([dict(op='attack',units=[14,16,11],target=5)])[0],
                         [dict(op='attack',units=[14],target=5)])
        guard=dict(op='attack_move',units=[12],cell=HOME)
        self.assertEqual(self.screen([guard]),([guard],[]))

    def test_intercept_engineer_without_peeling_off_wave_or_player_assets(self):
        self.s['objects']+=[obj(66,'SENGINEER',0,[104,91],side=2),
                            obj(67,'SENGINEER',0,[104,92],side=2,shared=True)]
        self.p.reserved.add(10)
        self.field.observe(self.s,self.p)
        self.field.wave.members={14,15}
        orders=self.field._intercept(self.s,self.p.reserved,3)
        self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['target'],66)
        self.assertFalse(set(orders[0]['units']) & {10,14,15})
        self.assertFalse(self.field._intercept(self.s,set(),3))
        self.field.wave.reset()
        self.s['objects'].pop(-2)
        self.field.observe(self.s,self.p)
        self.assertFalse(self.field.intercepts)

    def test_after_yard_loss_remaining_factories_launch_a_new_wave(self):
        s=seat()
        s['objects']=[obj(7,'YABRCK',3,HOME),obj(8,'YAWEAP',3,[98,87])]
        wave(s)
        self.p.publish(s)
        self.field.observe(s,self.p)
        self.assertIn(HOME,self.field.plan.homes)
        orders=self.field.wave.advance(s,self.p.book)
        self.assertTrue(orders)
        self.assertGreaterEqual(len(self.field.wave.members),18)

    def test_local_counterattack_never_drains_existing_expedition(self):
        self.s['objects'].append(obj(58,'FLAMER',0,[111,91],side=2))
        self.field.wave.members={14,15}
        orders=self.field._intercept(self.s,set(),3)
        self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['cell'],[111,91])
        self.assertTrue(set(orders[0]['units']).isdisjoint({13,14,15}))
        self.assertFalse(self.field._intercept(self.s,set(),3))
