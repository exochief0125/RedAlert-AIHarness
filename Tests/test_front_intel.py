"""Area recommendations rely only on local and shared visible contacts."""
from unittest import TestCase

from front_intel import assess
from raid_target import TargetBook
from test_strike_wave import GRID, HOME, GOAL, obj


class FrontAssessment(TestCase):
    def setUp(self):
        self.s=dict(frame=500,session='a',house=1,seat='ally',objects=[
            obj(1,'YACNST',3,HOME),obj(2,'GACNST',3,(100,140),side=1),
            *[obj(i,'MARA',1,HOME) for i in range(10,60)]])
        self.rows=self.s['objects']
        self.book=TargetBook(GRID)

    def read(self,recent=()):
        self.book.observe(self.s)
        return assess(self.s,self.book,GRID,recent)

    def test_relieve_friendly_base_even_when_no_building_target_exists(self):
        self.rows.append(obj(100,'NACNST',3,GOAL,side=2))
        self.rows.extend(obj(i,'HTNK',1,[113,i],side=2) for i in range(137,145))
        choices,intel=self.read()
        first=choices['T1']
        self.assertIsNone(first['id'])
        self.assertIn('援救盟军',intel['建议'])
        self.assertEqual(first['据点'][3]['车'],8)
        self.assertEqual(first['area']['radius'],18)
        self.assertNotIn('owner',first['area'])
        self.assertIn('范围',intel)
        self.assertNotEqual(first['area']['center'],GOAL)

    def test_owner_index_zero_and_mixed_enemy_backup_do_not_disappear(self):
        self.rows.extend([obj(110,'NACNST',3,GOAL,side=2,owner=0),
                          obj(111,'NAWEAP',3,(163,90),side=2,owner=0),
                          obj(112,'GACNST',3,(156,92),side=2,owner=7),
                          obj(113,'HTNK',1,(161,91),side=2,owner=0),
                          obj(114,'E1',0,(158,91),side=2,owner=7),
                          obj(115,'YACNST',3,(80,130),side=1,owner=3,computer_ally=True)])
        choices,intel=self.read()
        by_owner={row['area']['owner']:row for row in choices.values()}
        self.assertEqual(set(by_owner),{0,7})
        self.assertEqual(by_owner[0]['据点'][3]['其中其他敌席'],1)
        self.assertEqual(by_owner[7]['据点'][3]['车'],1)
        self.assertEqual(by_owner[0]['据点'][3]['步'],1)
        strength=intel['兵力_步车空_地防_防空_兵营车厂']
        self.assertEqual(strength['敌#0'],[0,1,0,0,0,1])
        self.assertIn('电脑盟#3',strength)
        self.assertIn('玩家盟友',strength)

    def test_human_and_unmarked_ally_do_not_merge_in_new_snapshots(self):
        self.s['bot']={'human_house':0}
        self.rows[1]['owner']=0
        self.rows.extend([obj(100,'E1',0,(110,130),side=1,owner=0),
                          obj(101,'MARA',1,(111,130),side=1,owner=3)])
        choices,intel=self.read()
        self.assertFalse(choices)
        strength=intel['兵力_步车空_地防_防空_兵营车厂']
        self.assertEqual(strength['玩家盟友'][:2],[1,0])
        self.assertEqual(strength['盟军#3'][:2],[0,1])

    def test_single_soldier_at_defended_ally_does_not_pull_all_troops(self):
        self.rows.extend(obj(i,'MARA',1,(108,144),side=1) for i in range(100,110))
        self.rows.extend([obj(110,'E2',0,(110,144),side=2),obj(111,'GACNST',3,GOAL,side=2)])
        choices,intel=self.read()
        self.assertEqual(choices['T1']['id'],111)
        self.assertNotIn('援救',intel['建议'])

    def test_mobile_front_not_reduced_to_one_building(self):
        self.rows.extend(obj(i,'HTNK',1,(160+i%5,90),side=2) for i in range(100,155))
        self.rows.extend([obj(201,'HARV',1,GOAL,side=2),obj(202,'DOG',0,GOAL,side=2),
                          obj(203,'E2',0,GOAL,side=3),obj(204,'HTNK',1,GOAL,side=2,hp=0)])
        choices,intel=self.read()
        self.assertEqual(list(choices),['T1'])
        self.assertEqual(choices['T1']['据点'][3],{'车':55})
        self.assertIn('兵力占劣',intel['建议'])
        self.assertIn('可见合计',str(intel))
        self.rows[:]=self.rows[:52]
        choices,intel=self.read()
        self.assertFalse(choices)
        self.assertNotIn('建议',intel)

    def test_strength_and_failures_reorder_opponents(self):
        self.rows.extend([obj(100,'NACNST',3,GOAL,side=2,owner=4),
                          obj(101,'GACNST',3,(120,185),side=2,owner=5)])
        self.rows.extend(obj(i,'HTNK',1,(160+i%5,90),side=2,owner=4) for i in range(110,130))
        choices,_=self.read()
        self.assertEqual(choices['T1']['area']['owner'],5)
        choices,_=self.read([(120,185)])
        self.assertEqual(choices['T1']['area']['owner'],4)
        self.assertIn('近期受阻',choices['T2']['据点'])
        self.rows.extend(obj(i,'MARA',1,(163,90),side=1) for i in range(150,161))
        choices,intel=self.read()
        self.assertEqual(choices['T1']['area']['owner'],4)
        self.assertIn('配合附近盟军',intel['建议'])

    def test_shared_and_old_contact_are_not_an_attack_lock(self):
        self.rows.extend([obj(100,'NACNST',3,GOAL,side=2,shared=True),
                          obj(101,'ZEP',1,GOAL,side=2,shared=True)])
        choices,_=self.read()
        self.assertEqual(choices['T1']['据点'][2],'需再探')
        self.rows.pop()
        self.rows.pop()
        self.s['frame']+=100
        choices,intel=self.read()
        self.assertIn('先侦察',intel['建议'])
        self.assertEqual(choices['T1']['据点'][3],'未见守军')
        self.assertNotIn('敌军可见合计',str(intel))
        self.s['frame']+=2701
        self.assertFalse(self.read()[0])

    def test_contact_capture_immediately_removes_a_target(self):
        self.rows.append(obj(100,'NACNST',3,GOAL,side=2))
        self.assertTrue(self.read()[0])
        self.rows[-1]['side']=1
        self.assertFalse(self.read()[0])

    def test_scattered_weak_units_do_not_displace_different_opponents(self):
        self.rows.extend(obj(100+i,'NAWEAP',3,(130+i*20,40),side=2,owner=0) for i in range(7))
        self.rows.extend([obj(120,'GACNST',3,(75,176),side=2,owner=4),
                          obj(121,'E1',0,(35,55),side=2,owner=6)])
        choices,_=self.read()
        self.assertEqual(len(choices),6)
        self.assertEqual({choices[k]['area']['owner'] for k in ('T1','T2')},{0,4})
        self.assertNotIn(6,{o['area']['owner'] for o in choices.values()})

    def test_observed_industry_is_not_inferred_from_faction_or_memory(self):
        self.rows.extend([obj(100,'NACNST',3,GOAL,side=2,owner=5),
                          obj(101,'NAREFN',3,(158,92),side=2,owner=5),
                          obj(102,'NATECHC',3,(159,85),side=2,owner=5),
                          obj(103,'NAIRON',3,(163,94),side=2,owner=5),
                          obj(104,'NAMISL',3,(164,96),side=2,owner=5,constructing=True)])
        choices,intel=self.read()
        self.assertEqual(intel['已见矿场_科技_主副超武设施']['敌#5'],[1,1,1])
        self.assertIn('充能未知',intel['建议'])
        self.assertEqual(choices['T1']['据点'][3]['超武设施'],1)
        self.rows.pop(-2)
        _,intel=self.read()
        self.assertEqual(intel['已见矿场_科技_主副超武设施']['敌#5'],[1,1,0])
