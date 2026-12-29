"""Building observations drive garrison outcomes, never the order ACK."""
from unittest import TestCase

from urban_guard import UrbanGuard,catalog


def unit(i,t,cell=(100,100),kind=0,side=0,**kw):
    return dict(dict(id=i,type=t,cell=list(cell),kind=kind,side=side,hp=100,max=100,
                     mission=5,moving=0,target=None,deployed=0),**kw)


def state():
    return dict(session='urban',frame=64,house=1,seat='ally',
                bot=dict(active=True,slot=2,human_house=0,domains=15),
                objects=[unit(1,'YACNST',kind=3),unit(2,'CAWASH07',(112,100),3,3)],
                money=25000,factories={},commitments=[],
                buildable=[dict(type=t,cost=price,lane='Infantry',kind=0)
                           for t,price in [('INIT',150),('HARP',200),('YENGINEER',300)]])


class UrbanGuardTests(TestCase):
    def setUp(self):
        self.g=UrbanGuard()
        self.s=state()
        self.h=self.s['objects'][1]

    def tick(self,step=24,**kw):
        self.s['frame']+=step
        self.g.observe(self.s)
        return self.g.advance(self.s,**kw)

    def test_real_rules_filter_and_squad_enters(self):
        sites,troops=catalog()
        self.assertEqual(troops,{'E1','E2','GGI','FLAKT','HARP','INIT','KNIGHT','COVE'})
        self.assertEqual(sites['NABNKR'][0],6)
        self.assertEqual(sites['CAWASH07'][0],10)
        self.assertNotIn('CAOILD',sites)
        self.assertNotIn('YAPOWR',sites)
        self.s['objects']+=[unit(i,t) for i,t in enumerate(['HARP','INIT','YENGINEER','UNDER','SCRG'],10)]
        batch=self.tick()
        self.assertEqual(batch,[dict(op='capture',units=[10,11],target=2)])
        self.g.receipt(batch,dict(statuses=['Ok']),self.s['frame'])
        self.assertNotIn('实测驻军',self.g.summary())
        self.assertEqual(self.g.reserved,{10,11})
        self.assertFalse(self.tick())
        self.s['objects']=self.s['objects'][:2]
        self.h.update(side=0,PassengerCount=2,TransportSpaceLeft=8)
        self.assertFalse(self.tick(blocked={'Infantry'}))
        self.assertFalse(self.g.reserved|self.g.targets)
        self.assertEqual(self.g.summary(),{'已驻楼数':1,'实测驻军':2})

    def test_own_bunker_actual_capacity_and_no_knowledge_no_fill(self):
        self.s['objects']+=[unit(3,'E2'),unit(4,'FLAKT')]
        self.h.update(type='NABNKR',side=0)
        self.assertFalse(self.tick())
        self.h.update(PassengerCount=4,TransportSpaceLeft=1)
        self.assertEqual(self.tick(),[dict(op='capture',units=[3],target=2)])
        self.h.update(PassengerCount=6,TransportSpaceLeft=0)
        self.assertFalse(self.tick())
        self.assertFalse(self.g.targets)

    def test_guard_autofire_only_against_the_vacant_house(self):
        # F768 of the private room. Newly trained INITs had auto-acquired
        # neutral CAWASH07 as a firing target before the first idle tick.
        self.s['objects']+=[unit(4,'INIT',target=2,TargetInRange=1,mission=5),
                            unit(5,'INIT',target=2,TargetInRange=1,mission=1),
                            unit(6,'INIT',target=3,TargetInRange=1,mission=5),
                            unit(7,'INIT',target=2,TargetInRange=1,mission=5)]
        self.assertEqual(self.tick(protected={7}),[dict(op='capture',units=[4],target=2)])

    def test_egress_not_double_hired_or_sent_while_moving(self):
        self.s['objects'].append(unit(10,'YABRCK',(99,98),kind=3))
        self.s['objects'] += [unit(i,'INIT',mission=2,destination=[102,103],moving=1) for i in range(15,20)]
        self.assertFalse(self.tick())
        self.assertFalse(self.g.reserved)
        self.s['objects'][-1].update(mission=5,moving=0,destination=None,target=2,TargetInRange=1)
        self.assertEqual(self.tick(),[dict(op='capture',units=[19],target=2)])

    def test_half_health_occupied_city_house_can_receive_a_second_group(self):
        self.h.update(side=0,hp=500,max=1000,PassengerCount=2,TransportSpaceLeft=8)
        self.s['objects']+=[unit(i,'INIT') for i in range(10,16)]
        batch=self.tick()
        self.assertEqual(batch,[dict(op='capture',units=[10,11,12],target=2)])
        self.assertFalse(self.tick())
        self.assertEqual(self.g.summary()['实测驻军'],2)

    def test_hire_once_at_live_price_without_taking_a_locked_line(self):
        self.assertFalse(self.tick(blocked={'Infantry'}))
        self.assertFalse(self.tick(orders=[dict(op='queue',product='YENGINEER',units=[])]))
        self.assertFalse(self.tick(limit=4))
        self.s['commitments']=[dict(head='SCAV',balance=22000,tail=[])]
        self.assertFalse(self.tick())
        self.s['commitments']=[]
        self.s['factories']={'Infantry':dict(type='INIT',queued=1,ready=False)}
        self.assertFalse(self.tick())
        self.s['factories']={'Infantry':dict(type='SCRG',queued=2,ready=False)}
        self.assertFalse(self.tick())
        self.s['factories']['Infantry']['queued']=1
        self.assertEqual(self.tick(),[dict(op='queue',product='INIT',units=[])]*5)
        self.assertFalse(self.tick(1000))
        self.s['objects'].append(unit(3,'INIT'))
        self.assertEqual(self.tick(),[dict(op='capture',units=[3],target=2)])

    def test_do_not_take_mobile_heroes_player_orders_or_another_objective(self):
        self.s['objects'] += [unit(3,'INIT',moving=1),unit(4,'HARP',deployed=1),
            unit(5,'INIT',target=7),unit(6,'INIT',side=1),unit(7,'INIT',shared=True),
            unit(8,'INIT',destination=[80,90]),unit(9,'INIT'),unit(10,'INIT'),
            unit(11,'YENGINEER'),unit(12,'INIT',MindControlled=True)]
        orders=[dict(op='move',units=[9],cell=[103,102])]
        self.assertFalse(self.tick(blocked={'Infantry'},protected={10},orders=orders))
        self.assertFalse(self.tick(protected={2}))
        self.assertEqual(self.tick(protected={9}),[dict(op='capture',units=[10],target=2)])
        self.tick(blocked={'Infantry'},protected={9,10})
        self.assertFalse(self.g.reserved)

    def test_visibility_danger_health_and_seat_gate(self):
        self.s['objects'].append(unit(6,'E2'))
        old=self.h.copy()
        for changes in [dict(side=1),dict(side=2),dict(shared=True),dict(constructing=1),
                        dict(hp=35),dict(cell=[160,100]),dict(type='CAOILD')]:
            self.h.update(changes)
            self.assertFalse(self.tick(),changes)
            self.h.clear()
            self.h.update(old)
        self.s['objects'].append(unit(7,'HTNK',(106,101),1,2))
        self.assertFalse(self.tick())
        self.s['objects'].pop()
        self.s['locked']=True
        self.assertFalse(self.tick())
        self.s['locked']=False
        self.assertEqual(self.tick()[0]['target'],2)

    def test_rejections_retry_once_then_back_off(self):
        self.s['objects'].append(unit(7,'GGI'))
        first=self.tick()
        self.g.receipt(first,dict(statuses=['Invalid']),self.s['frame'])
        self.assertEqual(first,self.tick(80))
        self.assertFalse(self.tick(240))
        self.assertFalse(self.g.reserved)
        self.assertFalse(self.tick(200))
        self.assertNotIn('实测驻军',self.g.summary())
        self.assertTrue(self.tick(480))
        self.s['session']='new'
        self.s['frame']=2
        self.g.observe(self.s)
        self.assertFalse(self.g.reserved)

    def test_manual_unload_and_ally_acquisition(self):
        self.s['objects'].append(unit(8,'KNIGHT'))
        self.tick()
        self.h.update(side=1)
        self.assertFalse(self.tick())
        self.assertFalse(self.g.reserved)
        self.g.receipt([dict(op='unload',units=[2])],dict(statuses=['Ok']),self.s['frame'])
        self.h.update(side=3)
        self.assertFalse(self.tick(300))
        self.assertFalse(self.tick(500))

    def test_cannot_hire_at_a_remote_site_but_survivors_can_take_cover(self):
        self.h.update(cell=[160,100])
        self.assertFalse(self.tick())
        self.s['objects'] += [unit(3,'E1',(154,100)),unit(4,'E1',(110,100))]
        self.assertEqual(self.tick(),[dict(op='capture',units=[3],target=2)])

    def test_rejected_barracks_request_retries_once_the_lane_is_free(self):
        batch=self.tick()
        self.g.receipt(batch,dict(statuses=['Invalid']*5),self.s['frame'])
        self.assertFalse(self.tick(90))
        self.assertEqual(self.tick(96),batch)


