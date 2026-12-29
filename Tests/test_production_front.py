"""Production fronts with AI-owned targets, partial visibility, regroup and escorts."""
import unittest

from area_combat import Front, fire_sources
from raid_target import TargetBook
from strike_wave import StrikeWave
from test_strike_wave import obj, GRID, HOME, GOAL, ids


class ProductionFront(unittest.TestCase):
    def setUp(self):
        self.wave=StrikeWave(GRID)
        self.book=TargetBook(GRID)
        self.plant=obj(9,'NAWEAP',3,GOAL,hp=1200,max=1200,side=2,owner=2)
        self.us={i:obj(i,t,int(t not in ('DUNE','HARP','INIT'))) for i,t in
                 enumerate(['MARA','HARP','DUNE','PLAG','INIT']*12,100)}
        self.units=[obj(1,'YACNST',3,HOME),self.plant,*self.us.values()]
        self.s=dict(session='test',house=1,seat='ally',frame=16,objects=self.units,
                    bot=dict(active=True,slot=2,domains=15,human_house=0),
                    survey=dict(terrain=[[x,90,0,4,0,0,0,1,1,0,1] for x in (115,135,150)]))
    def tick(self,delta=8,protected=()):
        self.s['frame']+=delta
        orders=self.wave.advance(self.s,self.book,protected)
        self.assertLessEqual(len(orders),8)
        self.assertEqual(len(ids(orders)),len(set(ids(orders))))
        self.assertFalse(set(ids(orders))&set(protected))
        for a in orders:
            if a.get('target'):
                self.assertIn(a['target'],{u['id'] for u in self.units
                              if u['side']==2 and u['hp'] and not u.get('shared')})
        return orders

    def arrive(self):
        self.tick()
        for n in range(3):
            for i in self.wave.members:
                self.us[i]['cell']=list(self.wave.point)
            self.tick()
        self.assertEqual(self.wave.phase,'攻坚')

    def test_attack_order_survives_new_brief_and_mobile_contact(self):
        self.arrive()
        self.s['_doctrine']=dict(area=dict(center=[33,47],radius=16))
        self.units.extend(obj(i,'HTNK',1,[153,89],side=2,owner=2) for i in range(510,520))
        self.tick()
        self.assertTrue(self.wave.front.pivot)
        self.assertEqual(9,self.wave.target['id'])
        self.assertTrue(any(self.us[i]['type']=='PLAG' for i in self.wave.breach.assigned))
        self.assertTrue(all(self.wave.sent[i][1]=='attack' and self.wave.sent[i][3]==9
                            for i in self.wave.breach.assigned))

    def test_battery_fires_despite_enemy_line_and_preserves_producer(self):
        self.arrive()
        tower=obj(17,'TESLA',3,[152,93],side=2,owner=2)
        self.units.append(tower)
        self.units.extend(obj(i,'E2',0,[153,92],side=2) for i in range(231,244))
        self.s['events']=[dict(frame=self.s['frame'],kind='damage',unit=min(self.wave.members),other=17)]
        orders=self.tick()
        self.assertEqual(self.wave.target['id'],9)
        self.assertTrue(any(a.get('target')==17 for a in orders))
        self.assertTrue(any(a['op']=='attack_move' for a in orders))
        tower['hp']=0
        self.assertTrue(any(a.get('target')==9 for a in self.tick()))
        self.assertNotEqual(self.wave.phase,'回撤')

    def test_producer_barely_outside_sector_and_shared_then_visible(self):
        self.arrive()
        self.plant['hp']=0
        factory=obj(11,'NACNST',3,[179,90],owner=2,side=2,shared=True)
        self.units.extend([factory,obj(12,'NACNST',3,[180,90],owner=5,side=2)])
        for i in self.wave.members:self.us[i]['cell']=[166,90]
        self.wave.front.line=(166,90)
        batch=self.tick()
        self.assertEqual(self.wave.target['id'],11)
        self.assertTrue(batch and all(a['op']=='attack_move' for a in batch))
        factory['shared']=False
        for i in self.wave.members:self.us[i]['cell']=[174,90]
        self.assertTrue(any(a.get('target')==11 for a in self.tick()))

    def test_no_cascade_beyond_original_sector(self):
        self.arrive()
        self.plant['hp']=0
        self.units.extend([obj(11,'NACNST',3,[193,90],owner=2,side=2),
                           obj(12,'NAWEAP',3,[169,90],owner=2,side=2)])
        self.tick(protected={12})
        self.assertEqual(self.wave.phase,'回撤')

    def test_hovering_gunships_participate_without_stealing_in_transit_orders(self):
        wing=[obj(i,'BASIL',1,[100,90],mission=2,moving=1,destination=[100,90]) for i in range(700,721)]
        wing[-1]['destination']=[104,98]
        self.units.extend(wing)
        self.tick(protected={700})
        self.assertGreater(len(self.wave.air),2)
        self.assertFalse({700,720}&self.wave.members)

    def test_lost_infantry_approach_converts_to_production_objective(self):
        self.units.remove(self.plant)
        scout=obj(38,'E2',0,[152,90],owner=2,side=2)
        self.units.append(scout)
        self.s['_doctrine']=dict(area=dict(center=[152,90],owner=2,radius=12))
        self.tick()
        for i in self.wave.members:self.us[i]['cell']=list(self.wave.point)
        self.tick()
        self.units.remove(scout)
        self.s['events']=[dict(kind='killed',unit=38)]
        self.tick()
        self.assertTrue(self.wave.target['sweep'])
        self.plant['cell']=[175,90]
        self.units.append(self.plant)
        self.tick()
        self.assertEqual(self.wave.target['id'],9)
        self.assertFalse(self.wave.reason)

    def test_gain_while_losing_third_and_cover_on_real_failure(self):
        self.arrive()
        for i in self.wave.members:
            self.us[i].update(target=9,TargetInRange=1,WeaponReady=1)
        self.tick()
        lost=sorted(self.wave.members)[::3]
        for i in lost:self.us[i]['hp']=0
        self.plant['hp']=805
        self.tick()
        self.assertFalse(self.wave.reason)
        retreat=self.tick(208)
        self.assertEqual(self.wave.phase,'回撤')
        held=set(self.wave.breach.cover)
        self.assertTrue(held)
        self.assertFalse(held & set(ids(retreat)))
        for i in held:self.us[i]['WeaponReady']=0
        self.assertTrue(held.issubset(ids(self.tick())))

    def test_damaged_column_transfers_fire_then_stops_chasing_utility_buildings(self):
        self.arrive()
        for i in self.wave.members:
            self.us[i].update(target=9,TargetInRange=1,WeaponReady=1)
        self.tick()
        self.plant['hp']=450
        self.tick()
        self.assertTrue(self.wave.breach.hit_factory)
        barracks=obj(11,'NAHAND',3,[156,90],owner=2,side=2)
        self.units.extend([barracks,obj(12,'NAPOWR',3,[158,90],owner=2,side=2)])
        for i in sorted(self.wave.members)[::3]:self.us[i]['hp']=0
        self.plant['hp']=0
        self.tick()
        self.assertEqual(self.wave.target['id'],11)
        self.assertFalse(self.wave.reason)
        barracks['hp']=0
        self.tick()
        self.assertEqual(self.wave.reason,'产线失联后整队')

    def test_fire_events_respect_visibility_and_event_age(self):
        self.s.update(frame=200,events=[dict(kind=k,unit=100,other=o,frame=t) for k,o,t in
            [('damage',77,100),('attacked',21,190),('damage',21,193),('damage',None,200),('damage',82,200)]])
        self.assertEqual(fire_sources(self.s,self.us),{21,82})

    def test_factory_taking_fire_stays_selected_despite_repairs_and_new_guns(self):
        self.arrive()
        shooters=[i for i in self.wave.members if self.us[i]['type']=='PLAG']
        for uid in shooters:
            self.us[uid].update(target=9,TargetInRange=1,WeaponReady=1)
        self.tick()
        self.plant['hp']=1188
        self.tick()
        self.plant['hp']=1200
        for n in range(3):
            tid=41+n
            self.units.append(obj(tid,'TESLA',3,[156,90+n],side=2,owner=2))
            self.s['events']=[dict(frame=self.s['frame'],kind='damage',unit=shooters[0],other=tid)]
            batch=self.tick(48)
            self.assertEqual(self.wave.breach.mark['id'],9)
            self.assertFalse(any(a.get('target') in (41,42,43) for a in batch))
        self.units.append(obj(49,'NAHAND',3,[155,90],side=2,owner=2))
        self.plant['hp']=0
        self.tick()
        self.assertEqual(self.wave.breach.mark['id'],49)

    def test_one_building_per_salvo_and_no_lure_by_flank_tower(self):
        self.arrive()
        for uid in self.wave.members:
            self.us[uid]['cell']=[154,90] if uid%2 else [143,90]
        self.wave.sent.clear()
        self.units.append(obj(41,'TESLA',3,[156,90],side=2,owner=2))
        batch=self.tick()
        self.assertEqual({a['target'] for a in batch if a['op']=='attack'},{41})
        self.units[-1]['hp']=0
        for uid in self.wave.members:
            self.us[uid]['cell']=[154,90]
        self.units.append(obj(42,'TESLA',3,[137,81],side=2,owner=2))
        self.s['events']=[dict(frame=self.s['frame'],kind='damage',unit=min(self.wave.members),other=42)]
        self.tick()
        self.assertEqual(self.wave.breach.mark['id'],9)

    def test_fog_and_player_priority_cannot_leave_locked_enemy_ids(self):
        self.arrive()
        self.tick()
        for i in self.wave.members:
            self.us[i].update(target=9,TargetInRange=1)
        self.tick()
        self.plant['shared']=True
        self.assertFalse(any(a.get('target')==9 for a in self.tick()))
        self.assertIsNone(self.wave.breach.mark)
        self.plant['shared']=False
        self.units.append(obj(44,'NAHAND',3,[156,90],side=2,owner=2))
        self.tick(protected={9})
        self.assertEqual(self.wave.breach.mark['id'],44)

    def test_no_damage_for_several_volleys_releases_a_stalled_gun(self):
        self.arrive()
        self.units.append(obj(41,'TESLA',3,[156,90],side=2,owner=2))
        self.tick()
        self.assertEqual(self.wave.breach.mark['id'],41)
        self.tick(232)
        self.assertEqual(self.wave.breach.mark['id'],9)
        self.assertIn(41,self.wave.breach.blocked)
