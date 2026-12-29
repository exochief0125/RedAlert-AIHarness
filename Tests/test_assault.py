"""Full-seat assaults from player chat through Priority, without a model or game."""
from copy import deepcopy
import unittest

from battle_map import Grid
from player_priority import Priority
from production import BotPlayer


GRID = Grid(126,4,3,118,110)
HOME = GRID.raw([18,20])
GOAL = GRID.raw([86,79])
LEFT = GRID.raw([21,83])


def unit(uid,t='DUNE',kind=0,cell=HOME,**kw):
    return dict(dict(id=uid,type=t,kind=kind,cell=list(cell),side=0,hp=100,max=100,
                     moving=0,target=None,Ammo=-1,deployed=0,PassengerCount=0),**kw)


def ids(orders):
    return [uid for a in orders for uid in a['units']]


class AssaultTests(unittest.TestCase):
    def setUp(self):
        self.enemy = unit(2,'NACNST',3,GOAL,side=2)
        self.units = [unit(1,'YACNST',3),self.enemy]
        self.s = dict(session='test',frame=100,objects=self.units,seat='ally',house=1,
                      bot=dict(active=True,slot=2,domains=15,human_house=0),
                      money=50000,power=[400,60],factories={},commitments=[],survey={},
                      buildable=[dict(type='PCV',lane='Vehicle',kind=1,cost=3000),
                                 dict(type='DUNE',lane='Infantry',kind=0,cost=350)])
        self.p = Priority(GRID)
        self.player = BotPlayer()
        self.player.session = self.s['session']
        self.p.publish(self.s)

    def say(self,text='全体进攻',mid=1):
        self.p.receive(mid,text,self.s)

    def tick(self,delta=8):
        self.s['frame'] += delta
        self.p.publish(self.s)
        out = self.p.advance(self.s,self.player)
        self.p.standing.receipt(out,dict(statuses=['Ok']*len(out)),self.s['frame'])
        self.p.publish(self.s)
        self.assertLessEqual(len(out),32)
        self.assertTrue(all(len(a['units'])<=64 for a in out))
        self.assertEqual(len(ids(out)),len(set(ids(out))))
        self.assertLessEqual(set(ids(out)),{u['id'] for u in self.units if u['side']==0 and u['hp']>0})
        for a in out:
            if a['op']=='attack':
                self.assertNotIn('cell',a)
                self.assertIn(a['target'],{u['id'] for u in self.units if u['side']==2 and
                                          u['hp']>0 and not u.get('shared')})
            if a['op'] in ('move','attack_move'):
                self.assertNotIn('target',a)
                self.assertEqual(a['cell'],GRID.raw(GRID.percent(a['cell'])))
        return out

    def test_over_mailbox_limit_then_cancel_across_frames(self):
        army = set(range(10,10+32*64+17))
        self.units.extend(unit(i) for i in sorted(army))
        self.say()
        first = self.tick()
        self.assertEqual([len(a['units']) for a in first],[64]*32)
        self.assertTrue(all(a['op']=='attack_move' and a['cell']==GOAL for a in first))
        self.assertEqual(self.tick(0),[])
        second = self.tick()
        self.assertEqual(len(ids(second)),17)
        self.assertCountEqual(ids(first+second),army)
        self.assertEqual(self.p.attack.tally['已见移动或交战'],0)
        self.say('取消全体进攻',2)
        stop = self.tick()
        self.assertTrue(self.p.active)
        stop += self.tick()
        self.assertTrue(all(a['op']=='stop' for a in stop))
        self.assertCountEqual(ids(stop),army)
        self.assertFalse(self.p.active)
        self.assertEqual(self.tick(),[])

    def test_parallel_priority_factory_leaves_31_slots_for_first_wave(self):
        army = set(range(10,10+32*64))
        self.units.extend(unit(i) for i in sorted(army))
        self.say('出个基地车')
        self.say('全体进攻',2)
        first = self.tick()
        self.assertEqual([(a['op'],a.get('product')) for a in first if not a['units']],[('queue','PCV')])
        self.assertEqual(len(ids(first)),31*64)
        self.assertCountEqual(ids(first+self.tick()),army)

    def test_partial_rejection_immediately_retries_only_survivors_and_ignores_late_receipt(self):
        army = {i:unit(i) for i in range(10,150)}
        self.units.extend(army.values())
        self.say()
        first = self.tick()
        frame = self.s['frame']
        self.assertEqual([len(a['units']) for a in first],[64,64,12])
        lost,captured,*survivors = first[1]['units']
        army[lost]['hp'] = 0
        army[captured]['side'] = 2
        receipt = dict(statuses=['Ok','Refused','Ok'])
        self.p.attack.receipt(first,receipt,frame)
        retry = self.tick()
        self.assertCountEqual(ids(retry),survivors)
        self.p.attack.receipt(retry,dict(statuses=['Ok']),self.s['frame'])
        self.p.attack.receipt(first,receipt,frame)
        self.assertEqual(self.tick(),[])
        self.assertEqual(self.p.attack.tally['已见移动或交战'],0)

    def test_reserved_and_noncombat_excluded_and_stale_tactics_cannot_recall_wave(self):
        self.units.extend([unit(3,'E1',deployed=1),unit(4,'HTNK',1),unit(5,'PCV',1),
                           unit(6,'YMIN',1),unit(7,'YENGINEER'),unit(8,'HTK',1,PassengerCount=2),
                           unit(9,'DUNE',side=1),unit(10,hp=0),unit(11,'DISK',1),
                           unit(12,'HTK',1),unit(13,'DUNE',shared=True)])
        old = deepcopy(self.s)
        self.player.groups['9'] = [3,4,6]
        self.player.routes[(3,4)] = 'old route'
        self.player.routes[(6,)] = 'harvest route'
        self.p.reserved.add(12)
        self.say()
        self.assertCountEqual(ids(self.tick()),[3,4,11])
        self.assertEqual(self.player.routes,{(6,):'harvest route'})
        queue = dict(op='queue',product='DUNE',units=[])
        clean,errors = self.p.protect(old,self.s,self.player,[
            dict(op='stop',group='9'),dict(op='stop',units=[11]),queue])
        self.assertEqual(clean,[dict(op='stop',units=[6]),queue])
        self.assertEqual(len(errors),1)
        active = deepcopy(self.s)
        self.say('停止总攻',2)
        self.tick()
        recalled = [dict(op='stop',units=[4])]
        self.assertEqual(self.p.protect(active,self.s,self.player,recalled)[0],[])
        self.assertEqual(self.p.protect(self.s,self.s,self.player,recalled)[0],recalled)

    def test_reinforce_recover_stuck_and_dont_reset_fighting_or_marching(self):
        advancing,firing,stuck,dead = [unit(i) for i in range(3,7)]
        self.units.extend([advancing,firing,stuck,dead])
        self.say()
        self.assertCountEqual(ids(self.tick()),[3,4,5,6])
        advancing.update(cell=[HOME[0]+3,HOME[1]],moving=1)
        firing['target'] = self.enemy['id']
        dead['hp'] = 0
        self.units.append(unit(7,'BASIL',1))
        self.assertEqual(ids(self.tick(16)),[7])
        self.assertEqual(self.p.attack.tally['已见移动或交战'],2)
        self.units[-1]['target'] = self.enemy['id']
        self.assertEqual(ids(self.tick(60)),[5])
        path = [HOME[0]+5,HOME[1]]
        self.s['survey']['terrain'] = [[*path,0,0,0,0,0,1,1,0],
                                        [HOME[0]+6,HOME[1],0,0,0,0,1,1,1,0]]
        self.assertEqual(self.tick(76),[dict(op='attack_move',units=[5],cell=path)])
        stuck.update(cell=path,moving=0)
        self.assertTrue(any(a['cell']==GOAL and 5 in a['units'] for a in self.tick(80)))

    def test_region_only_known_hostile_then_direct_destination_after_capture(self):
        target = unit(4,'GAWEAP',3,LEFT,side=2)
        self.units.extend([unit(3),target])
        self.say('全军出击，往左下角进攻')
        self.assertEqual(self.tick()[0]['cell'],LEFT)
        target['side']=1
        self.assertEqual(self.tick(100)[0]['cell'],GRID.raw([20,80]))
        self.say('全体进攻到[47,51]',2)
        self.assertEqual(self.tick()[0]['cell'],GRID.raw([47,51]))

    def test_lost_sight_allows_march_not_plane_lock_on_memory(self):
        self.units.extend([unit(3),unit(4,'BLIGHT',2,Ammo=6)])
        self.units.remove(self.enemy)
        self.say()
        self.assertEqual(self.tick(),[dict(op='attack_move',units=[3],cell=GOAL)])
        self.enemy['shared']=True
        self.units.append(self.enemy)
        self.assertEqual(self.tick(),[])
        self.enemy['shared']=False
        self.assertEqual(self.tick(),[dict(op='attack',units=[4],target=2)])

    def test_aircraft_wait_for_ammo_flying_vehicles_can_attack_move(self):
        empty = unit(5,'VENOM',2,Ammo=0)
        self.units.extend([unit(3,'BLIGHT',2,Ammo=6),unit(4,'DISK',1),empty,unit(6,'ZEP',1)])
        self.say()
        orders = self.tick()
        self.assertCountEqual(ids([a for a in orders if a['op']=='attack_move']),[4,6])
        self.assertEqual([a for a in orders if a['op']=='attack'],[dict(op='attack',units=[3],target=2)])
        empty['Ammo']=2
        self.assertEqual(self.tick(),[dict(op='attack',units=[5],target=2)])

    def test_bombers_wait_for_ground_contact_and_return_flight(self):
        self.units.remove(self.enemy)
        jet=unit(3,'BLIGHT',2,Ammo=6)
        self.units.extend([jet,unit(4,'ZEP',1,GOAL,side=2),unit(5,'VENOM',2,GOAL,side=2)])
        self.say()
        self.assertEqual(self.tick(),[])
        self.units.append(self.enemy)
        jet['mission']=12
        self.assertEqual(self.tick(),[])
        jet['mission']=2
        self.assertEqual(self.tick(),[dict(op='attack',units=[3],target=2)])

    def test_navy_waits_for_observed_unblocked_water_or_visible_ship(self):
        self.units.extend([unit(3,'DRED',1),unit(4,'YTNK',1)])
        self.say()
        self.assertEqual(self.tick(),[dict(op='attack_move',units=[4],cell=GOAL)])
        water=[GOAL[0]-7,GOAL[1]]
        self.s['survey']['terrain']=[[*water,0,0,0,0,0,0,0,1],
                                     [*GOAL,0,0,0,0,0,1,1,0],
                                     [GOAL[0]-1,GOAL[1],0,0,0,0,1,0,0,1]]
        self.assertEqual(self.tick(),[dict(op='attack_move',units=[3],cell=water)])
        self.units.remove(self.enemy)
        self.units.append(unit(5,'AKULA',1,water,side=2))
        self.say('全体进攻',2)
        self.assertIn(dict(op='attack',units=[3],target=5),self.tick())

    def test_retreat_only_current_survivors_not_reinforcements(self):
        self.units.extend([unit(3),unit(4),unit(5,'PCV',1)])
        self.say()
        self.tick()
        self.units[3]['side']=2
        self.units.append(unit(6))
        self.say('全军撤退',2)
        self.assertEqual(self.tick(),[dict(op='move',units=[3],cell=HOME)])
        self.assertFalse(self.p.active)
        self.assertEqual(self.tick(),[])

    def test_empty_army_wait_then_new_unit_or_expiry(self):
        self.units.append(unit(3,'YMIN',1))
        self.say()
        self.assertEqual(self.tick(),[])
        self.assertTrue(self.p.active)
        self.units.append(unit(4))
        self.assertEqual(ids(self.tick()),[4])
        self.units.pop()
        self.assertEqual(self.tick(),[])
        self.assertFalse(self.p.active)
        self.say('全体进攻',2)
        self.assertEqual(self.tick(),[])
        self.assertEqual(self.tick(1000),[])
        self.assertFalse(self.p.active)

    def test_no_contacts_uses_only_frontier_and_obeys_seat_lock(self):
        self.units[:] = [self.units[0],unit(3)]
        self.p = Priority(GRID)
        frontier = [HOME[0]+8,HOME[1]]
        self.s['survey'] = dict(stride=8,explored=[HOME],unknown=[GOAL,frontier])
        self.say()
        self.s['locked']=True
        self.assertEqual(self.tick(),[])
        self.s['locked']=False
        self.assertEqual(self.tick(),[dict(op='attack_move',units=[3],cell=frontier)])
        self.tick(5500)
        self.assertFalse(self.p.active)

    def test_not_an_order_or_not_a_retreat(self):
        self.units.append(unit(3))
        for text in ('为什么没全体进攻？','敌人全军出击','如果全体进攻就会输',
                     '我没让你全体进攻','不是让你全军出击'):
            with self.subTest(text=text):
                p=Priority(GRID)
                p.receive(1,text,self.s)
                self.assertFalse(p.active)
        self.say('不要全体进攻')
        self.assertTrue(self.p.standing.hold)
        self.assertEqual(self.tick(),[dict(op='stop',units=[3])])
        for text in ('别回防','不要撤退','现在不回防','别取消全体进攻'):
            with self.subTest(text=text):
                self.p=Priority(GRID)
                self.say()
                self.assertEqual(ids(self.tick()),[3])
                self.say(text,2)
                self.assertEqual(self.tick(),[])
                self.assertTrue(self.p.active)


if __name__=='__main__':
    unittest.main()
