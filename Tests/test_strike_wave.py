"""Offline allied-seat snapshots for mixed attacks, independent of model output."""
import unittest

from battle_map import Grid
from raid_target import TargetBook
from strike_wave import StrikeWave
from unit_roles import profile

GRID=Grid(126,4,3,118,110)
HOME=[100,90]
GOAL=[160,90]


def obj(i,t,kind=0,cell=(97,90),**kw):
    return dict(dict(id=i,type=t,kind=kind,side=0,cell=list(cell),hp=300,max=300,
                     mission=5,moving=0,target=None,PassengerCount=0),**kw)


def ids(orders):
    return [i for a in orders for i in a['units']]


class StrikeTests(unittest.TestCase):
    def setUp(self):
        self.wave=StrikeWave(GRID)
        self.book=TargetBook(GRID)
        self.enemy=obj(2,'NACNST',3,GOAL,side=2)
        self.objects=[obj(1,'YACNST',3,HOME),self.enemy]
        self.s=dict(frame=100,session='strike',house=1,seat='ally',
                    bot=dict(active=True,slot=2,domains=15,human_house=0),objects=self.objects,
                    survey=dict(terrain=[[x,90,0,4,0,0,0,1,1,0,1] for x in (115,135,150)]))
        self.army={}
        for i in range(40):
            code=('INIT','SCAV','DUNE','HARP')[i%4]
            u=obj(i+20,code,int(code=='SCAV'))
            self.army[u['id']]=u
            self.objects.append(u)

    def tick(self,delta=8,protected=(),limit=8):
        self.s['frame']+=delta
        actions=self.wave.advance(self.s,self.book,protected,limit)
        self.assertLessEqual(len(actions),limit)
        self.assertEqual(len(ids(actions)),len(set(ids(actions))))
        for order in actions:
            self.assertIn(order['op'],('move','attack_move','attack'))
            self.assertLessEqual(len(order['units']),64)
            self.assertNotEqual(order['units'],[])
            self.assertFalse(set(order['units'])&set(protected))
            if order['op']=='attack':
                self.assertFalse(self.enemy.get('shared'))
                self.assertIn(self.enemy,self.objects)
                self.assertEqual(order['target'],self.enemy['id'])
            else:
                self.assertNotIn('target',order)
        return actions

    def gather(self,group=None):
        for uid in self.wave.members if group is None else group:
            self.army[uid]['cell']=list(self.wave.point)

    def fail_push(self,reason='兵力损失过大'):
        self.assertTrue(self.tick(15000))
        w=self.wave
        w.reason=reason
        w._review()
        w._end()

    def test_same_real_base_three_failures_across_long_intervals_pause_and_rotate(self):
        self.enemy.update(owner=2)
        self.s['_doctrine']=dict(maneuver='稳推')
        self.fail_push()
        self.fail_push('关键兵种不足')
        self.assertTrue(self.wave.front.adapt_flank)
        self.fail_push()
        self.assertEqual(self.wave.lessons[-1]['summary']['同区累计受挫'],3)
        # A new name, another building, a new T and a long delay are not a new attack.
        self.objects.remove(self.enemy)
        self.enemy=obj(3,'NAWEAP',3,(156,92),side=2,owner=2)
        self.objects.append(self.enemy)
        self.s['_doctrine']=dict(maneuver='歼敌',target=3)
        self.assertFalse(self.tick(20000))
        self.assertIn('暂停同案',self.wave.waiting)
        self.assertEqual(self.wave.history.report(GRID)[0]['受挫'],3)
        self.objects.append(obj(4,'NAWEAP',3,(100,154),side=2,owner=2))
        self.tick(96)
        self.assertTrue(self.wave.members)
        self.assertEqual(self.wave.target['id'],4)

    def test_repelled_site_survives_control_handoff_not_new_match(self):
        self.enemy.update(owner=2)
        for _ in range(3):
            self.fail_push()
        self.wave.reset()
        self.assertFalse(self.tick(9000))
        self.s['session']='new'
        self.assertTrue(self.tick(80))
        self.assertEqual(self.wave.history.report(GRID),[])

    def test_no_blame_for_disappearance_or_defence_and_no_permanent_lock(self):
        h=self.wave.history
        self.enemy.update(owner=2)
        team=list(self.army.values())
        p=h.profile(team)
        for r in ('目标已失效','基地遇袭','编队已不在场','产线失联后整队'):
            self.assertFalse(h.record(self.enemy,p,r,100))
        for n in range(3):
            self.assertFalse(h.blocked(self.enemy,p))
            h.record(self.enemy,p,'兵力损失过大',300+n*25000)
        self.assertTrue(h.blocked(self.enemy,p))
        self.assertFalse(h.blocked(dict(self.enemy,owner=3),p))
        upgrade=h.profile(team+[obj(90+i,'BASS',1) for i in range(14)])
        self.assertFalse(h.blocked(self.enemy,upgrade))
        h.record(self.enemy,upgrade,'兵力损失过大',80000)
        self.assertTrue(h.blocked(self.enemy,upgrade))

    def test_known_base_mixed_force_and_reserves(self):
        orders=self.tick()
        self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['op'],'move')
        self.assertEqual(orders[0]['cell'],[115,90])
        self.assertEqual(set(ids(orders)),self.wave.members)
        self.assertEqual(len(ids(orders)),30)
        mix=self.wave.summary()['分工']
        self.assertGreaterEqual(mix['攻城'],2)
        self.assertGreaterEqual(mix['反步兵'],3)
        self.assertGreaterEqual(mix['反装甲'],3)
        self.assertFalse(self.tick(0))
        self.assertFalse(self.tick())

    def test_only_deploy_single_free_starting_mcv_on_confirmed_ground(self):
        from bot_driver import opening_deploy
        for code in ('AMCV','SMCV','PCV','FMCV'):
            u=obj(73,code,1,HOME,deployment=dict(allowed=True,site_ok=True,yard=True))
            self.assertEqual(opening_deploy(self.s,[u]),[dict(op='deploy',units=[73])])
            for override in (dict(moving=1),dict(target=101),dict(destination=[120,111]),
                             dict(deployment=dict(allowed=True,site_ok=False))):
                self.assertFalse(opening_deploy(self.s,[dict(u,**override)]))
            self.assertFalse(opening_deploy(self.s,[u,self.objects[0]]))
            self.assertFalse(opening_deploy(self.s,[u,dict(u,id=76)]))
            self.assertFalse(opening_deploy(dict(self.s,frame=2000),[u]))

    def test_small_force_no_target_or_monoculture_stays_home(self):
        self.objects.remove(self.enemy)
        self.assertFalse(self.tick())
        self.objects.append(self.enemy)
        for i,u in self.army.items():
            if i>37:
                u['hp']=0
        self.assertFalse(self.tick(80))
        for u in self.army.values():
            u.update(type='DUNE',kind=0,hp=300)
        self.assertFalse(self.tick(80))
        self.assertEqual(self.wave.summary(),{})

    def test_ignore_player_tasks_engaged_units_economy_and_loaded_transports(self):
        self.objects.extend([obj(120,'YENGINEER'),obj(121,'YMIN',1),obj(122,'HTK',1),
                             obj(123,'HTNK',1,PassengerCount=1),obj(124,'INIT',target=2),
                             obj(125,'DUNE',TargetInRange=1),obj(126,'DUNE',side=1),
                             obj(127,'DUNE',moving=1),obj(128,'BASIL',1),obj(129,'BOREK',1)])
        self.tick(protected={20,21,22})
        self.assertTrue(self.wave.members)
        self.assertTrue(self.wave.members<=set(self.army)-{20,21,22})
        interrupted=min(self.wave.members)
        self.tick(protected={interrupted})
        self.assertNotIn(interrupted,self.wave.members)

    def test_support_slots_and_report_use_the_same_map_as_model(self):
        self.objects.extend(obj(i,'YURI') for i in range(150,190))
        self.objects.extend(obj(i,'COYO',1) for i in range(190,230))
        self.objects.extend([obj(230,'COYO',1,side=1),obj(231,'COYO',1,shared=True)])
        for u in self.army.values():
            u.update(target=0,destination=list(u['cell']))
        self.tick(protected={190})
        out=self.wave.summary()
        for label in ('防空','心灵支援'):
            self.assertGreater(out['分工'][label],0)
            self.assertLessEqual(out['分工'][label],out['兵力']//8)
        self.assertFalse({190,230,231}&self.wave.members)
        self.assertTrue(set(range(191,230))&self.wave.members)
        self.assertEqual(out['目标'],['NACNST',GRID.percent(GOAL)])
        self.assertEqual(out['当前点'],GRID.percent([115,90]))

    def test_non_base_fallback_only_while_visible(self):
        self.enemy.update(type='YAGGUN',shared=True)
        self.assertFalse(self.tick())
        self.enemy['shared']=False
        self.assertTrue(self.tick(56))
        self.assertEqual(self.wave.summary()['目标'][0],'YAGGUN')
        self.objects.remove(self.enemy)
        self.tick()
        self.assertEqual(self.wave.summary()['阶段'],'回撤')

    def test_cleanup_real_hostile_structures_across_factions(self):
        for t in ('GADEPO','GASCPF','GAOREP','NACLON','YAGRND','FAYARD'):
            with self.subTest(code=t):
                self.setUp()
                self.enemy['type']=t
                self.assertTrue(self.tick())
                self.assertEqual(self.wave.target['type'],t)
                for _ in range(3):
                    self.gather()
                    batch=self.tick()
                self.assertTrue(any(a.get('target')==2 for a in batch))

    def test_cleanup_ignores_scenery_upgrades_and_ineligible_sightings(self):
        self.enemy['type']='GAWALL'
        self.objects.extend(obj(i,t,3,GOAL,side=2) for i,t in enumerate(
                            ('CAOILD','CABANK','CAMEX01','GAPOWRUP','NOT_A_BUILDING'),101))
        self.objects.extend([obj(201,'GAOREP',3,GOAL,side=2,shared=True),
                             obj(202,'NACLON',3,GOAL,side=2,constructing=True),
                             obj(203,'YAGRND',3,GOAL,side=2,hp=0),
                             obj(204,'FAYARD',3,GOAL,side=2),
                             obj(205,'GAOREP',3,GOAL,side=1)])
        self.assertFalse(self.tick(protected={204}))
        self.assertFalse(self.wave.members)

    def test_cleanup_follows_local_sightings_only_after_main_targets(self):
        self.enemy.update(owner=4)
        first=obj(100,'GAOREP',3,[152,91],side=2,owner=4)
        self.objects.extend([first,obj(101,'NACLON',3,[164,96],side=2,owner=4),
                            obj(102,'YAGRND',3,[140,125],side=2,owner=4),
                            obj(103,'FAYARD',3,[156,91],side=2,owner=3)])
        self.tick()
        self.assertEqual(self.wave.target['id'],2)
        self.enemy['hp']=0
        self.tick(protected={103})
        self.assertEqual(self.wave.target['id'],101)
        self.objects[-3]['hp']=0
        self.tick()
        self.assertEqual(self.wave.target['id'],100)
        first['shared']=True
        self.tick()
        self.assertEqual(self.wave.reason,'目标已失效')

    def test_wait_for_all_roles_and_physical_arrival_not_ack(self):
        first=self.tick()
        self.wave.receipt(first,dict(statuses=['Ok']),self.s['frame'])
        cohort=sorted(self.wave.members)
        self.gather(cohort[:20])
        self.assertFalse(self.tick())
        self.assertEqual(self.wave.summary()['阶段'],'集结')
        self.gather()
        order=self.tick()[0]
        self.assertEqual((order['op'],order['cell']),('attack_move',[135,90]))
        self.assertEqual(set(order['units']),set(cohort))
        self.gather()
        self.assertEqual(self.tick()[0]['cell'],[150,90])
        self.gather()
        final=self.tick()
        self.assertEqual({a['op'] for a in final},{'attack','attack_move'})
        self.assertEqual(set(ids(final)),set(cohort))
        self.assertEqual(self.wave.summary()['阶段'],'攻坚')

    def test_shared_or_remembered_contact_uses_only_coordinates(self):
        self.enemy['shared']=True
        self.tick()
        self.gather()
        self.tick()
        self.gather()
        self.tick()
        self.gather()
        self.objects.remove(self.enemy)
        orders=self.tick()
        self.assertEqual([a['op'] for a in orders],['attack_move'])
        self.assertEqual(orders[0]['cell'],GOAL)
        self.s['events']=[dict(kind='killed',unit=2)]
        retreat=self.tick()
        self.assertEqual(retreat[0]['op'],'move')
        self.assertEqual(self.wave.summary()['阶段'],'回撤')

    def test_losses_regroup_instead_of_replacing_with_stragglers(self):
        self.tick()
        self.gather()
        self.tick()
        self.gather()
        lost=sorted(self.wave.members)[:11]
        for i in lost:
            self.army[i]['hp']=0
        self.objects.extend(obj(i,'HTNK',1) for i in range(100,151))
        orders=self.tick()
        self.assertEqual(len(ids(orders)),19)
        self.assertEqual(orders[0]['cell'],[115,90])
        self.assertEqual(orders[0]['op'],'move')
        self.assertNotIn(100,self.wave.members)
        self.gather()
        self.assertFalse(self.tick())
        self.assertFalse(self.wave.members)
        self.assertFalse(self.tick(160))

    def test_stalled_force_does_not_charge_and_rewind_releases_everyone(self):
        self.tick()
        orders=self.tick(500)
        self.assertNotIn('attack_move',[a['op'] for a in orders])
        self.assertEqual(self.wave.summary()['阶段'],'回撤')
        self.s['frame']=0
        self.objects.remove(self.enemy)
        self.tick()
        self.assertEqual(self.wave.summary(),{})
        self.assertFalse(self.wave.members)

    def test_refused_orders_retry_without_overflow(self):
        self.assertFalse(self.tick(limit=0))
        first=self.tick(limit=1)
        self.wave.receipt(first,dict(statuses=['Refused']),self.s['frame'])
        self.assertEqual(first,self.tick(limit=1))
        self.wave.reset()
        self.assertFalse(self.wave.members)
        self.assertFalse(self.tick(protected=[2]))

    def field(self,counts,extra=()):
        self.objects[:]=self.objects[:2]
        self.army.clear()
        self.wave.reset()
        self.s['buildable']=[]
        for t in list(counts)+list(extra):
            kind=int(t not in ('E1','GGI','SHK','FLAKT','FLAMER','E2','DUNE','KINGS','HARP'))
            self.s['buildable'].append(dict(type=t,kind=kind,lane='Vehicle' if kind else 'Infantry'))
            for _ in range(counts.get(t,0)):
                i=20+len(self.army)
                self.army[i]=obj(i,t,kind)
                self.objects.append(self.army[i])

    def test_pretech_sidebar_can_fill_breach_slots_without_fake_siege(self):
        # First 10 paired vehicle/infantry lots using recorded sidebars from
        # team-20261226-225253 and team-20261227-114713. Foehn uses MO rules.
        for code,counts,eligible in [
            ('GACNST',dict(ROBO=30,E1=30,ETNK=15,GGI=20,FV=5),{'ETNK'}),
            ('NACNST',dict(BOREK=20,SHK=20,HTK=15,MOTOR=10,DRON=10,FLAKT=10,FLAMER=10,JTNK=5),
             {'SHK','FLAMER','JTNK'}),
            ('FACNST',dict(KINGS=10,KNIGHT=10,ROACH=10),{'KINGS','ROACH'})]:
            with self.subTest(code=code):
                self.objects[0]['type']=code
                self.field(counts)
                self.assertTrue(self.tick())
                summary=self.wave.summary()
                self.assertEqual(sum(summary['攻城代打'].values()),2)
                self.assertTrue(summary['攻城代打'].keys()<=eligible)
                for label,n in [('反步兵',3),('反装甲',3),('攻城',2)]:
                    self.assertGreaterEqual(summary['分工'][label],n)
                self.gather()
                self.assertEqual(self.tick()[0]['op'],'attack_move')
                for i in self.wave.members:
                    if self.wave.jobs[i]=='siege':
                        self.army[i]['hp']=0
                self.tick()
                self.assertEqual(self.wave.summary()['阶段'],'回撤')

    def test_unlocked_or_pending_real_siege_must_not_be_replaced(self):
        self.field(dict(E1=12,ETNK=12,GGI=10),['BASS'])
        self.assertFalse(self.tick())
        self.s['buildable'].pop()
        self.s['factories']={'Vehicle':dict(type='BASS')}
        self.assertFalse(self.tick(64))
        self.s['factories'].clear()
        self.s['commitments']=[dict(head='ETNK',tail=[['BASS',1200]])]
        self.assertFalse(self.tick(64))
        self.s['commitments']=[]
        self.field(dict(E1=12,ETNK=12,GGI=10,BASS=2))
        self.assertTrue(self.tick())
        self.assertNotIn('攻城代打',self.wave.summary())

    def test_air_only_offer_does_not_block_breach_and_last_siege_stays(self):
        self.field(dict(E1=12,ETNK=12,GGI=10,DUNE=1),['ZEP'])
        self.s['buildable']=[r for r in self.s['buildable'] if r['type']!='DUNE']
        self.assertTrue(self.tick())
        self.assertEqual(self.wave.summary()['攻城代打'],{'ETNK':1})
        siege=[self.army[i]['type'] for i,r in self.wave.jobs.items() if r=='siege']
        self.assertCountEqual(siege,['DUNE','ETNK'])
        self.assertTrue(any('siege' in profile(t).roles for t in siege))

    def test_machine_guns_and_anti_vehicle_only_weapons_never_fake_breach(self):
        self.field(dict(E1=10,E2=10,ROBO=20,DRON=15,GGI=10))
        self.assertFalse(self.tick())
        self.assertFalse(self.wave.members)
        # The same tank cannot simultaneously fill a breach slot and one
        # of the three mandatory anti-armor slots.
        self.field(dict(E1=21,ETNK=4))
        self.assertFalse(self.tick())

    def test_incomplete_friendly_contact_is_not_orderable(self):
        # Snow Snow Snow F11024. This HARP moved under someone else's
        # control and including it refused an entire group of 20 soldiers.
        self.objects.append(obj(16411,'HARP',mission=None,moving=None,deployed=None))
        self.assertTrue(self.tick())
        self.assertNotIn(16411,self.wave.members)

    def test_one_refused_unit_cannot_deadlock_the_column(self):
        orders=self.tick()
        everyone=set(ids(orders))
        bad=min(everyone)
        accepted=set()
        for _ in range(10):
            statuses=[]
            for a in orders:
                self.assertFalse(accepted.intersection(a['units']))
                if bad in a['units']:
                    statuses.append('Refused')
                else:
                    statuses.append('Ok')
                    accepted.update(a['units'])
            self.wave.receipt(orders,dict(statuses=statuses),self.s['frame'])
            orders=self.tick()
            if not orders:
                break
        self.assertEqual(accepted,everyone-{bad})
        self.assertEqual(self.wave.members,accepted)
        self.gather()
        self.assertEqual(self.tick()[0]['op'],'attack_move')

    def test_snow_reserve_dispatches_after_waiting_but_never_as_fragments(self):
        self.field(dict(DUNE=9,MARA=4,YURIPR=2,HCAN=1))
        self.assertFalse(self.tick())
        self.army[20]['moving']=1
        self.assertFalse(self.tick(240))
        self.army[20]['moving']=0
        self.assertTrue(self.tick(240))
        self.assertEqual(len(self.wave.members),13)
        for role in ('反步兵','反装甲','攻城'):
            self.assertIn(role,self.wave.summary()['分工'])
        self.field(dict(DUNE=10,MARA=5))
        self.assertFalse(self.tick())
        self.assertFalse(self.tick(720))

    def test_avoid_overguarded_yard_if_exposed_factory_is_known(self):
        self.objects.extend(obj(i,'SCAV',1,GOAL,side=2) for i in range(150,230))
        self.objects.append(obj(300,'NAWEAP',3,[140,120],side=2))
        self.assertTrue(self.tick())
        self.assertEqual(self.wave.target['id'],300)

    def patrol(self,n=1):
        self.s['_doctrine']=dict(area=dict(center=[120,145],radius=18,label='机动群'),
                                 next_area=dict(center=[145,132],radius=12,label='供电区'))
        self.objects.extend(obj(i,'HTNK',1,[120,145],side=2) for i in range(200,200+n))
        self.objects.extend([obj(300,'YACNST',3,[121,140],side=1),
                             obj(301,'CANRCT',3,[145,132],side=2)])

    def test_unrelated_small_gap_and_secondary_utility_do_not_erase_known_base(self):
        for hint in ('自动','歼敌','稳推','供电区'):
            with self.subTest(hint=hint):
                self.setUp()
                self.patrol()
                advice=self.s['_doctrine']
                if hint=='供电区':
                    advice.update(area=advice.pop('next_area'),target=301)
                elif hint!='自动':
                    advice.update(maneuver=hint)
                self.tick()
                self.assertEqual(self.wave.target['id'],2)
                self.assertEqual(self.wave.front.area['center'],GOAL)

    def test_explicit_orders_and_real_relief_still_precede_an_unrelated_factory(self):
        for explicit in (True,False):
            with self.subTest(explicit=explicit):
                self.setUp()
                self.patrol(6)
                if explicit:
                    self.objects.remove(next(u for u in self.objects if u['id']==300))
                    self.s['_doctrine'].update(explicit_area=True,target=None)
                self.tick(protected={200,21})
                self.assertEqual(self.wave.target['type'],'HTNK')
                self.assertNotEqual(self.wave.target['id'],200)
                self.assertNotIn(21,self.wave.members)

    def test_nearby_home_emergency_prevents_even_direct_assembly(self):
        self.patrol()
        self.s['_doctrine']['explicit_area']=True
        self.objects.extend(obj(i,'HTNK',1,[103,90],side=2) for i in range(350,357))
        self.assertFalse(self.tick())
        self.assertFalse(self.wave.members)
        self.assertEqual(self.wave.waiting,'优先迎击基地近敌')

    def test_real_ground_guns_and_our_range_determine_the_safer_front(self):
        for tower,artillery,forced,expected in [('GAGUN',0,False,400),('GAGUN',2,False,2),
                                                ('NASAM',0,False,2),('GAGUN',0,True,2),
                                                ('GTGCAN',2,False,400)]:
            with self.subTest(tower=tower,artillery=artillery,forced=forced):
                self.setUp()
                self.s['_doctrine']=dict(area=dict(center=GOAL,radius=18),target=2,explicit_area=forced)
                self.objects.extend(obj(300+j,tower,3,[156+j,88],side=2) for j in range(4))
                self.objects.append(obj(400,'NAWEAP',3,[125,145],side=2))
                self.objects.extend(obj(450+j,'PLAG',1) for j in range(artillery))
                self.tick()
                self.assertEqual(self.wave.target['id'],expected)

    def test_moving_contacts_cannot_renew_escort_fire_or_turn_the_column(self):
        self.tick()
        self.gather()
        self.tick()
        self.assertEqual(self.wave.phase,'推进')
        waypoint=list(self.wave.point)
        def contact(start,x,y,delta):
            self.objects[:]=[u for u in self.objects if u['id']<100]
            self.objects.extend(obj(i,'HTNK',1,[x,y],side=2) for i in range(start,start+6))
            self.s['frame']+=delta
            batch=self.wave.advance(self.s,self.book,{21,start})
            self.assertNotIn(21,ids(batch))
            self.assertTrue(all(a.get('target')!=start for a in batch))
            self.assertEqual(self.wave.target['id'],2)
            return batch
        for start,y,delta in [(101,94,8),(201,86,48)]:
            batch=contact(start,115,y,delta)
            self.assertTrue(0<len(ids(batch))<=len(self.wave.members)//5)
            self.assertTrue(all(start<a['target']<start+6 for a in batch))
            self.assertTrue(all(self.wave.jobs[i] in ('armor','inf') for i in ids(batch)))
        rejoin=contact(301,115,94,48)
        self.assertTrue(rejoin)
        self.assertTrue(all(a['op']=='attack_move' and a['cell']==waypoint for a in rejoin))
        self.gather()
        advance=contact(401,135,86,16)
        self.assertEqual(list(self.wave.point),[150,90])
        self.assertTrue(all(a.get('cell')==[150,90] for a in advance))
        self.assertEqual(set(ids(advance)),self.wave.members)
        self.gather()
        assault=contact(501,150,86,16)
        self.assertTrue(any(a.get('target')==2 for a in assault))
        self.assertTrue(any(a.get('cell')==[150,86] for a in assault))

    def test_lagging_sentry_does_not_block_the_whole_force(self):
        self.tick()
        self.gather()
        sentry=min(self.wave.members)
        self.army[sentry]['TargetInRange']=1
        orders=self.tick()
        self.assertEqual(orders[0]['op'],'attack_move')
        self.assertNotIn(sentry,ids(orders))

    def test_progress_between_waypoints_and_break_into_objective(self):
        self.tick()
        # The first member has not arrived after 500 frames, but most
        # soldiers have made measurable progress toward the rally point.
        for i in self.wave.members:
            self.army[i]['cell']=[106,90]
        self.tick(500)
        self.assertEqual(self.wave.phase,'集结')
        self.gather()
        self.tick()
        self.gather()
        self.s['survey']['terrain']=[[156,90,0,4,0,0,0,1,1,0,1]]
        self.tick()
        self.assertEqual(self.wave.phase,'攻坚')
        self.assertEqual(self.wave.point,tuple(GOAL))

    def test_paired_basilisks_cover_armor_then_attack_the_building(self):
        self.field(dict(MARA=19,HARP=6,BASIL=3,MIND=2))
        self.tick()
        self.assertGreaterEqual(self.wave.summary()['空中支援'],2)
        self.gather()
        march=self.tick()
        self.assertFalse(self.wave.air.intersection(ids(march)))
        self.assertTrue(self.wave.air.issubset(ids(self.tick(80))))
        self.gather()
        self.tick()
        self.tick(80)
        self.gather()
        self.tick()
        out=self.tick(80)
        self.assertEqual(self.wave.phase,'攻坚')
        self.assertEqual(self.wave.air,set(ids([a for a in out if a['op']=='attack'])))

    def test_retained_dual_role_siege_gunners_continue_when_lead_pair_dies(self):
        self.field(dict(DUNE=15,HARP=15,MARA=6))
        self.tick()
        self.gather()
        for i,role in self.wave.jobs.items():
            if role=='siege':
                self.army[i]['hp']=0
        self.assertTrue(any(self.army[i]['type']=='DUNE' and self.army[i]['hp'] for i in self.wave.members))
        self.assertEqual(self.tick()[0]['op'],'attack_move')

    def test_guards_can_handle_engineers_miners_and_dogs_but_not_a_real_invasion(self):
        self.tick()
        self.gather()
        for i in set(self.army)-self.wave.members:
            self.army[i]['hp']=0
        self.objects.extend([obj(900,'LTNK',1,HOME),obj(901,'LTNK',1,HOME),obj(902,'YURIPR',0,HOME)])
        self.objects.extend(obj(910+i,t,int(t=='HARV'),HOME,side=2) for i,t in enumerate(
            ('DOG','DOG','DOG','HARV','HARV','SENGINEER','SENGINEER','SENGINEER')))
        self.tick()
        self.assertEqual(self.wave.phase,'推进')
        self.objects.extend(obj(930+i,'APOC',1,HOME,side=2) for i in range(3))
        self.tick()
        self.assertEqual(self.wave.reason,'基地遇袭')

    def test_matching_reserve_can_hold_raid_without_breaking_the_push(self):
        from strike_wave import _home_emergency
        s={'objects':[obj(900+i,'APOC',1,HOME,side=2) for i in range(3)]}
        s['objects'].extend(obj(100+i,'DUNE',0,HOME) for i in range(20))
        self.assertTrue(_home_emergency(s,HOME,{999}))
        s['objects'].extend(obj(200+i,'HARP',0,HOME) for i in range(12))
        self.assertFalse(_home_emergency(s,HOME,{999}))
        self.assertTrue(_home_emergency(s,HOME,set(range(200,212))))

    def test_unguarded_yard_recalls_force_if_engineers_arrive(self):
        self.tick()
        for i in set(self.army)-self.wave.members:
            self.army[i]['hp']=0
        self.objects.extend(obj(900+i,'SENGINEER',0,HOME,side=2) for i in range(3))
        self.tick()
        self.assertEqual(self.wave.reason,'基地遇袭')

    def close_to_kill(self):
        self.field(dict(DUNE=12,HARP=12))
        self.tick()
        for _ in range(3):
            self.gather()
            self.tick()
        self.assertEqual(self.wave.phase,'攻坚')
        self.enemy.update(hp=566,max=2500)
        for i in self.wave.members:
            u=self.army[i]
            if u['type']=='DUNE':
                u.update(cell=[150,90],target=self.enemy['id'],TargetInRange=1)
            else:
                u['hp']=0

    def test_finish_damaged_yard_under_fire_instead_of_abandoning_it(self):
        self.close_to_kill()
        self.tick()
        self.assertEqual(self.wave.phase,'攻坚')
        self.tick(200)
        self.assertEqual(self.wave.reason,'兵力损失过大')

    def test_low_health_is_not_permission_to_charge_out_of_range(self):
        self.close_to_kill()
        for u in self.army.values():
            u.update(TargetInRange=0)
        self.tick()
        self.assertEqual(self.wave.reason,'兵力损失过大')

    def test_firing_on_other_units_does_not_override_final_siege_orders(self):
        self.close_to_kill()
        for i in self.wave.members:
            self.army[i].update(hp=300)
        gunner=next(i for i in self.wave.members if self.army[i]['type']=='DUNE')
        self.army[gunner]['target']=98765
        actions=self.tick(120)
        self.assertIn(gunner,ids([a for a in actions if a['op']=='attack']))


if __name__=='__main__':
    unittest.main()
