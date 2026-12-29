"""Autonomous force quality, including real Scorpion Cell health values."""
from collections import Counter
import unittest

from column_route import rally_origin,surface
from raid_target import TargetBook
from strike_wave import AttackHistory,StrikeWave,_select
from test_rally_origin import scene,POCKET
from test_strike_wave import obj,GRID,HOME,GOAL
from wave_muster import Muster,strength


def troops(mix,n,start=100):
    return [obj(i+start,t,k,hp=hp,max=hp)
            for i in range(n) for t,k,hp in [mix[i%len(mix)]]]


LIGHT=(('SCRG',0,190),('DUNE',0,150),('BRUTE',0,365),('YURI',0,110))
ARMORED=(('SCAV',1,410),('QTNK',1,310),('DUNE',0,150),('SCRG',0,190))
SITE=obj(1,'NAWEAP',3,GOAL,side=2)


def size(team,threats=(),loss=(),**kw):
    m=Muster()
    m.ready=True
    m.age=m.stalled=0
    m.training=True
    m.capacity=6
    m.__dict__.update(kw)
    wait=m.hold(dict(objects=team+list(threats)),{u['id'] for u in team},SITE,None,loss)
    return m,wait


class QualityTests(unittest.TestCase):
    def test_artillery_transport_aa_and_disk_do_not_fake_line_armor(self):
        units=troops((('PLAG',1,270),('COYO',1,300),('YTNK',1,300),
                      ('SCAV',1,410),('DISK',1,440),('DUNE',0,150)),6)
        q=strength(units)
        self.assertEqual((q['人数'],q['地面车辆'],q['前排装甲'],q['前排有效血量']),(6,4,1,410))
        self.assertEqual(q['轻装占比'],33)
        units[3]['hp']=211
        weak=strength(units)
        self.assertEqual(weak['前排有效血量'],211)
        self.assertLess(weak['实血率'],100)
        self.assertLess(weak['折算战力'],q['折算战力'])

    def test_same_head_count_different_departure(self):
        light,why=size(troops(LIGHT,80))
        heavy,ok=size(troops(ARMORED,80))
        self.assertIn('轻装扩编',why)
        self.assertFalse(ok)
        self.assertGreater(light.goal,heavy.goal)
        self.assertGreater(heavy.quality['折算战力'],light.quality['折算战力'])
        self.assertFalse(size(troops(LIGHT,light.goal+8))[1])

    def test_local_defenders_and_local_losses_change_the_estimate(self):
        team=troops(LIGHT,80)
        plain,_=size(team)
        foes=[obj(500+i,'HTNK',1,GOAL,side=2,hp=480,max=480) for i in range(35)]
        foes.extend(obj(800+i,'TESLA',3,GOAL,side=2) for i in range(7))
        defended,_=size(team,foes)
        self.assertEqual((defended.quality['地防'],defended.quality['敌军']),(7,35))
        self.assertGreater(defended.goal,plain.goal)
        summary={'原因':'兵力损失过大','出发与剩余':[120,50],'兵力质量':{'折算战力':90}}
        closer,_=size(team,loss=[dict(cell=GOAL,summary=summary)])
        farther,_=size(team,loss=[dict(cell=[21,15],summary=summary)])
        self.assertGreater(closer.goal,plain.goal)
        self.assertEqual(closer.quality['近期重损'],1)
        self.assertEqual(farther.goal,plain.goal)
        self.assertLess(closer.quality['目标战力'],160)

    def test_stopped_supply_and_late_fallback_do_not_deadlock(self):
        for options in [dict(ready=False),dict(stalled=1800,training=False),
                        dict(stalled=3600),dict(age=7200)]:
            m,wait=size(troops(LIGHT,30),**options)
            self.assertFalse(wait)
            self.assertEqual(m.quality['决策'],'现有兵力出发')
            self.assertGreater(m.goal,m.count)

    def test_healthy_frontline_waits_briefly_then_releases(self):
        team=troops(ARMORED,80)
        m,_=size(team)
        own={u['id']:u for u in team}
        no_tanks={i for i,u in own.items() if u['kind']==0}
        self.assertFalse(m.ahead(own,no_tanks,210))
        self.assertTrue(m.ahead(own,no_tanks,320))
        self.assertTrue(m.ahead(own,set(own),100))

    def test_frozen_departure_and_reinforcements_survive_attrition(self):
        team=troops(ARMORED,80)
        m,_=size(team)
        q=dict(m.quality)
        team[0]['hp']=1
        m.enlist(team)
        self.assertEqual(m.quality,q)
        m.enlist(troops(ARMORED,4,500))
        self.assertEqual(m.quality['人数'],84)
        self.assertEqual(m.quality['前排有效血量'],q['前排有效血量']+720)

    def test_real_direct_fire_vehicles_get_anti_armor_positions(self):
        team=troops(LIGHT,88)+troops((('QTNK',1,310),),8,600)
        m,_=size(team)
        selected=_select({u['id']:u for u in team},HOME,muster=m)
        self.assertTrue(set(range(600,608))<=set(selected))

    def test_same_composition_must_really_improve_before_a_fourth_sortie(self):
        h=AttackHistory()
        for i in range(3):
            h.record(SITE,h.profile(troops(LIGHT,60,1000*i)),'兵力损失过大',i)
        self.assertTrue(h.blocked(SITE,h.profile(troops(LIGHT,60,5000))))
        self.assertTrue(h.blocked(SITE,h.profile(troops(LIGHT,64))))
        weak=troops(LIGHT,84)
        for u in weak:
            u['hp']=u['max']//2
        self.assertTrue(h.blocked(SITE,h.profile(weak)))
        better=h.profile(troops(LIGHT,84))
        self.assertFalse(h.blocked(SITE,better))
        h.record(SITE,better,'兵力损失过大',400)
        self.assertTrue(h.blocked(SITE,better))
        self.assertFalse(h.failed_rallies(SITE))

    def test_improved_tanks_can_reopen_a_failed_site_without_type_changes(self):
        h=AttackHistory()
        weak=troops(ARMORED,64)
        for u in weak:
            u['hp']=u['max']//2
        for i in range(3):
            h.record(SITE,h.profile(weak),'兵力损失过大',i)
        self.assertFalse(h.blocked(SITE,h.profile(troops(ARMORED,64))))

    def test_new_reachable_rally_not_cosmetic_changes_can_resume_assembly(self):
        s,team=scene()
        w=StrikeWave(GRID)
        book=TargetBook(GRID)
        w.history.sync(s)
        target=s['objects'][-1]
        for i in range(3):
            w.history.record(target,dict(w.history.profile(team),trapped=POCKET),
                             '队形分散或推进受阻',i)
        original=s['survey']
        s['survey']={}
        self.assertFalse(w.advance(s,book))
        self.assertIn('暂停同案',w.waiting)
        s['frame']+=64
        original['frame']=s['frame']
        s['survey']=original
        self.assertTrue(w.advance(s,book))
        self.assertNotEqual(w.rally,POCKET)
        self.assertEqual(w.rally,w.route.gather)
        first=dict(w.summary()['兵力质量'])
        w.reason='兵力损失过大'
        w.members=set(list(w.members)[:15])
        w._review()
        self.assertEqual(first,w.lessons[-1]['summary']['兵力质量'])
        self.assertGreater(first['人数'],len(w.members))
        self.assertFalse(w.history.failed_rallies(target))

    def test_minority_visible_or_repeated_rally_does_not_bypass_history(self):
        s,team=scene()
        self.assertIsNone(rally_origin(s,{POCKET:(2,0)},team,GOAL,(POCKET,),retry=True))
        fresh=rally_origin(s,surface(s),team,GOAL,(POCKET,),retry=True)
        self.assertIsNotNone(fresh)
        again=rally_origin(s,surface(s),team,GOAL,(POCKET,fresh),retry=True)
        self.assertNotEqual(again,fresh)


if __name__=='__main__':
    unittest.main()
