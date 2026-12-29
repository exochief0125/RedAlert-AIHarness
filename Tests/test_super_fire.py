"""Live-seat superweapon dispatch, without running the game or calling a model."""
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace

from field_command import FieldCommand
from player_priority import Priority
from super_fire import SuperFire
from test_force_plan import seat,GRID,GOAL,obj
import test_priority_driver as driver


class SuperFireTest(TestCase):
    def setUp(self):
        self.s=seat()
        self.p=Priority(GRID)
        self.f=FieldCommand(GRID)
        self.fire=SuperFire()
        self.yard=obj(51,'NACNST',3,GOAL,side=2)
        self.s['objects'].append(self.yard)

    def go(self,name='PsychicDominatorSpecial',orders=()):
        self.s['superweapons']=[dict(type=name,ready=1)]
        self.fire.observe(self.s,self.p)
        return self.fire.advance(self.s,self.p,self.f,orders)

    def test_public_start_probes_rotate_with_no_hidden_targets_or_friendly_slots(self):
        from start_scout import Search
        self.s['objects'].remove(self.yard)
        homes=[(100,90),(74,105),(130,112),(157,91)]
        self.s['objects'].extend([obj(71,'GACNST',3,homes[0]),obj(72,'NACNST',3,homes[1],side=1)])
        self.s['survey']={'explored':[]}
        self.f.search=search=Search(homes)
        search.observe(self.s)
        for point,power in zip(homes[2:],('SpyPlaneSpecial','SpySatSpecial')):
            action=self.go(power)
            self.assertEqual(action,dict(op='superweapon',units=[],cell=list(point),product=power))
            self.assertFalse(search.checked)
        self.assertIsNone(self.go('NukeSpecial'))
        self.assertIsNone(self.go('ToxicStrikeSpecial'))
        self.assertIsNone(self.go('ReconSortieSpecial'))
        self.s['frame']+=2000
        self.s['survey']['explored']=[list(homes[2])]
        search.observe(self.s)
        self.assertEqual(self.go('ReconSortieSpecial')['cell'],list(homes[3]))

    def test_public_waypoints_read_only_declared_slots_and_never_match_assignments(self):
        from start_scout import markers
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'spawnmap.ini'
            path.write_text('[Basic]\nMaxPlayer=2\n[Waypoints]\n0=104048\n1=93160\n2=138046\n[SpawnLocations]\nMulti2=2')
            self.assertEqual(markers(path,GRID),((48,104),(160,93)))
            path.write_text('[Waypoints]\n0=104048\n1=93160')
            self.assertFalse(markers(path,GRID))

    def test_each_sides_public_probe_including_epsilon_raven(self):
        from start_scout import Search
        from upgrade_slots import mo_rules
        self.s['objects'].remove(self.yard)
        for yard,radar,power in [('GACNST','GAAIRC','SpySatSpecial'),('NACNST','NARADR','SpyPlaneSpecial'),
                                 ('YACNST','YAPSIS','RavenSpecial'),('FACNST','FACYBR','ReconSortieSpecial')]:
            with self.subTest(radar=radar):
                self.assertEqual(mo_rules()[radar.lower()]['superweapon'],power.lower())
                self.s['objects']=[obj(71,yard,3,[46,138]),obj(72,radar,3,[50,138])]
                self.s['survey']={'explored':[[48,104]]}
                self.f.search=search=Search(((48,104),(160,93),(46,138),(158,61)))
                search.observe(self.s)
                self.assertIsNone(self.go('VisionSpecial'))
                self.assertIsNone(self.go('ToxicStrikeSpecial'))
                self.assertEqual(self.go(power),dict(op='superweapon',product=power,units=[],cell=[160,93]))
                self.assertNotIn((160,93),search.checked)
                self.assertEqual(self.go(power)['cell'],[158,61])

    def test_raven_yields_to_model_and_player_and_rejects_modified_payload(self):
        from start_scout import Search
        from upgrade_slots import mo_rules
        self.s['objects']=[obj(1,'YACNST',3,[46,138])]
        self.f.search=search=Search(((46,138),(160,93)))
        search.observe(self.s)
        self.assertIsNone(self.go('RavenSpecial',[dict(op='superweapon',product='RavenSpecial',cell=[112,90])]))
        self.f.hold=True
        self.assertIsNone(self.go('RavenSpecial'))
        self.f.hold=False
        for change in ({'deliver.types':'yavisn'},{'sw.fireintoshroud':'no'}):
            with patch.dict(mo_rules()['ravenspecial'],change):
                self.assertIsNone(self.go('RavenSpecial'))
        self.assertFalse(search.sent)

    def test_independent_of_model_and_remote_wave(self):
        self.f.wave.target=dict(cell=[105,79])
        for power in ('PsychicDominatorSpecial','NukeSpecial','LightningStormSpecial',
                      'HarbingerSpecial','TechMissileSpecial'):
            self.assertEqual(self.go(power),dict(op='superweapon',units=[],cell=GOAL,product=power))
        self.assertIsNone(self.go('GreatTempestSpecial'))
        self.assertIsNone(self.go('IronGuardSpecial'))
        self.assertIsNone(self.go('ChronosphereSpecial'))
        self.assertIsNone(self.go('VisionSpecial'))

    def test_visibility_inhibitors_current_route_and_imminent_orders(self):
        self.yard['shared']=True
        self.assertIsNone(self.go())
        self.yard['shared']=False
        self.s['objects'].append(obj(52,'FAINHI',3,[160,93],side=2))
        self.assertIsNone(self.go())
        self.s['objects'].pop()
        self.s['objects'].append(obj(53,'MARA',1,[120,90],side=1,destination=[180,90]))
        self.assertIsNone(self.go())
        self.s['objects'][-1].update(destination=None,side=0)
        self.assertIsNone(self.go(orders=[dict(op='attack_move',units=[53],cell=[170,90])]))
        self.s['objects'][-1]['cell']=[161,94]
        self.assertIsNone(self.go())
        self.s['objects'].pop()
        self.s['frame']+=8
        self.assertEqual(self.go()['cell'],GOAL)

    def test_already_breached_yard_triggers_a_safe_industrial_flank(self):
        self.s['objects'].extend([obj(52,'INIT',0,[150,91],destination=[160,90]),
                                  obj(53,'NARADR',3,[166,111],side=2),
                                  obj(54,'NAREFN',3,[171,111],side=2)])
        self.assertIn(self.go()['cell'],([166,111],[171,111]))
        self.s['objects'][-1]['shared']=True
        self.assertIsNone(self.go())

    def test_active_hold_and_engineer_objective(self):
        self.p.latest_player,self.p.latest_text=1,'先不要放超武'
        self.assertIsNone(self.go())
        self.p.latest_player,self.p.latest_text=2,'帮我补个兵营'
        self.assertIsNone(self.go())
        self.p.latest_player,self.p.latest_text=3,'可以用超武了'
        self.p.operation=SimpleNamespace(target=self.yard)
        self.assertIsNone(self.go())
        self.p.operation=None
        self.f.hold=True
        self.assertIsNone(self.go())
        self.f.hold=False
        self.assertIsNotNone(self.go())

    def test_finish_lonely_repair_facility_but_skip_civilian_walls_and_oil(self):
        for t in ('CAOILD','GAWALL','CAHSE01','NOT_A_REAL_BUILDING'):
            self.yard['type']=t
            self.assertIsNone(self.go('NukeSpecial'))
        for t in ('GADEPO','GASCPF'):
            self.yard['type']=t
            self.assertEqual(self.go('NukeSpecial')['cell'],GOAL)

    def test_iron_curtain_engaged_on_the_way_to_a_distant_factory(self):
        self.f.wave.target=dict(cell=GOAL)
        self.f.wave.members.update([71,72,73])
        self.s['objects'].extend(obj(i,'MARA',1,[70,70+i-71],iron_curtain_frames=0)
                                 for i in self.f.wave.members)
        self.s['objects'].append(obj(88,'HTNK',1,[74,71],side=2))
        self.assertIsNone(self.go('IronCurtainSpecial'))
        self.s['objects'][-2].update(CanFireAtTarget=True,target=88)
        self.assertEqual(self.go('IronCurtainSpecial')['cell'],[70,71])
        self.s['objects'].append(obj(89,'E2',0,[70,70]))
        # MO Protect applies only to units and buildings. A changed ruleset
        # that includes infantry still needs the old no-casualty guard.
        self.assertEqual(self.go('IronCurtainSpecial')['cell'],[70,71])
        from upgrade_slots import mo_rules
        with patch.dict(mo_rules()['ironcurtainspecial'],{'sw.affectstarget':'all'}):
            self.assertIsNone(self.go('IronCurtainSpecial'))

    def test_iron_without_wave_covers_damaged_factory_only_in_contact(self):
        from factory_space import building_cells
        factory=obj(8,'NAWEAP',3,[51,125],hp=335,max=1200)
        self.s['objects'].append(factory)
        self.assertIsNone(self.go('IronCurtainSpecial'))
        self.s['objects'].extend([obj(9,'FLAMER',0,[53,126]),obj(10,'HTNK',1,[58,127],side=2)])
        self.assertIn(tuple(self.go('IronCurtainSpecial')['cell']),building_cells(factory))
        self.s['_doctrine']={'special':'铁幕车'}
        self.assertIsNone(self.go('IronCurtainSpecial'))
        self.s['_doctrine']={}
        factory['hp']=1200
        self.assertIsNone(self.go('IronCurtainSpecial'))

    def test_iron_without_wave_rescues_siege_tank_and_rejects_inhibitor(self):
        cannon=obj(11,'EMPR',1,[66,134],hp=252,max=1180,iron_curtain_frames=0)
        self.s['objects'].extend([cannon,obj(12,'HTNK',1,[69,131],side=2)])
        self.assertEqual(self.go('IronCurtainSpecial')['cell'],cannon['cell'])
        cannon['iron_curtain_frames']=50
        self.assertIsNone(self.go('IronCurtainSpecial'))
        cannon['iron_curtain_frames']=0
        self.s['objects'].append(obj(13,'FAINHI',3,[67,133],side=2))
        self.assertIsNone(self.go('IronCurtainSpecial'))

    def test_rescue_pair_with_direct_contact_and_no_offensive_wave(self):
        first=obj(11,'HTNK',1,[65,134],iron_curtain_frames=0)
        self.s['objects'].extend([first,obj(12,'HTNK',1,[66,134],iron_curtain_frames=0),
                                  obj(13,'HTNK',1,[70,134],side=2)])
        self.assertIsNone(self.go('IronCurtainSpecial'))
        first.update(target=13,CanFireAtTarget=1)
        self.assertIn(self.go('IronCurtainSpecial')['cell'],[[65,134],[66,134]])

    def land(self,*cells):
        self.s['survey']=dict(frame=self.s['frame'],
            terrain=[list(c)+[0,0,0,0,0,1,1,0,1] for c in cells])

    def test_drakuv_requested_enemy_cell_redirects_to_actual_bureau(self):
        self.s['objects'].extend([obj(12,'NAPRIS',3,[41,141]),obj(14,'NARADR',3,[40,135])])
        self.land([159,92],[42,146],[41,141],[64,144])
        launch=dict(op='superweapon',units=[],product='DrakuvSpecial',cell=[159,92])
        self.s['superweapons']=[dict(type=launch['product'],ready=1)]
        self.fire.observe(self.s,self.p)
        self.assertEqual(self.fire.prefer([launch],[]),([],[]))
        self.assertEqual(self.fire.advance(self.s,self.p,self.f,[]),dict(launch,cell=[42,146]))
        self.s['objects'][-1]['Online']=0
        self.assertIsNone(self.fire.advance(self.s,self.p,self.f,[]))
        self.s['objects'][-1]['Online']=1
        self.s['survey']['frame']-=241
        self.assertIsNone(self.fire.advance(self.s,self.p,self.f,[]))

    def test_emergency_shelter_blocks_flank_not_apron_or_occupied_plot(self):
        self.s['objects'].append(obj(12,'HTNK',1,[114,90],side=2))
        self.land([108,90],[116,90],[100,90])
        self.assertEqual(self.go('InstantShelterSpecial')['cell'],[108,90])
        self.fire=SuperFire()
        self.s['objects'].append(obj(13,'NABNKR',3,[108,93]))
        self.assertIsNone(self.go('InstantShelterSpecial'))

    def test_wallbuster_prioritizes_visible_defenses_no_friendly_damage(self):
        self.s['objects'].append(obj(9,'NATEK',3,[103,96]))
        self.assertIsNone(self.go('WallbusterSpecial'))
        self.fire=SuperFire()
        self.s['objects'].extend([obj(10,'YAGGUN',3,[150,90],side=2),obj(11,'TESLA',3,[151,92],side=2)])
        self.assertIn(self.go('WallbusterSpecial')['cell'],[[150,90],[151,92]])
        self.fire=SuperFire()
        self.s['objects'].append(obj(12,'HTNK',1,[153,93],side=1))
        self.assertIsNone(self.go('WallbusterSpecial'))

    def test_elite_reserves_only_if_current_queue_can_benefit(self):
        self.s['objects'].append(obj(11,'NATEK',3,[49,135]))
        self.s['commitments']=[dict(head='EMPR',balance=550,tail=[['EMPR',1500]]*3)]
        self.assertIsNone(self.go('EliteReservesSpecial'))
        self.s['commitments']=[dict(head='FLAKT',balance=6,tail=[['FLAKT',150]]*3)]
        self.s['frame']+=64
        self.assertEqual(self.go('EliteReservesSpecial')['cell'],[49,135])

    def test_repair_drone_single_and_pair_respect_wounds_money_and_aa(self):
        tank=obj(10,'HTNK',1,[66,134],hp=130,max=330)
        self.s['objects'].extend([tank,obj(11,'NAINDP',3,[73,141])])
        self.land([62,134],[66,134])
        self.assertEqual(self.go('RepairDroneSpecial')['cell'],[62,134])
        self.s['money']=4000
        self.assertIsNone(self.go('RepairDronesSpecial'))
        self.s['money']=50000
        self.assertEqual(self.go('RepairDronesSpecial')['cell'],[62,134])
        self.fire=SuperFire()
        tank['hp']=330
        self.assertIsNone(self.go('RepairDronesSpecial'))
        self.fire=SuperFire()
        tank['hp']=150
        self.s['objects'].append(obj(13,'NAFLAK',3,[72,134],side=2))
        self.assertIsNone(self.go('RepairDronesSpecial'))

    def test_paid_powers_never_displace_a_ready_nuclear_launch_or_retry_every_tick(self):
        self.s['objects'].extend([obj(9,'NATEK',3,[103,96]),obj(10,'TESLA',3,[150,90],side=2)])
        self.s['superweapons']=[dict(type=t,ready=1) for t in ('WallbusterSpecial','NukeSpecial')]
        self.fire.observe(self.s,self.p)
        self.assertEqual(self.fire.advance(self.s,self.p,self.f,[])['product'],'NukeSpecial')
        command=self.go('WallbusterSpecial')
        self.fire.sent(self.s['frame'],command)
        self.s['frame']+=96
        self.assertIsNone(self.go('WallbusterSpecial'))
        self.s['frame']+=320
        self.assertIsNotNone(self.go('WallbusterSpecial'))

    def test_nuke_is_not_pinned_forever_by_a_scout_inside_the_enemy_yard(self):
        from math import dist
        self.yard.update(type='YACNST',cell=[157,60])
        scout=obj(52,'E2',0,[154,61])
        self.s['objects'].extend([scout,obj(53,'YATECH',3,[161,51],side=2),
                                  obj(54,'YARAIL',3,[159,51],side=2),
                                  obj(55,'YAHADEAI',3,[163,48],side=2)])
        self.land([162,50])
        aim=self.go('NukeSpecial')['cell']
        self.assertGreater(dist(aim,scout['cell']),13)
        self.assertLessEqual(dist(aim,[161,51]),8)
        self.s['frame']+=96
        self.s['objects'].append(obj(56,'FOX',2,[100,50],side=1,destination=[170,50]))
        self.assertIsNone(self.go('NukeSpecial'))
        self.s['frame']+=96
        self.s['objects'].pop()
        self.s['objects'].append(obj(57,'FAINHI',3,[162,50],side=2))
        self.assertIsNone(self.go('NukeSpecial'))

    def hit_and_repair(self):
        self.yard.update(type='YACNST',cell=[157,60],hp=2500,max=2500)
        shot=self.go()
        self.assertEqual(shot['cell'],[157,60])
        self.fire.sent(self.s['frame'],shot)
        self.s['frame']+=16
        self.s['superweapons'][0]['ready']=False
        self.fire.observe(self.s,self.p)
        self.s['frame']+=424
        self.yard['hp']=802
        self.fire.observe(self.s,self.p)
        self.yard['hp']=2500
        self.s['frame']+=13592

    def test_repaired_yard_redirects_dominator_to_unprotected_production(self):
        self.hit_and_repair()
        self.assertIsNone(self.go())
        self.s['objects'].extend([obj(80,'YACNST',3,[159,92],side=2),
                                  obj(81,'YAWEAP',3,[154,98],side=2)])
        self.assertEqual(self.go()['cell'],[154,98])
        self.fire.prefer([dict(op='superweapon',product='PsychicDominatorSpecial',cell=[157,60])],[])
        self.assertEqual(self.fire.advance(self.s,self.p,self.f,[])['cell'],[154,98])
        self.s['objects'].append(obj(82,'HTNK',1,[156,96],side=1))
        self.assertIsNone(self.go())

    def test_dominator_can_finish_or_follow_a_real_column_but_never_hit_it(self):
        self.hit_and_repair()
        self.yard['hp']=1300
        self.assertEqual(self.go()['cell'],[157,60])
        self.yard['hp']=2500
        self.f.wave.target=dict(cell=[157,60])
        self.f.wave.members.update(range(71,75))
        team=[obj(i,'HTNK',1,[100,60+i-71]) for i in range(71,75)]
        self.s['objects'].extend(team)
        self.assertIsNone(self.go())
        for u in team:
            u['cell'][0]=134
        self.assertEqual(self.go()['cell'],[157,60])
        team[0]['destination']=[154,60]
        self.assertIsNone(self.go())

    def test_dominator_tracks_building_identity_and_stays_seat_local(self):
        self.hit_and_repair()
        self.yard['id']=911
        self.assertEqual(self.go()['cell'],[157,60])
        self.yard['id']=51
        self.assertIsNone(self.go())
        self.s['session']='another-match'
        self.assertEqual(self.go()['cell'],[157,60])

    def test_dominator_no_learning_from_missing_charge_or_censored_target(self):
        self.fire.sent(self.s['frame'],self.go())
        self.s['frame']+=16
        self.s['superweapons']=[]
        self.fire.observe(self.s,self.p)
        self.s['frame']+=9200
        self.assertFalse(self.fire.dom_history)
        self.assertEqual(self.go()['cell'],GOAL)

    def test_dominator_can_open_a_defense_cluster_instead_of_an_isolated_repaired_yard(self):
        self.hit_and_repair()
        self.s['objects'].append(obj(80,'YAGGUN',3,[162,65],side=2))
        self.assertIsNone(self.go())
        self.s['objects'].append(obj(81,'YARAIL',3,[158,65],side=2))
        self.assertIn(self.go()['cell'],[[162,65],[158,65]])

    def test_no_double_launch_and_retry_after_unconfirmed_attempt(self):
        command=self.go()
        self.fire.sent(self.s['frame'],command)
        self.s['frame']+=8
        self.assertIsNone(self.go())
        self.s['frame']+=96
        self.assertEqual(self.go(),command)
        self.fire.sent(self.s['frame'],command)
        self.s['frame']+=16
        self.assertIsNone(self.go('NukeSpecial'))
        self.s['frame']+=480
        self.assertEqual(self.go('NukeSpecial')['cell'],GOAL)

    def test_single_click_model_intent_rechecked_and_indexes_preserved(self):
        orders=[dict(op='superweapon',product='NukeSpecial',units=[],cell=[3,5]),
                dict(op='move',units=[2],cell=[114,80])]
        self.go('NukeSpecial')
        out,scouts=self.fire.prefer(orders,[1])
        self.assertEqual((out,scouts),([orders[1]],[0]))
        command=self.fire.advance(self.s,self.p,self.f,out)
        self.assertEqual(command['cell'],GOAL)
        self.assertIsNone(self.fire.advance(self.s,self.p,self.f,[command]))
        self.assertIsNone(self.fire.advance(self.s,self.p,self.f,out*32))

    def test_money_aa_and_power_gates(self):
        self.s['money']=3900
        self.s['_player_reserve']=1000
        self.assertIsNone(self.go('HarbingerSpecial'))
        self.s['_player_reserve']=0
        self.assertIsNotNone(self.go('HarbingerSpecial'))
        self.s['objects'].append(obj(55,'YAGGUN',3,[157,90],side=2))
        self.assertIsNone(self.go('HarbingerSpecial'))
        self.s['power']=[20,800]
        self.assertIsNone(self.go())
        self.s['power']=[800,20]
        self.s['bot']['active']=False
        self.assertIsNone(self.go())

    def test_monolith_uses_unoccupied_fresh_ground_not_a_factory(self):
        name='RisenMonolithSpecial'
        self.assertIsNone(self.go(name))
        self.s['survey']=dict(frame=self.s['frame'],terrain=[
            [x,90,0,4,0,0,0,1,1,0,1] for x in (152,153,154,160)])
        self.s['objects'].append(obj(44,'INIT',0,[152,90]))
        self.s['survey']['terrain'][1][6]=1
        self.assertEqual(self.go(name)['cell'],[154,90])
        self.s['frame']+=256
        self.assertIsNone(self.go(name))

    def test_offensive_slow_and_tempest_need_real_concentration(self):
        self.s['objects'].extend(obj(i,'HTNK',1,[145,90+i%3],side=2) for i in range(101,107))
        for t in ('MagnetShiftSpecial','GreatTempestSpecial'):
            self.assertEqual(self.go(t)['cell'][0],145)
        self.s['objects'].append(obj(99,'HTNK',1,[144,90],side=1))
        self.assertIsNone(self.go('MagnetShiftSpecial'))

    def test_rage_chrono_and_iron_curtain_for_engaged_tanks_not_enemies(self):
        self.s['objects'].extend(obj(i,'MARA',1,[150,90+i%3],iron_curtain_frames=0,
                                     TargetInRange=1,target=51) for i in (21,22,23))
        self.s['_wave_members']=[21,22,23]
        self.s['_wave_target_cell']=GOAL
        for name in ('RageInductorSpecial','ChronoBoostSpecial','IronCurtainSpecial'):
            self.assertEqual(self.go(name)['cell'][0],150)
        self.s['_doctrine']=dict(special='铁幕车')
        self.assertIsNone(self.go('IronCurtainSpecial'))
        self.s['survey']=dict(frame=self.s['frame'],terrain=[[142,90,0,4,0,0,0,1,1,0,1]])
        self.assertEqual(self.go('LibraCloneSpecial')['cell'],[142,90])

    def test_real_driver_does_not_wait_for_an_in_flight_model(self):
        original=driver.Engine.read
        def observe(engine,path,k='state'):
            state=original(engine,path,k)
            if k=='state' and 4<=engine.tick<=7:
                state['superweapons']=[dict(type='PsychicDominatorSpecial',ready=1,charge=100)]
                state['objects'].append(obj(111,'NAWEAP',3,GOAL,side=2))
            return state
        runner=driver.PriorityDriverTest()
        self.addCleanup(runner.doCleanups)
        with patch.object(driver.Engine,'read',observe):
            engine,_,_=runner.simulate(release=16)
        sent=[(batch['frame'],a['cell']) for batch in engine.orders for a in batch['orders']
              if a['op']=='superweapon']
        self.assertEqual(len(sent),1)
        self.assertLess(sent[0][0],16*8)
        self.assertEqual(sent[0][1],GOAL)
