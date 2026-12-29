"""Engineer mission integration via Priority. Only explicit snapshot changes are facts."""
from collections import Counter, defaultdict
from copy import deepcopy
from math import dist
import unittest

from battle_map import Grid
from player_priority import Priority
from production import BotPlayer
from raid_assets import capacity


GRID = Grid(126,4,3,118,110)
HOME = GRID.raw([21,19])
GOAL = GRID.raw([82,82])
REQUEST = '用防空车送工程师到对面家偷基地，车回家'


def obj(uid,t,kind,cell,**attrs):
    return dict(dict(id=uid,type=t,kind=kind,side=0,hp=300,max=300,cell=cell,
                     moving=False,target=None,PassengerCount=0,TransportSpaceLeft=capacity(t)),**attrs)


class Raid:
    def __init__(self,hp=1000,people=3,cars=2,multi=True,text=REQUEST):
        self.player = BotPlayer()
        self.p = Priority(GRID,multi=multi)
        self.enemy = obj(8,'GACNST',3,GOAL,hp=hp,max=1000,side=2)
        self.units = [obj(1,'NACNST',3,HOME),self.enemy,obj(9,'E2',0,HOME),
                      obj(90,'HTK',1,HOME,side=1),obj(91,'ENGINEER',0,HOME,side=1)]
        self.start = {}
        self.hidden = defaultdict(list)
        for i in range(cars):
            self.add_car(20+i)
        for i in range(people):
            self.units.append(obj(30+i,'SENGINEER',0,[HOME[0]+1+i,HOME[1]]))
        self.s = dict(session='raid',seat='ally',frame=100,house=1,objects=self.units,
                      bot=dict(active=True,slot=2,domains=15,human_house=0),
                      money=30000,power=[500,60],factories={},commitments=[],
                      buildable=[dict(type='HTK',lane='Vehicle',kind=1,cost=550),
                                 dict(type='SENGINEER',lane='Infantry',kind=0,cost=300),
                                 dict(type='E2',lane='Infantry',kind=0,cost=100),
                                 dict(type='HTNK',lane='Vehicle',kind=1,cost=700),
                                 dict(type='NAPOWR',lane='Building',kind=3,cost=600)])
        self.old = deepcopy(self.s)
        self.p.receive(1,text,self.s)

    def add_car(self,uid):
        self.start[uid] = [HOME[0]+4,HOME[1]+uid-20]
        self.units.append(obj(uid,'HTK',1,list(self.start[uid])))

    def get(self,uid):
        return next(u for u in self.units if u['id']==uid)

    def tick(self,delta=8):
        self.s['frame'] += delta
        orders = self.p.advance(self.s,self.player)
        self.p.publish(self.s)
        assert len(orders)<=32
        assert all(self.get(i)['side']==0 for a in orders for i in a['units'])
        # Admission and actual movement/boarding/ownership are separate.
        self.s['ack'] = dict(frame=self.s['frame'],statuses=['Ok']*len(orders))
        return orders

    def board(self,orders):
        assert orders and all(a['op']=='enter' for a in orders), orders
        for a in orders:
            car = self.get(a['target'])
            person = self.get(a['units'][0])
            assert car['TransportSpaceLeft']>0 and person['type']=='SENGINEER'
            self.units.remove(person)
            self.hidden[car['id']].append(person)
            car['PassengerCount'] += 1
            car['TransportSpaceLeft'] -= 1

    def depart(self):
        for _ in range(4):
            orders = self.tick()
            if orders and all(a['op']=='move' for a in orders):
                return orders
            self.board(orders)
        raise AssertionError(self.p.status)

    def arrive(self,orders):
        for a in orders:
            assert a['op']=='move'
            self.get(a['units'][0])['cell'] = a['cell']

    def unload(self,orders):
        assert orders and all(a['op']=='unload' for a in orders), orders
        for a in orders:
            car = self.get(a['units'][0])
            for person in self.hidden.pop(car['id']):
                person['cell'] = list(car['cell'])
                self.units.append(person)
            car.update(PassengerCount=0,TransportSpaceLeft=capacity(car['type']))


