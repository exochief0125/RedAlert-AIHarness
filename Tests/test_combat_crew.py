"""Offline regressions for crewed vehicles in automatic and model-led attacks."""
import unittest

from assault_roster import roster
from field_command import FieldCommand
from force_plan import ForcePlan
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from raid_target import TargetBook
from strike_wave import StrikeWave, mobilizable
from test_force_plan import seat, wave
from test_strike_wave import GRID, HOME, GOAL, ids, obj


def fortress(i, count=4, cell=HOME):
    return obj(i, 'BFRT', 1, cell, PassengerCount=count, TransportSpaceLeft=4-count)


class CrewRosterTests(unittest.TestCase):
    def test_fortresses_and_other_fighting_crews_count_once_per_vehicle(self):
        s = seat()
        vehicles = [fortress(100+n, n) for n in (0, 1, 4)]
        others = 'APOC CNTR JACKAL SHINBOT DRACO CYCL GHTNK STNK'.split()
        vehicles.extend(obj(i, t, 1, PassengerCount=1) for i, t in enumerate(others, 200))
        s['objects'].extend(vehicles)
        self.assertEqual(roster(s)[0], vehicles)
        plan = ForcePlan()
        plan.observe(s)
        for u in vehicles:
            with self.subTest(code=u['type'], passengers=u['PassengerCount']):
                self.assertTrue(mobilizable(u))
                self.assertEqual(plan.at_home[u['type']], 3 if u['type']=='BFRT' else 1)
        self.assertEqual(plan.reserve['ground'], len(vehicles))

    def test_delivery_and_repair_units_stay_out_of_the_army(self):
        s = seat()
        cargo = [obj(i, t, 1, PassengerCount=1) for i, t in
                 enumerate('HTK SCAR AHMV DRIL LCRF'.split(), 100)]
        repair = [obj(i, t, 1, PassengerCount=1, can_heal=True) for i, t in
                  enumerate('FV AMC TENGU STING'.split(), 200)]
        s['objects'].extend(cargo+repair)
        self.assertEqual(roster(s)[0], [])
        # An unknown gunner could be an engineer even without a healing flag.
        s['objects'].extend(dict(u, id=u['id']+100, can_heal=False) for u in repair)
        plan = ForcePlan()
        plan.observe(s)
        self.assertFalse(plan.at_home)
        self.assertEqual(plan.reserve['ground'], 0)
        for u in s['objects']:
            if u['kind']==1:
                self.assertFalse(mobilizable(u), u)

    def test_existing_members_survive_boarding_and_player_reservations_win(self):
        s = seat()
        wave(s)
        tanks = [fortress(100, 0), fortress(101, 1), fortress(102), fortress(103)]
        s['objects'].extend(tanks)
        army, book = StrikeWave(GRID), TargetBook(GRID)
        self.assertNotIn(tanks[-1], roster(s, reserved={103})[0])
        for count in (0, 1, 4):
            tanks[0].update(PassengerCount=count, TransportSpaceLeft=4-count)
            s['frame'] += 12
            orders = army.advance(s, book, protected={103})
            self.assertTrue({100, 101, 102} <= army.members, army.members)
            self.assertNotIn(103, army.members)
            self.assertNotIn(103, ids(orders))


