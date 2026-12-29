"""Offline mailbox tests. No game, model, assigned starts or hidden objects."""
import unittest
from math import dist

from field_command import FieldCommand
from ground_probe import GroundProbe
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from start_scout import Search
from test_force_plan import seat
from test_strike_wave import obj,GRID,HOME,GOAL


SITE=tuple(GOAL)
OTHER=(162,117)


def snapshot():
    s=seat()
    s.update(frame=8016,superweapons=[])
    s['objects'].extend(obj(i,'HARP' if i%2 else 'INIT') for i in range(10,42))
    return s


class EscortTests(unittest.TestCase):
    def setUp(self):
        self.s=snapshot()
        self.search=Search((tuple(HOME),SITE,OTHER))
        self.task=GroundProbe()
        self.dispatch(2176)
        self.dispatch(5448)

    def dispatch(self,frame,status='Ok',air=False,site=SITE):
        self.s['frame']=frame
        self.search.observe(self.s)
        self.task.observe(self.s,self.search)
        self.search.send(site,air=air)
        self.task.receipt([dict(op='move',cell=list(site),units=[10])],
                          dict(statuses=[status]),frame,self.search)

    def tick(self,frame=8016,busy=(),orders=(),limit=1,paused=False,claimed=()):
        self.s['frame']=frame
        self.search.observe(self.s)
        self.task.observe(self.s,self.search,paused,claimed)
        return self.task.advance(self.s,self.search,[HOME],set(busy),orders,limit)

    def ack(self,orders,status='Ok'):
        self.task.receipt(orders,dict(statuses=[status]),self.s['frame'],self.search)

    def test_only_two_distinct_accepted_solo_probes_after_the_grace_period(self):
        self.task=GroundProbe()
        self.dispatch(1800,status='Denied')
        self.dispatch(2400,air=True)
        self.dispatch(3000)
        self.dispatch(3000)
        self.assertFalse(self.tick())
        self.dispatch(8200)
        self.assertFalse(self.tick(8300))
        self.assertTrue(self.tick(9300))
        self.assertFalse(self.tick(240))
        self.assertFalse(self.task.reserved)
        self.assertFalse(self.task.solo)

    def test_missing_evidence_or_permission_never_starts(self):
        self.assertFalse(self.tick(7000))
        self.assertFalse(self.tick(limit=0))
        self.assertFalse(self.tick(paused=True))
        self.s['locked']=True
        self.assertFalse(self.tick())
        self.s['locked']=False
        self.s['survey']={'explored':[GOAL]}
        self.assertFalse(self.tick())
        self.assertFalse(self.task.reserved)

    def test_four_countries_field_mixed_teams_when_available(self):
        for a,b in [('INIT','HARP'),('E1','GGI'),('E2','FLAKT'),('KNIGHT','COVE')]:
            with self.subTest(a=a,b=b):
                self.setUp()
                for u in self.s['objects'][2:]:
                    u['type']=a if u['id']%2 else b
                orders=self.tick()
                self.assertEqual(orders,[dict(op='move',cell=GOAL,units=sorted(self.task.reserved))])
                self.assertEqual(len(self.task.reserved),4)
                self.assertEqual(set(self.task.members.values()),{a,b})
                self.assertFalse(self.search.sites)
                self.assertNotIn(SITE,self.search.checked)

    def test_only_free_ground_fighters_with_a_local_reserve(self):
        for i,t in enumerate(('PCV','YMIN','DRIL','HTK','YENGINEER','YURI','DISK','SCAV','FOX','DUNE'),100):
            self.s['objects'].append(obj(i,t,1))
        for i,k in enumerate(('bunker_id','target','moving','destination','PassengerCount','Storage',
                              'constructing','shared','deployed','TargetInRange','MindControlled'),10):
            next(u for u in self.s['objects'] if u['id']==i)[k]=1
        self.assertFalse(self.tick(busy=range(22,42)))
        orders=self.tick(8200,busy={21,22},orders=[dict(op='enter',target=23,units=[24])])
        self.assertTrue(orders)
        self.assertTrue(self.task.reserved<=set(range(25,42)))
        self.assertTrue(self.task.reserved.isdisjoint({21,22,23,24}))
        claimed={min(self.task.reserved)}
        self.assertFalse(self.tick(8208,claimed=claimed))
        self.assertFalse(self.task.reserved)

    def test_home_pressure_or_known_production_blocks_detachment(self):
        self.s['objects'].extend(obj(100+i,'E2',side=2) for i in range(4))
        self.assertFalse(self.tick())
        self.s['objects']=self.s['objects'][:-4]
        self.s['objects'].append(obj(101,'NACNST',3,GOAL,side=2))
        self.assertFalse(self.tick(8216))
        self.assertFalse(self.task.solo)

    def test_air_or_raven_take_precedence_and_alternate_marker_remains_available(self):
        self.s['superweapons']=[dict(type='RavenSpecial',ready=True)]
        self.search.checked[OTHER]=1200
        self.assertFalse(self.tick())
        self.s['superweapons']=[]
        self.assertFalse(self.tick(8200,orders=[dict(op='move',cell=GOAL,units=[100])]))
        self.dispatch(8224,air=True)
        self.assertFalse(self.tick(9400))
        self.search.checked.clear()
        self.assertTrue(self.tick(10500))
        self.assertEqual(self.search.priority(air=True),OTHER)
        self.assertEqual(self.search.priority(),OTHER)

    def test_flank_then_confirm_with_native_move_without_chasing_one_enemy(self):
        self.s['survey']={'terrain':[[120,108,0,2,0,0,1,1,1],[124,106,0,2,0,0,0,1,1]]}
        orders=self.tick()
        self.assertEqual(orders[0]['cell'],[124,106])
        self.ack(orders)
        self.s['objects'].append(obj(100,'E2',side=2))
        self.assertFalse(self.tick(8032))
        for u in self.s['objects']:
            if u['id'] in self.task.reserved:
                u['cell']=[124,106]
        second=self.tick(8120)
        self.assertEqual(second,[dict(orders[0],cell=GOAL)])
        self.ack(second)
        self.assertFalse(self.tick(8160))
        self.s['objects'].append(obj(106,'NAWEAP',3,GOAL,side=2))
        back=self.tick(8200)
        self.assertLess(dist(back[0]['cell'],HOME),6)
        self.ack(back)
        self.assertFalse(self.task.reserved)
        self.assertTrue(self.search.sites)
        self.assertNotIn(SITE,self.search.checked)

    def test_rejection_or_timeout_never_confirms_a_marker(self):
        orders=self.tick()
        self.ack(orders,'Rejected')
        self.assertFalse(self.task.reserved)
        self.assertIsNone(self.search.ground_goal)
        self.assertFalse(self.tick(8100))
        self.assertTrue(self.tick(9400))
        self.assertFalse(self.tick(9700))
        self.assertFalse(self.task.reserved)
        self.assertNotIn(SITE,self.search.checked)
        self.assertFalse(self.search.sites)

    def test_stuck_group_returns_once_or_yields_to_player_without_retargeting(self):
        self.ack(self.tick())
        self.assertFalse(self.tick(8150))
        back=self.tick(8320)
        self.assertEqual(back[0]['op'],'move')
        self.assertLess(dist(back[0]['cell'],HOME),6)
        self.ack(back)
        self.assertFalse(self.task.reserved)
        self.ack(self.tick(9700))
        self.assertFalse(self.tick(9750,paused=True))
        self.assertFalse(self.task.reserved)

    def test_field_owns_the_team_separately_from_solo_scout_indexes(self):
        field=FieldCommand(GRID)
        priority=Priority(GRID)
        player=BotPlayer()
        field.search=Search((tuple(HOME),SITE))
        for frame in (2176,5448,8016):
            self.s['frame']=frame
            priority.publish(self.s)
            field.observe(self.s,priority)
            scouts=[]
            orders=field.advance(self.s,priority,player,None,MissionMemory(),[],scouts)
            field.receipt(orders,dict(statuses=['Ok']*len(orders)),frame)
            if frame<8016:
                self.assertEqual(len(scouts),1)
                self.assertFalse(field.probe.reserved)
        self.assertFalse(scouts)
        self.assertEqual(len(field.probe.reserved),4)
        self.assertTrue(field.probe.reserved<=field.protected)
        self.assertTrue(field.probe.reserved.isdisjoint(field.wave.members))
        self.assertEqual(self.s['forces']['结伴侦察']['人数'],4)
        self.assertFalse(field.screen(self.s,[dict(op='stop',units=sorted(field.probe.reserved))],[],player)[0])


if __name__=='__main__':
    unittest.main()
