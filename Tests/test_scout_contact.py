"""Reconnaissance from initial order through live contacts and ACKs."""
import unittest
from types import SimpleNamespace

from player_priority import Priority
from production import BotPlayer
from scout_contact import Recon
from test_raid_task import Raid,GOAL as RAID_GOAL

GOAL=[72,32]


def obj(i,t,x,side=2,kind=0,**attrs):
    return dict(dict(id=i,type=t,kind=kind,side=side,hp=125,max=125,cell=[x,32],
                     moving=1,target=None,deployed=0,Ammo=-1),**attrs)


def move(ids,goal=GOAL):
    return dict(op='move',units=ids,cell=goal)


class Contact(unittest.TestCase):
    def setUp(self):
        self.c=Recon()
        self.u=obj(1,'INIT',30,0,hp=150,max=150)
        self.s=dict(frame=100,objects=[self.u])
        self.units=self.s['objects']

    def tick(self,orders=None,ix=None,**kwargs):
        if orders is None:
            orders=[]
        self.s['frame']+=8
        scouts=[] if ix is None else ix
        self.c.batch(self.s,orders,scouts,**kwargs)
        self.c.receipt(orders,dict(statuses=['Ok']*len(orders)),self.s['frame'])
        self.assertLessEqual(len(orders),32)
        return orders

    def start(self):
        return self.tick([move([1])],[0])

    def test_short_fight_then_resume_goal_without_repeating(self):
        self.start()
        self.u['cell']=[40,32]
        self.units.append(obj(8,'E2',45))
        self.assertEqual(self.tick(),[dict(op='attack',target=8,units=[1])])
        self.u.update(target=8,moving=0)
        self.assertEqual(self.tick(),[])
        self.units.pop()
        self.u.update(target=None)
        self.assertEqual(self.tick(),[move([1])])
        self.assertFalse(self.tick())

    def test_nearby_real_members_only(self):
        self.units.extend([obj(2,'INIT',31,0),obj(8,'E2',34),obj(9,'E2',35)])
        self.assertEqual(self.tick([move([1,2])],[0])[0]['op'],'attack')
        self.setUp()
        self.units.extend([obj(2,'INIT',12,0),obj(8,'E2',34),obj(9,'E2',35)])
        commands=self.tick([move([1,2])],[0])
        self.assertIn(dict(op='stop',units=[1]),commands)
        self.assertIn(move([2]),commands)

    def test_cannot_lock_shared_ally_civilian_or_reserved(self):
        for enemy in (obj(7,'E2',33,shared=1),obj(7,'E2',33,1),obj(7,'E2',33,3),
                      obj(7,'E2',33),obj(7,'NACNST',33,2,3),obj(7,None,33)):
            with self.subTest(enemy):
                self.setUp()
                self.units.append(enemy)
                self.assertFalse(any(a['op']=='attack' for a in
                    self.tick([move([1])],[0],avoid={7} if enemy==obj(7,'E2',33) else set())))

    def test_no_blind_charge_into_counter_or_elite(self):
        for enemy in (obj(8,'HTNK',35,2,1),obj(8,'SHK',34,hp=270,max=270),
                      obj(8,'TANY',35),obj(8,'DESO',35),obj(8,'TESLA',38,2,3)):
            with self.subTest(enemy):
                self.setUp()
                self.units.append(enemy)
                self.assertEqual(self.start(),[dict(op='stop',units=[1])])

    def test_scout_dog_bites_straggler_not_distant_infantry_or_other_dogs(self):
        for t,x,verb in [('E2',32,'attack'),('E2',35,'stop'),('YDOG',31,'stop')]:
            self.setUp()
            self.u.update(type='ADOG',hp=75,max=75)
            self.units.append(obj(7,t,x))
            self.assertEqual(self.start()[0]['op'],verb)

    def test_do_not_volunteer_noncombatants_or_unloaded_weapons(self):
        for attrs in [dict(Ammo=0),dict(type='YENGINEER'),dict(type='YMIN',kind=1),
                      dict(type='HTK',kind=1,PassengerCount=2),dict(hp=34)]:
            self.setUp()
            self.u.update(attrs)
            self.units.append(obj(7,'E2',34))
            self.assertEqual(self.start()[0]['op'],'stop')

    def test_cut_native_dog_chase_after_arrival(self):
        self.u.update(type='ADOG')
        self.start()
        self.u.update(cell=list(GOAL),moving=0)
        self.tick()
        self.u.update(cell=[74,32],moving=1,target=8,destination=[82,32])
        self.units.extend([obj(8,'YDOG',81),obj(9,'YDOG',80)])
        self.assertEqual(self.tick(),[move([1],[30,32])])

    def test_break_off_reinforcements_damage_or_escaping_target(self):
        for scenario in ('tower','damage','chase','reinforce','stall'):
            self.setUp()
            self.start()
            self.u['cell']=[40,32]
            self.units.append(obj(8,'E2',44))
            self.assertEqual(self.tick()[0]['op'],'attack')
            self.u.update(target=8,moving=0)
            if scenario=='tower':
                self.units.append(obj(9,'TESLA',50,2,3))
            if scenario=='damage':
                self.u.update(hp=40)
            if scenario=='chase':
                self.units[-1].update(cell=[53,32])
            if scenario=='reinforce':
                self.units.append(obj(10,'E2',45))
            if scenario=='stall':
                self.s['frame']+=110
            self.assertEqual(self.tick(),[move([1],[30,32])],scenario)

    def test_fallback_uses_only_revealed_safe_ground(self):
        self.s['survey']=dict(explored=[[21,32],[19,32]],
            terrain=[[x,32,0,0,0,0,int(x==19),1,1,0] for x in [18,19,21]])
        self.units.append(obj(8,'TESLA',39,2,3))
        self.assertEqual(self.start(),[move([1],[21,32])])

    def test_full_batch_and_refusal_retry_even_when_moving(self):
        self.start()
        self.u.update(cell=[40,32])
        self.units.append(obj(8,'TESLA',49,2,3))
        self.assertEqual(len(self.tick([dict(op='queue',units=[],product='E2')]*32)),32)
        out=[]
        self.s['frame']+=8
        self.c.batch(self.s,out,[])
        self.assertEqual(out,[move([1],[30,32])])
        self.c.receipt(out,dict(statuses=['Refused']),self.s['frame'])
        self.assertEqual(self.tick(),out)
        self.assertFalse(self.tick())

    def test_scout_index_not_reused_for_attack_or_retreat(self):
        for e in [obj(8,'E2',34),obj(8,'TESLA',38,2,3)]:
            self.setUp()
            self.units.append(e)
            q=dict(op='queue',units=[],product='INIT')
            ix=[1]
            out=self.tick([q,move([1])],ix)
            self.assertEqual(out[0],q)
            self.assertFalse(ix)
            self.assertIn(out[1]['op'],('stop','attack'))

    def test_new_orders_priority_and_no_reuse_of_dead_id(self):
        self.start()
        self.units.append(obj(8,'E2',34))
        self.assertEqual(self.tick([move([1],[35,35])]),[move([1],[35,35])])
        self.assertFalse(self.c.members)
        self.start()
        self.u['type']='HTNK'
        self.assertFalse(self.tick())
        self.assertFalse(self.c.members)
        self.assertFalse(self.tick([move([1])],[0],reserved={1}))

    def test_old_stop_consumed_and_new_stop_survives_full_batch(self):
        p=Priority(None)
        player=BotPlayer()
        p.latest_assault=(1,'stop')
        self.c.drive(self.s,[],[],p,player,None)
        self.assertEqual(self.start(),[move([1])])
        p.latest_assault=(2,'stop')
        self.c.drive(self.s,[dict(op='queue',units=[],product='E2')]*32,[],p,player,None)
        self.assertEqual(self.tick(),[dict(op='stop',units=[1])])
        self.assertFalse(self.c.members)

    def test_reserved_scout_does_not_shift_micro_receipt(self):
        micro=SimpleNamespace(pending={1:'squad'})
        second=dict(op='attack_move',units=[50],cell=GOAL)
        out=self.tick([move([1]),second],[0],reserved={1},micro=micro)
        self.assertEqual(out,[second])
        self.assertEqual(micro.pending,{0:'squad'})

    def test_engineer_party_only_arms_its_advance_scout(self):
        r=Raid()
        r.units.remove(r.enemy)
        r.s['survey']=dict(unknown=[RAID_GOAL])
        self.assertEqual(r.tick(),[move([9],RAID_GOAL)])
        x,y=r.get(9)['cell']
        e=obj(8,'E2',x+3,hp=60)
        e['cell'][1]=y
        r.units.append(e)
        self.assertEqual(r.tick(),[dict(op='attack',units=[9],target=8)])
        r.units.remove(e)
        self.assertEqual(r.tick(),[move([9],RAID_GOAL)])
