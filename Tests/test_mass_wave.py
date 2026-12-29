"""Production-aware mustering, commitments and stable sortie accounting."""
import unittest
from raid_target import TargetBook
from strike_wave import StrikeWave
from test_strike_wave import obj,GRID,HOME,GOAL,ids
from war_lessons import update


class MassWave(unittest.TestCase):
    def setUp(self):
        self.w=StrikeWave(GRID)
        self.book=TargetBook(GRID)
        self.units=[obj(1,'YACNST',3,HOME),obj(2,'NACNST',3,GOAL,side=2)]
        self.s=dict(frame=8,house=1,session='large',seat='ally',money=500000,
                    bot=dict(active=True,slot=2,domains=15,human_house=0),objects=self.units,
                    factories={'Vehicle':dict(type='MARA',progress=4,queued=2),
                               'Infantry':dict(type='DUNE',progress=12,queued=4)},
                    buildable=[dict(type='DUNE',lane='Infantry')],
                    survey=dict(terrain=[[x,90,0,4,0,0,0,1,1,0,1] for x in (115,135,150)]))
        for i in range(6):
            self.units.append(obj(10+i,'YABRCK' if i%2 else 'YAWEAP',3,HOME))
        self.army={}

    def add(self,n):
        for _ in range(n):
            i=100+len(self.army)
            t=('MARA','INIT','DUNE','HARP')[i%4]
            self.army[i]=obj(i,t,int(t=='MARA'))
            self.units.append(self.army[i])

    def step(self,delta=48,busy=()):
        self.s['frame']+=delta
        batch=self.w.advance(self.s,self.book,busy)
        self.assertLessEqual(len(batch),8)
        self.assertFalse(set(ids(batch))&set(busy))
        self.assertEqual(len(ids(batch)),len(set(ids(batch))))
        self.assertTrue(all(len(a['units'])<=64 for a in batch))
        return batch

    def test_no_drip_even_on_slow_production(self):
        self.add(24)
        for _ in range(5):
            self.s['factories']['Vehicle']['progress']+=7
            self.assertFalse(self.step(720))
            self.assertFalse(self.w.members)
        self.add(76)
        self.assertTrue(self.step())
        self.assertGreaterEqual(len(self.w.members),85)

    def test_broken_supply_does_not_stall_forever(self):
        self.add(24)
        self.assertFalse(self.step())
        self.assertFalse(self.step(960))
        self.assertTrue(self.step(960))
        self.assertEqual(len(self.w.members),18)

    def test_previous_rebuff_and_visible_defenders_raise_strength(self):
        self.add(80)
        self.w.key=('large',1)
        self.w.lessons.append(dict(frame=0,cell=GOAL,stall=False,failed=True,
            summary={'原因':'目标守军过强','出发与剩余':[57,10]}))
        self.assertFalse(self.step())
        self.assertGreater(self.w.muster.goal,75)
        self.w.lessons.clear()
        self.units.extend(obj(i,'TESLA',3,GOAL,side=2) for i in range(400,409))
        self.units.extend(obj(i,'E2',0,GOAL,side=2) for i in range(450,480))
        self.assertFalse(self.step())
        self.assertGreater(self.w.muster.goal,80)
        self.add(48)
        self.assertTrue(self.step())
        self.assertGreater(len(self.w.members),100)

    def test_reinforcements_during_muster_count_once_then_seal(self):
        self.add(80)
        self.assertTrue(self.step())
        before=set(self.w.members)
        tracker,_=update(None,self.s,self.w,[])
        self.add(24)
        self.assertTrue(self.step(80,busy={181,182,183,184}))
        joined=self.w.members-before
        self.assertGreaterEqual(len(joined),10)
        self.assertFalse(joined&{181,182,183,184})
        self.assertEqual(len(self.w.members),self.w.initial)
        self.assertEqual(len(joined),self.w.summary()['集结中增编'])
        tracker,_=update(tracker,self.s,self.w,[])
        self.assertEqual(len(tracker.roster),self.w.initial)
        for i in self.w.members:
            self.army[i]['cell']=list(self.w.point)
        self.step(8)
        tracker,_=update(tracker,self.s,self.w,[])
        self.assertEqual(self.w.phase,'推进')
        self.assertEqual(len(tracker.roster),self.w.initial)
        victim=min(joined)
        self.army[victim]['hp']=0
        self.add(40)
        self.step(80)
        death=dict(kind='killed',unit=victim,frame=self.s['frame'])
        tracker,_=update(tracker,self.s,self.w,[death,death])
        self.assertEqual(len(tracker.losses),1)
        self.assertEqual(len(self.w.members),self.w.initial-1)
        self.assertEqual(len(tracker.roster),self.w.initial)

    def test_large_wave_releases_more_than_128_and_keeps_defenders(self):
        self.add(200)
        self.assertTrue(self.step(busy={102,103}))
        self.assertGreater(len(self.w.members),165)
        self.assertGreater(198-len(self.w.members),14)
        self.assertFalse(self.w.members&{102,103})

    def test_pressure_at_home_prevents_new_departure(self):
        self.add(120)
        self.units.extend(obj(i,'HTNK',1,HOME,side=2) for i in range(600,608))
        self.assertFalse(self.step())
        self.assertFalse(self.w.members)
        del self.units[-8:]
        self.assertTrue(self.step())

    def test_prepositioned_column_without_supply(self):
        self.add(100)
        del self.units[2:8]
        self.s['factories'].clear()
        self.assertTrue(self.step())
        self.assertGreaterEqual(len(self.w.members),85)
        self.assertLessEqual(len(self.w.members),94)
