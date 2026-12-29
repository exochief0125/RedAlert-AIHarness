"""The native factory wing never orbits an unknown cell or steals a player mission."""
import unittest

from field_command import FieldCommand
from player_priority import Priority
from test_force_plan import seat
from test_strike_wave import obj,GRID,HOME,GOAL
from wing_support import WingSupport,eligible


class FactoryWings(unittest.TestCase):
    def setUp(self):
        self.s=seat()
        self.p=Priority(GRID)
        self.f=FieldCommand(GRID,mass=True)
        self.w=WingSupport()

    def planes(self,code='ZEP',count=5):
        group=[obj(i,code,1,HOME) for i in range(10,10+count)]
        self.s['objects']+=group
        return group

    def enemy(self,t='GACNST',at=GOAL,i=900,kind=3,**extra):
        u=obj(i,t,kind,at,side=2,owner=7,**extra)
        self.s['objects'].append(u)
        return u

    def tick(self,orders=(),limit=4):
        self.s['frame']+=16
        return self.w.advance(self.s,self.p,self.f,orders,limit)

    def test_legality_real_mo_rules(self):
        for t in 'COMA THOR SCHP WOLF ZEP BASIL DISK BUZZ COND VIPER QUETZ'.split():
            self.assertTrue(eligible(t),t)
        for t in 'DIVER SHAD SALA HURR EDRN CRYO REJU SCHPAI AITHOR DRACOD GOTTER HARV APHH V3 QUAD NONEXISTENT'.split():
            self.assertFalse(eligible(t),t)

    def test_command_lock_acks_and_player_hold(self):
        group=self.planes()
        e=self.enemy()
        batch=self.tick()
        self.assertEqual(batch,[dict(op='attack',units=[10,11,12,13,14],target=e['id'])])
        self.w.receipt(batch,{'statuses':['Ok']},self.s['frame'])
        for u in group:u.update(moving=1,mission=1,target=e['id'])
        self.enemy('GAWEAP',HOME,901)
        self.s['frame']+=300
        self.assertFalse(self.tick())
        self.assertEqual(self.w.reserved,{10,11,12,13,14})
        self.p.receive(1,'别急着上，等我命令',self.s)
        self.assertFalse(self.tick())
        self.assertFalse(self.w.reserved)

    def test_retry_after_rejection_or_missing_ack(self):
        wing=self.planes('BASIL',4)
        self.enemy('GAWEAP')
        batch=self.tick()
        self.assertTrue(batch)
        self.w.receipt(batch,{'statuses':['Refused']},self.s['frame'])
        self.assertFalse(self.w.reserved)
        wing[0]['hp']=0
        self.assertFalse(self.tick())
        batch=self.tick()
        self.assertEqual(batch[0]['units'],[11,12,13])
        self.w.receipt(batch,{},self.s['frame'])
        self.assertFalse(self.w.reserved)

    def test_no_shared_invulnerable_allied_fake_or_low_value_bombing(self):
        self.planes()
        e=self.enemy(shared=True)
        self.enemy('E1',HOME,901,0)
        self.assertFalse(self.tick())
        e.update(shared=False,iron_curtain_frames=10)
        self.assertFalse(self.tick())
        e.update(iron_curtain_frames=0)
        self.assertTrue(self.tick())
        e['side']=1
        self.assertFalse(self.tick())
        self.assertFalse(self.w.reserved)

    def test_holds_for_group_ignores_granted_moves_and_stale_hover_flag(self):
        team=self.planes('WOLF',4)
        self.enemy('GAWEAP')
        team[0].update(mission=2,moving=1,destination=GOAL)
        team[1].update(mission=2,moving=1,destination=HOME)
        team[2].update(Ammo=0)
        self.assertFalse(self.tick())
        team[2].update(Ammo=4)
        team[3].update(cell=GOAL)
        self.assertFalse(self.tick())
        team[3].update(cell=HOME)
        self.assertEqual(self.tick()[0]['units'],[11,12,13])

    def test_respects_priorities_locks_and_already_ordered(self):
        self.planes('DISK',6)
        self.enemy('GAPOWR')
        self.f.wave.members.add(10)
        self.p.reserved.add(11)
        self.p.standing.direct.reserved.add(12)
        self.assertFalse(self.tick([dict(op='move',units=[13],cell=GOAL)]))
        self.assertFalse(self.tick([dict(op='capture',units=[89],target=900)]))
        self.assertFalse(self.tick(limit=0))
        self.assertEqual(self.tick()[0]['units'],[13,14,15])

    def test_focus_and_flak_path(self):
        self.planes('ZEP',5)
        self.enemy('GACNST',GOAL)
        self.enemy('GAWEAP',[90,150],901)
        self.s['_doctrine']=dict(area=dict(center=GOAL))
        self.enemy('NASAM',[115,90],902)
        self.enemy('NASAM',[125,90],903)
        self.enemy('NASAM',[135,90],904)
        self.assertFalse(self.tick())
        self.s['_doctrine']={}
        self.assertEqual(self.tick()[0]['target'],901)

    def test_existing_wave_front_wins_over_new_doctrine(self):
        self.planes('QUETZ')
        e=self.enemy('GACNST',GOAL)
        self.enemy('GAWEAP',[90,150],901)
        self.f.wave.target=e
        self.s['_doctrine']=dict(area=dict(center=[90,150]))
        self.assertEqual(self.tick()[0]['target'],900)

    def test_player_kirov_operates_before_auto(self):
        self.planes('ZEP')
        self.enemy('GACNST')
        self.p.receive(1,'基洛夫炸对面基地',self.s)
        self.assertFalse(self.tick())

    def test_anti_armour_wing_has_a_real_mobile_target(self):
        self.planes('VIPER')
        self.enemy('GACNST')
        self.assertFalse(self.tick())
        self.enemy('APOC',GOAL,901,1)
        self.assertEqual(self.tick()[0]['target'],901)

    def test_obey_mailbox_limit(self):
        self.planes('ZEP',70)
        self.enemy()
        rows=self.tick([dict(op='queue',product='E2',units=[])]*31)
        self.assertEqual(len(rows),1)
        self.assertEqual(len(rows[0]['units']),64)
        self.assertEqual(len(self.tick()[0]['units']),6)
