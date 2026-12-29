"""Exercise tactics through the actual seat schema and coordinate projection."""
from copy import deepcopy
from unittest import TestCase

from battle_map import translate
from field_command import FieldCommand
from operation_options import opportunities,stale_reason
from player_tools import Player
from test_force_plan import snow,HOME,GOAL,GRID,obj


class ActionableOptions(TestCase):
    def setUp(self):
        self.s=snow()
        self.s['_map']=dict(bounds=vars(GRID),sites={})
        self.s['forces']={}
        self.s['_wave_target_cell']=GOAL
        self.rows=self.s['objects']

    def compile(self,key):
        s=self.s
        s['forces']['协同机会']=choices=opportunities(s)
        translated,errs=translate([choices[key]['指令']],s,s,{})
        self.assertFalse(errs)
        orders,errors,_=Player().compile(s,s,translated)
        self.assertFalse(errors)
        self.assertFalse(stale_reason(s,s,orders[0]))
        self.assertEqual(len(orders),1)
        return orders[0]

    def spy(self):
        self.rows.extend([obj(101,'SPY',0,[122,90]),obj(102,'GAPOWR',3,[140,90],side=2)])

    def sw(self,name='NukeSpecial'):
        self.rows.extend([obj(201,'NAWEAP',3,GOAL,side=2),obj(202,'NACNST',3,[163,90],side=2)])
        self.s['superweapons']=[dict(type=name,ready=1)]

    def coast(self):
        self.rows.extend([obj(301,'YHVR',1,[106,90],TransportSpaceLeft=12),
                         obj(302,'NAWEAP',3,GOAL,side=2),
                         obj(303,'HARP',0,[105,90]),obj(304,'DUNE',0,[106,88])])
        points=[[x,90,0,4,0,0,0,int(x==144),int(x==144),int(x!=144),1] for x in range(108,145,4)]
        self.s['survey']=dict(frame=self.s['frame'],stride=4,terrain=points,explored=[r[:2] for r in points])
        return self.rows[-4]

    def test_each_agent_needs_legal_spyable_target(self):
        self.spy()
        for t in ('SPY','SBTR','INTRUDER','CLAIR'):
            self.rows[-2]['type']=t
            self.assertEqual(self.compile('渗透'),dict(op='capture',units=[101],target=102))
        self.rows[-1]['type']='NACNST'
        self.assertFalse(opportunities(self.s))

    def test_dog_or_shared_or_busy_denies_entry(self):
        self.spy()
        self.rows.append(obj(103,'DOG',0,[130,90],side=2))
        self.assertFalse(opportunities(self.s))
        self.rows.pop()
        self.rows[-1]['shared']=True
        self.assertFalse(opportunities(self.s))
        self.rows[-1]['shared']=False
        for reserved in (101,102):
            self.s['_post_busy']=[reserved]
            self.assertFalse(opportunities(self.s))

    def test_spy_detected_during_inference_other_orders_still_allowed(self):
        self.spy()
        order=self.compile('渗透')
        old=deepcopy(self.s)
        self.rows.append(obj(105,'DOG',0,[133,92],side=2))
        self.assertTrue(stale_reason(old,self.s,order))
        self.assertFalse(stale_reason(old,self.s,dict(op='move',units=[101],cell=HOME)))

    def test_area_effects_require_visible_enemy_and_clear_friendly_corridor(self):
        self.sw()
        for t in ('GreatTempestSpecial','NukeSpecial','LightningStormSpecial','PsychicDominatorSpecial'):
            self.s['superweapons'][0]['type']=t
            self.assertEqual(self.compile('超武配合'),dict(op='superweapon',product=t,units=[],cell=GOAL))
        self.rows[-1]['shared']=True
        self.assertFalse(opportunities(self.s))
        self.rows[-1]['shared']=False
        self.rows.append(obj(203,'MARA',1,HOME,side=1,destination=[166,90]))
        self.assertFalse(opportunities(self.s))

    def test_no_power_suggestion_in_inhibitor_or_on_unready_or_manual_forbidden(self):
        self.sw()
        self.rows.append(obj(204,'FAINHI',3,[159,91],side=2))
        self.assertFalse(opportunities(self.s))
        self.rows.pop()
        self.s['superweapons'][0]['ready']=0
        self.assertFalse(opportunities(self.s))
        self.s['superweapons']=[dict(type=t,ready=1) for t in ('IronGuardSpecial','ChronosphereSpecial')]
        self.assertFalse(opportunities(self.s))

    def test_full_screen_rechecks_friendly_arrival_in_raw_coordinates(self):
        self.sw()
        a=self.compile('超武配合')
        old=deepcopy(self.s)
        self.rows.append(obj(206,'HTNK',1,[155,90],side=1))
        errors=[]
        kept,_=FieldCommand(GRID).screen(self.s,[a],[],Player(),old,errors)
        self.assertFalse(kept)
        self.assertIn('超武配合',errors[0][1])

    def test_foehn_airstrike_accounts_for_cost_and_air_defense(self):
        self.sw('HarbingerSpecial')
        self.s.update(money=5500,commitments=[dict(balance=2600)])
        self.assertFalse(opportunities(self.s))
        self.s['money']=5600
        self.assertEqual(self.compile('超武配合')['product'],'HarbingerSpecial')
        self.rows.append(obj(200,'YAGGUN',3,[161,96],side=2))
        self.assertFalse(opportunities(self.s))

    def test_iron_curtain_is_for_an_engaged_group_only_and_yields_to_truck(self):
        self.sw('IronCurtainSpecial')
        self.rows.extend(obj(i,'MARA',1,[150,90+i-240],iron_curtain_frames=0) for i in range(240,243))
        self.assertFalse(opportunities(self.s))
        self.s['_wave_members']=[240,241,242]
        a=self.compile('超武配合')
        self.assertEqual(a['cell'],[150,91])
        self.s['_doctrine']={'special':'铁幕车'}
        self.assertFalse(opportunities(self.s))
        self.s['_doctrine']={}
        self.rows[-1]['iron_curtain_frames']=1
        self.assertFalse(opportunities(self.s))

    def test_each_landing_craft_waits_for_passengers_and_observed_beach(self):
        boat=self.coast()
        for t in ('YHVR','SAPC','LCRF','SEAT'):
            boat['type']=t
            self.assertEqual(self.compile('登陆'),dict(op='enter',target=301,units=[303,304]))
        boat['PassengerCount']=2
        self.assertEqual(self.compile('登陆'),dict(op='move',cell=[144,90],units=[301]))
        boat.update(moving=1)
        self.assertFalse(opportunities(self.s))
        boat.update(cell=[144,90],moving=0)
        self.assertEqual(self.compile('登陆'),dict(op='unload',units=[301]))

    def test_reserved_mission_small_load_or_missing_water_samples_skip(self):
        boat=self.coast()
        self.s['_post_busy']=[303]
        self.assertFalse(opportunities(self.s))
        self.s['_post_busy']=[]
        boat['TransportSpaceLeft']=1
        self.assertFalse(opportunities(self.s))
        boat['TransportSpaceLeft']=12
        self.s['survey']['explored'].remove([128,90])
        self.assertFalse(opportunities(self.s))

    def test_empty_offline_or_lost_seat(self):
        self.assertFalse(opportunities(self.s))
        self.sw()
        self.s['locked']=1
        self.assertFalse(opportunities(self.s))
        self.s.update(locked=False,defeated=True)
        self.assertFalse(opportunities(self.s))