class CrewOrderTests(unittest.TestCase):
    def setUp(self):
        self.s = seat()
        self.field = FieldCommand(GRID)
        self.priority = Priority(GRID)
        self.player = BotPlayer()
        self.tanks = [fortress(i) for i in range(100, 107)]
        self.s['objects'].extend(self.tanks)
        self.order = dict(op='attack_move', units=list(range(100, 107)), cell=GOAL)

    def observe(self):
        self.priority.publish(self.s)
        self.field.observe(self.s, self.priority)

    def screen(self, *orders):
        clean, _ = self.priority.protect(self.s, self.s, self.player, list(orders))
        return self.field.screen(self.s, clean, [], self.player)[0]

    def advance(self, orders):
        return self.field.advance(self.s, self.priority, self.player, None, MissionMemory(), orders, [])

    def test_frame_59416_seven_loaded_fortresses_can_advance_together(self):
        # Decision 59416 used observation 59008. Keep the original ID order and cells.
        column = [(489479,115,157), (498986,114,157), (509759,120,148),
                  (528750,120,157), (538594,115,158), (548849,115,159), (558401,120,152)]
        self.s.update(frame=59416, objects=[obj(4808, 'GACNST', 3, (96,152))])
        for i, x, y in column:
            self.s['objects'].append(dict(fortress(i, 4, (x,y)), mission=11, hp=1250, max=1250))
        order = dict(op='attack_move', units=[i for i, _, _ in column], cell=[47.6,79.5])
        self.observe()
        self.assertEqual(self.screen(order), [order])
        self.assertEqual(self.field.screened, 0)

    def test_no_singletons_scattered_units_or_long_moves(self):
        self.observe()
        self.assertFalse(self.screen(dict(self.order, units=[100])))
        self.assertFalse(self.screen(dict(self.order, op='move')))
        self.assertFalse(self.screen(dict(op='attack', units=self.order['units'], target=5,
                                          cell=GOAL)))
        for u in self.tanks[:3]:
            u['cell'] = [72,90]
        self.assertFalse(self.screen(self.order))

    def test_direct_attack_never_borrows_player_or_main_wave_units(self):
        self.observe()
        self.priority.reserved.add(100)
        self.field.wave.members.add(101)
        self.assertEqual(ids(self.screen(self.order)), [102,103,104,105,106])
        self.assertFalse(self.screen(dict(op='enter', units=[110], target=101)))
        self.field.wave.members.add(102)
        self.assertFalse(self.screen(self.order))
        self.field.wave.members.clear()
        self.field.hold = True
        self.assertFalse(self.screen(self.order))

    def test_same_frame_enter_protects_the_vehicle_in_either_order(self):
        wave(self.s)
        self.tanks[0].update(PassengerCount=1, TransportSpaceLeft=3)
        self.s['objects'].append(obj(110, 'E1'))
        enter = dict(op='enter', units=[110], target=100)
        self.observe()
        for orders in ((self.order, enter), (enter, self.order)):
            kept = self.screen(*orders)
            self.assertIn(enter, kept)
            self.assertIn(dict(self.order, units=list(range(101,107))), kept)
        extra = self.advance([enter])
        self.assertTrue(self.field.wave.members)
        self.assertNotIn(100, self.field.wave.members)
        self.assertTrue({100,110}.isdisjoint(ids(extra)))

    def test_accepted_enter_waits_for_last_rider_before_release(self):
        self.tanks[0].update(PassengerCount=2, TransportSpaceLeft=2)
        riders = [obj(110, 'E1'), obj(111, 'GGI')]
        self.s['objects'].extend(riders)
        self.observe()
        enter = dict(op='enter', units=[110,111], target=100)
        self.field.receipt([enter], dict(statuses=['Ok']), self.s['frame'])
        for n, rider in enumerate(riders):
            rider.update(moving=1, mission=3)
            self.s['frame'] += 12
            self.observe()
            self.assertTrue({100,rider['id']} <= self.field.protected)
            self.assertEqual(ids(self.screen(self.order)), list(range(101,107)))
            self.s['objects'].remove(rider)
            self.tanks[0].update(PassengerCount=3+n, TransportSpaceLeft=1-n)
        self.s['frame'] += 12
        self.observe()
        self.assertTrue({100,110,111}.isdisjoint(self.field.protected))
        self.assertEqual(self.screen(self.order), [self.order])

    def test_failed_enter_does_not_lock_the_vehicle(self):
        self.tanks[0].update(PassengerCount=1, TransportSpaceLeft=3)
        self.s['objects'].append(obj(110, 'E1'))
        self.observe()
        enter = dict(op='enter', units=[110], target=100)
        self.field.receipt([enter], dict(statuses=['Rejected']), self.s['frame'])
        self.assertEqual(self.screen(self.order), [self.order])

    def test_automatic_boarding_owns_both_until_observation(self):
        wave(self.s)
        self.tanks[0].update(PassengerCount=1, TransportSpaceLeft=3)
        rider = obj(110, 'E1', cell=HOME)
        self.s['objects'].append(rider)
        self.observe()
        extra = self.advance([])
        self.assertIn(dict(op='enter', units=[110], target=100), extra)
        self.assertTrue(self.field.wave.members)
        self.assertTrue({100,110}.isdisjoint(self.field.wave.members))
        self.assertTrue({100,110} <= self.field.support.crews.reserved)
        self.field.receipt(extra, dict(statuses=['Ok']*len(extra)), self.s['frame'])
        self.s['frame'] += 12
        self.observe()
        self.assertTrue({100,110} <= self.field.support.crews.reserved)
        self.s['objects'].remove(rider)
        self.tanks[0].update(PassengerCount=2, TransportSpaceLeft=2)
        self.s['frame'] += 12
        self.observe()
        self.assertFalse(self.field.support.crews.reserved)