class CoverTests(TestCase):
    def setUp(self):
        self.g=UrbanGuard()
        self.s=state()
        self.house=self.s['objects'][1]
        self.house.update(cell=[114,101],side=0,PassengerCount=5,TransportSpaceLeft=5)
        self.left=unit(3,'MARA',(108,106),1)
        self.right=unit(4,'MARA',(108,98),1)
        self.enemy=unit(5,'E2',(120,102),0,2)
        self.s['objects']+=[self.left,self.right,self.enemy]
        # Match VERA's 4-cell stride and half-stride offset. The 3x3
        # foundation is 114..116 / 101..103. Only the side lanes are clear.
        cells=[[x,y] for x in range(106,125,4) for y in range(94,111,4)]
        self.s['survey']=dict(stride=4,explored=cells,terrain=[
            p+[0,4,0,0,0,1,1,0,1] for p in cells])

    def tick(self,enabled=True,**kw):
        self.s.update(frame=self.s['frame']+24,_urban_cover=enabled)
        self.g.observe(self.s)
        return self.g.advance(self.s,blocked={'Infantry'},**kw)

    def test_optional_pair_on_real_ranges_and_only_measure_arrival(self):
        self.assertFalse(self.tick(enabled=False))
        self.assertEqual(self.g.summary()['驻楼侧后支援机会']['可用车'],2)
        self.assertFalse(self.g.reserved)
        batch=self.tick()
        self.assertEqual(batch,[dict(op='move',units=[3],cell=[114,106]),
                                dict(op='move',units=[4],cell=[114,98])])
        self.g.receipt(batch,dict(statuses=['Ok','Ok']),self.s['frame'])
        self.assertEqual(self.g.summary()['已就位支援车'],0)
        self.left.update(cell=[114,106],target=5,TargetInRange=1)
        self.right.update(destination=[114,98],moving=1,mission=2)
        self.assertFalse(self.tick())
        self.assertEqual(self.g.summary()['已就位支援车'],1)
        self.assertEqual(self.g.summary()['已锁定射程内来敌'],1)
        self.assertEqual(self.g.reserved,{3,4})
        self.enemy.update(cell=[142,106])
        self.assertFalse(self.tick())
        self.assertFalse(self.g.reserved)

    def test_live_field_keeps_cover_posts_across_fresh_snapshots(self):
        from field_command import FieldCommand
        from mission_memory import MissionMemory
        from production import BotPlayer
        from player_priority import Priority
        from test_strike_wave import GRID
        pri=Priority(GRID)
        f=FieldCommand(GRID)
        bot=BotPlayer()
        self.s['power']=[500,100]
        pri.publish(self.s)
        f.observe(self.s,pri)
        batch=f.advance(self.s,pri,bot,None,MissionMemory(),[],[])
        self.assertEqual({i for a in batch if a['op']=='move' for i in a['units']},{3,4})
        self.left.update(cell=[114,106],target=5,TargetInRange=1)
        self.right.update(destination=[114,98],moving=1,mission=2)
        fresh={k:v for k,v in self.s.items() if not k.startswith('_')}
        fresh['frame']+=8
        pri.publish(fresh)
        f.observe(fresh,pri)
        self.assertEqual(f.support.guard.reserved,{3,4})
        self.assertEqual(fresh['support']['驻军']['已锁定射程内来敌'],1)

    def test_occupied_healthy_house_and_visible_ground_contact_required(self):
        for u,changes in [(self.house,dict(side=3)),(self.house,dict(hp=40)),
                          (self.house,dict(PassengerCount=0)),(self.house,dict(Online=0)),
                          (self.enemy,dict(shared=True)),(self.enemy,dict(side=1)),
                          (self.enemy,dict(kind=2,type='ORCA')),(self.enemy,dict(type='YMIN',kind=1))]:
            with self.subTest(changes=changes):
                old=u.copy()
                u.update(changes)
                self.assertFalse(self.tick())
                self.assertFalse(self.g.cover.offer)
                u.clear()
                u.update(old)

    def test_reservations_orders_locks_and_refusal(self):
        self.assertFalse(self.tick(protected={3},orders=[dict(op='move',units=[4],cell=[142,101])]))
        self.assertFalse(self.tick(limit=0))
        first=self.tick(limit=1)
        self.assertEqual(len(first),1)
        self.g.receipt(first,dict(statuses=['Refused']),self.s['frame'])
        self.assertFalse(self.g.reserved)
        self.s['frame']+=64
        self.assertEqual(self.tick(),[dict(op='move',units=[4],cell=[114,98])])
        self.assertFalse(self.tick(enabled=False))
        self.assertFalse(self.g.reserved)

    def test_impossible_shot_blocked_survey_and_zone(self):
        for r in self.s['survey']['terrain']:
            if r[0]==114:
                r[10]=8
        self.assertFalse(self.tick())
        for r in self.s['survey']['terrain']:
            r[10]=1
            if r[0]==114 and r[1]!=102:
                r[6]=1
        self.assertFalse(self.tick())
        # A sampled cell directly behind the house would be within the gun's
        # range if the opponent came closer, but its line crosses the walls.
        self.enemy.update(cell=[118,102])
        self.assertFalse(self.tick())
        self.s['survey']['explored']=[]
        self.assertFalse(self.tick())

    def test_no_stealing_escorts_or_sending_the_wrong_gun(self):
        for changes in [dict(type='YAHCR'),dict(type='LTNK'),dict(type='YMIN'),
                        dict(type='BASIL'),dict(type='MIND'),dict(Ammo=0),
                        dict(PassengerCount=1),dict(mission=None),dict(moving=1),
                        dict(hp=20),dict(target=5),dict(deployed=True),dict(shared=True)]:
            with self.subTest(changes=changes):
                old=self.left.copy()
                self.left.update(changes)
                self.assertFalse(self.tick(protected={4}))
                self.left.clear()
                self.left.update(old)
        self.assertTrue(self.tick())
        self.assertFalse(self.tick(protected={3,4}))
        self.assertFalse(self.g.reserved)
