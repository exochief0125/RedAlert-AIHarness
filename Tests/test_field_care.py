"""Field logistics from local skirmish snapshots. Never sends a game command."""
import unittest
from field_care import FieldCare
from field_command import FieldCommand
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from test_strike_wave import GRID, obj


def idle(i=1,t='YACNST',**kw):
    return obj(i,t,3,**dict(dict(hp=80,can_repair=True,repairing=False),**kw))


class CareTests(unittest.TestCase):
    def setUp(self):
        self.c=FieldCare()
        self.s=dict(frame=100,session='match',house=1,seat='ally',objects=[],
                    bot=dict(active=True,slot=2,domains=15,human_house=0),money=1500)

    def tick(self,dt=32,**kwargs):
        self.s['frame']+=dt
        self.c.observe(self.s)
        return self.c.advance(self.s,**kwargs)

    def test_toggle_requires_both_verified_wrench_fields(self):
        self.s['objects']=[idle(1,repairing=True),idle(2,can_repair=False),idle(3,shared=True),
            idle(4,side=1),idle(5,hp=300),idle(6,hp=0),idle(7,constructing=1),
            idle(8,mission=18),obj(9,'NACNST',3,hp=30),idle(10,repairing=None)]
        self.assertEqual(self.tick(),[])
        self.assertEqual(self.c.summary()['实测维修中'],1)

    def test_repair_wont_switch_itself_off_or_repeat_before_state_advances(self):
        yard=idle()
        self.s['objects']=[yard]
        batch=self.tick()
        self.assertEqual(batch,[dict(op='repair',units=[1])])
        self.c.receipt(batch,{'statuses':['Ok']},self.s['frame'])
        self.assertEqual(self.c.summary()['实测维修中'],0)
        self.assertFalse(self.tick())
        yard['repairing']=True
        self.assertFalse(self.tick(480))
        self.assertEqual(self.c.summary()['实测维修中'],1)
        yard.update(hp=300,repairing=False)
        self.assertFalse(self.tick())
        self.assertFalse(self.c.summary())

    def test_repair_respects_funds_and_current_player_orders(self):
        self.s['objects']=[idle(2,'YAPOWR',hp=10),idle()]
        self.s['_player_reserve']=50
        self.assertFalse(self.tick())
        self.s['_player_reserve']=0
        self.s['commitments']=[dict(balance=400,tail=[['DUNE',1050]])]
        self.assertFalse(self.tick())
        self.s['commitments']=[]
        self.s['money']=380
        self.assertEqual(self.tick()[0]['units'],[1])
        self.assertFalse(self.tick(220,orders=[dict(op='sell',units=[2])],protected={1}))

    def test_support_matches_injury_and_prioritizes_elite(self):
        self.s['objects']=[obj(1,'AMEDIC',can_heal=True),obj(2,'REJU',1,can_heal=True),
               obj(3,'E2',hp=50),obj(4,'E1',hp=250,Experience=200),obj(5,'MARA',1,hp=40)]
        got=self.tick()
        self.assertEqual(got,[dict(op='heal',units=[1],target=4),dict(op='heal',units=[2],target=5)])
        self.assertEqual(self.c.reserved,{1,2,4,5})
        self.c.receipt(got,dict(statuses=['Ok','Ok']),self.s['frame'])
        self.assertEqual(self.c.summary()['照护期间实测恢复满血'],0)
        self.assertFalse(self.tick())
        self.s['objects'][3]['hp']=300
        self.assertFalse(self.tick(limit=0))
        self.assertEqual(self.c.summary()['照护期间实测恢复满血'],1)
        self.assertEqual(self.c.reserved,{2,5})

    def test_gunner_cannot_attempt_treatment_on_model_guess(self):
        h=obj(1,'FV',1,PassengerCount=1)
        self.s['objects']=[h,obj(2,'HTNK',1,hp=150),obj(3,'NMIN',1,can_heal=True)]
        self.assertFalse(self.tick())
        h['can_heal']=True
        got=self.tick()
        self.assertEqual(got,[dict(op='heal',units=[1],target=2)])
        self.c.receipt(got,dict(statuses=['Unsupported']),self.s['frame'])
        self.assertFalse(self.c.reserved)
        self.assertFalse(self.tick())
        self.assertTrue(self.tick(240))

    def test_no_pull_from_combat_or_assignments(self):
        self.s['objects']=[obj(1,'SDRN',1,can_heal=True),obj(2,'HTNK',1,hp=40),
                           obj(3,'HTNK',1,hp=1,bunker_id=6),obj(4,'HTNK',1,hp=1,moving=1),
                           obj(5,'HTNK',1,hp=1,target=9),obj(6,'HTNK',1,hp=1,shared=True)]
        self.assertFalse(self.tick(protected={2}))
        self.assertFalse(self.tick(orders=[dict(op='enter',units=[2],target=48)]))
        self.assertTrue(self.tick())
        self.assertFalse(self.tick(protected={2}))
        self.assertFalse(self.c.reserved)

    def test_depot_and_critical_veteran_fallback(self):
        home=obj(3,'NACNST',3,cell=[113,90])
        p=obj(4,'APOC',1,hp=30,Rank=2)
        self.s['objects']=[home,p,obj(5,'NADPT',3)]
        self.assertEqual(self.tick(),[dict(op='enter',units=[4],target=5)])
        self.s['objects']=[home,p]
        self.assertEqual(self.tick(),[dict(op='move_to_object',units=[4],target=3)])
        self.s['session']='reset'
        self.s['objects'].append(obj(6,'DUNE',side=2,cell=[105,90]))
        self.assertFalse(self.tick())
        self.assertFalse(self.c.reserved)

    def test_out_of_ammo_or_no_progress_releases_repair_pair(self):
        helper=obj(1,'REJU',1,Ammo=0,can_heal=True)
        self.s['objects']=[helper,obj(2,'MARA',1,hp=40)]
        self.assertFalse(self.tick())
        helper['Ammo']=8
        self.assertTrue(self.tick())
        self.assertFalse(self.tick(340))
        self.assertFalse(self.c.reserved)

    def test_locked_and_full_mailbox(self):
        self.s['objects']=[idle()]
        self.assertFalse(self.tick(orders=[dict(op='stop',units=[3])]*32))
        self.s['locked']=True
        self.assertFalse(self.tick())
        self.s.update(locked=False,seat='player')
        self.assertFalse(self.tick())

    def test_integrated_orders_survive_army_dispatch_and_yield_to_player(self):
        s=self.s
        s.update(power=[500,200],factories={},buildable=[],commitments=[],survey={})
        s['objects']=[idle(),obj(3,'AMEDIC',can_heal=True),obj(4,'E1',hp=100)]
        field,p,bot=FieldCommand(GRID),Priority(GRID),BotPlayer()
        def step():
            s['frame']+=40
            p.publish(s)
            field.observe(s,p)
            return field.advance(s,p,bot,None,MissionMemory(),[],set())
        batch=step()
        self.assertIn(dict(op='repair',units=[1]),batch)
        self.assertIn(dict(op='heal',units=[3],target=4),batch)
        self.assertTrue({3,4}<=field.protected)
        field.receipt(batch,dict(statuses=['Ok']*len(batch)),s['frame'])
        p.reserved.add(4)
        s['objects'][0]['repairing']=True
        self.assertFalse([a for a in step() if a['op'] in ('heal','repair')])
        self.assertFalse(field.support.care.reserved)
        self.assertEqual(s['support']['战地维修']['实测维修中'],1)
