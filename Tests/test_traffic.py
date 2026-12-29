"""Offline VERA snapshots. Only a change of cell counts as actual motion."""
from math import dist
import unittest

from battle_map import Grid
from factory_space import apron, building_cells
from traffic import Space, Traffic


def obj(uid, cell, code='HTNK', kind=1, **attrs):
    return dict(dict(id=uid, type=code, kind=kind, side=0, cell=list(cell), hp=250,
                     moving=False, target=None, PassengerCount=0), **attrs)


def floor(x, y, zone=1, foot=1, track=1):
    return [x, y, 0, 0, 0, 0, 0, foot, track, 0, zone]


def state(*units, factory='YABRCK', waiting=True, cells=None):
    buildings = [obj(99, [50, 50], factory, 3)] if factory else []
    line, code = ('Vehicle', 'YTNK') if factory == 'YAWEAP' else ('Infantry', 'INIT')
    if cells is None:
        cells = [floor(x, y) for x in range(36, 69) for y in range(36, 69)]
    return dict(session='lane-A', house=1, seat='ally', frame=100,
                bot=dict(active=True, slot=2, domains=15, human_house=0),
                objects=buildings+list(units), events=[],
                factories={line: dict(type=code, ready=True, queued=5)} if waiting else {},
                survey=dict(explored=[r[:2] for r in cells], terrain=cells))


def sent(orders, op='move'):
    return {i for a in orders if a['op'] == op for i in a['units']}