class RaidTasks(unittest.TestCase):
    def test_require_both_loaded_count_and_missing_engineer_before_departure(self):
        for count,hidden in [(0,False),(1,False),(0,True)]:
            with self.subTest(count=count,hidden=hidden):
                r = Raid(hp=300,people=1,cars=1)
                self.assertEqual(r.tick(),[dict(op='enter',units=[30],target=20)])
                r.get(20)['PassengerCount'] = count
                if hidden:
                    r.units.remove(r.get(30))
                for _ in range(5):
                    self.assertFalse(r.tick(),r.p.status)
                self.assertTrue(r.p.active)

    def test_convoy_waits_for_the_last_passenger(self):
        r = Raid()
        first = r.tick()
        self.assertEqual(len(first),2)
        r.board(first)
        last = r.tick()
        self.assertEqual(len(last),1)
        self.assertEqual(last[0]['op'],'enter')
        self.assertFalse(r.tick(delta=40))
        r.board(last)
        self.assertEqual({tuple(a['units']) for a in r.tick() if a['op']=='move'}, {(20,),(21,)})

    def test_capture_by_health_and_confirm_ownership_then_empty_return(self):
        for hp,multi,n in [(1000,True,3),(690,True,2),(351,True,2),(350,True,1),
                           (200,True,1),(1000,False,1)]:
            with self.subTest(hp=hp,multi=multi):
                r = Raid(hp=hp,multi=multi)
                outgoing = r.depart()
                self.assertEqual(len(outgoing),(n+1)//2)
                self.assertEqual(sum(map(len,r.hidden.values())),n)
                self.assertEqual(len({tuple(a['cell']) for a in outgoing}),len(outgoing))
                for a in outgoing:
                    self.assertLessEqual(dist(a['cell'],GOAL),6)
                r.arrive(outgoing)
                unload = r.tick()
                self.assertEqual(len(unload),len(outgoing))
                self.assertFalse(r.tick())
                r.unload(unload)
                actions = r.tick()
                captures = [a for a in actions if a['op']=='capture']
                returning = [a for a in actions if a['op']=='move']
                self.assertEqual(len(captures),n)
                self.assertEqual(len({a['units'][0] for a in captures}),n)
                for a in captures:
                    self.assertEqual(a['target'],8)
                    r.units.remove(r.get(a['units'][0]))
                self.assertTrue(r.p.active)
                self.assertNotIn('已确认目标归我方',r.p.status)
                r.enemy['side'] = 0
                returning += r.tick()
                self.assertEqual(len(returning),len(outgoing))
                for a in returning:
                    uid = a['units'][0]
                    self.assertEqual(r.get(uid)['PassengerCount'],0)
                    self.assertEqual(a['cell'],r.start[uid])
                r.arrive(returning)
                r.tick()
                self.assertFalse(r.p.active)
                self.assertFalse(r.p.reserved)
                self.assertIn('归我方',r.p.status)
                self.assertIn('返家',r.p.status)

    def test_killed_loaded_vehicle_does_not_fake_capture_or_return(self):
        r = Raid(hp=350,people=1,cars=1)
        r.depart()
        r.units.remove(r.get(20))
        self.assertFalse(r.tick())
        self.assertFalse(r.tick(delta=80))
        self.assertFalse(r.p.active)
        self.assertNotIn('归我方',r.p.status)
        self.assertIn('损失',r.p.status)

    def test_independent_recruitment_and_existing_queues(self):
        for people,cars,needed in [(0,0,dict(SENGINEER=3,HTK=2)),(1,1,dict(SENGINEER=2,HTK=1)),
                                    (3,0,dict(HTK=2)),(0,2,dict(SENGINEER=3))]:
            with self.subTest(people=people,cars=cars):
                r = Raid(people=people,cars=cars)
                orders = r.tick()
                self.assertTrue(all(a['op']=='queue' for a in orders))
                self.assertEqual(Counter(a['product'] for a in orders),needed)
                locked = {('Infantry' if t=='SENGINEER' else 'Vehicle') for t in needed}
                self.assertEqual(r.p.locked,locked)
                for line in locked:
                    t = 'HTK' if line=='Vehicle' else 'SENGINEER'
                    r.s['factories'][line] = dict(type=t,ready=1,queued=needed[t],progress=100)
                self.assertFalse(r.tick(delta=96))
                r.s['factories'].clear()
                for i in range(cars,2):
                    r.add_car(20+i)
                for i in range(people,3):
                    r.units.append(obj(30+i,'SENGINEER',0,HOME))
                orders = r.tick()
                self.assertEqual(len(orders),2)
                self.assertTrue(all(a['op']=='enter' for a in orders))
                self.assertFalse(r.p.locked)

    def test_unrelated_lane_starts_while_conflicts_are_cancelled(self):
        for lane,head,free,count in [('Vehicle','HTNK','SENGINEER',3),('Infantry','E2','HTK',2)]:
            with self.subTest(lane=lane):
                r = Raid(people=0,cars=0)
                r.s['factories'][lane] = dict(type=head,queued=1,progress=20,ready=False)
                orders = Counter((a['op'],a['product']) for a in r.tick())
                self.assertEqual(orders,Counter({('cancel',head):1,('queue',free):count}))
                self.assertFalse(any(a['op']=='queue' for a in r.tick()))

    def test_full_cancel_batch_does_not_overflow_or_drop_pending_other_lane(self):
        r = Raid(people=0,cars=0)
        r.s['factories']['Vehicle'] = dict(type='HTNK',queued=33,progress=20,ready=False)
        r.s['commitments'] = [dict(head='HTNK',tail=[['HTNK',700]]*32)]
        self.assertEqual(len(r.tick()),32)
        r.s['factories'].clear()
        r.s['commitments'].clear()
        self.assertEqual(Counter(a['product'] for a in r.tick() if a['op']=='queue'),
                         Counter(SENGINEER=3,HTK=2))

    def test_old_model_cannot_hijack_crew_car_or_board_it(self):
        r = Raid(hp=300,people=1,cars=1)
        r.tick()
        r.player.groups['main'] = [20,30,9]
        actions = [dict(op='move',units=[30],cell=[5,5]),dict(op='unload',units=[20]),
                   dict(op='enter',units=[9],target=20),dict(op='move',group='main',cell=[4,6]),
                   dict(op='queue',product='NAPOWR')]
        allowed,errors = r.p.protect(r.old,r.s,r.player,actions)
        self.assertEqual(allowed,[dict(op='move',units=[9],cell=[4,6]),actions[-1]])
        self.assertEqual(len(errors),3)

    def test_waypoints_do_not_bypass_car_and_capture_target_reservations(self):
        r = Raid(hp=300,people=1,cars=1)
        r.tick()
        actions = [dict(op='plan_waypoint',waypoint=k,units=[9],target=t)
                   for k,t in ((25,20),(3,8),(17,8),(18,8))]
        allowed,errors = r.p.protect(r.old,r.s,r.player,actions)
        self.assertEqual(allowed,[])
        self.assertEqual(len(errors),len(actions))

    def test_visible_enemy_must_not_be_reported_captured_on_receipt(self):
        r = Raid(hp=350,people=1,cars=1)
        r.arrive(r.depart())
        r.unload(r.tick())
        commands = r.tick()
        self.assertTrue(any(a['op']=='capture' for a in commands))
        r.units.remove(r.get(30))
        r.arrive([a for a in commands if a['op']=='move'])
        self.assertFalse(r.tick(delta=80))
        self.assertFalse(r.p.active)
        self.assertNotIn('归我方',r.p.status)

    def test_shared_only_contact_needs_own_sight_before_capture(self):
        r = Raid(hp=300,people=1,cars=1)
        r.enemy['shared'] = True
        r.arrive(r.depart())
        r.unload(r.tick())
        self.assertFalse(any(a['op']=='capture' for a in r.tick()))
        del r.enemy['shared']
        self.assertIn(dict(op='capture',units=[30],target=8),r.tick())

    def test_ally_acquisition_during_drive_aborts_enemy_capture(self):
        r = Raid(hp=300,people=1,cars=1)
        r.arrive(r.depart())
        r.enemy['side'] = 1
        back = r.tick()
        self.assertEqual(back,[dict(op='move',units=[20],cell=r.start[20])])
        r.arrive(back)
        r.unload(r.tick(delta=96))
        self.assertFalse(r.tick())
        self.assertFalse(r.p.active)
        self.assertNotIn('已确认目标归我方',r.p.status)

    def test_no_target_scout_without_blindly_sending_engineers(self):
        r = Raid()
        r.units.remove(r.enemy)
        r.s['survey'] = dict(unknown=[GOAL],explored=[[GOAL[0]-8,GOAL[1]]],stride=8)
        orders = r.tick()
        self.assertTrue(r.p.active)
        self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['op'],'move')
        self.assertEqual(orders[0]['units'],[9])
        self.assertNotIn(30,r.p.reserved)
        r.units.append(r.enemy)
        self.assertEqual(len([a for a in r.tick() if a['op']=='enter']),2)

    def test_train_one_scout_if_only_support_remains_then_release_lane(self):
        for dog in (False,True):
            with self.subTest(dog=dog):
                r=Raid(cars=0)
                r.units.remove(r.enemy)
                r.units.remove(r.get(9))
                r.units.extend([obj(10,'YMIN',1,HOME),obj(11,'PCV',1,HOME)])
                r.s['survey']=dict(unknown=[GOAL])
                if dog:
                    r.s['buildable'].append(dict(type='DOG',kind=0,lane='Infantry',cost=100))
                code='DOG' if dog else 'E2'
                self.assertEqual(r.tick(),[dict(op='queue',units=[],product=code)])
                self.assertEqual(r.p.locked,{'Infantry'})
                self.assertFalse(r.tick())
                r.s['factories']['Infantry']=dict(type=code,queued=1,ready=0,progress=55)
                self.assertFalse(r.tick(100))
                r.s['factories'].clear()
                r.units.append(obj(12,code,0,HOME))
                self.assertEqual(r.tick(),[dict(op='move',units=[12],cell=GOAL)])
                self.assertEqual(r.p.reserved,{12})
                self.assertFalse(r.p.locked)

    def test_scout_respects_existing_queue_and_live_barracks_offers(self):
        r=Raid(cars=0)
        r.units.remove(r.enemy)
        r.units.remove(r.get(9))
        r.s['factories']['Infantry']=dict(type='SENGINEER',queued=2,ready=0,progress=35)
        self.assertFalse(r.tick())
        r.s['factories'].clear()
        r.s['buildable']=[dict(type='NAHAND',kind=3,lane='Building',cost=500)]
        self.assertEqual(r.tick(),[dict(op='queue',units=[],product='NAHAND')])
        self.assertEqual(r.player.placement.plans['Building'],('NAHAND','就近'))
        r.units.append(obj(15,'NAHAND',3,HOME,constructing=True))
        self.assertFalse(r.tick(120))

    def test_scouting_car_fetches_engineer_before_boarding(self):
        r=Raid(hp=300,people=1,cars=1)
        r.units.remove(r.enemy)
        r.units.remove(r.get(9))
        r.s['survey']=dict(unknown=[[GOAL[0]-4,GOAL[1]]])
        scout=r.tick()
        self.assertEqual(scout[0]['units'],[20])
        r.arrive(scout)
        r.units.append(r.enemy)
        pickup=r.tick()
        self.assertEqual(len(pickup),1)
        self.assertEqual((pickup[0]['op'],pickup[0]['units']),('move',[20]))
        self.assertLessEqual(dist(pickup[0]['cell'],r.get(30)['cell']),3)
        r.get(20)['moving']=True
        self.assertFalse(r.tick(104))
        r.arrive(pickup)
        r.get(20)['moving']=False
        r.board(r.tick())
        outgoing=r.tick()
        self.assertLessEqual(dist(outgoing[0]['cell'],GOAL),6)

    def test_destroyed_target_is_not_a_drop_site(self):
        for evidence in ('killed','zero_hp'):
            with self.subTest(evidence=evidence):
                r=Raid(hp=300,people=1,cars=1)
                r.arrive(r.depart())
                if evidence=='killed':
                    r.units.remove(r.enemy)
                    r.s['events']=[dict(kind='killed',unit=8)]
                else:
                    r.enemy['hp']=0
                back=r.tick()
                self.assertEqual(back,[dict(op='move',units=[20],cell=r.start[20])])
                self.assertIn('摧毁',r.p.status)
                r.arrive(back)
                r.unload(r.tick(96))
                self.assertFalse(r.tick())
                self.assertFalse(r.p.active)
                self.assertNotIn('归我方',r.p.status)

    def test_approach_lost_contact_with_passengers_until_reconfirmed(self):
        for reacquired in (False,True):
            with self.subTest(reacquired=reacquired):
                r=Raid(hp=300,people=1,cars=1)
                r.depart()
                r.units.remove(r.enemy)
                r.get(20)['cell']=[GOAL[0]-5,GOAL[1]]
                recheck=r.tick()
                self.assertEqual(recheck[0]['op'],'move')
                self.assertLessEqual(dist(recheck[0]['cell'],GOAL),3)
                r.arrive(recheck)
                if reacquired:
                    r.units.append(r.enemy)
                    r.unload(r.tick())
                    self.assertIn(dict(op='capture',units=[30],target=8),r.tick())
                else:
                    self.assertEqual(r.tick(),[dict(op='move',units=[20],cell=r.start[20])])
                    self.assertIn('复查为空',r.p.status)

    def test_new_order_does_not_abandon_occupied_car(self):
        r = Raid(hp=250,people=1,cars=1)
        r.arrive(r.depart())
        r.p.receive(2,'造5辆HTNK',r.s)
        orders=r.tick()
        self.assertIn(dict(op='move',units=[20],cell=r.start[20]),orders)
        self.assertIn(dict(op='queue',units=[],product='HTNK'),orders)

    def test_withdraw_loaded_car_returns_and_empties_at_home(self):
        r = Raid(hp=250,people=1,cars=1)
        r.arrive(r.depart())
        r.p.receive(2,'取消偷基地任务',r.s)
        back = r.tick()
        self.assertEqual(back,[dict(op='move',units=[20],cell=r.start[20])])
        r.arrive(back)
        unload = r.tick(delta=96)
        r.unload(unload)
        self.assertFalse(r.tick())
        self.assertFalse(r.p.active)
        self.assertIn('撤回',r.p.status)

    def test_drop_at_map_percentage_without_capture(self):
        r = Raid(people=1,cars=1,text='用防空车送工程师到地图左下角')
        outgoing = r.depart()
        self.assertLessEqual(dist(outgoing[0]['cell'],GRID.raw([20,80])),3)
        r.arrive(outgoing)
        r.unload(r.tick())
        back = r.tick()
        self.assertEqual(back,[dict(op='move',units=[20],cell=r.start[20])])
        r.arrive(back)
        self.assertFalse(r.tick())
        self.assertFalse(r.p.active)
        self.assertIn('送达',r.p.status)


if __name__=='__main__':
    unittest.main()
