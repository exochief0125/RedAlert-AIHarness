"""Include measured detour positions from Twin Bridge and a fully synthetic two-span crossing."""
from unittest import TestCase

from area_combat import _flanks
from column_route import ColumnRoute, MarchProgress, surface, trace, approaches
from raid_target import TargetBook
from strike_wave import StrikeWave, march_slots
from test_strike_wave import obj, GRID


def road_map():
    # Both shores are at level 4 west/east, river floor at 0. The north
    # approach has steps, the flat shelf south of the cliff has no exit.
    roads=[]
    for y in range(10,58):
        roads.extend([[y,10,40,4,0],[y,52,72,4,0],[y,84,120,4,0]])
        if 20<=y<=23:
            roads.extend([[y,41,51,4,2],[y,73,83,4,2]])
    return dict(frame=40,objects=[],survey=dict(roads=roads,frame=40,stride=4))


def people(x,y,n=54):
    return [obj(i+20,('INIT','HARP','DUNE','LTNK')[i%4],int(i%4==3),(x,y),moving=1) for i in range(n)]


class RouteTests(TestCase):
    def test_current_bridge_is_still_checked_after_popping_stop(self):
        route=ColumnRoute()
        s=road_map()
        s['survey']['roads']=[[20,10,29,4,0],[20,30,61,4,2],[20,62,120,4,0]]
        route.plan(s,people(10,20),(118,20))
        self.assertTrue(route.complete)
        self.assertFalse(route.targets)
        s['survey']['roads'][1][1]+=1
        s['survey']['frame']=s['frame']=88
        self.assertTrue(route.invalidated(s))

    def test_new_obstruction_on_inside_of_diagonal_forces_a_replan(self):
        route=ColumnRoute()
        s=road_map()
        route.plan(s,people(15,15),(37,37))
        a,b=route.path[:2]
        self.assertNotEqual(a[1],b[1])
        self.assertNotEqual(a[0],b[0])
        s['survey']['terrain']=[[a[0],b[1],0,4,0,0,1]]
        s['survey']['frame']=s['frame']=88
        self.assertTrue(route.invalidated(s))

    def test_moving_landmark_fades_sweep_once_without_firing_at_stale_id(self):
        s=road_map()
        s.update(session='test',house=1,seat='ally',bot=dict(active=True,slot=2,
                 domains=15,human_house=0),_doctrine=dict(area=dict(center=(108,50),radius=18)))
        troops=people(22,49)
        for u in troops:
            u.update(moving=0)
        enemy=obj(2,'HTNK',1,(108,50),side=2)
        s['objects']=troops+[obj(1,'YACNST',3,(19,45)),enemy]
        wave=StrikeWave(GRID)
        book=TargetBook(GRID)
        wave.advance(s,book)
        self.assertTrue(wave.members)
        s['objects'].remove(enemy)
        s['frame']+=16
        batch=wave.advance(s,book)
        self.assertFalse(wave.reason)
        self.assertTrue(wave.target['sweep'])
        self.assertTrue(all('target' not in a for a in batch))
        for u in troops:
            u.update(cell=[108,50])
        s['frame']+=40
        wave.advance(s,book)
        self.assertEqual(wave.reason,'目标已失效')

    def test_flanks_need_two_walkable_sides_and_no_bridge_parking(self):
        s=road_map()
        s['survey']['stride']=8
        self.assertEqual(len(_flanks(s,(21,40),(32,40))),2)
        for kind in (2,0):
            s['survey']['roads']=[[y,10,40,4 if kind or y<=40 else 8,kind if y>40 else 0]
                                  for y in range(12,54)]
            self.assertFalse(_flanks(s,(21,40),(32,40)))

    def test_blocking_overlay_removed_only_on_its_own_layer(self):
        s=road_map()
        s['survey']['terrain']=[[20,20,0,4,0,0,1],[45,20,0,0,0,1,1]]
        cells=surface(s)
        self.assertNotIn((20,20),cells)
        self.assertIn((45,20),cells)
        s['survey']['fog_memory']=True
        self.assertIn((20,20),surface(s))

    def test_both_bridges_and_two_banks_no_stop_on_bridge(self):
        s=road_map()
        route=ColumnRoute()
        route.plan(s,people(22,49),(108,50))
        self.assertTrue(route.complete)
        self.assertEqual(route.bridges,2)
        self.assertTrue(route.targets)
        self.assertTrue(all(not (40<=x<=52 or 72<=x<=84) for x,y in route.targets))
        area={'T1':{'area':{'center':[108,50]}}}
        self.assertEqual(approaches(s,[(22,49)],area,GRID)['T1']['桥段'],2)
        s['survey']['roads']=[r for r in s['survey']['roads'] if r[1]!=41]
        s['survey']['frame']=s['frame']=88
        self.assertTrue(route.invalidated(s))
        self.assertFalse(trace(surface(s),(22,49),(108,50)))
        self.assertIn('未探通',approaches(s,[(22,49)],area,GRID)['T1'])

    def test_cliff_and_ramp_and_missing_road(self):
        s=road_map()
        s['survey']['roads']=[[20,10,30,8,0],[20,31,39,7,0],[20,40,60,7,0]]
        self.assertFalse(trace(surface(s),(10,20),(60,20)))
        s['survey']['roads'][1][-1]=1
        self.assertTrue(trace(surface(s),(10,20),(60,20)))
        s['frame']+=220
        self.assertFalse(surface(s))

    def test_distant_waypoint_does_not_trigger_a_false_recall(self):
        # The actual westward detour from F43352..43824. With no fresh
        # terrain the game's pathfinder, not the euclidean gap, steers the leg.
        s=road_map()
        s.update(session='twin',house=1,seat='ally',bot=dict(active=True,slot=2,
                 domains=15,human_house=0),survey={},frame=43352)
        troops=people(100,167,110)
        s['objects']=troops+[obj(1,'YACNST',3,(89,168)),obj(2,'NACNST',3,(167,169),side=2)]
        for u in troops:
            u['moving']=0
        wave=StrikeWave(GRID)
        book=TargetBook(GRID)
        wave.advance(s,book)
        self.assertTrue(wave.members)
        wave._stage('攻坚',(167,169))
        for x,y in [(100,167),(95,166),(92,164),(89,164),(85,162),(81,162),(77,162)]:
            for u in troops:
                u.update(moving=1,cell=[x,y])
            s['frame']+=80
            wave.advance(s,book)
        self.assertFalse(wave.reason)
        self.assertGreater(wave.motion.steps,4)
        self.assertEqual(wave.phase,'攻坚')
        # The same moving flag with no displacement must still time out.
        s['frame']+=500
        wave.advance(s,book)
        self.assertIn('受阻',wave.reason)

    def test_engineer_trace_does_not_restart_on_backtracking(self):
        tracker=MarchProgress()
        pts=[(76,155),(57,155),(49,147),(55,137),(70,128),(93,128),(110,135),
             (129,134),(149,126),(153,127)]
        for n,(x,y) in enumerate(pts+pts[::-1]):
            tracker.advanced(29128+n*240,people(x,y,1))
        self.assertEqual(tracker.steps,len(pts)-1)

    def test_large_columns_split_only_onto_clear_revealed_cells(self):
        s=road_map()
        s['survey'].pop('roads')
        cells=[(x,y) for x in range(12,37,4) for y in range(12,37,4)]
        s['survey'].update(explored=cells,terrain=[[x,y,0,4,0,0,0,1,1,0,2] for x,y in cells])
        team={u['id']:u for u in people(16,16,110)}
        slots=march_slots(s,(24,24),team)
        self.assertEqual(set(slots),set(team))
        self.assertGreater(len(set(slots.values())),2)
        s['survey']['explored']=[(24,24)]
        self.assertFalse(march_slots(s,(24,24),team))

    def test_staging_off_lattice_across_hairpin_requires_real_arrival(self):
        s=road_map()
        s['survey']['roads']=[[y,x,b,4,0] for y in range(10,42) for x,b in ((10,20),(22,40))]
        s['survey']['roads'].append([10,21,21,4,0])
        s['survey']['stride']=8
        team={u['id']:u for u in people(19,25,110)}
        wave=StrikeWave(GRID)
        wave._stage('集结',(25,25))
        slots=march_slots(s,wave.point,team)
        self.assertEqual(len(set(slots.values())),5)
        self.assertTrue(all(x>21 for x,y in slots.values()))
        self.assertFalse(wave._arrivals(s,team,11,dict.fromkeys(team,6)))
        s['survey']['roads'].append([25,21,21,4,2])
        s['survey']['frame']=s['frame']=88
        self.assertFalse(wave._arrivals(s,team,11,dict.fromkeys(team,6)))
        s['survey']['roads'][-1][-1]=0
        s['survey']['frame']=s['frame']=136
        self.assertEqual(wave._arrivals(s,team,11,dict.fromkeys(team,6)),set(team))

    def test_replan_when_missing_span_is_scouted(self):
        s=road_map()
        route=ColumnRoute()
        team=people(22,49)
        s['survey']['roads']=[r for r in s['survey']['roads'] if r[1]!=41]
        route.plan(s,team,(108,50))
        self.assertFalse(route.complete)
        s['survey']['roads']=road_map()['survey']['roads']
        s['frame']=s['survey']['frame']=88
        self.assertFalse(route.invalidated(s))
        s['frame']=s['survey']['frame']=184
        self.assertTrue(route.invalidated(s))
        route.plan(s,team,(108,50))
        self.assertTrue(route.complete)