class TrafficTests(unittest.TestCase):
    def test_only_acknowledged_automatic_rallies_follow_moving_front(self):
        self.start(factory='YAWEAP',waiting=False)
        rally=dict(op='rally',units=[99],cell=[60,51])
        self.ctrl.rallies[99]=100
        self.ctrl.receipt([rally],{'statuses':['Ok']})
        self.assertEqual(self.tick(300),[])
        self.s['objects'].append(obj(81,[66,51],side=2))
        self.assertEqual(self.tick(340,protected={99}),[])
        orders=self.tick(400)
        self.assertEqual(sent(orders,'rally'),{99})
        self.assertGreaterEqual(dist(orders[0]['cell'],[66,51]),15)
        self.ctrl.receipt(orders,{'statuses':['Rejected']})
        self.assertEqual(self.ctrl.auto_points[99],(60,51))
        self.assertEqual(self.tick(440),[])
        self.assertEqual(sent(self.tick(570),'rally'),{99})
        self.ctrl.remember(self.s,[rally])
        self.ctrl.receipt([rally],{'statuses':['Ok']})
        self.assertEqual(self.tick(2000),[])
        self.assertNotIn(99,self.ctrl.auto_points)

    def test_destroyed_factory_or_enemy_miner_does_not_trigger_reroute(self):
        self.start(obj(82,[61,51],'HARV',1,side=2),factory='YAWEAP',waiting=False)
        self.ctrl.rallies[99]=100
        self.ctrl.receipt([dict(op='rally',units=[99],cell=[60,51])],{'statuses':['Ok']})
        self.assertEqual(self.tick(400),[])
        self.s['objects'][0]['hp']=0
        self.s['objects'].append(obj(81,[61,51],side=2))
        self.assertEqual(self.tick(500),[])
        self.assertFalse(self.ctrl.auto_points)

    def setUp(self):
        self.ctrl = Traffic()

    def start(self, *units, **kw):
        self.s = state(*units, **kw)
        self.ctrl.observe(self.s)

    def tick(self, frame, **kw):
        self.s['frame'] = frame
        self.ctrl.observe(self.s)
        return self.ctrl.advance(self.s, **kw)

    def test_single_blocker_needs_stalled_ready_product_and_real_clearance(self):
        tank = obj(1, [52, 51])
        self.start(tank)
        self.assertEqual(self.tick(124), [])
        orders = self.tick(148)
        self.assertEqual(sent(orders), {1})
        self.assertEqual(sent(orders, 'rally'), {99})
        self.assertNotIn('近600帧让路后移出原位人数', self.ctrl.summary())
        self.ctrl.receipt(orders, {'statuses': ['Ok'] * len(orders)})
        self.assertEqual(self.tick(156), [])
        self.assertNotIn('近600帧让路后移出原位人数', self.ctrl.summary())
        tank['cell'] = orders[0]['cell']
        self.s['factories'].clear()
        self.s['objects'].append(obj(2, [52, 51], 'INIT', 0))
        self.s['events'] = [dict(kind='birth', unit=2, frame=176)]
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.ctrl.summary()['近600帧让路后移出原位人数'], 1)
        self.assertEqual(self.ctrl.summary()['近600帧厂旁新生'], {'步兵': 1})
        self.assertNotIn('待出厂型号及持续帧', self.ctrl.summary())
        self.assertEqual(self.tick(820), [])
        self.assertEqual(self.ctrl.summary(), {})

    def test_single_waiting_guard_not_moved_for_wrong_production_lane(self):
        self.start(obj(1, [52, 51]), waiting=False)
        self.s['factories']['Vehicle'] = dict(type='YTNK', ready=True)
        self.assertEqual(self.tick(220), [])
        self.s['factories']['Infantry'] = dict(type='INIT', ready=True)
        self.assertEqual(self.tick(260), [])
        self.assertEqual(sent(self.tick(300)), {1})

    def test_moving_flag_is_not_progress_and_transit_gets_grace(self):
        self.start(obj(1, [55, 51], moving=True, destination=[85, 50]), factory='YAWEAP')
        self.assertEqual(self.tick(172), [])
        orders = self.tick(196)
        self.assertEqual(sent(orders), {1})
        info = self.ctrl.summary()['主要堵点'][0]
        self.assertEqual(info['有目的地仍卡住'], 1)
        self.assertEqual(info['厂'], ['车厂', 99])

    def test_solid_factory_ring_is_cleared_before_waiting_for_production_failure(self):
        # Same 2x3 footprint and full 14-blocker ring as traffic_probe.
        ring = [[x, y] for x in range(49, 53) for y in range(49, 54)
                if not (50 <= x <= 51 and 50 <= y <= 52)]
        self.s = state(*(obj(i, cell) for i, cell in enumerate(ring, 1)))
        self.s['factories']['Infantry'].update(ready=False, progress=20)
        orders = self.tick(100) or self.tick(124) or self.tick(140)
        self.assertTrue(sent(orders))
        self.assertTrue(any(tuple(ring[i-1]) in apron(self.s['objects'][0]) for i in sent(orders)))
        self.assertLess(self.s['frame']-100, 48)

    def test_queue_passing_the_gate_is_not_a_stopped_ring(self):
        tanks = [obj(i, [52+(i-1)//3, 50+(i-1)%3], moving=True, destination=[85, 50])
                 for i in range(1, 10)]
        self.start(*tanks)
        for frame in range(100, 244, 24):
            self.assertEqual(self.tick(frame), [])
            for tank in tanks:
                tank['cell'][0] += 1

    def test_accepted_but_immobile_gets_different_route_after_cooldown(self):
        self.start(obj(1, [52, 51]))
        first = self.tick(148)
        self.ctrl.receipt(first, {'statuses': ['Ok', 'Ok']})
        self.assertEqual(self.tick(180), [])
        self.assertEqual(self.tick(252), [])
        retry = self.tick(300)
        self.assertEqual(sent(retry), {1})
        self.assertNotEqual(first[0]['cell'], retry[0]['cell'])
        self.assertFalse(sent(retry, 'rally'))

    def test_rejected_move_and_rally_recover_earlier_without_claiming_success(self):
        self.start(obj(1, [52, 51]))
        orders = self.tick(148)
        self.ctrl.receipt(orders, {'statuses': ['Rejected', 'Rejected']})
        self.assertEqual(self.tick(164), [])
        retry = self.tick(204)
        self.assertEqual(sent(retry), {1})
        self.assertEqual(sent(retry, 'rally'), {99})
        previous = {a['op']: a['cell'] for a in orders}
        for a in retry:
            self.assertNotEqual(previous[a['op']], a['cell'], a['op'])
        self.assertNotIn('近600帧让路后移出原位人数', self.ctrl.summary())

    def test_do_not_steal_miner_engineer_mcv_passengers_or_protected_orders(self):
        self.start(obj(1, [52, 51], 'HARV'), obj(2, [52, 52], 'SMIN'),
                   obj(3, [52, 50], 'YENGINEER', 0), obj(4, [53, 51], 'PCV'),
                   obj(5, [54, 51], 'HTK', PassengerCount=1), obj(6, [55, 52]),
                   obj(7, [54, 52], shared=True), obj(8, [53, 52], side=1),
                   obj(9, [55, 50], 'ZEP'), obj(10, [55, 51], 'INIT', 0))
        orders = self.tick(220, protected={6, 99})
        self.assertEqual(sent(orders), {10})
        self.assertFalse(sent(orders, 'rally'))

    def test_never_override_deliberate_rally(self):
        self.start(obj(1, [52, 51]))
        self.ctrl.remember(self.s, [dict(op='rally', units=[99], cell=[70, 60])])
        orders = self.tick(220)
        self.assertEqual(sent(orders), {1})
        self.assertFalse(sent(orders, 'rally'))

    def test_infantry_leave_in_small_distinct_groups_while_queue_is_busy(self):
        army = [obj(i, [52+(i-1)//3, 50+(i-1)%3], 'INIT', 0) for i in range(1, 10)]
        self.start(*army)
        self.s['factories']['Infantry'].update(ready=False, progress=20)
        orders = [a for a in self.tick(172) if a['op'] == 'move']
        self.assertGreaterEqual(len(orders), 2)
        self.assertTrue(all(1 <= len(a['units']) <= 4 for a in orders))
        self.assertEqual(len(sent(orders)), sum(len(a['units']) for a in orders))
        self.assertEqual(len({tuple(a['cell']) for a in orders}), len(orders))

    def test_between_scans_queue_must_not_move_dead_or_already_departing_units(self):
        departing = obj(1, [52, 51])
        dead = obj(2, [52, 52])
        self.start(departing, dead)
        self.assertEqual(self.tick(148, limit=0), [])
        self.assertTrue(self.ctrl.summary().get('拥堵点数'))
        dead['hp'] = 0
        departing.update(cell=[55, 51], moving=True, destination=[75, 51])
        self.assertEqual(self.tick(156), [])

    def test_nearby_hostile_and_active_combat_prevent_detour(self):
        self.start(obj(1, [52, 51]), obj(2, [52, 50], target=20),
                   obj(3, [53, 51], TargetInRange=True), obj(4, [52, 52], deployed=True),
                   obj(5, [53, 52], mission=7), obj(20, [57, 50], side=2))
        self.assertEqual(self.tick(160), [])
        self.s['objects'][-1]['cell'] = [85, 70]
        self.s['events'] = [dict(kind='attacked', unit=1, frame=200)]
        self.assertEqual(self.tick(200), [])
        self.assertEqual(self.tick(240), [])
        self.assertEqual(sent(self.tick(304)), {1})

    def test_normal_march_and_stationary_guard_formation_are_not_roadblocks(self):
        army = [obj(i, [50+i, 51], moving=True, destination=[85, 50]) for i in range(1, 7)]
        self.start(*army, factory=None, waiting=False)
        for frame in range(124, 460, 24):
            for u in army:
                u['cell'][0] += 1
            self.assertEqual(self.tick(frame), [])
        for u in army:
            u.update(moving=False, destination=None)
        self.assertEqual(self.tick(700), [])
        self.assertFalse(self.ctrl.summary())

    def test_road_jam_orders_are_bounded_and_restore_long_distance_orders(self):
        self.ctrl = Traffic(Grid(126, 4, 3, 118, 110))
        army = [obj(i, [50+i, 51], moving=True, destination=[85, 50]) for i in range(1, 6)]
        self.start(*army, factory=None, waiting=False)
        self.ctrl.remember(self.s, [dict(op='attack_move', units=[u['id'] for u in army], cell=[85, 50])])
        self.assertEqual(self.tick(172), [])
        orders = self.tick(196, limit=2)
        self.assertEqual(len(orders), 2)
        self.assertEqual(len(sent(orders)), 2)
        self.assertGreaterEqual(dist(orders[0]['cell'], orders[1]['cell']), 4)
        self.assertIn('路段', self.ctrl.summary()['主要堵点'][0])
        for a in orders:
            army[a['units'][0]-1].update(cell=a['cell'], moving=False, destination=None)
        restored = self.tick(236)
        self.assertEqual(sent(restored, 'attack_move'), sent(orders))
        self.assertTrue(all(a['cell'] == [85, 50] for a in restored))

    def test_new_order_cancels_resume_and_protected_unit_not_reassigned(self):
        army = [obj(i, [52, 49+i]) for i in (1, 2)]
        self.start(*army)
        self.ctrl.remember(self.s, [dict(op='move', units=[1, 2], cell=[85, 50])])
        orders = self.tick(148, limit=2)
        self.assertEqual(sent(orders), {1, 2})
        for a in orders:
            army[a['units'][0]-1]['cell'] = a['cell']
        self.ctrl.remember(self.s, [dict(op='patrol', units=[1], cell=[64, 58])])
        self.assertEqual(self.tick(204, protected={2}), [])
        self.assertEqual(self.tick(256), [])

    def test_do_not_resume_blind_move_when_hostile_appears_at_detour_destination(self):
        tank = obj(1, [52, 51], moving=True, destination=[85, 50])
        self.start(tank)
        self.ctrl.remember(self.s, [dict(op='move', units=[1], cell=[85, 50])])
        orders = self.tick(196)
        self.assertEqual(sent(orders), {1})
        x, y = orders[0]['cell']
        tank.update(cell=[x, y], moving=False, destination=None)
        self.s['objects'].append(obj(20, [x+1, y], side=2))
        self.assertEqual(self.tick(244), [])

    def test_completed_destination_does_not_become_a_permanent_order(self):
        tank = obj(1, [80, 50], moving=True, destination=[85, 50])
        self.start(tank)
        self.ctrl.remember(self.s, [dict(op='move', units=[1], cell=[85, 50])])
        tank.update(cell=[85, 50], moving=False, destination=None)
        self.assertEqual(self.tick(148), [])
        # A later engine-driven repositioning must not revive the old route.
        tank['cell'] = [52, 51]
        self.assertEqual(self.tick(196), [])
        orders = self.tick(244)
        self.assertEqual(sent(orders), {1})
        tank['cell'] = orders[0]['cell']
        self.assertEqual(self.tick(292), [])

    def test_terrain_includes_only_explored_driveable_same_zone_unoccupied_cells(self):
        rows = [floor(52, 51), floor(60, 51, zone=2), floor(60, 52, track=0),
                floor(61, 52), floor(62, 52), floor(63, 52), floor(64, 52), floor(65, 52)]
        rows[3][4] = 1
        self.start(obj(1, [52, 51]), obj(2, [62, 52], side=1),
                   obj(3, [63, 52], 'YAPOWR', 3), cells=rows)
        self.s['survey']['explored'].remove([65, 52])
        self.assertEqual(self.tick(148), [])
        self.s['survey']['explored'].append([65, 52])
        # Barracks rally may use foot-only ground. The blocker is a tank.
        orders = self.tick(196)
        self.assertEqual([a for a in orders if a['op'] == 'move'],
                         [dict(op='move', units=[1], cell=[65, 52])])

    def test_alternate_does_not_cross_other_factory_or_enemy_threat_radius(self):
        plant = obj(100, [56, 50], 'YAWEAP', 3)
        self.start(obj(1, [52, 51]), plant, obj(9, [52, 65], side=2))
        space = Space(self.s, self.ctrl.exits, [], {})
        self.assertFalse(space.options.keys() & (apron(plant) | building_cells(plant)))
        orders = self.tick(148)
        self.assertEqual(sent(orders), {1})
        for a in orders:
            self.assertGreater(dist(a['cell'], [52, 65]), 9)
            self.assertNotIn(tuple(a['cell']), apron(plant) | building_cells(plant))

    def test_new_match_house_rollback_or_lost_slot_discard_all_pending_jobs(self):
        for change in ({'session': 'lane-B'}, {'house': 3}, {'frame': 12}, {'locked': True}):
            with self.subTest(change=change):
                self.ctrl = Traffic()
                self.start(obj(1, [52, 51]))
                orders = self.tick(148)
                self.assertEqual(sent(orders), {1})
                self.s.update(frame=188, factories={})
                self.s.update(change)
                self.s['objects'][-1]['cell'] = orders[0]['cell']
                self.assertEqual(self.tick(self.s['frame']), [])
                self.assertEqual(self.ctrl.summary(), {})
                self.assertFalse(self.ctrl.jobs)
                self.assertFalse(self.ctrl.rallies)


if __name__ == '__main__':
    unittest.main()
