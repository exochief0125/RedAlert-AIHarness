"""Offline sector combat through the same mixed-wave command and receipt paths."""
import unittest

from area_combat import Front
from raid_target import TargetBook
from strike_wave import StrikeWave
from test_strike_wave import obj,GRID,HOME,GOAL,ids


class SectorTests(unittest.TestCase):
    def setUp(self):
        self.wave=StrikeWave(GRID)
        self.book=TargetBook(GRID)
        self.yard=obj(8,'NACNST',3,GOAL,side=2)
        self.units={i:obj(i,('SCAV','MARA','DUNE','HARP')[i%4],int(i%4<2))
                    for i in range(100,148)}
        self.objects=[obj(1,'YACNST',3,HOME),self.yard,*self.units.values()]
        self.s=dict(session='zone',house=1,frame=32,seat='ally',objects=self.objects,
                    bot=dict(active=True,slot=2,domains=15,human_house=0),
                    survey=dict(terrain=[[x,90,0,4,0,0,0,1,1,0,1] for x in (115,135,150)]))
        self.area=dict(label='外线',center=GOAL,radius=18)

    def tick(self,delta=8,limit=8,protected=()):
        self.s['frame']+=delta
        batch=self.wave.advance(self.s,self.book,protected,limit)
        self.assertLessEqual(len(batch),limit)
        self.assertEqual(len(ids(batch)),len(set(ids(batch))))
        self.assertTrue(set(ids(batch))<=self.wave.members)
        self.assertFalse(set(ids(batch)).intersection(protected))
        for a in batch:
            self.assertLessEqual(len(a['units']),64)
            if a['op']=='attack':
                self.assertIn(a['target'],[u['id'] for u in self.objects if u['side']==2
                                            and u['hp'] and not u.get('shared')])
        return batch

    def move(self,point):
        for i in self.wave.members:
            self.units[i]['cell']=list(point)

    def enter(self):
        self.assertTrue(self.tick())
        for _ in range(3):
            self.move(self.wave.point)
            last=self.tick()
        self.assertEqual(self.wave.phase,'攻坚')
        return last

    def tanks(self,n,cell,**props):
        self.objects.extend(obj(i,'HTNK',1,cell,side=2,**props) for i in range(200,200+n))

    def plain(self):
        points=[[x,y] for x in range(134,171,4) for y in range(74,107,4)]
        self.s['survey']=dict(stride=4,explored=points,terrain=[p+[0,4,0,0,0,1,1,0,2] for p in points])

    def test_no_review_breaks_off_building_focus_then_returns_after_engagement(self):
        first=self.enter()
        for i in ids([a for a in first if a['op']=='attack']):
            self.units[i].update(target=8,TargetInRange=1)
        self.tanks(9,[154,90])
        batch=self.tick()
        self.assertEqual(self.wave.summary()['战法'],'先歼敌群')
        self.assertFalse(any(a.get('target')==8 for a in batch))
        self.assertTrue(any(a['op']=='attack' and a['target']>=200 for a in batch))
        self.assertTrue(any(a.get('cell')==[154,90] for a in batch))
        for i in self.wave.members:
            self.units[i].update(target=None,TargetInRange=0)
        self.objects[:]=[u for u in self.objects if u['id']<200]
        self.assertTrue(any(a.get('target')==8 for a in self.tick()))

    def test_continues_inside_boundary_without_chain_pulling_a_distant_base(self):
        self.enter()
        plant=obj(11,'NAWEAP',3,[176,90],side=2)
        self.objects.extend([plant,obj(12,'NAPOWR',3,[181,90],side=2)])
        self.yard['hp']=0
        self.tick()
        self.assertEqual(self.wave.target['id'],11)
        self.assertEqual(self.wave.summary()['区内转火'],1)
        plant['hp']=0
        self.tanks(6,[162,90])
        self.tick()
        self.assertEqual(self.wave.target['kind'],1)
        for u in self.objects:
            if u['id']>=200:
                u['cell']=[190,90]
        self.tick()
        self.assertEqual(self.wave.phase,'回撤')

    def test_area_with_no_buildings_allows_a_mixed_field_force_without_artillery(self):
        self.objects.remove(self.yard)
        self.tanks(7,GOAL)
        for u in self.units.values():
            if u['type']=='DUNE':
                u.update(type='INIT')
        self.s['_doctrine']=dict(area=self.area,maneuver='歼敌')
        self.tick()
        for _ in range(3):
            self.move(self.wave.point)
            batch=self.tick()
        self.assertEqual(self.wave.summary()['战法'],'先歼敌群')
        self.assertEqual(self.wave.summary()['作战区'][0],'外线')
        self.assertNotIn('攻城',self.wave.summary()['分工'])
        self.assertTrue(batch)
        self.assertFalse(any(a['op']=='attack' and a.get('target')==8 for a in batch))

    def empty_sweep(self):
        self.objects.remove(self.yard)
        self.s['_doctrine']=dict(area=self.area,maneuver='歼敌')
        self.tanks(4,GOAL)
        self.assertTrue(self.tick())
        del self.objects[-4:]
        self.move(GOAL)
        self.tick()
        self.assertEqual(self.wave.reason,'目标已失效')
        self.move(self.wave.point)
        self.tick()
        self.assertFalse(self.wave.members)
        # A new report may shift the centre and use entirely new enemy IDs.
        self.s['_doctrine']['area']=dict(self.area,center=[165,90])
        self.objects.extend(obj(i,'HTNK',1,[164,90],side=2) for i in range(310,314))

    def test_empty_sweep_skips_small_repeat_but_not_reinforcements_or_relief(self):
        for relief in (None,0,1):
            with self.subTest(relief=relief):
                self.setUp()
                self.empty_sweep()
                self.assertFalse(self.tick(600))
                self.assertFalse(self.wave.members)
                if relief is None:
                    self.tanks(8,[165,90])
                else:
                    self.objects.append(obj(9,'GACNST',3,[170,90],side=relief))
                self.assertTrue(self.tick(48))
                self.assertEqual(self.wave.target['type'],'HTNK')

    def test_empty_sweep_does_not_blacklist_production_or_another_sector(self):
        for action in ('factory','elsewhere','expired'):
            with self.subTest(action=action):
                self.setUp()
                self.empty_sweep()
                if action=='factory':
                    self.objects.append(self.yard)
                elif action=='elsewhere':
                    self.s['_doctrine']['next_area']=dict(center=[100,150])
                    self.tanks(4,[100,150])
                self.assertTrue(self.tick(4800 if action=='expired' else 840))
                self.assertEqual(self.wave.target['cell'],dict(factory=GOAL,elsewhere=[100,150],
                                                              expired=[164,90])[action])

    def test_lost_patrol_cannot_redirect_wave_across_map_or_to_recent_defeat(self):
        for cell,failed in (([100,150],False),([184,90],True)):
            with self.subTest(cell=cell):
                self.setUp()
                self.objects.remove(self.yard)
                self.s.update(frame=77936,_doctrine=dict(area=dict(self.area,owner=2)))
                if failed:
                    self.wave.key=('zone',1)
                    self.wave.lessons.append(dict(frame=73760,cell=cell,stall=False,failed=True,
                         summary={'原因':'目标守军过强','出发与剩余':[54,43]}))
                self.tanks(8,GOAL,owner=2)
                self.assertTrue(self.tick())
                del self.objects[-8:]
                self.objects.append(obj(9,'YABRCK',3,cell,side=2,owner=2))
                self.tick()
                self.assertTrue(self.wave.target.get('sweep'))
                self.assertEqual(self.wave.front.area['center'],GOAL)
                self.move(GOAL)
                self.tick()
                self.assertEqual(self.wave.reason,'目标已失效')

    def test_flanks_use_two_observed_sides_then_converge(self):
        self.s['_doctrine']=dict(area=self.area,maneuver='夹击')
        self.enter()
        self.plain()
        self.tanks(7,[161,90])
        batch=self.tick()
        sides={tuple(a['cell']) for a in batch if a.get('cell') and a['cell']!=[161,90]}
        self.assertEqual(len(sides),2)
        self.assertTrue(min(y for _,y in sides)<90<max(y for _,y in sides))
        self.assertEqual(self.wave.summary()['战法'],'两翼夹击')
        self.assertTrue(0<len(self.wave.front.wings)<len(self.wave.members)//2)
        for i,p in self.wave.front.wings.items():
            self.units[i]['cell']=list(p)
        converge=self.tick()
        self.assertFalse(self.wave.front.wings)
        self.assertTrue(any(a.get('cell')==[161,90] for a in converge))

    def test_retry_can_flank_without_changing_the_assault_objective(self):
        for maneuver in ('稳推','歼敌'):
            with self.subTest(maneuver=maneuver):
                self.setUp()
                self.enter()
                self.wave.front=Front(self.wave.target,dict(area=self.area,maneuver=maneuver,
                                                            adapt_flank=True))
                self.plain()
                self.tanks(7,[161,90])
                batch=self.tick()
                wings=self.wave.front.wings
                sent={i:tuple(a['cell']) for a in batch if a['op']=='attack_move'
                      for i in a['units'] if i in wings}
                self.assertEqual(sent,wings)
                self.assertEqual(len(set(sent.values())),2)
                self.assertEqual(self.wave.front.maneuver,maneuver)
                self.assertEqual(self.wave.target['id'],8)
                self.tick(112)
                self.assertFalse(self.wave.front.wings)
                del self.objects[-7:]
                self.assertTrue(any(a.get('target')==8 for a in self.tick()))

    def test_retry_respects_other_orders_and_flank_safety_checks(self):
        for mode in ('稳推','歼敌','突袭','正面','tower','crowded','busy'):
            with self.subTest(mode=mode):
                self.setUp()
                self.enter()
                advice=dict(area=self.area,maneuver=mode if mode in ('稳推','歼敌','突袭') else '稳推',
                            adapt_flank=mode not in ('稳推','歼敌'))
                if mode=='正面':
                    advice['method']='正面'
                self.wave.front=Front(self.wave.target,advice)
                self.plain()
                self.tanks(20 if mode=='crowded' else 7,[161,90])
                if mode=='tower':
                    self.objects.append(obj(11,'GTGCAN',3,[158,100],side=2))
                if mode=='busy':
                    for i in self.wave.members:
                        self.units[i]['TargetInRange']=1
                self.tick()
                self.assertEqual(self.wave.summary()['战法'],'先歼敌群')
                self.assertFalse(self.wave.front.wings)
                self.assertEqual(self.wave.target['id'],8)

    def test_large_mobile_wave_ignores_two_stragglers_then_splits_inside_order_budget(self):
        self.objects.remove(self.yard)
        self.tanks(9,[161,90])
        self.objects.extend([obj(31,'E2',0,[121,90],side=2),obj(32,'E2',0,[123,90],side=2)])
        for i in range(300,400):
            u=obj(i,('DUNE','HARP','MARA')[i%3],int(i%3==2))
            self.units[i]=u
            self.objects.append(u)
        self.s['_doctrine']=dict(area=self.area,maneuver='夹击')
        self.tick()
        self.assertGreater(len(self.wave.members),100)
        self.move([115,90])
        self.tick()
        self.tick()
        self.assertFalse(self.wave.front.pivot)
        self.plain()
        self.move([150,90])
        batch=self.tick()
        self.assertEqual(set(ids(batch)),self.wave.members)
        self.assertEqual(len(set(self.wave.front.wings.values())),2)
        self.assertEqual(self.wave.front.pivot,(161,90))

    def test_no_flank_in_shroud_cliffs_unknown_zone_or_under_a_tower(self):
        for mode in ('fog','cliff','zone','tower','stale'):
            with self.subTest(mode=mode):
                self.setUp()
                self.enter()
                self.plain()
                self.tanks(7,[161,90])
                survey=self.s['survey']
                if mode=='fog':
                    survey['explored']=[]
                elif mode=='tower':
                    self.objects.append(obj(11,'GTGCAN',3,[158,100],side=2))
                elif mode=='stale':
                    survey['frame']=self.s['frame']-300
                else:
                    for p in survey['terrain']:
                        if p[1]>90:
                            p[3 if mode=='cliff' else 10]=9
                self.tick()
                self.assertEqual(self.wave.summary()['战法'],'先歼敌群')

    def test_raid_chooses_exposed_production_over_area_landmark(self):
        self.s['_doctrine']=dict(area=self.area,target=8,maneuver='突袭')
        self.objects.extend([obj(9,'NAWEAP',3,[172,90],side=2),obj(10,'NAWEAP',3,[131,90],side=2)])
        self.tick()
        self.assertEqual(self.wave.target['id'],9)

    def test_overlapping_enemies_prioritize_chosen_house_even_index_zero(self):
        self.s['_doctrine']=dict(area=dict(self.area,owner=0),maneuver='突袭')
        self.yard.update(owner=3)
        self.objects.extend([obj(9,'NAWEAP',3,[164,91],side=2,owner=3),
                             obj(10,'NAWEAP',3,[171,90],side=2,owner=0)])
        self.tick()
        self.assertEqual(self.wave.target['id'],10)

    def test_overmatched_or_blocked_sector_falls_back_to_requested_mobile_front(self):
        for crowded in (False,True):
            with self.subTest(crowded=crowded):
                self.setUp()
                self.s['_doctrine']=dict(area=self.area,target=8,next_area=dict(label='备选区',
                                           center=[100,150],radius=18))
                self.objects.append(obj(14,'NATECHC',3,[137,119],side=2))
                self.tanks(7,[100,150])
                if crowded:
                    self.objects.extend(obj(300+j,'APOC',1,GOAL,side=2) for j in range(90))
                else:
                    self.wave.key=('zone',1)
                    self.wave.lessons.append(dict(cell=GOAL,point=(148,90),frame=25,stall=True,failed=True))
                self.tick()
                self.assertEqual(self.wave.summary()['作战区'][0],'备选区')
                self.assertEqual(self.wave.target['type'],'HTNK')

    def test_visible_defence_only_area_is_valid_but_no_lock_through_fog(self):
        self.s['_doctrine']=dict(area=dict(label='防线',center=[108,130],radius=18))
        self.objects.append(obj(9,'YAGGUN',3,[108,130],side=2))
        self.tick()
        self.assertEqual(self.wave.target['type'],'YAGGUN')
        self.objects[-1]['shared']=True
        self.tick()
        self.assertEqual(self.wave.phase,'回撤')

    def test_shared_contacts_never_guide_direct_fire_or_steal_a_player_target(self):
        self.enter()
        self.tanks(9,[154,90],shared=True)
        self.tick()
        self.assertFalse(self.wave.front.pivot)
        for u in self.objects:
            u['shared']=False
        protected={200,201,202,min(self.wave.members)}
        batch=self.tick(protected=protected)
        self.assertFalse(any(a.get('target') in protected for a in batch))

    def test_overwhelming_contact_on_march_overrides_flanking(self):
        self.s['_doctrine']=dict(area=self.area,maneuver='夹击')
        self.tick()
        self.move(self.wave.point)
        self.tick()
        self.tanks(120,[127,90])
        batch=self.tick()
        self.assertEqual(self.wave.reason,'目标守军过强')
        self.assertFalse(any(a['op']!='move' for a in batch))
