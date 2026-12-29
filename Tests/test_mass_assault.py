"""Offline tests of the actual skirmish controller, including other command sources."""
import unittest
from types import SimpleNamespace

from field_command import FieldCommand
from mass_assault import MassWave,ColumnPlan,producible,counts,NEED
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from raid_target import TargetBook
from test_force_plan import seat
from test_strike_wave import GRID,GOAL,HOME,obj,ids
import test_super_build as build


def squad(start=10):
    classes=[('E1',0),('GGI',0),('MTNK',1),('SREF',1),('SHK',0)]
    return [obj(i+start,t,k,(89+i%18,85+i//18))
            for i,(t,k) in enumerate(classes*40)]


class Campaign(unittest.TestCase):
    def test_ally_has_own_faction_when_no_country_in_mailbox(self):
        from bot_driver import seat_country
        from pathlib import Path
        self.assertEqual(seat_country(Path('missing'),'["MO336",2,"map","7","2","2"]'),'scorpioncell')
        self.assertIsNone(seat_country(Path('missing'),'["MO336",2,"map","random","2","2"]'))
        self.assertIsNone(seat_country(Path('missing'),'["MO336",1,"map","1","0","0"]'))

    def setUp(self):
        self.s=seat()
        self.s['objects']+=[obj(3,'NACNST',3,GOAL,side=2,owner=2)]+squad()
        self.w=MassWave(GRID)
        self.b=TargetBook(GRID)

    def tick(self,step=64,**kw):
        self.s['frame']+=step
        self.b.observe(self.s)
        return self.w.advance(self.s,self.b,**kw)

    def launch(self):
        orders=self.tick()
        self.assertEqual([len(a['units']) for a in orders],[64,64,64,8])
        self.assertEqual(len(set(ids(orders))),200)
        for a in orders:
            self.assertEqual((a['op'],a['cell']),('attack_move',GOAL))
        self.assertEqual(self.w.protect(orders),orders)
        return orders

    def test_no_partial_wave_even_after_deadline(self):
        absent=self.s['objects'].pop()
        self.s['objects']+=[obj(600+i,t,k) for i,(t,k) in enumerate([
            ('YMIN',1),('PCV',1),('YENGINEER',0),('ORCA',2),('YADOG',0)])]
        self.s['objects'].append(dict(absent,shared=True))
        self.s['objects'].append(obj(700,'MTNK',1,bunker_id=5))
        self.assertFalse(self.tick(90000))
        self.assertEqual(self.w.available,199)
        self.s['objects'].append(absent)
        self.assertFalse(self.tick(limit=3))
        self.assertFalse(self.w.members)
        self.launch()
        self.assertEqual(sum(self.w.mix.values()),0)

    def test_no_early_strike_on_roaming_unit_or_fake(self):
        self.s['objects'][2]=obj(3,'HTNK',1,GOAL,side=2)
        self.assertFalse(self.tick())
        self.s['objects'].append(obj(710,'GAWEAP',3,GOAL,side=2))
        self.launch()

    def test_rally_stragglers_before_lock(self):
        self.s['objects'][-1]['cell']=[150,90]
        rally=self.tick()
        self.assertEqual([(o['op'],o['units']) for o in rally],[('move',[209])])
        self.s['objects'][-1]['cell']=HOME
        self.launch()

    def test_stalington_200_waits_for_neither_tank_24_nor_extra_guns(self):
        # At frame 59768 we had 18 tanks and 14 guns and waited 20952
        # extra frames merely for the 24th tank. Always issue the full order.
        army=[('QTNK',1)]*18+[('PLAG',1)]*14+[('HARP',0)]*26+[('DUNE',0)]*142
        self.s['objects'][3:]=[obj(i,t,k) for i,(t,k) in enumerate(army,10)]
        self.launch()
        self.assertEqual(len(self.w.members),200)

    def test_roles_are_preferences_not_launch_gates(self):
        self.s['objects'][3:]=[obj(i,'E1') for i in range(10,210)]
        self.launch()

    def test_prefer_real_firepower_when_choosing_from_surplus(self):
        army=[('SCAV',1)]*50+[('PLAG',1)]*26+[('DUNE',0)]*45+[('BRUTE',0)]*50
        army+=[('HARP',0)]*30+[('VIRUS',0)]*48+[('YURI',0)]*47+[('SCRG',0)]*47
        self.s['objects'][3:]=[obj(i,t,k) for i,(t,k) in enumerate(army,10)]
        self.launch()
        mix=counts([u for u in self.s['objects'] if u['id'] in self.w.members])
        for k,n in NEED.items():
            self.assertGreaterEqual(mix[k],n,k)
        team=self.w.columns[0].types.values()
        self.assertGreaterEqual(sum(t in ('DUNE','BRUTE') for t in team),80)
        self.assertLessEqual(sum(t in ('VIRUS','YURI','SCRG') for t in team),20)

    def test_chinese_single_gun_never_requires_twelve(self):
        self.assertFalse(producible(dict(kind=1,type='CNTR',cost=1000)))
        self.assertTrue(producible(dict(kind=1,type='TARCHIA',cost=1000)))
        self.assertNotIn('中高科技',counts([obj(20,'SYNC')]))

    def test_refused_subgroup_only(self):
        orders=self.launch()
        self.w.receipt(orders,dict(statuses=['Ok','Refused','Ok','Ok']),self.s['frame'])
        retry=self.tick(8)
        self.assertEqual(len(retry),2)
        self.assertEqual(sorted(ids(retry)),sorted(orders[1]['units']))
        self.assertTrue(all(a['op']=='attack_move' and a['cell']==GOAL for a in retry))

    def test_combat_loss_base_alarm_fog_and_new_strategy_do_not_turn_back(self):
        old=self.launch()
        self.w.receipt(old,dict(statuses=['Ok']*4),self.s['frame'])
        survivor=self.s['objects'][3]
        self.s['objects']=[self.s['objects'][0],survivor,obj(300,'GAWEAP',3,[70,99],side=2)]
        self.s['objects']+=[obj(i,'HTNK',1,HOME,side=2) for i in range(400,430)]
        self.s['_doctrine']=dict(regroup=True,target=300,area=dict(center=[70,99]))
        survivor.update(hp=1,TargetInRange=True,target=400)
        self.assertFalse(self.tick(9900))
        self.assertEqual(self.w.members,{10})
        self.assertEqual(self.w.target['cell'],GOAL)
        survivor.update(TargetInRange=False,target=None)
        self.assertEqual(self.tick(256,launch=False),[dict(op='attack_move',units=[10],cell=GOAL)])

    def test_guard_final_mailbox_and_receipt_mapping(self):
        self.launch()
        ctrl=SimpleNamespace(pending={1:'ok'})
        scouts=[1]
        orders=[dict(op='stop',units=[10]),dict(op='move',units=[10,900],cell=HOME),
                dict(op='attack_move',units=[11],cell=[90,90]),dict(op='enter',units=[903],target=12)]
        self.assertEqual(self.w.protect(orders,scouts,[ctrl]),[dict(op='move',units=[900],cell=HOME)])
        self.assertEqual((scouts,ctrl.pending),([0],{0:'ok'}))

    def test_second_column_while_first_survives(self):
        self.launch()
        first=self.s['objects'][3]
        first.update(moving=True)
        self.s['objects']=[first,obj(7,'GACNST',3,[70,120],side=2)]+squad(300)
        orders=self.tick(80)
        self.assertEqual(len(set(ids(orders))),200)
        self.assertTrue(all(a['cell']==[70,120] for a in orders))
        self.assertEqual(self.w.locks[10].cell,tuple(GOAL))
        self.assertEqual(len(self.w.summary()['各波锁定']),2)
        first['moving']=False
        retry=self.tick(128)
        self.assertEqual(retry,[dict(op='attack_move',units=[10],cell=GOAL)])

    def test_strategy_can_review_a_finished_mass_wave(self):
        from battle_strategy import notes,region
        self.launch()
        self.s['objects']=[u for u in self.s['objects'] if u['id'] not in self.w.locks]
        self.tick(224)
        list(self.w.reviews(self.s,[]))
        field=FieldCommand(GRID,mass=True)
        field.wave=self.w
        field.plan.observe(self.s)
        result=notes(self.s,field,self.b,GRID)['上波结果'][-1]
        self.assertEqual(result['目标'],['NACNST',GRID.percent(GOAL)])
        self.assertEqual(result['方向'],region(GRID.percent(GOAL)))

    def test_lost_visibility_does_not_release_original_id(self):
        self.launch()
        survivor=self.s['objects'][-1]
        self.s['objects']=[]
        self.tick(224)
        result=list(self.w.reviews(self.s,[]))
        self.assertEqual(result[0]['出发'],200)
        self.assertEqual(result[0]['确认损失'],0)
        self.s['objects']=[survivor]
        self.assertEqual(self.tick()[0]['cell'],GOAL)
        self.assertEqual(self.w.summary()['兵力'],1)

    def test_only_player_can_cancel_departed_wave_and_resume(self):
        field=FieldCommand(GRID,mass=True)
        p=Priority(GRID)
        p.mass=True
        player=BotPlayer()
        memory=MissionMemory()
        p.book.observe(self.s)
        field.observe(self.s,p)
        out=field.advance(self.s,p,player,None,memory,[],[])
        self.assertEqual(len(ids([a for a in out if a['op']=='attack_move'])),200)
        for n,cmd in enumerate(('全军撤退','停止进攻','全军进攻左下角'),1):
            self.s['frame']+=240
            p.receive(n,cmd,self.s)
            field.observe(self.s,p)
            self.assertFalse(field.recall_orders(self.s,p,[]))
            urgent=p.advance(self.s,player)
            out=field.advance(self.s,p,player,None,memory,urgent,[])
            if n<3:
                self.assertTrue(field.hold)
                self.assertFalse(field.wave.members)
                self.assertTrue(urgent)
                self.assertEqual({a['op'] for a in urgent},{'stop'})
                self.assertFalse([a for a in out if a['op']=='attack_move'])
                p.standing.receipt(urgent,dict(statuses=['Ok']*len(urgent)),self.s['frame'])
            else:
                self.assertFalse(field.hold)
                self.assertFalse(p.standing.hold)
                self.assertEqual(len(field.wave.members),200)

    def test_busy_factories_keep_producing_during_regroup(self):
        self.s.update(_doctrine={'regroup':True},traffic={'拥堵点数':2})
        plan=ColumnPlan()
        plan.observe(self.s)
        self.assertFalse(plan.hold)
        orders=plan.reinforce(self.s,BotPlayer())
        self.assertEqual(len(orders),10)
        self.assertEqual(len({a['product'] for a in orders}),2)
        self.assertFalse(plan.reinforce(self.s,BotPlayer(),{'Infantry','Vehicle'}))

    def test_one_blocked_factory_does_not_hide_confirmed_rollouts(self):
        case=build.SustainedDemand()
        case.setUp()
        s=case.scenario(n=4)
        s.update(starting_factor=10,traffic={'建筑占主出口的厂ID':[4]})
        b=build.room()
        case.observe(b,s)
        self.assertFalse(case.request(b,s))
        s['objects']+=[obj(i,'EMPR',1,[84,80]) for i in (960,961)]
        self.assertEqual(case.request(b,s),['NAWEAP'])

    def test_confirmed_output_during_infantry_jam_counts_for_mass_armour(self):
        case=build.SustainedDemand()
        case.setUp()
        s=case.scenario(n=3)
        s.update(starting_factor=10,_mass_assault=True,_doctrine={'capacity':'hold'},
                 traffic={'拥堵点数':4,'建筑占主出口的厂ID':[4]},forces={'基地附近未编入主力':168})
        b=build.room()
        case.observe(b,s)
        self.assertFalse(case.request(b,s))
        s['objects']+=[obj(i,'EMPR',1,[84,80]) for i in (960,961)]
        self.assertFalse(case.request(b,dict(s,parallel_feedback={'近600帧出厂失败次数':2})))
        self.assertEqual(case.request(b,s),['NAWEAP'])

    def test_only_cross_a_factory_plateau_with_a_real_speedup(self):
        case=build.SustainedDemand()
        case.setUp()
        for t,expected in [('DUNE',['YABRCK']),('HARP',[])]:
            s=case.scenario(army='YACNST',line='Infantry',t=t,n=1)
            s.update(starting_factor=10,_mass_assault=True,country_name='ScorpionCell',
                     traffic={'近600帧厂旁新生':{'步兵':4}},forces={'基地附近未编入主力':92})
            s['objects']+=[build.building(i,'YAWEAP') for i in (91,92)]
            s['objects']+=[obj(i,t,0,[84,80]) for i in range(170,220)]
            b=build.room()
            case.observe(b,s)
            self.assertFalse(case.request(b,dict(s,_player_active=True)))
            self.assertEqual(case.request(b,s),expected,b.industry)

    def test_requested_tank_lot_survives_serial_factory_delay(self):
        self.s.update(_committed=[],_doctrine={})
        player=BotPlayer()
        plan=ColumnPlan()
        plan.observe(self.s)
        plan.steer(self.s,player,[dict(op='queue',product='QTNK',count=10)])
        self.s['frame']+=736
        plan.observe(self.s)
        self.assertIn('QTNK',plan.prefer)
        plan.receipt([dict(op='queue',product='QTNK')],dict(statuses=['Ok']))
        self.assertNotIn('QTNK',plan.prefer)
