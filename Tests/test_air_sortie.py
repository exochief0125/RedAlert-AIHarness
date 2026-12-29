"""Airport sorties using seat snapshots and final mailbox acknowledgements."""
import unittest

from air_sortie import AirSortie
from bot_rules import PAD_AIRCRAFT
from field_command import FieldCommand
from mission_memory import MissionMemory
from player_priority import Priority
from production import BotPlayer
from start_scout import Search
from super_fire import SuperFire
from test_force_plan import seat, wave
from test_strike_wave import GRID, HOME, GOAL, ids, obj


LOADS = dict(ORCA=1, BEAG=1, STORM=1, FORTRESS=2, FOX=2, BLIGHT=6,
             VENOM=2, LIONH=1, HBIRD=2, DUST=4, SEIZER=3)
SUPPORT = {'HBIRD', 'DUST', 'SEIZER'}


def jet(i, code='BEAG', **kw):
    # A parked BEAG from the allied seat had mission 11 and one round.
    return dict(obj(i, code, 2, HOME, Ammo=LOADS[code], mission=11, WeaponReady=1), **kw)


def attack(target=40, plane=10):
    return dict(op='attack', units=[plane], target=target)


def fly(op='attack_move', units=(10,)):
    return dict(op=op, units=list(units), cell=GOAL)


LAND = dict(op='enter', units=[10], target=3)


