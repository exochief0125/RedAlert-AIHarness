"""Exercise the real MO rules, placement planner and both main production queues offline."""
import unittest

from production import BotPlayer
from super_build import PATHS
from test_super_build import building,room,state
from upgrade_slots import mo_rules


FACTIONS = (
    ('GACNST','GAPOWR','GAPILE','GAREFN','GAWEAP','GAAIRC'),
    ('NACNST','NAPOWR','NAHAND','NAREFN','NAWEAP','NARADR'),
    ('YACNST','YAPOWR','YABRCK','YARIREFN','YAWEAP','YAPSIS'),
    ('FACNST','FATRAP','FABARR','FAREFN','FAWEAP','FANANO'),
)


def start(own,offers,**kwargs):
    s=state(own,offers)
    s.update(money=100000,power=[60,0],commitments=[])
    for row in s['buildable']:
        row['cost']=int(mo_rules()[row['type'].lower()].get('cost',0))
    s.update(kwargs)
    return s


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.player=BotPlayer()
        self.builder=room('SWNone')

    def request(self,s,blocked=()):
        return [a['product'] for a in self.builder.advance(s,self.player,blocked)]

    def test_early_development_only_follows_actual_faction_offers(self):
        for yard,plant,barracks,refinery,factory,first_tech in FACTIONS:
            with self.subTest(yard=yard):
                own=[yard]
                supply,usage=60,0
                for n,t in enumerate((plant,barracks,refinery,factory,first_tech)):
                    offers=[plant,barracks,refinery,'YACXST','YATXCH','YAPPXT']
                    if refinery in own:
                        offers.append(factory)
                    if factory in own:
                        offers.append(first_tech)
                    s=start(own,offers,power=[supply,usage],frame=100+900*n,session=yard)
                    # Most factions need another generator for the first radar.
                    draw=int(mo_rules()[t.lower()]['power'])
                    if supply-usage+draw<0:
                        self.assertEqual(self.request(s),[plant])
                        own.append(plant)
                        supply+=int(mo_rules()[plant.lower()]['power'])
                        s=start(own,offers,power=[supply,usage],frame=s['frame']+500,session=yard)
                    self.assertEqual(self.request(s),[t])
                    self.assertEqual(self.builder.locked,{'Building'})
                    self.assertEqual(self.player.placement.plans['Building'],(t,'就近'))
                    self.assertEqual(self.request(s),[])
                    own.append(t)
                    supply+=max(0,draw)
                    usage+=max(0,-draw)

    def test_recorded_upriver_windows_with_no_enemy_in_the_yard(self):
        for frame,own,power,money in ((1744,['GACNST'],[60,0],100000),
                                       (2792,['GACNST','GAPILE'],[60,10],99500),
                                       (5368,['GACNST','GAPILE','GAREFN'],[60,50],94375)):
            s=start(own,['GAPOWR','GAPILE','GAREFN'],money=money,power=power,
                    frame=frame,session=str(frame))
            self.assertEqual(self.request(s),['GAPOWR'])
        s['objects'].append(building(12,'GAPOWR',constructing=True))
        self.assertFalse(self.request(s))
        s['objects'][-1].update(constructing=False)
        s.update(power=[260,50])
        self.assertFalse(self.request(s))  # VERA hasn't offered the vehicle plant yet.

    def test_active_queue_and_legal_sites_remain_engine_owned(self):
        s=start(['GACNST'],['GAPOWR'])
        self.assertEqual(self.request(s),['GAPOWR'])
        s['frame']+=8
        f=s['factories']['Building']=dict(type='GAPOWR',ready=False,progress=20,sites=[])
        self.assertFalse(self.request(s))
        self.assertFalse(self.player.advance(s))
        s['frame']+=540
        f.update(ready=True,sites=[[85,80]])
        s['blocked_sites']={'GAPOWR':[[85,80]]}
        self.assertFalse(self.request(s))
        self.assertFalse(self.player.advance(s))
        f['sites'].append([86,81])
        self.assertEqual(self.player.advance(s),[dict(op='place',product='GAPOWR',units=[],cell=[86,81])])
        # A restarted session can recover an orphaned ready item but never replace a chosen bearing.
        s.update(session='new',factories={'Building':dict(f,type='GAREFN')})
        self.assertFalse(self.request(s))
        self.assertFalse(self.builder.locked)
        self.assertEqual(self.player.advance(s)[0]['product'],'GAREFN')
        self.player.placement.plans['Building']=('GAREFN','上')
        self.assertFalse(self.request(s))
        self.assertEqual(self.player.placement.plans['Building'],('GAREFN','上'))

    def test_nearby_attack_arms_the_base_and_allows_limited_early_expansion(self):
        s=start(['GACNST'],['GAPOWR','GAPILE','GAREFN'])
        s['objects'].append(building(31,'E2',side=2,kind=0))
        self.assertEqual(self.request(s),['GAPOWR'])  # distant
        s['objects'][-1]['cell']=[85,80]
        s['session']='rush'
        self.assertEqual(self.request(s),['GAPILE'])
        s=start(['GACNST','GAPILE','GAPOWR','GAREFN'],['GAPOWR','GAPILE','GAWEAP'],
                power=[260,50],session='rush',frame=1800,factories={'Infantry':dict(type='E1',queued=5)})
        s['objects'].append(building(5,'E2',kind=0,side=2))
        self.assertEqual(self.request(s),['GAPILE'])
        s['objects'].append(building(6,'GAPILE'))
        s['frame']+=400
        self.assertEqual(self.request(s),['GAWEAP'])

    def test_second_factory_needs_real_backlog_unclogged_exits_and_budget(self):
        own=['GACNST','GAPILE','GAPOWR','GAREFN','GAWEAP']
        s=start(own,['GAPOWR','GAPILE','GAWEAP'],power=[260,150],
                factories={'Vehicle':dict(type='MTNK',queued=2)})
        for change in (dict(factories={}),dict(_doctrine={'capacity':'hold'}),
                       dict(traffic={'建筑占主出口的厂ID':[5]}),dict(money=19000),
                       dict(factories={'Vehicle':dict(type='MTNK',queued=2,paused=1)})):
            self.assertFalse(self.request(dict(s,**change)),change)
        self.assertEqual(self.request(s),['GAWEAP'])
        s['objects'].append(building(8,'GAWEAP'))
        s['frame']+=800
        self.assertFalse(self.request(s))

    def test_low_budget_reserved_and_valid_model_turns_never_preempted(self):
        s=start(['NACNST'],['NAPOWR','NAHAND','NAREFN'])
        for change in (dict(money=10000),dict(_player_active=True),dict(_model_ready=True),dict(locked=True),
                       dict(reserved_buildings=['NAREFN']),dict(commitments=[dict(balance=90000)]),
                       dict(commitments=[dict(balance=None)]),dict(frame=13000),dict(_outpost_reserve=99000)):
            self.assertFalse(self.request(dict(s,**change)),change)
            self.assertFalse(self.builder.locked)
        self.assertFalse(self.request(s,{'Building'}))
        self.assertFalse(room(mission=True).advance(s,self.player))
        model=[dict(op='queue',product='NAHAND',direction='右')]
        self.assertEqual(self.builder.steer(s,model),model)
        self.assertFalse(self.request(start(['NACNST'],['GAPOWR','GAPILE','YARIREFN','YAPPXT'])))
        for spec in s['buildable']:
            spec['lane']='Defense'
        self.assertFalse(self.request(s))

    def test_low_power_restored_without_a_superweapon_and_retries_are_bounded(self):
        for yard,plant,barracks,refinery,factory,_ in FACTIONS:
            s=start([yard,plant,barracks,refinery,factory],[plant],power=[80,160],session=yard)
            attempts=[]
            for f in range(100,1000,24):
                s['frame']=f
                attempts+=self.request(s)
            self.assertEqual(attempts,[plant]*3)
