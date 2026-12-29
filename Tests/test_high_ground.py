"""Sparse survey observations must not be treated as line-of-fire proof."""
from unittest import TestCase

from battle_map import Grid
from high_ground import HighGround,approach,opportunity


def unit(i,t,x,y,kind=0,side=0,**kw):
    return dict(dict(id=i,type=t,cell=[x,y],kind=kind,side=side,hp=100,max=100,
                     moving=0,mission=5,target=None,TargetInRange=0),**kw)


def tile(x,y,height,zone=2):
    return [x,y,0,height,0,0,0,1,1,0,zone]


class HighGroundTests(TestCase):
    def setUp(self):
        self.target=unit(10,'NAPOWR',105,100,kind=3,side=2)
        self.own={i:unit(i,'DUNE',96,100) for i in (1,2,3,4)}
        self.rows=[tile(106,100,2),tile(100,100,6),tile(96,100,6)]
        self.s=dict(session='test',frame=100,house=1,seat='ally',
                    bot=dict(active=True,slot=2,human_house=0,domains=15),
                    objects=[self.target,*self.own.values()],
                    survey=dict(terrain=self.rows,frame=96,stride=4))
        self.h=HighGround()

    def tick(self,step=8,limit=8,ids=None):
        self.s['frame']+=step
        return self.h.orders(self.s,self.target,self.own,self.own if ids is None else ids,limit)

    def test_use_short_revealed_side_step_then_verify_live_lock(self):
        a,held=self.tick()
        self.assertEqual(a,[dict(op='move',units=[1],cell=[100,100])])
        self.assertEqual(held,{1})
        self.h.receipt(a,dict(statuses=['Ok']),self.s['frame'])
        self.assertEqual(self.tick(),([],{1}))
        self.own[1]['cell']=[100,100]
        b,held=self.tick()
        self.assertEqual(b,[dict(op='attack',units=[1],target=10)])
        self.h.receipt(b,dict(statuses=['Ok']),self.s['frame'])
        self.assertEqual(self.h.summary()['已锁定且在射程内'],0)
        self.own[1].update(target=10,TargetInRange=1)
        self.assertEqual(self.tick(),([],{1}))
        self.assertEqual(self.h.summary()['已锁定且在射程内'],1)
        self.own[1].update(moving=1,target=None,TargetInRange=0)
        self.assertNotIn(1,self.tick()[1])

    def test_stalled_lost_foe_refusal_and_player_handoff(self):
        a,held=self.tick()
        self.h.receipt(a,dict(statuses=['Refused']),self.s['frame'])
        self.assertFalse(self.h.summary())
        self.assertNotIn(1,self.tick(56)[1])
        self.assertNotIn(2,self.tick(88)[1])
        self.h=HighGround()
        self.assertEqual(self.tick()[1],{1})
        self.assertNotIn(1,self.tick(ids={2,3,4})[1])
        self.s['objects'].remove(self.target)
        self.assertEqual(self.tick(),([],set()))

    def test_bad_zone_bridge_blocked_fog_airborne_and_zero_budget(self):
        for idx,value in [(3,2),(5,1),(6,1),(7,0),(10,None),(10,65535),(10,1)]:
            self.setUp()
            self.rows[1][idx]=value
            self.assertEqual(self.tick(),([],set()),(idx,value))
        self.setUp()
        self.assertEqual(self.tick(limit=0),([],set()))
        self.assertEqual(self.tick(ids={1,2}),([],set()))
        self.target['shared']=True
        self.assertFalse(opportunity(self.s))
        self.assertEqual(self.tick(),([],set()))
        self.target['shared']=False
        self.s['objects'].append(unit(42,'NAPOWR',102,100,3))
        self.assertFalse(opportunity(self.s))
        self.s['objects'].pop()
        for u in self.own.values():
            u.update(type='BASIL',kind=1)
        self.assertFalse(opportunity(self.s))

    def test_no_added_range_or_unseen_terrain(self):
        self.rows[1]=tile(97,100,9)
        self.rows[2]=tile(94,100,9)
        self.assertFalse(opportunity(self.s))
        self.assertEqual(self.tick(),([],set()))
        self.rows.pop(0)
        self.assertFalse(opportunity(self.s))
        self.setUp()
        self.s['frame']+=300
        self.assertFalse(opportunity(self.s))

    def route(self):
        grid=Grid(126,4,3,118,110)
        for u in self.own.values():
            u['cell']=[80,100]
        self.rows[:]=[tile(x,100,6) for x in range(80,125,4)]+[tile(100,108,3)]
        self.s['objects']=[*self.own.values(),unit(20,'E2',100,107,side=2)]
        hint=opportunity(self.s,grid)
        self.assertEqual(hint['高地候选'],grid.percent((100,100)))
        return lambda goal=(124,100):approach(self.s,grid,(80,100),goal,hint)

    def test_only_verified_waypoints_on_the_selected_front(self):
        route=self.route()
        self.assertEqual(route(),(100,100))
        self.rows.extend(tile(80,y,6) for y in range(104,145,4))
        self.assertIsNone(route((80,144)))
        self.s['objects'][-1]['cell']=[100,116]
        self.assertIsNone(route())
        self.s['objects'][-1]['cell']=[100,107]
        self.s['frame']+=300
        self.assertIsNone(route())

    def test_refuse_lost_corridor_or_impassable_high_ground(self):
        for index in (3,5,7):
            for field,value in ((3,9),(5,1),(6,1),(7,0),(8,0),(10,65535),(10,1)):
                route=self.route()
                self.rows[index][field]=value
                self.assertIsNone(route(),(index,field,value))
            route=self.route()
            self.rows.pop(index)
            self.assertIsNone(route())
        route=self.route()
        self.s['survey']['stride']=8
        self.assertIsNone(route())

    def test_dont_disturb_assault_when_finishing_or_already_engaged(self):
        self.target['hp']=28
        self.assertFalse(self.tick()[0])
        self.target['hp']=100
        for u in self.own.values():
            u.update(target=10,TargetInRange=1)
        self.assertFalse(self.tick()[0])

    def test_snow_survey_infantry_group_and_candidate_not_teleport(self):
        # F59368, 20261228-131310. Actual sparse slope and infantry cells.
        self.rows[:]=[tile(186,118,4),tile(186,122,4),tile(190,126,6),tile(190,130,7)]
        self.target['cell']=[181,116]
        self.s['objects'].extend([unit(11,'E2',186,120,side=2),unit(12,'E2',185,120,side=2)])
        grid=Grid(126,4,3,118,110)
        hint=opportunity(self.s,grid)
        self.assertEqual(hint['高地候选'],grid.percent([190,126]))
        self.assertEqual(hint['估计高差'],2)
        self.assertEqual(hint['目标附近步兵数'],2)
        self.assertFalse(self.tick()[0])
        for u in self.own.values():
            u.update(cell=[190,130])
        self.assertEqual(self.tick(48)[1],{1})
        self.own[1]['cell']=[190,126]
        self.assertEqual(self.tick()[0],[dict(op='attack',units=[1],target=11)])