class AirSortieTests(unittest.TestCase):
    def setUp(self):
        self.s = seat()
        self.plane = jet(10)
        self.enemy = obj(40, 'NAWEAP', 3, GOAL, side=2)
        self.objects = self.s['objects']
        self.objects.extend([obj(3, 'GAAIRC', 3, HOME), self.plane, self.enemy])
        self.air = AirSortie()

    def tick(self, *actions, delta=8, scouts=None, status='Ok', **kw):
        self.s['frame'] += delta
        orders = list(actions)
        marks = [] if scouts is None else scouts
        self.air.batch(self.s, orders, marks, **kw)
        self.assertLessEqual(len(orders), 32)
        self.assertEqual(len(ids(orders)), len(set(ids(orders))))
        self.assertTrue(all(0 <= n < len(orders) for n in marks))
        self.air.receipt(orders, dict(statuses=[status]*len(orders)), self.s['frame'])
        return orders

    def fog(self):
        self.objects.remove(self.enemy)
        search=Search((tuple(HOME),tuple(GOAL)))
        search.observe(self.s)
        return search

    def test_shared_public_marker_scout_only_once_returns_after_pass(self):
        search=self.fog()
        self.objects.append(jet(11))
        priority,field,player=self.controllers()
        field.search=search
        orders=[]
        self.air.drive(self.s,orders,[],priority,field,player)
        self.assertEqual(orders,[fly('move')])
        self.assertFalse(search.sent)
        self.air.receipt(orders,dict(statuses=['Ok']),self.s['frame'])
        self.assertEqual(search.sent,{tuple(GOAL):(self.s['frame'],True)})
        self.assertNotIn(tuple(GOAL),search.checked)
        self.plane.update(mission=2,moving=1,cell=[154,90])
        self.assertEqual(self.tick(delta=40,search=search),[])
        self.plane['cell']=[158,90]
        search.observe(self.s)
        self.assertIn(tuple(GOAL),search.checked)
        self.assertEqual(self.tick(delta=40,search=search),[LAND])
        self.assertFalse(self.tick(search=search))

    def test_recon_power_or_player_or_model_keeps_priority(self):
        search=self.fog()
        for kw in [dict(hold=True),dict(auto=False),dict(reserved={10}),dict(directed={10})]:
            self.assertFalse(self.tick(search=search,**kw))
        for power in ['SpySatSpecial','SpyPlaneSpecial','RavenSpecial','ReconSortieSpecial']:
            self.s['superweapons']=[dict(type=power,ready=True)]
            self.assertFalse(self.tick(search=search))
        self.s['superweapons'][0]['ready']=False
        self.assertFalse(search.sent)
        self.assertEqual(self.tick(search=search,status='Rejected'),[fly('move')])
        self.assertFalse(search.sent)
        self.assertEqual(self.tick(search=search,delta=40),[fly('move')])
        self.plane.update(mission=2,moving=1,cell=[130,90])
        self.objects.append(self.enemy)
        self.assertEqual(self.tick(attack(),search=search),[attack()])

    def test_known_inhibitor_keeps_charge_and_allows_one_aircraft(self):
        search=self.fog()
        self.s['superweapons']=[dict(type='RavenSpecial',ready=True)]
        self.objects.append(obj(42,'NASCOM',3,[152,87],side=2,Online=1))
        priority,field,player=self.controllers()
        field.search=search
        fire=SuperFire()
        fire.observe(self.s,priority)
        self.assertIsNone(fire.advance(self.s,priority,field,[]))
        self.assertEqual(self.tick(search=search),[fly('move')])

    def test_hidden_inhibitor_stalled_charge_hands_off_after_96_frames(self):
        search=self.fog()
        self.s['superweapons']=[dict(type='RavenSpecial',ready=True)]
        priority,field,player=self.controllers()
        field.search=search
        fire=SuperFire()
        fire.observe(self.s,priority)
        special=fire.advance(self.s,priority,field,[])
        self.assertEqual(special['product'],'RavenSpecial')
        fire.sent(self.s['frame'],special)
        self.s['frame']+=88
        search.observe(self.s)
        fire.observe(self.s,priority)
        self.assertIsNone(search.priority(air=True))
        self.s['frame']+=8
        search.observe(self.s)
        fire.observe(self.s,priority)
        self.assertEqual(search.priority(air=True),tuple(GOAL))
        self.assertIsNone(fire.advance(self.s,priority,field,[]))
        self.assertEqual(self.tick(search=search),[fly('move')])
        self.assertNotIn(tuple(GOAL),search.checked)

    def test_consumed_recon_power_preserves_scout_reservation(self):
        search=self.fog()
        self.s['superweapons']=[dict(type='RavenSpecial',ready=True)]
        priority,field,player=self.controllers()
        field.search=search
        fire=SuperFire()
        fire.observe(self.s,priority)
        special=fire.advance(self.s,priority,field,[])
        fire.sent(self.s['frame'],special)
        self.s['superweapons'][0]['ready']=False
        self.s['frame']+=96
        search.observe(self.s)
        fire.observe(self.s,priority)
        self.assertFalse(fire.rejected)
        self.assertIsNone(search.priority(air=True))
        self.assertFalse(self.tick(search=search))

    def test_scout_never_takes_ground_support_aircraft_or_diverts_an_urgent_strike(self):
        search=self.fog()
        for code in SUPPORT:
            self.plane.update(jet(10,code))
            self.assertFalse(self.tick(search=search))
        self.plane.update(jet(10,'FORTRESS',Ammo=1))
        self.assertFalse(self.tick(search=search))
        self.plane.update(jet(10))
        self.objects.append(self.enemy)
        self.assertEqual(self.tick(search=search),[attack()])
        self.air=AirSortie()
        self.enemy.update(kind=1,type='HTNK',cell=[110,90])
        self.assertEqual(self.tick(search=search),[attack()])
        self.assertFalse(search.sent)

    def test_scout_without_progress_recalls_and_never_claims_sight(self):
        search=self.fog()
        self.assertEqual(self.tick(search=search),[fly('move')])
        self.plane.update(mission=2,moving=1,cell=[130,90])
        self.assertFalse(self.tick(search=search,delta=40))
        self.assertEqual(self.tick(search=search,delta=81),[LAND])
        self.assertNotIn(tuple(GOAL),search.checked)

    def test_all_eleven_airfield_types_accept_a_visible_vehicle(self):
        self.assertEqual(set(LOADS), PAD_AIRCRAFT)
        self.enemy.update(type='HTNK', kind=1)
        for code in LOADS:
            with self.subTest(code=code):
                self.air = AirSortie()
                self.plane.update(jet(10, code))
                self.assertEqual(self.tick(attack(), auto=False), [attack()])

    def test_support_planes_never_bomb_buildings_or_volunteer(self):
        for code in SUPPORT:
            with self.subTest(code=code):
                self.air = AirSortie()
                self.plane.update(jet(10, code))
                self.assertFalse(self.tick(attack()))
                self.assertFalse(self.tick())

    def test_automatic_strike_and_aimed_commands_resolve_to_a_real_target(self):
        for actions in ([], [fly()], [fly('force_attack')], [dict(fly('plan_waypoint'), waypoint=4)]):
            with self.subTest(actions=actions):
                self.air = AirSortie()
                self.assertEqual(self.tick(*actions, front=GOAL), [attack()])
                self.plane.update(mission=1, target=40, moving=1)
                self.assertFalse(self.tick(fly(), delta=48))
                self.plane.update(jet(10))

    def test_explicit_target_beats_a_higher_ranked_vehicle(self):
        self.objects.append(obj(41, 'HTNK', 1, GOAL, side=2))
        self.assertEqual(self.tick(attack()), [attack()])

    def test_no_lock_on_allies_neutrals_civilians_or_unseen_contacts(self):
        for change in (dict(side=0), dict(side=1), dict(side=3), dict(shared=True),
                       dict(kind=0, type='CIV1'), dict(hp=0), dict(iron_curtain_frames=50),
                       dict(kind=2, type='WIDOW'), dict(kind=1, type='ZEP'),
                       dict(kind=2, type='VENOM'), dict(constructing=True)):
            with self.subTest(change=change):
                self.air = AirSortie()
                self.enemy.update(dict(obj(40, 'NAWEAP', 3, GOAL, side=2), **change))
                self.assertFalse(self.tick(attack()))
                self.assertFalse(self.tick())
        self.objects.remove(self.enemy)
        self.assertFalse(self.tick(attack()))

    def test_shared_aircraft_with_unknown_type_never_breaks_a_valid_order(self):
        self.objects.append(obj(21, None, 2, GOAL, side=2, shared=True))
        self.assertEqual(self.tick(attack()), [attack()])

    def test_hold_reservations_capture_targets_and_partial_reload(self):
        self.assertFalse(self.tick(auto=False))
        self.assertFalse(self.tick(attack(), hold=True))
        self.assertFalse(self.tick(attack(), reserved={10}))
        self.assertFalse(self.tick(attack(), avoid={40}))
        self.assertFalse(self.tick(avoid={40}))
        self.plane.update(jet(10, 'FORTRESS', Ammo=1))
        self.assertFalse(self.tick(attack()))
        self.plane['Ammo'] = 2
        self.assertEqual(self.tick(), [attack()])

    def test_empty_and_returning_planes_cannot_be_retasked(self):
        self.plane['Ammo'] = 0
        self.assertFalse(self.tick(attack()))
        self.plane.update(cell=GOAL, mission=1, moving=1, target=40)
        self.assertEqual(self.tick(fly()), [LAND])
        for mission in (7, 12):
            self.plane.update(Ammo=1, mission=mission)
            self.assertFalse(self.tick(attack(), delta=128))
        self.plane.update(jet(10))
        self.assertFalse(self.tick(delta=64))
        self.assertEqual(self.tick(delta=48), [attack()])

    def test_one_scout_pass_returns_to_own_pad_and_does_not_loop(self):
        marks = [0]
        self.assertEqual(self.tick(fly('move'), scouts=marks), [fly('move')])
        self.assertFalse(marks)
        self.plane.update(cell=[128,90], moving=1, mission=2, destination=GOAL)
        self.assertFalse(self.tick(fly(), delta=40))
        self.plane['cell'] = [159,90]
        self.assertEqual(self.tick(delta=40), [LAND])
        self.plane.update(mission=7, destination=HOME)
        self.assertFalse(self.tick(fly('move'), delta=40))
        self.plane.update(jet(10), destination=None)
        self.assertFalse(self.tick(delta=64, auto=False))
        self.assertFalse(self.tick(fly('move'), delta=48, auto=False))

    def test_dark_coordinate_never_becomes_an_unrelated_bombing_run(self):
        self.enemy['cell'] = [50,90]
        self.assertEqual(self.tick(fly()), [fly('move')])
        self.plane.update(cell=[125,90], moving=1, mission=2)
        self.assertFalse(self.tick(delta=40))
        self.assertEqual(self.tick(delta=100), [LAND])

    def test_blind_attack_sends_only_one_probe_and_orphan_flights_go_home(self):
        self.objects.remove(self.enemy)
        self.objects.extend([jet(11), jet(12)])
        probes = self.tick(fly(units=(10,11,12)))
        self.assertEqual(len(ids(probes)), 1)
        self.assertEqual(probes[0]['op'], 'move')
        for mission in (1, 2, 5, 11):
            with self.subTest(mission=mission):
                self.air = AirSortie()
                self.plane.update(mission=mission, cell=GOAL, moving=1)
                self.assertEqual(self.tick(), [LAND])

    def test_loss_of_sight_diverts_once_then_returns(self):
        self.assertEqual(self.tick(attack()), [attack()])
        self.plane.update(cell=[140,90], mission=1, target=40, moving=1)
        self.enemy['shared'] = True
        self.objects.append(obj(41, 'HTNK', 1, GOAL, side=2))
        self.assertEqual(self.tick(delta=32), [attack(41)])
        self.plane['target'] = 41
        self.objects[-1]['hp'] = 0
        self.objects.append(obj(42, 'HTNK', 1, GOAL, side=2))
        self.assertEqual(self.tick(delta=32), [LAND])

    def test_no_progress_or_ammo_spent_breaks_a_stalled_run(self):
        self.assertEqual(self.tick(), [attack()])
        self.plane.update(cell=GOAL, mission=1, moving=1, target=40)
        self.assertFalse(self.tick(delta=40))
        self.assertEqual(self.tick(delta=160), [LAND])

    def test_refused_strike_is_not_active_or_repeated_immediately(self):
        self.assertEqual(self.tick(attack(), status='Refused'), [attack()])
        self.assertFalse(self.air.summary())
        self.assertFalse(self.tick(attack()))
        self.assertFalse(self.tick(attack(), delta=48))
        self.objects.append(obj(41, 'HTNK', 1, GOAL, side=2))
        self.assertEqual(self.tick(), [attack(41)])

    def test_ack_follows_target_after_ground_order_indices_change(self):
        self.objects.append(obj(11, 'MTNK', 1))
        orders = [attack()]
        self.air.batch(self.s, orders, [])
        orders.insert(0, fly(units=(11,)))
        self.air.receipt(orders, dict(statuses=['Refused', 'Ok']), self.s['frame'])
        self.assertTrue(self.air.summary())
        self.plane.update(mission=1, moving=1, cell=GOAL, target=40)
        self.enemy['shared'] = True
        self.assertEqual(self.tick(delta=48), [LAND])

    def test_foreign_pad_is_not_a_landing_site_and_new_session_forgets_old_aim(self):
        self.assertEqual(self.tick(fly('move')), [fly('move')])
        self.plane.update(cell=GOAL, moving=1, mission=2)
        self.objects.append(obj(12, 'GAAIRC', 3, GOAL, side=1))
        self.assertEqual(self.tick(delta=40), [LAND])
        self.s.update(frame=0, session='next')
        self.plane.update(jet(10))
        self.assertEqual(self.tick(fly('move')), [fly('move')])

    def test_mixed_patrol_keeps_ground_route_and_other_scout_indices(self):
        self.objects.extend([obj(11, 'MTNK', 1), obj(12, 'ADOG'), obj(13, 'ZEP', 1)])
        priority, field, player = self.controllers()
        orders, errors, marks = player.compile(self.s, self.s, [
            dict(op='patrol', units=[10,11,13], path=[GOAL, HOME]), fly('scout', (12,))])
        self.assertFalse(errors)
        self.air.drive(self.s, orders, marks, priority, field, player)
        self.assertEqual(set(player.routes), {(11,13)})
        self.assertEqual(orders[0], fly(units=(11,13)))
        self.assertEqual([orders[i] for i in marks], [fly('move', (12,))])
        self.assertIn(attack(), orders)
        self.assertEqual(ids(orders).count(10), 1)

    def test_spawned_aircraft_cannot_be_sent_or_left_on_patrol(self):
        self.objects.remove(self.plane)
        self.objects.extend(obj(i, t, 2, HOME, Ammo=1) for i, t in
                            enumerate(('VENTREX', 'WIDOW', 'HORNET', 'V3ROCKET'), 20))
        route = {(20,21,22,23): [[GOAL,HOME], 0, 200]}
        self.assertFalse(self.tick(fly(units=(20,21,22,23)), routes=route))
        self.assertFalse(route)

    def test_plan_connect_cannot_double_command_an_aircraft(self):
        self.objects.append(obj(11, 'MTNK', 1))
        orders = self.tick(fly('plan_connect', (10,11)))
        self.assertIn(fly('plan_connect', (11,)), orders)
        self.assertNotIn(10, ids([a for a in orders if a['op']=='plan_connect']))

    def test_return_has_priority_when_only_one_mailbox_slot_remains(self):
        self.objects.append(jet(11))
        self.plane.update(cell=GOAL, moving=1, mission=1, Ammo=0)
        queues = [dict(op='queue', product='E1', units=[]) for _ in range(31)]
        self.assertEqual(self.tick(*queues), queues+[LAND])

    def controllers(self):
        priority, field, player = Priority(GRID), FieldCommand(GRID), BotPlayer()
        player.session = self.s['session']
        priority.publish(self.s)
        field.observe(self.s, priority)
        return priority, field, player

    def test_drive_follows_the_main_wave_and_protects_capture_targets(self):
        wave(self.s)
        self.objects.append(obj(41, 'HTNK', 1, [70,90], side=2))
        priority, field, player = self.controllers()
        orders = []
        self.air.drive(self.s, orders, [], priority, field, player)
        self.assertEqual(orders, [attack(41)])
        self.air = AirSortie()
        field.advance(self.s, priority, player, None, MissionMemory(), [], [])
        self.assertTrue(field.wave.members)
        self.assertEqual(field.wave.target['cell'], GOAL)
        # The main force is approaching the yard and factory, far from tank 41.
        self.s['frame'] += 8
        orders = []
        self.air.drive(self.s, orders, [], priority, field, player)
        self.assertEqual(orders, [attack(40)])
        self.air = AirSortie()
        self.objects.append(obj(81, 'ENGINEER'))
        capture = dict(op='capture', units=[81], target=40)
        orders = [capture]
        self.air.drive(self.s, orders, [], priority, field, player)
        self.assertEqual(orders, [capture, attack(5)])
        self.air = AirSortie()
        priority.reserved.add(10)
        orders = []
        self.air.drive(self.s, orders, [], priority, field, player)
        self.assertFalse(orders)

    def test_adjacent_airfields_planes_return_to_their_own_pad(self):
        # The two right-hand slots of the left field are nearer the other
        # field's NW corner in the observed eight-plane formation.
        self.objects.remove(self.plane)
        next(b for b in self.objects if b['id']==3)['cell'] = [102,152]
        self.objects.append(obj(4, 'GAAIRC', 3, [105,152]))
        planes = [jet(10+4*side+n,'FORTRESS',cell=[102+3*side+dx,152+dy])
                  for side in range(2)
                  for n,(dx,dy) in enumerate(((1,0),(1,3),(2,1),(2,4)))]
        self.objects.extend(planes)
        self.assertEqual(len(ids(self.tick())), 8)
        for plane in planes:
            plane.update(mission=1, cell=GOAL, moving=1, Ammo=0)
        self.assertCountEqual(self.tick(delta=100), [
            dict(op='enter', units=[10,11,12,13], target=3),
            dict(op='enter', units=[14,15,16,17], target=4)])

    def test_partly_armed_airborne_jet_can_be_redirected_near_the_pad(self):
        self.plane.update(jet(10,'BLIGHT',Ammo=3,mission=2,moving=1))
        self.assertEqual(self.tick(attack(),directed={10}), [attack()])

    def test_total_assault_first_ready_frame_counts_only_real_launches(self):
        self.plane.update(jet(10,'FORTRESS',Ammo=1,mission=0))
        priority, field, player = self.controllers()
        priority.receive(1,'全体进攻',self.s)
        field.observe(self.s,priority)
        self.assertFalse(priority.advance(self.s,player))
        self.assertNotIn(10,priority.attack.sent)
        self.s['frame'] += 8
        self.plane['Ammo'] = 2
        orders = priority.advance(self.s,player)
        self.air.drive(self.s,orders,[],priority,field,player,urgent=True)
        self.assertIn(10,ids(orders))
        self.assertIn(10,priority.attack.sent)

    def test_player_assault_interrupts_scout_then_withdrawal_splits_ground_and_air(self):
        self.objects.append(obj(11, 'MTNK', 1, HOME))
        priority, field, player = self.controllers()

        def command(mid, text):
            self.s['frame'] += 8
            priority.publish(self.s)
            priority.receive(mid, text, self.s)
            field.observe(self.s, priority)
            orders = priority.advance(self.s, player)
            self.air.drive(self.s, orders, [], priority, field, player, urgent=True)
            self.air.receipt(orders, dict(statuses=['Ok']*len(orders)), self.s['frame'])
            return orders

        self.assertEqual(self.tick(fly('move'), scouts=[0]), [fly('move')])
        self.plane.update(mission=2, moving=1, cell=[132,90])
        self.assertCountEqual(command(1, '全体进攻'), [fly(units=(11,)), attack()])
        self.plane.update(mission=1, target=40)
        self.assertCountEqual(command(2, '全军撤退'), [dict(op='move', units=[11], cell=HOME), LAND])
        self.assertTrue(field.hold)
        self.plane.update(mission=7, destination=HOME)
        orders = []
        self.air.drive(self.s, orders, [], priority, field, player)
        self.assertFalse(orders)
        # The first observation back on the pad can coincide with a fresh
        # player assault. A delivered plane is then part of the whole army.
        priority.delivered.add(10)
        self.s['frame'] += 80
        self.plane.update(jet(10), destination=None)
        self.assertCountEqual(command(3, '全体进攻'), [fly(units=(11,)), attack()])
        self.assertFalse(field.hold)
